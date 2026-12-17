"""Resolve task-assigned NAS files inside the read-only media mounts."""
import scr_features
import hashlib
import unicodedata
import json
import os
from pathlib import Path
import re

from fastapi import HTTPException

VIDEO = {'.mp4','.m4v','.mov','.webm','.mxf','.mkv','.avi'}
AUDIO = {'.wav','.aif','.aiff','.mp3','.m4a','.flac','.aac','.ogg'}


# A single operator-approved, read-only mount. Never accept a path from a browser.
TRIAL_MOVIE = Path('/shared/approved/video.mov')


def trial_movie():
    raw = os.environ.get('SCR_TRIAL_MOVIE')
    if not raw:
        return None
    data = json.loads(raw)
    digest = data['sha256']
    if not re.fullmatch('[0-9a-f]{64}', digest) or Path(data['name']).name != data['name']:
        return None
    return dict(data, id='movie:'+digest, reference='@movie/'+digest, kind='video',
                field='video', reel=1, relative=True)


def approved_movie(project, scope):
    asset = trial_movie()
    if (not asset or scope.get('role') not in ('owner','editor') or scope.get('has_units')
            or project != asset['project'] or scope.get('job') != asset['job']):
        return None
    path = resolve(asset['reference'])
    if path:
        stat = path.stat()
        asset.update(size=stat.st_size, modified_ms=stat.st_mtime_ns//1_000_000)
    asset['available'] = path is not None
    return asset


def resolve(reference, *, stored=False):
    if reference.startswith('@movie/'):
        asset = trial_movie() if stored or scr_features.private_enabled() else None
        if asset and reference == asset['reference']:
            try:
                stat = TRIAL_MOVIE.stat()
                if (TRIAL_MOVIE.is_file() and stat.st_size == asset['size']
                        and stat.st_mtime_ns == asset['mtime_ns']):
                    return TRIAL_MOVIE
            except OSError:
                pass
        return None
    parts = reference.split('/')
    if len(parts) < 2 or any(part in ('', '.', '..') for part in parts):
        return None
    roots = json.loads(os.environ.get('CUE_SHARED_MEDIA_ROOTS', '{}'))
    if scr_features.private_enabled() or stored:
        roots.update(json.loads(os.environ.get("SCR_TRIAL_MEDIA_ROOTS", "{}")))
    root = roots.get(parts[0])
    if not root:
        return None
    try:
        base = Path(root).resolve(strict=True)
        file = base.joinpath(*parts[1:]).resolve(strict=True)
        if file.is_relative_to(base) and file.is_file():
            return file
    except OSError:
        return None


def attribute_key(path):
    stat=path.stat()
    name=unicodedata.normalize('NFC',path.name)
    value=f"{name}\0{stat.st_size}\0{stat.st_mtime_ns//1_000_000_000}"
    return "m1-"+hashlib.sha256(value.encode()).hexdigest()[:61]


def availability(plan, assets):
    if not plan.get('reels'):
        return 'unassigned'
    if not assets:
        return 'no_role' if not any('SCR' in roles for roles in plan.get('roles',{}).values()) else 'unsupported'
    return 'ready' if any(item['available'] for item in assets) else 'unavailable'


def choices(plan, *, metadata=False):
    for reel in plan.get('reels', []):
        for field, allowed, kind in (('video', VIDEO, 'video'), ('audioA', AUDIO, 'audio'), ('audio', AUDIO, 'audio')):
            reference, digest = reel.get(field), reel.get(field+'Hash')
            roles = plan.get('roles', {}).get(reel['id'].lower()+':'+field, ['SCR'] if field == 'video' else [])
            if 'SCR' not in roles:
                continue
            if not isinstance(reference, str) or not isinstance(digest, str) or Path(reference).suffix.lower() not in allowed:
                continue
            path = resolve(reference)
            attributes = {'share':reference.partition('/')[0]} if metadata else {}
            if metadata and path:
                try:
                    stat = path.stat()
                    attributes.update(size=stat.st_size, modified_ms=stat.st_mtime_ns // 1_000_000)
                except OSError:
                    path = None
            if field=='video':attributes['duration']=reel.get('duration')
            if digest.startswith('m1-'):
                attributes['duration']=reel.get('duration') if field=='video' else None
                if not path:
                    attributes['reason']='服务器无法读取，请核对共享盘接入和路径'
                else:
                    try:
                        if attribute_key(path)!=digest:
                            attributes['reason']='文件属性已变化，请在项目媒体重新确认'
                            path=None
                    except OSError:
                        attributes['reason']='共享盘连接中断，请刷新'
                        path=None
            yield dict(id=f'{plan["revision"]}:{reel["id"]}:{field}', name=Path(reference).name,
                       kind=kind, reel=reel['number'], origin=reel['origin'], clockLabel=reel.get('clockLabel') or '', reference=reference, sha256=digest,
                       field=field, available=path is not None, **attributes)


def selected_asset(plan, selected):
    asset = next((item for item in choices(plan) if item['id'] == selected), None)
    if asset is None:
        raise HTTPException(409, '共享素材已更新，请重新勾选')
    if not asset['available']:
        raise HTTPException(422, '审校服务无法读取这份共享素材')
    return asset


def verify(asset, checkpoint):
    path = resolve(asset['reference'])
    if path is None:
        raise HTTPException(422, '审校服务无法读取这份共享素材')
    if asset['sha256'].startswith('m1-'):
        checkpoint()
        try:
            if attribute_key(path)!=asset['sha256']:
                raise HTTPException(409,'文件已变化，请重新确认分配')
        except OSError as exc:
            raise HTTPException(422,'服务器暂时无法读取素材，请检查共享盘') from exc
        return path
    # Old entries store only the legacy digest. Keep the permission-bound
    # path, check attributes at both sides of ffprobe and pin its current key.
    checkpoint()
    try:
        if path.stat().st_size<16:
            raise HTTPException(409,'共享素材无效，请核对文件')
        if not asset.get('relative'):
            asset['sha256']=attribute_key(path)
    except OSError as exc:
        raise HTTPException(409,'共享素材不可读，请核对分配') from exc
    return path


def draft_path(root, draft):
    item = draft.get('scr_shared_ref')
    if item is None:
        return root / draft['id'] / draft['media']
    if item.startswith('@movie/') and (trial_movie() or {}).get('job') != draft.get('id'):
        raise HTTPException(404, '该任务未关联此视频')
    path = resolve(item, stored=bool(draft.get('scr_trial_media')))
    if path is None:
        raise HTTPException(404, '无法访问此任务的共享素材')
    key=draft.get('media_sha256') or ''
    if key.startswith('m1-'):
        try:
            if attribute_key(path)!=key:
                raise HTTPException(409,'项目素材已变化，请核对版本')
        except OSError as exc:
            raise HTTPException(404,'无法读取项目素材') from exc
    return path


def published_asset(draft):
    filename = draft.get('media') or ''
    if draft.get('scr_shared_ref') or not re.fullmatch(r'picture(?:-[a-f0-9]{64})?\.[a-z0-9]+', filename):
        return None
    if not draft.get('media_sha256'):
        return None
    kind = 'video' if Path(filename).suffix in VIDEO else 'audio'
    return dict(job=draft['id'],file=filename,name=draft.get('scr_media_name') or filename,kind=kind,
                sha256=draft['media_sha256'],duration=draft['duration'],origin=draft['origin'])
