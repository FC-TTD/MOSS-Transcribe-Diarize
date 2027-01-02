import copy
from array import array
from functools import lru_cache
import csv
from pydantic import BaseModel, Field
import fcntl
import logging
import hashlib
import tempfile
import io
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
import wave
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from difflib import SequenceMatcher
from fractions import Fraction
from pathlib import Path
from threading import RLock, BoundedSemaphore
from zipfile import BadZipFile, ZipFile
from xml.etree import ElementTree as ET

import httpx
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from urllib.parse import urlsplit
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response

import chapters
import cue_notes
import cue_access
import scr_cast
import scr_delivery
import scr_import
import scr_reel
import scr_picture
import scr_workspace
import scr_speakers
import shared_media
import scr_features
import scr_revision
import delivery as delivery_fields
import media_workspace as mw
import document_timing as dt
from document_input import read_document
import speech_additions
import script_sheet
import text_exports
from matching import RATES, align, ask, clock, frame
from script_context import analyse, speaker_name, speaker_prefix

ROOT = Path(os.environ.get('CUE_DATA','/data'))
STATE = Path(os.environ.get('CUE_STATE','/state'))
MOSS = 'http://moss-asr/api/jobs'
app = FastAPI(docs_url=None,redoc_url=None)
pool = ThreadPoolExecutor(max_workers=2)
lock = RLock()
active_review_workers = set()
scr_import_lock = RLock()
scr_import_runs = {}


@app.middleware('http')
async def protect_browser_requests(request: Request, call_next):
    origin = request.headers.get('origin')
    if request.method in ('POST','PATCH','PUT') and origin:
        browser_origin = urlsplit(origin)
        host = request.headers.get('host')
        scheme = browser_origin.scheme
        if cue_access.employee_gateway_tls():
            # Caddy preserves the browser authority in these headers on the mTLS hop.
            host = request.headers.get('x-forwarded-host', host)
            scheme = request.headers.get('x-forwarded-proto', 'https')
        if browser_origin.netloc != host or browser_origin.scheme != scheme:
            return JSONResponse({'detail':'请求来源与台本入口不匹配，请从工作台重新打开页面'}, status_code=403)
    token = scr_features.trial.set(scr_trial(request))
    private_token = scr_features.private_media.set(scr_private_subject(request))
    try:
        response = await call_next(request)
    finally:
        scr_features.private_media.reset(private_token)
        scr_features.trial.reset(token)
    response.headers['Referrer-Policy'] = 'no-referrer'
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['Cache-Control'] = 'no-store'
    return response


app.middleware('http')(cue_access.identify_request)


ROLE_TYPES = ('Role', 'Other', 'Walla')
LEGACY_ROLE_TYPES = {'角色': 'Role', 'NPC': 'Other', '群杂': 'Walla'}


def role_edit_fields(body):
    disposition = body.get('role_disposition', '')
    if disposition in ('non_role', 'unnamed'):
        return dict(role='', role_disposition=disposition), None
    name, kind = body.get('name'), role_type(body.get('role_type'))
    if disposition or not isinstance(name, str) or not name.strip() or len(name) > 200 or kind not in ROLE_TYPES:
        raise ValueError('请填写角色名和类型')
    return dict(role=name.strip(), role_disposition=''), kind


def source_role_field(row):
    source = row.get('source_values', {})
    return (source.get('role', row.get('non_role_field', row.get('role'))) or '').strip()


def non_role_rows(rows, selected):
    """Use the imported role cell even when the review role has been renamed."""
    if selected.get('screen_hint'):
        raise ValueError('独立上屏提示请单独编辑')
    field = source_role_field(selected)
    return [(index, row) for index, row in enumerate(rows)
            if row is selected or (field and not selected.get('added') and not row.get('added')
                                   and row['status'] != 'merged' and not row.get('screen_hint')
                                   and source_role_field(row) == field)]


def mark_non_role(row):
    row['non_role_field'] = source_role_field(row)
    row.pop('speaker_parts', None)
    row.update(role='', role_disposition='non_role', bound_role=True, role_conflict=False, role_edited=True,
               status='excluded', kind='non_dialogue', human_confirmed=False, reason='非台词')


def classify_media_role(job, selected):
    matches = non_role_rows(job['rows'], selected)
    change = dict(workspace=True, label='标为非角色', length=len(job['rows']),
                  settings=copy.deepcopy(job.get('subtitle_settings')),
                  rows=[(index, copy.deepcopy(row)) for index, row in matches])
    if selected.get('added'):
        change['added'] = copy.deepcopy(job['added_subtitles'])
        mark_non_role(selected)
    for _, row in matches:
        mark_non_role(row)
    return change


def classify_document_role(document, selected):
    rows = document['rows']
    catalog = rows + document.get('other_rows', [])
    matches = non_role_rows(catalog, selected)
    removed = {index for index, _ in matches}
    for index, row in matches:
        mark_non_role(row)
        if index < len(rows):
            row['held_interval'] = document['intervals'][index]
            document.setdefault('other_rows', []).append(row)
    kept = [(row, interval) for index, (row, interval) in enumerate(zip(rows, document['intervals']))
            if index not in removed]
    document['rows'] = [row for row, _ in kept]
    document['intervals'] = [interval for _, interval in kept]


def role_type(value):
    if not isinstance(value, str):
        return None
    return LEGACY_ROLE_TYPES.get(value, value)


def recover_sheet_source(job, rows):
    """Recover import metadata only for an exact, whole original dialogue cell."""
    if not job.get('scr_source_type'):
        return
    originals = {r['line']: r for r in job['rows'] if r.get('source_values')}
    for row in rows:
        if row.get('source_values') or row['status']=='merged':
            continue
        original = originals.get(row['line'])
        if original is None:
            continue
        text = original['source_values'].get('text')
        raw = job['lines'][row['line']]
        if not text:
            continue
        start = original.get('a', -1) if scr_features.enhanced_tables() else -1
        if start < 0 or raw[start:start+len(text)] != text:
            start = raw.rfind(text)
        if start < 0 or source_spans(row) != [dict(line=row['line'], a=start, b=start+len(text))]:
            continue
        row['source_values'] = original['source_values'].copy()
        for field in ('section','group','order'):
            if field in original:
                row.setdefault(field,original[field])


def record(key):
    if not re.fullmatch('[0-9a-f]{32}',key) or not (STATE/key).is_file():
        raise HTTPException(404,'找不到任务')
    data=json.loads((STATE/key).read_text())
    if 'role_library' in data:
        data['role_library'] = {name: role_type(kind) for name, kind in data['role_library'].items()}
    cue_notes.migrate(data)
    if data.get('kind')!='document':
        recover_sheet_source(data,data.get('rows',[]))
        # Earlier sheet editors stored an explicitly marked, timed line as pending.
        for row in data.get('rows',[]):
            if (row.get('reason')=='台词待定位确认' and row.get('status')=='review'
                    and row.get('source_values',{}).get('in') and row.get('in') and row.get('out')):
                row.update(human_confirmed=True,status='ready' if row.get('role') else 'review',reason='人工确认')
        # Older single-film drafts added the new first-frame address to each source IN.
        # Normalize the trial view in memory without saving or advancing the revision.
        if scr_features.private_enabled() and data.get('scr_relative_source') and data.get('scr_trial_media'):
            asset = shared_media.trial_movie()
            if (asset and asset['job']==key and asset['reference']==data.get('scr_shared_ref')
                    and data['origin'] != asset['origin']):
                scr_import.anchor_script(data)
        mw.assign_review_lanes(data.get('rows',[]))

    return data


def save(d):
    if d.get('notes_version'):
        cue_notes.migrate(d)
    path = STATE/d['id']
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(d,ensure_ascii=False))
    temp.replace(path)


def probe(path, override, origin, *, require_audio=True, checkpoint=None):
    command = ['ffprobe','-protocol_whitelist','file','-format_whitelist','mov,matroska,webm,avi,wav,mp3,flac,aac,mpeg,mpegts,ogg','-v','error','-show_streams','-show_format','-of','json',str(path)]
    if checkpoint is None:
        stdout = subprocess.run(command, capture_output=True, timeout=60, check=True).stdout
    else:
        deadline = time.monotonic()+60
        with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as process:
            try:
                while True:
                    checkpoint()
                    remaining = deadline-time.monotonic()
                    if remaining <= 0:
                        raise subprocess.TimeoutExpired(command,60)
                    try:
                        stdout, _ = process.communicate(timeout=min(.25, remaining))
                        break
                    except subprocess.TimeoutExpired:
                        continue
                if process.returncode:
                    raise subprocess.CalledProcessError(process.returncode,command)
            finally:
                if process.poll() is None:
                    process.kill()
    meta=json.loads(stdout)
    streams=meta['streams']
    if require_audio and not any(s['codec_type']=='audio' for s in streams):
        raise ValueError('素材没有音轨')
    video=next((s for s in streams if s['codec_type']=='video' and not s.get('disposition',{}).get('attached_pic')),{})
    rate=Fraction(override or video.get('avg_frame_rate','25'))
    if rate not in RATES:
        raise ValueError('请指定与配音工程一致的帧率')
    embedded=next((s.get('tags',{}).get('timecode') for s in [video,*streams,meta['format']] if s.get('tags',{}).get('timecode')),None)
    origin=origin or embedded or '00:00:00:00'
    drop=';' in origin
    if drop and rate!=Fraction(30000,1001):
        raise ValueError('丢帧地址须使用 29.97 fps')
    frame(origin,rate,drop)
    duration=float(meta['format']['duration'])
    if not 0 < duration < 86400:
        raise ValueError('时长须在一卷时间码范围内')
    return str(rate),origin,duration


def match_once(key,instructions,data,*,recover_format=False):
    """Resume completed Luna batches without repeating a metered request."""
    directory=STATE/(key+'.luna')
    directory.mkdir(mode=0o700,exist_ok=True)
    path=directory/(str(min(data['script']))+'.json')
    fingerprint=hashlib.sha256(json.dumps([instructions,data],ensure_ascii=False,
                                          sort_keys=True).encode()).hexdigest()
    if recover_format:
        legacy = json.loads(path.read_text()) if path.exists() else {}
        if legacy.get('signature') != fingerprint:
            path = directory / (fingerprint + '.json')
    try:
        marker=path.open('x')
    except FileExistsError:
        cached=json.loads(path.read_text())
        if recover_format and cached.get('invalid_format') and cached.get('signature') == fingerprint:
            raise scr_reel.InvalidMatchFormat()
        if cached.get('signature')!=fingerprint or 'answer' not in cached:
            raise ValueError('上次匹配请求尚待核实，已暂停以避免重复计费')
        return cached['answer']
    with marker:
        json.dump({'signature':fingerprint},marker)
    try:
        answer=ask(instructions,data)
    except json.JSONDecodeError:
        if not recover_format:
            raise
        answer=None
    if recover_format and not (isinstance(answer,dict) and isinstance(answer.get('lines'),list)
                               and all(isinstance(row,dict) for row in answer['lines'])):
        scr_reel.put(path,{'signature':fingerprint,'invalid_format':True})
        raise scr_reel.InvalidMatchFormat()
    tmp=path.with_suffix('.tmp')
    tmp.write_text(json.dumps({'signature':fingerprint,'answer':answer},ensure_ascii=False))
    tmp.replace(path)
    return answer


def historical_transcript(key, digest, size):
    # Earlier projects have successful MOSS results but no content fingerprint.
    for path in STATE.iterdir():
        if path.name == key or not re.fullmatch('[a-f0-9]{32}',path.name):
            continue
        prior = record(path.name)
        if prior.get('status') != '待校对' or not prior.get('moss_id') or not isinstance(prior.get('segments'),list):
            continue
        if 'media' not in prior:
            continue
        fingerprint = prior.get('media_sha256')
        if fingerprint is None:
            source = shared_media.draft_path(ROOT, prior)
            try:
                if source.stat().st_size != size:
                    continue
                with source.open('rb') as stream:
                    fingerprint=hashlib.file_digest(stream,'sha256').hexdigest()
            except (FileNotFoundError, PermissionError):
                continue
        if fingerprint == digest:
            return dict(sha256=digest,moss_id=prior['moss_id'],segments=prior['segments'])
    return None


class ReviewTranscriptionUnavailable(ValueError):
    pass


def transcribe(key, d, checkpoint=save, check_active=None):
    media = shared_media.draft_path(ROOT, d)
    digest = d.get('media_sha256')
    if not digest:
        with media.open('rb') as src:
            digest = hashlib.file_digest(src,'sha256').hexdigest()
        d['media_sha256'] = digest
    cache = STATE/'moss-default-v1'
    cache.mkdir(mode=0o700,exist_ok=True)
    entry = cache/(digest+'.json')
    with (cache/(digest+'.lock')).open('a') as guard:
        fcntl.flock(guard, fcntl.LOCK_EX)
        if entry.exists():
            try:
                hit=json.loads(entry.read_text())
                if hit['sha256']==digest and isinstance(hit['segments'],list):
                    d['moss_id'] = hit['moss_id']
                    if hit['segments'] or not d.get('allow_raw_transcript'):
                        d.update(segments=hit['segments'],asr_source='cache')
                        return
            except (ValueError, KeyError, TypeError):
                pass
        prior = historical_transcript(key, digest, media.stat().st_size)
        if prior is not None and (prior['segments'] or not d.get('allow_raw_transcript')):
            temp=entry.with_suffix('.tmp')
            temp.write_text(json.dumps(prior,ensure_ascii=False))
            temp.replace(entry)
            d.update(segments=prior['segments'],moss_id=prior['moss_id'],asr_source='prior_job')
            return
        with httpx.Client(timeout=300) as c:
            if 'moss_id' not in d:
                d['status']='MOSS 转写中'
                checkpoint(d)
                with tempfile.TemporaryDirectory(prefix='scr-transcribe-') as temp:
                    source=media
                    if d.get('scr_source_media_kind')=='video':
                        source=Path(temp)/'original-dialogue.wav'
                        scr_reel.extract_audio(media,source,0,d['duration'])
                    with source.open('rb') as f:
                        r=c.post(MOSS,files={'file':(source.name,f)})
                r.raise_for_status()
                d['moss_id']=r.json()['id']
                checkpoint(d)
            url=MOSS+'/'+d['moss_id']
            published_segments = None
            waiting = False
            for poll in range(7200):
                if check_active:check_active()
                r=c.get(url)
                r.raise_for_status()
                job = r.json()
                state = job['status']
                stale = scr_reel.waiting_for_model(job)
                if stale != waiting and checkpoint is not save:
                    checkpoint(dict(d, asr_waiting=stale))
                waiting = stale
                if state in ('done','waiting_review'):
                    break
                # Some MOSS workers keep reporting postprocessing after publishing the final segments.
                if state=='postprocessing' and d.get('allow_raw_transcript') and poll%15==14:
                    artifact=c.get(url+'/download',params={'kind':'json'})
                    if artifact.is_success:
                        try:
                            published_segments=artifact.json()
                        except ValueError:
                            published_segments=None
                        if isinstance(published_segments,list) and published_segments:
                            break
                        published_segments=None
                if d.get('resume_long_review') and state in ('failed','cancelled'):
                    raise ReviewTranscriptionUnavailable('长录音转为分段识别')
                if state in ('failed','cancelled'):
                    raise ValueError('MOSS 转写失败')
                time.sleep(2)
            else:
                raise ValueError('等待 MOSS 超时')
            segments=published_segments
            if segments is None:
                r=c.get(url+'/segments')
                r.raise_for_status()
                segments=r.json()['segments']
            if not segments and d.get('allow_raw_transcript'):
                raw=c.get(url+'/download',params={'kind':'transcript'})
                raw.raise_for_status()
                segments=scr_import.raw_asr_segments(raw.text,d['duration'])
        temp=entry.with_suffix('.tmp')
        temp.write_text(json.dumps(dict(sha256=digest,segments=segments,moss_id=d['moss_id']),ensure_ascii=False))
        temp.replace(entry)
        d.update(segments=segments,asr_source='moss')


def process(key):
    d=record(key)
    previous=copy.deepcopy(d) if d.get('rows') else None
    try:
        transcribe(key,d)
        d['status']='Luna 匹配中'
        save(d)
        rate=Fraction(d['rate'])
        drop=';' in d['origin']
        rows=align(d['lines'],d['segments'],rate,drop,frame(d['origin'],rate,drop),
                   call=lambda prompt,data: match_once(key,prompt,data), semantic_guidance=d.get('match_policy',0)>=2, performance=d.get('match_policy',0)>=3, narrow=d.get('match_policy',0)>=4)
        for row in rows:
            if row['status']=='ready':
                try:
                    validate_range(d,row)
                except ValueError:
                    row.update(status='review',reason='时间范围需核对')
        delivery_fields.keep_director_notes(d.get('rows',[]),rows)
        d.update(rows=rows,status='待校对',revision=d.get('revision',0)+1)
    except Exception as exc:
        if previous:
            previous['error']='重新匹配未完成，保留原有校对结果'
            save(previous);return
        d.update(status='失败',error=str(exc) if isinstance(exc,ValueError) else '依赖服务未完成处理（'+type(exc).__name__+'）')
    save(d)
    if d['status']=='待校对':
        try:
            start_chapters(d)
        except (ValueError,OSError,HTTPException):
            logging.warning('段落总结暂不可用，保留转写稿，可手动重试')


def scr_cache_root():
    value = os.environ.get('CUE_SCR_ANALYSIS_CACHE')
    return Path(value) if value else None


def scr_media_cache(draft, kind, *, write=False):
    key = draft['id']
    generation = draft.get('scr_media_generation')
    name = key + ('-' + generation if generation else '')
    legacy = STATE / (name + '.' + kind)
    root = scr_cache_root()
    if root is None:
        return legacy
    if not re.fullmatch(r'[a-f0-9]{32}',key) or generation and not re.fullmatch(r'[a-f0-9]{16,64}',generation):
        raise ValueError('台本分析缓存标识无效')
    project = draft.get('scr_cache_project') or key
    if not re.fullmatch(r'[a-f0-9]{32}|[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}',project):
        raise ValueError('台本分析缓存项目标识无效')
    current = root / project / legacy.name
    if not write:
        return current if current.exists() else legacy
    with lock:
        try:
            if not root.is_dir() or shutil.disk_usage(root).free < 2 * 1024**3:
                raise OSError('SCR NAS cache unavailable')
            current.parent.mkdir(exist_ok=True,mode=0o750)
            if not current.exists() and legacy.exists():
                # Carry forward only resumable analysis metadata. Never move the
                # historical state or copy any of the original project media.
                if legacy.is_file() and kind=='chapters':
                    scr_reel.put(current,chapters.read(legacy))
                elif legacy.is_dir() and kind in ('asr-parts','translations'):
                    with tempfile.TemporaryDirectory(prefix='.resume-',dir=current.parent) as tmp:
                        seed=Path(tmp)/'seed'
                        def ignore(_directory,names):
                            return [n for n in names if not (re.fullmatch(r'R[0-9]+',n) or n.endswith(('.json','.split')))]
                        shutil.copytree(legacy,seed,ignore=ignore,symlinks=True)
                        if any(path.is_symlink() for path in seed.rglob('*')):
                            raise OSError('invalid legacy cache link')
                        seed.rename(current)
        except OSError as exc:
            raise ValueError('NAS 分析缓存暂不可写或剩余空间不足，请稍后重试。') from exc
    return current


def start_chapters(d):
    path=scr_media_cache(d,'chapters',write=True)
    return chapters.start(path, shared_media.draft_path(ROOT,d), d)


def proposal_path(key):
    return STATE/(key+'.scr-next')


def stage_scr(old,new,reason):
    path=proposal_path(old['id'])
    if path.exists():
        raise HTTPException(409,'已有候选稿，请先查看差异或保留原稿')
    cue_notes.migrate(new)
    scr_revision.mark(new,old,reason)
    scr_reel.put(path,new)
    if new.get('media'):
        pool.submit(process_scr_media,old['id'],True)


def process_scr_media(key, proposal=False):
    def read():
        return scr_revision.proposal(proposal_path(key)) if proposal else record(key)
    def write(data):
        if proposal:scr_reel.put(proposal_path(key),data)
        else:save(data)

    def checkpoint(working):
        with lock:
            latest = read()
            latest['scr_analysis'] = 'transcribing'
            if 'asr_waiting' in working:
                latest['scr_analysis_message'] = scr_reel.WAIT_MESSAGE if working['asr_waiting'] else '正在识别对白'
            if working.get('moss_id'):
                latest['moss_id'] = working['moss_id']
            write(latest)

    with lock:
        draft = read()
        revision = draft['revision']
    reuse=bool(draft.get('scr_reuse') and draft.get('segments'))
    changed=set(draft['scr_changed']) if reuse and 'scr_changed' in draft else None
    steps = [] if reuse else ['transcribe']
    def progress(phase, message):
        with lock:
            latest=read()
            if (latest.get('scr_analysis_message'), latest.get('scr_analysis_phase')) != (message, phase) or latest.get('scr_analysis') != 'transcribing':
                latest.update(scr_analysis='transcribing',scr_analysis_message=message, scr_analysis_at=time.time(),
                              scr_analysis_phase=phase,scr_analysis_steps=steps)
                write(latest)

    error = None
    candidates = []
    indices=[]
    rate, drop, offset = dt.base(draft)
    try:
        foreign=draft.get('scr_scenario')=='foreign'
        source_intervals = scr_import.source_intervals(draft)
        use_original_time = draft.get('scr_source_mode') != 'untimed'
        heads,contexts={},{}
        if not foreign:
            _,heads,contexts,_=analyse(draft.get('lines',[]),manual=draft.get('heading_names'))
        speakers=[]
        transcript = draft.get('scr_media_only') and draft.get('scr_scenario') == 'video'
        for i,row in enumerate([] if transcript else draft['rows']):
            if changed is not None and i not in changed:continue
            if proposal and scr_revision.protected(row):continue
            line=row.get('line')
            if legacy_heading(row,heads) or (line in heads and row.get('reason')=='角色标题'):continue
            if use_original_time and (not foreign or draft.get('scr_fixed_script')):
                at = scr_import.source_frame(row.get('source_values',{}).get('in'),rate,drop,
                                              scr_import.sheet_origin(draft, offset))
                if at is not None and not 0<=at<draft['duration']*rate:continue
            if row.get('role') in ('画面字幕','上屏字幕','片头字幕'):continue
            context=contexts.get(line,{})
            speaker=row.get('role','')
            if (context.get('role') and context.get('heading_line') in heads
                    and inherited_speaker(row)):
                speaker=context['role']
            speakers.append(speaker)
            indices.append(i)
        originals = [draft['rows'][i].get('subtitle_text','') for i in indices]
        translate=not reuse or any(not s.get('zh') for s in draft.get('segments',[]))
        if foreign and translate:steps.append('translate')
        if originals:steps.append('match')
        steps.append('save')
        if not reuse:
            source_kind=None
            if transcript and not draft.get('scr_reel_sources'):
                source_kind=scr_speakers.media(ROOT,draft)[2]
                draft['scr_source_media_kind']=source_kind
            messages={'video':'正在从视频提取原声','audio':'正在识别纯音频对白'}
            progress('transcribe',messages.get(source_kind,'正在准备原声识别'))
        draft['allow_raw_transcript'] = True
        if reuse:pass
        elif draft.get('scr_reel_sources'):
            def source(part):
                try:
                    return shared_media.draft_path(ROOT,part)
                except HTTPException as exc:
                    raise ValueError(part['label']+' 素材已变更或暂不可读，请核对分配') from exc
            draft['segments']=scr_series.recognize(draft,scr_media_cache(draft,'asr-parts',write=True),
                lambda path,length,folder,report:scr_reel.transcribe_chunks(path,length,folder,MOSS,report),
                source,progress)
        elif draft['duration']>90:
            draft['segments']=scr_reel.transcribe_chunks(shared_media.draft_path(ROOT, draft),draft['duration'],
                scr_media_cache(draft, 'asr-parts',write=True),MOSS,lambda message:progress('transcribe',message))
        else:
            transcribe(key,draft,checkpoint)
        if draft.get('scr_media_only') and draft.get('scr_scenario')=='video':
            # Validate before writing any generated lines. Never invent timing for a lyric.
            voiced = [(i,seg) for i,seg in enumerate(draft['segments'],1) if (seg.get('text') or '').strip()]
            if not voiced:
                raise ValueError('未识别到台词或歌词，请核对音轨后重试')
            for number,seg in voiced:
                start,end=seg.get('start'),seg.get('end')
                if (not all(isinstance(t,(float,int)) and 0<=t<=float(draft['duration'])+0.5/float(rate) for t in (start,end))
                        or not round(start*rate)<round(end*rate)<=round(draft['duration']*rate)):
                    raise ValueError(f'原声第 {number} 段起止时间无效，请核对音轨后重试')
        if not draft['segments']:
            raise ValueError('没有识别到对白，请核对所选音轨')
        if not foreign and draft.get('scr_detect_scenario') and scr_import.project_scenario(draft)=='foreign':
            foreign=True
            steps.insert(1,'translate')
        if foreign and translate:
            progress('translate', '正在准备翻译原声')
            scr_reel.translate(draft['segments'],scr_media_cache(draft, 'translations',write=True),ask,
                               lambda message:progress('translate',message))
        if originals:
            progress('match', '正在准备对照台本')
            def match(prompt,data):
                progress('match',f"正在对照台本 · {min(data['script'])+1}/{len(originals)} 句")
                instructions=prompt+('\n译制片可按原声译文和上下文匹配，不改写导演台词。' if foreign else
                    '\n中文配音按大意判断。核心事实和意图一致且对应时段唯一就给 certain=true，允许同义改写、语序变化、称呼及非关键细节省略。否定、数量、对象冲突或多处均可能则给 false。')
                return scr_reel.match_batches(data,lambda batch:match_once(key,instructions,batch,recover_format=True))
            speech=[{**s,'original':s['text'],'text':s.get('zh') or s['text']} for s in draft['segments']]
            references = None
            if foreign:
                references = []
                for i in indices:
                    interval = source_intervals.get(i)
                    start = interval[0] if interval else None
                    references.append(dict(role=draft['rows'][i].get('role',''),seconds=None if start is None else float(start/rate)))
            def correlate(lines,segments,anchors,roles):
                return align(lines,segments,rate,drop,offset,performance=True,call=match,references=anchors,script_speakers=roles)
            roles=None if foreign else speakers
            if draft.get('scr_reel_sources'):
                candidates=scr_series.match(draft,indices,originals,speech,references,roles,correlate)
            else:
                candidates=correlate(originals,speech,references,roles)
        progress('save', '正在保存逐句时间码' if transcript else '正在保存对照结果')
    except (ValueError, OSError, httpx.HTTPError, HTTPException, KeyError, TypeError, IndexError,subprocess.SubprocessError) as exc:
        error=str(exc)[:220] if isinstance(exc,ValueError) else '对白分析中断（'+type(exc).__name__+'），可继续处理。'
    with lock:
        latest = read()
        if latest.get('media_sha256')!=draft.get('media_sha256'):
            return
        if latest.get('scr_confirmed',{}).get('revision')!=latest['revision']:
            if latest.pop('scr_detect_scenario',False) and foreign:
                latest['scr_scenario']='foreign'
            if not error and draft.get('segments'):
                latest['segments'] = draft['segments']
                if transcript and draft.get('scr_source_media_kind'):
                    latest['scr_source_media_kind']=draft['scr_source_media_kind']
            if not error and latest.get('scr_media_only') and not latest['rows']:
                video_only=latest.get('scr_scenario')=='video'
                for index,segment in enumerate(draft.get('segments',[])):
                    text = (segment.get('text') or '').strip()
                    if not text:continue
                    line = len(latest['lines'])
                    latest['lines'].append(text)
                    latest['rows'].append(dict(line=line,a=0,b=len(text),order=line,role='' if video_only else (segment.get('speaker') or ''),
                        **({'subtitle_group':'对白','transcript_line':True} if video_only else {}),subtitle_text=segment.get('zh') or text,status='review',reason='MOSS 原声转写，待导演核对',group='对白',section='',
                        ids=[index],cue_id=uuid.uuid5(uuid.UUID(key),'transcript:'+str(index)).hex,
                        **{'in':clock(offset+round(segment['start']*rate),rate,drop),
                           'out':clock(offset+round(segment['end']*rate),rate,drop)}))
                if latest['rows']:latest['groups']=['对白']
            current_by_id={row.get('cue_id'):row for row in latest['rows'] if row.get('cue_id')}
            for candidate in candidates:
                before=draft['rows'][indices[candidate['line']]]
                row=current_by_id.get(before.get('cue_id'))
                if row is None or (latest['revision']!=revision and row!=before):
                    continue
                if (row.get('human_confirmed') or row.get('timing_edit') or row.get('words_edited') or
                        row.get('foreign_review_kept_time') or row.get('spans') or row.get('kind') or row['status'] in ('excluded','merged')
                        or row.get('reason')=='台词待定位确认'):
                    continue
                if not foreign and inherited_speaker(row) and speakers[candidate['line']]:
                    row['role']=speakers[candidate['line']]
                if foreign and candidate['status']=='ready':
                    timing = foreign_speech_timecodes(draft,foreign_linked_speech(draft,candidate))
                    if timing:
                        row.update(timing,status='ready',reason='对白语义匹配 · 已对齐原声',ids=candidate['ids'])
                        continue
                anchor = source_intervals.get(indices[candidate['line']])
                if not foreign and anchor and not row.get('in'):
                    row.update({'in': clock(offset + anchor[0], rate, drop), 'out': clock(offset + anchor[1], rate, drop)})
                if foreign and anchor:
                    first, last = anchor
                    overlap = [i for i in candidate['ids'] if
                               draft['segments'][i]['start'] * rate < last and draft['segments'][i]['end'] * rate > first]
                    reason = '原声时段不可用，待核对' if candidate['status']=='ready' else candidate['reason']
                    row.update({'in': clock(offset + first, rate, drop), 'out': clock(offset + last, rate, drop),
                                'status':'review', 'reason':reason, 'ids':overlap})
                    continue
                if foreign and candidate['status']=='ready':
                    row.update(status='review',reason='原声时段不可用，待核对',ids=[])
                    continue
                if not candidate.get('in') or not candidate.get('out'):
                    if foreign:
                        row.update(status='review', reason=candidate['reason'], ids=[])
                        row.pop('in', None)
                        row.pop('out', None)
                    continue
                timing = {k:candidate[k] for k in ('in','out','ids')}
                try:
                    validate_range(latest,timing)
                except ValueError:
                    continue
                if foreign:
                    row.update(timing, status=candidate['status'], reason=candidate['reason'])
                elif row.get('in') and not row.get('scr_match_automatic') and row.get('reason')!='对白分析候选，待导演核对':
                    if (anchor and candidate['status']=='ready' and timing['ids']
                            and row.get('reason','').startswith('原台本')
                            and all(draft['segments'][k]['start']*rate < anchor[1]
                                    and draft['segments'][k]['end']*rate > anchor[0] for k in timing['ids'])):
                        row.update(status='ready',reason='对白语义匹配',ids=timing['ids'])
                    elif not row.get('ids'):row['ids']=timing['ids']
                else:
                    reliable = candidate['status']=='ready' and bool(candidate['ids'])
                    reason = '对白语义匹配' if reliable else (candidate['reason'] or '对白分析候选，待导演核对')
                    row.update(timing,status='ready' if reliable else 'review',reason=reason,scr_match_automatic=True)
            latest['revision'] += 1
        elif not error:
            error = '分析期间台本已更新，保留人工修改。'
        if not proposal:
            latest.pop('scr_reuse', None)
        latest.update(scr_analysis='failed' if error else 'ready',scr_analysis_message=error, scr_analysis_at=time.time())
        write(latest)
    if not error and not proposal and latest.get('scr_scenario')=='video':
        try:
            start_chapters(latest)
        except (ValueError,OSError,HTTPException):
            logging.warning('段落总结暂不可用，保留转写稿，可手动重试')


@app.get('/api/jobs/{key}/dialogue-analysis')
def dialogue_analysis(key:str):
    draft=record(key)
    state = {k:draft.get(k) for k in ('scr_analysis','scr_analysis_message','scr_analysis_at',
                                    'scr_analysis_phase','scr_analysis_steps','scr_scenario','revision')}
    if scr_features.trial.get():
        state['segment_count'] = len(draft.get('segments', []))
        state.update(scr_import.match_counts(draft))
    return state


def transcript_transition(request, draft, project):
    if (not project or not scr_trial(request) or not draft.get('media')
            or not draft.get('scr_media_only') or draft.get('scr_scenario') == 'video'):
        return False
    explicit = read_workflow(project)['type']
    if explicit:
        return explicit == 'video'
    members = {r['id']:r for r in scr_workspace.iam(request, '/v1/scr-workspace')}
    parent = members.get(project, {}).get('parent_id')
    return bool(parent and read_workflow(parent)['type'] == 'video')


def activate_transcript(draft, key):
    # Change the workflow of the generated draft, preserving stable cue IDs, words and timings.
    # Legacy drafts wrote the ASR speaker tag directly into their role column.
    prior = scr_revision.proposal(proposal_path(key))
    archive = None
    if prior:
        if prior.get('scr_scenario') == 'video' or prior.get('scr_analysis') not in ('ready','failed'):
            raise HTTPException(409,'已有候选稿，请先核对')
        archive = STATE/(key+'.prior-workflow-'+uuid.uuid4().hex)
    backup = STATE/(key+'.before-transcript-'+str(draft['revision']))
    if not backup.exists():
        scr_reel.put(backup, json.loads((STATE/key).read_bytes()))
    for row in draft['rows']:
        ids = row.get('ids') or []
        if not row.get('source_values') and row.get('in') and row.get('out'):
            row.update(transcript_line=True,subtitle_group='对白')
        if (len(ids)==1 and 0 <= ids[0]<len(draft.get('segments', [])) and row.get('role')
                and row['role']==draft['segments'][ids[0]].get('speaker')
                and not any(row.get(f) for f in ('bound_role','role_edited','human_confirmed'))):
            row['role']=''
    draft.update(scr_reuse=bool(draft.get('segments')),revision=draft['revision']+1)
    path=proposal_path(key)
    if archive:
        path.rename(archive)
    try:
        save(draft)
    except Exception:
        if archive:
            archive.rename(path)
        raise


@app.post('/api/jobs/{key}/dialogue-analysis')
def analyze_existing(key:str,body:dict,request:Request):
    if not scr_workspace.enabled() or request.state.scr_role=='reader':raise HTTPException(403)
    scenario=body.get('scenario','original')
    if scenario not in ('original','foreign','video'):raise HTTPException(422,'请选择项目类型')
    scope = getattr(request.state,'scr_delivery',{})
    transition = scenario=='video' and transcript_transition(request, record(key), scope.get('project'))
    with lock:
        draft=record(key)
        transition = transition and draft.get('scr_scenario')!='video' and draft.get('scr_media_only')
        if not transition and (scenario=='video')!=(draft.get('scr_scenario')=='video'):
            raise HTTPException(422,'音视频转文档须沿用原有分析类型')
        if not draft.get('media'):raise HTTPException(422,'请先导入音频或视频')
        if draft.get('scr_analysis') in ('queued','transcribing'):return dialogue_analysis(key)
        if not transition and scr_trial(request) and proposal_path(key).exists():
            raise HTTPException(409,'已有候选稿，请先核对')
        if body.get('revision')!=draft['revision']:raise HTTPException(409,'台本已更新，请刷新后重试')
        if draft.get('scr_confirmed',{}).get('revision')==draft['revision']:raise HTTPException(409,'请在工作稿上识别原声')
        if draft.get('scr_analysis')=='failed' and draft.get('duration',0)<=90:
            draft.pop('moss_id',None)
        if scr_trial(request):
            draft['scr_scenario_explicit']=True
            draft.pop('scr_detect_scenario',None)
        draft.update(scr_analysis='queued',scr_scenario=scenario,scr_analysis_message='等待识别原声', scr_analysis_at=time.time())
        if transition:
            if scope.get('submitted') is not None:
                raise HTTPException(409,'该稿已交接，请在新的工作稿中转文档')
            activate_transcript(draft,key)
            pool.submit(process_scr_media,key)
            return dict(scr_analysis='queued',transcript_activated=True)
        if (scr_trial(request) and scenario=='video' and draft.get('scr_media_only')
                and draft.get('segments') and body.get('force') is not True):
            if scope.get('submitted') is not None:
                raise HTTPException(409,'该稿已交接，请在新的工作稿中转文档')
            draft['scr_reuse']=True
            save(draft)
            pool.submit(process_scr_media,key)
            return dict(scr_analysis='queued')
        if scr_trial(request) and draft.get('segments'):
            if scope.get('submitted') is not None:
                raise HTTPException(409,'该稿已交接，未替换工作稿')
            fresh=body.get('force') is True
            if fresh:
                if draft.get('scr_reference_corrections') or draft.get('speech_decisions') or draft.get('scr_media_only'):
                    raise HTTPException(409,'原声已有人工修改，请使用重新匹配保留修改')
                draft.pop('moss_id',None)
                draft.update(segments=[],scr_media_generation=uuid.uuid4().hex)
                for row in draft['rows']:row['ids']=[]
            draft['scr_reuse']=not fresh
            stage_scr(draft,draft,'重新识别原声并匹配' if fresh else '使用已有原声重新匹配')
            return dict(scr_analysis='queued',candidate=True)
        save(draft);pool.submit(process_scr_media,key)
        return dialogue_analysis(key)


@app.on_event('startup')
def resume():
    cache_root=scr_cache_root()
    if cache_root is not None and not cache_root.is_dir():
        raise RuntimeError('SCR 独立 NAS 分析缓存未挂载')
    episode_dispatch.recover()
    if os.environ.get('SCR_AUTO_ASSIGNMENT')=='1' and not scr_workspace.session_login() and cue_access.employee_gateway_tls():
        from threading import Thread
        Thread(target=watch_assignments,name='scr-assignments',daemon=True).start()
    for path in STATE.glob('*.scr-next'):
        candidate=scr_revision.proposal(path)
        if candidate.get('scr_analysis') in ('queued','transcribing'):
            pool.submit(process_scr_media,candidate['id'],True)
    chapter_paths=list(STATE.glob('*.chapters'))
    if cache_root is not None:
        chapter_paths.extend(cache_root.glob('*/*.chapters'))
    for path in chapter_paths:
        result=chapters.read(path)
        if result['status']=='running':
            result.update(status='failed',error='总结已中断，可从未完成段落继续。')
            chapters.write(path,result)
    for p in STATE.glob('*'):
        if re.fullmatch('[a-f0-9]{32}',p.name):
            d=record(p.name)
            if d.get('scr_analysis')=='queued' or (d.get('scr_analysis')=='transcribing' and (d.get('moss_id') or d.get('duration',0)>90)):
                pool.submit(process_scr_media,p.name)
            elif d.get('scr_analysis')=='transcribing':
                d.update(scr_analysis='failed',scr_analysis_message='服务在转写提交期间中断，可继续人工对本。')
                save(d)
            returning = d.get('scr_delivery_flow',{}).get('return')
            if returning and (returning['status']=='queued' or
                              (returning['status']=='transcribing' and (returning.get('moss_id') or returning.get('chunked')))):
                pool.submit(process_return,p.name,returning['id'])
            elif returning and returning['status']=='transcribing':
                returning.update(status='failed',message='转写提交期间服务中断，请核对后重新回交。')
                save(d)
            if d['status']=='待转写':
                pool.submit(process,p.name)
            elif d['status'] in ('MOSS 转写中','Luna 匹配中'):
                if d.get('moss_id'):
                    pool.submit(process,p.name)
                else:
                    d.update(status='失败',error='提交转写期间服务中断，请核对后重试')
                    save(d)


@app.get('/manuscript.js')
def manuscript_script():
    return FileResponse(Path(__file__).with_name('manuscript.js'),media_type='application/javascript')


def scr_trial(request):
    if os.environ.get('SCR_WORKSPACE_RELEASE') not in ('0.10.35','0.10.36'):
        return scr_private_subject(request)
    subject = getattr(request.state, 'author', '') or ''
    return bool(cue_access.employee_gateway_tls() and subject.startswith('iam:') and subject[4:].strip())


def scr_private_subject(request):
    """Only accept the verified employee identity set by the existing mTLS middleware."""
    subject = getattr(request.state, 'author', '')
    digest = os.environ.get('SCR_TRIAL_SUBJECT_SHA256', '')
    return bool(cue_access.employee_gateway_tls() and subject.startswith('iam:')
                and digest and hashlib.sha256(subject.encode()).hexdigest() == digest)


def scr_asset(request, name):
    site = Path(__file__).parent
    return (site / 'trial21412' if scr_trial(request) else site) / name


@app.get('/scr-speaker-review.js')
def speaker_review_script():
    return FileResponse(Path(__file__).with_name('scr-speaker-review.js'),media_type='application/javascript')


@app.get('/cue-tools.js')
def cue_tools(request: Request):
    return FileResponse(scr_asset(request, 'cue-tools.js'),media_type='application/javascript')


@app.get('/batch.js')
def batch_script():
    return FileResponse(Path(__file__).with_name('batch.js'),media_type='application/javascript')


@app.get('/workbench-preview.js')
def workbench_preview_script():
    return FileResponse(Path(__file__).with_name('workbench-preview.js'), media_type='text/javascript')


def workbench_preview_call(action, body):
    origin = os.environ.get('CUE_WORKBENCH_PREVIEW_IAM')
    if not origin or not shared_history_enabled():
        raise HTTPException(404, '台本联测入口未启用')
    try:
        response = httpx.post(origin + '/v1/scr-preview/' + action, json=body, timeout=12, trust_env=False)
        result = response.json()
    except (httpx.HTTPError, ValueError):
        raise HTTPException(502, '测试账号服务暂不可用，请重试')
    if not response.is_success:
        raise HTTPException(response.status_code, result.get('message', '台本联测未完成'))
    return result


@app.post('/api/workbench-preview/exchange')
def workbench_preview_exchange(body: dict):
    context = workbench_preview_call('exchange', {'token': body.get('token')})
    job = context['job']
    with lock:
        if not (STATE / job).exists():
            seed = UploadFile(io.BytesIO('小林：这是联测用的虚构台词。\n小周：已经收到，请检查时间码。'.encode()), filename='联测样本.txt')
            create_document(job, seed, '25', '01:00:00:00', 'auto', 220)
        data = record(job)
        context['submitted'] = data.get('submitted_revision')
    return context


@app.post('/api/workbench-preview/submit')
def workbench_preview_submit(body: dict):
    token, revision = body.get('token'), body.get('revision')
    context = workbench_preview_call('inspect', {'token': token})
    job = context['job']
    if body.get('job') != job or type(revision) is not int or revision < 0:
        raise HTTPException(409, '此审校稿与选中的项目或任务不一致')
    script = frozen_workbench_script(job, revision, synthetic=True)
    return workbench_preview_call('submit', dict(token=token, script=script))


def frozen_workbench_script(job, revision, *, synthetic):
    return recording_script(read_submission(job, revision), synthetic=synthetic)


def recording_script(snapshot, *, synthetic):
    layout = [['time'], ['role'], ['text'], ['note', 'work_note']] if snapshot.get('rec_work_notes') else None
    export = render_export(snapshot, 'json', layout=snapshot.get('rec_columns',layout), submitted=True,
                           private_notes=snapshot.get('rec_work_notes'), rec_screen_text=snapshot.get('rec_screen_text', False))
    script = {field: export[field] for field in ('frame_rate', 'characters', 'delivery_table', 'normalized_document', 'source_timeline')}
    script.update(synthetic=synthetic, cues=[], review_edition={'job': snapshot['id'], 'revision': snapshot['revision']})
    for cue in export['cues'] + export['unplaced_cues']:
        fields = {key: value for key, value in cue.items() if key in
                  ('character', 'text', 'reel', 'in', 'out', 'recording_note', 'source_row', 'section') and value is not None}
        fields['id'] = cue['cue_id']
        if cue.get('work_note'):
            if snapshot.get('signed_work_notes'):
                fields['scr_note'] = cue['work_note']
            else:
                fields['recording_note'] = '\n'.join(dict.fromkeys(filter(None, (fields.get('recording_note'), cue['work_note']))))
                if len(fields['recording_note']) > 1400:
                    raise HTTPException(422,'交接备注超过 1400 字，请缩短备注')
        if 'in' not in fields or 'out' not in fields:
            fields.update(timing_unresolved=True, reel='待核对', source_timecode='')
            fields['in'] = '00:00:00:00'
            fields.pop('out', None)
        script['cues'].append(fields)
        if cue['cue_id'] in snapshot.get('scr_cue_revisions',{}):
            fields['revision'] = snapshot['scr_cue_revisions'][cue['cue_id']]
    if scr_features.enhanced_tables() and snapshot.get('scr_books'):
        labels={r.get('cue_id'):r.get('source_reel') for r in snapshot['rows']}
        for cue in script['cues']:
            if not cue.get('timing_unresolved'):
                cue['reel']=labels.get(cue['id']) or 'R'+str(int(cue['in'][:2]))
        script['source_timeline']=False
    if snapshot.get('scr_cast'):
        cue_ids = {cue['id'] for cue in script['cues']}
        role_names = {role['name'] for role in script['characters'] if not role.get('is_subtitle')}
        assignments = []
        for key,row in scr_cast.active_bindings(snapshot['scr_cast']).items():
            if row['casting']!='已确认' or (row['role'] and row['role'] not in role_names):
                continue
            assigned = row['cues']
            if snapshot.get('confirmed_content_only') and assigned:
                # A role can span approved and still-pending lines in one binding.
                assigned = [ref for ref in assigned if ref in cue_ids]
                if not assigned:continue
            elif not set(assigned)<=cue_ids:
                raise HTTPException(409,'有已确认的选角引用变更过的台词，请回到选角表核对')
            fields = ('role','actor','scene','cues','planned') if snapshot.get('scr_schedule_package') else ('role','actor','scene','cues')
            entry = dict(id=key,**{field:row[field] for field in fields})
            entry['cues'] = assigned
            if 'planned' in entry and row.get('schedule_note'):
                entry['planned'] = ' · '.join(filter(None,(entry['planned'],row['schedule_note'])))
            assignments.append(entry)
        if assignments:
            script['scr_assignments'] = assignments
    if snapshot.get('scr_retake'):
        script['scr_retake'] = snapshot['scr_retake']
    elif snapshot.get('scr_confirmed',{}).get('cues'):
        script['scr_recording_range'] = snapshot['scr_confirmed']['cues']
    return script


@app.get('/')
def home(request: Request):
    if not scr_workspace.enabled():
        return FileResponse(Path(__file__).with_name('index.html'))
    page = scr_asset(request, 'scr-workspace.html').read_text()
    mode = 'demo' if scr_workspace.preview() and os.environ.get('CUE_SCR_DEMO_PASSWORD_FILE') else 'preview' if scr_workspace.session_login() else 'employee'
    return HTMLResponse(with_cast_panel(page).replace('<body>',f'<body data-workspace-mode="{mode}">',1))


def with_cast_panel(page):
    panel = Path(__file__).with_name('scr-cast-panel.html').read_text()
    return page.replace('<template id="scrCastPlaceholder"></template>',panel,1)


@app.get('/source-review')
def source_review_page():
    return FileResponse(Path(__file__).with_name('index.html'))


@app.get('/scr-picture.js')
def picture_player():
    return FileResponse(Path(__file__).with_name('scr-picture.js'),media_type='text/javascript')


@app.get('/scr-source-table.js')
def source_table_script(request: Request):
    return FileResponse(scr_asset(request, 'scr-source-table.js'),media_type='text/javascript')


@app.get('/scr-source-table.css')
def source_table_styles():
    return FileResponse(Path(__file__).with_name('scr-source-table.css'),media_type='text/css')


@app.get('/scr-workspace.js')
def scr_workspace_js(request: Request):
    return FileResponse(scr_asset(request, 'scr-workspace.js'), media_type='text/javascript')


@app.get('/scr-app-logo.png')
def scr_app_logo(request: Request):
    if not scr_trial(request):
        raise HTTPException(404)
    return FileResponse(scr_asset(request, 'scr-app-logo.png'), media_type='image/png')


@app.get('/scr-workspace.css')
def scr_workspace_css():
    return FileResponse(Path(__file__).with_name('scr-workspace.css'), media_type='text/css')


@app.get('/scr-cast.js')
def scr_cast_js():
    return FileResponse(Path(__file__).with_name('scr-cast.js'), media_type='text/javascript')


@app.get('/scr-cast-panel.css')
def cast_panel_styles():
    return FileResponse(Path(__file__).with_name('scr-cast-panel.css'),media_type='text/css')


@app.get('/scr-delivery.js')
def scr_delivery_js():
    return FileResponse(Path(__file__).with_name('scr-delivery.js'), media_type='text/javascript')


@app.get('/scr-review-settings.js')
def scr_review_settings_js():
    return FileResponse(Path(__file__).with_name('scr-review-settings.js'), media_type='text/javascript')


@app.post('/api/scr/login')
def scr_login(body: dict, request: Request):
    session = scr_workspace.sign_in(body)
    response = Response(status_code=204)
    response.set_cookie(scr_workspace.cookie_name(), session, max_age=3600, httponly=True,
                        secure=request.url.scheme=='https', samesite='strict')
    return response


@app.post('/api/scr/logout')
def scr_logout(request: Request):
    if not scr_workspace.session_login():
        raise HTTPException(404)
    scr_workspace.preview_session(request, revoke=True)
    response = Response(status_code=204)
    response.delete_cookie(scr_workspace.cookie_name(), httponly=True, samesite='strict')
    return response


def workflow_file(pid):
    scr_import_scope(pid)
    return STATE / ('scr-flow-'+pid+'.json')


def read_workflow(pid):
    path = workflow_file(pid)
    return json.loads(path.read_text()) if path.exists() else {'type':'','revision':0}


@app.post('/api/scr/projects/{pid}/workflow')
def choose_workflow(pid:str, body:dict, request:Request):
    if not scr_trial(request):raise HTTPException(404)
    path = workflow_file(pid)
    target = next((r for r in scr_workspace.iam(request, '/v1/scr-workspace') if r['id']==pid), None)
    if not target or target['role'] not in ('owner','editor'):
        raise HTTPException(403,'无权修改此项目或任务')
    is_task = bool(target.get('parent_id') or target.get('unit_kind'))
    if not is_task and target['role']!='owner':
        raise HTTPException(403,'项目默认类型由项目负责人设置')
    kind=body.get('type')
    if kind not in ('original','foreign','video') and not (kind=='' and is_task):
        raise HTTPException(422,'请选择台本任务类型')
    with path.with_suffix('.lock').open('a') as guard:
        fcntl.flock(guard,fcntl.LOCK_EX)
        current=read_workflow(pid)
        if current['revision']!=body.get('revision'):
            raise HTTPException(409,'任务类型已变更，请刷新后重试')
        result={**current,'type':kind,'revision':current['revision']+1}
        scr_reel.put(path,result)
    return result


@lru_cache(maxsize=2048)
def episode_index(path, stamp):
    # Keep only derived fields in memory, keyed by the atomic file replacement.
    data=json.loads(path.read_text())
    roles={}
    aliases={}
    total=0
    for row in data.get('rows',[]):
        if row.get('status') not in ('ready','review') or row.get('screen_hint'):continue
        total+=1
        name=(row.get('role') or '').strip()
        if name and not re.fullmatch(r'(?:S|speaker[_ ]?)\d+|未注明角色字幕|未知角色',name,re.I) and (row.get('bound_role') or row.get('role_edited') or row.get('human_confirmed')):
            roles.setdefault(name,row.get('in',''))
            if row.get('role_edited') or row.get('human_confirmed'):
                text=row.get('subtitle_text') or row.get('corrected_text') or ''
                if not text and all(k in row for k in ('line','a','b')) and data.get('lines'):
                    text=dialogue_text(data,row)
                alias=scr_series.identity(text)
                if alias and alias!=name:
                    aliases.setdefault(name,set()).add(alias)
    return dict(aliases=aliases,version=data.get('revision',0),roles=roles,count=total,
                scenario=scr_import.project_scenario(data),
                phase=data.get('scr_analysis_phase'),message=data.get('scr_analysis_message') or '',
                state=data.get('scr_analysis','off'),at=data.get('scr_analysis_at') or 0,
                generation=data.get('scr_media_generation'),cache_project=data.get('scr_cache_project'))


@lru_cache(maxsize=1024)
def scene_index(path, stamp):
    data=chapters.read(path)
    lines=[dict(start=scene.get('start',0),text=scene['summary'])
           for scene in data.get('items',[]) if scene.get('summary')]
    return data.get('status'),len(data.get('items',[])),lines


def series_members(request):
    if not scr_trial(request) or not scr_workspace.enabled():raise HTTPException(404)
    return {item['id']:item for item in scr_workspace.iam(request,'/v1/scr-workspace')}


def speaker_scope(request,key):
    if not scr_workspace.enabled() or not scr_trial(request):
        raise HTTPException(404)
    members=series_members(request)
    task=(getattr(request.state,'scr_delivery',{}) or {}).get('project')
    selected=members.get(task)
    if not selected or selected.get('job')!=key:
        raise HTTPException(403,'请从有权限的台本任务进入')
    project=selected.get('parent_id') or task
    jobs={}
    for member in members.values():
        job=member.get('job')
        if ((member.get('parent_id') or member['id'])!=project or
                not job or not re.fullmatch('[a-f0-9]{32}',job) or not (STATE/job).is_file()):
            continue
        draft=record(job)
        if scr_speakers.eligible(draft):
            jobs[job]=(member,draft)
    if key not in jobs:
        raise HTTPException(404,'此任务没有可用的说话人分组')
    return project,jobs


def speaker_groups(jobs):
    result={}
    for job,(member,draft) in jobs.items():
        for token,group in scr_speakers.groups(draft).items():
            result[token]=dict(group,job=job,task=member['name'],editable=member['role'] in ('owner','editor'))
    return result


@app.get('/api/jobs/{key}/speaker-review')
def read_speaker_review(key:str,request:Request):
    project,jobs=speaker_scope(request,key)
    revision,names,links=scr_speakers.Store(STATE).project(project)
    groups=speaker_groups(jobs)
    for group in groups.values():
        group['name']=names.get(group['id'],'')
        group['associated']=sorted(joined for joined in scr_speakers.component(group['id'],links)
                                   if joined!=group['id'] and joined in groups)
        group['editable']=all(groups.get(item,{}).get('editable')
                              for item in scr_speakers.component(group['id'],links))
    types={}
    for job,(_,draft) in jobs.items():
        try:
            types[job]=scr_speakers.media(ROOT,draft)[2]
        except (HTTPException,ValueError,OSError,subprocess.SubprocessError):
            types[job]=''
    return dict(revision=revision,groups=[dict(group,kind=types[group['job']]) for group in groups.values()])


@app.get('/api/jobs/{key}/speaker-review/clip/{cue}')
def speaker_review_clip(key:str,cue:str,mode:str,request:Request):
    if not scr_trial(request) or not scr_workspace.enabled() or not scr_speakers.CUE.fullmatch(cue):
        raise HTTPException(404)
    draft=record(key)
    if not scr_speakers.eligible(draft):
        raise HTTPException(404)
    row=next((r for r in draft['rows'] if r.get('cue_id')==cue and r['status'] not in ('excluded','merged')),None)
    if row is None or not scr_speakers.membership(draft,row):
        raise HTTPException(404,'找不到原声证据')
    try:
        folder=scr_media_cache(draft,'speaker-preview',write=True)
    except ValueError as error:
        raise HTTPException(503,str(error)) from error
    path=scr_speakers.evidence(ROOT,draft,row,mode,folder,True)
    return FileResponse(path,media_type='video/mp4' if mode=='video' else 'audio/mp4',
                        headers={'Cache-Control':'private, no-store'})


@app.post('/api/jobs/{key}/speaker-review')
def write_speaker_review(key:str,body:dict,request:Request):
    project,jobs=speaker_scope(request,key)
    if request.state.scr_role not in ('owner','editor'):
        raise HTTPException(403,'当前账号只有查看权限')
    with lock:
        for job,(member,_) in jobs.items():
            jobs[job]=(member,record(job))
        groups=speaker_groups(jobs)
        left=body.get('from')
        if not isinstance(left,str) or left not in groups or groups[left]['job']!=key:
            raise HTTPException(404,'当前任务的分组已变化')
        if body.get('action')=='link':
            right=body.get('to')
            if not isinstance(right,str) or right not in groups or groups[right]['job']==key:
                raise HTTPException(422,'请选择另一集的分组')
            proof=body.get('checked')
            if body.get('confirmed') is not True or not isinstance(proof,list) or len(proof)!=2:
                raise HTTPException(422,'请复核两侧证据并确认同一人')
            for token,pick in zip((left,right),proof):
                if not isinstance(pick,dict) or not any(cue['id']==pick.get('id') for cue in groups[token]['cues']):
                    raise HTTPException(422,'确认所用证据不属于该分组')
                draft=jobs[groups[token]['job']][1]
                row=next(r for r in draft['rows'] if r.get('cue_id')==pick['id'])
                mode=pick.get('mode')
                if not scr_speakers.evidence(ROOT,draft,row,mode,scr_media_cache(draft,'speaker-preview'),False):
                    raise HTTPException(422,'请先回听所选证据')
        binding=scr_speakers.Store(STATE)
        revision,_,links=binding.project(project)
        affected=scr_speakers.component(left,links)
        if body.get('action')=='link':
            affected |= scr_speakers.component(right,links)
        if body.get('revision')!=revision:
            raise HTTPException(409,'分组设置已变化，请刷新后核对')
        if not affected.issubset(groups):
            raise HTTPException(403,'需要所有受影响任务的编辑权限')
        for sibling in {groups[token]['job'] for token in affected}-{key}:
            scope=scr_workspace.iam(request,'/v1/scr-workspace/jobs/'+sibling,'POST',{})
            if scope['project']!=jobs[sibling][0]['id'] or scope['role'] not in ('owner','editor'):
                raise HTTPException(403,'需要所有受影响任务的编辑权限')
        return {'revision':binding.mutate(project,request.state.author,revision,groups,body)}


def project_continuity(request, draft):
    """Join current task heads at read time. Never put sibling data in shared media caches."""
    context=scr_series.Continuity()
    if not request or not scr_workspace.enabled() or not scr_trial(request):
        return context
    task=(getattr(request.state,'scr_delivery',None) or {}).get('project')
    if not task:return context
    try:
        members=series_members(request)
    except (HTTPException,OSError,ValueError,TypeError,KeyError):
        return context
    current=members.get(task)
    if not current or not draft.get('id') or current.get('job')!=draft['id']:return context
    root=current.get('parent_id') or task
    for pid,member in members.items():
        key=member.get('job')
        if (pid==task or (member.get('parent_id') or pid)!=root or key==draft['id']
                or not key or not re.fullmatch('[a-f0-9]{32}',key)):
            continue
        try:
            path=STATE/key
            info=episode_index(path,path.stat().st_mtime_ns)
            if info['state'] in ('queued','transcribing','failed'):continue
            cache=scr_media_cache(dict(id=key,scr_media_generation=info['generation'],scr_cache_project=info['cache_project']),'chapters')
            scenes=scene_index(cache,cache.stat().st_mtime_ns)[2] if cache.exists() else []
            context.add(member['name'],info,scenes)
        except (OSError,ValueError,TypeError,KeyError,IndexError):
            continue
    return context


def read_clues(pid):
    scr_import_scope(pid)
    path=STATE/('scr-clues-'+pid+'.json')
    return json.loads(path.read_text()) if path.exists() else dict(revision=0,items=[])


@app.post('/api/scr/projects/{pid}/clues')
def maintain_clue(pid:str,body:dict,request:Request):
    member=series_members(request).get(pid)
    if not member or member['role'] not in ('owner','editor'):
        raise HTTPException(403,'当前账号不能维护该任务的线索')
    scr_import_scope(pid)
    text=body.get('text')
    kind=body.get('kind')
    if kind not in ('角色与别名','剧情','伏笔','已回收') or not isinstance(text,str) or not 0<len(text.strip())<=800:
        raise HTTPException(422,'请填写 1 至 800 字的线索')
    path=STATE/('scr-clues-'+pid+'.json')
    with path.with_suffix('.lock').open('a') as guard:
        fcntl.flock(guard,fcntl.LOCK_EX)
        data=read_clues(pid)
        if data['revision']!=body.get('revision'):
            raise HTTPException(409,'线索已更新，请刷新后核对')
        item_id=body.get('id')
        old=next((i for i in data['items'] if i['id']==item_id),None)
        if item_id is not None and not old:raise HTTPException(409,'请重新选择线索')
        version=None
        key=member.get('job')
        if key and re.fullmatch('[a-f0-9]{32}',key) and (STATE/key).is_file():
            version=episode_index(STATE/key,(STATE/key).stat().st_mtime_ns)['version']
        item=dict(id=item_id or uuid.uuid4().hex,kind=kind,text=text.strip(),at=time.time(),version=version)
        if old:
            data.setdefault('history',[]).append(dict(old))
            old.update(item)
        else:data['items'].append(item)
        data['revision']+=1
        scr_reel.put(path,data)
        return dict(revision=data['revision'],items=data['items'])


@app.get('/api/scr/activity')
def project_activity(request:Request,project:str=''):
    members=series_members(request)
    if project and project not in members:raise HTTPException(403,'无权查看该项目')
    dispatch=episode_dispatch.status(request.state.author)
    result=[]
    for pid,member in members.items():
        if project and pid!=project and member.get('parent_id')!=project:continue
        key=member.get('job')
        entry=dict(id=pid,name=member['name'],state='off',version=0,at=0,editable=member['role'] in ('owner','editor'))
        if project:
            notes=read_clues(pid)
            entry['notes']=dict(revision=notes['revision'],items=notes['items'])
        if key and re.fullmatch('[a-f0-9]{32}',key) and (STATE/key).is_file():
            path=STATE/key
            try:
                info=episode_index(path,path.stat().st_mtime_ns)
                entry.update(job=key,**{k:info[k] for k in ('version','phase','state','at','count')})
                if project:entry['roles']=dict(info['roles'])
                if entry['state']=='transcribing':
                    progress=re.search(r'\d+(?:[–-]\d+)?\s*/\s*\d+\s*[段句卷]',info['message'])
                    if progress:entry['progress']=progress[0]
                cache=scr_media_cache(dict(id=key,scr_media_generation=info['generation'],scr_cache_project=info['cache_project']),'chapters')
                if cache.exists():
                    stamp=cache.stat()
                    entry['summary'],entry['scene_count'],lines=scene_index(cache,stamp.st_mtime_ns)
                    if project:entry['scenes']=lines
                    entry['summarized']=len(lines)
                    entry['at']=max(entry['at'],stamp.st_mtime)
            except (OSError,ValueError):
                entry['state']='unavailable'
        queue=dispatch.get(pid) or {}
        if queue.get('state') in ('waiting','reading','committing') or (entry['state']=='off' and queue.get('state') in ('failed','cancelled')):
            entry['state']=queue['state']
            entry['at']=queue.get('created') or 0
        if project or entry['state']!='off' or entry.get('summary'):result.append(entry)
    return {'items':result}


@app.post('/api/scr/projects/{project}/delete')
def delete_owned_scr_project(project: str, request: Request):
    if not scr_trial(request) and not scr_workspace.preview():
        raise HTTPException(404)
    return scr_workspace.iam(request,scr_import_scope(project)+'/delete','POST',{})


@app.get('/api/scr/projects')
def scr_projects(request: Request):
    if not scr_workspace.enabled():
        raise HTTPException(404)
    rows = scr_workspace.iam(request, '/v1/scr-workspace')
    operator = scr_workspace.iam(request, '/v1/me')
    visible = {row['id'] for row in rows}
    trial = scr_trial(request)
    for row in rows:
        parent = row.get('parent_id')
        if parent not in visible:
            if trial and parent:
                row['inherited_type']=read_workflow(parent)['type']
            row.pop('parent_id', None)
        row['ready'] = bool(row['job'] and (STATE / row['job']).is_file())
        if scr_trial(request):
            row['workflow']=read_workflow(row['id'])
            if row['role']!='owner':
                row['workflow'].pop('independent',None)
    if trial:
        dispatch=episode_dispatch.status(request.state.author)
        flows={row['id']:row['workflow']['type'] for row in rows}
        for row in rows:
            row['dispatch']=dispatch.get(row['id'])
            if row['ready'] and not (flows[row['id']] or flows.get(row.get('parent_id')) or row.get('inherited_type')):
                path=STATE/row['job']
                try:
                    scenario=episode_index(path,path.stat().st_mtime_ns)['scenario']
                except (OSError,ValueError):
                    continue
                if scenario in ('original','foreign','video'):
                    row['draft_scenario']=scenario
        return dict(projects=rows,name=operator['name'],account=operator['id'],stage=scr_workspace.preview(),server_queue=True,series_support=True)
    return {'projects':rows, 'name':operator['name'], 'account':operator['id'], 'stage':scr_workspace.preview()}


@app.post('/api/scr/projects')
def new_workspace_unit(request:Request,body:dict):
    if not scr_workspace.enabled():raise HTTPException(404)
    name, parent, pid = body.get('name'), body.get('parent'), body.get('id')
    if not isinstance(name,str) or not 1<=len(name.strip())<=120:raise HTTPException(422,'请填写名称')
    if parent is not None and not re.fullmatch(r'[0-9a-f-]{36}',str(parent)):raise HTTPException(422,'项目标识无效')
    personal = body.get('independent') is True
    if personal and (parent is not None or not scr_trial(request)):
        raise HTTPException(422,'独立使用仅适用于新建台本项目')
    if personal and not isinstance(pid,str):
        raise HTTPException(422,'项目标识无效')
    path = workflow_file(pid) if personal else None
    if parent is not None and not scr_workspace.session_login():
        scr_workspace.iam(request, '/v1/scr-workspace/projects/'+parent+'/tasks', 'POST', dict(id=pid,name=name.strip()))
        return {'id':pid}
    shell = dict(frame_rate=dict(numerator=25,denominator=1,nominal=25,drop_frame=False),
                 characters=[],cues=[],review_only=True)
    if scr_workspace.preview():shell['synthetic']=True
    content=dict(name=name.strip(),sourceLabel='',project=shell,roster=dict(performers=[],assignments={},wallaRoles=[]),
                 ledger=dict(marks=[],roleMarks=[],cueMarks=[]))
    route='/v1/projects' if parent is None else '/v1/projects/'+parent+'/units'
    scr_workspace.iam(request,route,'POST',dict(id=pid,content=content,kind='task'))
    if path:
        with path.with_suffix('.lock').open('a') as guard:
            fcntl.flock(guard,fcntl.LOCK_EX)
            scr_reel.put(path,{**read_workflow(pid),'independent':True})
    return {'id':pid}


def delivery_scope(project,request,action='read'):
    if not scr_workspace.enabled() or not re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}',project):
        raise HTTPException(404,'找不到交付任务')
    return scr_workspace.iam(request,'/v1/scr-workspace/delivery/'+project,
                             'GET' if action=='read' else 'POST',None if action=='read' else {'action':action})


def delivery_record(scope):
    # A task may receive an external locked script before it has an SCR authoring job.
    sidecar = uuid.uuid5(uuid.UUID(scope['project']), 'dialogue-return-review').hex
    if (STATE/sidecar).is_file():return record(sidecar)
    if scope.get('job') and (STATE/scope['job']).is_file():return record(scope['job'])
    return dict(id=sidecar,title='对白录音复核',kind='document',status='待校对',revision=0,
                rate='25',origin='01:00:00:00',lines=[],rows=[],other_rows=[],intervals=[],groups=[])


def review_snapshot(key,work):
    if work.get('basis_file'):
        snapshot=json.loads((STATE/work['basis_file']).read_text())
        if work.get('documents',{}).get('script'):
            # Older uploads kept the printed cover and signoff as unplaced cues.
            lines=snapshot['lines']
            body=scr_import.review_lines(lines)
            if body is not lines:
                included=set(body)
                kept=[(r,p) for r,p in zip(snapshot['rows'],snapshot['intervals']) if lines[r['line']] in included]
                snapshot.update(rows=[r for r,_ in kept],intervals=[p for _,p in kept])
        return snapshot
    return read_submission(work.get('source_job') or key,work['version'])


def review_script(snapshot):
    # The compare pass uses spoken dialogue and the original source offsets.
    script=recording_script({**snapshot,'rec_screen_text':False},synthetic=scr_workspace.preview())
    speakers = {row['cue_id']:row['speaker_parts'] for row in
                snapshot['rows']+snapshot.get('added_subtitles',[]) if row.get('speaker_parts')}
    for cue in script['cues']:
        if cue['id'] in speakers:
            cue['speaker_parts'] = speakers[cue['id']]
    selected=set(script.get('scr_recording_range',()))
    if selected:script['cues']=[cue for cue in script['cues'] if cue['id'] in selected]
    return script


def review_basis(snapshot, script=None):
    if script is None:
        script = review_script(snapshot)
    hints = {row['cue_id'] for row in snapshot.get('rows',[])+snapshot.get('added_subtitles',[])
             if review_screen_hint(snapshot,row)}
    return {**script,'cues':[cue for cue in script['cues']
                              if cue['id'] not in hints and scr_delivery.spoken_text(cue['text']).strip()]}


def effective_review(work, decisions, script):
    edits = work.get('cue_edits',{})
    allowed = {cue['id'] for cue in script['cues'] if not edits.get(cue['id'],{}).get('non_dialogue')}
    findings = [projected for item in work.get('findings',[])
                if (not item['cue'] or item['cue'] in allowed)
                and (projected := scr_delivery.project_finding(item)) is not None]
    choices = {item['id']:scr_delivery.complete_word_choice(item,decisions[item['id']])
               for item in findings if item['id'] in decisions}
    targets = allowed | {item['id'] for item in findings if not item['cue']} | {
        key for key,edit in edits.items() if 'character' in edit and not edit.get('deleted')}
    tags = [cue for cue in work['retake_cues'] if cue in targets]
    return findings,choices,tags


def snapshot_cast(frozen):
    return [dict(role=row['role'] or '其他角色',translated_role='',name=row['actor'],credit=row['credit'],
                 translated_credit='',order=i+1) for i,row in enumerate(scr_cast.active_bindings(frozen.get('scr_cast')).values())
            if row['casting']=='已确认']


def imported_cast(name,data):
    aliases = {'角色':'role','角色名':'role','角色／岗位':'role','角色/岗位':'role','role':'role',
               '演员':'name','配音演员':'name','演员姓名':'name','人员姓名':'name','姓名':'name','actor':'name','name':'name',
               'credit':'credit','原文署名':'credit','署名':'credit','交付署名':'translated_credit','交付角色':'translated_role'}
    columns,rows = {},[]
    for line in scr_import.review_lines(read_document(name,data,preserve_table=True)):
        cells = [cell.strip() for cell in (line.strip().strip('|').split('|') if line.strip().startswith('|') else line.split('\t'))]
        header = {aliases[cell.lower()]:i for i,cell in enumerate(cells) if cell.lower() in aliases}
        if 'role' in header and 'name' in header:
            columns=header
            continue
        if columns and len(cells)>1 and any(cells):
            row = {key:(cells[columns[key]] if key in columns and columns[key]<len(cells) else '')
                   for key in ('role','name','credit','translated_role','translated_credit')}
            if not row['name'] or not row['role']:raise ValueError('演员表每行须有角色名和演员姓名')
            row['credit']=row['credit'] or row['name']
            rows.append(row | {'order':len(rows)+1})
    if not rows:raise ValueError('演员表须含角色、演员姓名两栏')
    return scr_delivery.credit_rows(rows)


def flow_state(draft):
    state = draft.setdefault('scr_delivery_flow',{'revision':0,'credits':{},'decisions':{},'previous':[]})
    work = state.get('return')
    if work and 'retake_cues' not in work:
        decisions = state.get('decisions',{})
        tags = set()
        for finding in work.get('findings',[]):
            if finding.get('cue') and decisions.get(finding['id'],{}).get('action')=='retake':
                tags.add(finding['cue'])
                del decisions[finding['id']]
        work['retake_cues'] = sorted(tags)
    return state


def authoring_record(scope,draft):
    job=scope.get('job')
    return draft if draft['id']==job else record(job) if job and (STATE/job).is_file() else {}


@app.get('/api/scr/delivery/{project}')
def delivery_details(project:str,request:Request):
    scope = delivery_scope(project,request)
    draft = delivery_record(scope)
    state = flow_state(draft)
    audio = state.get('return')
    decisions = state['decisions']
    if audio and audio.get('status')=='ready':
        script = review_basis(review_snapshot(draft['id'],audio))
        findings,decisions,tags = effective_review(audio,decisions,script)
        edits = {key:({**edit,'text':scr_delivery.spoken_text(edit['text'])} if 'text' in edit else edit)
                 for key,edit in audio.get('cue_edits',{}).items()}
        audio = {**audio,'retake_cues':tags,'cue_edits':edits,'findings':[
            {**item, **scr_delivery.review_text_preview(item,decisions.get(item['id'],{}))}
            if item['kind']=='改词' else item for item in findings]}
    frozen = read_submission(scope['job'],scope['submitted']) if scope.get('submitted') else {}
    original=authoring_record(scope,draft)
    initial_cast=(audio or {}).get('basis_cast') or snapshot_cast(frozen) or snapshot_cast(original)
    return {'name':draft['title'],'scope':scope,'web_receive':scr_workspace.session_login(),'has_source_media':bool(original.get('media')),
            'rate':frozen.get('rate',draft['rate']),'origin':frozen.get('origin',draft['origin']),'initial_cast':initial_cast,
            'revision':state['revision'],'task_revision':original.get('revision'),'credits':state['credits'],'decisions':decisions,
            'return':({k:v for k,v in audio.items() if k not in ('file','picture','moss_id','hash','basis_file','basis_cast','review_undo','review_authors')} | {'has_picture':bool(audio.get('picture')),'can_undo':bool(audio.get('review_undo') and audio['review_undo'][-1].get('author') == request.state.author)}) if audio else None,
            'final':state.get('final_receipt'),'retake':state.get('retake_handoff')}


def inspect_return_audio(path, rate, origin, duration):
    with wave.open(str(path),'rb') as audio:
        if audio.getnchannels()!=1 or audio.getcomptype()!='NONE' or audio.getnframes()<1:
            raise ValueError('请回交一轨单声道 PCM WAV')
        samples, sample_rate = audio.getnframes(), audio.getframerate()
        audio.setpos(samples-1)
        if len(audio.readframes(1))!=audio.getsampwidth():
            raise ValueError('参考音频文件不完整')
    if duration is not None and abs(Fraction(samples,sample_rate)-Fraction(str(duration)))>1/rate:
        raise ValueError('回交音频时长与同版画面的偏差超过一帧')
    result = subprocess.run(['ffprobe','-v','error','-show_entries','format_tags=time_reference,timecode',
                             '-of','json',str(path)],capture_output=True,check=True,timeout=45)
    tags = json.loads(result.stdout).get('format',{}).get('tags',{})
    if tags.get('timecode') and tags['timecode']!=origin:
        raise ValueError('参考音频内嵌时间码与画面不同')
    if tags.get('time_reference') and abs(round(Fraction(tags['time_reference'])*rate/sample_rate)
                                         -frame(origin,rate,';' in origin))>1:
        raise ValueError('参考音频 BWF 起点与画面不同')
    return {'samples':samples,'sample_rate':sample_rate}


@app.get('/api/scr/delivery/{project}/incoming/{revision}/{part}')
def incoming_recording(project:str,revision:int,part:str,request:Request):
    scope = delivery_scope(project,request)
    if not scope.get('recorder'):
        raise HTTPException(403,'需要此任务的 REC 授权')
    if revision not in (scope.get('submitted'),scope.get('adopted')) or part not in ('script','schedule'):
        raise HTTPException(404,'找不到此录音版本')
    frozen = read_submission(scope['job'],revision)
    render = actor_schedule if part=='schedule' else rec_script_document
    return render(frozen,True,'docx')


@app.post('/api/scr/delivery/{project}/receive')
def receive_recording(project:str,request:Request,body:dict):
    if not scr_workspace.session_login():raise HTTPException(404)
    scope = delivery_scope(project,request)
    if not scope.get('recorder'):
        raise HTTPException(403,'需要此任务的 REC 授权')
    if not scope.get('submitted') or body.get('version')!=scope['submitted']:
        raise HTTPException(409,'交接版本已变化，请刷新后接收')
    route = '/v1/projects/'+project+'/stage-script'
    bundle = scr_workspace.iam(request,route)
    return scr_workspace.iam(request,route,'POST',dict(action='adopt',job=scope['job'],
        version=body['version'],base_revision=bundle['revision'],content=bundle['content']))


REVIEW_DEMUX = {'.wav':'wav','.mp3':'mp3','.mp4':'mov','.m4v':'mov','.mov':'mov','.m4a':'mov',
               '.mkv':'matroska','.webm':'matroska','.flac':'flac'}


def stage_return_audio(audio, staging, suffix, rate, origin, duration, channel='stereo'):
    path = Path(staging)/('original'+suffix)
    digest = hashlib.sha256()
    length = 0
    with path.open('wb') as output:
        while data := audio.file.read(1024*1024):
            length += len(data)
            if length>4*1024**3:
                raise ValueError('每卷参考音频须在 4 GiB 以内')
            digest.update(data)
            output.write(data)
    original=path
    probe_result=subprocess.run(['ffprobe','-v','error','-f',REVIEW_DEMUX[suffix],'-protocol_whitelist','file',
        '-show_entries','stream=codec_type,codec_name,channels,sample_rate:format_tags=timecode,time_reference',
        '-of','json',str(original)],capture_output=True,check=True,timeout=45)
    info=json.loads(probe_result.stdout)
    streams=[stream for stream in info['streams'] if stream['codec_type']=='audio']
    if len(streams)!=1:raise ValueError('请回交一条合成后的对白音轨')
    stream=streams[0]
    tags=info.get('format',{}).get('tags',{})
    if tags.get('timecode') and tags['timecode']!=origin:raise ValueError('参考音频内嵌时间码与画面不同')
    if tags.get('time_reference') and abs(round(Fraction(tags['time_reference'])*Fraction(rate)/int(stream['sample_rate']))
                                             -frame(origin,Fraction(rate),';' in origin))>1:
        raise ValueError('参考音频 BWF 起点与画面不同')
    if channel!='stereo' or suffix!='.wav' or stream['channels']!=1 or stream['codec_name'] not in ('pcm_s16le','pcm_s24le','pcm_s32le','pcm_u8'):
        if channel=='right' and stream['channels']<2:raise ValueError('此媒体没有右声道')
        filters=[] if channel=='stereo' else ['-af','pan=mono|c0=c'+('1' if channel=='right' else '0')]
        path=Path(staging)/'decoded.wav'
        subprocess.run(['ffmpeg','-nostdin','-v','error','-protocol_whitelist','file','-f',REVIEW_DEMUX[suffix],'-i',str(original),
                        '-map','0:a:0',*filters,'-ac','1','-c:a','pcm_s16le',str(path)],check=True,timeout=600,capture_output=True)
    metadata = inspect_return_audio(path,Fraction(rate),origin,duration)
    return path, original, digest.hexdigest(), metadata


@app.post('/api/scr/delivery/{project}/return',status_code=201)
def submit_return(project:str,request:Request,audio:UploadFile|None=File(None), version:int=Form(0),
                  rate:str=Form(...),origin:str=Form(...),script:UploadFile|None=File(None),
                  cast:UploadFile|None=File(None),base_reference:str|None=Form(None),channel:str=Form('stereo'),
                  seen_adopted:int|None=Form(None)):
    scope = delivery_scope(project,request)
    if not (scope.get('recorder') or scope.get('director')):raise HTTPException(403,'需要此任务的导演或 REC 授权')
    if version!=(scope.get('submitted') or 0):raise HTTPException(409,'最后交付版已变化，请刷新后核对')
    if version and not scope.get('director') and scope['adopted']!=version:raise HTTPException(409,'请先由 REC 接收本次录制版本')
    draft = delivery_record(scope)
    previous = flow_state(draft).get('return')
    if base_reference is not None and base_reference!=(previous or {}).get('id','none'):
        raise HTTPException(409,'复核材料已更新，请刷新后重新选择')
    prior = previous if base_reference is not None and previous and previous['version']==version else None
    if not audio and not prior:raise HTTPException(422,'请导入对白轨')
    documents = dict(prior.get('documents',{})) if prior else {}
    if not version and not script and 'script' not in documents:
        raise HTTPException(422,'任务还没有交付版，请导入对比台本')
    directory = ROOT/draft['id']/'scr-returns'
    frozen = read_submission(scope['job'],version) if version else {}
    duration = frozen.get('duration') or None
    filename = Path(audio.filename or '').name if audio else prior.get('filename')
    suffix = Path(filename or '').suffix.lower()
    if audio and suffix not in REVIEW_DEMUX:raise HTTPException(422,'请选择含有对白的音频或视频文件')
    if channel not in ('left','right','stereo'):raise HTTPException(422,'声道无效')
    try:
        if frozen and (Fraction(rate)!=Fraction(frozen['rate']) or origin!=frozen['origin']):
            raise ValueError('回交音频的帧率或起始时间码与录制台本不符')
        if not 0<Fraction(rate)<=120:raise ValueError('复核帧率无效')
        frame(origin,Fraction(rate),';' in origin)
        credits = snapshot_cast(frozen) or snapshot_cast(authoring_record(scope,draft))
        basis = frozen
        assets = {}
        for field,upload in [('script',script),('cast',cast)]:
            if upload:
                name=Path(upload.filename or '').name
                data=upload.file.read(32_000_001)
                if len(data)>32_000_000:raise ValueError('对比文档超过 32 MB')
                documents[field]={'name':name,'sha256':hashlib.sha256(data).hexdigest()}
                assets[field]=data
            elif field in documents:
                name=documents[field]['name']
                data=(directory/(documents[field]['sha256']+Path(name).suffix.lower())).read_bytes()
            else:continue
            if field=='cast':
                credits=imported_cast(name,data)
            else:
                basis=scr_document(name,data,rate,origin,'auto',review=True)
                basis.update(id=scope.get('job') or draft['id'],revision=version,notes_version=2,
                             delivery_layout_version=2)
                if not basis['rows']:raise ValueError('未找到可对比的台词，请检查文档内容')
                for row in basis['rows']:
                    row['cue_id']=uuid.uuid5(uuid.UUID(basis['id']),documents[field]['sha256']+':'+str(row['order'])).hex
        if documents:
            basis=dict(basis)
            # Imported role bindings replace the casting from the previous edition.
            basis['scr_cast']={'rows':{uuid.uuid5(uuid.UUID(basis['id']),str(i)+row['role']+row['name']).hex:
                dict(role=row['role'],actor=row['name'],credit=row['credit'],scene='',cues=[],planned='',casting='已确认')
                for i,row in enumerate(credits)}}
        directory.mkdir(mode=0o700,parents=True,exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='.upload-',dir=directory) as staging:
            if audio:
                path, original, mark, metadata = stage_return_audio(audio,staging,suffix,rate,origin,duration,channel)
            else:
                metadata = inspect_return_audio(ROOT/draft['id']/prior['file'],Fraction(rate),origin,duration)
                mark = prior['hash']
            ref = str(version)+'-'+mark
            if documents or base_reference is not None:
                identity=[documents,rate,origin]
                selected_channel=channel if audio else prior.get('channel','stereo')
                if selected_channel!='stereo':identity.append(selected_channel)
                if base_reference is not None:identity.append(filename)
                ref+='-'+hashlib.sha256(json.dumps(identity,sort_keys=True).encode()).hexdigest()[:24]
            scope=delivery_scope(project,request,'director' if scope.get('director') else 'return')
            if isinstance(seen_adopted,int) and seen_adopted!=(scope.get('adopted') or 0):
                raise HTTPException(409,'REC 在用版本已变化，请重新核对')
            if (scope.get('submitted') or 0)!=version or (not scope.get('director') and (scope.get('adopted') or 0)!=version):
                raise HTTPException(409,'交接版本已变化，请刷新后核对')
            with lock:
                latest = delivery_record(scope)
                if latest['id']!=draft['id']:raise HTTPException(409,'主任务已更新，请刷新后重新导入')
                state = flow_state(latest)
                current = state.get('return')
                if base_reference is not None and base_reference!=(current or {}).get('id','none'):
                    raise HTTPException(409,'复核材料已更新，请刷新后重新选择')
                material_id = ref
                if current and current.get('material_id',current['id'])==material_id and current['status']!='failed':
                    return {'id':current['id'],'version':version,'status':current['status']}
                if (current and current['id']==ref) or any(entry['return']['id']==ref for entry in state['previous']):
                    ref+='-'+uuid.uuid4().hex[:12]
                if current:
                    if current['status'] in ('queued','transcribing') and base_reference is None:
                        raise HTTPException(409,'复核材料正在处理，请刷新并选择要替换的材料')
                    state['previous'].append({'return':current,'decisions':state['decisions'],
                                              'final':state.pop('final',None),'receipt':state.pop('final_receipt',None)})
                media_file = prior['file'] if not audio else 'scr-returns/'+ref+'.wav'
                if audio:
                    path.replace(ROOT/draft['id']/media_file)
                    if original!=path:original.replace(directory/(ref+'.original'+suffix))
                for field,content in assets.items():
                    saved=Path(staging)/field
                    saved.write_bytes(content)
                    saved.replace(directory/(documents[field]['sha256']+Path(documents[field]['name']).suffix.lower()))
                basis_file=None
                if documents:
                    basis_file=draft['id']+'.review-basis.'+ref
                    temporary=STATE/(basis_file+'.tmp')
                    temporary.write_text(json.dumps(basis,ensure_ascii=False))
                    temporary.replace(STATE/basis_file)
                if (current or {}).get('documents',{}).get('cast')!=documents.get('cast') or (current and current['version']!=version):
                    state['credits'].pop('cast',None)
                state['return'] = dict(rate=rate,origin=origin,source_job=scope.get('job'),basis_file=basis_file,basis_cast=credits,documents=documents,
                                       duration=metadata['samples']/metadata['sample_rate'],id=ref,file=media_file,
                                       filename=filename,hash=mark,version=version,channel=channel if audio else prior.get('channel','stereo'),
                                       picture=(('scr-returns/'+ref+'.original'+suffix) if suffix in ('.mov','.mp4','.m4v','.webm','.mkv') else None) if audio else prior.get('picture'),
                                       status='queued',material_id=material_id,by=request.state.author,**metadata)
                state['decisions'] = {}
                state['revision'] += 1
                save(latest)
                if current:active_review_workers.discard((latest['id'],current['id']))
    except (BadZipFile,ET.ParseError,KeyError,IndexError) as exc:
        raise HTTPException(422,'无法解析对比文档，请核对所选文件') from exc
    except (ValueError,ZeroDivisionError,OSError,wave.Error,EOFError,subprocess.SubprocessError) as exc:
        raise HTTPException(422,str(exc) if isinstance(exc,ValueError) else '无法读取参考音频或核对原始时基')
    pool.submit(process_return,draft['id'],ref)
    return {'id':ref,'version':version,'status':'queued'}


class ReviewReplaced(Exception):
    pass


def process_return(key, reference):
    def update(fields):
        with lock:
            latest = record(key)
            state = flow_state(latest)
            current = state.get('return')
            if current and current['id']==reference:
                current.update(fields)
                state['revision'] += 1
                save(latest)

    worker = (key,reference)
    with lock:
        work = flow_state(record(key)).get('return')
        if not work or work['id']!=reference or worker in active_review_workers:
            return
        active_review_workers.add(worker)

    def check_active():
        with lock:
            if worker not in active_review_workers:
                raise ReviewReplaced()


    def checkpoint(draft):
        check_active()
        fields = {'status':'transcribing'}
        if 'asr_waiting' in draft:
            fields['progress'] = scr_reel.WAIT_MESSAGE if draft['asr_waiting'] else '实录转写中'
        if draft.get('moss_id'):
            fields['moss_id'] = draft['moss_id']
        update(fields)

    try:
        snapshot = review_snapshot(key,work)
        working = dict(media=work['file'],media_sha256=work['hash'],duration=work.get('duration') or snapshot['duration'],allow_raw_transcript=True)
        if work.get('moss_id'):
            working['moss_id'] = work['moss_id']
        long_audio = working['duration']>90
        use_chunks = long_audio and (work.get('chunked') or not working.get('moss_id'))
        if not use_chunks:
            working['resume_long_review'] = long_audio
            try:
                transcribe(key,working,checkpoint,check_active=check_active)
            except ReviewTranscriptionUnavailable:
                use_chunks = True
        if use_chunks:
            def progress(message):
                update({'status':'transcribing','chunked':True,'progress':message.replace('MOSS 识别原声','实录转写')})
            progress('实录转写中')
            working['segments'] = scr_reel.transcribe_chunks(ROOT/key/work['file'], working['duration'],
                STATE/(key+'.review-parts.'+reference), MOSS, progress, check_active=check_active)
        check_active()
        scr_reel.put(STATE/(key+'.review-transcript.'+reference+'.json'),working['segments'])
        script = review_basis(snapshot)
        findings = scr_delivery.compare(script,working['segments'],Fraction(snapshot['rate']),snapshot['origin'])
    except scr_reel.TranscriptionUnconfirmed as exc:
        update({'status':'failed','message':str(exc)})
        return
    except ReviewReplaced:
        return
    except (ValueError,OSError,httpx.HTTPError,KeyError,TypeError,IndexError,HTTPException,subprocess.SubprocessError):
        update({'status':'failed','message':'实录转写未完成，参考音频已保存。'})
        return
    else:
        update({'status':'ready','findings':findings,'spoken_segments':len(working['segments']),
                'review_lines':len(script['cues'])})
    finally:
        with lock:active_review_workers.discard(worker)


def review_segments(key, work):
    reference = work['id']
    result = STATE/(key+'.review-transcript.'+reference+'.json')
    if result.is_file():
        return json.loads(result.read_text())
    if work.get('chunked'):
        folder = STATE/(key+'.review-parts.'+reference)
        completed = []
        for part in folder.glob('[0-9]*-[0-9]*.json'):
            completed.extend(json.loads(part.read_text()).get('segments', []))
        return sorted(completed, key=lambda seg:seg['start'])
    if work.get('status')=='ready' and work.get('hash'):
        cache = STATE/'moss-default-v1'/(work['hash']+'.json')
        if cache.is_file():
            hit = json.loads(cache.read_text())
            if hit.get('sha256')==work['hash']:
                return hit['segments']
    return []


@app.get('/api/scr/delivery/{project}/waveform/{reference}/{chunk}')
def review_waveform(project:str, reference:str, chunk:int, request:Request):
    draft = delivery_record(delivery_scope(project,request))
    work = flow_state(draft).get('return') or {}
    if work.get('id')!=reference or chunk<0 or chunk*WAVE_SECONDS>=work.get('duration',draft.get('duration',0)):
        raise HTTPException(404,'本轮复核没有这个音轨区段')
    try:
        peaks = wave_peaks(ROOT/draft['id']/work['file'],chunk)
    except (OSError, subprocess.SubprocessError) as exc:
        raise HTTPException(503,'无法读取实录波形') from exc
    return Response(peaks,media_type='application/octet-stream')


def matched_review_cues(snapshot, script, segments):
    matches = {}
    scr_delivery.compare(script,segments,Fraction(snapshot['rate']),snapshot['origin'],cue_matches=matches)
    return matches


def review_screen_hint(snapshot, row):
    if row.get('screen_hint'):
        return True
    line = row.get('line')
    if type(line) is not int or not 0<=line<len(snapshot['lines']):
        return False
    fields = snapshot['lines'][line].split('\t')
    return not (row.get('source_values',{}).get('role') or row.get('role')) and (
        len(fields)>=4 and fields[-1].strip() in ('上屏提示','新增 · 上屏提示'))


def filtered_directions(text):
    return [text[start:end] for start,end in scr_delivery.direction_spans(text)]


@app.get('/api/scr/delivery/{project}/original')
def review_original(project:str, reference:str, request:Request):
    scope = delivery_scope(project,request)
    draft = delivery_record(scope)
    work = flow_state(draft).get('return')
    if not work or work['id']!=reference:
        raise HTTPException(409,'本轮复核材料已更新，请刷新')
    snapshot = review_snapshot(draft['id'],work)
    imported = review_script(snapshot)
    script = review_basis(snapshot,imported)
    roles = scr_delivery.display_roles(script)
    raw_segments = review_segments(draft['id'],work)
    segments = [{**seg,'text':scr_delivery.spoken_text(seg['text'])} for seg in raw_segments]
    matches = matched_review_cues(snapshot,script,segments) if work['status']=='ready' else {}
    name = work.get('documents',{}).get('script',{}).get('name') or snapshot['title']
    cues=[dict(id=c['id'],reviewable=True,role=roles.get(c['character'],''),text=scr_delivery.spoken_text(c['text']),
               start='' if c.get('timing_unresolved') else c['in'],end=c.get('out',''),speech_match=matches.get(c['id']))
          for c in script['cues']]
    by_id={c['id']:c for c in cues}
    source_values={row['cue_id']:row.get('source_values',{}) for row in snapshot['rows']}
    direction_log=[]
    for cue in imported['cues']:
        if not (directions := filtered_directions(cue['text'])):
            continue
        if cue['id'] in by_id:
            by_id[cue['id']]['filtered_directions']=directions
        elif not scr_delivery.spoken_text(cue['text']).strip():
            source=source_values.get(cue['id'],{})
            direction_log.append(dict(time=source.get('in') or ('' if cue.get('timing_unresolved') else cue['in']),
                                      role=source.get('role') or roles.get(cue['character'],''),directions=directions))
    rate,drop,origin=dt.base(snapshot)
    for seg in raw_segments:
        if directions := filtered_directions(seg['text']):
            time=clock(origin+int(Fraction(str(seg['start']))*rate),rate,drop)
            direction_log.append(dict(time=time,role='对白识别',directions=directions))
    direction_log.sort(key=lambda entry:entry['time'] or '~')
    if work.get('documents',{}).get('script'):
        ordered=[]
        for row in snapshot['rows']:
            original=row.get('source_values',{})
            entry=by_id.get(row['cue_id'])
            if entry is None:
                continue
            ordered.append({**entry,'role':original.get('role') or row.get('role') or '',
                            'source_time':original.get('in',''),'source_end':original.get('out','')})
        cues=ordered
    return dict(reference=reference,name=name,revision=snapshot['revision'],cues=cues,segments=segments,
                direction_log=direction_log)


@app.get('/api/scr/delivery/{project}/picture')
def returned_picture(project:str,reference:str,request:Request):
    draft=delivery_record(delivery_scope(project,request))
    work=flow_state(draft).get('return') or {}
    if work.get('id')!=reference or not work.get('picture'):
        raise HTTPException(404,'复核视频已更新')
    return FileResponse(ROOT/draft['id']/work['picture'])


@app.get('/api/scr/delivery/{project}/audio')
def returned_audio(project:str,request:Request,reference:str|None=None):
    scope = delivery_scope(project,request)
    draft = delivery_record(scope)
    work = flow_state(draft).get('return')
    if not work or (reference is not None and work['id']!=reference):
        raise HTTPException(404,'此版本的对白轨已变化，请刷新')
    return FileResponse(ROOT/draft['id']/work['file'],media_type='audio/wav')


def remember_review_edit(state, work, author, finding_ids=(), cue=None, *, tags=False, edited=(), part=None, tag_cue=None):
    # The server owns attribution. An aggregate decision may contain several authors.
    if not author:
        raise HTTPException(403,'无法确认复核人')
    # A whole-line replacement must not bypass the per-word checks.
    affected = set(finding_ids)
    affected.update(f['id'] for f in work.get('findings',[]) if f.get('cue') in edited)
    for key in affected:
        old = state['decisions'].get(key)
        if not old:
            continue
        parts = old.get('parts') or {}
        owners = old.get('part_authors', {})
        indices = parts if part is None else [str(part)]
        protected = (any(owners.get(i, old.get('by')) != author for i in indices if i in parts)
                     if parts else old.get('by') != author)
        if protected:
            raise HTTPException(403,'不能覆盖其他成员的复核结果，请保留原标注')
    keys = ['edit:'+k for k in edited] + ['time:'+k for k in edited]
    for item in work.get('findings', []):
        if item['id'] in finding_ids and item.get('cue'):
            owner = work.get('review_authors', {}).get('edit:'+item['cue'])
            if owner and owner != author:
                raise HTTPException(403,'不能覆盖其他成员的台词修订')
    if cue is not None:
        keys.append('time:'+cue)
    if tags:
        keys.append('tag:'+tag_cue)
    owners = work.setdefault('review_authors', {})
    if any(owners.get(k, author) != author for k in keys):
        raise HTTPException(403,'不能修改其他成员的复核记录')
    history = work.setdefault('review_undo', [])
    entry = {'decisions': {key: state['decisions'].get(key) for key in finding_ids}}
    if cue is not None:
        entry['timing'] = {cue: work.get('cue_timing', {}).get(cue)}
    if edited:
        entry['edits'] = {key: work.get('cue_edits',{}).get(key) for key in edited}
        entry['timing'] = {key: work.get('cue_timing',{}).get(key) for key in edited}
    if tags:
        entry['retake_cues'] = list(work['retake_cues'])
    entry.update(author=author, owners={k:owners.get(k) for k in keys})
    owners.update(dict.fromkeys(keys,author))
    history.append(entry)
    del history[:-50]


@app.post('/api/scr/delivery/{project}/review-undo')
def undo_review(project:str,request:Request,body:dict):
    scope = delivery_scope(project,request,'director')
    with lock:
        draft = delivery_record(scope)
        state,work = checked_flow(draft,body)
        if not work or work.get('id')!=body.get('reference') or not work.get('review_undo'):
            raise HTTPException(409,'当前复核材料没有可撤销的操作')
        if not request.state.author or work['review_undo'][-1].get('author') != request.state.author:
            raise HTTPException(403,'最后一次操作不属于你，不能撤销')
        entry = work['review_undo'].pop()
        for target, previous in ((state['decisions'],entry['decisions']),
                                 (work.setdefault('review_authors',{}),entry.get('owners',{})),
                                 (work.setdefault('cue_timing',{}),entry.get('timing',{})),
                                 (work.setdefault('cue_edits',{}),entry.get('edits',{}))):
            for key,value in previous.items():
                if value is None:target.pop(key,None)
                else:target[key] = value
        if 'retake_cues' in entry:
            work['retake_cues'] = entry['retake_cues']
        state['revision']+=1
        save(draft)
        return {'revision':state['revision']}


def review_edit_text(value):
    if not isinstance(value,str) or not value.strip() or len(value)>12000:
        raise ValueError('请填写 12000 字以内的台词')
    return value.strip()


def review_edit_changes(action, body, rows, snapshot, work):
    rate = Fraction(snapshot['rate'])
    origin = snapshot['origin']
    drop = ';' in origin
    zero = frame(origin,rate,drop)
    cues = {cue['id']:cue for cue in rows}
    edits = work.get('cue_edits',{})
    def patch(cue_id, **fields):
        return {**edits.get(cue_id,{}),**fields}

    if action=='add':
        at = body.get('at')
        duration = work.get('duration') or snapshot.get('duration',0)
        limit = math.ceil(duration*rate)
        role = body.get('role')
        if type(at) is not int or not 0<=at<limit or not isinstance(role,str) or not role.strip() or len(role)>200:
            raise ValueError('请填写角色，并定位到有效的时间')
        start = zero+at
        next_start = min((frame(cue['in'],rate,drop) for cue in rows
                          if cue.get('in') and not cue.get('timing_unresolved') and frame(cue['in'],rate,drop)>start),
                         default=zero+limit)
        end = min(next_start,start+round(2*rate),zero+limit)
        return {uuid.uuid4().hex:{'text':review_edit_text(body.get('text')),'final_role':role.strip(),
                                  'character':'','in':clock(start,rate,drop),'out':clock(end,rate,drop),'reel':'台本'}}

    ids = body.get('cues')
    if not isinstance(ids,list) or not ids or any(not isinstance(i,str) or i not in cues for i in ids) or len(set(ids))!=len(ids):
        raise ValueError('请重新选择已确定的台词')
    if action!='merge' and len(ids)!=1:
        raise ValueError('请选择一句台词')
    first = cues[ids[0]]
    if action=='role':
        role = body.get('role')
        if not isinstance(role,str) or not role.strip() or len(role)>200 or any(ord(char)<32 for char in role):
            raise ValueError('请填写 200 字以内的角色名')
        role = role.strip()
        if role==first.get('final_role'):
            return {}
        return {first['id']:patch(first['id'],final_role=role,speaker_parts=[])}
    if action=='line':
        return {first['id']:patch(first['id'],text=review_edit_text(body.get('text')))}
    if action=='delete':
        return {first['id']:patch(first['id'],deleted=True)}
    if action=='split':
        text = first['text']
        offset = body.get('cursor')
        if type(offset) is not int or not 0<offset<len(text) or not text[:offset].strip() or not text[offset:].strip():
            raise ValueError('请在两个有台词的段落之间选择拆分点')
        if not first.get('out') or first.get('timing_unresolved'):
            raise ValueError('请先定位本句的起止时间')
        start,end = (frame(first[key],rate,drop) for key in ('in','out'))
        if end-start<2:
            raise ValueError('区段不足两帧，无法拆句')
        middle = clock(min(end-1,max(start+1,start+round((end-start)*offset/len(text)))),rate,drop)
        second = {key:first[key] for key in ('character','final_role','reel','section') if key in first}
        second.update(text=text[offset:].strip(),out=first['out'],after=first['id'])
        second['in'] = middle
        leading = patch(first['id'],text=text[:offset].strip(),out=middle,**{'in':first['in']})
        delivery_fields.split_roles(first,text,offset,[leading,second])
        for child in (leading,second):
            if 'role' in child:child['final_role'] = child.pop('role')
        return {first['id']:leading,uuid.uuid4().hex:second}
    if action=='merge' and len(ids)>=2:
        ordered = [cue for cue in rows if cue['id'] in ids]
        indexes = [i for i,cue in enumerate(rows) if cue['id'] in ids]
        first = ordered[0]
        if any(not c.get('out') or c.get('timing_unresolved') for c in ordered):
            raise ValueError('请先定位所选台词的起止时间')
        if body.get('multi') is not True:
            groups = {(c.get('final_role') or c['character'],c.get('reel'),c.get('section')) for c in ordered}
            if len(groups)!=1 or indexes[-1]-indexes[0]+1!=len(ids):
                raise ValueError('请选择同角色、同一段落内的相邻台词，或在轨道上多选')
        roles = dict.fromkeys(c.get('final_role','') for c in ordered)
        parts = []
        for cue in ordered:
            phrase = cue['text']
            if parts and re.fullmatch(r'[A-Za-z0-9]',parts[-1][0][-1:]) and re.match(r'[A-Za-z0-9]',phrase):
                parts[-1][0] += ' '
            parts.extend([piece,role] for piece,role in delivery_fields.role_parts(
                {**cue,'role':cue.get('final_role','')},phrase) if piece)
        text = review_edit_text(''.join(piece for piece,_ in parts))
        end = max((c['out'] for c in ordered),key=lambda tc:frame(tc,rate,drop))
        return {first['id']:patch(first['id'],text=text,out=end,final_role=' / '.join(filter(None,roles)),
                                  speaker_parts=parts,**{'in':first['in']}),
                **{cue['id']:patch(cue['id'],deleted=True) for cue in ordered[1:]}}
    raise ValueError('请选择有效的台词编辑操作')


@app.post('/api/scr/delivery/{project}/cue-edit')
def edit_review_cue(project:str,request:Request,body:dict):
    scope = delivery_scope(project,request,'director')
    with lock:
        draft = delivery_record(scope)
        state,work = checked_flow(draft,body)
        if not work or work['id']!=body.get('reference') or work['status']!='ready':
            raise HTTPException(409,'复核材料已更新，请重新选择')
        snapshot = review_snapshot(draft['id'],work)
        script = review_basis(snapshot)
        findings,decisions,tags = effective_review(work,state['decisions'],script)
        pending = {f['cue'] for f in findings if f['cue'] and decisions.get(f['id'],{}).get('action') in (None,'partial','retake')}
        pending.update(tags)
        resolved = [f for f in findings if decisions.get(f['id'],{}).get('action') not in (None,'partial','retake')]
        cues = [{**cue,'text':scr_delivery.spoken_text(cue['text'])} for cue in
                scr_delivery.signed_script(script,resolved,decisions,work.get('cue_timing'),work.get('cue_edits'))]
        roles = scr_delivery.display_roles(script)
        for cue in cues:
            if cue.get('character') in roles:
                cue.setdefault('final_role',roles[cue['character']])
        action = body.get('action')
        ids = body.get('cues',[])
        if action not in ('role','add') and (not isinstance(ids,list) or any(not isinstance(i,str) or i in pending for i in ids)):
            raise HTTPException(422,'请先确认所选台词的复核差异')
        try:
            changes = review_edit_changes(action,body,cues,snapshot,work)
        except ValueError as exc:
            raise HTTPException(422,str(exc)) from exc
        if not changes:
            return {'revision':state['revision']}
        remember_review_edit(state,work,request.state.author,edited=changes)
        work.setdefault('cue_edits',{}).update(changes)
        if action in ('split','merge','delete'):
            for cue_id in changes:
                work.get('cue_timing',{}).pop(cue_id,None)
        state['revision']+=1
        save(draft)
        return {'revision':state['revision']}


def review_finding(draft,body):
    state,work = checked_flow(draft,body)
    if not work or work['status']!='ready':
        raise HTTPException(409,'请等待本轮实录转写复核')
    script = review_basis(review_snapshot(draft['id'],work))
    findings,decisions,_ = effective_review(work,state['decisions'],script)
    finding = next((row for row in findings if row['id']==body.get('finding')),None)
    if not finding:
        raise HTTPException(404,'这条复核记录已变化，请重新读入')
    return state,work,finding,decisions.get(finding['id'],{})


def selected_review_choice(body,finding,previous):
    try:
        if 'part' in body:
            return scr_delivery.review_word_choice(body.get('choice'),finding,previous,body['part'])
        return scr_delivery.review_choice(body.get('choice'),finding)
    except ValueError as exc:
        raise HTTPException(422,str(exc)) from exc


@app.post('/api/scr/delivery/{project}/review-preview')
def preview_review_choice(project:str,request:Request,body:dict):
    draft = delivery_record(delivery_scope(project,request,'director'))
    state,work,finding,previous = review_finding(draft,body)
    if work['id']!=body.get('reference'):
        raise HTTPException(409,'复核材料已替换，请重新选择')
    choice = selected_review_choice(body,finding,previous)
    if finding['kind']=='改词':
        preview = scr_delivery.review_text_preview(finding,choice)
        return dict(text=preview['preview_text'],adopted=preview['preview_adopted'],revision=state['revision'])
    return dict(text=finding['actual'] if choice['action']=='actual' else finding['source'],
                adopted=[],revision=state['revision'])


@app.post('/api/scr/delivery/{project}/review')
def review_return(project:str,request:Request,body:dict):
    scope = delivery_scope(project,request,'director')
    with lock:
        draft = delivery_record(scope)
        state,work,finding,previous = review_finding(draft,body)
        if body.get('choice')=={'action':'non_dialogue'}:
            cue = finding['cue']
            edits = work.setdefault('cue_edits',{})
            if finding['kind']!='漏录' or not cue or 'part' in body or edits.get(cue,{}).get('deleted'):
                raise HTTPException(422,'请从漏录项选择需要标为非台词的原句')
            remember_review_edit(state,work,request.state.author,edited=[cue])
            edits[cue] = {**edits.get(cue,{}),'deleted':True,'non_dialogue':True}
            state['revision']+=1
            save(draft)
            return {'revision':state['revision']}
        timing_cue = finding['cue'] if finding['kind']=='时间偏移' else None
        if body.get('choice')=={'action':'reset'} and 'part' not in body:
            if finding['id'] in state['decisions']:
                remember_review_edit(state,work,request.state.author,[finding['id']],timing_cue)
                state['decisions'].pop(finding['id'])
                if timing_cue:work.get('cue_timing',{}).pop(timing_cue,None)
                state['revision']+=1
                save(draft)
            return {'revision':state['revision']}
        choice = selected_review_choice(body,finding,previous)
        remember_review_edit(state,work,request.state.author,[finding['id']],timing_cue,tags=choice['action']=='retake',
                             part=body.get('part'),tag_cue=finding['cue'])
        if 'part' in body:
            choice['part_authors'] = {i:previous.get('part_authors',{}).get(i,previous.get('by') or request.state.author)
                                      for i in choice['parts']}
            choice['part_authors'][str(body['part'])] = request.state.author
        if choice['action']=='retake':  # Older clients submit the tag as a decision.
            work['retake_cues'] = sorted(set(work['retake_cues']) | {finding['cue']})
        else:
            state['decisions'][finding['id']] = choice | {'by':request.state.author}
            if finding['kind']=='时间偏移':
                work.get('cue_timing',{}).pop(finding['cue'],None)
        state['revision'] += 1
        save(draft)
        return {'revision':state['revision']}


def checked_flow(draft,body):
    state = flow_state(draft)
    if state['revision']!=body.get('revision') or state.get('final_receipt'):
        raise HTTPException(409,'交付资料有更新或已签定，请刷新核对')
    return state,state.get('return')


@app.post('/api/scr/delivery/{project}/timing')
def review_timing(project:str,request:Request,body:dict):
    scope = delivery_scope(project,request,'director')
    with lock:
        draft = delivery_record(scope)
        state,work = checked_flow(draft,body)
        if not work or work['id']!=body.get('reference') or work['status']!='ready':
            raise HTTPException(409,'复核材料已更新，请重新选择')
        cue_id = body.get('cue')
        snapshot = review_snapshot(draft['id'],work)
        script = review_basis(snapshot)
        findings,_,_ = effective_review(work,state['decisions'],script)
        extra_ids = {f['id'] for f in findings if not f['cue']}
        editable = scr_delivery.apply_cue_edits(script['cues'],work.get('cue_edits'))
        if not isinstance(cue_id,str) or work.get('cue_edits',{}).get(cue_id,{}).get('deleted') or (
                cue_id not in extra_ids and not any(c['id']==cue_id for c in editable)):
            raise HTTPException(422,'请重新选择本轮台词')
        if body.get('mode')=='speech':
            hit = next((f for f in findings if f['cue']==cue_id and f['kind'] in ('时间偏移','待定位') and f['actual'] and f['end']),None)
            if not hit:
                hit = matched_review_cues(snapshot,script,review_segments(draft['id'],work)).get(cue_id)
            if not hit or not hit['start'] or not hit['end']:
                raise HTTPException(422,'本句没有独立的实录起止时间')
            pair = dict(start=hit['start'],end=hit['end'],mode='speech')
        elif body.get('mode')=='manual':
            a,b = body.get('a'),body.get('b')
            rate = Fraction(snapshot['rate'])
            duration = work.get('duration') or snapshot.get('duration',0)
            if type(a) is not int or type(b) is not int or not 0<=a<b<=math.ceil(duration*rate):
                raise HTTPException(422,'区段超出本轮实录时长')
            drop = ';' in snapshot['origin']
            zero = frame(snapshot['origin'],rate,drop)
            pair = dict(start=clock(zero+a,rate,drop),end=clock(zero+b,rate,drop),mode='manual')
        else:
            raise HTTPException(422,'请选择对齐或手动调时')
        timing_findings = [item['id'] for item in findings if item['cue']==cue_id and item['kind']=='时间偏移']
        remember_review_edit(state,work,request.state.author,timing_findings,cue_id)
        for finding_id in timing_findings:
            state['decisions'][finding_id] = {'action':'actual','text':'','role':'','manual_timing':pair['mode']=='manual','by':request.state.author}
        work.setdefault('cue_timing',{})[cue_id] = pair
        state['revision']+=1
        save(draft)
        return {'revision':state['revision'],'timing':pair}


@app.post('/api/scr/delivery/{project}/retake-tag')
def tag_review_cue(project:str,request:Request,body:dict):
    scope = delivery_scope(project,request,'director')
    with lock:
        draft = delivery_record(scope)
        state,work = checked_flow(draft,body)
        if not work or work['status']!='ready' or work['id']!=body.get('reference'):
            raise HTTPException(409,'复核材料已更新，请重新打开本句')
        cue,enabled = body.get('cue'),body.get('enabled')
        if not isinstance(cue,str) or type(enabled) is not bool:
            raise HTTPException(422,'请指定台词和补录状态')
        snapshot = review_snapshot(draft['id'],work)
        if not any(row['id']==cue for row in scr_delivery.apply_cue_edits(review_basis(snapshot)['cues'],work.get('cue_edits'))):
            raise HTTPException(422,'这条内容不在本轮复核台本中')
        tags = set(work['retake_cues'])
        if enabled:tags.add(cue)
        else:tags.discard(cue)
        if sorted(tags)!=work['retake_cues']:
            remember_review_edit(state,work,request.state.author,tags=True,tag_cue=cue)
            work['retake_cues'] = sorted(tags)
            state['revision'] += 1
            save(draft)
        return {'revision':state['revision']}


@app.post('/api/scr/delivery/{project}/retake')
def return_for_retake(project:str,request:Request,body:dict):
    scope = delivery_scope(project,request,'director')
    with lock:
        draft = delivery_record(scope)
        state,work = checked_flow(draft,body)
        if not work or work['status']!='ready' or (scope['adopted'] or 0)!=work['version']:
            raise HTTPException(409,'请先核对当前已接收版本的回录')
        snapshot = review_snapshot(draft['id'],work)
        basis = review_basis(snapshot)
        findings,decisions,cue_ids = effective_review(work,state['decisions'],basis)
        if not cue_ids:
            raise HTTPException(422,'请先标记待补录的指定台词')
        prior = state.get('retake_handoff')
        same = prior and prior['reference']==work['id'] and prior['cues']==cue_ids
        if not work['version']:
            if same:return prior
            state['retake_handoff']=dict(reference=work['id'],version=0,cues=cue_ids,submitted=False,manual=True)
            state['revision']+=1
            save(draft)
            return state['retake_handoff']
        authoring=record(scope['job']) if scope['job']!=draft['id'] else draft
        if same and prior.get('submitted'):
            return prior
        if same:
            version = prior['version']
        else:
            version = max(authoring['revision'],scope.get('submitted') or 0)+1
            authoring['revision'] = version
            if authoring is not draft:save(authoring)
            state['retake_handoff'] = dict(reference=work['id'],version=version,cues=cue_ids,submitted=False)
        choices = {}
        for f in findings:
            if f['cue'] not in cue_ids or f['id'] not in decisions:continue
            choice = decisions[f['id']]
            if choice['action']=='partial':
                for i,change in enumerate(scr_delivery.word_changes(f)):
                    if change and str(i) not in choice['parts']:
                        choice=scr_delivery.review_word_choice({'action':'keep'},f,choice,i)
            choices[f['id']]=choice
        if choices or work.get('cue_timing') or work.get('cue_edits'):
            selected=[f for f in findings if f['id'] in choices]
            revised=scr_delivery.signed_script(basis,selected,choices,work.get('cue_timing'),work.get('cue_edits'))
            apply_review_cues(snapshot,basis,[c for c in revised if c['id'] in cue_ids],False,request.state.author)
        cue_revisions = snapshot.get('scr_cue_revisions',{}) | dict.fromkeys(cue_ids,version)
        snapshot.update(revision=version,scr_retake=cue_ids,scr_cue_revisions=cue_revisions,scr_schedule_package=True)
        script = recording_script(snapshot,synthetic=scr_workspace.preview())
        path = STATE/(scope['job']+'.submitted.'+str(version))
        temporary = path.with_suffix('.'+str(version)+'.tmp')
        temporary.write_text(json.dumps(snapshot,ensure_ascii=False))
        temporary.replace(path)
        save(draft)
    receipt = scr_workspace.iam(request,'/v1/projects/'+project+'/stage-script','POST',{'action':'submit','script':script})
    if receipt.get('version')!=version:
        raise HTTPException(502,'补录提交回执与预期版本不一致')
    with lock:
        draft = delivery_record(scope)
        state = flow_state(draft)
        current = state['retake_handoff']
        if current['version']!=version:
            raise HTTPException(409,'有另一份补录范围已更新，请刷新核对')
        current['submitted'] = True
        state['revision'] += 1
        authoring=record(scope['job']) if scope['job']!=draft['id'] else draft
        mark_rec_submission(authoring,version)
        authoring['submitted_revision'] = version
        if authoring is not draft:save(authoring)
        save(draft)
        return current


@app.post('/api/scr/delivery/{project}/credits/{table}')
def save_credits(project:str,table:str,request:Request,body:dict):
    if table not in ('cast','crew'):
        raise HTTPException(404)
    scope = delivery_scope(project,request,'director' if table=='cast' else 'crew')
    with lock:
        draft = delivery_record(scope)
        state,_ = checked_flow(draft,body)
        try:
            rows = scr_delivery.credit_rows(body.get('rows'))
        except ValueError as exc:
            raise HTTPException(422,str(exc))
        if type(body.get('confirm')) is not bool:
            raise HTTPException(422,'请明确确认署名状态')
        if body['confirm'] and not rows:
            raise HTTPException(422,'请先填写需要正式署名的人员')
        state['credits'][table] = {'rows':rows,'confirmed_by':request.state.author if body['confirm'] else None}
        state['revision'] += 1
        save(draft)
        return {'revision':state['revision']}


def apply_review_cues(job, basis, signed, external, author, deleted=()):
    """Merge confirmed review lines into the same rows read by the editor and exports."""
    roles = scr_delivery.display_roles(basis)
    before = {c['id']:c for c in basis['cues']}
    rows = job['rows'] + job.get('other_rows',[]) + job.get('added_subtitles',[])
    by_id = {r['cue_id']:r for r in rows}
    rate,drop,offset = dt.base(job)
    media = bool(job.get('media'))
    def text_of(row):
        if media and not row.get('added'):
            return row['review_text'] if 'review_text' in row else (row['subtitle_text'] if 'subtitle_text' in row else dialogue_text(job,row))
        return dt.text_of(job,row)
    def original_row(cue_id, original):
        row=by_id.get(cue_id)
        if row is not None or not original or not external:
            return row
        role=roles.get(original['character'],'')
        matches=[r for r in rows if r.get('status') not in ('excluded','merged') and r.get('role')==role]
        timed=[r for r in matches if original.get('out') and r.get('in')==original['in']]
        same=[r for r in matches if text_of(r)==original['text']]
        choices=[r for r in timed if r in same] or timed or same
        if len(choices)>1:
            raise ValueError('有多行同角色、同内容或同时间码，无法确定要更新的原句：'+original['text'][:32])
        return choices[0] if choices else None

    removed=[]
    for cue_id in deleted:
        original=before.get(cue_id)
        if not original:
            continue
        row=original_row(cue_id,original)
        if not row:
            if not external:
                raise ValueError('被移出的原句已变化，请重新核对')
            continue
        if not external and text_of(row)!=original['text']:
            raise ValueError('被移出的原句已有新修改，请重新核对：'+original['text'][:32])
        if any(item['cue_id']==row['cue_id'] for item in removed):
            raise ValueError('多条移出记录对应同一句原稿，请重新核对')
        removed.append(row)
    claimed={row['cue_id'] for row in removed}
    for cue in signed:
        original=before.get(cue['id'])
        role=cue.get('final_role',roles.get(cue['character'],''))
        if original==cue and not external:
            continue
        row=original_row(cue['id'],original)
        if row is None and original and not external:
            raise ValueError('原任务的台词已移除，请重新核对定稿')
        pair=None
        if cue.get('out'):
            pair=[frame(cue[k],rate,drop)-offset for k in ('in','out')]
            if pair[0]<0 or pair[1]<=pair[0] or media and pair[1]>math.ceil(job['duration']*rate):
                raise ValueError('复核台词的时间码超出原任务范围：'+cue['text'][:32])
        if row is None:
            row=dict(added=True,added_id=uuid.uuid4().hex,added_by=[author],cue_id=cue['id'],
                     prompt_version=1,line=0,a=0,b=0,group='新增字幕',order=len(rows),
                     section='',ids=[],note='')
            if media:job.setdefault('added_subtitles',[]).append(row)
            else:
                job['rows'].append(row)
                job['intervals'].append(None)
        elif row['cue_id'] in claimed:
            raise ValueError('两条复核台词对应同一原句，请核对定稿')
        elif original and not external and original['text']!=cue['text'] and text_of(row) not in (original['text'],cue['text']):
            raise ValueError('原任务的这句台词已有新修改，请核对：'+text_of(row)[:32])
        claimed.add(row['cue_id'])
        if original and not external:
            if original['text']==cue['text']:cue={**cue,'text':text_of(row)}
            if 'final_role' not in cue:role=row.get('role',role)
            if (original.get('in'),original.get('out'))==(cue.get('in'),cue.get('out')):
                pair=None
                if row.get('out'):
                    cue={**cue,'in':row['in'],'out':row['out']}
                    pair=[frame(row[k],rate,drop)-offset for k in ('in','out')]
        if media and not row.get('added'):
            row.update(subtitle_text=cue['text'],words_edited=True)
            if 'review_text' in row:row['review_text']=cue['text']
            if pair:
                row['ids']=[i for i,seg in enumerate(job['segments'])
                            if seg['start']*float(rate)<pair[1] and seg['end']*float(rate)>pair[0]]
        else:row['corrected_text']=cue['text']
        if 'speaker_parts' in cue:row['speaker_parts']=cue['speaker_parts']
        if not media and row in job['rows']:
            job['intervals'][job['rows'].index(row)]=pair
        row.update(role=role,bound_role=True,human_confirmed=True,reason='人工确认',
                   status='ready' if pair else 'review',held_interval=pair)
        if pair:row.update({k:cue[k] for k in ('in','out')})
        else:
            row.pop('in',None)
            row.pop('out',None)
    for row in removed:
        row.update(status='excluded',reason='复核移出交付',human_confirmed=False)
        row.pop('kind',None)
    job['revision']+=1


@app.post('/api/scr/delivery/{project}/sign')
def sign_delivery(project:str,request:Request,body:dict):
    scope = delivery_scope(project,request,'director')
    with lock:
        draft = delivery_record(scope)
        state = flow_state(draft)
        work = state.get('return')
        original = authoring_record(scope,draft)
        if not original:
            raise HTTPException(409,'请先关联原台本任务，再确认本轮复核')
        prior = original.get('scr_review_versions',{}).get((work or {}).get('id'))
        if prior and state.get('final_receipt',{}).get('task_revision')==prior:
            return state['final_receipt']
        if body.get('revision')!=state['revision'] or (not prior and body.get('task_revision')!=original['revision']):
            raise HTTPException(409,'台本或复核决定已更新，请刷新后确认')
        if not work or work['status']!='ready' or (scope['submitted'] or 0)!=work['version']:
            raise HTTPException(409,'请等待当前台本版本的对白复核完成')
        snapshot = review_snapshot(draft['id'],work)
        script = review_basis(snapshot)
        findings,decisions,tags = effective_review(work,state['decisions'],script)
        if tags:
            raise HTTPException(409,'仍有需补录台词，请核对补录标记后再签定')
        if len(decisions)!=len(findings) or any(choice['action']=='partial' for choice in decisions.values()):
            raise HTTPException(409,'请逐条完成实录复核')
        try:
            cues = scr_delivery.signed_script(script,findings,decisions,work.get('cue_timing'),work.get('cue_edits'))
        except ValueError as exc:
            raise HTTPException(422,str(exc))
        if not prior:
            try:
                deleted = [key for key,edit in work.get('cue_edits',{}).items() if edit.get('deleted')]
                apply_review_cues(original,script,cues,bool(work.get('documents',{}).get('script')),request.state.author,deleted)
            except ValueError as exc:
                raise HTTPException(409,str(exc))
            cast=state['credits'].get('cast',{}).get('rows')
            if cast is None and work.get('documents',{}).get('cast'):cast=work.get('basis_cast')
            crew=state['credits'].get('crew',{}).get('rows')
            if cast is not None or crew is not None:
                prior_rows=cast_caption_rows(original)
                actor_groups={'配音演员','其他配音演员'}
                people=([r for r in prior_rows if r[0] in actor_groups] if cast is None else
                        [['配音演员' if r['role'] else '其他配音演员',r['role'],r['credit'] or r['name']] for r in cast])
                staff=([r for r in prior_rows if r[0] not in actor_groups] if crew is None else
                      [[r['role'],'',r['credit'] or r['name']] for r in crew])
                original.pop('scr_caption_rows',None)
                original['scr_caption_base']=cast_caption_rows(original)
                original['scr_caption_rows']=staff+people
            prior=original['revision']
            original.setdefault('scr_review_versions',{})[work['id']]=prior
            if original is not draft:save(original)
        receipt = dict(version=work['version'],reference=work['id'],by=request.state.author,task_revision=prior)
        cast=state['credits'].get('cast',{}).get('rows') or work.get('basis_cast') or snapshot_cast(authoring_record(scope,draft))
        crew=state['credits'].get('crew',{}).get('rows',[])
        state['final'] = dict(receipt,script=script,cues=cues,rate=snapshot['rate'],origin=snapshot['origin'],
                              title=snapshot['title'],cast=cast,crew=crew)
        state['final_receipt'] = receipt
        state['revision'] += 1
        save(draft)
        return receipt


@app.post('/api/scr/delivery/{project}/current-export')
def current_delivery_export(project:str,request:Request,body:dict):
    scope = delivery_scope(project,request,'director')
    if not scope.get('job'):
        raise HTTPException(409,'请先打开已有台本任务')
    with lock:
        draft = record(scope['job'])
        if 'revision' in body and body['revision'] != draft['revision']:
            raise HTTPException(409,'台本已有修改，请刷新后再导出')
        credits = flow_state(delivery_record(scope))['credits']
        snapshot = dict(draft,delivery_layout_version=2,
                        confirmed_content_only=bool(draft.get('scr_director_confirmation')))
        script = review_basis(snapshot)
        package = dict(script=script,cues=script['cues'],title=draft['title'],rate=draft['rate'],
                       origin=draft['origin'],reference=draft['id'],
                       cast=credits.get('cast',{}).get('rows',snapshot_cast(draft)),
                       crew=credits.get('crew',{}).get('rows',[]))
    try:
        data,mime,name = scr_delivery.deliver(package,body.get('format'),body.get('part'),
            body.get('language','zh'),body.get('columns'),body.get('parallel',False))
    except (ValueError,TypeError) as exc:
        raise HTTPException(422,str(exc))
    return Response(data,media_type=mime,headers={'Content-Disposition':f'attachment; filename="{name}"'})


@app.post('/api/scr/delivery/{project}/export')
def final_download(project:str,request:Request,body:dict):
    scope = delivery_scope(project,request)
    draft = delivery_record(scope)
    signed = flow_state(draft).get('final')
    if not signed:
        raise HTTPException(409,'请先签定最终交付版')
    if (body.get('reference',signed['reference'])!=signed['reference'] or
            body.get('task_revision',signed['task_revision'])!=signed['task_revision'] or
            (scope.get('submitted') or 0)!=signed['version'] or
            authoring_record(scope,draft).get('revision')!=signed['task_revision']):
        raise HTTPException(409,'交付版本已变化，请重新核对签定稿')
    try:
        data,mime,name = scr_delivery.deliver(signed,body.get('format'),body.get('part'),body.get('language','zh'),
                                               body.get('columns'),body.get('parallel',False))
    except (ValueError,TypeError) as exc:
        raise HTTPException(422,str(exc))
    return Response(data,media_type=mime,headers={'Content-Disposition':f'attachment; filename="{name}"'})


def scr_document(filename, data, rate, origin, mode, *, review=False):
    draft = dict(kind='document', title=Path(filename or '台词本').stem, revision=1, status='待校对',
                 source_format=Path(filename).suffix.lower()[1:], segments=[], rate=rate or '25',
                 origin=origin or '01:00:00:00', pace=220, open_frame=None, scr_director_confirmation=True)
    try:
        return scr_import.import_document(filename, data, draft, mode,review=review)
    except BadZipFile:
        raise HTTPException(422,'无法读取此台本，请在文档应用中打开并重新另存后再试')
    except (ValueError, OSError, subprocess.SubprocessError, IndexError, KeyError, ET.ParseError, UnicodeError) as exc:
        raise HTTPException(422,str(exc) if isinstance(exc,ValueError) else '无法读取台本，请核对文件格式')


def book_number(name):
    match=re.search(r'(?i)(?<![a-z])r(?:eel)?[ _.-]*(\d{1,2})(?!\d)|第([一二三四五六七八九十\d]+)[本卷]',Path(name).stem)
    if not match:return None
    tag=match[1] or match[2]
    if tag.isdigit():return int(tag)
    digits='〇一二三四五六七八九'
    if tag.count('十')==1:
        a,b=tag.split('十')
        if len(a)<2 and len(b)<2 and a in digits and b in digits:return 10*digits.index(a or '一')+digits.index(b or '〇')
    if len(tag)==1 and tag in digits:return digits.index(tag)
    raise HTTPException(422,'请核对文件卷号')


def book_media(request,project):
    plan=scr_workspace.iam(request,scr_import_scope(project)+'/media')
    return [v for v in plan.get('reels',[]) if v.get('video') and 'SCR' in plan.get('roles',{}).get(v['id'].lower()+':video',['SCR'])]


def multi_document(files,rate,origin,mode,media=()):
    """Join by verified reel. Keep originals in a deterministic archive for source lookup."""
    import io,zipfile
    if not 2<=len(files)<=23:raise HTTPException(422,'请选择 2 至 23 份分卷台本')
    windows={v['number']:v for v in media}
    if len(windows)!=len(media):raise HTTPException(422,'视频卷号重复，请核对素材')
    if len(windows)>1:
        last_end=None
        for index,v in sorted(windows.items()):
            try:
                start=scr_import.frame(v['origin'],Fraction(rate),';' in origin)
            except (ValueError,KeyError):
                raise HTTPException(422,f'R{index} 首帧无效')
            if last_end is not None and start<last_end:
                raise HTTPException(422,f'R{index} 与前卷时码重叠，请核对项目视频')
            last_end=start+max(1,round((v.get('duration') or 0)*Fraction(rate)))
    if len(windows)==1:
        only=next(iter(windows.values()))
        if only.get('clockLabel') and abs(float(only['clockLabel'].split()[0])-float(Fraction(rate)))>.001:
            raise HTTPException(422,'请核对整片帧率')
    parts={}
    total=0
    for source in files:
        name=Path((source.filename or '').replace(chr(92),'/')).name
        if not name or name in ('.','..') or not name.isprintable():raise HTTPException(422,'请核对文件名')
        data=source.file.read(32_000_001-total)
        total+=len(data)
        if total>32_000_000:raise HTTPException(422,'台本合计超过 32 MB')
        part=scr_document(name,data,rate,origin,mode)
        n=book_number(name)
        stamps=[r['source_values']['in'] for r in part['rows'] if r['source_values']['in']]
        if n is None and stamps and re.match(r'^\d\d:',stamps[0]) and part['source_format'] not in ('srt','vtt'):
            n=int(stamps[0][:2])
        if not n or n>23 or n in parts:raise HTTPException(422,f'{name} 卷号不明确或重复，请在文件名标明 R 几')
        if len(windows)>1 and n not in windows:raise HTTPException(422,f'R{n} 未匹配到视频，请核对卷号')
        parts[n]=(name,data,part)
    master=dict(parts[min(parts)][2])
    base,drop,zero=scr_import.timing.base(master)
    master.update(title='分卷台本',lines=[],rows=[],other_rows=[],groups=[],scr_books=[],source_format='zip')
    pairs=[]
    buf=io.BytesIO()
    with zipfile.ZipFile(buf,'w') as archive:
        for n,(name,data,part) in sorted(parts.items()):
            marker=f'R{n}'
            video=windows.get(n,{}) if len(windows)>1 else {}
            start=video.get('origin') or f'{n:02}:00:00'+(';' if drop else ':')+'00'
            try:offset=scr_import.frame(start,base,drop)-zero
            except ValueError:raise HTTPException(422,marker+' 首帧无效')
            if offset<0:raise HTTPException(422,marker+' 早于台本起点')
            if video.get('clockLabel') and abs(float(video['clockLabel'].split()[0])-float(base))>.001:
                raise HTTPException(422,marker+' 帧率不一致')
            archive.writestr(zipfile.ZipInfo(marker+'/'+name),data)
            if mode!='untimed':
                # Use the established SCR reading-time rule for an IN without an OUT.
                duration=video.get('duration') or 3600
                estimates=scr_import.source_intervals(dict(part,kind='media',duration=duration+offset/float(base)))
                for idx,estimate in estimates.items():
                    row=part['rows'][idx]
                    if part['intervals'][idx] is None and row['source_values'].get('in') and not row['source_values'].get('out'):
                        part['intervals'][idx]=estimate
                        row['reason']='原台本入点，出点待核对'
            first=len(master['lines'])
            master['scr_books'].append(dict(reel=marker,name=name,origin=start,video=video.get('id'),first=first,count=len(part['rows'])))
            master['lines'].extend(part['lines'])
            master['groups']=list(dict.fromkeys(master['groups']+part['groups']))
            for key in ('rows','other_rows'):
                for row in part[key]:
                    row['line']+=first
                    row['order']=row.get('order',row['line']-first)+first
                    row['source_reel']=marker
                    master[key].append(row)
            for row,pair in zip(part['rows'],part['intervals']):
                if pair is not None:
                    if part['source_format'] in ('srt','vtt'):
                        pair=[v+offset for v in pair]
                        row['source_relative']=dict(row['source_values'])
                        for field,value in zip(('in','out'),pair):
                            row['source_values'][field]=scr_import.clock(value+zero,base,drop)
                    if pair[0]<offset or (video.get('duration') and pair[1]>offset+round(video['duration']*float(base))):
                        raise HTTPException(422,marker+' 台词超出画面，请核对首帧')
                    if len(windows)<=1 and int(scr_import.clock(pair[0]+zero,base,drop)[:2])!=n:
                        raise HTTPException(422,marker+' 与台词时间码不符')
                elif mode!='untimed' and row['source_values']['in'] and row['source_values']['out']:
                    raise HTTPException(422,marker+' 台词时码需要核对')
                pairs.append(pair)
    kinds={p['scr_source_type'] for _,_,p in parts.values()}
    master['scr_source_type']=next(iter(kinds)) if len(kinds)==1 else 'mixed'
    try:scr_import.timing.assign(master,pairs)
    except ValueError as error:raise HTTPException(422,str(error))
    return '分卷台本.zip',buf.getvalue(),master


def revise_book(draft,upload,media):
    """Replace exactly one source in an unsubmitted SCR workbook. Keep untouched manual rows."""
    marker='R'+str(book_number(upload.filename or ''))
    books={book['reel']:book for book in draft['scr_books']}
    if marker not in books:raise HTTPException(422,'请在文件名注明要更换的卷号，例如 R2')
    if draft.get('media') or draft.get('scr_confirmed') or draft.get('scr_cast') or draft.get('scr_delivery_flow'):
        raise HTTPException(409,'当前工作稿已有分析、选角或交接记录，已保留原稿')
    asset=draft['scr_document_asset']
    original=ROOT/draft['id']/Path(asset['file']).name
    if not original.is_file() or hashlib.sha256(original.read_bytes()).hexdigest()!=asset['sha256']:
        raise HTTPException(409,'原始分卷文件未通过核对，已保留原稿')
    sources=[]
    with ZipFile(original) as archive:
        for reel,book in books.items():
            if reel==marker:
                sources.append(upload)
            else:
                sources.append(UploadFile(io.BytesIO(archive.read(reel+'/'+book['name'])),filename=book['name']))
    name,data,fresh=multi_document(sources,draft['rate'],draft['origin'],'auto',media)
    if hashlib.sha256(data).hexdigest()==asset['sha256']:raise HTTPException(422,'该卷未变化')
    if any(b['origin']!=books[b['reel']]['origin'] for b in fresh['scr_books']):
        raise HTTPException(409,'项目首帧已变化，请先核对播放列表')
    if any(r.get('source_reel') not in books or r.get('spans') or r.get('added_id')
           for k in ('rows','other_rows') for r in draft.get(k,[])):
        raise HTTPException(409,'台词已拆合或新增，需先核对归属，原稿保留')
    result=copy.deepcopy(draft)
    for key in ('lines','scr_books','groups','source_format','scr_source_type'):result[key]=fresh[key]
    for key in ('document_undo','structure_undo','redo_stack','last_document_action','scr_import_digest'):result.pop(key,None)
    result.update(rows=[],other_rows=[],intervals=[])
    counts=dict(reel=marker,changed=0,added=0,removed=0)
    def shift(value,delta):
        if isinstance(value,list):return [shift(v,delta) for v in value]
        if isinstance(value,dict):
            return {k:v+delta if k in ('line','order') and type(v)==int else shift(v,delta) for k,v in value.items()}
        return value
    manually_changed={key for edit in draft.get('scr_edit_credits',[]) for key in edit['changes']}
    def protected(row):
        return (row.get('cue_id') in manually_changed or row.get('note') or row.get('human_confirmed')
                or row.get('note_anchors') or row.get('status') in ('excluded','merged'))
    def stable(row):
        src=row.get('source_values') or {}
        if not src.get('in'):return None
        return (src.get('in'),src.get('role'),src.get('out'))
    def rows(doc,key,reel):
        return [(i,r) for i,r in enumerate(doc[key]) if r['source_reel']==reel]
    for book in result['scr_books']:
        reel=book['reel']
        for key in ('rows','other_rows'):
            old=rows(draft,key,reel)
            if reel!=marker:
                for i,r in old:
                    result[key].append(shift(r,book['first']-books[reel]['first']))
                    if key=='rows':result['intervals'].append(draft['intervals'][i])
                continue
            new=rows(fresh,key,reel)
            if key=='other_rows':
                if any(protected(row) for _,row in old):raise HTTPException(409,marker+' 段标有人工修改，请先核对')
                for _,row in new:result[key].append(dict(row,cue_id=uuid.uuid4().hex))
                continue
            from collections import Counter
            multiplicity=Counter(stable(r) for _,r in new)
            matches={}
            for i,r in old:matches.setdefault(stable(r),[]).append((i,r))
            matched=set()
            for j,row in new:
                identity=stable(row)
                interval=fresh['intervals'][j]
                if identity and len(matches.get(identity,[]))==1 and multiplicity[identity]==1:
                    i,previous=matches[identity][0]
                    matched.add(i)
                    if previous['source_values']==row['source_values']:
                        row=shift(previous,row['line']-previous['line'])
                        interval=draft['intervals'][i]
                    else:
                        if protected(previous):
                            raise HTTPException(409,marker+' 改动涉及已确认台词或备注，请先核对')
                        row=dict(row,cue_id=previous['cue_id'])
                        counts['changed']+=1
                else:
                    counts['added']+=1
                    row=dict(row,cue_id=uuid.uuid4().hex)
                result[key].append(row)
                result['intervals'].append(interval)
            if any(i not in matched and protected(r) for i,r in old):
                raise HTTPException(409,marker+' 有已确认台词或备注无法匹配，已保留原稿')
            counts['removed']=len(old)-len(matched)
    result['duration']=max((pair[1] for pair in result['intervals'] if pair),default=0)/float(Fraction(draft['rate']))
    return name,data,result,counts


@app.post('/api/scr/import-preview')
def scr_import_preview(request: Request, script: UploadFile=File(...), rate: str=Form('25'),
                       origin: str=Form('01:00:00:00'), mode: str=Form('auto'), extra_scripts: list[UploadFile] | None=File(None), media_project:str=Form(''),book_revision:int|None=Form(None)):
    if not scr_workspace.enabled():
        raise HTTPException(404)
    scr_workspace.iam(request, '/v1/me')
    if type(book_revision) is int:
        if not scr_trial(request):raise HTTPException(404)
        scope=scr_workspace.iam(request,scr_import_scope(media_project))
        draft=record(scope.get('job') or '')
        if scope['role']=='reader' or scope.get('submitted') is not None or not draft.get('scr_books') or draft['revision']!=book_revision:
            raise HTTPException(409,'任务状态已变化，请重新打开')
        return revise_book(draft,script,book_media(request,media_project))[3]
    if isinstance(extra_scripts,list) and extra_scripts:
        if not scr_trial(request):raise HTTPException(404)
        media=book_media(request,media_project) if media_project else []
        _,_,draft=multi_document([script,*extra_scripts],rate,origin,mode,media)
        return dict(scr_import.preview(draft),books=[v['reel'] for v in draft['scr_books']])
    return scr_import.preview(scr_document(script.filename or '', script.file.read(32_000_001), rate, origin, mode))


def cast_context(key,request,include_source_names=False):
    if not scr_workspace.enabled():
        raise HTTPException(404)
    draft = record(key)
    view = export_view(draft)
    cues = {r['cue_id']:dict(role=r['role'],scene=r.get('section',''),text=dt.text_of(view,r))
            for r in view['rows'] if r.get('cue_id') and r['status'] in ('ready','review')}
    if include_source_names:
        for row in draft['rows']:
            name=row.get('role') or (row.get('source_values') or {}).get('role')
            if row.get('cue_id') and row['status']=='excluded' and name:
                cues.setdefault(row['cue_id'],dict(role=name,scene=row.get('section',''),text='',cast_only=True))
    return draft, cues, request.state.scr_delivery, draft.get('scr_cast') or scr_cast.empty()


@app.get('/api/jobs/{key}/cast')
def read_cast(key:str,request:Request):
    draft, cues, delivery, state = cast_context(key,request,include_source_names=True)
    return {'state':state,'actor_colors':actor_colors(cues.values()),'role_library':draft.get('role_library',{}),'cues':cues,'adopted':delivery['adopted'],'role':request.state.scr_role}


@app.post('/api/jobs/{key}/cast')
def save_cast(key:str,request:Request,body:dict):
    with lock:
        draft,cues,delivery,state = cast_context(key,request,include_source_names=True)
        if 'excluded_roles' in body:
            roles=body['excluded_roles']
            known={cue['role'] for cue in cues.values()}|{row['role'] for row in state['rows'].values()}|set(state.get('excluded_roles',[]))
            if not isinstance(roles,list) or any(not isinstance(role,str) or not role or role not in known for role in roles):
                raise HTTPException(422,'名称已变动，请刷新选角表')
            roles=sorted(set(roles))
            if roles==state.get('excluded_roles',[]):return {'state':state,'conflicts':[]}
            if state['revision']!=body.get('revision'):raise HTTPException(409,'选角表有更新，请刷新后重试')
            updated={**state,'excluded_roles':roles,'revision':state['revision']+1}
            conflicts=[]
        else:
            try:
                updated,conflicts = scr_cast.merge(state,body.get('changes'),cues,delivery['adopted'])
            except (ValueError,TypeError) as exc:
                raise HTTPException(422,str(exc))
        if updated!=state:
            draft['scr_cast'] = updated
            draft['revision'] += 1
            save(draft)
        return {'state':updated,'conflicts':conflicts}


@app.get('/api/jobs/{key}/cast.xlsx')
def cast_workbook(key:str,request:Request):
    _, cues, delivery, state = cast_context(key,request,include_source_names=True)
    active_cues={key:cue for key,cue in cues.items() if cue['role'] not in state.get('excluded_roles',[])}
    content = scr_cast.workbook({**state,'rows':scr_cast.active_bindings(state)},delivery['project'],active_cues)
    return Response(content,media_type=text_exports.FORMATS['xlsx'],
                    headers={'Content-Disposition':'attachment; filename="scr-cast.xlsx"'})


def audition_folder(key,role):
    if not isinstance(role,str) or not role or len(role)>250:
        raise HTTPException(422,'请选择试音角色')
    folder=STATE/(key+'.auditions')/hashlib.sha256(role.encode()).hexdigest()
    folder.mkdir(mode=0o700,parents=True,exist_ok=True)
    return folder


@app.get('/api/jobs/{key}/cast/audition')
def audition_details(key:str,role:str,request:Request):
    cast_context(key,request)
    folder=audition_folder(key,role)
    path=folder/'current'
    return json.loads(path.read_text()) if path.exists() else {'edition':None,'cues':[],'direction':''}


@app.post('/api/jobs/{key}/cast/audition')
def submit_audition(key:str,request:Request,body:dict):
    with lock:
        draft,catalog,_,_=cast_context(key,request)
        role,ids,direction=body.get('role'),body.get('cues'),body.get('direction','')
        folder=audition_folder(key,role)
        if (not isinstance(ids,list) or not ids or any(not isinstance(k,str) or catalog.get(k,{}).get('role')!=role for k in ids)
            or not isinstance(direction,str) or len(direction)>8000):raise HTTPException(422,'请核对角色、片段和角色说明')
        performer=body.get('performer','')
        if not isinstance(performer,str) or len(performer)>250:
            raise HTTPException(422,'试音人姓名最多 250 字')
        chosen=set(ids)
        if len(chosen)!=len(ids):raise HTTPException(422,'同一句台词只能选择一次')
        rows=[[row['scene'],row['text']] for k,row in catalog.items() if k in chosen]
        packet=dict(role=role,title=script_sheet.title(draft),rate=draft['rate'],revision=draft['revision'],cues=ids,rows=rows,direction=direction.strip())
        if performer.strip():packet['performer']=performer.strip()
        edition=hashlib.sha256(json.dumps(packet,ensure_ascii=False,sort_keys=True).encode()).hexdigest()
        packet['edition']=edition
        current=folder/'current'
        previous=json.loads(current.read_text()) if current.exists() else {}
        if previous.get('edition')!=edition and previous.get('edition')!=body.get('base'):
            raise HTTPException(409,'此角色试音台本已更新，请重新打开后核对')
        (folder/edition).write_text(json.dumps(packet,ensure_ascii=False))
        temp=folder/'current.tmp';temp.write_text(json.dumps(packet,ensure_ascii=False));temp.replace(current)
        return packet


@app.get('/api/jobs/{key}/cast/audition/{edition}')
def download_audition(key:str,edition:str,role:str,request:Request):
    cast_context(key,request)
    folder=audition_folder(key,role)
    if not re.fullmatch('[a-f0-9]{64}',edition) or not (folder/edition).is_file():raise HTTPException(404,'找不到试音稿')
    packet=json.loads((folder/edition).read_text())
    from urllib.parse import quote
    recipient=packet.get('performer') or '____________'
    data={**packet,'document_label':'角色试音台本','column_weights':(8,19,73),
          'edition_label':f"角色　{role}　　 试音人　{recipient}　　 台本版本　v{packet['revision']}",
          'brief':packet['direction'],'signoff':''}
    rows=[['片段','场次','试音台词'],*[[str(i),scene,line] for i,(scene,line) in enumerate(packet['rows'],1)]]
    content=text_exports.content('docx',rows,[],data)
    filename=' · '.join(filter(None,[packet['title'],role,packet.get('performer'),'试音台本']))+'.docx'
    return Response(content,media_type=text_exports.FORMATS['docx'],headers={
        'Content-Disposition':f"attachment; filename=audition-{edition[:10]}.docx; filename*=UTF-8''{quote(filename,safe='')}"})


@app.post('/api/jobs/{key}/cast/role-analysis')
def analyze_cast_role(key:str,request:Request,body:dict):
    draft,catalog,_,_=cast_context(key,request)
    role=body.get('role');folder=audition_folder(key,role)
    lines={k:v for k,v in catalog.items() if v['role']==role}
    if not lines:raise HTTPException(422,'此角色没有台词')
    segments=draft.get('segments') or []
    view=export_view(draft)
    spans=[]
    ids=set()
    rate,drop,zero=dt.base(draft)
    for row in view['rows']:
        if row.get('cue_id') not in lines:continue
        ids.update(i for i in row.get('ids',[]) if type(i) is int)
        if row.get('in') and row.get('out'):
            spans.append(tuple(float((frame(row[k],rate,drop)-zero)/rate) for k in ('in','out')))
    speech=[s for i,s in enumerate(segments) if i in ids or any(a<s['end'] and s['start']<b for a,b in spans)]
    if not speech:raise HTTPException(422,'尚无与此角色台词对应的转写，可手工填写角色说明')
    summaries=[item['summary'] for item in chapters.read(scr_media_cache(draft, 'chapters')).get('items',[])
               if item.get('summary') and any(s['start']<item['end'] and item['start']<s['end'] for s in speech)]
    summaries=list(dict.fromkeys([s['summary'] for s in speech if isinstance(s.get('summary'),str) and s['summary']]+summaries))
    # Keep one model request for long reels by sampling across the entire role.
    def representative(values,maximum,length):
        if len(values)>maximum:
            values=[values[round(i*(len(values)-1)/(maximum-1))] for i in range(maximum)]
        return [text[:length] for text in values]
    source=dict(role=role,transcript=representative([s['text'] for s in speech],160,300),
                summaries=representative(summaries,32,200))
    mark=hashlib.sha256(json.dumps(source,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    path=folder/('analysis-'+mark)
    with (folder/'analysis.lock').open('a') as guard:
        try:fcntl.flock(guard,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise HTTPException(409,'这个角色正在分析')
        if path.exists():return json.loads(path.read_text())
        try:
            result=ask('为配音导演用中文写一段简短的角色性格与表演参考。只根据所附实录转写与已有段落摘要，区分观察与推测，资料不足时说明。返回 {"analysis":"说明"}。',source)
            analysis=result['analysis']
            if not isinstance(analysis,str) or not analysis.strip():raise ValueError()
        except (httpx.HTTPError,KeyError,TypeError,OSError,ValueError) as exc:
            raise HTTPException(503,'角色分析暂不可用，可继续手工准备试音台本') from exc
        result=dict(analysis=analysis,segments=len(source['transcript']),summaries=len(source['summaries']))
        temp=path.with_suffix('.tmp');temp.write_text(json.dumps(result,ensure_ascii=False));temp.replace(path)
        return result


def cast_caption_rows(draft):
    rows=[['配音导演','','']]
    for actor in scr_cast.active_bindings(draft.get('scr_cast')).values():
        if actor['casting']!='已确认':continue
        row=['配音演员' if actor['role'] else '其他配音演员',actor['role'],actor['credit'] or actor['actor']]
        if row not in rows:rows.append(row)
    if 'scr_caption_rows' not in draft:return rows
    edited=draft['scr_caption_rows']
    base=draft.get('scr_caption_base',rows)
    excluded=set((draft.get('scr_cast') or {}).get('excluded_roles',[]))
    return [r for r in edited if r[1] not in excluded and (r not in base or r in rows)]+[r for r in rows if r not in base and r not in edited]


@app.post('/api/jobs/{key}/cast/captions')
def save_cast_captions(key:str,request:Request,body:dict):
    with lock:
        draft,_,_,_=cast_context(key,request)
        if draft['revision']!=body.get('revision'):raise HTTPException(409,'署名资料有更新，请刷新核对')
        rows=body.get('rows')
        if (not isinstance(rows,list) or len(rows)>500 or any(
            not isinstance(row,list) or len(row)!=3 or not all(isinstance(s,str) and len(s)<=250 for s in row)
            or not row[0].strip() or (not row[2].strip() and row[0].strip()!='配音导演') for row in rows)):raise HTTPException(422,'请填写岗位和署名，每项最多 250 字')
        draft.pop('scr_caption_rows',None)
        draft['scr_caption_base']=cast_caption_rows(draft)
        draft['scr_caption_rows']=[[s.strip() for s in row] for row in rows]
        draft['revision']+=1;save(draft);return {'revision':draft['revision']}


@app.get('/api/jobs/{key}/cast-captions/{kind}')
@app.get('/api/jobs/{key}/submissions/{revision}/cast-captions/{kind}')
def cast_captions(key:str,kind:str,request:Request,revision:int|None=None):
    if not scr_workspace.enabled():raise HTTPException(404)
    draft=read_submission(key,revision) if revision is not None else record(key)
    rows=cast_caption_rows(draft)
    paper=script_sheet.delivery_paper(draft,'captions')
    title,film=paper['title'],paper['film']
    edition=('交付版' if revision is not None else '工作稿')+f" v{draft['revision']}"
    subtitle=' · '.join(filter(None,(paper['subtitle'],edition)))
    signoff=script_sheet.paper_signoff(paper)
    groups=[]
    named_groups={}
    for i,(job,role,name) in enumerate(rows):
        if kind!='json' and not name:continue
        heading='配音' if role else ('其他配音演员' if job=='其他配音演员' else '')
        if heading:
            if heading not in named_groups:
                named_groups[heading]=dict(heading=heading,entries=[])
                groups.append(named_groups[heading])
            section=named_groups[heading]['entries']
        else:
            if not groups or groups[-1]['heading']:
                groups.append(dict(heading='',entries=[]))
            section=groups[-1]['entries']
        if heading=='其他配音演员' and section:
            section[0]['indices'].append(i)
        else:
            section.append(dict(label=role or ('' if heading else job),indices=[i]))
    if '其他配音演员' not in named_groups:
        groups.append(dict(heading='其他配音演员',entries=[]))
    if kind=='json':
        return dict(title=title,film=film,subtitle=subtitle,edition=edition,paper=paper,revision=draft['revision'],signoff=signoff,
                    rows=[['岗位','角色','署名'],*rows],groups=groups)
    blocks=[
        (group['heading'],[(entry['label'],'、'.join(rows[i][2] for i in entry['indices'])) for entry in group['entries']])
        for group in groups
    ]
    if kind=='print':
        from html import escape
        body=''.join('<section>'+('<h2>'+escape(heading)+'</h2>' if heading else '')+''.join('<p><span>'+escape(label)+'</span>'+escape(names)+'</p>' for label,names in section)+'</section>' for heading,section in blocks)
        return HTMLResponse('<meta charset=utf-8><style>body{max-width:38em;margin:3em auto;font:16px/1.8 serif}header,footer{text-align:center}h1{font-size:24px;margin:.2em}small,footer{color:#59645e}section{margin:2em 0}h2{font-size:16px;margin:0 .3em .35em;padding-inline-start:9em;break-after:avoid}p{display:grid;grid-template-columns:8em 1fr;gap:1em;margin:.3em;break-inside:avoid}span{text-align:right}</style><header>'+escape(film)+'<h1>'+escape(title)+'</h1><small>'+escape(subtitle)+'</small></header>'+body+'<footer>'+escape(signoff)+'</footer><button onclick="print()">打印</button><style>@media print{button{display:none}}</style>')
    if kind not in ('docx','xlsx'):raise HTTPException(404)
    return Response(text_exports.caption_file(kind,film,title,subtitle,blocks,signoff=signoff),media_type=text_exports.FORMATS[kind],
                    headers={'Content-Disposition':f'attachment; filename="cast-credits-v{draft["revision"]}.{kind}"'})



@app.post('/api/jobs/{key}/cast/suggestions')
def cast_suggestions(key:str,request:Request,body:dict):
    draft,cues,_,state = cast_context(key,request)
    ids, actors = body.get('cues'), body.get('actors')
    if (not isinstance(ids,list) or not 1<=len(ids)<=40 or
        any(not isinstance(cue,str) or cue not in cues for cue in ids) or
        not isinstance(actors,list) or len(actors)>40 or
        any(not isinstance(actor,str) or not 1<=len(actor)<=80 for actor in actors)):
        raise HTTPException(422,'请选择最多 40 句台词，并填写供整理的演员人选')
    if not Path('/run/luna.env').is_file():
        raise HTTPException(503,'Luna 暂不可用，可直接手工安排演员')
    source = dict(cues={cue:cues[cue] for cue in ids},actors=actors)
    if body.get('share_notes') is True:
        personal = cue_notes.WorkNotes(STATE).read(key,request.state.author)
        for row in export_view(draft)['rows']:
            if row.get('cue_id') in source['cues']:
                source['cues'][row['cue_id']]['note'] = cue_notes.for_row(personal,row)
    mark = hashlib.sha256(json.dumps(source,ensure_ascii=False,sort_keys=True).encode()).hexdigest()
    directory = STATE/(key+'.cast-luna')
    directory.mkdir(mode=0o700,exist_ok=True)
    path = directory/mark
    try:
        with path.with_suffix('.lock').open('a') as guard:
            try:
                fcntl.flock(guard,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:
                raise HTTPException(409,'这组选角建议正在整理')
            result = json.loads(path.read_text()) if path.exists() else None
            if result is None:
                instructions = ('根据用户选择的台词和人选起草演员方案。只使用输入中的角色、人选或备注里明确出现的演员姓名。'
                                '返回 {"drafts":[{"role":"角色","actor":"演员","cues":["台词 ID"],"reason":"输入中的证据"}]}。'
                                '只使用已有台词 ID。每条是备选建议，不能宣称已安排、已联系或已确认。')
                answer = ask(instructions,source)
                result = scr_cast.suggestions(answer,source,{})
                temp = path.with_suffix('.tmp')
                temp.write_text(json.dumps(result,ensure_ascii=False))
                temp.replace(path)
    except (ValueError,OSError,httpx.HTTPError,KeyError,TypeError) as exc:
        raise HTTPException(503,'Luna 未完成整理，可继续手工编辑') from exc
    latest = record(key).get('scr_cast') or state
    return {'drafts':scr_cast.suggestions({'drafts':result},source,latest['rows'])}


@app.post('/api/jobs/{key}/cast.xlsx')
def merge_cast_workbook(key:str,request:Request,workbook:UploadFile=File(...)):
    data = workbook.file.read(8_000_001)
    with lock:
        draft,cues,delivery,state = cast_context(key,request,include_source_names=True)
        def make_id(values):
            return str(uuid.uuid5(uuid.UUID(delivery['project']),json.dumps(values,ensure_ascii=False,sort_keys=True)))
        try:
            preview_rows = scr_cast.director_rows(workbook.filename or '',data)
            if preview_rows is not None:
                return {'preview':preview_rows}
            changes = scr_cast.changes_from_workbook(data,delivery['project'],make_id)
            updated,conflicts = scr_cast.merge(state,changes,cues,delivery['adopted'])
        except (ValueError,TypeError) as exc:
            raise HTTPException(422,str(exc))
        if updated!=state:
            draft['scr_cast'] = updated
            draft['revision'] += 1
            save(draft)
        return {'state':updated,'conflicts':conflicts}


def scr_media(source, staging, rate, origin, analysis, checkpoint=None):
    suffix = Path(source.filename or '').suffix.lower()
    if suffix not in ('.mp4','.m4v','.mov','.webm','.mkv','.avi','.wav','.mp3','.m4a','.flac','.aac','.ogg'):
        raise HTTPException(422, '请选择音频或视频文件')
    path = staging / ('picture'+suffix)
    digest = hashlib.sha256()
    size = 0
    try:
        with path.open('wb') as out:
            while chunk := source.file.read(1024*1024):
                if checkpoint:
                    checkpoint()
                size += len(chunk)
                if size > 4 * 1024**3:
                    raise ValueError('单卷画面请控制在 4 GiB 以内')
                digest.update(chunk)
                out.write(chunk)
        return path, digest.hexdigest(), probe(path, rate, origin, require_audio=analysis, checkpoint=checkpoint)
    except (ValueError, OSError, subprocess.SubprocessError, ZeroDivisionError) as exc:
        raise HTTPException(422,str(exc) if isinstance(exc,ValueError) else '无法读取视频帧率、起始时间码或时长')


def scr_attach_media(draft, media, digest, duration, analysis):
    maximum = math.ceil(duration*Fraction(draft['rate']))
    for row, pair in zip(draft['rows'], draft.pop('intervals')):
        row.update(subtitle_text=row.pop('corrected_text'), bound_role=bool(row['role']))
        if not pair or pair[1]>maximum:
            row.pop('in',None)
            row.pop('out',None)
            row.update(status='review',reason='原时间码超出画面，请核对' if pair else '待定位')
    draft.pop('other_rows')
    draft.update(kind='media',media=media.name,media_sha256=digest,duration=duration,match_policy=3,
                 subtitle_settings={'timing':'tap'},scr_analysis='queued' if analysis else 'off')
    scr_import.place_source_timing(draft)


def scr_import_scope(project):
    if not scr_workspace.enabled():
        raise HTTPException(404)
    if not re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}',project):
        raise HTTPException(404, '项目身份无效')
    return '/v1/scr-workspace/projects/'+project


def scr_timecode_view(draft):
    return {**{field: draft[field] for field in ('id', 'revision', 'rate', 'origin')},
            'media_name': draft.get('scr_media_name') or draft.get('media'),
            'script_name': (draft.get('scr_document_asset') or {}).get('name') or
                           (draft.get('title') if not draft.get('scr_media_only') else ''),
            'scenario':draft.get('scr_scenario') or 'original',
            'analysis': draft.get('scr_analysis')}


def bulletin_working_assets(draft, scope):
    """Read display names from the working draft, without exporting its content."""
    def name(value):
        return value.strip().replace('\\', '/').rsplit('/', 1)[-1] if isinstance(value, str) else ''

    source = scope.get('source_file') or {}
    source_revision = draft.get('scr_project_source_revision')
    filename = (draft.get('scr_document_asset') or {}).get('name') or draft.get('scr_source_filename')
    changed = source.get('changed')
    if not filename and type(source_revision) is int and type(changed) is int:
        if changed <= source_revision <= source.get('revision', -1):
            filename = source.get('name')
    if not filename and not draft.get('scr_media_only') and draft.get('rows'):
        filename = draft.get('title')
    assets = []
    if name(filename):
        assets.append(dict(kind='script', name=name(filename)))
    # A later version of the central source takes precedence in the bulletin
    # without rebasing an earlier working draft.
    if (type(source_revision) is int and type(changed) is int
            and changed > source_revision and name(source.get('name'))):
        assets.append(dict(kind='script', name=name(source['name']), assigned=True))
    for part in draft.get('scr_reel_sources') or [draft]:
        filename = name(part.get('scr_media_name') or part.get('scr_shared_ref') or part.get('media'))
        suffix = Path(filename).suffix.lower()
        kind = 'video' if suffix in shared_media.VIDEO else 'audio' if suffix in shared_media.AUDIO else None
        if kind:
            asset = dict(kind=kind, name=filename)
            if part.get('label') and part is not draft:
                asset['reel'] = part['label']
            digest = part.get('media_sha256')
            if isinstance(digest, str) and digest:
                asset['fingerprint'] = digest[:12]
            assets.append(asset)
    return assets


@app.get('/api/scr/projects/{project}/bulletin')
def project_bulletin(project: str, request: Request):
    if not scr_trial(request):
        raise HTTPException(404)
    path = scr_import_scope(project)
    board = scr_workspace.iam(request, path+'/bulletin')
    scope = scr_workspace.iam(request, path)
    if board.get('project') != project or scope.get('project') != project:
        raise HTTPException(409, '公告与当前任务不一致，请刷新')
    job = scope.get('job')
    try:
        draft = record(job) if isinstance(job, str) and not scope.get('has_units') else {}
    except HTTPException as exc:
        if exc.status_code != 404:
            raise
        draft = {}
    return {**board, 'working_assets': bulletin_working_assets(draft, scope)}


@app.post('/api/scr/projects/{project}/bulletin/note')
def save_project_bulletin_note(project: str, request: Request, body: dict):
    if not scr_trial(request):
        raise HTTPException(404)
    return scr_workspace.iam(request, scr_import_scope(project)+'/bulletin/note','POST',body)


@app.get('/api/scr/projects/{project}/shared-media')
def read_shared_scr_media(project: str, request: Request):
    path = scr_import_scope(project)
    scope = scr_workspace.iam(request, path)
    if scope['has_units']:
        return {'choices': []}
    plan = scr_workspace.iam(request, path+'/media')
    fields = ('id','name','kind','reel','field','available')
    trial = scr_trial(request)
    if trial:
        fields += ('origin', 'clockLabel', 'size', 'modified_ms', 'share', 'reason')
    assets = list(shared_media.choices(plan, metadata=trial))
    if scr_private_subject(request) and not plan.get('reels'):
        movie = shared_media.approved_movie(project, scope)
        if movie:
            draft = record(scope['job'])
            if draft.get('kind') == 'document' and draft.get('source_format') == 'project':
                fields += ('relative', 'rate', 'example')
                first = next((r['source_values']['in'] for r in draft['rows']
                              if (r.get('source_values') or {}).get('in')), None)
                rate = Fraction(movie['rate'])
                offset = scr_import.source_frame(first, rate, False, 0)
                if offset is not None:
                    tc = clock(frame(movie['origin'],rate,False)+offset,rate,False)
                    movie['example'] = f'首条时码 {first} → {tc}。'
                assets.append(movie)
    result = {'choices': [{key:item[key] for key in fields if key in item} for item in assets]}
    if trial and not assets:
        result['availability']=shared_media.availability(plan,assets)
    if trial and scope.get('source_available') and scope.get('role') != 'reader' and scope.get('source_file'):
        result['script_name'] = scope['source_file']['name']
    return result


def publish_scr_media(request, path, draft):
    asset = shared_media.published_asset(draft)
    if asset is None:
        return
    try:
        scr_workspace.iam(request, path+'/media', 'POST', {'asset':asset, 'revision':draft['revision']})
    except HTTPException as error:
        # The local draft is already committed. An explicit retry can register it later.
        logging.getLogger('uvicorn.error').warning('SCR shared media registration failed (%d)', error.status_code)


@app.post('/api/scr/projects/{project}/shared-media/register')
def register_saved_scr_media(project: str, request: Request):
    path = scr_import_scope(project)
    scope = scr_workspace.iam(request, path)
    if scope['role'] == 'reader':
        raise HTTPException(403, '当前账号只能查看台本')
    draft = record(scope.get('job') or '')
    if asset := shared_media.published_asset(draft):
        return scr_workspace.iam(request, path+'/media', 'POST', {'asset':asset, 'revision':draft['revision']})
    return {'scr': None}


def read_scr_asset(request, path, selected, checkpoint, rate, origin, analysis):
    plan = scr_workspace.iam(request, path+'/media')
    if selected.startswith('movie:'):
        asset = None
        if scr_private_subject(request) and not plan.get('reels'):
            asset = shared_media.approved_movie(path.rsplit('/',1)[-1],scr_workspace.iam(request,path))
        if not asset or asset['id'] != selected:
            raise HTTPException(409, '试用视频不可用，请刷新素材库')
        rate = origin = ''
    else:
        asset = shared_media.selected_asset(plan, selected)
    source = shared_media.verify(asset, checkpoint)
    try:
        embedded = asset.get('relative')
        timing = probe(source, rate, '' if embedded else origin or asset['origin'], require_audio=analysis, checkpoint=checkpoint)
        if asset['sha256'].startswith('m1-'):
            if asset.get('duration') and abs(timing[2]-asset['duration'])>max(.12,2/float(Fraction(timing[0]))):
                raise ValueError('原片时长与分配记录不符，请核对版本')
            shared_media.verify(asset,checkpoint)
        if embedded and timing[:2] != (asset['rate'],asset['origin']):
            raise ValueError('片源帧率或首帧已变化，请重新核对')
    except (ValueError, OSError, subprocess.SubprocessError, ZeroDivisionError) as error:
        raise HTTPException(422, str(error) if isinstance(error, ValueError) else '无法读取共享素材时间信息') from error
    return source, asset['sha256'], timing, asset


@app.get('/api/scr/projects/{project}/timecode')
def read_scr_timecode(project: str, request: Request):
    scope = scr_workspace.iam(request, scr_import_scope(project))
    draft=record(scope.get('job') or '')
    view=scr_timecode_view(draft)
    if scr_trial(request):
        transition = transcript_transition(request, draft, project)
        view['scenario'] = 'video' if transition else scr_import.project_scenario(draft)
        if transition:
            view['transcript_transition'] = True
        view['script_clock'] = draft.get('scr_source_mode')!='untimed' and any(
            (r.get('source_values') or {}).get('in') for r in draft.get('rows',[]))
        rate,drop,origin=dt.base(draft)
        zero = scr_import.sheet_origin(draft,origin)
        view['sheet_zero']=clock(zero,rate,drop)
        mode = draft.get('scr_clock_mode')
        if mode=='offset' or zero not in (origin,0):
            view['clock_mode']='offset'
        elif zero==0 and (origin or draft.get('scr_relative_source') or mode=='playback'):
            view['clock_mode']='playback'
        else:
            view['clock_mode']='picture'
        view['can_rematch']=bool(draft.get('segments'))
        if draft.get('scr_scenario')=='video':
            view['transcript_rows']=len(draft.get('rows',[]))
            view['source_frozen']=bool(draft.get('scr_confirmed') or scope.get('submitted') is not None)
        view['allow_books'] = bool(draft.get('scr_media_only') and not draft.get('rows'))
        if not (draft.get('scr_document_asset') or {}).get('name') and not draft.get('scr_media_only'):
            view.update(script_name='', script_source='项目台本', script_rows=len(draft.get('rows', [])))
            source_revision = draft.get('scr_project_source_revision')
            file = scope.get('source_file') or {}
            # Never put a later central import's filename on an older working draft.
            if source_revision is not None:
                view['script_revision'] = source_revision
                if file.get('changed', float('inf')) <= source_revision <= file.get('revision', -1):
                    view['script_name'] = file.get('name') or ''
            view['script_name'] = draft.get('scr_source_filename') or view['script_name']
            view['script_title'] = draft.get('title') or ''
        view['board_versions'] = bool(scope.get('board_versions'))
        if draft.get('scr_shared_ref'):
            view['media_share'] = draft['scr_shared_ref'].partition('/')[0]
    if scr_trial(request) and draft.get('segments') and not draft.get('scr_reel_sources'):
        view['can_keep_cut']=True
    if scr_trial(request) and draft.get('scr_books'):view['book_count']=len(draft['scr_books'])
    return view


def rebase_scr_timecode(draft, origin):
    rate, drop, previous = dt.base(draft)
    target = frame(origin, rate, drop)
    separator = ';' if drop else ':'
    end_of_day = frame(f'23:59:59{separator}{round(rate)-1:02}', rate, drop)
    if target + math.ceil(draft.get('duration', 0) * rate) > end_of_day:
        raise ValueError('起始时间码加上素材时长后超出当日范围')
    delta = target - previous

    def shift_addresses(value):
        if isinstance(value, list):
            for item in value:
                shift_addresses(item)
        elif isinstance(value, dict):
            for field, item in value.items():
                if field in ('in', 'out') and item:
                    shifted = frame(item, rate, drop) + delta
                    if not 0 <= shifted <= end_of_day:
                        raise ValueError('修改后有时间码超出当日范围')
                    value[field] = clock(shifted, rate, drop)
                elif field != 'source_values':
                    shift_addresses(item)

    # Subtitle offsets, playhead frames and ASR seconds are already media-relative.
    # Shift the saved working addresses and their edit history, preserving sheet originals.
    for field in ('rows', 'other_rows', 'added_subtitles', 'track_comments',
                  'undo_stack', 'redo_stack', 'document_undo', 'structure_undo'):
        shift_addresses(draft.get(field))
    draft.update(origin=origin, revision=draft['revision'] + 1)
    if (scr_features.trial.get() and draft.get('kind')=='media'
            and draft.get('scr_source_mode')!='untimed'
            and any((r.get('source_values') or {}).get('in') for r in draft['rows'])):
        scr_import.anchor_script(draft)


@app.patch('/api/scr/projects/{project}/timecode')
def save_scr_timecode(project: str, request: Request, body: dict):
    scope = scr_workspace.iam(request, scr_import_scope(project))
    if scope['role'] == 'reader':
        raise HTTPException(403, '当前账号只能查看台本')
    origin = body.get('origin')
    if not isinstance(origin, str):
        raise HTTPException(422, '请填写起始时间码')
    origin = origin.strip()
    with lock:
        draft = record(scope.get('job') or '')
        if draft['id'] != body.get('id') or draft['revision'] != body.get('revision'):
            raise HTTPException(409, '台本已有更新，请重新打开时间码设置')
        if scr_trial(request) and 'sheet_zero' in body:
            rate,drop,previous=dt.base(draft)
            try:
                zero=frame(body['sheet_zero'],rate,drop)
            except (TypeError,ValueError,AttributeError):
                raise HTTPException(422,'请核对首帧对应的原文时间码')
            mode=body.get('clock_mode')
            if mode is not None:
                if mode not in ('picture','playback','offset') or (mode=='playback' and zero) or (
                        mode=='picture' and origin!=body['sheet_zero']):
                    raise HTTPException(422,'请核对台本时间依据与画面首帧')
            if (zero==scr_import.sheet_origin(draft,previous) and origin==draft['origin']
                    and (mode is None or mode==draft.get('scr_clock_mode'))):
                return scr_timecode_view(draft)
            if mode: draft['scr_clock_mode']=mode
            if mode=='picture':
                draft.pop('scr_sheet_zero',None)
                draft.pop('scr_relative_source',None)
            else:
                draft['scr_sheet_zero']=zero
        elif origin == draft['origin']:
            return scr_timecode_view(draft)
        if draft.get('status') != '待校对' or draft.get('scr_analysis') in ('queued', 'transcribing'):
            raise HTTPException(409, '请等当前对白分析结束后再保存时间码')
        try:
            rebase_scr_timecode(draft, origin)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        save(draft)
        return scr_timecode_view(draft)


def scr_processing(project, author):
    """Report activity without exposing another task's ticket, files or identity."""
    now = time.monotonic()
    last = None
    with scr_import_lock:
        for run in reversed(list(scr_import_runs.values())):
            if run['project'] != project:
                continue
            state = run['state']
            if state=='uploading' and run.get('leased') and now-run['updated']>180:
                update_scr_import(run, 'cancelled')
                state = 'cancelled'
            if state in ('preparing', 'committing') or (state == 'uploading' and now-run['updated'] < 6*3600):
                return state
            if last is None and run['author']==author and now-run['updated']<3600:
                last=state
    return last if last in ('failed','cancelled') else None



def assigned_videos(plan,asset):
    if asset==str(plan['revision'])+':reels':
        videos=scr_series.roster(plan,shared_media.choices(plan))
        if len(videos)<2:
            raise HTTPException(409,'分卷视频已变化，请核对全部卷本')
        return videos
    return [shared_media.selected_asset(plan,asset)]


def read_reels(plan,selected,checkpoint,draft):
    videos=assigned_videos(plan,selected)
    labels=scr_series.labels(draft,videos)
    rate=Fraction(draft['rate'])
    drop=';' in draft['origin']
    parts=[]
    end=None
    for label,video in zip(labels,videos):
        path=shared_media.verify(video,checkpoint)
        try:
            fps,origin,duration=probe(path,'',video['origin'],checkpoint=checkpoint)
            start=frame(origin,rate,drop)
            if Fraction(fps)!=rate or not video.get('duration') or abs(duration-video['duration'])>max(.12,2/float(rate)):
                raise ValueError('帧率或时长与项目不符')
            if end is not None and start<end:
                raise ValueError('首帧与上一卷重叠')
            if not parts:
                base=start
                first=path
            end=start+round(duration*rate)
            shared_media.verify(video,checkpoint)
            parts.append(dict(label=label,scr_shared_ref=video['reference'],scr_trial_media=True,
                              media_sha256=shared_media.attribute_key(path),offset=float((start-base)/rate),
                              duration=duration,origin=origin))
        except (ValueError,OSError,subprocess.SubprocessError) as exc:
            raise HTTPException(422,label+' 画面属性或首帧异常，请核对分卷') from exc
    fingerprint=hashlib.sha256(json.dumps(parts,sort_keys=True).encode()).hexdigest()
    return first,fingerprint,(str(rate),parts[0]['origin'],parts[-1]['offset']+parts[-1]['duration']),dict(
        videos[0],name=f'项目分配 · 共 {len(parts)} 卷',parts=parts)


def missed_alignment(draft):
    # Imported ASR from an earlier build may have no line links. Never
    # automatically retry a partial result or discard a director's decisions.
    return (draft.get('scr_analysis')=='ready' and bool(draft.get('segments') and draft.get('rows'))
            and not draft.get('scr_media_only') and not any(r.get('ids') for r in draft['rows']))


def untouched_for_matching(draft):
    if not draft:
        return True
    if (draft.get('scr_analysis')=='failed' or draft.get('scr_cast') or draft.get('speech_decisions')
            or draft.get('scr_reference_corrections') or draft.get('added_subtitles')
            or any(scr_revision.protected(r) for r in draft.get('rows',[]))):
        return False
    if draft.get('media'):
        return missed_alignment(draft) or (draft.get('scr_analysis')=='off' and not draft.get('segments'))
    return draft['revision']==1 and not draft.get('segments')


def dispatch_episode(author,item,checkpoint):
    from types import SimpleNamespace
    request=SimpleNamespace(state=SimpleNamespace(author=author))
    if scr_workspace.preview() and author.startswith('iam:'):
        request.state.scr_token=scr_workspace.active_preview_token(author[4:])
    if not scr_trial(request):
        raise HTTPException(403,'试用授权已变化')
    token=scr_features.trial.set(True)
    private_token = scr_features.private_media.set(scr_private_subject(request))
    try:
        pid=item['project']
        path=scr_import_scope(pid)
        def authorize():
            scope=scr_workspace.iam(request,path)
            if scope['role']=='reader' or scope.get('submitted') is not None or scope.get('has_units'):
                raise HTTPException(409,'权限或交接状态已变化，请重新核对')
            return scope
        scope=authorize()
        key=scope.get('job')
        assigned=None
        if item['asset']:
            selected=assigned_videos(scr_workspace.iam(request,path+'/media'),item['asset'])
            assigned=selected[0]
        if item['job'] and item['job']!=key:
            raise HTTPException(409,'已切换任务，请重新核对')
        checkpoint()
        if not key or not (STATE/key).is_file():
            if item['job'] or not scope.get('source_available'):
                raise HTTPException(409,'台本已变化，请重新核对')
            key=open_shared_script(pid,request)['job']
        draft=record(key)
        if draft.get('scr_confirmed') or draft.get('scr_delivery_flow') or draft.get('status')!='待校对':
            raise HTTPException(409,'当前稿已确认或交接，请保留原稿')
        if draft.get('scr_analysis') in ('queued','transcribing','ready') and not missed_alignment(draft):
            raise HTTPException(409,'任务已有分析或正在处理，未重复提交')
        if (item['job'] and item['revision']!=draft['revision']) or (not item['job'] and draft['revision']!=1):
            raise HTTPException(409,'台本已更新，请重新核对')
        if proposal_path(key).exists():
            raise HTTPException(409,'已有候选稿，请先核对')
        if item['asset']:
            if draft.get('media'):
                raise HTTPException(409,'已有片源，请在素材管理中核对')
            def guarded(commit=False):
                if commit and authorize().get('job')!=key:
                    raise HTTPException(409,'台本已变化')
                if commit:
                    current=assigned_videos(scr_workspace.iam(request,path+'/media'),item['asset'])
                    if current!=selected:
                        raise HTTPException(409,'原片已更新，请重新核对')
                checkpoint(commit)
            first=assigned['origin'] if assigned['sha256'].startswith('m1-') and draft['revision']==1 and not draft.get('scr_clock_mode') else draft['origin']
            replace_scr_media(request,path,None,key,draft['revision'],first,guarded,
                              shared_media_id=item['asset'])
        else:
            if authorize().get('job')!=key:
                raise HTTPException(409,'台本已变化')
            checkpoint(True)
            request.state.scr_role=scope['role']
            request.state.scr_delivery=scope
            analyze_existing(key,dict(revision=draft['revision'],scenario=scr_import.project_scenario(draft)),request)
    finally:
        scr_features.private_media.reset(private_token)
        scr_features.trial.reset(token)


import scr_batch, scr_series
episode_dispatch=scr_batch.Dispatch(STATE/'scr-dispatch.sqlite3',dispatch_episode)


def match_candidate(request, pid, scope, draft, *, automatic):
    """A role assignment is not permission to overwrite an existing review."""
    if scope.get('role') not in ('owner','editor') or scope.get('has_units') or scope.get('submitted') is not None:
        return None
    if not draft and not scope.get('source_available'):
        return None
    if scr_processing(pid, request.state.author) in ('uploading','preparing','committing'):
        return None
    if draft and (draft.get('status')!='待校对' or draft.get('scr_confirmed') or draft.get('scr_delivery_flow')
                  or (draft.get('scr_analysis') in ('queued','transcribing','ready') and not missed_alignment(draft))
                  or proposal_path(draft['id']).exists()):
        return None
    if automatic and not untouched_for_matching(draft):
        return None
    row=dict(project=pid, job=draft['id'] if draft else None, revision=draft['revision'] if draft else None,asset='')
    if draft and draft.get('media'):
        if automatic:
            # An old draft must still refer to the assigned picture set.
            plan=scr_workspace.iam(request,scr_import_scope(pid)+'/media')
            movies=scr_series.roster(plan,shared_media.choices(plan))
            sources=draft.get('scr_reel_sources') or [draft]
            if len(sources)!=len(movies) or any(
                    src.get('scr_shared_ref')!=v['reference'] or src.get('media_sha256')!=v['sha256']
                    for src,v in zip(sources,movies)):
                return None
        return row
    plan=scr_workspace.iam(request,scr_import_scope(pid)+'/media')
    if automatic and scope.get('match_request') and plan['revision']!=scope['match_request']:
        return None
    movies=scr_series.roster(plan,shared_media.choices(plan))
    if not movies or (draft and draft.get('scr_books') and len(movies)==1):
        return None
    if automatic and any(not v.get('duration') and not v['sha256'].startswith('m1-') for v in movies):
        return None
    if len(movies)>1 and draft:
        try:
            scr_series.labels(draft,movies)
        except HTTPException:
            return None
    return dict(row,asset=movies[0]['id'] if len(movies)==1 else str(plan['revision'])+':reels')


def request_match(request, pid, *, automatic=False, revision=None):
    scope=scr_workspace.iam(request,scr_import_scope(pid))
    if automatic and scope.get('match_request')!=revision:
        return None
    key=scope.get('job')
    draft=record(key) if key and (STATE/key).is_file() else None
    row=match_candidate(request,pid,scope,draft,automatic=automatic)
    if not row:
        return None
    result=episode_dispatch.enqueue(request.state.author,[row])[0]
    # A manual start may win the race with the watcher. Consume the same
    # notice so cancelling that job does not immediately start another.
    pending=scope.get('match_request')
    if (pending and row['asset'].startswith(str(pending)+':') and
            result['state'] in ('waiting','existing') and not scr_workspace.session_login()):
        try:
            assignment_notices(dict(ack=pid,revision=pending))
        except HTTPException:
            logging.getLogger('uvicorn.error').warning('SCR assignment acknowledgement unavailable')
    return result


@app.post('/api/scr/projects/{project}/match')
def start_project_match(project:str,request:Request):
    if not scr_trial(request):
        raise HTTPException(404)
    receipt=request_match(request,project)
    if not receipt:
        raise HTTPException(409,'请在素材管理中确认台本和原片，或查看本集已有的匹配进度')
    return receipt


def allow_open_match(scope,dispatch):
    return (os.environ.get('SCR_AUTO_ASSIGNMENT')=='1' and not dispatch
            and bool(scope.get('assigned_picture') or scope.get('match_request')))


@app.post('/api/scr/projects/{project}/auto-match')
def auto_match_on_open(project:str,request:Request):
    if not scr_trial(request):
        raise HTTPException(404)
    scope=scr_workspace.iam(request,scr_import_scope(project))
    last=episode_dispatch.status(request.state.author,project).get(project)
    if allow_open_match(scope,last) and not scr_processing(project,request.state.author):
        receipt=request_match(request,project,automatic=True,revision=scope.get('match_request'))
        if receipt:
            return receipt
    return dict(state='skipped')


def assignment_notices(data):
    from types import SimpleNamespace
    request=SimpleNamespace(state=SimpleNamespace(author='service:scr-match'))
    return scr_workspace.iam(request,'/internal/match-requests','POST',data)


def collect_assignments():
    # The worker reads only new assignment notices. Every project operation
    # still requires an active employee session and a current SCR write grant.
    from types import SimpleNamespace
    def context(author):
        return SimpleNamespace(state=SimpleNamespace(author=author))
    for event in assignment_notices({})['items']:
        request=context('iam:'+event['actor'])
        if not scr_trial(request):
            continue
        private=scr_features.private_media.set(scr_private_subject(request))
        token=scr_features.trial.set(True)
        try:
            request_match(request,event['project'],automatic=True,revision=event['revision'])
        except HTTPException:
            # No live grant, edited script or unavailable server. Keep the
            # assignment visible and retry only via the bounded IAM lease.
            continue
        finally:
            scr_features.private_media.reset(private)
            scr_features.trial.reset(token)


def watch_assignments():
    while True:
        try:
            collect_assignments()
        except Exception:
            logging.getLogger('uvicorn.error').warning('SCR assignment check unavailable')
        time.sleep(10)


@app.post('/api/scr/episodes')
def queue_episodes(request: Request, body:dict):
    if not scr_trial(request):
        raise HTTPException(404)
    items=body.get('items')
    if not isinstance(items,list) or not 1<=len(items)<=200:
        raise HTTPException(422,'一次请选择 1 至 200 集')
    visible={t['id']:t for t in scr_workspace.iam(request,'/v1/scr-workspace')}
    accepted=[]
    for row in items:
        if not isinstance(row,dict) or not isinstance(row.get('project'),str):
            raise HTTPException(422,'请核对任务信息')
        pid=row['project']
        scr_import_scope(pid)
        task=visible.get(pid)
        if not task or task['role']=='reader' or task.get('submitted') is not None or task.get('has_units'):
            continue
        job,rev,asset=row.get('job'),row.get('revision'),row.get('asset','')
        if (job and (job!=task.get('job') or type(rev)!=int)) or (not job and not task.get('source_available')):
            continue
        if not isinstance(asset,str) or len(asset)>240 or '/' in asset or (not job and not asset):
            continue
        accepted.append(dict(project=pid,job=job or None,revision=rev if job else None,asset=asset))
    return dict(items=episode_dispatch.enqueue(request.state.author,accepted))


@app.post('/api/scr/projects/{project}/dispatch')
def control_dispatch(project:str,request:Request,body:dict):
    if not scr_trial(request):
        raise HTTPException(404)
    scr_workspace.iam(request,scr_import_scope(project))
    return episode_dispatch.control(request.state.author,project,body.get('ticket'),body.get('action'))

def get_candidate(scope):
    current=record(scope.get('job') or '')
    staged=scr_revision.proposal(proposal_path(current['id']))
    if not staged or staged.get('id')!=current['id']:
        raise HTTPException(404,'候选稿已处理，请刷新')
    return current,staged


@app.get('/api/scr/projects/{project}/candidate')
def inspect_candidate(project:str, request:Request):
    if not scr_trial(request):raise HTTPException(404)
    scope=scr_workspace.iam(request,scr_import_scope(project))
    with lock:
        current,staged=get_candidate(scope)
        info=scr_revision.summary(staged)
        stale=info['base']!=current['revision']
        return dict(**info,stale=stale,editable=scope['role']!='reader',
                    changes=scr_revision.differences(current,staged) if info['state']=='ready' else [])


@app.post('/api/scr/projects/{project}/candidate')
def decide_candidate(project:str,request:Request,body:dict):
    if not scr_trial(request):raise HTTPException(404)
    path=scr_import_scope(project)
    scope=scr_workspace.iam(request,path)
    if scope['role']=='reader':raise HTTPException(403,'当前账号只能查看台本')
    action=body.get('action')
    if action not in ('adopt','discard'):raise HTTPException(422,'请选择保留原稿或采用候选稿')
    with lock:
        current,staged=get_candidate(scope)
        info=scr_revision.summary(staged)
        key=current['id']
        if info['token']!=body.get('token') or info['state'] not in ('ready','failed'):
            raise HTTPException(409,'候选稿有变化，请刷新后核对')
        changed=current.get('media_sha256')!=staged.get('media_sha256')
        if action=='adopt':
            if scope.get('submitted') is not None:
                raise HTTPException(409,'该稿已交接，未替换工作稿')
            if (info['base']!=current['revision'] or info['state']!='ready' or current['status']!='待校对'
                    or current.get('scr_analysis') in ('queued','transcribing')
                    or (current.get('scr_confirmed') or {}).get('revision')==current['revision']):
                raise HTTPException(409,'当前稿有更新或已确认，已保留原稿，请重新核对')
            backup=STATE/(key+'.before-'+info['token'])
            if not backup.exists():scr_reel.put(backup,json.loads((STATE/key).read_bytes()))
            for field in ('scr_proposal','scr_reuse','scr_changed'):
                staged.pop(field,None)
            staged['revision']=current['revision']+1
            save(staged)
        proposal_path(key).rename(STATE/(key+'.'+action+'-'+info['token']))
    if action=='adopt' and changed:publish_scr_media(request,path,staged)
    return dict(job=key,action=action)


@app.get('/api/scr/projects/{project}/processing')
def scr_processing_view(project: str, request: Request):
    if not scr_trial(request):
        raise HTTPException(404)
    scope = scr_workspace.iam(request, scr_import_scope(project))
    state = scr_processing(project, request.state.author)
    dispatch=episode_dispatch.status(request.state.author,project).get(project)
    job = scope.get('job')
    draft=record(job) if job and (STATE/job).is_file() else None
    extra={}
    if ((scope.get('match_request') or scope.get('assigned_picture'))
            and not (draft and draft.get('scr_analysis') in ('queued','transcribing','ready') and not missed_alignment(draft))):
        try:
            choice=match_candidate(request,project,scope,draft,automatic=False)
            if choice:
                extra['match_available']=True
                if choice['asset'].endswith(':reels'):
                    extra['reel_set']=choice['asset']
                if allow_open_match(scope,dispatch) and not state and match_candidate(request,project,scope,draft,automatic=True):
                    extra['auto_match']=True
            else:
                extra['assignment_notice']='请在素材管理中核对原片、分配岗位和共享盘连接'
        except HTTPException:
            extra['assignment_notice']='项目素材库暂不可用，请刷新重试'
    if not draft:
        return dict(state=state,ready=False,**extra,**({'dispatch':dispatch} if dispatch else {}))
    candidate=scr_revision.proposal(proposal_path(job))
    return dict(**extra,candidate=scr_revision.summary(candidate) if candidate else None,dispatch=dispatch,state=state, ready=True, job=job, media=bool(draft.get('media')),
                **scr_import.match_counts(draft),
                cues=len(draft.get('rows', [])), segments=len(draft.get('segments', [])),
                **{k:draft.get(k) for k in ('scr_analysis','scr_analysis_message','scr_analysis_phase',
                                           'scr_analysis_steps','scr_analysis_at','scr_scenario','revision')})


@app.post('/api/scr/projects/{project}/imports', status_code=201)
def begin_scr_import(project: str, request: Request):
    current = scr_workspace.iam(request, scr_import_scope(project))
    if current['role']=='reader':
        raise HTTPException(403, '此账号不能在该项目中导入台本')
    now = time.monotonic()
    with scr_import_lock:
        for token, run in list(scr_import_runs.items()):
            timeout = 6 * 3600 if run['state']=='uploading' else 3600
            if run['state'] not in ('preparing','committing') and now - run['updated'] > timeout:
                del scr_import_runs[token]
        if scr_trial(request) and scr_processing(project, request.state.author) in ('uploading','preparing','committing'):
            raise HTTPException(409, '本任务正在导入素材，请查看任务进度')
        token = uuid.uuid4().hex
        scr_import_runs[token] = {'project':project, 'author':request.state.author, 'state':'uploading', 'updated':now, 'leased':scr_trial(request)}
    return {'run':token}


def get_scr_import(project, token, request):
    scr_import_scope(project)
    run = scr_import_runs.get(token)
    if not run or (run['project'], run['author']) != (project, request.state.author):
        raise HTTPException(404, '找不到本次导入，请刷新任务后重试')
    return run


def update_scr_import(run, state, **fields):
    run.update(state=state, updated=time.monotonic(), **fields)


def scr_import_view(run):
    return {key:run[key] for key in ('state','result','detail') if key in run}


@app.get('/api/scr/projects/{project}/imports/{token}')
def read_scr_import(project: str, token: str, request: Request):
    with scr_import_lock:
        return scr_import_view(get_scr_import(project, token, request))


@app.post('/api/scr/projects/{project}/imports/{token}/heartbeat')
def scr_import_heartbeat(project: str, token: str, request: Request):
    with scr_import_lock:
        run = get_scr_import(project, token, request)
        if run['state']=='uploading' and run.get('leased'):
            update_scr_import(run, 'uploading')
        return scr_import_view(run)


@app.post('/api/scr/projects/{project}/imports/{token}/cancel')
def cancel_scr_import(project: str, token: str, request: Request):
    with scr_import_lock:
        run = get_scr_import(project, token, request)
        if run['state'] in ('uploading','preparing'):
            update_scr_import(run, 'cancelled')
        return scr_import_view(run)


@app.post('/api/scr/projects/{project}/open')
def open_shared_script(project: str, request: Request):
    if not scr_workspace.enabled() or not re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', project):
        raise HTTPException(404, '找不到台本任务')
    scope = scr_workspace.iam(request, '/v1/scr-workspace/projects/'+project,
                              'POST', {'include_source': True})
    job = scope['job']
    with lock:
        if (STATE / job).is_file():
            return {'job': job}
        if scope.get('submitted') is not None:
            raise HTTPException(409, '该任务已有 REC 交接记录，须先恢复原审校稿')
        if not scope.get('source'):
            raise HTTPException(409, '该任务还没有可供审校的中央台本')
        try:
            draft = scr_import.import_project(scope['source'])
            if scr_trial(request) and scope.get('source_file', {}).get('name'):
                draft['scr_source_filename'] = scope['source_file']['name']
        except (ValueError, KeyError, TypeError, ZeroDivisionError) as exc:
            raise HTTPException(422, '无法读取中央台本的内容或帧率') from exc
        draft.update(id=job,scr_cache_project=project)
        (ROOT / job).mkdir(mode=0o700, exist_ok=True)
        save(draft)
    return {'job': job}


@app.post('/api/scr/projects/{project}/import', status_code=201)
def scr_project_import(project: str, request: Request, script: UploadFile|None=File(None),
                       rate: str=Form(''), origin: str=Form(''),
                       task_name: str=Form(''), mode: str=Form('legacy'), scenario:str=Form('original'),
                       media: UploadFile|None=File(None), analysis: bool=Form(False), run: str=Form(''),
                       replace_id: str=Form(''), replace_revision: int|None=Form(None), shared_media_id: str=Form(''), extra_scripts: list[UploadFile] | None=File(None),
                       replacement_scenario: str=Form(''), same_cut: bool=Form(False), defer_analysis: bool=Form(False)):
    path = scr_import_scope(project)
    operation = None
    if run:
        with scr_import_lock:
            operation = get_scr_import(project, run, request)
            if operation['state']=='ready':
                return operation['result']
            if operation['state']!='uploading':
                raise HTTPException(409, '本次导入已结束或正在处理，请查看任务状态')
            update_scr_import(operation, 'preparing')

    def checkpoint(*, commit=False):
        if operation is not None:
            with scr_import_lock:
                if operation['state']=='cancelled':
                    raise HTTPException(409, '已取消导入')
                if commit:
                    update_scr_import(operation, 'committing')

    try:
        extra=extra_scripts if isinstance(extra_scripts,list) else []
        if script and mode=='legacy' and scr_trial(request):
            mode='auto'
        if extra and (not script or not scr_trial(request) or media or shared_media_id or analysis):
            raise HTTPException(422,'分卷台本请使用项目播放列表，不单独指定视频')
        if shared_media_id and shared_media_id.startswith('movie:') and not replace_id:
            raise HTTPException(409, '试用视频仅可关联原任务')
        if shared_media_id and (media or task_name):
            raise HTTPException(422, '共享素材只能用于当前任务，请选择一种媒体来源')
        if replace_id:
            paired = bool(script and (media or shared_media_id) and scr_trial(request))
            if (not paired and bool(media or shared_media_id)==bool(script)) or task_name:
                raise HTTPException(422, '每次请选择一份台本、视频或音频')
            choice = replacement_scenario if isinstance(replacement_scenario,str) and scr_trial(request) else ''
            if choice not in ('','original','foreign'):
                raise HTTPException(422,'请选择项目类型')
            result = replace_scr_media(request, path, media, replace_id, replace_revision, origin, checkpoint,
                                       script=script, shared_media_id=shared_media_id,extra=extra, scenario=choice, same_cut=same_cut is True)
        else:
            result = prepare_scr_import(request, project, path, script, rate, origin, task_name,
                                        mode, scenario, media, analysis, checkpoint, shared_media_id,extra=extra,defer_analysis=defer_analysis is True)
    except Exception as exc:
        if operation is not None:
            with scr_import_lock:
                if operation['state']!='cancelled':
                    detail = exc.detail if isinstance(exc,HTTPException) else '导入失败，请刷新任务后重试'
                    update_scr_import(operation, 'failed', detail=detail)
        raise
    if operation is not None:
        with scr_import_lock:
            update_scr_import(operation, 'ready', result=result)
    return result


def store_scr_script(key, filename, data, digest):
    asset = ROOT / key / ('script-'+digest+Path(filename).suffix.lower())
    if not asset.exists():
        with tempfile.NamedTemporaryFile(dir=ROOT/key, delete=False) as tmp:
            tmp.write(data)
        Path(tmp.name).chmod(0o400)
        Path(tmp.name).replace(asset)
    return dict(file=asset.name,name=filename,sha256=digest)


def replace_scr_media(request, path, media, key, revision, origin, checkpoint, *, script=None, shared_media_id='',extra=(),scenario='',same_cut=False):
    def apply_scenario(target):
        if scenario:
            target.update(scr_scenario=scenario, scr_scenario_explicit=True)
            target.pop('scr_detect_scenario',None)
        elif target.get('source_format')=='project' and scr_trial(request) and not target.get('scr_scenario_explicit'):
            target.update(scr_scenario=scr_import.project_scenario(target),scr_detect_scenario=True)

    scope = scr_workspace.iam(request, path)
    if scope['role'] == 'reader':
        raise HTTPException(403, '当前账号只能查看台本')

    def current():
        draft = record(scope.get('job') or '')
        if draft['id'] != key or draft['revision'] != revision:
            raise HTTPException(409, '台本已有更新，请重新打开设置')
        if draft['status'] != '待校对' or draft.get('scr_analysis') in ('queued', 'transcribing'):
            raise HTTPException(409, '请等当前对白分析结束后再更换素材')
        return draft

    with lock:
        draft = current()
    origin = origin.strip() or draft['origin']
    if (';' in origin) != (';' in draft['origin']):
        raise HTTPException(422, '起始时间码的分隔符须与当前工程一致')
    if scr_trial(request) and proposal_path(key).exists():
        raise HTTPException(409,'请先处理已有候选稿')
    if scr_trial(request) and draft.get('media') and (draft.get('scr_confirmed') or scope.get('submitted') is not None):
        raise HTTPException(409,'已有确认或交接记录，请保留原稿，在新任务中换版')
    result = {'job': key, 'project': scope['project']}
    relative = bool(shared_media_id and shared_media_id.startswith('movie:'))
    if relative and (script or draft.get('source_format') != 'project' or
                     draft.get('kind') != 'document' or draft.get('scr_books') or
                     draft.get('scr_confirmed') or scope.get('submitted') is not None or
                     any(draft.get('intervals', []))):
        raise HTTPException(409, '该试用视频仅支持已有未排时的项目台本，请核对稿件')
    if draft.get('scr_reel_sources') and (media or shared_media_id) and not shared_media_id.endswith(':reels'):
        raise HTTPException(409,'请先在项目媒体池核对分卷，不能用一份文件覆盖全部卷本')
    if same_cut and (not scr_trial(request) or script or not draft.get('media') or not draft.get('segments')
                     or draft.get('scr_reel_sources') or origin!=draft['origin']
                     or (scenario and scenario!=draft.get('scr_scenario'))):
        raise HTTPException(409,'仅更换同剪辑画面时可保留原声匹配')
    paired = bool(script and (media or shared_media_id))
    if paired and (not scr_trial(request) or extra or draft.get('scr_books')):
        raise HTTPException(422, '分卷台本请使用项目播放列表，单独更换对应卷')
    if script:
        if origin!=draft['origin']:
            raise HTTPException(422,'请先单独保存起始时间码')
        filename=Path(script.filename or '').name
        revising=bool(draft.get('scr_books'))
        if revising:
            if extra or not scr_trial(request):raise HTTPException(422,'请选择一份分卷台本')
            filename,data,fresh,_=revise_book(draft,script,book_media(request,scope['project']))
        elif extra:
            if not draft.get('scr_media_only') or draft.get('rows'):
                raise HTTPException(422,'已有台本或分析结果，请先保留当前稿')
            reels=book_media(request,scope['project'])
            filename,data,fresh=multi_document([script,*extra],draft['rate'],origin,'auto',reels)
            if draft.get('media') and any(pair and pair[1]>math.ceil(draft['duration']*Fraction(draft['rate'])) for pair in fresh['intervals']):
                raise HTTPException(422,'分卷台词超出原片，请核对项目视频')
        else:data=script.file.read(32_000_001)
        digest=hashlib.sha256(data).hexdigest()
        if digest==(draft.get('scr_document_asset') or {}).get('sha256'):
            raise HTTPException(422,'台本内容未变化，请直接使用重新分析任务')
        checkpoint()
        if not (extra or revising):fresh=scr_document(filename,data,draft['rate'],origin,'auto')
        if not paired:
            with lock:
                draft=current()
                if (scope.get('submitted') is not None or draft.get('scr_confirmed') or draft.get('scr_delivery_flow')
                        or draft.get('scr_cast')):
                    raise HTTPException(409,'当前稿已有确认、选角或交接记录，请在新任务中导入新台本')
                analysis=bool(draft.get('media'))
                if analysis:
                    scr_attach_media(fresh,Path(draft['media']),draft.get('media_sha256'),draft['duration'],True)
                    fresh['scr_analysis_at']=time.time()
                for field in ('scr_media_name','scr_media_generation','scr_scenario','subtitle_settings','scr_shared_ref','scr_trial_media','scr_reel_sources'):
                    if field in draft:fresh[field]=draft[field]
                checkpoint(commit=True)
                archive=STATE/f'{key}.script-before.{revision}'
                if not archive.exists():scr_reel.put(archive,json.loads((STATE/key).read_bytes()))
                apply_scenario(fresh)
                fresh.update(id=key,revision=revision+1,scr_document_asset=store_scr_script(key,filename,data,digest))
                if scr_trial(request) and draft.get('rows') and not revising:
                    changed=scr_revision.merge_script(draft,fresh)
                    if scenario and scenario!=draft.get('scr_scenario'):fresh.pop('scr_changed',None)
                    apply_scenario(fresh)
                    stage_scr(draft,fresh,'新台本 · %d 句变化'%len(changed))
                    return {**result,'analysis':analysis,'candidate':True}
                save(fresh)
            if analysis:pool.submit(process_scr_media,key)
            return {**result,'analysis':analysis,'replaced':True}
        replacement = fresh, filename, data, digest
    staging = nullcontext() if shared_media_id else tempfile.TemporaryDirectory(prefix='.scr-import-', dir=ROOT)
    with staging as folder:
        asset = None
        if shared_media_id:
            if shared_media_id.endswith(':reels') and scr_trial(request) and not paired:
                source,digest,(rate,origin,duration),asset=read_reels(
                    scr_workspace.iam(request,path+'/media'),shared_media_id,checkpoint,draft)
            else:
                source, digest, (rate, origin, duration), asset = read_scr_asset(
                    request, path, shared_media_id, checkpoint, draft['rate'], origin, True)
        else:
            source, digest, (rate, origin, duration) = scr_media(media, Path(folder), draft['rate'], origin, True, checkpoint)
        rate = Fraction(rate)
        if same_cut:
            try:
                actual=Fraction(probe(source,'',origin,require_audio=False,checkpoint=checkpoint)[0])
            except (ValueError, OSError, subprocess.SubprocessError) as exc:
                raise HTTPException(409,'无法核对新画面的帧率，请检查视频') from exc
            if (source.suffix.lower() not in shared_media.VIDEO or origin!=draft['origin']
                    or abs(duration-draft['duration'])*float(rate)>1 or actual!=rate):
                raise HTTPException(409,'帧率或时长与原片不一致，请核对后按新剪辑分析')
        drop = ';' in origin
        end = clock(frame(origin, rate, drop) + math.ceil(duration * rate), rate, drop)
        if int(end.split(':', 1)[0]) >= 24:
            raise HTTPException(422, '起始时间码加上素材时长后超出当日范围')
        with lock:
            draft = current()
            if not paired and digest == draft.get('media_sha256'):
                if scenario and scenario!=draft.get('scr_scenario'):
                    raise HTTPException(409,'片源未变，请直接选择项目类型并重新分析')
                if origin != draft['origin']:
                    try:
                        rebase_scr_timecode(draft, origin)
                    except ValueError as exc:
                        raise HTTPException(422, str(exc)) from exc
                    checkpoint(commit=True)
                    save(draft)
                return {**result, 'analysis': False, 'replaced': False}

            previous=current()
            if paired:
                if scope.get('submitted') is not None or draft.get('scr_confirmed') or draft.get('scr_delivery_flow') or draft.get('scr_cast'):
                    raise HTTPException(409,'当前稿已有确认、选角或交接记录，请在新任务中导入新台本')
                fresh, script_name, data, script_digest = replacement
                for field in ('scr_scenario','subtitle_settings','scr_cache_project'):
                    if field in draft:
                        fresh[field] = draft[field]
                fresh['id'] = key
                draft = fresh
            checkpoint(commit=True)
            # Old media and the exact working draft are retained for recovery.
            archive = STATE / f'{key}.media-before.{revision}'
            if not archive.exists():
                scr_reel.put(archive, json.loads((STATE / key).read_bytes()))
            if paired:
                draft['scr_document_asset'] = store_scr_script(key, script_name, data, script_digest)
            filename = f'picture-{digest}{source.suffix}'
            destination = ROOT / key / filename
            if scr_trial(request) and not same_cut:
                draft.pop('scr_fixed_script', None)
                draft.pop('scr_relative_source', None)
                # The old draft retains its calibration. A different picture must
                # not inherit the old manual offset, even during initial placement.
                if previous.get('media') and previous.get('media_sha256')!=digest:
                    draft.pop('scr_sheet_zero',None)
                    draft.pop('scr_clock_mode',None)
            draft.pop('scr_reel_sources',None)
            if asset:
                if asset.get('parts'):
                    draft.update(scr_reel_sources=asset['parts'],origin=origin)
                if relative:
                    draft.update(rate=str(rate),origin=origin,scr_relative_source=True)
                draft['scr_shared_ref'] = asset['reference']
                if scr_trial(request):
                    draft['scr_trial_media'] = True
            else:
                draft.pop('scr_shared_ref', None)
                draft.pop('scr_trial_media', None)
                if not destination.exists():
                    source.replace(destination)
            if same_cut:
                draft.update(media=filename,media_sha256=digest,scr_media_generation=digest[:24],
                             scr_media_name=asset['name'] if asset else Path(media.filename or filename).name,
                             duration=duration,revision=revision+1)
                save(draft)
                return {**result,'analysis':False,'replaced':True}
            if scr_trial(request) and draft.get('scr_media_only') and draft.get('rows'):
                raise HTTPException(409,'已有转写稿，请另建任务换片，原稿已保留')
            if draft.get('scr_media_only'):
                draft.update(lines=[], rows=[], groups=[], added_subtitles=[], track_comments=[])
            elif draft['kind'] == 'document':
                scr_attach_media(draft, source, digest, duration, True)
            else:
                for row in draft['rows'] + draft.get('added_subtitles', []):
                    if scr_trial(request) and scr_revision.protected(row):continue
                    for field in ('in', 'out', 'held_interval', 'timing_edit', 'human_confirmed'):
                        row.pop(field, None)
                    row['ids'] = []
                    if row['status'] in ('ready', 'review'):
                        row.update(status='review', reason='原片已更换，待重新定位')
            if not scr_trial(request):
                for change in draft.get('track_comments', []):change.pop('in', None)
            for field in ('moss_id', 'asr_source', 'speech_decisions', 'undo_stack', 'redo_stack',
                          'document_undo', 'structure_undo', 'scr_import_digest', 'open_frame'):
                draft.pop(field, None)
            draft.setdefault('subtitle_settings', {'timing':'tap'}).pop('open_frame', None)
            apply_scenario(draft)
            draft.update(kind='media', media=filename, media_sha256=digest, scr_media_generation=digest[:24],
                         scr_media_name=asset['name'] if asset else Path(media.filename or filename).name, duration=duration, origin=origin,
                         revision=revision + 1, segments=[], scr_analysis='queued',
                         scr_analysis_message='等待识别原声', scr_analysis_at=time.time())
            scr_import.place_source_timing(draft)
            if scr_trial(request) and previous.get('media') and previous.get('rows'):
                if paired:
                    scr_revision.merge_script(previous,draft)
                    if previous.get('media_sha256')!=digest:
                        for key_to_clear in ('segments','scr_reuse','scr_changed'):
                            draft.pop(key_to_clear,None)
                        draft['segments']=[]
                    for field in ('scr_relative_source','scr_sheet_zero','scr_clock_mode','scr_fixed_script','scr_media_name',
                                  'scr_shared_ref','scr_media_generation','scr_trial_media','scr_reference_corrections'):
                        draft.pop(field,None)
                    draft.update(scr_media_name=asset['name'] if asset else Path(media.filename or filename).name,
                                 scr_media_generation=digest[:24])
                    if asset:draft.update(scr_shared_ref=asset['reference'],scr_trial_media=True)
                else:
                    draft.pop('scr_reference_corrections',None)
                apply_scenario(draft)
                if previous.get('media_sha256')!=digest:
                    if previous.get('scr_reference_corrections') or previous.get('speech_decisions'):
                        raise HTTPException(409,'旧原声含人工修改，换片须单独核对，已保留原稿')
                    for row in draft['rows']+draft.get('added_subtitles',[]):
                        row['ids']=[]
                        if row.get('status')=='ready':row.update(status='review',reason='新片源待核对')
                        if scr_revision.protected(row) and row.get('status') not in ('excluded','merged'):
                            row.update(status='review',reason='原片已更换，请核对人工对点')
                    draft.pop('speech_decisions',None)
                stage_scr(previous,draft,'台本和片源已更换' if paired else '新片源对照')
                return {**result,'analysis':True,'candidate':True}
            save(draft)

    publish_scr_media(request, path, draft)
    pool.submit(process_scr_media, key)
    return {**result, 'analysis': True, 'replaced': True}


def prepare_scr_import(request, project, path, script, rate, origin, task_name, mode, scenario, media, analysis, checkpoint, shared_media_id='',extra=(),defer_analysis=False):
    if not script and not media and not shared_media_id:raise HTTPException(422,'请选择视频、音频或台本')
    if scenario not in ('foreign','original','video'):raise HTTPException(422,'请选择项目类型')
    video = scenario=='video'
    if video:
        if not scr_trial(request):raise HTTPException(404)
        document_only_batch=defer_analysis and script and not media and not shared_media_id and not extra
        if not document_only_batch and (script or extra or bool(media)==bool(shared_media_id)):
            raise HTTPException(422,'音视频转文档只接受一份视频、音频或歌曲')
        analysis=not document_only_batch
    if defer_analysis and scr_trial(request):analysis=False
    filename = (script or media).filename or '' if script or media else ''
    data = script.file.read(32_000_001) if script and not extra else b''
    current = scr_workspace.iam(request, path)
    if current['role']=='reader' or (task_name and current['role']!='owner'):
        raise HTTPException(403, '此账号不能在该项目中导入台本')
    checkpoint()
    media_selected = bool(media and media.filename)
    staging = tempfile.TemporaryDirectory(prefix='.scr-import-',dir=ROOT) if media_selected else nullcontext()
    with staging as folder:
        source, asset, shared = None, None, None
        if shared_media_id:
            source, asset, (rate, origin, duration), shared = read_scr_asset(
                request, path, shared_media_id, checkpoint, rate, origin, analysis)
            filename = filename or shared['name']
        elif media_selected:
            if mode=='legacy' and script:
                raise HTTPException(422, '导入视频时请选择台本识别方式')
            source, asset, (rate,origin,duration) = scr_media(media, Path(folder), rate, origin, analysis, checkpoint)
        elif analysis:
            raise HTTPException(422, '请先选择分析对白所用的视频')
        checkpoint()
        if extra:
            reels=[] if task_name else book_media(request,project)
            filename,data,draft=multi_document([script,*extra],rate or '25',origin or '01:00:00:00',mode,reels)
        elif not script:
            draft=dict(kind='document',title=Path(filename).stem,revision=1,status='待校对',lines=[],rows=[],other_rows=[],intervals=[],groups=[],source_format='',segments=[],rate=rate,origin=origin,pace=220,open_frame=None,scr_director_confirmation=True,scr_media_only=True)
        else:
            draft = (prepare_document(filename,data,rate or '25',origin or '01:00:00:00','auto',220) if mode=='legacy'
                 else scr_document(filename,data,rate,origin,mode))
        draft['scr_scenario']=scenario
        if source:
            scr_attach_media(draft,source,asset,duration,analysis)
            draft['scr_media_name'] = shared['name'] if shared else Path(media.filename).name
            if shared:
                draft['scr_shared_ref'] = shared['reference']
                if scr_trial(request):
                    draft['scr_trial_media'] = True
            if analysis:
                draft['scr_analysis_at'] = time.time()
        checkpoint(commit=True)
        return store_scr_import(request, project, path, filename, data, task_name, draft, mode, source, asset, analysis, defer_analysis=defer_analysis)


def store_scr_import(request, project, path, filename, data, task_name, draft, mode, source, asset, analysis, defer_analysis=False):
    config = [filename,draft['rate'],draft['origin']]
    if draft.get('scr_scenario')=='video':config.append('video')
    if mode!='legacy':
        config.extend((mode,asset,analysis))
        if draft.get('scr_scenario')=='foreign':config.append('foreign')
    digest = hashlib.sha256(json.dumps(config,ensure_ascii=False).encode()+b'\0'+data).hexdigest()
    if task_name:
        source_digest = asset if draft.get('scr_media_only') else hashlib.sha256(filename.encode() + b'\0' + data).hexdigest()
        # A batch may assign the same slate or audio to distinct episodes.
        # Keep retries for the same name and bytes idempotent.
        identity='scr-document:'+source_digest
        if defer_analysis and scr_trial(request):
            import unicodedata
            identity+=':'+unicodedata.normalize('NFKC',task_name.strip()).casefold()
        task_id = str(uuid.uuid5(uuid.UUID(project), identity))
        scope = scr_workspace.iam(request, path+'/tasks', 'POST', {'id':task_id,'name':task_name})
    else:
        scope = scr_workspace.iam(request, path, 'POST', {})
    job = scope['job']
    with lock:
        if (STATE / job).is_file():
            if record(job).get('scr_import_digest') == digest:
                return {'job':job, 'project':scope['project']}
            raise HTTPException(409, '此任务已有台本，请打开编辑')
        if scope.get('submitted') is not None:
            raise HTTPException(409, '该任务已有 REC 交接记录，须先恢复原审校稿')
        if scope.get('time_base'):
            base = scope['time_base']
            if Fraction(draft['rate']) != Fraction(base['numerator'],base['denominator']) or (';' in draft['origin']) != base['drop_frame']:
                raise HTTPException(409, '导入设置与当前任务的录音帧率不符，请核对 App 中的任务设置')
        draft.update(id=job, scr_import_digest=digest, scr_cache_project=scope['project'])
        destination = ROOT/job
        destination.mkdir(mode=0o700,exist_ok=True)
        if data:
            source_hash = hashlib.sha256(data).hexdigest()
            original = destination/('script-'+source_hash+Path(filename).suffix.lower())
            if not original.exists():
                pending = destination/'script-import.tmp'
                pending.unlink(missing_ok=True)
                pending.write_bytes(data)
                pending.chmod(0o400)
                pending.replace(original)
            draft['scr_document_asset'] = {'file':original.name,'name':Path(filename).name,'sha256':source_hash}
        if source and not draft.get('scr_shared_ref'):
            source.replace(destination/source.name)
        save(draft)
    publish_scr_media(request, scr_import_scope(scope['project']), draft)
    if analysis:
        pool.submit(process_scr_media,job)
    return {'job':job, 'project':scope['project']}



def shared_history_enabled():
    return os.environ.get('CUE_ACCESS_MODE') == 'browser-preview' and not os.environ.get('CUE_INGRESS_SECRET_FILE')


def remember_project(reference, title):
    if not shared_history_enabled():
        return
    directory = STATE / 'team-project-history'
    directory.mkdir(exist_ok=True)
    with lock:
        dest = directory / reference
        tmp = dest.with_suffix('.tmp')
        tmp.write_text(json.dumps({'id': reference, 'title': title}, ensure_ascii=False))
        tmp.replace(dest)


@app.get('/api/project-history')
def project_history():
    if not shared_history_enabled():
        raise HTTPException(404, '共享测试历史未启用')
    entries = []
    for path in (STATE / 'team-project-history').glob('*'):
        if re.fullmatch(r'(?:batch-)?[0-9a-f]{32}', path.name):
            item = json.loads(path.read_text())
            source = STATE / path.name
            if source.is_file():
                entries.append({**item, 'updated': int(source.stat().st_mtime)})
    return sorted(entries, key=lambda item: item['updated'], reverse=True)


@app.post('/api/jobs',status_code=202)
def create(script:UploadFile=File(...),media:UploadFile|None=File(None),rate:str=Form(''),origin:str=Form(''),
           timing:str=Form('auto'),pace:int=Form(220), team_history:bool=Form(False)):
    key=uuid.uuid4().hex
    if media is None or not media.filename:
        result=create_document(key,script,rate,origin,timing,pace)
    else:
        result=create_episode(key,media,script,rate,origin)
    if team_history:
        remember_project(key, Path(script.filename or '台词本').stem)
    return result


def prepare_document(filename, data, rate, origin, timing, pace):
    try:
        if timing not in ('auto','tap'):raise ValueError('请选择排时方式')
        lines=read_document(filename,data)
        d=dict(kind='document',title=Path(filename or '台词本').stem,revision=1,status='待校对',
               lines=lines,source_format=Path(filename).suffix.lower()[1:],segments=[],rate=rate or '25',origin=origin or '00:00:00:00',timing=timing,pace=pace,open_frame=None)
        dt.initialize(d)
        return d
    except Exception as exc:
        raise HTTPException(422,str(exc) if isinstance(exc,ValueError) else '无法读取文档，请检查格式、加密或扫描内容')


def create_document(key,script,rate,origin,timing,pace):
    d = prepare_document(script.filename or '', script.file.read(32_000_001), rate, origin, timing, pace)
    d['id'] = key
    save(d)
    return {'id':key}


@app.get('/document')
def document_page(request: Request, view: str = ''):
    if view == 'video-window':
        return FileResponse(Path(__file__).with_name('video-window.html'))
    path = scr_asset(request, 'document.html')
    if not scr_workspace.enabled():
        return FileResponse(path)
    return HTMLResponse(with_cast_panel(path.read_text()).replace('<title>', '<meta name="ttd-scr-workspace" content="1"><title>', 1))


@app.post('/api/jobs/{key}/document-copy')
def document_copy(key:str):
    with lock:
        src=record(key)
        if src.get('kind')!='document':raise HTTPException(422,'仅用于纯文档')
        if src.get('split_version'):return {'id':key}
        target=uuid.uuid5(uuid.NAMESPACE_URL,f'document-split-v2/{key}/{src["revision"]}').hex
        if (STATE/target).exists():return {'id':target}
        d={k:copy.deepcopy(src[k]) for k in ('title','kind','lines','rate','origin','pace','status','segments')}
        d.update(id=target,revision=1,timing='auto',open_frame=None)
        # Carry corrections into the copy before discovering the new boundaries.
        edits={}
        for r in src['rows']:
            if r.get('added'):continue
            edits.setdefault(r['line'],[]).append(r)
        for i,items in edits.items():
            original=src['lines'][i]
            delta=0
            spans=[]
            for r in sorted(items,key=lambda r:r['a']):
                text=dt.text_of(src,r)
                a=r['a']+delta
                d['lines'][i]=d['lines'][i][:a]+text+d['lines'][i][r['b']+delta:]
                spans.append((a,a+len(text),r['role']))
                delta+=len(text)-(r['b']-r['a'])
            edits[i]=spans
        try:dt.initialize(d)
        except ValueError as exc:raise HTTPException(422,str(exc))
        for r in d['rows']:
            for a,b,role in edits.get(r['line'],[]):
                if role and a<=r['a'] and r['b']<=b:
                    r['role']=role
                    break
        for row,pair in zip(src['rows'],src['intervals']):
            if not row.get('added'):continue
            copy_row=dict(row,order=1+max((r['order'] for r in d['rows']+d['other_rows']),default=-1))
            d['rows'].append(copy_row)
            if '新增字幕' not in d['groups']:d['groups'].append('新增字幕')
            dt.assign(d,[*d['intervals'],pair])
        save(d)
        return {'id':target}


DOC_EDIT_FIELDS=('role_library','rows','other_rows','groups','intervals','duration','timing','pace','open_frame')
DOC_EDIT_NAMES={'document_role':'编辑角色','add':'添加字幕','range':'区段调整','line':'本行编辑','split':'拆句','merge':'合并','move':'调序',
                'groups':'字幕组合','mode':'模式切换','auto':'重算时长','legacy':'句表调整'}
STRUCTURE_EDITS={'add','range','split','merge','move','groups','legacy'}


def document_undo_state(d):
    steps=d.get('document_undo',[])
    last=steps[-1] if steps else None
    legacy=bool(d.get('structure_undo'))
    pending=not (last or legacy) and d.get('open_frame') is not None
    return dict(redo_depth=len(d.get('redo_stack',[])),undo_depth=len(steps)+int(legacy)+int(pending),undo_label=last['label'] if last else '句表调整' if legacy else '手拍入点' if pending else '',
                can_undo_structure=last['action'] in STRUCTURE_EDITS if last else legacy)


def remember_document_edit(d,before,action):
    # Store only changed entries for frequent frame edits on long episodes.
    values,entries={},{}
    for key,old in before.items():
        new=d.get(key)
        if new==old:continue
        if isinstance(old,list) and isinstance(new,list) and len(old)==len(new):
            entries[key]=[(i,item) for i,item in enumerate(old) if item!=new[i]]
        else:
            values[key]=old
    if not (values or entries):return
    if action=='timing':
        label='手拍入点' if d.get('open_frame') is not None else '手拍出点' if before.get('open_frame') is not None else '局部重拍'
    else:label=DOC_EDIT_NAMES[action]
    stack=d.setdefault('document_undo',[])
    stack.append(dict(action=action,label=label,values=values,entries=entries))
    del stack[:-100]


def history_move(job, action, media):
    """Capture the forward delta while applying the existing undo contract."""
    history=job.setdefault('undo_stack' if media else 'document_undo',[])
    future=job.setdefault('redo_stack',[])
    if action=='redo':
        if not future:raise ValueError('没有可重做的编辑')
        entry=future.pop()
        job.update(entry['values'])
        for key in entry['missing']:job.pop(key,None)
        for key,(size,items) in entry['lists'].items():
            result=job[key]
            del result[size:]
            for index,item in items:
                if index==len(result):result.append(item)
                else:result[index]=item
        if entry['step'] is not None:history.append(entry['step'])
        return
    step=history[-1] if history else None
    if media:
        if step is None:raise ValueError('没有可撤销的编辑')
        fields=('rows','added_subtitles','subtitle_settings','speech_decisions','heading_names','role_library','track_comments')
    else:
        if not step and job.get('open_frame') is None or action=='undo_structure' and (not step or step['action'] not in STRUCTURE_EDITS):
            raise ValueError('没有可撤销的编辑')
        fields=DOC_EDIT_FIELDS
    original={k:copy.deepcopy(job[k]) for k in fields if k in job}
    if media:mw.undo(job)
    elif step:
        history.pop()
        job.update(step['values'])
        for key,items in step['entries'].items():
            for index,value in items:job[key][index]=value
    else:job['open_frame']=None
    values,lists={},{}
    for key,value in original.items():
        current=job.get(key)
        if key in job and current==value:continue
        if isinstance(value,list) and isinstance(current,list):
            lists[key]=(len(value),[(i,v) for i,v in enumerate(value) if i>=len(current) or current[i]!=v])
        else:values[key]=value
    future.append(dict(step=step,values=values,lists=lists,missing=[k for k in fields if k in job and k not in original]))
    del future[:-100]


def speech_key(text):
    return ''.join(ch for ch in text if ch.isalnum()).casefold()


def speech_manuscript_context(job, rows, context):
    """Prefer a unique, timed manuscript match over a nearby speaker hint."""
    segments = job.get('segments', [])
    if not segments:
        return context
    rate, drop, origin = dt.base(job)
    by_text = {}
    for row in rows:
        if row['status']=='merged' or not row.get('in') or not row.get('out'):
            continue
        text = speech_key(dialogue_text(job, row))
        if not text:
            continue
        try:
            start, end = (frame(row[key], rate, drop)-origin for key in ('in','out'))
        except ValueError:
            continue
        by_text.setdefault(text, []).append((start, end, row))
    for k, segment in enumerate(segments):
        start = Fraction(str(segment['start'])) * rate
        end = Fraction(str(segment['end'])) * rate
        matches = [row for a,b,row in by_text.get(speech_key(segment['text']), ()) if a<end and start<b]
        if not matches:
            continue
        linked = [row for row in matches if k in row.get('ids', ())]
        candidates = linked or matches
        if len(candidates)!=1:
            context[k] = {**context.get(k, {}), 'role': ''}
            continue
        row, = candidates
        role = row.get('role') or ''
        eligible = (not row.get('kind') and not row.get('screen_hint') and not row.get('role_disposition')
                    and not row.get('role_conflict') and not re.search(r'[/／]', role)
                    and (row['status'] in ('ready','review') or row.get('reason') in ('人工排除','从交付字幕删除')))
        spans = source_spans(row)
        anchor = spans[0] if len(spans)==1 else {'line': row['line']}
        context[k] = dict(**anchor, role=role if eligible else '')
    return context


def speech_insert_offset(text, segments, ids, k, start, interval):
    """Choose a gap in the current subtitle without rewriting either string."""
    ordered = sorted(set(ids) | {k}, key=lambda i: (segments[i]['start'], i))
    pos = ordered.index(k)
    if len(ordered) == 1:
        return 0 if start < interval[0] else len(text)
    if pos == 0:
        return 0
    if pos == len(ordered) - 1:
        return len(text)

    # Map normalized neighbor matches back to offsets in the untouched subtitle.
    normalized = speech_key(text)
    offsets = [i for i, ch in enumerate(text) if ch.isalnum() for _ in ch.casefold()]
    def anchor(neighbors, after):
        for i in neighbors:
            key = speech_key(segments[i]['text'])
            at = normalized.find(key)
            if key and at >= 0 and normalized.find(key, at + 1) < 0:
                return offsets[at + len(key) - 1] + 1 if after else offsets[at]
        return None

    left = anchor(reversed(ordered[:pos]), True)
    right = anchor(ordered[pos + 1:], False)
    lo = 0 if left is None else left
    hi = len(text) if right is None else right
    if lo > hi:  # The script and ASR put those phrases in opposite orders.
        left = right = None
        lo, hi = 0, len(text)
    fraction = (start - interval[0]) / max(1, interval[1] - interval[0])
    expected = max(0, min(1, fraction)) * len(text)
    breaks = [m.end() for m in re.finditer(r"""[，,、。！？!?；;：:…\.\n]+[”’」』）)"]*[ \t]*""", text)
              if lo <= m.end() <= hi and m.end() < len(text)]
    if breaks:
        return min(breaks, key=lambda i: abs(i - expected))
    # In an unpunctuated phrase, only cut at a recognized neighbor or an end.
    candidates = [i for i in (left, right) if i is not None] or [0, len(text)]
    return min(candidates, key=lambda i: abs(i - expected))


def speech_insertions(job, work):
    """Offer verbatim insertions in the order spoken within each subtitle."""
    segments = work['segments']
    targets = {i: r for i, r in enumerate(work['rows']) if r.get('source') is not None
               and r.get('held_interval') and r.get('group') in ('对白', '正文', '旁白／心声')}
    owners = {}
    for i, row in enumerate(work['rows'] + work['other_rows']):
        for k in row.get('ids', []):
            owners.setdefault(k, []).append(i)
    rate, _, _ = dt.base(work)
    proposals = {}
    decisions = job.get('speech_decisions', {})
    for k, seg in enumerate(segments):
        if str(k) in decisions:
            continue
        a = math.floor(Fraction(str(seg['start'])) * rate)
        b = math.ceil(Fraction(str(seg['end'])) * rate)
        spoken=seg['text']
        key=speech_key(spoken)
        if not key:continue
        linked=owners.get(k,[])
        target=linked[0] if len(linked)==1 and linked[0] in targets else None
        covering=[i for i,r in targets.items() if r['held_interval'][0]<b and a<r['held_interval'][1]]
        if any(key in speech_key(dt.text_of(work,targets[i])) for i in set(covering+([target] if target is not None else []))):
            continue
        if target is None:
            if linked and any(i>=len(work['rows']) or work['rows'][i].get('added') for i in linked):continue
        else:
            row=targets[target]
            start,end=row['held_interval']
            # A saved match must still land inside this line or touch its boundary.
            if a>end or b<start or any(i!=target for i in covering):
                target=None
        if target is None:
            proposals[k]=dict(row=None,source=None,standalone=True,text=spoken,**work.get('speech_context',{}).get(k,{}))
            continue
        row=targets[target]
        original=dt.text_of(work,row)
        offset = speech_insert_offset(original, segments, row.get('ids', []), k, a, row['held_interval'])
        merged = original[:offset] + spoken + original[offset:]
        if len(merged) <= 12000:
            proposals[k] = dict(row=target, source=row['source'], text=merged, offset=offset)
    return proposals


def insertion_record(job, segment, target):
    row=job['rows'][target]
    spans=source_spans(row)
    spoken=job['segments'][segment]
    rate,drop,origin=dt.base(job)
    at=origin+math.floor(Fraction(str(spoken['start']))*rate)
    return dict(action='speech_insert',segment=segment,targets=[target],lines=[spans[0]['line']],
                source_ranges=[],before=[],after=[spoken['text']],**{'in':clock(at,rate,drop)})


def speech_offset(text, spoken, offset):
    if isinstance(offset,int) and offset>=0 and text.startswith(spoken,offset):
        return offset
    start=text.find(spoken)
    if start>=0 and text.find(spoken,start+1)<0:
        return start


def project_insertions(job, rows):
    """Map spoken words back to immutable manuscript coordinates for display."""
    comments=list(job.get('track_comments',[]))
    logged={c.get('segment') for c in comments if c['action']=='speech_insert'}
    marks={}
    for key,decision in job.get('speech_decisions',{}).items():
        if decision.get('mode')!='insert':continue
        k=int(key)
        target=decision['target']
        if type(target) is not int or not 0<=target<len(rows) or not 0<=k<len(job['segments']):continue
        row=rows[target]
        if k not in logged:comments.append(insertion_record(job,k,target))
        if row['status'] not in ('ready','review'):continue
        spoken=job['segments'][k]['text']
        text=row.get('review_text','')
        start=speech_offset(text,spoken,decision.get('offset'))
        if start is not None:marks.setdefault(target,set()).update(range(start,start+len(spoken)))
    for target,marked in marks.items():
        row=rows[target]
        coords=[(p['line'],i) for p in source_spans(row) for i in range(p['a'],p['b'])]
        if not coords:continue
        raw=''.join(job['lines'][line][i] for line,i in coords)
        text=row['review_text']
        ink=[]
        for tag,a,b,x,y in SequenceMatcher(None,raw,text,autojunk=False).get_opcodes():
            if tag=='equal':
                for j in range(x,y):
                    if j in marked:
                        line,pos=coords[a+j-x]
                        ink.append(dict(line=line,a=pos,b=pos+1,spoken=True))
            else:
                extra=''.join(text[j] for j in range(x,y) if j in marked)
                if extra:
                    line,pos=coords[a-1 if a else 0]
                    ink.append(dict(line=line,a=pos,b=pos+1,**{'after' if a else 'before':extra}))
        row['transcript_ink']=ink
    return comments


def accept_speech_insertion(job, work, body):
    k = body.get('segment')
    proposal = speech_insertions(job, work).get(k) if type(k) is int else None
    if not proposal or proposal['source'] != body.get('source') or work.get('open_frame') is not None:
        raise ValueError('字幕区段已变化，请重新选择')
    if proposal.get('standalone'):
        initial=copy.deepcopy(work)
        rate,drop,origin=dt.base(job)
        seg=work['segments'][k]
        a=math.floor(Fraction(str(seg['start']))*rate)
        b=max(a+1,math.ceil(Fraction(str(seg['end']))*rate))
        ref='speech-'+str(k)
        role=body.get('role',proposal.get('role',''))
        if not isinstance(role,str) or not role.strip():raise ValueError('请选择新增对白的角色')
        dt.add_subtitle(work,dict(text=seg['text'],role=role,note='',author='语音转写',action_id=ref,
                                  **{'in':clock(origin+a,rate,drop),'out':clock(origin+b,rate,drop)}))
        row=next(r for r in work['rows'] if r.get('added_id')==ref)
        row.update(corrected_text=seg['text'],ids=[k],from_transcript=True,speech_anchor=proposal.get('line',0))
        mw.apply(job,work,initial,'add',{},dialogue_text,split_media_row,'转写独立落条')
        decisions=job.setdefault('speech_decisions',{})
        job['undo_stack'][-1]['speech_decisions']=dict(decisions)
        decisions[str(k)]=dict(mode='standalone',added_id=ref,offset=0)
        return
    idx = proposal['source']
    row, seg = job['rows'][idx], work['segments'][k]
    rate, drop, origin = dt.base(job)
    start, end = work['rows'][proposal['row']]['held_interval']
    start = min(start, math.floor(Fraction(str(seg['start'])) * rate))
    end = max(end, math.ceil(Fraction(str(seg['end'])) * rate))
    decisions = job.setdefault('speech_decisions', {})
    change = dict(index=idx, before=copy.deepcopy(row), speech_decisions=dict(decisions), label='转写并入原文台词')
    row.update(subtitle_text=proposal['text'], ids=sorted(set(row.get('ids', [])) | {k}),
               **{'in': clock(origin+start, rate, drop), 'out': clock(origin+end, rate, drop)})
    validate_range(job, row)
    comments=job.setdefault('track_comments',[])
    change['comment_count']=len(comments)
    comments.append(insertion_record(job,k,idx))
    for key,prior in list(decisions.items()):
        offset=prior.get('offset')
        if prior.get('mode')=='insert' and prior.get('target')==idx and isinstance(offset,int) and offset>=proposal['offset']:
            decisions[key]={**prior,'offset':offset+len(seg['text'])}
    decisions[str(k)] = dict(mode='insert', target=idx, offset=proposal['offset'])
    job.setdefault('undo_stack', []).append(change)


def merge_track_selection(job,work,indices):
    if not isinstance(indices,list) or len(indices)<2 or any(type(i)!=int or not 0<=i<len(work['rows']) for i in indices) or len(set(indices))!=len(indices):
        raise ValueError('请在下轨选择至少两条不同的台词')
    if work.get('open_frame') is not None or any(not work['intervals'][i] for i in indices):
        raise ValueError('请先完成台词定位')
    ordered=sorted(indices,key=lambda i:(*work['intervals'][i],i))
    rows=[work['rows'][i] for i in ordered]
    sources=[r['source'] for r in rows if not r.get('added')]
    added={r['added_id'] for r in rows if r.get('added')}
    before=[dt.text_of(work,r) for r in rows]
    text=''.join(before)
    if len(text)>12000:raise ValueError('合并后的台词超过 12000 字')
    raw=job['rows']
    saved=job.get('added_subtitles',[])
    comments=job.setdefault('track_comments',[])
    history=dict(workspace=True,rows=[(i,copy.deepcopy(raw[i])) for i in sources],length=len(raw),
                 settings=copy.deepcopy(job.get('subtitle_settings')),added=copy.deepcopy(saved),
                 comment_count=len(comments),speech_decisions=copy.deepcopy(job.get('speech_decisions',{})),label='合并所选台词')
    a=min(work['intervals'][i][0] for i in indices)
    b=max(work['intervals'][i][1] for i in indices)
    notes='；'.join(dict.fromkeys(r['note'] for r in rows if r.get('note')))
    roles=list(dict.fromkeys(r['role'] for r in rows if r.get('role')))
    parts=[part for r,words in zip(rows,before) for part in delivery_fields.role_parts(r,words)]
    fields=dict(role=' / '.join(roles),speaker_parts=parts,note=notes,ids=sorted({k for r in rows for k in r.get('ids',[])}),
                **{'in':min(r['in'] for r in rows),'out':max(r['out'] for r in rows)})
    if sources:
        target=sources[0]
        spans=sorted((p for i in sources for p in source_spans(raw[i])),key=lambda p:(p['line'],p['a']))
        anchors=[anchor for i in sources for anchor in raw[i].get('note_anchors',[])]
        pending=any(mw.pending_candidate(r) for r in rows)
        raw[target].update(fields,**spans[0],spans=spans,subtitle_text=text,words_edited=True,note_edited=True,
                           literal_note=True,note_anchors=anchors,status='review' if pending else 'ready',
                           human_confirmed=not pending,reason='合并待确认' if pending else '人工合并')
        if 'review_text' in raw[target]:raw[target]['review_text']=text
        for i in sources[1:]:raw[i].update(status='merged',merged_into=target)
    else:
        target=rows[0]['added_id']
        survivor=next(r for r in saved if r['added_id']==target)
        survivor.update(fields,held_interval=[a,b],corrected_text=text,
                        added_by=list(dict.fromkeys(name for r in rows for name in r.get('added_by',[]))))
        survivor.pop('speech_marks',None)
        added.remove(target)
    if all(r.get('cue_id') for r in rows):cue_notes.merge_owners(raw[target] if sources else survivor,rows)
    job['added_subtitles']=[r for r in saved if r['added_id'] not in added]
    offset=0
    for r,part in zip(rows,before):
        for k in r.get('ids',[]):
            decision=job.get('speech_decisions',{}).get(str(k))
            if decision and decision['mode'] in ('insert','standalone'):
                spoken=job['segments'][k]['text']
                at=part.find(spoken)
                if at>=0:
                    if sources:decision.update(mode='insert',target=target,offset=offset+at)
                    else:decision.update(mode='standalone',added_id=target,offset=offset+at)
        offset+=len(part)
    anchor_lines=sorted({raw[i]['line'] for i in sources} or {r['speech_anchor'] for r in rows if isinstance(r.get('speech_anchor'),int)})
    comments.append(dict(lines=anchor_lines,source_ranges=cue_notes.source_ranges(rows),action='merge',before=before,targets=[target],after=[text], **{'in':fields['in']}))
    job.setdefault('undo_stack',[]).append(history)


def editor_view(d, source_review=False):
    if d.get('kind')=='document':return review_view(d)
    if d.get('status')!='待校对':raise HTTPException(409,'请等待素材处理完成')
    # Older splits copied the same added_id to both halves. Give each bar a
    # stable identity before resolving a selection or persisting an edit.
    seen = set()
    for index, cue in enumerate(d.get('added_subtitles', [])):
        ref = cue.get('added_id')
        if not ref or ref in seen:
            cue['added_id'] = uuid.uuid5(uuid.NAMESPACE_OID, f"{d['id']}:{ref}:{index}").hex
        seen.add(cue['added_id'])
    source=review_view(d)
    view=mw.workspace(d,source,dialogue_text,source_review)
    view['redo_depth']=len(d.get('redo_stack',[]))
    view['speech_context']=source['speech_context']
    view['actor_colors']=actor_colors(view['rows'])
    return view


@app.get('/api/jobs/{key}/workspace')
def get_workspace(key:str,source_review:bool=False,request:Request=None):
    d=record(key)
    view=editor_view(d,source_review)
    view.pop('scr_reel_sources',None)
    if view.get('segments'):
        view['speech_insertions']=speech_insertions(d,view)
        targets = {r['source']: r for r in view['rows'] if r.get('source') is not None}
        additions = {r['added_id']: r for r in view['rows'] if r.get('added')}
        for k, decision in d.get('speech_decisions', {}).items():
            if decision.get('mode') == 'standalone':
                row = additions.get(decision.get('added_id'))
            elif decision.get('mode') == 'insert':
                row = targets.get(decision.get('target'))
            else:
                continue
            if row is None:continue
            spoken = view['segments'][int(k)]['text']
            text = dt.text_of(view, row)
            start=speech_offset(text,spoken,decision.get('offset'))
            if start is None:continue
            row.setdefault('speech_marks', []).append([start, start + len(spoken)])
    view.pop('speech_context',None)
    view['account_name']=getattr(request.state,'account_name','') if request else ''
    if scr_workspace.enabled() and request:
        view['scr_role']=request.state.scr_role
        view['scr_delivery']=request.state.scr_delivery
        if scr_trial(request):
            view.update(scr_import.match_counts(d),recommended_scenario=scr_import.project_scenario(d))
            project = request.state.scr_delivery.get('project')
            if transcript_transition(request,d,project):
                view['scr_transcript_transition']=True
            view['scr_import_state']=scr_processing(project,request.state.author)
            view['source_format']=d.get('source_format')
            view['scr_stream_capable']=True
            view['scr_picture_revision']=d.get('scr_media_generation','')
            view['scr_preview_mp4']=str(d.get('scr_shared_ref','')).startswith('@movie/')
            view['scr_fixed_script']=bool(d.get('scr_fixed_script'))
            view['scr_relative_source']=bool(d.get('scr_relative_source'))
            view['scr_sheet_zero']=d.get('scr_sheet_zero')
            view['scr_source_type']=d.get('scr_source_type')
        view['scr_account']=request.state.author
        for field in ('scr_director_confirmation','scr_confirmed','scr_analysis','scr_analysis_message','scr_analysis_at',
                      'scr_analysis_phase','scr_analysis_steps','scr_scenario','scr_media_name'):
            if field in d:
                view[field]=d[field]
    if scr_speakers.eligible(d) and request and scr_trial(request):
        try:
            kind=scr_speakers.media(ROOT,d)[2]
            view['scr_source_media_kind']=kind
            view['scr_analysis_route']='dialogue-and-picture' if kind=='video' else 'dialogue-and-audio'
        except (HTTPException,ValueError,OSError,subprocess.SubprocessError):
            view['scr_source_media_kind']=''
    view['role_library']=d.get('role_library',{})
    for row in view['rows']:
        row['screen_information']=cue_notes.screen_information(row,view['lines'])
        row['sheet_annotations']=script_sheet.annotations(view,row,dt.text_of(view,row))
    return dict(view,source_review=bool(source_review and d.get('media')),script_title=script_sheet.title(view),submitted_revision=d.get('submitted_revision'))


@app.get('/api/jobs/{key}/work-notes')
def personal_notes(key:str,request:Request,include_pending:bool=False,include_ranges:bool=False,by_cue:bool=False):
    job=record(key)
    store=cue_notes.WorkNotes(STATE)
    active=cue_notes.active_targets(job)
    notes={t:v for t,v in store.read(key,request.state.author).items() if t in active}
    if by_cue:
        return {r['cue_id']:value for r in editor_view(job,source_review=True)['rows']
                if r.get('cue_id') and (value:=cue_notes.for_row(notes,r))}
    if include_ranges or include_pending:
        result=dict(notes=notes)
        if include_ranges:result['ranges']={t:v for t,v in store.ranges(key,request.state.author).items() if t in notes}
        if include_pending:result['pending']=store.pending(key,request.state.author,job)
        return result
    return notes


@app.post('/api/jobs/{key}/work-notes/assign')
def assign_personal_note(key:str,request:Request,body:dict):
    with lock:
        job=record(key)
        if body.get('revision')!=job['revision']:raise HTTPException(409,'台本已更新，请刷新后重试')
        store=cue_notes.WorkNotes(STATE)
        origin,child=body.get('original'),body.get('child')
        if not isinstance(origin,str) or not isinstance(child,str) or origin not in store.pending(key,request.state.author,job).get(child,{}):
            raise HTTPException(409,'这条工作备注已处理或归属发生变化')
        store.assign(key,request.state.author,origin,child)
    return {'saved':True}


@app.put('/api/jobs/{key}/work-notes')
def save_personal_note(key:str,request:Request,body:dict):
    target=body.get('target')
    value=body.get('text')
    if not isinstance(target,str) or not isinstance(value,str) or len(value)>4000:
        raise HTTPException(422,'请填写有效的工作备注')
    with lock:
        job=record(key)
        if body.get('revision') != job['revision']:
            raise HTTPException(409,'台本已更新，请刷新后重试')
        if target not in cue_notes.active_targets(job):raise HTTPException(422,'未找到备注所属的台词或段落')
        ranges=body.get('ranges',[])
        if not isinstance(ranges,list) or any(not isinstance(s,dict) for s in ranges):
            raise HTTPException(422,'请重新圈选原文')
        try:spans=manuscript_ranges(job,body) if ranges else []
        except ValueError as err:raise HTTPException(422,str(err))
        cue_notes.WorkNotes(STATE).write(key,request.state.author,target,value.strip(),spans)
    return {'saved':True}


def scr_edit_writer(job,request):
    """Keep field credits with the frozen SCR revision. Never take an author from the request body."""
    if request is None or not scr_trial(request):
        return save
    author=request.state.author
    def values(data):
        return {r['cue_id']:(r.get('role'),r.get('corrected_text',r.get('subtitle_text')),
                             r.get('in'),r.get('out'),r.get('note'),r.get('status'))
                for r in data['rows'] if r.get('cue_id')}
    before=values(job)
    def write(data):
        current=values(data)
        changes={}
        for cue in sorted(before.keys() | current.keys()):
            if cue not in current:fields=['removed']
            elif cue not in before:fields=['added']
            else:
                fields=[name for name,left,right in zip(('role','text','in','out','note','status'),before[cue],current[cue]) if left!=right]
            if fields:changes[cue]=fields
        if changes:
            data.setdefault('scr_edit_credits',[]).append(dict(revision=data['revision'],author=author,changes=changes))
        save(data)
    return write


@app.put('/api/jobs/{key}/document')
def save_document(key:str,body:dict,request:Request=None):
    with lock:
        job=record(key)
        persist=scr_edit_writer(job,request)
        media=bool(job.get('media'))
        d=editor_view(job,body.get('source_review') is True and body.get('action')!='groups') if media else job
        def result():
            if media:
                stack=job.get('undo_stack',[])
                return dict(revision=job['revision'],redo_depth=len(job.get('redo_stack',[])),undo_depth=len(stack),undo_label=stack[-1].get('label','原文核对') if stack else '',can_undo_structure=bool(stack))
            return {'revision':d['revision'],**document_undo_state(d)}
        token=body.get('action_id')
        if token and token==job.get('last_document_action'):
            return result()
        if body.get('revision')!=d['revision']:raise HTTPException(409,'另一窗口已保存修改，请刷新核对')
        idx=body.get('row')
        if body.get('action')=='range' and isinstance(body.get('cue_id'),str):
            idx=next((i for i,r in enumerate(d['rows']) if r.get('cue_id')==body['cue_id']),None)
            body=dict(body,row=idx)
        if 'cue_id' in body and (type(idx)!=int or not 0<=idx<len(d['rows']) or d['rows'][idx].get('cue_id')!=body['cue_id']):
            raise HTTPException(409,'选中的台词已变化，请重新选择')
        if 'cue_ids' in body and body['cue_ids']!=[d['rows'][i].get('cue_id') for i in body.get('rows',[]) if type(i)==int and 0<=i<len(d['rows'])]:
            raise HTTPException(409,'选中的台词已变化，请重新选择')
        try:
            previous_mode=d['timing']
            action=body.get('action')
            stack=d.setdefault('document_undo',[])
            if d.get('structure_undo'):
                stack.append(dict(action='legacy',label='句表调整',values=d.pop('structure_undo'),entries={}))
            if action in ('undo','undo_structure','redo'):
                history_move(job,action,media)
                job['last_document_action']=token;job['revision']+=1;persist(job)
                return result()
            job.pop('redo_stack',None)
            if media and action in ('merge_selected','split','merge'):
                affected=body.get('rows',[]) if action=='merge_selected' else ([idx-1,idx] if action=='merge' and type(idx)==int else [idx])
                if isinstance(affected,list) and any(type(i)==int and 0<=i<len(d['rows']) and d['rows'][i].get('screen_hint') for i in affected):
                    raise ValueError('独立上屏提示请单独编辑')
            if media and action=='merge_selected':
                merge_track_selection(job,d,body.get('rows'))
                job['last_document_action']=token;job['revision']+=1;persist(job)
                return result()
            if media and action=='insert_speech':
                accept_speech_insertion(job,d,body)
                job['last_document_action']=token;job['revision']+=1;persist(job)
                return result()
            initial=copy.deepcopy(d) if media else None
            if action=='document_role':d.setdefault('role_library',{})
            before={} if media else {k:copy.deepcopy(d.get(k)) for k in DOC_EDIT_FIELDS}
            if action=='add':
                if d.get('open_frame') is not None:raise ValueError('请先完成当前拍点')
                account_name=getattr(request.state,'account_name','') if request else ''
                dt.add_subtitle(d,dict(body,author=account_name) if account_name else body)
            elif action=='track_delete' and media:
                idx=body.get('row')
                if type(idx)!=int or not 0<=idx<len(d['rows']) or d.get('open_frame') is not None:
                    raise ValueError('请选择要移出交付的字幕')
                d['rows'].pop(idx)
                d['intervals'].pop(idx)
            elif action in ('groups','split','merge','move'):
                if not d.get('split_version'):raise ValueError('请先生成逐句副本')
                if d.get('open_frame') is not None:raise ValueError('请先下字幕或撤销当前拍点')
                if action=='groups':
                    if media:mw.select_groups(d,body.get('groups'))
                    else:dt.change_groups(d,body.get('groups'),body.get('reset') is True)
                elif action=='move':
                    dt.reorder(d,body.get('row'),body.get('target'))
                else:
                    dt.edit_boundary(d,action,body.get('row'),body.get('cursor'),body.get('note_side'))
                    if media and action=='split':
                        right=d['rows'][body['row']+1]
                        if right.get('added'):right['added_id']=uuid.uuid4().hex
                        aligned=split_speech_edges(initial,initial['rows'][idx])
                        if aligned:
                            d['intervals'][idx:idx+2]=aligned
                            dt.assign(d,d['intervals'])
            elif action=='range':
                idx=body['row']
                if type(idx)!=int or not 0<=idx<len(d['rows']) or d.get('open_frame') is not None:
                    raise ValueError('请结束当前拍点并选择字幕条')
                pair=body['interval']
                if not isinstance(pair,list) or len(pair)!=2:
                    raise ValueError('字幕区段需要入点和出点')
                intervals=d['intervals'][:]
                intervals[idx]=pair
                dt.assign(d,intervals)
            elif action=='mode':
                if body.get('mode') not in ('auto','tap') or d.get('open_frame') is not None:
                    raise ValueError('请先结束当前拍点再切换模式')
                d['timing']=body['mode']
            elif action=='auto':
                dt.assign(d,dt.automatic(d,body['pace']))
                d.update(timing='auto',pace=body['pace'],open_frame=None)
            elif action=='timing':
                intervals=body['intervals']
                dt.assign(d,intervals)
                opened=body.get('open_frame')
                if opened is not None:
                    rate,drop,origin=dt.base(d)
                    limit=frame('23:59:59'+(';' if drop else ':')+f'{round(rate)-1:02}',rate,drop)-origin
                    if type(opened)!=int or not 0<=opened<limit or None not in intervals:
                        raise ValueError('未完成句的起点无效')
                d.update(timing='tap',open_frame=opened)
            elif action=='document_role':
                if type(idx)!=int or not 0<=idx<len(d['rows']):
                    raise ValueError('请选择有效的台词行')
                fields, kind = role_edit_fields(body)
                entry=d['rows'][idx]
                if fields['role_disposition']=='non_role':
                    if media:
                        raw=(next(c for c in job['added_subtitles'] if c['added_id']==entry['added_id'])
                             if entry.get('added') else job['rows'][entry['source']])
                        job.setdefault('undo_stack',[]).append(classify_media_role(job,raw))
                    else:
                        if d.get('open_frame') is not None:raise ValueError('请先完成当前拍点')
                        classify_document_role(d,entry)
                elif media:
                    change=dict(label='编辑角色',role_library=dict(job.get('role_library',{})))
                    if entry.get('added'):
                        change.update(workspace=True,rows=[],length=len(job['rows']),settings=copy.deepcopy(job.get('subtitle_settings')),
                                      added=copy.deepcopy(job['added_subtitles']))
                        entry=next(c for c in job['added_subtitles'] if c['added_id']==entry['added_id'])
                    else:
                        source=entry['source']
                        entry=job['rows'][source]
                        change.update(index=source,before=copy.deepcopy(entry))
                    job.setdefault('undo_stack',[]).append(change)
                if fields['role_disposition']!='non_role':
                    if kind:
                        job.setdefault('role_library',{})[fields['role']]=kind
                    entry.update(**fields,bound_role=True,role_conflict=False,role_edited=True)
                    entry.pop('speaker_parts',None)
            elif action=='line':
                idx=body['row'];text=body['text'].strip();role=body['role'].strip()
                if type(idx)!=int or not 0<=idx<len(d['rows']) or not (text or body.get('note','').strip()) or len(text)>12000 or len(role)>200:
                    raise ValueError('请检查台词与角色')
                if not all(c in '\t\n' or ord(c)>=32 for c in role+text):raise ValueError('包含无效控制字符')
                intervals=d['intervals'][:]
                recalculate=(d['timing']=='auto' and d['intervals']==dt.automatic(d,d['pace'])
                             and all(body.get(k)==d['rows'][idx].get(k) for k in ('in','out')))
                if intervals[idx] or body.get('in') or body.get('out'):
                    rate,drop,offset=dt.base(d)
                    intervals[idx]=[frame(body[k],rate,drop)-offset for k in ('in','out')]
                dt.assign(d,intervals)
                if role!=d['rows'][idx].get('role'):
                    d['rows'][idx].pop('speaker_parts',None)
                    d['rows'][idx]['bound_role']=True
                d['rows'][idx].update(corrected_text=text,role=role)
                if role:
                    d['rows'][idx].pop('role_disposition',None)
                if 'note' in body:
                    note=body['note']
                    if not isinstance(note,str) or len(note)>1000:raise ValueError('字幕说明限 1000 字')
                    entry=d['rows'][idx]
                    if entry.get('screen_hint'):
                        quote='“'+'\n'.join(a['quote'] for a in entry['note_anchors'])+'”'
                        if role or text or not note.startswith(quote):raise ValueError('请保留原文引句，在下方编辑补充提示')
                        entry['hint_body']=note[len(quote):].strip()
                        for a in entry['note_anchors']:a['comment']=note.strip()
                    entry.update(note=note.strip(),note_edited=True)
                name,role_notes=delivery_fields.role_fields(role)
                if role_notes and media:d['rows'][idx]['role']=name
                if role_notes and not media:
                    entry=d['rows'][idx]
                    entry.update(role=name,note='；'.join(filter(None,[entry.get('note',''),*role_notes])),note_edited=True)
                if recalculate and body.get('preserve_timing') is not True:dt.assign(d,dt.automatic(d,d['pace']))
            else:raise ValueError('未知操作')
            if action in ('auto','timing') and (action=='auto' or previous_mode!='tap'):
                for r in d.get('other_rows',[]):r.pop('held_interval',None)
            if media:
                if action!='document_role':
                    mw.apply(job,d,initial,action,body,dialogue_text,split_media_row,DOC_EDIT_NAMES.get(action,'手拍拍点'))
            else:remember_document_edit(d,before,action)
            job['last_document_action']=token
            job['revision']+=1;persist(job)
        except (ValueError,TypeError,AttributeError,KeyError,IndexError) as exc:
            raise HTTPException(422,str(exc) if isinstance(exc,ValueError) else '排时数据不完整')
        return result()


def create_episode(key,media,script,rate,origin):
    folder=ROOT/key
    staging=Path(tempfile.mkdtemp(prefix='.upload-',dir=ROOT))
    try:
        lines=read_document(script.filename or '',script.file.read(32_000_001),flat_word=True)
        suffix=Path(media.filename or '').suffix.lower()
        name='picture'+(suffix if re.fullmatch(r'\.[a-z0-9]{1,8}',suffix) else '.media')
        if media.size is not None and media.size > 4 * 1024**3:
            raise ValueError('单卷画面请控制在 4 GiB 以内')
        digest=hashlib.sha256()
        with (staging/name).open('wb') as out:
            while chunk := media.file.read(1024*1024):
                digest.update(chunk)
                out.write(chunk)
        rate,origin,duration=probe(staging/name,rate,origin)
        folder.mkdir(mode=0o700,exist_ok=True)
        (staging/name).replace(folder/name)
        d=dict(id=key,title=Path(script.filename or "台词本").stem,revision=0,status='待转写',match_policy=3,media_sha256=digest.hexdigest(),media=name,lines=lines,rate=rate,origin=origin,duration=duration)
        save(d)
    except Exception as e:
        raise HTTPException(422,str(e) if isinstance(e,ValueError) else '无法读取画面或剧本')
    finally:
        shutil.rmtree(staging,ignore_errors=True)
    pool.submit(process,key)
    return {'id':key}


class Episode(BaseModel):
    media: str = Field(default="",max_length=1000)
    script: str = Field(min_length=1,max_length=1000)
    media_size: int = Field(default=0,ge=0)
    script_size: int = Field(gt=0)
    media_mtime: int = Field(ge=0)
    script_mtime: int = Field(ge=0)


class Batch(BaseModel):
    timing: str = 'auto'
    pace: int = Field(default=220,ge=1,le=2000)
    episodes: list[Episode] = Field(min_length=1,max_length=500)
    rate: str = ''
    origin: str = ''


def batch_file(batch):
    if not re.fullmatch('[a-f0-9]{32}',batch):
        raise HTTPException(404,'批次不存在')
    return STATE/('batch-'+batch)


@app.put('/api/batches/{batch}')
def register_batch(batch:str,body:Batch,team_history:bool=False):
    path=batch_file(batch)
    config=body.model_dump()
    if len({(e.media or e.script) for e in body.episodes})!=len(body.episodes):
        raise HTTPException(422,'同一画面重复')
    with lock:
        if path.exists():
            if Batch(**json.loads(path.read_text())['config']).model_dump()!=config:
                raise HTTPException(409,'已有批次的文件清单不同')
        else:
            payload=dict(config=config,jobs=[uuid.uuid4().hex for _ in body.episodes])
            tmp=path.with_suffix('.tmp')
            tmp.write_text(json.dumps(payload,ensure_ascii=False))
            tmp.replace(path)
    if team_history:
        first = Path(body.episodes[0].script)
        remember_project('batch-'+batch, first.parent.name or first.stem)
    return batch_status(batch)


@app.post('/api/batches/{batch}/append')
def append_batch(batch:str,episodes:list[Episode]):
    with lock:
        path=batch_file(batch)
        if not path.is_file():raise HTTPException(404,'批次不存在')
        d=json.loads(path.read_text())
        existing={e.get('media') or e['script']:e for e in d['config']['episodes']}
        for ep in episodes:
            spec=ep.model_dump()
            id_path=ep.media or ep.script
            if id_path in existing:
                if spec!=existing[id_path]:raise HTTPException(409,'相同路径的源文件已经变更，请新建批次')
                continue
            if len(d['jobs'])>=500:raise HTTPException(422,'每批最多 500 份文稿')
            existing[id_path]=spec
            d['config']['episodes'].append(spec);d['jobs'].append(uuid.uuid4().hex)
        tmp=path.with_suffix('.tmp');tmp.write_text(json.dumps(d,ensure_ascii=False));tmp.replace(path)
    return batch_status(batch)


@app.get('/api/batches/{batch}')
def batch_status(batch:str):
    path=batch_file(batch)
    if not path.exists():
        raise HTTPException(404,'批次不存在')
    d=json.loads(path.read_text())
    episodes=[]
    for spec,key in zip(d['config']['episodes'],d['jobs']):
        job=record(key) if (STATE/key).is_file() else {}
        export_rows=job.get('rows',[])
        if job.get('media') and job.get('status')=='待校对' and (job.get('subtitle_settings') or any(r['status']=='review' for r in export_rows)):
            export_rows=export_view(job)['rows']
        reviewable=job.get('status')=='待校对' and bool(export_rows) and all(r['status']!='review' for r in export_rows) and any(r['status']=='ready' for r in export_rows)
        verified=reviewable and d.get('verified',{}).get(key)==job.get('revision')
        episodes.append(dict(**spec,revision=job.get('revision'),has_additions=bool(job.get('added_subtitles') or any(r.get('added') for r in job.get('rows',[]))),reviewable=reviewable,verified=verified,id=key if job else None,status=job.get('status','待上传'),
                             error=job.get('error','')))
    return dict(id=batch,episodes=episodes)


uploading=set()


@app.post('/api/batches/{batch}/episodes/{index}')
def upload_episode(batch:str,index:int,script:UploadFile=File(...),media:UploadFile|None=File(None)):
    path=batch_file(batch)
    if not path.exists():
        raise HTTPException(404,'批次不存在')
    d=json.loads(path.read_text())
    if not 0<=index<len(d['jobs']):
        raise HTTPException(404,'集数不存在')
    key=d['jobs'][index]
    with lock:
        if (STATE/key).exists():
            return {'id':key}
        if key in uploading:
            raise HTTPException(409,'本集正在另一端上传')
        uploading.add(key)
    try:
        config=d['config']
        spec=config['episodes'][index]
        for field,file in [('media',media),('script',script)]:
            if field=='media' and not spec.get('media') and file is None:continue
            if not file or file.filename!=spec[field].split('/')[-1] or file.size!=spec[field+'_size']:
                raise HTTPException(422,'文件与批次清单不一致')
        if media is None:return create_document(key,script,config['rate'],config['origin'],config.get('timing','auto'),config.get('pace',220))
        return create_episode(key,media,script,config['rate'],config['origin'])
    finally:
        with lock:
            uploading.discard(key)


def add_speaker_fields(draft,rows):
    version=scr_speakers.source_version(draft)
    for row in rows:
        group=scr_speakers.membership(draft,row)
        if group and scr_speakers.CUE.fullmatch(row.get('cue_id') or ''):
            row['speaker_group']=scr_speakers.token(draft,group,version)


@app.get('/api/jobs/{key}')
def get(key:str,request:Request=None):
    draft=record(key)
    return with_project_roles(review_view(draft),request)


def with_project_roles(view,request):
    # Resolve only the outgoing copy, after leaving the editing lock.
    if not request or view.get('scr_scenario')!='video':return view
    context=project_continuity(request,view)
    for row in view.get('rows',[]):
        if row.get('video_hint') and not (row.get('role') or row.get('bound_role') or row.get('role_edited')):
            row['video_hint']=context.resolve(row['video_hint'])
    return view


def source_spans(r):
    return r.get('spans') or [{k:r[k] for k in ('line','a','b')}]


def contains_excerpt(row, spans):
    return all(any(src['line']==part['line'] and src['a']<=part['a'] and part['b']<=src['b']
                   for src in source_spans(row)) for part in spans)


def separate_margin_notes(row):
    """Keep historical annotations outside a cue at their actual manuscript coordinates."""
    anchors=row.get('note_anchors') or []
    if not anchors or all(a.get('bound') or contains_excerpt(row,[a]) for a in anchors):
        return
    note=row.get('note','')
    local=[a for a in anchors if a.get('bound')]
    margin=list(row.get('margin_notes',[]))
    groups={}
    for anchor in anchors:
        if anchor.get('bound'):continue
        quote=anchor['quote']
        value=anchor.get('comment')
        if not value:
            # Older builds stored a generated role/position prefix before the quote.
            value=next((part for part in note.split('；') if part==quote or part.endswith(' · '+quote)),None)
        if value:
            groups.setdefault(value,[]).append(anchor)
    parts=note.split('；')
    for value,group in groups.items():
        if contains_excerpt(row,group):
            local.extend(group)
            continue
        # Match complete saved entries, preserving independently written notes.
        padded='；'+'；'.join(parts)+'；'
        token='；'+value+'；'
        if token not in padded:
            continue
        parts=padded.replace(token,'；',1)[1:-1].split('；')
        margin.append(dict(text=group[0].get('comment') or group[0]['quote'],
                           spans=[{k:a[k] for k in ('line','a','b')} for a in group]))
    row.update(note='；'.join(parts),note_anchors=local,margin_notes=margin)


def note_owner(d,spans):
    """Resolve a cue inside the selection's speaker group, keeping ambiguous prose for manual choice."""
    rows=d['rows']
    line=spans[0]['line']
    if any(s['line']!=line for s in spans):return None
    text=d['lines'][line].strip()
    direction=re.fullmatch(r'[（(].+[）)]',text)
    eligible=[(i,r) for i,r in enumerate(rows) if r['status'] in ('ready','review')]
    same=[i for i,r in eligible if r['line']==line]
    if not direction:
        inside=[i for i,r in eligible if contains_excerpt(r,spans)]
        if len(inside)==1:return inside[0]
        return same[0] if len(same)==1 and all(
            re.fullmatch(r'[（(].+[）)]',d['lines'][line][s['a']:s['b']].strip()) for s in spans) else None
    roles={r.get('role') for r in rows if r['line']==line and r.get('role')}
    if not roles and line:
        roles={d['lines'][line-1].strip(' ：:')}
    hits=[i for i,r in eligible if abs(r['line']-line)==1 and r.get('role') in roles
          and not re.fullmatch(r'[（(].+[）)]',dialogue_text(d,r).strip())]
    return hits[0] if len(hits)==1 else None


def attach_note(d,target,spans,value,inline_direction=False):
    rows=d['rows']
    if type(target)!=int or not 0<=target<len(rows) or rows[target]['status'] not in ('ready','review'):
        raise ValueError('请选择这条备注所属的台词')
    append_bound_note(d,rows[target],spans,value,inline_direction)


def append_bound_note(d,row,spans,value,inline_direction=False):
    prior=row.get('note','')
    entries=list(row.get('note_anchors',[]))
    for s in spans:
        anchor={**s,'quote':d['lines'][s['line']][s['a']:s['b']],'comment':value,'bound':True}
        if inline_direction:anchor['inline_direction']=True
        if anchor not in entries:entries.append(anchor)
    combined='；'.join(v for v in dict.fromkeys([*prior.split('；'),value]) if v)
    row.update(note=combined,note_anchors=entries,note_edited=True,literal_note=True)


def attach_legacy_notes(d):
    for row in d.get('rows',[]):
        if not row.get('margin_notes'):continue
        remaining=[]
        for note in row['margin_notes']:
            target=note_owner(d,note['spans'])
            if target is None:remaining.append(note)
            else:attach_note(d,target,note['spans'],note['text'])
        row['margin_notes']=remaining


def dialogue_text(d,r):
    if d.get('kind')=='document' and 'corrected_text' in r:return r['corrected_text']
    pieces=[]
    previous=None
    for span in source_spans(r):
        line=span['line']
        raw=d['lines'][line]
        if previous:
            if previous['line']!=line:
                pieces.append('\n')
            else:
                gap=raw[previous['b']:span['a']]
                if not gap.strip():
                    pieces.append(gap)
        pieces.append(raw[span['a']:span['b']])
        previous=span
    return ''.join(pieces)


def split_speech_edges(d,original):
    # Only a deliberate Web split with two exclusively linked, ordered speech
    # segments can replace the text-length estimate. Never re-time old records.
    ids=original.get('ids') or []
    if (not scr_features.trial.get() or len(ids)!=2 or original.get('status')!='ready'
            or not original.get('in') or not original.get('out') or original.get('added')
            or original.get('screen_hint') or original.get('foreign_review_kept_time')):
        return None
    speech=d.get('segments',[])
    if not all(type(k) is int and 0<=k<len(speech) for k in ids) or ids[0]>=ids[1]:
        return None
    if any(row is not original and row.get('status') in ('ready','review')
           and any(k in ids for k in row.get('ids') or []) for row in d['rows']):
        return None
    rate,drop,origin=dt.base(d)
    start,end=(frame(original[k],rate,drop)-origin for k in ('in','out'))
    pairs=[]
    for k in ids:
        seg=speech[k]
        if not (seg.get('text') or '').strip() or (seg.get('reel') and original.get('source_reel')
                and seg['reel']!=original['source_reel']):return None
        if not all(isinstance(seg.get(f),(int,float)) and math.isfinite(seg[f]) for f in ('start','end')):return None
        a=math.floor(seg['start']*float(rate)+1e-8)
        b=math.ceil(seg['end']*float(rate)-1e-8)
        if a<0 or a>=b or a>=end or b<=start or (pairs and a<pairs[-1][1]):return None
        if d.get('duration') and b>math.ceil(d['duration']*float(rate)):return None
        pairs.append([a,b])
    if original.get('timing_edit') or original.get('human_confirmed'):
        pairs[0][0],pairs[-1][1]=start,end
    return pairs


def split_media_row(d,idx,cursor,note_side=None):
    original=d['rows'][idx]
    raw=dialogue_text(d,original)
    _,text,note=delivery_fields.review_fields(raw,original.get('role',''),original)
    if original['status'] not in ('ready','review') or type(cursor)!=int or not 0<cursor<len(text) or not all(x.strip() for x in (text[:cursor],text[cursor:])):
        raise ValueError('请在有效台词的两个字之间拆句')
    source_cut=delivery_fields.source_boundary(raw,text,cursor)
    sides=[[],[]]
    offset=0
    previous=None
    for span in source_spans(original):
        ln,a,b=span['line'],span['a'],span['b']
        if previous:
            gap=d['lines'][ln][previous['b']:a] if previous['line']==ln else '\n'
            if not gap.strip():offset+=len(gap)
        cut=a+max(0,min(b-a,source_cut-offset))
        for side,lo,hi in ((0,a,cut),(1,cut,b)):
            if hi>lo:sides[side].append(dict(line=ln,a=lo,b=hi))
        offset+=b-a
        previous=span
    if not all(sides):raise ValueError('分界两侧需要有原文')
    parts=[]
    for spans in sides:
        r={**original,**spans[0],'ids':[]}
        if len(spans)>1:r['spans']=spans
        else:r.pop('spans',None)
        if parts:r.pop('margin_notes',None)
        parts.append(r)
    if original.get('cue_id'):cue_notes.split_owners(*parts)
    anchors=original.get('note_anchors',[])
    assigned=[[],[]]
    for anchor in anchors:
        inside=[i for i,part in enumerate(parts) if contains_excerpt(part,[anchor])]
        if len(inside)==1:
            owner=inside[0]
        elif note_side in ('left','right'):
            owner=int(note_side=='right')
        else:
            raise ValueError('请选择上屏提示归上一句还是下一句')
        # Keep the full original quote even if its range crosses the new boundary.
        assigned[owner].append(anchor if inside else dict(anchor,bound=True))
    comments=list(dict.fromkeys(a.get('comment',a['quote']) for a in anchors))
    structured=note=='；'.join(comments)
    if note and not structured and note_side not in ('left','right'):
        raise ValueError('请选择上屏提示归上一句还是下一句')
    for index,(part,words) in enumerate(zip(parts,(text[:cursor],text[cursor:]))):
        retained=assigned[index]
        if anchors:part['note_anchors']=retained
        if structured:
            direction='；'.join(dict.fromkeys(a.get('comment',a['quote']) for a in retained))
        else:
            direction=note if index==int(note_side=='right') else ''
        part.update(subtitle_text=words,note=direction,note_edited=True)
    delivery_fields.split_roles(original,text,cursor,parts)
    if original.get('in') and original.get('out'):
        rate,drop,origin=dt.base(d)
        start,end=[frame(original[k],rate,drop) for k in ('in','out')]
        if end-start<2:raise ValueError('区段不足两帧，请先延长')
        mid=start+max(1,min(end-start-1,round((end-start)*dt.count(text[:cursor])/(dt.count(text[:cursor])+dt.count(text[cursor:])))))
        aligned=split_speech_edges(d,original)
        for n,(r,a,b) in enumerate(zip(parts,(start,mid),(mid,end))):
            if aligned:a,b=(v+origin for v in aligned[n])
            r.update({'in':clock(a,rate,drop),'out':clock(b,rate,drop),'ids':[i for i,seg in enumerate(d['segments']) if seg['start']*float(rate)<b-origin and seg['end']*float(rate)>a-origin]})
    d['rows'][idx]=parts[0]
    d['rows'].append(parts[1])
    return dict(index=idx,before=original,appended=len(d['rows'])-1)


def merge_rows(d,idx,direction,hints):
    if direction not in ('up','down'):
        raise ValueError('请选择相邻方向')
    rows=d['rows']
    ordered=sorted((i for i,r in enumerate(rows) if r['status']!='merged'),
                   key=lambda i:(rows[i]['line'],rows[i]['a'],rows[i]['b'],i))
    at=ordered.index(idx)
    pos=at+(-1 if direction=='up' else 1)
    if not 0<=pos<len(ordered):
        raise ValueError('这一侧没有相邻剧本行')
    first,second=(ordered[pos],idx) if pos<at else (idx,ordered[pos])
    return merge_pair(d,first,second,hints)


def merge_pair(d,first,second,hints):
    rows=d['rows']
    left,right=rows[first],rows[second]
    joined_text=' '.join(r.get('subtitle_text',dialogue_text(d,r)) for r in (left,right)) if any('subtitle_text' in r for r in (left,right)) else None
    spans=source_spans(left)+source_spans(right)
    for a,b in zip(spans,spans[1:]):
        if (b['line'],b['a'])<(a['line'],a['b']):
            raise ValueError('原文选区有重叠，请先调整选区')
    old=[dict(index=i,before=dict(rows[i])) for i in (first,second)]
    roles={hints.get(i) or r.get('role') for i,r in ((first,left),(second,right))}
    roles.discard(None)
    roles.discard('')
    screen=all(r.get('kind')=='screen_caption' for r in (left,right))
    starts=[r['in'] for r in (left,right) if r.get('in')]
    ends=[r['out'] for r in (left,right) if r.get('out')]
    confirmed=all(r['status'] in ('ready','review') and not mw.pending_candidate(r) for r in (left,right))
    left.update(spans=spans,role=next(iter(roles)) if len(roles)==1 else '',
                role_conflict=len(roles)>1 or bool(left.get('role_conflict') or right.get('role_conflict')),
                ids=sorted(set(left.get('ids',[])+right.get('ids',[]))),
                status='excluded' if screen else 'review',human_confirmed=False,reason='画面字幕' if screen else '已合并，待核对')
    if confirmed:
        left.update(status='ready',human_confirmed=True,reason='人工合并')
    if left['role_conflict']:
        left['role']=''
        if confirmed:left.update(status='review',reason='已确认时段，待补角色')
    if starts and ends:
        left.update({'in':min(starts),'out':max(ends)})
    if screen:
        left['kind']='screen_caption'
    else:
        left.pop('kind',None)
    if left.get('cue_id') and right.get('cue_id'):cue_notes.merge_owners(left,(left,right))
    if right.get('note_anchors'):
        left['note_anchors']=[*left.get('note_anchors',[]),*right['note_anchors']]
    left['note']='；'.join(dict.fromkeys(r.get('note','') for r in (left,right) if r.get('note')))
    left['note_edited']=bool(left.get('note_edited') or right.get('note_edited'))
    if joined_text is not None:left['subtitle_text']=joined_text
    right.update(status='merged',merged_into=first)
    return dict(**old[0],others=old[1:])


def role_hints(d,structure=None):
    """Carry an attested character heading across its contiguous dialogue."""
    # Media transcripts lack document headings. One named cue cannot name its neighbours.
    if d.get('scr_scenario')=='video' and d.get('scr_media_only'):return {}
    rows=d.get('rows',[])
    known,heads,_,_=structure or analyse(d.get('lines',[]),{r['role'] for r in rows if r.get('role') and r.get('ids')},manual=d.get('heading_names'))
    by_line={}
    for i,r in enumerate(rows):
        by_line.setdefault(r['line'],[]).append((i,r))
    active=''
    hints={}
    for n,raw in enumerate(d.get('lines',[])):
        entries=by_line.get(n,[])
        if entries and all(r['status']=='merged' for _,r in entries):
            continue
        heading=raw.strip().rstrip('：:').strip()
        if n in heads:
            active=heads[n]['role']
            continue
        if heading in known and not any(r.get('ids') for _,r in entries):
            active=heading
            continue
        dialogue=[(i,r) for i,r in entries if r['status'] not in ('excluded','merged')]
        if not dialogue:
            active=''
            continue
        for i,r in sorted(dialogue,key=lambda item:item[1]['a']):
            if r.get('role'):
                active=r['role'] if r['role'] in known else ''
                continue
            prefix=raw[:r['a']].strip()
            if prefix.endswith(('：',':')):
                name=prefix[:-1].strip()
                active=name if name in known else ''
            if active and not r.get('role_conflict'):
                hints[i]=active
    return hints


def actor_colors(rows):
    # Key by normalized role name so cast order and batch boundaries do not affect color.
    import colorsys
    import unicodedata
    colors={}
    for name in {r.get('role') for r in rows if r.get('role')}:
        key=unicodedata.normalize('NFKC',name).strip().casefold()
        digest=hashlib.sha256(key.encode()).digest()
        hue=int.from_bytes(digest[:2],'big')/65536
        rgb=colorsys.hls_to_rgb(hue,.77+(digest[2]%9)/100,.64)
        colors[name]='#'+''.join(f'{round(255*c):02x}' for c in rgb)
    return colors


def historical_split_role(job, row):
    # Old multi-select merges kept cue IDs and undo snapshots, but no speaker spans.
    if row.get('bound_role') or not row.get('split_origins') or '/' not in row.get('role',''):
        return None
    text=row.get('subtitle_text','').strip()
    if not text:
        return None
    origins=set(row['split_origins'])
    for change in reversed(job.get('undo_stack',[])):
        if change.get('label')!='合并所选台词':
            continue
        matches=set()
        for _,prior in change.get('rows',[]):
            if prior.get('cue_id') in origins and (prior.get('subtitle_text') or dialogue_text(job,prior)).strip()==text:
                matches.add(prior.get('role',''))
        for prior in change.get('added') or []:
            if prior.get('cue_id') in origins and prior.get('corrected_text','').strip()==text:
                matches.add(prior.get('role',''))
        if matches:
            return matches.pop() if len(matches)==1 else None
    return None


def cancelled_split_ranges(rows):
    """A fully cancelled split is selectable as its contiguous original text."""
    groups = {}
    for i,row in enumerate(rows):
        if row['status']!='merged' and row.get('split_origins'):
            groups.setdefault((row['line'],row['split_origins'][-1]),[]).append(i)
    result = {}
    for (line,_),indices in groups.items():
        if len(indices)<2 or any(rows[i]['status']!='excluded' or len(source_spans(rows[i]))!=1
                                 or rows[i].get('kind') not in (None,'non_dialogue') for i in indices):
            continue
        indices.sort(key=lambda i:rows[i]['a'])
        if all(rows[left]['b']==rows[right]['a'] for left,right in zip(indices,indices[1:])):
            span = dict(line=line,a=rows[indices[0]]['a'],b=rows[indices[-1]]['b'])
            result.update((i,span) for i in indices)
    return result


def foreign_dialogue_reviewable(job, row):
    return (job.get('scr_scenario') == 'foreign' and job.get('scr_analysis') not in ('queued', 'transcribing')
            and row['status'] in ('review', 'ready') and not row.get('kind')
            and row.get('role') not in ('画面字幕', '上屏字幕', '片头字幕'))


def foreign_linked_speech(job, row):
    segments = job.get('segments', [])
    return sorted((segments[i] for i in set(row.get('ids') or ())
                   if type(i) is int and 0 <= i < len(segments)), key=lambda segment: segment['start'])


def foreign_speech_timecodes(job, speech):
    if not speech:
        return None
    rate, drop, origin = dt.base(job)
    start = max(0, math.floor(Fraction(str(speech[0]['start'])) * rate))
    end = min(math.ceil(job['duration'] * rate),
              max(math.ceil(Fraction(str(segment['end'])) * rate) for segment in speech))
    if start < end:
        return {key:clock(origin + t,rate,drop) for key,t in (('in',start),('out',end))}
    return None


def foreign_review_options(job, row, speech=None):
    if not foreign_dialogue_reviewable(job,row):
        return None
    words_pending = mw.pending_candidate(row)
    if not words_pending and not row.get('foreign_review_confirmed_text'):
        return None
    unplaced = not (row.get('in') and row.get('out'))
    options = dict(words=words_pending, unplaced=unplaced)
    if speech is None:
        speech = foreign_linked_speech(job,row)
    if speech:
        pair = foreign_speech_timecodes(job,speech)
        if pair:
            options['timing'] = pair
            options['timing_pending'] = (not row.get('foreign_review_kept_time') and not row.get('timing_edit')
                                         and any(row.get(key) != time for key,time in pair.items()))
        translations = [(segment.get('zh') or '').strip() for segment in speech]
        translation = ' '.join(translations) if all(translations) else ''
        if words_pending and 0 < len(translation) <= 12000:
            options['translation'] = translation
            source = row.get('subtitle_text', dialogue_text(job, row))
            if len(source) + len(translation) <= 2000:
                changes = [op for op in SequenceMatcher(None,source,translation).get_opcodes() if op[0]!='equal']
                options['source_diff'] = [i for _,a,b,_,_ in changes for i in range(a,b)]
                options['translation_diff'] = [i for _,_,_,a,b in changes for i in range(a,b)]
    return options if words_pending or unplaced or options.get('timing_pending') else None


def apply_foreign_review(job, index, body, change):
    row = job['rows'][index]
    choice = body.get('choice')
    labels = {'retain':'保留台本','adopt':'采用中文译文','edit':'改词',
              'align':'对齐原声时码','keep_time':'保留原时间'}
    if choice=='align' and foreign_dialogue_reviewable(job,row) and not mw.pending_candidate(row):
        pair = foreign_speech_timecodes(job,foreign_linked_speech(job,row))
        if not pair:
            raise ValueError('本句没有可对齐的原声时段')
        if all(row.get(key)==time for key,time in pair.items()):
            raise ValueError('本句时码已与原声对齐')
        row.update(pair,timing_edit=job['revision'] + 1)
        validate_range(job,row)
        change['label'] = '对齐原声'
        return
    options = foreign_review_options(job, row)
    if options is None or choice not in labels:
        raise ValueError('本句已无待审操作，请刷新后核对')
    if choice in ('align', 'keep_time'):
        if not options.get('timing_pending') or (choice=='keep_time' and options['unplaced']):
            raise ValueError('本句时码已处理，请刷新后核对')
        if choice == 'align':
            row.update(options['timing'], timing_edit=job['revision'] + 1)
            validate_range(job, row)
        else:
            row['foreign_review_kept_time'] = True
    else:
        if not options['words']:
            raise ValueError('本句台词已确认，请刷新后核对')
        text = options.get('translation') if choice=='adopt' else body.get('text') if choice=='edit' else None
        if choice!='retain' and (not isinstance(text,str) or not text.strip() or len(text)>12000):
            raise ValueError('没有可采用的译文或改词内容')
        if row.get('in') and row.get('out'):
            adopt_row(job, index, {'action': 'accept_match'})
        else:
            row.update(human_confirmed=True, reason='台词需定位')
        row['foreign_review_confirmed_text'] = True
        if choice!='retain' and text.strip()!=row.get('subtitle_text',dialogue_text(job,row)):
            row.update(subtitle_text=text.strip(), words_edited=True)
            record_source_edit(job, change, 'line', [change['before']], [index])
    change['label'] = labels[choice]


def inherited_speaker(row):
    # Import sets bound_role even for inferred names. Only repair untouched source labels.
    source=row.get('source_values',{}).get('role')
    return (row.get('role') in (source,speaker_name(source or ''))
            and not any(row.get(k) for k in ('human_confirmed','timing_edit','words_edited','kind',
                                             'spans','speaker_parts','role_conflict','split_origins','role_edited')))


def legacy_heading(row,heads):
    return (row.get('line') in heads and row.get('status')=='review'
            and inherited_speaker(row) and not row.get('ids') and not row.get('in'))


def review_view(d):
    private = ('rec_word_receipts','scr_delivery_flow','scr_cast','scr_import_digest','scr_edit_credits')
    if d.get('kind')=='document':
        rows,others=dt.with_labels(d)
        return {**{k:v for k,v in d.items() if k not in (*private,'structure_undo','document_undo','legacy_note_archive','redo_stack')},'rows':rows,'other_rows':others,'actor_colors':actor_colors(rows),
                **document_undo_state(d)}
    public={k:v for k,v in d.items() if k not in (*private,'undo_stack','legacy_note_archive','redo_stack')}
    rows=scr_speakers.projected(d,d.get('rows',[]),STATE)
    if d.get('scr_scenario')=='video' and d.get('segments'):
        scenes=[]
        if d.get('id'):
            try:
                scenes=chapters.read(scr_media_cache(d,'chapters')).get('items',[])
            except (ValueError,OSError):
                pass
        suggestions=scr_import.video_roles(d['segments'],scenes,rows)
        rows=[dict(r,video_hint=suggestions[r['ids'][0]]) if len(r.get('ids',[]))==1
              and 0<=r['ids'][0]<len(suggestions) else r for r in rows]
    structure=analyse(d.get('lines',[]),{r['role'] for r in rows if r.get('role') and r.get('ids')},manual=d.get('heading_names'))
    roles=role_hints(d,structure)
    delivery={}
    for i,r in enumerate(rows):
        if r['status'] in ('excluded','merged') or r.get('spans'):
            continue
        ctx=structure[2].get(r['line'])
        if ctx and ctx['delivery'] and ctx['role']==(r.get('role') or roles.get(i)):
            delivery[i]=ctx['delivery']
    edited_targets={target for change in d.get('track_comments',[])
                    if change['action']=='line' and change['before']!=change['after'] for target in change['targets']}
    display_rows=[]
    references=scr_import.cue_references(d)
    cancelled=cancelled_split_ranges(rows)
    for i,r in enumerate(rows):
        copy=dict(r)
        if d.get('scr_scenario')=='original' and legacy_heading(r,structure[1]):
            copy.update(status='excluded',reason='角色标题')
        if foreign_dialogue_reviewable(d,r):
            speech = foreign_linked_speech(d,r)
            options = foreign_review_options(d,r,speech)
            if options is not None:
                copy['foreign_review'] = options
            if not mw.pending_candidate(r):
                copy['foreign_align'] = foreign_speech_timecodes(d,speech)
        if i in cancelled:copy['cancelled_range']=cancelled[i]
        if i in references:copy['reference_interval']=references[i]
        recovered=historical_split_role(d,r) if not (r.get('speaker_parts') or r.get('role_disposition')) else None
        if recovered:copy['role']=recovered
        if not r.get('prompt_version'):separate_margin_notes(copy)
        spans=source_spans(r)
        contexts=[structure[2].get(part['line']) or {} for part in spans]
        labels={ctx.get('label') for ctx in contexts}
        if not r.get('bound_role') and not r.get('role_conflict') and r['status'] not in ('excluded','merged') and len(labels)==1:
            label=next(iter(labels))
            ctx=contexts[0]
            role=r.get('role') or roles.get(i)
            if label and role and (role==ctx['role'] or role in [part.strip() for part in re.split('[/／]',ctx['role'])]):
                if r.get('role'):
                    copy['role']=label
                else:
                    roles[i]=label
        if (d.get('scr_scenario')=='original' and r['status']=='review' and not recovered
                and inherited_speaker(r) and r['line'] in structure[2]):
            ctx=structure[2][r['line']]
            if ctx['heading_line'] in structure[1] and ctx.get('role'):
                copy['role']=ctx['role']
        if (d.get('scr_scenario')=='original' and not r.get('role_edited') and not r.get('speaker_parts')
                and copy.get('role')==r.get('source_values',{}).get('role') and copy.get('role')):
            copy['role']=speaker_name(copy['role'])
        display_rows.append(copy)
    section=''
    note=''
    by_line={}
    for idx,r in enumerate(display_rows):by_line.setdefault(r['line'],[]).append((idx,r))
    for i,raw in enumerate(d['lines']):
        if '\t' not in raw and (dt.SCENE.search(raw) or dt.SECTION.fullmatch(raw.strip())):
            section,note=raw.strip(),''
        for idx,r in sorted(by_line.get(i,[]),key=lambda pair:pair[1]['a']):
            if r.get('kind')=='note':
                note=dialogue_text(d,r)
            elif r['status'] in ('ready','review'):
                r['section']=r.get('section') or section
                label=r.get('role') or roles.get(idx,'')
                name,spoken,hint=delivery_fields.review_fields(dialogue_text(d,r),label,r)
                r.update(review_text=spoken,note=hint)
                if 'subtitle_text' in r and (r.get('words_edited') or idx in edited_targets):
                    original=dialogue_text(d,r)
                    if original!=spoken:
                        r['revised']=True
                        r['revision_marks']=[[a,b] for tag,_,_,a,b in SequenceMatcher(None,original,spoken,autojunk=False).get_opcodes()
                                              if tag!='equal' and a<b]
                if r.get('role'):r['role']=name
                elif name:roles[idx]=name
                note=''
    public['note_targets']={line:owner for line,text in enumerate(d['lines'])
                            if re.fullmatch(r'[（(].+[）)]',text.strip()) and
                            (owner:=note_owner(d,[dict(line=line,a=0,b=len(text))])) is not None}
    public['track_comments']=project_insertions(d,display_rows)
    if scr_features.trial.get() and scr_speakers.eligible(d):
        add_speaker_fields(d,display_rows)
    public['rows']=display_rows
    context=speech_manuscript_context(d,display_rows,speech_additions.contexts(d,structure))
    public['speech_context']=context
    public['added_subtitles']=speech_additions.decorate(d,context)
    public['actor_colors']=actor_colors(display_rows+[{'role':name} for name in [*roles.values(),*(ctx['role'] for ctx in structure[1].values())]])
    public.update(role_headings={i:ctx['role'] for i,ctx in structure[1].items() if i not in structure[3]},role_hints=roles,delivery_hints=delivery,metadata_lines=sorted(structure[3]),
                  undo_depth=len(d.get('undo_stack',[])),redo_depth=len(d.get('redo_stack',[])))
    return public


@app.get('/api/jobs/{key}/chapters')
def chapter_list(key:str,request:Request=None):
    draft=record(key)
    result=chapters.read(scr_media_cache(draft,'chapters'))
    if request and result.get('items'):
        context=project_continuity(request,draft)
        for scene in result['items']:
            related=context.related(scene.get('summary') or '')
            if related:scene['related']=related
    return result


@app.post('/api/jobs/{key}/chapters',status_code=202)
def generate_chapters(key:str):
    job=record(key)
    if job.get('kind')=='document':raise HTTPException(409,'纯文档没有音频总结')
    if job['status']!='待校对':
        raise HTTPException(409,'请等待对白处理完成')
    try:
        return start_chapters(job)
    except (ValueError,OSError) as exc:
        raise HTTPException(503,'段落总结暂不可用，请稍后重试。') from exc


# Media files are immutable within a job. Decode only the area being edited.
wave_decoders = BoundedSemaphore(2)
WAVE_SECONDS = 32
WAVE_HZ = 100


@lru_cache(maxsize=256)
def wave_peaks(path, chunk):
    with wave_decoders:
        decoded = subprocess.run([
            'ffmpeg', '-nostdin', '-v', 'error', '-protocol_whitelist', 'file',
            '-format_whitelist', 'mov,matroska,webm,avi,wav,mp3,flac,aac,mpeg,mpegts,ogg',
            '-ss', str(chunk * WAVE_SECONDS), '-threads', '1', '-i', str(path),
            '-t', str(WAVE_SECONDS), '-map', '0:a:0', '-vn', '-sn', '-dn',
            '-af', 'aresample=16000:first_pts=0', '-ac', '2',
            '-f', 's16le', 'pipe:1',
        ], capture_output=True, check=True, timeout=25)
    samples = array('h')
    samples.frombytes(decoded.stdout)
    if sys.byteorder != 'little':
        samples.byteswap()
    stride = 2 * 16000 // WAVE_HZ
    peaks = bytearray()
    for start in range(0, len(samples), stride):
        block = samples[start:start + stride]
        amplitude = max(max(block), -min(block)) / 32768
        peaks.append(round(255 * math.sqrt(amplitude)))
    return bytes(peaks)


@app.get('/api/jobs/{key}/waveform/{chunk}')
def waveform(key: str, chunk: int):
    job = record(key)
    if str(job.get('scr_shared_ref','')).startswith('@movie/') and not scr_features.private_enabled():
        raise HTTPException(404)
    if 'media' not in job or chunk < 0 or chunk * WAVE_SECONDS >= job['duration']:
        raise HTTPException(404, '这个区段没有音轨')
    try:
        peaks = wave_peaks(shared_media.draft_path(ROOT, job), chunk)
    except (OSError, subprocess.SubprocessError) as exc:
        raise HTTPException(503, '无法读取音轨波形') from exc
    return Response(peaks, media_type='application/octet-stream')


@app.get('/api/jobs/{key}/reel-video')
def scr_reel_video(key: str, asset: str, request: Request):
    if not scr_trial(request):
        raise HTTPException(404)
    # The job middleware supplies the authorized task. Never accept a path or project from the player.
    project = getattr(request.state, 'scr_delivery', {}).get('project')
    if not project:
        raise HTTPException(403, '请从审校任务进入')
    path = scr_import_scope(project)
    choice = shared_media.selected_asset(scr_workspace.iam(request, path+'/media'), asset)
    if choice['kind'] != 'video':
        raise HTTPException(404)
    file = shared_media.resolve(choice['reference'])
    if file is None:
        raise HTTPException(404, '原片暂不可读')
    return FileResponse(file)


@app.get('/api/jobs/{key}/media')
def media_file(key:str, preview:bool=False):
    d=record(key)
    if str(d.get('scr_shared_ref','')).startswith('@movie/') and not scr_features.private_enabled():
        raise HTTPException(404)
    if 'media' not in d:raise HTTPException(404,'纯文档没有媒体轨')
    source=shared_media.draft_path(ROOT, d)
    if preview and str(d.get('scr_shared_ref','')).startswith('@movie/'):
        # Only serve the verified, frame-for-frame proxy of this authorized NAS file.
        # draft_path already checked job, manifest, size and timestamp on this request.
        digest=shared_media.trial_movie()['sha256']
        proxy=STATE/'.scr-preview'/(digest+'.mp4')
        if not proxy.is_file():
            raise HTTPException(503,'兼容画面尚未就绪，请稍后刷新')
        return FileResponse(proxy, media_type='video/mp4',headers={'Cache-Control':'private, no-store'})
    return FileResponse(source)


def scr_picture_source(key, request, preview, reel):
    if not scr_trial(request):
        raise HTTPException(404)
    # Re-resolve each request via its existing job or assigned-reel permission checks.
    if reel:
        return scr_reel_video(key, reel, request).path
    return media_file(key, preview).path


@app.get('/api/jobs/{key}/picture-info')
def scr_picture_info(key: str, request: Request, preview: bool = False, reel: str = ''):
    return scr_picture.describe(scr_picture_source(key, request, preview, reel))


@app.get('/api/jobs/{key}/picture-chunk')
async def scr_picture_chunk(key: str, version: str, index: int, request: Request, reel: str = '', lightweight: bool = False):
    from starlette.concurrency import run_in_threadpool
    source = await run_in_threadpool(scr_picture_source, key, request, False, reel)
    return await scr_picture.fragment(source, version, index, request, lightweight=lightweight)


def validate_range(d,row):
    rate=Fraction(d['rate'])
    drop=';' in d['origin']
    t0=frame(d['origin'],rate,drop)
    a=frame(row.get('in',''),rate,drop)-t0
    b=frame(row.get('out',''),rate,drop)-t0
    if not 0<=a<b<=math.ceil(d['duration']*float(rate)):
        raise ValueError('入出点超出画面范围或顺序有误')


def adopt_row(d,idx,body):
    row=d['rows'][idx]
    action=body.get('action')
    quick=action=='accept_match'
    if quick and body.get('reference_interval') is not None and mw.pending_candidate(row):
        pair = scr_import.cue_references(d).get(idx)
        if pair is None or pair != body['reference_interval']:
            raise ValueError('候选时间已变化，请刷新后核对')
        rate, drop, origin = dt.base(d)
        row['in'],row['out'] = (clock(origin+t,rate,drop) for t in pair)
        row['ids'] = [i for i,seg in enumerate(d['segments'])
                      if seg['start']*rate < pair[1] and seg['end']*rate > pair[0]]
    if quick and (row['status']=='excluded' or not row.get('in') or not row.get('out')):
        raise ValueError('请先定位台词')
    values=row if quick else body
    raw=d['lines'][row['line']]
    a,b=values['a'],values['b']
    if type(a)!=int or type(b)!=int or not 0<=a<b<=len(raw) or not raw[a:b].strip():
        raise ValueError('请选择连续的原文台词')
    if row.get('spans') and (a,b)!=(row['a'],row['b']):
        raise ValueError('合并行使用原有选区')
    spans=source_spans(row) if row.get('spans') else [dict(line=row['line'],a=a,b=b)]
    if any(x['line']==y['line'] and max(x['a'],y['a'])<min(x['b'],y['b'])
           for other in d['rows'] if other is not row and other['status']=='ready'
           for x in spans for y in source_spans(other)):
        raise ValueError('这段原文已用于同一行的另一句台词')
    role=values.get('role','').strip() or role_hints(d).get(idx,'')
    if len(role)>200:
        raise ValueError('角色名过长')
    if (a,b)!=(row['a'],row['b']):row.pop('subtitle_text',None)
    row.update(role=role,a=a,b=b,**{'in':values['in'],'out':values['out']})
    validate_range(d,row)
    if role:
        row.pop('role_conflict',None)
    if not quick:
        rate=Fraction(d['rate'])
        drop=';' in d['origin']
        offset=frame(d['origin'],rate,drop)
        a_frame=frame(row['in'],rate,drop)-offset
        b_frame=frame(row['out'],rate,drop)-offset
        row['ids']=[index for index,seg in enumerate(d['segments'])
                    if Fraction(str(seg['start']))*rate < b_frame and Fraction(str(seg['end']))*rate > a_frame]
    reason='已确认时段，待补角色' if not role else ('人工确认匹配' if quick else '人工确认')
    row.pop('kind',None)
    if mw.pending_candidate(row):row['review_lane']=0
    else:row.setdefault('review_lane',0)
    row.update(status='ready' if role else 'review',human_confirmed=True,reason=reason)


def resolve_speech(d,body):
    k=body.get('segment')
    mode=body.get('disposition')
    if type(k)!=int or not 0<=k<len(d['segments']):raise ValueError('无效的语音段')
    decisions=d.setdefault('speech_decisions',{})
    if str(k) in decisions or any(k in r.get('ids',[]) for r in d['rows'] if r['status'] in ('ready','review')):
        raise ValueError('该转写已处理，请刷新')
    seg=d['segments'][k]
    rate,drop,origin=dt.base(d)
    a=origin+math.floor(Fraction(str(seg['start']))*rate)
    b=origin+math.ceil(Fraction(str(seg['end']))*rate)
    decision=dict(mode=mode)
    prior=dict(decisions)
    if mode=='discard':
        change=dict(speech_only=True)
    elif mode=='dialogue':
        role=body.get('role','').strip()
        if not role:raise ValueError('请填写角色名，可直接使用群杂')
        work=mw.workspace(d,review_view(d),dialogue_text)
        initial=copy.deepcopy(work)
        add=dict(text=seg['text'],role=role,author=body.get('author'),action_id=uuid.uuid4().hex,
                 **{'in':clock(a,rate,drop),'out':clock(b,rate,drop)})
        dt.add_subtitle(work,add)
        mw.apply(d,work,initial,'add',add,dialogue_text,split_media_row,'转写设为台词')
        decision.update(added_id=add['action_id'],role=role)
        change=d['undo_stack'].pop()
    elif mode in ('next','original','note'):
        idx=body.get('target')
        if type(idx)!=int or not 0<=idx<len(d['rows']):raise ValueError('请选择归属的原文')
        r=d['rows'][idx]
        if r['status']=='merged' or (r['status']=='excluded' and mode!='original'):
            raise ValueError('请选择有效的台词行')
        change=dict(index=idx,before=copy.deepcopy(r))
        decision['target']=idx
        if mode=='note':
            note='；'.join(filter(None,[review_view(d)['rows'][idx].get('note'),seg['text']]))
            if len(note)>1000:raise ValueError('逐句备注过长')
            r.update(note=note,note_edited=True)
        else:
            ids=set(r.get('ids',[]))
            if mode=='next':
                nxt=min((n for row in d['rows'] if row['status'] in ('ready','review') for n in row.get('ids',[]) if n>k),default=None)
                if nxt not in ids:raise ValueError('请选择时间线上下一句')
            if mode=='original':ids.clear()
            if mode=='next' and r.get('in') and r.get('out'):
                a=min(a,frame(r['in'],rate,drop))
                b=max(b,frame(r['out'],rate,drop))
            role=r.get('role') or role_hints(d).get(idx,'')
            r.update(ids=sorted(ids|{k}),role=role,status='ready' if role else 'review',human_confirmed=True,
                     reason='人工绑定转写',**{'in':clock(a,rate,drop),'out':clock(b,rate,drop)})
            r.pop('kind',None)
            validate_range(d,r)
    else:raise ValueError('请选择转写用途')
    decisions[str(k)]=decision
    change.update(speech_decisions=prior,label='处理语音转写')
    d['undo_stack'].append(change)


def manuscript_ranges(d, body):
    ranges = body.get('ranges') or [body]
    spans = []
    for item in ranges:
        line, a, b = (item.get(k) for k in ('line', 'start', 'end'))
        if (not all(type(v) is int for v in (line, a, b)) or not 0 <= line < len(d['lines'])
                or not 0 <= a < b <= len(d['lines'][line]) or d['lines'][line][a:b] != item.get('quote')
                or spans and (line, a) < (spans[-1]['line'], spans[-1]['b'])):
            raise ValueError('请重新圈选原文')
        spans.append(dict(line=line, a=a, b=b))
    return spans


def classify_sheet_selection(job, body):
    """Keep each selected sheet line on its own cue and exclude metadata cells."""
    spans = manuscript_ranges(job, body)
    wanted = {}
    for span in spans:
        wanted.setdefault(span['line'], []).append(span)
    columns = {}
    selected = []
    for line, raw in enumerate(job['lines'][:spans[-1]['line']+1]):
        cells = raw.split('\t')
        header = scr_import.header_fields(cells)
        if header:
            columns = header
            continue
        if line not in wanted or len(cells) < 2:
            continue
        col = columns.get('text')
        if col is None:
            values = scr_import.row_fields(raw, {})
            if not values or not values.get('text'):
                continue
            text = values['text']
            start = raw.rfind(text)
        elif col < len(cells):
            text = cells[col]
            start = sum(len(cell)+1 for cell in cells[:col])
        else:
            continue
        for part in wanted[line]:
            a, b = max(start, part['a']), min(start+len(text), part['b'])
            if a < b and raw[a:b].strip():
                selected.append(dict(line=line,start=a,end=b,quote=raw[a:b]))
    if not selected:
        raise ValueError('请圈选台词内容列中的文字')
    references = scr_import.cue_references(job)
    if len(selected)==1 or body['action'] not in ('book_candidate','book_dialogue'):
        targets = [classify_manuscript(job, {**body,**part,'row':None,'ranges':[part]}, references)
                   for part in selected]
        return targets[0]

    # A multi-row drag selects cues, including a partly covered first/last cell.
    # Preserve any earlier splits and the stable IDs used by casting and REC.
    by_line = {}
    for part in selected:
        by_line.setdefault(part['line'],[]).append((part['start'],part['end']))
    targets = []
    cancelled = cancelled_split_ranges(job['rows'])
    for index,row in enumerate(list(job['rows'])):
        if row['status']=='merged':
            continue
        if any(a < span['b'] and span['a'] < b for span in source_spans(row)
               for a,b in by_line.get(span['line'],())):
            target = classify_manuscript(job,{'row':index,'action':'book_dialogue'},references,cancelled)
            current = job['rows'][target]
            if body['action']=='book_candidate' and not current.get('in'):
                current.update(human_confirmed=False,reason='台词待定位确认',subtitle_group='对白')
            targets.append(target)
    if not targets:
        raise ValueError('所选范围没有可标记的台词')
    return targets[0]


def classify_manuscript(d, body, references=None, cancelled=None):
    rows = d['rows']
    dialogue = body['action'] in ('book_dialogue','book_candidate')
    idx = body.get('row')
    if idx is not None:
        if type(idx) is not int or not 0 <= idx < len(rows) or rows[idx]['status'] == 'merged':
            raise ValueError('所选台词已变化')
    spans = None
    if idx is None:
        spans = manuscript_ranges(d, body)
    elif dialogue and rows[idx]['status']=='excluded' and rows[idx].get('split_origins'):
        group = (cancelled if cancelled is not None else cancelled_split_ranges(rows)).get(idx)
        if group:spans=[group]
    if spans is not None:
        # Retain the unselected source on its own cue, including its original timing.
        # A new excerpt receives timing only through the explicit location workflow.
        matches = []
        for i, row in enumerate(rows):
            if row['status'] == 'merged':
                continue
            original = source_spans(row)
            rest = []
            removed = False
            for part in original:
                line, a, b = (part[k] for k in ('line','a','b'))
                cursor = a
                for cut in spans:
                    if cut['line'] != line or cut['b'] <= cursor or cut['a'] >= b:
                        continue
                    removed = True
                    if cursor < cut['a']:
                        rest.append(dict(line=line, a=cursor, b=cut['a']))
                    cursor = min(b, cut['b'])
                if cursor < b:
                    rest.append(dict(line=line, a=cursor, b=b))
            if removed:
                matches.append((i, original, rest))
        if len(matches) == 1 and matches[0][1] == spans:
            idx = matches[0][0]
        else:
            role = rows[matches[0][0]].get('role', '') if matches else ''
            for i, original, rest in matches:
                row = rows[i]
                if not rest:
                    row.update(status='merged', merged_into=len(rows))
                    continue
                # Map retained source boundaries onto independently corrected dialogue.
                if 'subtitle_text' in row:
                    raw = dialogue_text(d, row)
                    edited = row['subtitle_text']
                    opcodes = SequenceMatcher(None, raw, edited, autojunk=False).get_opcodes()
                    def offset(pos, end=False):
                        for tag, a, _, x, y in opcodes:
                            if tag == "insert" and a == pos:
                                return y if end else x
                        if pos == len(raw):
                            return len(edited)
                        for _, a, b, x, y in opcodes:
                            if a <= pos < b:
                                return x + round((pos-a)*(y-x)/(b-a))
                    retained = []
                    for span in rest:
                        before = []
                        for part in original:
                            if part['line'] == span['line'] and part['a'] <= span['a'] < part['b']:
                                before.append({**part, 'b':span['a']})
                                break
                            before.append(part)
                        a = len(dialogue_text(d, {'spans':before}))
                        retained.append(edited[offset(a):offset(a+span['b']-span['a'], end=True)])
                    row['subtitle_text'] = ''.join(retained)
                row.update(rest[0], spans=rest)
            idx = len(rows)
            rows.append(dict(**spans[0], spans=spans, role=role, ids=[], status='review'))
            cue_notes.bind_new(rows[-1])
            recover_sheet_source(d,[rows[-1]])
            references = None
    row = rows[idx]
    if dialogue and row.get('role_disposition')=='non_role':
        row.pop('role_disposition')
        row.pop('non_role_field',None)
    if dialogue and row.get('source_values'):
        if references is None:
            references = scr_import.cue_references(d)
        if idx in references:
            pair = references[idx]
            rate,drop,origin=dt.base(d)
            row.pop('kind',None)
            row['subtitle_group']='对白'
            if not pair and body['action']=='book_dialogue' and row.get('in') and row.get('out'):
                validate_range(d,row)
                row.update(status='review')
                adopt_row(d,idx,{'action':'accept_match'})
            elif pair:
                row.update(status='review')
                values={**row,'in':clock(origin+pair[0],rate,drop),'out':clock(origin+pair[1],rate,drop)}
                adopt_row(d,idx,values)
            else:
                row.update(status='review',human_confirmed=body['action']=='book_dialogue',
                           reason='台词需定位' if body['action']=='book_dialogue' else '台词待定位确认',ids=[])
                row.pop('in',None)
                row.pop('out',None)
            return idx
    if body['action']=='book_candidate' or (dialogue and body.get('playhead') is not None and not (row.get('in') and row.get('out'))):
        rate,drop,origin=dt.base(d)
        limit=math.ceil(d['duration']*rate)
        at=body.get('playhead')
        if type(at) is not int or not 0<=at<=limit or limit<1:
            raise ValueError('播放头位置无效')
        start=min(at,limit-1)
        words=row.get('review_text',row.get('subtitle_text',dialogue_text(d,row)))
        # Give viewers time to find even a one-character caption in the picture.
        minimum_frames=math.ceil(Fraction(6,5)*rate)
        duration=max(minimum_frames,dt.reading_frames(words,rate,230))
        end=min(limit,start+duration)
        if 'candidate_end' in body:
            requested=body['candidate_end']
            if type(requested) is not int or not start<requested<=limit:
                raise ValueError('候选区间无效，请重新定位')
            end=min(end,requested)
        row.pop('kind',None)
        row.update(review_lane=0,status='review',reason='台词待定位确认',human_confirmed=False,subtitle_group='对白',
                   ids=[i for i,v in enumerate(d['segments']) if v['start']*rate<end and v['end']*rate>start],
                   **{'in':clock(origin+start,rate,drop),'out':clock(origin+end,rate,drop)})
        if body['action']=='book_dialogue':
            adopt_row(d,idx,{'action':'accept_match'})
    elif dialogue:
        row.pop('kind', None)
        row['subtitle_group']='对白'
        if row.get('in') and row.get('out'):
            row['status'] = 'review'
            adopt_row(d, idx, {'action':'accept_match'})
        else:
            row.update(status='review', human_confirmed=True, reason='台词需定位')
    else:
        row.update(status='excluded', kind='non_dialogue', human_confirmed=False, reason='非台词')
    return idx


def subtract_selection(spans, selection):
    remaining=[]
    for span in spans:
        pieces=[(span['a'],span['b'])]
        for cut in selection:
            if cut['line']!=span['line']:continue
            pieces=[part for a,b in pieces for part in ((a,min(b,cut['a'])),(max(a,cut['b']),b)) if part[0]<part[1]]
        remaining.extend(dict(line=span['line'],a=a,b=b) for a,b in pieces)
    return remaining


def remove_bound_mark(d,target):
    """A click identifies one annotation on one owner, even if source ranges overlap."""
    row=next((r for r in [*d['rows'],*d.get('added_subtitles',[])] if r.get('cue_id')==target.get('owner')),None)
    if row is None:raise ValueError('标记已变化，请重新点选')
    index=target.get('annotation')
    span={k:target.get(k) for k in ('line','a','b')}
    if index is not None:
        margins=row.get('margin_notes',[])
        if type(index)!=int or not 0<=index<len(margins) or span not in margins[index]['spans']:
            raise ValueError('上屏提示已变化，请重新点选')
        margins.pop(index)
        return
    anchors=row.get('note_anchors',[])
    comment=target.get('comment')
    def matches(anchor):return anchor.get('comment',anchor.get('quote'))==comment
    if not any(matches(a) and all(a.get(k)==v for k,v in span.items()) for a in anchors):
        raise ValueError('上屏提示已变化，请重新点选')
    row['note_anchors']=[a for a in anchors if not matches(a)]
    # The saved prompt field joins comments with full-width semicolons. Match
    # the entire bound value so punctuation inside an individual prompt survives.
    padded='；'+row.get('note','')+'；'
    if isinstance(comment,str) and '；'+comment+'；' in padded:
        row['note']=padded.replace('；'+comment+'；','；',1)[1:-1]
    row.update(note_edited=True,literal_note=True)


def remove_manuscript_mark(d,body):
    selected=manuscript_ranges(d,body)
    removed=False
    for row in [*d['rows'],*d.get('added_subtitles',[])]:
        margins=[]
        for annotation in row.get('margin_notes',[]):
            rest=subtract_selection(annotation['spans'],selected)
            removed |= rest!=annotation['spans']
            if rest:margins.append({**annotation,'spans':rest})
        if 'margin_notes' in row:row['margin_notes']=margins
        anchors=[]
        removed_comments=set()
        for anchor in row.get('note_anchors',[]):
            span={k:anchor[k] for k in ('line','a','b')}
            rest=subtract_selection([span],selected)
            if rest==[span]:
                anchors.append(anchor)
                continue
            removed=True
            comment=anchor.get('comment',anchor['quote'])
            removed_comments.add(comment)
            anchors.extend({**anchor,**part,'quote':d['lines'][part['line']][part['a']:part['b']],'comment':comment} for part in rest)
        if removed_comments:
            row['note_anchors']=anchors
            removed_comments.difference_update(a.get('comment',a['quote']) for a in anchors)
            row['note']='；'.join(v for v in row.get('note','').split('；') if v not in removed_comments)
    if removed:return
    if not any(r['status'] in ('ready','review') or (r['status']=='excluded' and r.get('kind')=='non_dialogue') for r in d['rows']
               if subtract_selection(source_spans(r),selected)!=source_spans(r)):
        raise ValueError('选区没有可移除的标记')
    idx=classify_manuscript(d,body)
    row=d['rows'][idx]
    row.pop('kind',None)
    row.update(status='excluded',reason='人工排除',human_confirmed=False)


def record_source_edit(job,step,action,before,targets):
    def words(row):
        return row['subtitle_text'] if 'subtitle_text' in row else dialogue_text(job,row)
    changes=job.setdefault('track_comments',[])
    step['comment_count']=len(changes)
    changes.append(dict(action=action,source_ranges=cue_notes.source_ranges(before),lines=sorted({s['line'] for row in before for s in source_spans(row)}),
                        targets=targets,before=[words(r) for r in before],after=[words(job['rows'][i]) for i in targets],
                        **{'in':mw.history_start([job['rows'][i] for i in targets]) or mw.history_start(before)}))


def save_screen_hint(job, body):
    additions=job.setdefault('added_subtitles',[])
    ref=body.get('hint_id')
    row=next((r for r in additions if r.get('screen_hint') and r['added_id']==ref),None)
    if ref is not None and row is None:raise ValueError('上屏提示已变化，请刷新')
    if body.get('remove'):
        if not row:raise ValueError('请选择已有上屏提示')
        additions.remove(row)
        return
    extra=body.get('note','')
    if not isinstance(extra,str) or len(extra)>1000:raise ValueError('补充提示限 1000 字')
    spans=row['note_anchors'] if row else manuscript_ranges(job,body)
    quotes=[job['lines'][s['line']][s['a']:s['b']] for s in spans]
    value='“'+'\n'.join(quotes)+'”'
    if extra.strip():value+='\n'+extra.strip()
    if len(value)>1000:raise ValueError('引文与补充提示合计限 1000 字')
    if row is None:
        rate,drop,origin=dt.base(job)
        limit=math.ceil(job['duration']*rate)
        at=body.get('playhead')
        if type(at)!=int or not 0<=at<=limit or limit<1:raise ValueError('播放头位置无效')
        start=min(at,limit-1)
        end=min(limit,start+max(math.ceil(Fraction(6,5)*rate),dt.reading_frames(value,rate,230)))
        row=dict(added=True,added_id=uuid.uuid4().hex,added_by=['上屏提示'],screen_hint=True,
                 role='',group='画面字幕',section='',corrected_text='',ids=[],status='ready',
                 order=max([len(job['rows']),*(r.get('order',0) for r in additions)])+1,
                 held_interval=[start,end],**{k:spans[0][k] for k in ('line','a','b')},
                 **{'in':clock(origin+start,rate,drop),'out':clock(origin+end,rate,drop)})
        cue_notes.bind_new(row)
        additions.append(row)
    row.update(note=value,hint_body=extra.strip(),note_anchors=[
        dict(line=s['line'],a=s['a'],b=s['b'],quote=q,comment=value) for s,q in zip(spans,quotes)])


def manuscript_edit(d, body):
    rows = d['rows']
    old = copy.deepcopy(rows)
    action = body['action']
    target = None
    previous_additions = None
    if action=='screen_hint':
        previous_additions=copy.deepcopy(d.get('added_subtitles',[]))
        save_screen_hint(d,body)
        if 'from_mark' in body:
            if not isinstance(body['from_mark'],dict) or body.get('hint_id'):raise ValueError('请选择要独立排时的提示')
            remove_bound_mark(d,body['from_mark'])
    elif action=='book_remove':
        additions_before=copy.deepcopy(d.get('added_subtitles',[]))
        if 'mark_target' in body:
            if not isinstance(body['mark_target'],dict):raise ValueError('请选择已有标记')
            remove_bound_mark(d,body['mark_target'])
        else:remove_manuscript_mark(d,body)
        if additions_before!=d.get('added_subtitles',[]):
            previous_additions=additions_before
    elif action=='book_margin_note':
        value=body.get('note')
        if not isinstance(value,str) or len(value)>1000:
            raise ValueError('备注限 1000 字')
        value=value.strip()
        idx=body.get('row')
        if idx is None:
            spans=manuscript_ranges(d,body)
            if not value:raise ValueError('请填写备注')
        else:
            pos=body.get('annotation')
            if type(idx)!=int or not 0<=idx<len(rows) or type(pos)!=int or not 0<=pos<len(rows[idx].get('margin_notes',[])):
                raise ValueError('原稿批注已变化')
            spans=rows[idx]['margin_notes'][pos]['spans']
        if value:
            owner=body.get('target')
            if 'target_added_id' in body:
                added_id=body['target_added_id']
                added=next((r for r in d.get('added_subtitles',[]) if r.get('added_id')==added_id),None)
                if (not isinstance(added_id,str) or not added_id or owner is not None or not added
                        or added.get('status') not in ('ready','review')
                        or not (added.get('from_transcript') or '语音转写' in (added.get('added_by') or []))):
                    raise ValueError('所属台词已变化，请重新选择')
                previous_additions=copy.deepcopy(d['added_subtitles'])
                append_bound_note(d,added,spans,value,body.get('inline_direction') is True)
            else:
                if owner is None:owner=note_owner(d,spans)
                attach_note(d,owner,spans,value,body.get('inline_direction') is True)
            if body.get('direction_cue') is not None:
                source=body['direction_cue']
                if type(source)!=int or not 0<=source<len(rows) or source==owner:
                    raise ValueError('请选择动作对应的另一句台词')
                old_cue=rows[source]
                if old_cue['status'] not in ('ready','review') or spans!=source_spans(old_cue) or not re.fullmatch(r'[（(].+[）)]',dialogue_text(d,old_cue).strip()):
                    raise ValueError('动作选区已变化，请重新选择')
                old_cue.update(status='excluded',kind='non_dialogue',reason='已标为台词备注',human_confirmed=False)
        if idx is not None:rows[idx]['margin_notes'].pop(pos)
    elif action in ('book_dialogue','book_candidate','book_non_dialogue'):
        ranges = body.get('ranges') or [body]
        sheet = body.get('row') is None and d.get('scr_source_type') and any(
            isinstance(r,dict) and type(r.get('line')) is int and 0<=r['line']<len(d['lines'])
            and '\t' in d['lines'][r['line']] for r in ranges)
        target = classify_sheet_selection(d, body) if sheet else classify_manuscript(d, body)
    elif action == 'book_merge':
        indices=body.get('rows')
        if not isinstance(indices,list) or len(indices)<2 or any(type(i)!=int for i in indices) or len(set(indices))!=len(indices):
            raise ValueError('请选择至少两句台词')
        ordered=sorted((i for i,r in enumerate(rows) if r['status'] in ('ready','review')),key=lambda i:(rows[i]['line'],rows[i]['a'],i))
        selected=[i for i in ordered if i in indices]
        if len(selected)!=len(indices) or ordered.index(selected[-1])-ordered.index(selected[0])+1!=len(selected):
            raise ValueError('请选择连续的台词')
        view=review_view(d)
        hints={i:r.get('role') or view['role_hints'].get(i) for i,r in enumerate(view['rows'])}
        workspace=mw.workspace(d,view,dialogue_text)
        first=selected[0]
        group=next((r['group'] for r in workspace['rows'] if r.get('source') in selected),'对白')
        for other in selected[1:]:
            merge_pair(d,first,other,hints)
            hints[first]=rows[first].get('role')
        rows[first]['subtitle_group']=group
    elif action == 'book_delete':
        indices = body.get('rows')
        if not isinstance(indices, list) or not indices:
            raise ValueError('请选择要删除的台词')
        for i in indices:
            if type(i) != int or not 0 <= i < len(rows) or rows[i]['status'] not in ('ready', 'review'):
                raise ValueError('所选字幕已变化')
            rows[i].update(status='excluded', reason='人工排除', human_confirmed=False)
            rows[i].pop('kind', None)
    else:
        line, a, b = (body.get(k) for k in ('line', 'start', 'end'))
        if not all(type(x) == int for x in (line, a, b)) or not 0 <= line < len(d['lines']) or not 0 <= a < b <= len(d['lines'][line]) or d['lines'][line][a:b] != body.get('quote') or not body['quote'].strip():
            raise ValueError('请重新圈选原文')
        src = None
        hits = [i for i,r in enumerate(rows) if r['status'] in ('ready','review') and any(x['line']==line and x['a']<b and a<x['b'] for x in source_spans(r))]
        if action=='book_add' and len(hits)==1:
            candidate=rows[hits[0]]
            if candidate['status']=='review' and not candidate.get('spans') and candidate['a']==a and candidate['b']==b:
                src=hits[0]
                if candidate.get('in') and candidate.get('out'):
                    adopt_row(d,src,{'action':'accept_match'})
        if any(i!=src for i in hits):
            raise ValueError('选区包含已有台词，请先拆句或选取空白原文')
        if src is None:
            rows.append(dict(role='', ids=[], status='review', reason='手动标为台词'))
            cue_notes.bind_new(rows[-1])
            src = len(rows)-1
        r = rows[src]
        if r.get('spans') or (line,a,b)!=(r.get('line'),r.get('a'),r.get('b')):
            for k in ('spans','subtitle_text','performance'):
                r.pop(k,None)
        r.pop('kind',None)
        r.update(line=line,a=a,b=b)
    changes=[(i,r) for i,r in enumerate(old) if rows[i]!=r]
    d.setdefault('undo_stack',[]).append(dict(workspace=True,rows=changes,length=len(old),settings=copy.deepcopy(d.get('subtitle_settings')),label='原稿标记'))
    if action=='book_merge':
        record_source_edit(d,d['undo_stack'][-1],'merge',[old[i] for i in selected],[first])
    if action=='book_delete':
        record_source_edit(d,d['undo_stack'][-1],'track_delete',[old[i] for i in indices],[])
    if previous_additions is not None:d['undo_stack'][-1]['added']=previous_additions
    return target


def mark_speaker_heading(d, body):
    spans=manuscript_ranges(d,body)
    if len(spans)!=1:raise ValueError('请只选择一行中的角色名')
    span=spans[0]
    line=span['line']
    raw=d['lines'][line]
    name=raw[span['a']:span['b']].strip()
    prefix=speaker_prefix(raw)
    if (not re.search(r'[^\W\d_]',name) or not re.fullmatch(r'[\w·・/／-]{1,30}',name) or raw[:span['a']].strip()
            or not prefix or prefix[1]!=name or prefix[3]
            or dt.SCENE.search(raw.strip())):
        raise ValueError('请只选独立角色行中的姓名，括号说明不用选')
    view=review_view(d)
    boundaries=view['role_headings']
    stop=next((i for i in range(line+1,len(d['lines'])) if i in boundaries
               or dt.SCENE.search(d['lines'][i].strip()) or dt.SPEAKER.fullmatch(d['lines'][i].strip())),len(d['lines']))
    changes=[]
    for i,r in enumerate(d['rows']):
        if not line<=r['line']<stop or r['status'] not in ('ready','review'):continue
        if r['line']==line:
            if (r.get('in') or r.get('ids') or r.get('human_confirmed') or r.get('words_edited')
                    or r.get('spans') or r.get('kind')):
                raise ValueError('选中的行已有对白或标注，请先核对该行')
            values=dict(status='excluded',reason='角色标题')
        else:
            if (r.get('kind') or r.get('speaker_parts') or r.get('spans') or r.get('role_edited')
                    or r.get('role_conflict') or (r.get('bound_role') and r.get('role') and
                    r['role'] not in (r.get('source_values',{}).get('role'),speaker_name(r.get('source_values',{}).get('role') or '')))):continue
            values=dict(role=name,bound_role=True,role_edited=True)
        changes.append((i,values))
    d.setdefault('undo_stack',[]).append(dict(workspace=True,rows=[(i,dict(d['rows'][i])) for i,_ in changes],
        length=len(d['rows']),settings=copy.deepcopy(d.get('subtitle_settings')),label='标为角色',
        role_library=dict(d.get('role_library',{})),heading_names=dict(d.get('heading_names',{}))))
    d.setdefault('heading_names',{})[str(line)]=name
    d.setdefault('role_library',{}).setdefault(name,'Role')
    for i,values in changes:d['rows'][i].update(values)


@app.patch('/api/jobs/{key}')
def edit(key:str,body:dict,request:Request=None):
    return with_project_roles(edit_current_job(key,body,request),request)


def edit_current_job(key,body,request):
    with lock:
        d=record(key)
        persist=scr_edit_writer(d,request)
        if d.get('kind')=='document':raise HTTPException(409,'请使用文稿排时接口')
        if d['status']!='待校对' or body.get('revision')!=d['revision']:
            raise HTTPException(409,'版本已更新，请刷新后核对')
        if 'cue_id' in body:
            i=body.get('row')
            if type(i)!=int or not 0<=i<len(d['rows']) or body['cue_id']!=d['rows'][i].get('cue_id'):
                raise HTTPException(409,'选中的台词已变化，请重新选择')
        history=d.setdefault('undo_stack',[])
        d.pop('last_document_action',None)
        if body.get('action') in ('undo','redo'):
            if body['action']=='undo' and not history:
                raise HTTPException(409,'本集没有可撤销的操作')
            try:history_move(d,body['action'],True)
            except ValueError as exc:raise HTTPException(409,str(exc))
            d['revision']+=1
            persist(d)
            return review_view(d)
        d.pop('redo_stack',None)
        if d.get('subtitle_settings',{}).get('open_frame') is not None:raise HTTPException(409,'请先结束手拍入点')
        try:
            if body.get('action')=='restore_track_mark':
                mw.restore_track_mark(d, body.get('comment'))
                d['revision']+=1
                persist(d)
                return review_view(d)
            if body.get('action') in ('screen_hint','book_remove','book_margin_note','book_add','book_delete','book_merge','book_dialogue','book_candidate','book_non_dialogue'):
                target = manuscript_edit(d,body)
                d['revision']+=1
                persist(d)
                return {**review_view(d), 'classified_row':target}
            if body.get('action')=='resolve_speech':
                resolve_speech(d,body)
                d['revision']+=1
                persist(d)
                return review_view(d)
            if body.get('action')=='adopt_selection':
                indices=body.get('rows')
                if not isinstance(indices,list) or not indices or any(type(i)!=int or not 0<=i<len(d['rows']) for i in indices) or len(set(indices))!=len(indices):
                    raise ValueError('请选择有效的候选行')
                transcript=body.get('transcript') is True
                if transcript and not (d.get('scr_media_only') and d.get('scr_scenario')=='video'):
                    raise ValueError('请从音视频转文档任务批量确认')
                before=[]
                for i in indices:
                    r=d['rows'][i]
                    if not mw.pending_candidate(r):
                        raise ValueError('所选候选状态已变化，请刷新')
                    before.append(dict(index=i,before=dict(r)))
                    if transcript:
                        if not r.get('ids') or r.get('kind') or r.get('screen_hint'):
                            raise ValueError('批量确认只适用于已有时码的转写台词')
                        validate_range(d,r)
                        r.update(status='ready',human_confirmed=True,timing_only_confirmed=True,
                                 reason='已确认台词',review_lane=0)
                    else:
                        adopt_row(d,i,{'action':'accept_match'})
                history.append(dict(**before[0],others=before[1:],label='批量采用时段'))
                d['revision']+=1
                persist(d)
                return review_view(d)
            if body.get('action')=='mark_speaker_heading':
                mark_speaker_heading(d,body)
                d['revision']+=1
                persist(d)
                return review_view(d)
            if body.get('action')=='heading_role':
                line=body.get('heading_line')
                if type(line) is not int or line not in review_view(d)['role_headings']:
                    raise ValueError('角色标题已变化')
                name=body.get('name')
                kind=role_type(body.get('role_type'))
                if not isinstance(name,str) or not name.strip() or len(name)>200 or kind not in ROLE_TYPES:
                    raise ValueError('请填写角色名和类型')
                name=name.strip()
                history.append(dict(workspace=True,rows=[],length=len(d['rows']),settings=copy.deepcopy(d.get('subtitle_settings')),
                                    role_library=dict(d.get('role_library',{})),heading_names=dict(d.get('heading_names',{})),label='编辑角色'))
                d.setdefault('role_library',{})[name]=kind
                d.setdefault('heading_names',{})[str(line)]=name
                d['revision']+=1
                persist(d)
                return review_view(d)
            idx=body['row']
            if type(idx)!=int or not 0<=idx<len(d['rows']):
                raise ValueError('无效行号')
            row=d['rows'][idx]
            change=dict(index=idx,before=dict(row))
            action=body.get('action')
            if row['status']=='merged':
                raise ValueError('请编辑合并后的剧本行')
            if action=='foreign_review':
                apply_foreign_review(d,idx,body,change)
            elif action=='anonymous_line' and d.get('scr_scenario')=='video':
                if row.get('status') not in ('review','ready') or not row.get('in') or not row.get('out'):
                    raise ValueError('请先核对本句时间码')
                row.pop('speaker_parts',None)
                row.update(role='',role_disposition='',bound_role=True,role_conflict=False,role_edited=True,
                           status='ready',human_confirmed=True,reason='人工确认')
            elif action=='bind_role' and body.get('role_disposition')=='non_role':
                change=classify_media_role(d,row)
            elif action=='bind_role':
                if row['status']=='excluded':
                    raise ValueError('请选择有效的台词行')
                fields, kind = role_edit_fields(body)
                if kind:
                    change['role_library']=dict(d.get('role_library',{}))
                    d.setdefault('role_library',{})[fields['role']]=kind
                row.pop('speaker_parts',None)
                row.update(**fields,bound_role=True,role_conflict=False,role_edited=True)
                if d.get('scr_scenario')=='video' and row.get('in') and row.get('out') and row.get('ids'):
                    row.update(status='ready',human_confirmed=True,reason='人工确认')
            elif action=='excerpt_note':
                spans = manuscript_ranges(d, body)
                if row['status'] not in ('review','ready') or not contains_excerpt(row,spans):
                    raise ValueError('该选区属于原稿批注，请重新圈选')
                value = body.get('note')
                if not isinstance(value,str) or not value.strip():
                    raise ValueError('请填写备注')
                value = value.strip()
                old_note = review_view(d)['rows'][idx].get('note','')
                combined = '；'.join(filter(None,[old_note,value]))
                if len(combined)>1000:
                    raise ValueError('逐句备注超过 1000 字')
                row.update(note=combined,note_edited=True,literal_note=True,note_anchors=[*row.get('note_anchors',[]),
                           *[{**s,'quote':d['lines'][s['line']][s['a']:s['b']],'comment':value} for s in spans]])
            elif action=='source_note':
                line,start,end=(body.get(k) for k in ('line','start','end'))
                if not all(type(v)==int for v in (line,start,end)) or not 0<=line<len(d['lines']) or not 0<=start<end<=len(d['lines'][line]) or row['status']=='excluded':
                    raise ValueError('请选择原文并指定一条录音台词')
                quote=d['lines'][line][start:end]
                if quote!=body.get('quote') or not quote.strip():
                    raise ValueError('原文选区已变化，请重新选择')
                view=review_view(d)['rows'][idx]
                note='；'.join(dict.fromkeys(filter(None,[view.get('note'),quote])))
                if len(note)>1000:raise ValueError('逐句备注超过 1000 字')
                row.update(note=note,note_edited=True,literal_note=True,note_anchors=[*row.get('note_anchors',[]),dict(line=line,a=start,b=end,quote=quote,comment=quote,bound=True)])
            elif action=='edit_note':
                note=body.get('note')
                if not isinstance(note,str) or len(note)>1000:raise ValueError('逐句备注限 1000 字')
                previous=row.get('note','')
                if previous and previous!=note.strip() and all(a.get('comment')==previous for a in row.get('note_anchors',[])):
                    row['note_anchors']=[{**a,'comment':note.strip()} for a in row.get('note_anchors',[])] if note.strip() else []
                row.update(note=note.strip(),note_edited=True,literal_note=True)
            elif action=='book_words':
                text=body.get('text')
                if row['status'] not in ('ready','review') or not isinstance(text,str) or not text.strip() or len(text)>12000:
                    raise ValueError('请填写有效的台词')
                before=review_view(d)['rows'][idx]['review_text']
                row['subtitle_text']=text.strip()
                comments=d.setdefault('track_comments',[])
                change['comment_count']=len(comments)
                comments.append(dict(lines=sorted({s['line'] for s in source_spans(row)}),source_ranges=source_spans(row),action='line',
                                     before=[before],after=[text.strip()],targets=[idx], **{'in':row.get('in')}))
            elif action=='fields':
                role,text,note=(body[k] for k in ('role','text','note'))
                if not all(isinstance(v,str) for v in (role,text,note)) or len(role)>200 or len(text)>12000 or len(note)>1000 or not (text.strip() or note.strip()):
                    raise ValueError('请填写有效的台词或备注')
                if text.strip()!=review_view(d)['rows'][idx].get('review_text',dialogue_text(d,row)):
                    row['words_edited']=True
                role,extra=delivery_fields.role_fields(role)
                if role!=review_view(d)['rows'][idx].get('role'):
                    row.pop('speaker_parts',None);row['bound_role']=True
                if role:
                    row.pop('role_disposition',None)
                row.update(role=role,role_conflict=not (role or row.get('role_disposition')),subtitle_text=text.strip(),
                           note=note.strip(),note_edited=True,literal_note=True)
            elif action=='range':
                row.update({'in':body['in'],'out':body['out']})
                validate_range(d,row)
                rate,drop=Fraction(d['rate']),';' in d['origin']
                origin=frame(d['origin'],rate,drop)
                start,end=(frame(row[k],rate,drop)-origin for k in ('in','out'))
                row['ids']=[i for i,seg in enumerate(d['segments'])
                            if Fraction(str(seg['start']))*rate<end and Fraction(str(seg['end']))*rate>start]
            elif action=='split':
                change=split_media_row(d,idx,body.get('cursor'),body.get('note_side'))
                record_source_edit(d,change,'split',[change['before']],[idx,change['appended']])
            elif action=='merge':
                view=review_view(d)
                labels={i:r['role'] or view['role_hints'].get(i) for i,r in enumerate(view['rows'])}
                change=merge_rows(d,idx,body.get('direction'),labels)
                record_source_edit(d,change,'merge',[change['before'],change['others'][0]['before']],[change['index']])
            elif action=='screen_caption':
                row.update(status='excluded',kind='screen_caption',human_confirmed=False,reason='画面字幕')
            elif action=='restore_dialogue':
                if row.get('role_disposition')=='non_role':
                    row.pop('role_disposition')
                    row.pop('non_role_field',None)
                row.pop('subtitle_group',None)
                row.pop('kind',None)
                row.update(status='review',human_confirmed=False,reason='待核对对白')
            elif action=='unconfirm':
                row.update(status='review',human_confirmed=False,reason='待重新确认')
            elif body.get('add') is True:
                if row.get('spans'):
                    raise ValueError('请先撤销合并再拆分原文')
                change=dict(index=len(d['rows']),before=None)
                row=dict(line=row['line'],a=0,b=len(d['lines'][row['line']]),role=row['role'],ids=[],status='review',reason='请选择本行另一句台词')
                d['rows'].append(row)
            elif body.get('exclude') is True:
                row.pop('kind',None)
                if action=='exclude_note':
                    row['kind']='note'
                row.update(status='excluded',human_confirmed=False,reason='备注' if action=='exclude_note' else '人工排除')
            else:
                adopt_row(d,idx,body)
            history.append(change)
            d['revision']+=1
            persist(d)
        except (KeyError,TypeError,ValueError,AttributeError) as e:
            raise HTTPException(422,str(e))
        if body.get('timeline_receipt') is True and body.get('cue_id') and (
                action == 'accept_match' or action == 'foreign_review' and body.get('choice') == 'align'):
            return dict(revision=d['revision'],cue_id=body['cue_id'])
        return review_view(d)


@app.post('/api/jobs/{key}/confirm-recording')
def confirm_recording(key: str, body: dict, request: Request):
    if not scr_workspace.enabled():
        raise HTTPException(404)
    with lock:
        draft = record(key)
        revision = draft['revision']
        if body.get('revision')!=revision:
            raise HTTPException(409,'台本已有更新，请刷新后确认')
        chosen = body.get('cues',[])
        if not isinstance(chosen,list) or any(not isinstance(cue,str) for cue in chosen) or len(set(chosen))!=len(chosen):
            raise HTTPException(422,'交接台词范围无效')
        view = formal_view(draft)
        rows = [row for row in view['rows'] if row['status'] in ('ready','review')]
        if chosen:
            rows = [row for row in rows if row.get('cue_id') in chosen]
            if len(rows)!=len(chosen):
                raise HTTPException(422,'所选台词已变动，请重新选择')
        if not rows or any(not row.get('in') or not row.get('out') or (not row.get('paper_hint_only')
                           and not dt.text_of(view,row).strip()) for row in rows):
            raise HTTPException(422,'请先补齐所有交接台词的正文及入出点')
        if draft.get('scr_media_only') and draft.get('scr_scenario')=='video':
            rate,drop,offset=dt.base(draft)
            for number,row in enumerate(rows,1):
                try:
                    start,end=(frame(row[field],rate,drop)-offset for field in ('in','out'))
                    if not 0<=start<end<=round(draft['duration']*rate):raise ValueError()
                except (KeyError,TypeError,ValueError) as error:
                    raise HTTPException(422,f'请核对交接第 {number} 行的起止时间') from error
        previous = draft.get('scr_confirmed',{})
        if previous.get('revision')==revision and sorted(previous.get('cues',[]))!=sorted(chosen):
            if draft.get('submitted_revision')==revision or (STATE/(key+'.submitted.'+str(revision))).is_file():
                raise HTTPException(409,'已冻结的交接范围须通过新台本版本更改')
        if previous.get('revision')!=revision or sorted(previous.get('cues',[]))!=sorted(chosen):
            draft['scr_confirmed'] = dict(revision=revision,by=request.state.author,cues=chosen)
            save(draft)
        return {'revision':revision,'cues':chosen}


def rec_word_source(key, request):
    if not scr_trial(request):
        raise HTTPException(404)
    scope=scr_workspace.iam(request,'/v1/scr-workspace/jobs/'+key,'POST',{})
    changes=delivery_scope(scope['project'],request,'rec_words')
    if changes.get('job')!=key or changes.get('project')!=scope['project']:
        raise HTTPException(409,'录音使用的台本属于其他任务，请刷新后核对')
    return changes


def rec_word_rows(draft, source):
    rows={row.get('cue_id'):(index,row) for index,row in enumerate(draft['rows'])}
    result=[]
    for item in source['changes']:
        idx,row=rows.get(item['id'],(None,None))
        if not row or row.get('status') in ('merged','excluded') or row.get('screen_hint'):
            result.append(dict(item,blocked=True))
            continue
        if draft.get('kind')=='document':
            text=dt.text_of(draft,row)
        elif 'review_text' in row:
            text=row['review_text']
        elif 'subtitle_text' in row:
            text=row['subtitle_text']
        else:
            text=dialogue_text(draft,row)
        if text!=item['text']:
            result.append(dict(item,index=idx,current=text,conflict=text!=item['prior'],
                               blocked=bool(row.get('speaker_parts') or len(item['text'])>4000)))
    return dict(edition=source['edition'],revision=draft['revision'],rec_revision=source['revision'],
                rows=result,unresolved=source['unresolved'])


@app.get('/api/jobs/{key}/rec-words')
def rec_words(key:str,request:Request):
    source=rec_word_source(key,request)
    with lock:
        return rec_word_rows(record(key),source)


@app.post('/api/jobs/{key}/rec-words')
def adopt_rec_words(key:str,request:Request,body:dict):
    # Re-read both copies. The client can only name rows, never supply replacement text.
    source=rec_word_source(key,request)
    with lock:
        draft=record(key)
        view=rec_word_rows(draft,source)
        if any(body.get(k)!=view[k] for k in ('edition','revision','rec_revision')) or draft['status']!='待校对':
            raise HTTPException(409,'审校或录音版本有变化，请刷新后重新核对')
        items={row['id']:row for row in view['rows']}
        chosen=body.get('selected')
        if not isinstance(chosen,list) or not chosen or not all(isinstance(k,str) and k in items for k in chosen) or len(set(chosen))!=len(chosen):
            raise HTTPException(422,'请选择仍待核对的录音改词')
        if any(items[k]['blocked'] or (items[k]['conflict'] and body.get('confirm_conflicts') is not True) for k in chosen):
            raise HTTPException(409,'存在双方改动或结构变化，请先核对')
        persist=scr_edit_writer(draft,request)
        before=[]
        document=draft.get('kind')=='document'
        for key_id in chosen:
            item=items[key_id]
            i=item['index']
            row=draft['rows'][i]
            before.append((i,copy.deepcopy(row)))
            row['corrected_text' if document else 'subtitle_text']=item['text']
            if 'review_text' in row:row['review_text']=item['text']
            row['words_edited']=True
        if document:
            draft.setdefault('document_undo',[]).append(dict(action='line',label='采用 REC 改词',values={},entries=dict(rows=before)))
        else:
            draft.setdefault('undo_stack',[]).append(dict(workspace=True,rows=before,length=len(draft['rows']),
                settings=copy.deepcopy(draft.get('subtitle_settings')),label='采用 REC 改词'))
        draft.pop('redo_stack',None)
        draft['revision']+=1
        draft.setdefault('rec_word_receipts',[]).append(dict(revision=draft['revision'],edition=source['edition'],
            rec_revision=source['revision'],ids=chosen,by=request.state.author))
        persist(draft)
        return dict(revision=draft['revision'],count=len(chosen))


def recording_edits(snapshot, script):
    """Carry only original matching keys and explicitly edited columns, never the undo log."""
    ids = {cue['id'] for cue in script['cues']}
    result = {}
    for row in snapshot['rows']:
        source = row.get('source_values') or {}
        key = row.get('cue_id')
        if key not in ids or not source.get('text'):
            continue
        columns = [name for name, flag in [('time','timing_edit'), ('role','role_edited'),
                    ('text','words_edited'), ('note','note_edited')] if row.get(flag)]
        if row.get('foreign_review_confirmed_text') and 'text' not in columns:
            columns.append('text')
        original = re.sub(r'\W', '', source['text'])
        if original:
            result[key] = dict(fingerprint=hashlib.sha256(original.encode()).hexdigest(),
                               start=source.get('in',''), role=source.get('role',''), columns=columns)
    return result


@app.post('/api/jobs/{key}/submissions')
def submit_edition(key:str,body:dict,request:Request=None):
    workspace = scr_workspace.enabled()
    share_work_notes = body.get('share_work_notes', False) if workspace else False
    if type(share_work_notes) is not bool:
        raise HTTPException(422, '工作备注选项无效')
    with lock:
        d=record(key)
        rev=d['revision']
        if body.get('revision')!=rev:
            raise HTTPException(409,'内容已有修改，请刷新后重新提交')
        if d.get('open_frame') is not None or d.get('subtitle_settings',{}).get('open_frame') is not None:
            raise HTTPException(409,'请先完成本句手拍')
        # Freeze exactly the reviewed scope while still holding the draft lock.
        if workspace and d.get('scr_director_confirmation'):
            chosen = body.get('cues', d.get('scr_confirmed',{}).get('cues',[]))
            confirm_recording(key,dict(revision=rev,cues=chosen),request)
            d=record(key)
        # A timed-out immutable snapshot may already exist remotely. Never rewrite it,
        # or acknowledge that older snapshot as delivery of newly edited notes.
        frozen = (STATE/(key+'.submitted.'+str(rev))).exists()
        if workspace and share_work_notes and frozen:
            previous = read_submission(key,rev)
            notes = cue_notes.WorkNotes(STATE).read(key,request.state.author)
            chosen = set(d.get('scr_confirmed',{}).get('cues',[]))
            if chosen:
                notes = {r['cue_id']:value for r in formal_view(d)['rows'] if r.get('cue_id') in chosen
                         and (value:=cue_notes.for_row(notes,r))}
            same_notes = (previous.get('rec_note_author') == request.state.author and
                          previous.get('rec_work_notes') == notes)
            if d.get('submitted_revision') == rev and (not notes or same_notes):
                return {'revision':rev,'delivery':request.state.scr_delivery}
            if d.get('submitted_revision') != rev:
                if previous.get('rec_note_author') != request.state.author:
                    raise HTTPException(409,'上次提交尚未确认，请由原提交人重试')
                if body.get('columns') is not None and body['columns'] != previous.get('rec_columns'):
                    raise HTTPException(409,'交接列已冻结，请核对此版本')
        if workspace and share_work_notes and frozen and not same_notes:
            # Private notes do not advance the shared draft until their author submits them.
            rev += 1
            d['revision']=rev
            if d.get('scr_director_confirmation'):
                d['scr_confirmed']=dict(revision=rev,by=request.state.author,cues=list(sorted(chosen)))
            save(d)
        path=STATE/(key+'.submitted.'+str(rev))
        pending = not path.exists()
        columns = body.get('columns') if workspace else None
        if columns is not None:
            try:text_exports.columns(columns,'json')
            except ValueError as exc:raise HTTPException(422,str(exc))
        if pending:
            snapshot={k:v for k,v in d.items() if k not in ('undo_stack','document_undo','structure_undo',
                        'legacy_note_archive','redo_stack','scr_delivery_flow')}
            if scr_speakers.eligible(d):
                snapshot['rows']=scr_speakers.projected(d,d['rows'],STATE)
                snapshot['scr_speaker_frozen']=True
            snapshot['delivery_layout_version']=2
            if columns is not None:snapshot['rec_columns']=columns
            if workspace:
                snapshot['scr_schedule_package']=True
                snapshot['rec_screen_text']=True
                snapshot['confirmed_content_only']=bool(d.get('scr_director_confirmation'))
            if share_work_notes:
                notes = cue_notes.WorkNotes(STATE).read(key,request.state.author)
                chosen = set(snapshot.get('scr_confirmed',{}).get('cues',[]))
                if chosen:
                    notes = {r['cue_id']:value for r in formal_view(d)['rows'] if r.get('cue_id') in chosen
                             and (value:=cue_notes.for_row(notes,r))}
                snapshot['signed_work_notes'] = True
                snapshot['rec_work_notes'] = notes
                snapshot['rec_note_author'] = request.state.author
        elif workspace:
            snapshot = read_submission(key, rev)
            if columns is not None and columns!=snapshot.get('rec_columns'):raise HTTPException(409,'交接列已冻结，请核对此版本')
            author = snapshot.get('rec_note_author')
            if bool(author) != share_work_notes or (author and author != request.state.author):
                raise HTTPException(409, '该版本已按原备注选项冻结。请沿用原选项重试，或保存新的台本版本')
        if workspace:
            script = recording_script(snapshot, synthetic=scr_workspace.preview())
        else:
            render_export(d,'json')
        if pending:
            tmp=path.with_suffix('.'+str(rev)+'.tmp')
            tmp.write_text(json.dumps(snapshot,ensure_ascii=False))
            tmp.replace(path)
        if not workspace:
            d['submitted_revision']=rev
            save(d)
    if workspace:
        scope=scr_workspace.iam(request, '/v1/scr-workspace/jobs/'+key, 'POST', {})
        payload={'action':'submit','script':script}
        if scr_trial(request):
            edits=recording_edits(snapshot,script)
            if edits:
                payload['recording_edits']=edits
        result=scr_workspace.iam(request, '/v1/projects/'+scope['project']+'/stage-script','POST',payload)
        if result.get('version') != rev:
            raise HTTPException(502, '账号服务回执与送出的版本不一致，请刷新后核对')
        with lock:
            latest=record(key)
            mark_rec_submission(latest,rev)
            latest['submitted_revision']=max(latest.get('submitted_revision') or 0,rev)
            save(latest)
        return {'revision':rev, 'delivery':{'project':scope['project'],'submitted':rev,'adopted':scope.get('adopted')}}
    return {'revision':rev}


def mark_rec_submission(draft, version):
    versions = set(draft.get('scr_sent_versions',[]))
    if draft.get('submitted_revision') is not None:
        versions.add(draft['submitted_revision'])
    draft['scr_sent_versions'] = sorted(versions|{version})


def read_submission(key, revision):
    record(key)
    path=STATE/(key+'.submitted.'+str(revision))
    if not path.is_file():
        raise HTTPException(404,'找不到该审校版')
    frozen=json.loads(path.read_text())
    if scr_speakers.eligible(frozen):
        frozen['scr_speaker_frozen']=True
    return frozen


@app.get('/api/jobs/{key}/submissions/{revision}/{kind}')
def submitted_export(key:str,revision:int,kind:str):
    data=read_submission(key,revision)
    if kind=='schedule':return actor_schedule(data,True)
    if kind=='print':return print_script(data,True)
    return render_export(data,kind,submitted=True)


def actor_schedule(draft, submitted, kind='json'):
    if not scr_workspace.enabled():
        raise HTTPException(404)
    rows = [list(script_sheet.REC_SCHEDULE),*scr_cast.schedule_rows(draft)]
    if kind=='json' and not submitted:
        bindings = {}
        for key,row in scr_cast.active_bindings(draft.get('scr_cast')).items():
            if row['casting']=='已确认':
                bindings.setdefault(row['planned'],{}).setdefault(row['actor'],[]).append(key)
        keys = [entries for slot in sorted(bindings,key=lambda value:(not value,value)) for entries in bindings[slot].values()]
        return {**recording_document_response(kind,draft,submitted,rows,'schedule','actor-schedule',(26,26,24,24),landscape=True),'bindings':keys}
    return recording_document_response(kind,draft,submitted,rows,'schedule','actor-schedule',
                                       (26,26,24,24),landscape=True)


def original_paper_rows(draft, view):
    originals = {}
    marks = {}
    def mark(spans, kind):
        for span in spans:
            marks.setdefault(span['line'], []).append((span['a'], span['b'], kind))

    for row in draft['rows']:
        if row.get('added'):continue
        if row.get('source_values'):originals.setdefault(row['line'],row['source_values'])
        if row['status']=='excluded':mark(cue_notes.source_ranges([row]),'excluded')
    for cue in view['rows']:
        if cue['status'] not in ('ready','review'):continue
        spans = cue_notes.source_ranges([cue])
        if not cue.get('screen_hint'):
            mark(spans,'candidate' if mw.pending_candidate(cue) else 'confirmed')
        if cue.get('note'):
            mark(cue.get('note_anchors') or spans,'hint')

    rows = []
    for index,raw in enumerate(draft['lines']):
        if not raw.strip():continue
        original = originals.get(index,{})
        text = original.get('text',raw)
        offset = raw.rfind(text)
        ranges = []
        if offset>=0:
            for a,b,kind in marks.get(index,()):
                left,right = max(0,a-offset),min(len(text),b-offset)
                if left<right:ranges.append((left,right,kind))
        boundaries = sorted({0,len(text),*(n for a,b,_ in ranges for n in (a,b))})
        runs = []
        for a,b in zip(boundaries,boundaries[1:]):
            states = {kind for left,right,kind in ranges if left<=a and b<=right}
            # Historical exclusions may refer to the same text as an active cue.
            if states & {'candidate','confirmed'}:states.discard('excluded')
            labels = [kind for kind in ('confirmed','candidate','excluded','hint') if kind in states]
            if runs and runs[-1][1]==labels:runs[-1][0]+=text[a:b]
            else:runs.append([text[a:b],labels])
        rows.append(dict(line=index,role=original.get('role',''),corrected_text=text,source_runs=runs,
                         status='ready',paper_kind='source',**{'in':original.get('in'),'out':original.get('out')}))
    return rows


def recording_rows(draft, content='delivery'):
    """Resolve paper and export content from the same cue state as the video."""
    view = editor_view(draft, source_review=True)
    if content=='source':
        return {**view,'rows':original_paper_rows(draft,view)}
    rows = []
    for row in view['rows']:
        if row['status'] not in ('ready','review'):continue
        # Keep unnamed transcript lines visible, including missing times for validation.
        # Other pending matches and editorial exclusions keep their original rules.
        anonymous = (draft.get('scr_scenario')=='video' and draft.get('scr_media_only')
                     and (not row.get('role') or row.get('role_from_group')) and row.get('ids')
                     and (row.get('transcript_line') or row.get('reason')=='MOSS 原声转写，待导演核对'))
        pending = mw.pending_candidate(row) and not anonymous
        dialogue = not row.get('screen_hint') and (
            (content in ('delivery','confirmed') and not pending) or (content=='candidate' and pending))
        hint = cue_notes.screen_information(row,view['lines']) if content in ('delivery','hint') else ''
        if not dialogue and not hint:continue
        row = dict(row,paper_kind=('candidate' if pending else 'confirmed') if dialogue else 'hint')
        if not dialogue:row.update(corrected_text='',paper_hint_only=True)
        if content in ('candidate','confirmed'):row['note']=''
        rows.append(row)
    return {**view,'rows':rows}


def formal_view(draft,submitted=False):
    # Historical frozen packages retain the rules in effect at submission.
    if draft.get('scr_director_confirmation') and (not submitted or draft.get('confirmed_content_only')):
        return recording_rows(draft)
    return export_view(draft)


def rec_script_document(draft, submitted, kind, content='delivery', *, client_delivery=False):
    if content not in ('delivery','confirmed','candidate','hint','source') or (content!='delivery' and (kind!='json' or submitted)):
        raise HTTPException(422,'该筛选仅适用于当前工作稿预览')
    if not scr_workspace.enabled():
        raise HTTPException(404)
    if submitted and draft.get('rec_columns') and kind in ('docx','xlsx'):
        selected = set(draft.get('scr_retake') or draft.get('scr_confirmed',{}).get('cues',()))
        return render_export(draft,kind,draft['rec_columns'],submitted=True,
                             private_notes=draft.get('rec_work_notes'),selected_cues=selected)
    view = formal_view(draft,submitted) if content=='delivery' else recording_rows(draft,content)
    if view.get('status')!='待校对':raise HTTPException(409,'台本尚未就绪')
    scope = set(draft.get('scr_retake') or draft.get('scr_confirmed',{}).get('cues',())) if submitted else set()
    rows = [list(script_sheet.REC_SCRIPT)]
    cue_ids,shared_notes,row_kinds,source_runs = {},{},{},{}
    last_scene, sections = '', []
    ordered = view['rows'] if content=='source' else sorted(view['rows'],key=lambda r:r.get('in') or r.get('source_values',{}).get('in') or '99')
    for cue in ordered:
        if cue['status'] not in ('ready','review') or (scope and cue.get('cue_id') not in scope):
            continue
        dialogue = dt.text_of(view,cue) if 'corrected_text' in cue or view.get('kind')=='media' else dialogue_text(view,cue)
        if client_delivery:
            dialogue = scr_delivery.spoken_text(dialogue)
            if not dialogue.strip() or cue.get('paper_hint_only') or review_screen_hint(view,cue):
                continue
        scene = cue.get('section') or ''
        if dt.SCENE.search(scene.strip()):scene=''
        if scene and scene!=last_scene:
            sections.append(len(rows))
            rows.append([scene,'',''])
            last_scene = scene
        time = '\n'.join(filter(None,(cue.get('in') or (cue.get('source_values',{}).get('in') if content=='candidate' else ''),cue.get('out')))) or '待定位'
        hint = '' if client_delivery else cue_notes.screen_information(cue,view['lines'])
        if hint:dialogue = '\n'.join(filter(None,(dialogue,hint if cue.get('screen_hint') else '（'+hint+'）')))
        if submitted:shared_notes[len(rows)] = cue_notes.for_row(draft.get('rec_work_notes',{}),cue) or ''
        if content=='source':source_runs[len(rows)]=cue['source_runs']
        row_kinds[len(rows)] = cue.get('paper_kind','confirmed')
        cue_ids[len(rows)] = cue.get('cue_id')
        rows.append([time,cue.get('role') or '',dialogue])
    result = recording_document_response(kind,draft,submitted,rows,'script','recording-script',
                                       (19,17,64),sections=sections)
    if kind=='json':result.update(cue_ids=cue_ids,shared_notes=shared_notes,row_kinds=row_kinds,client_delivery=client_delivery)
    if content=='source':result['source_runs']=source_runs
    return result


def recording_document_response(kind,draft,submitted,rows,document,filename,weights,*,landscape=False,sections=()):
    time_spans = {}
    if landscape:
        for i,row in enumerate(rows[1:],1):
            if row[0]:
                start = i
            else:
                time_spans[start] = i-start+1
    paper=script_sheet.delivery_paper(draft,document)
    edition=('REC 交接版' if submitted else '工作稿')+f" v{draft['revision']}"
    subtitle='　·　'.join(filter(None,(paper['subtitle'],edition)))
    if kind=='json':
        return {'title':paper['title'],'subtitle':subtitle,'signoff':script_sheet.paper_signoff(paper),'paper':paper,'edition':edition,
                'revision':draft['revision'],'rows':rows,'sections':sections,'weights':weights,'time_spans':time_spans}
    data = {**script_sheet.apply_paper(draft,paper),'sheet_label':'排期表' if landscape else '配音台词本',
            'sheet_print_label':'打印排期表' if landscape else '打印台词本','column_weights':weights,'landscape':landscape,
            'section_rows':sections,'time_spans':time_spans,'formal_paper':True,
            'edition_label':edition+f" · {draft['rate']} fps"}
    if kind=='print':
        return HTMLResponse(script_sheet.print_page(data,None,submitted,table=rows,label=paper['title']),
                            headers={'Cache-Control':'no-store'})
    if kind in ('docx','xlsx'):
        content = text_exports.content(kind,rows,[],data,submitted=submitted)
        return Response(content,media_type=text_exports.FORMATS[kind],headers={
            'Content-Disposition':f'attachment; filename="{filename}-v{draft["revision"]}.{kind}"'})
    raise HTTPException(404)


@app.put('/api/jobs/{key}/delivery-paper/{document}')
def save_delivery_paper(key:str,document:str,request:Request,body:dict):
    if not scr_workspace.enabled() or document not in script_sheet.PAPER_TITLES:
        raise HTTPException(404)
    if request.state.scr_role=='reader':
        raise HTTPException(403,'当前账号只能查看交付文档')
    limits={'title':240,'subtitle':240,**dict.fromkeys(script_sheet.PAPER_SIGNOFF,60)}
    if document=='captions':limits['film']=240
    values=body.get('paper')
    if isinstance(values,dict):
        values={name:value for name,value in values.items() if name not in ('compiler','date')}
    if (not isinstance(values,dict) or set(values)!=set(limits) or
            any(not isinstance(value,str) or len(value)>limits[name] or any(ord(c)<32 for c in value)
                for name,value in values.items()) or not values['title'].strip()):
        raise HTTPException(422,'请填写文档标题。标题和副标题最多 240 字，审校最多 60 字。')
    paper={name:value.strip() for name,value in values.items()}
    with lock:
        draft=record(key)
        revision=body.get('revision')
        if type(revision)!=int or draft['revision']!=revision:
            raise HTTPException(409,'交付工作稿已更新，请重新打开编辑')
        if paper!=script_sheet.delivery_paper(draft,document):
            draft.setdefault('delivery_paper',{}).setdefault(document,{}).update(paper)
            draft['revision']+=1
            save(draft)
        return {'revision':draft['revision']}


@app.get('/api/jobs/{key}/schedule')
@app.get('/api/jobs/{key}/schedule/{kind}')
def working_actor_schedule(key: str,kind: str='json'):
    return actor_schedule(record(key),False,kind)


@app.get('/api/jobs/{key}/schedule-editions')
def actor_schedule_editions(key: str,request: Request):
    if not scr_workspace.enabled():
        raise HTTPException(404)
    draft = record(key)
    versions = set(draft.get('scr_sent_versions',[]))
    submitted = request.state.scr_delivery.get('submitted')
    if submitted is not None:
        versions.add(submitted)
    return {'editions':[version for version in sorted(versions,reverse=True)
                        if (STATE/(key+'.submitted.'+str(version))).is_file()]}


@app.get('/api/jobs/{key}/submissions/{revision}/schedule/{kind}')
def submitted_actor_schedule(key: str,revision: int,kind: str):
    return actor_schedule(read_submission(key,revision),True,kind)


@app.get('/api/jobs/{key}/recording-document/{kind}')
def working_recording_document(key: str,kind: str,content: str='delivery',audience: str=''):
    data = record(key)
    client = (audience=='client' or bool(data.get('scr_review_versions'))) and content=='delivery'
    return rec_script_document(data,False,kind,content,client_delivery=client)


@app.get('/api/jobs/{key}/submissions/{revision}/recording-document/{kind}')
def submitted_recording_document(key: str,revision: int,kind: str):
    return rec_script_document(read_submission(key,revision),True,kind)


@app.get('/api/jobs/{key}/rec-receipt')
def rec_receipt(key: str, request: Request):
    if not scr_workspace.enabled():
        raise HTTPException(404)
    record(key)
    return request.state.scr_delivery


def print_script(data,submitted):
    if data.get('notes_version'):
        return render_export(data,'print',submitted=submitted,
                             client_delivery=not submitted and bool(data.get('scr_review_versions')))
    view=export_view(data)
    if view.get('status')!='待校对':raise HTTPException(409,'台本尚未就绪')
    view['submitted_revision']=data.get('submitted_revision')
    def words(row):
        return dt.text_of(view,row) if view.get('kind')=='media' else dialogue_text(view,row)
    if 'script' in data.get('delivery_paper',{}):
        view=script_sheet.apply_paper(view,script_sheet.delivery_paper(data,'script'))
    elif scr_workspace.enabled():
        view={**view,'signoff':script_sheet.paper_signoff({})}
    page=script_sheet.print_page(view,words,submitted,label=view.get('document_label','配音台词本'))
    return Response(page,media_type='text/html',headers={'Cache-Control':'no-store'})


@app.get('/api/jobs/{key}/print')
def print_draft(key:str):
    return print_script(record(key),False)


@app.post('/api/jobs/{key}/export/{kind}')
def configured_export(key:str,kind:str,request:Request,body:dict):
    data=record(key)
    revision=body.get('revision')
    submitted=body.get('submitted') is True
    if submitted:
        if type(revision)!=int:raise HTTPException(422,'请选择审校版本')
        path=STATE/(key+'.submitted.'+str(revision))
        if not path.is_file():raise HTTPException(404,'找不到该审校版')
        data=json.loads(path.read_text())
    elif revision!=data['revision']:
        raise HTTPException(409,'台本版本已更新，请刷新后重试')
    notes=None
    if body.get('share_own_work_notes') is True and kind!='srt':
        notes=cue_notes.WorkNotes(STATE).read(key,request.state.author)
    include_excluded_names=body.get('include_excluded_names',True)
    if not isinstance(include_excluded_names,bool):
        raise HTTPException(422,'请选择是否包含排除名称')
    client = not submitted and (body.get('client_delivery') is True or bool(data.get('scr_review_versions')))
    return render_export(data,kind,body.get('columns'),body.get('edition','full'),submitted,notes,
                         include_excluded_names=include_excluded_names,client_delivery=client)


@app.get('/api/jobs/{key}/export/{kind}')
def export(key:str,kind:str,columns:str|None=None,edition:str='full',revision:int|None=None):
    try:layout=json.loads(columns) if columns else None
    except ValueError:raise HTTPException(422,'导出列配置无效')
    data=record(key)
    if revision is not None and revision!=data['revision']:
        raise HTTPException(409,'校对版本已更新，请刷新后导出对应版本')
    return render_export(data,kind,layout,edition,client_delivery=bool(data.get('scr_review_versions')))


def export_view(data):
    if not data.get('media'):return review_view(data)
    view=editor_view(data)
    for r,pair in zip(view['rows'],view['intervals']):
        if r['status']=='excluded' and r.get('reason')!='复核移出交付':r['status']='ready' if pair else 'review'
    return view


def render_export(data,kind,layout=None,edition='full',submitted=False,private_notes=None,selected_cues=None,
                  include_excluded_names=True,*,client_delivery=False,rec_screen_text=False):
    if edition not in ('full','source'):raise HTTPException(422,'请选择有效的台本版本')
    d=formal_view(data,submitted)
    if kind in ('print','docx','xlsx'):
        if 'script' in data.get('delivery_paper',{}):
            d=script_sheet.apply_paper(d,script_sheet.delivery_paper(data,'script'))
        elif scr_workspace.enabled():
            d={**d,'signoff':script_sheet.paper_signoff({})}
    d={**d,'rows':[row for row in d['rows'] if row.get('reason')!='复核移出交付' or row['status']!='excluded']}
    if not include_excluded_names:
        excluded=set((data.get('scr_cast') or {}).get('excluded_roles',[]))
        d['rows']=[row for row in d['rows'] if row.get('role') not in excluded]
    if selected_cues:d['rows']=[r for r in d['rows'] if r.get('cue_id') in selected_cues]
    has_additions=any(r.get('added') for r in d['rows'])
    if edition=='source':d['rows']=[r for r in d['rows'] if not r.get('added')]
    revision=d['revision']
    label='with-additions' if edition=='full' else 'without-additions'
    filename=f'dialogue-v{revision}'+('-'+label if has_additions else '')+'.'+kind
    if d['status']!='待校对':
        raise HTTPException(409,'文稿仍在处理中')
    rate=Fraction(d['rate'])
    roles={}
    cues=[]
    client_delivery = client_delivery and kind in ('docx','xlsx','print','txt','srt','csv')
    legacy=submitted and not data.get('notes_version') and not data.get('rec_columns')
    old_layout=submitted and not data.get('delivery_layout_version')
    if old_layout and layout is None:layout=[['time'],['role'],['text'],['note']]
    try:columns=(text_exports.legacy_columns if legacy else text_exports.columns)(layout,kind)
    except ValueError as e:raise HTTPException(422,str(e))
    if client_delivery:
        stripped = [[f for f in fields if f!='note'] for _,fields in columns]
        try:columns=text_exports.columns(stripped,kind)
        except ValueError as e:raise HTTPException(422,str(e))
    fields_selected={f for _,fields in columns for f in fields}
    if 'work_note' in fields_selected and kind!='srt' and private_notes is None:
        raise HTTPException(422,'请在本次导出中确认分享自己的工作备注')
    table=[[name for name,fields in columns if fields]]
    annotations=[]
    styled_cells={}
    for i,r in sorted(enumerate(d['rows']),key=lambda p:p[1].get('in') or '99'):
        if r['status'] not in ('ready','review'):
            continue
        text=dt.text_of(d,r) if d.get('kind')=='media' or r.get('paper_hint_only') else dialogue_text(d,r)
        if client_delivery:
            text=scr_delivery.spoken_text(text)
            if not text.strip() or r.get('paper_hint_only') or review_screen_hint(d,r):
                continue
        char=roles.setdefault((r.get('role') or '').strip(),'r'+str(len(roles)+1))
        source_reel = r.get('source_reel')
        reel = source_reel if source_reel and source_reel != '待核对' else '台本'
        cues.append(dict(id=f'c{i+1}',reel=reel,character=char,text=text,source_row=None if r.get('added') else r['line']+1,**{'in':r.get('in'),'out':r.get('out')}))
        if r.get('added'):
            authors=r.get('added_by') or []
            source_note='【新增字幕｜添加者 '+('、'.join(authors) or '未记录')+'】'
            cues[-1].update(added=True,added_by=authors,source_note=source_note)
        if r.get('delivery'):
            cues[-1]['delivery']=r['delivery']
        recording_note='' if client_delivery else r.get('note','') if legacy else cue_notes.plain_hint(r.get('note'))
        if legacy:recording_note=' '.join(filter(None,(recording_note,cues[-1].get('source_note',''))))
        if r.get('cue_id'):cues[-1]['cue_id']=r['cue_id']
        if rec_screen_text:
            hint = cue_notes.screen_information(r,d['lines'])
            if hint:
                cues[-1]['text'] = '\n'.join(filter(None,(text, '（上屏提示：'+hint+'）')))
        elif recording_note:cues[-1]['recording_note']=recording_note
        if r.get('section'):cues[-1]['section']=r['section']
        time=(r['in']+' – '+r['out']) if r.get('in') and r.get('out') else '待定位'
        values=dict(time=time,role=r.get('role',''),section=r.get('section',''),
                    note=r.get('note','') if legacy else recording_note,text=text)
        if not legacy:
            values['history']='\n'.join(item['text'] for item in script_sheet.annotations(d,r,text))
            values['work_note']=cue_notes.for_row(private_notes or {},r)
            for field in ('history','work_note'):
                if field in fields_selected and values[field]:cues[-1][field]=values[field]
        if not old_layout:
            hint='' if client_delivery else cue_notes.screen_information(r,d['lines'])
            caption_hint=hint if r.get('screen_hint') or not hint else '（'+hint+'）'
        rendered=[]
        output_col=0
        for _,fields in columns:
            combined=not old_layout and 'text' in fields and 'note' in fields
            runs=[]
            previous=None
            for field in fields:
                value=caption_hint if combined and field=='note' else values[field]
                if not value:continue
                if runs:
                    new_line=combined or (not old_layout and 'history' in (previous,field))
                    runs.append(('\n' if new_line else ' ',False))
                runs.append((value,field=='history'))
                previous=field
            if not old_layout and any(italic for _,italic in runs):
                styled_cells[len(table),output_col]=runs
            rendered.append(''.join(part for part,_ in runs))
            if fields:output_col+=1
        if legacy and r.get('added'):
            last=max(j for j,(_,fields) in enumerate(columns) if fields)
            rendered[last]=(rendered[last]+' '+source_note).strip()
        table.append([v for v,(_,fields) in zip(rendered,columns) if fields])
        if legacy and kind in ('docx','xlsx'):
            annotations.append(script_sheet.annotations(d,r,text) if columns[3][1] else [])
        if kind=='srt':
            payload=rendered[2]
            if not old_layout:
                payload='\n'.join(filter(None,(text if f=='text' else caption_hint
                            for f in columns[2][1] if f in ('text','note'))))
            elif not legacy:
                parts=[]
                for field in columns[2][1]:
                    if field=='text':parts.append(text)
                    if field=='note' and recording_note:
                        parts.append('（'+recording_note+'）')
                payload=' '.join(filter(None,parts))
            elif r.get('added') and source_note not in payload:payload=(payload+' '+source_note).strip()
            cues[-1].update(text=payload,display_order=i)
    if not cues:
        raise HTTPException(409,'没有可导出的台词')
    if kind=='srt':cues=[c for c in cues if c['in'] and c['out'] and c['text'].strip()]
    if kind=='print':
        page=script_sheet.print_page(d,None,submitted,table,styled_cells,label=d.get('document_label','配音台词本'))
        return Response(page,media_type='text/html',headers={'Cache-Control':'no-store'})
    if kind in text_exports.FORMATS:
        return Response(text_exports.content(kind,table,cues,d,annotations,submitted,styled_cells),media_type=text_exports.FORMATS[kind],
                        headers={'Content-Disposition':f'attachment; filename="{filename}"','X-Cue-Revision':str(revision)})
    if kind=='json':
        # IAM requires a nonempty internal label. REC uses is_subtitle to
        # display an empty name and to exclude anonymous lines from casting.
        characters=[dict(id=role_id,name=name) if name else
                    dict(id=role_id,name='未注明角色字幕',is_subtitle=True)
                    for name,role_id in roles.items()]
        return dict(frame_rate=dict(numerator=rate.numerator,denominator=rate.denominator,nominal=round(rate),drop_frame=';' in d['origin']),
                    characters=characters,cues=[c for c in cues if c['in'] and c['out']],
                    unplaced_cues=[c for c in cues if not(c['in'] and c['out'])],delivery_table=True,normalized_document='' in roles,source_timeline=True,revision=revision,edition=edition,
                    **({'submitted_review': {'job': data['id'], 'revision': revision}} if submitted else {}))
    if kind=='csv':
        buf=io.StringIO()
        csv.writer(buf).writerows(table)
        return Response(buf.getvalue().encode('utf-8-sig'),media_type='text/csv',headers={'Content-Disposition':f'attachment; filename="{filename}"'})
    raise HTTPException(404)


@app.post('/api/batches/{batch}/episodes/{index}/verify')
def verify_episode(batch:str,index:int,body:dict):
    with lock:
        path=batch_file(batch)
        status=batch_status(batch)
        if not 0<=index<len(status['episodes']):raise HTTPException(404,'文稿不存在')
        item=status['episodes'][index]
        if not item['reviewable']:raise HTTPException(409,'请先完成台词定位与核对')
        d=json.loads(path.read_text())
        revision=record(item['id'])['revision']
        if revision!=body.get('revision'):raise HTTPException(409,'文稿已更新，请刷新后确认')
        d.setdefault('verified',{})[item['id']]=revision
        temp=path.with_suffix('.tmp');temp.write_text(json.dumps(d,ensure_ascii=False));temp.replace(path)
    return batch_status(batch)


@app.post('/api/batches/{batch}/export')
def export_batch(batch:str,body:dict,request:Request=None):
    formats=body.get('formats',[])
    if not isinstance(formats,list) or not formats or any(k not in (*text_exports.FORMATS,'json') for k in formats):
        raise HTTPException(422,'请选择 Word、Excel、TXT 或 SRT')
    with lock:
        manifest=json.loads(batch_file(batch).read_text()) if batch_file(batch).is_file() else None
        if not manifest:raise HTTPException(404,'批次不存在')
        expected=body.get('revisions')
        if expected is not None and (not isinstance(expected,dict) or set(expected)!=set(manifest['jobs'])):raise HTTPException(409,'批次已更新，请刷新后导出')
        snapshots=[]
        for key in manifest['jobs']:
            d=record(key) if (STATE/key).is_file() else None
            if not d or manifest.get('verified',{}).get(key)!=d['revision'] or expected is not None and expected.get(key)!=d['revision']:
                raise HTTPException(409,'请先逐份确认此批次的文稿；修改后需要重新确认')
            snapshots.append(d)
    zipped=body.get('zip') is True
    root=ROOT/'导出'
    folder=body.get('folder','')
    if not isinstance(folder,str) or (not zipped and (not folder.strip() or
        any(not part.strip() or part in ('.','..') or re.search(r'[\\:*?"<>|\x00-\x1f]',part) for part in folder.split('/')))):
        raise HTTPException(422,'请输入共享导出目录下的文件夹名称')
    root.mkdir(exist_ok=True)
    destination=root if zipped else root/folder
    if not destination.resolve().is_relative_to(root.resolve()):raise HTTPException(422,'目录超出共享导出范围')
    destination.mkdir(parents=True,exist_ok=True)
    temp=Path(tempfile.mkdtemp(prefix='.export-',dir=destination))
    try:
        for i,(d,ep) in enumerate(zip(snapshots,manifest['config']['episodes']),1):
            stem=re.sub(r'[\\/:*?"<>|\x00-\x1f]','_',Path(ep['script']).stem).strip('. ')[:64] or '文稿'
            edition=body.get('edition','full')
            added=d.get('added_subtitles') or any(r.get('added') for r in d['rows'])
            label=('-含新增字幕' if edition=='full' else '-不含新增字幕') if added else ''
            for kind in dict.fromkeys(formats):
                name=f"{i:03d}-{stem}-v{d['revision']}{label}.{kind}"
                notes=None
                if request and body.get('share_own_work_notes') is True and kind!='srt':
                    notes=cue_notes.WorkNotes(STATE).read(d['id'],request.state.author)
                product=render_export(d,kind,body.get('columns'),edition,private_notes=notes)
                (temp/name).write_bytes(json.dumps(product,ensure_ascii=False).encode() if kind=='json' else product.body)
        if zipped:
            buf=io.BytesIO()
            with ZipFile(buf,'w',compression=8) as archive:
                for f in sorted(temp.iterdir()):archive.write(f,f.name)
            return Response(buf.getvalue(),media_type='application/zip',headers={'Content-Disposition':'attachment; filename="batch.zip"'})
        final=destination/('台词本-'+time.strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:6])
        temp.rename(final)
        return {'folder':'TTD:/04_应用/dialogue-cue-preview/导出/'+str(final.relative_to(root)),
                'count':len(snapshots)*len(set(formats))}
    finally:
        if temp.exists():shutil.rmtree(temp)
