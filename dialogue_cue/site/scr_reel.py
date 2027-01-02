"""Resumable MOSS audio chunks. All offsets are relative to picture start."""
import json
import math
import re
import subprocess
import tempfile
import wave
import time
from pathlib import Path

import httpx

from scr_import import raw_asr_segments


def put(path, value):
    tmp=path.with_suffix('.tmp')
    tmp.write_text(json.dumps(value,ensure_ascii=False))
    tmp.replace(path)


def plan(duration, pauses=()):
    end=round(duration*1000)
    points=[0]
    while end-points[-1]>90000:
        start=points[-1]
        points.append(max((p for p in pauses if start+60000<=p<=start+90000),default=start+90000))
    return list(zip(points,points[1:]+[end]))


def audio_plan(media,duration):
    run=subprocess.run(['ffmpeg','-nostdin','-hide_banner','-i',str(media),'-map','0:a:0',
                        '-af','silencedetect=n=-35dB:d=0.35','-f','null','-'],
                       stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,text=True,check=True,
                        timeout=max(180, min(3600, math.ceil(duration))))
    pauses=[round((float(end)-float(length)/2)*1000) for end,length in
            re.findall(r'silence_end: ([\d.]+) \| silence_duration: ([\d.]+)',run.stderr)]
    return plan(duration,pauses)


class TranscriptionUnconfirmed(ValueError):
    pass


WAIT_MESSAGE = '转写进度已超过 5 分钟未更新，正在查询原任务，请勿重复提交。'


def waiting_for_model(job):
    if job.get('status') == 'unknown':
        message = '转写节点暂不可用' if job.get('error') == 'node_unavailable' else '转写结果未确认'
        raise TranscriptionUnconfirmed(message+'。素材已保留，请先核对任务状态，避免重复提交。')
    stamp = job.get('updated_at')
    return (job.get('status') == 'loading_model' and isinstance(stamp, (int, float))
            and stamp > 0 and time.time() - stamp > 300)


def transcribe_chunks(media, duration, folder, endpoint, progress, check_active=None):
    folder.mkdir(exist_ok=True)
    manifest=folder/'ranges.json'
    if not manifest.exists():put(manifest,audio_plan(media,duration))
    ranges=json.loads(manifest.read_text())
    segments=[]
    with httpx.Client(timeout=300) as client:
        for n,(a,b) in enumerate(ranges):
            label = f'MOSS 识别原声 · {n+1}/{len(ranges)} 段'
            progress(label)
            def notify(waiting):
                progress(label + (' · '+WAIT_MESSAGE if waiting else ''))
            segments.extend(chunk(client,endpoint,media,folder,a,b,check_active,notify))
    return segments


def read_moss(client, url, **kwargs):
    for attempt in range(3):
        try:
            response = client.get(url, timeout=30, **kwargs)
        except (httpx.NetworkError, httpx.TimeoutException, httpx.RemoteProtocolError):
            if attempt == 2:
                raise
        else:
            if response.status_code not in (429, 502, 503, 504) or attempt == 2:
                return response
        time.sleep(attempt + 1)


def extract_audio(media,wav,start,duration):
    subprocess.run(['ffmpeg','-nostdin','-v','error','-ss',str(start),'-i',str(media),'-t',str(duration),
                    '-map','0:a:0','-ac','1','-ar','16000',str(wav)],check=True,timeout=180)


def chunk(client,endpoint,media,folder,a,b,check_active=None,notify=None):
    if check_active:check_active()
    path=folder/f'{a}-{b}.json'
    state=json.loads(path.read_text()) if path.exists() else {}
    length=(b-a)/1000
    if 'segments' in state:return state['segments']
    if not state:
        name=f'{folder.name}-{a}-{b}.wav'
        with tempfile.TemporaryDirectory() as tmp:
            wav=Path(tmp)/'part.wav'
            extract_audio(media,wav,a/1000,length)
            with wave.open(str(wav)) as source:
                silent=not any(source.readframes(source.getnframes()))
            if silent:
                put(path,{'segments':[]})
                return []
            if check_active:check_active()
            state={'name':name}
            put(path,state)
            with wav.open('rb') as f:
                response=client.post(endpoint,files={'file':(name,f,'audio/wav')})
            response.raise_for_status()
            state['job']=response.json()['id']
            put(path,state)
    if 'job' not in state:
        listing=read_moss(client,endpoint);listing.raise_for_status()
        matches=[j for j in listing.json()['jobs'] if j.get('media_name')==state['name']]
        if len(matches)!=1:raise ValueError('MOSS 分段接单回执待核对')
        state['job']=matches[0]['id'];put(path,state)
    if 'split' not in state:
        url=endpoint+'/'+state['job']
        waiting = False
        for poll in range(7200):
            if check_active:check_active()
            response=read_moss(client,url);response.raise_for_status();job=response.json()
            stale = waiting_for_model(job)
            if stale != waiting and notify:
                notify(stale)
            waiting = stale
            if job['status'] in ('failed','cancelled'):
                if 'out of memory' in (job.get('error') or '').lower() and length>=24:break
                raise ValueError('MOSS 分段失败 · '+state['job'])
            if job['status'] in ('done','waiting_review') or job['status']=='postprocessing' and poll%10==9:
                response=read_moss(client,url+'/segments')
                if job['status'] != 'postprocessing':
                    response.raise_for_status()
                rows=response.json().get('segments',[]) if response.is_success else []
                if not rows:
                    response=read_moss(client,url+'/download',params={'kind':'transcript'})
                    if response.is_success:rows=raw_asr_segments(response.text,length)
                if job['status']=='postprocessing' and not rows:
                    time.sleep(2);continue
                if (job.get('usage') or {}).get('possibly_truncated') or job.get('possibly_truncated'):
                    if length >= 24:
                        break
                    raise ValueError('MOSS 输出在最短分段仍被截断，请核对此段 · ' + state['job'])
                segments=[]
                for row in rows:
                    start=max(0,float(row['start']));end=min(length,float(row['end']))
                    if not math.isfinite(start+end) or end<=start:continue
                    segments.append({**row,'id':f"{a}-{len(segments)}",'start':a/1000+start,'end':a/1000+end})
                put(path,{**state,'segments':segments})
                return segments
            time.sleep(2)
        else:raise ValueError('等待 MOSS 分段超时')
        state['split']=(a+b)//2;put(path,state)
    mid=state['split']
    return chunk(client,endpoint,media,folder,a,mid,check_active,notify)+chunk(client,endpoint,media,folder,mid,b,check_active,notify)


def translate(segments, folder, ask, progress):
    """Persist completed translation batches independently of dialogue matching."""
    import hashlib
    folder.mkdir(exist_ok=True)
    def translate_batch(start, end):
        batch = segments[start:end]
        texts = [segment['text'] for segment in batch]
        digest = hashlib.sha256(json.dumps(texts, ensure_ascii=False).encode()).hexdigest()
        path = folder / f'zh-{digest}.json'
        split = path.with_suffix('.split')

        def valid(values):
            return (isinstance(values, list) and len(values) == len(batch)
                    and all(isinstance(value, str) and value.strip() for value in values))

        values = json.loads(path.read_text()) if path.exists() else None
        if not valid(values):
            progress(f'翻译原声 · {start+1}–{end} / {len(segments)} 段')
            if not split.exists():
                try:
                    result = ask('请把电影原声逐段翻译成简体中文。忠实保留语义，不补写台词。'
                                 '每个输入元素对应一个译文，顺序相同。返回 {"zh":["译文"]}。', texts)
                    values = result.get('zh') if isinstance(result, dict) else None
                except json.JSONDecodeError:
                    pass
            if not valid(values):
                if end - start == 1:
                    raise ValueError(f'第 {start+1} 段原声中文翻译未完成，请继续识别后重试此段')
                split.touch(exist_ok=True)
                middle = (start + end) // 2
                values = translate_batch(start, middle) + translate_batch(middle, end)
            put(path, values)
        for segment, value in zip(batch, values):
            segment['zh'] = value
        return values

    for start in range(0, len(segments), 32):
        translate_batch(start, min(start + 32, len(segments)))


class InvalidMatchFormat(ValueError):
    """The provider answered, but the answer cannot be applied."""


def match_batches(data, call):
    try:
        return call(data)
    except InvalidMatchFormat:
        keys = list(data['script'])
        if len(keys) <= 1:
            # align leaves an unanswered line available for manual review.
            return {'lines': []}
        middle = len(keys) // 2
        lines = []
        for group in (keys[:middle], keys[middle:]):
            batch = {**data, 'script': {key: data['script'][key] for key in group},
                     'script_roles': {key: data['script_roles'][key] for key in group if key in data['script_roles']}}
            lines.extend(match_batches(batch, call)['lines'])
        return {'lines': lines}
