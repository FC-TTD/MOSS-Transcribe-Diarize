"""Read-only, bounded ProRes playback for Chrome. No disk cache or project writes."""
import asyncio
import hashlib
import json
import subprocess
from fractions import Fraction
from functools import lru_cache
from pathlib import Path
from threading import BoundedSemaphore

from fastapi import HTTPException
from fastapi.responses import Response

# Bound work independently of the transcription queue. Never queue an entire feature.
_slots = BoundedSemaphore(2)
_MAX_BYTES = 6 * 1024 * 1024
_INPUT = ['-v', 'error', '-protocol_whitelist', 'file',
          '-format_whitelist', 'mov,matroska,webm,avi,mpeg,mpegts,mxf,asf']


def stamp(source):
    file = Path(source)
    try:
        st = file.stat()
    except OSError as exc:
        raise HTTPException(404, '无法访问分配的视频') from exc
    return (str(file), st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)


@lru_cache(maxsize=128)
def inspect(identity):
    # The key covers the file version, never its contents. Permissions are rechecked by the route.
    try:
        probe = subprocess.run(
            ['ffprobe', *_INPUT, '-show_entries',
             'stream=codec_type,codec_name,r_frame_rate,duration:stream_disposition=attached_pic:format=duration',
             '-of', 'json', identity[0]], capture_output=True, timeout=7, check=True)
        meta = json.loads(probe.stdout)
        tracks = meta['streams']
        video = next((s for s in tracks if s['codec_type']=='video' and not s.get('disposition',{}).get('attached_pic')), None)
        if not video:
            return dict(video=False, codec=None)
        codec = video.get('codec_name')
        fps = Fraction(video['r_frame_rate'])
        duration = float(video.get('duration') or meta['format']['duration'])
        if not 1 <= fps <= 120 or not 0 < duration <= 86400:
            raise ValueError('invalid clock')
        # Integer frame boundaries, including 24000/1001. Each fragment begins with an IDR.
        frames = round(fps * 2)
        return dict(video=True, codec=codec, audio=any(t['codec_type']=='audio' for t in tracks),
                    seconds=duration, size=identity[3], fps=str(fps), frames=frames,
                    version=hashlib.sha256(repr(identity).encode()).hexdigest()[:32])
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, ZeroDivisionError) as exc:
        raise HTTPException(503, '暂时无法读取视频信息') from exc


def describe(source):
    return inspect(stamp(source))


def command(path, info, index, *, lightweight=False):
    unit = info['frames'] / Fraction(info['fps'])
    start = float(index * unit)
    length = min(float(unit), info['seconds'] - start)
    if index < 0 or length < .00001:
        raise HTTPException(416, '播放位置超出当前卷')
    width, height = (960, 540) if lightweight else (1280, 720)
    maximum, buffer = ('1400k', '1600k') if lightweight else ('3500k', '4000k')
    args = ['ffmpeg', '-nostdin', *_INPUT, '-threads', '2', '-ss', f'{start:.9f}',
            '-i', str(path), '-t', f'{length:.9f}', '-map', '0:V:0', '-map_metadata', '-1',
            '-map_chapters', '-1', '-vf', rf'scale=w=min({width}\,iw):h=min({height}\,ih):force_original_aspect_ratio=decrease:force_divisible_by=2',
            '-c:v', 'libx264', '-threads:v', '2', '-preset', 'veryfast', '-tune', 'zerolatency',
            '-pix_fmt', 'yuv420p', '-profile:v', 'main', '-level:v', '3.1',
            '-crf', '21', '-maxrate', maximum, '-bufsize', buffer, '-sc_threshold', '0', '-g', str(info['frames'])]
    if info['audio']:
        # FLAC has no encoder priming. An independently decoded fragment starts on
        # its first sample, even for a consonant or impact exactly at the splice.
        args += ['-map', '0:a:0', '-af', 'aresample=48000:async=1:first_pts=0',
                 '-c:a', 'flac', '-compression_level', '2', '-ac', '2', '-strict', 'experimental']
    return args + ['-movflags', '+frag_keyframe+empty_moov+default_base_moof', '-f', 'mp4', 'pipe:1']


async def fragment(source, version, index, request, *, lightweight=False):
    if not 0 <= index < 100000:
        raise HTTPException(416, '播放位置超出当前卷')
    if not _slots.acquire(blocking=False):
        raise HTTPException(429, '画面处理繁忙，请稍候', headers={'Retry-After':'1'})
    process = None
    try:
        identity = await asyncio.to_thread(stamp, source)
        info = await asyncio.to_thread(inspect, identity)
        if not version or info.get('version') != version:
            raise HTTPException(409, '视频版本已变化，请刷新素材管理')
        args = command(source, info, index, lightweight=lightweight)
        process = await asyncio.create_subprocess_exec(
            *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        data = bytearray()
        deadline = asyncio.get_running_loop().time() + 18
        while True:
            if await request.is_disconnected():
                raise HTTPException(499, '已停止取流')
            if asyncio.get_running_loop().time() > deadline:
                raise HTTPException(504, '视频读取超时，请重试')
            try:
                block = await asyncio.wait_for(process.stdout.read(65536), .25)
            except asyncio.TimeoutError:
                continue
            if not block:
                break
            data.extend(block)
            if len(data) > _MAX_BYTES:
                raise HTTPException(503, '片段过大，请核对视频规格')
        if await asyncio.wait_for(process.wait(), 2) or b'moof' not in data or b'mdat' not in data:
            raise HTTPException(503, '暂时无法生成兼容画面')
        if await asyncio.to_thread(stamp, source) != identity:
            raise HTTPException(409, '视频版本已变化，请刷新素材管理')
        return Response(bytes(data), media_type='video/mp4', headers={'Cache-Control':'private, no-store'})
    except (OSError, asyncio.TimeoutError) as exc:
        raise HTTPException(503, '兼容播放暂不可用') from exc
    finally:
        try:
            if process and process.returncode is None:
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
                await process.communicate()
        finally:
            _slots.release()
