import copy
from array import array
from functools import lru_cache
import csv
from pydantic import BaseModel, Field
import fcntl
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
from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher
from fractions import Fraction
from pathlib import Path
from threading import RLock, BoundedSemaphore
from zipfile import ZipFile
from xml.etree import ElementTree as ET

import httpx
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from urllib.parse import urlsplit
from fastapi.responses import FileResponse, Response

import chapters
import cue_notes
import cue_access
import delivery as delivery_fields
import media_workspace as mw
import document_timing as dt
from document_input import read_document
import speech_additions
import script_sheet
import text_exports
from matching import RATES, align, ask, clock, frame
from script_context import analyse

ROOT = Path(os.environ.get('CUE_DATA','/data'))
STATE = Path(os.environ.get('CUE_STATE','/state'))
MOSS = 'http://moss-asr/api/jobs'
app = FastAPI(docs_url=None,redoc_url=None)
pool = ThreadPoolExecutor(max_workers=2)
lock = RLock()


@app.middleware('http')
async def protect_browser_requests(request: Request, call_next):
    origin = request.headers.get('origin')
    if request.method in ('POST','PATCH','PUT') and origin and urlsplit(origin).netloc != request.headers.get('host'):
        return Response('请求来源不匹配', status_code=403)
    response = await call_next(request)
    response.headers['Referrer-Policy'] = 'no-referrer'
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['Cache-Control'] = 'no-store'
    return response


app.middleware('http')(cue_access.identify_request)


ROLE_TYPES = ('Role', 'Other', 'Walla')
LEGACY_ROLE_TYPES = {'角色': 'Role', 'NPC': 'Other', '群杂': 'Walla'}


def role_type(value):
    if not isinstance(value, str):
        return None
    return LEGACY_ROLE_TYPES.get(value, value)


def record(key):
    if not re.fullmatch('[0-9a-f]{32}',key) or not (STATE/key).is_file():
        raise HTTPException(404,'找不到任务')
    data=json.loads((STATE/key).read_text())
    if 'role_library' in data:
        data['role_library'] = {name: role_type(kind) for name, kind in data['role_library'].items()}
    cue_notes.migrate(data)
    if data.get('kind')!='document':
        mw.assign_review_lanes(data.get('rows',[]))

    return data


def save(d):
    if d.get('notes_version'):
        cue_notes.migrate(d)
    path = STATE/d['id']
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(d,ensure_ascii=False))
    temp.replace(path)


def probe(path, override, origin):
    p = subprocess.run(['ffprobe','-protocol_whitelist','file','-format_whitelist','mov,matroska,webm,avi,wav,mp3,flac,aac,mpeg,mpegts,ogg','-v','error','-show_streams','-show_format','-of','json',str(path)],
                       capture_output=True,timeout=60,check=True)
    meta=json.loads(p.stdout)
    streams=meta['streams']
    if not any(s['codec_type']=='audio' for s in streams):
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


def match_once(key,instructions,data):
    """Resume completed Luna batches without repeating a metered request."""
    directory=STATE/(key+'.luna')
    directory.mkdir(mode=0o700,exist_ok=True)
    path=directory/(str(min(data['script']))+'.json')
    fingerprint=hashlib.sha256(json.dumps([instructions,data],ensure_ascii=False,
                                          sort_keys=True).encode()).hexdigest()
    try:
        marker=path.open('x')
    except FileExistsError:
        cached=json.loads(path.read_text())
        if cached.get('signature')!=fingerprint or 'answer' not in cached:
            raise ValueError('上次匹配请求尚待核实，已暂停以避免重复计费')
        return cached['answer']
    with marker:
        json.dump({'signature':fingerprint},marker)
    answer=ask(instructions,data)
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
            source = ROOT/path.name/prior['media']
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


def transcribe(key, d):
    media = ROOT/key/d['media']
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
                    d.update(segments=hit['segments'],moss_id=hit['moss_id'],asr_source='cache')
                    return
            except (ValueError, KeyError, TypeError):
                pass
        prior = historical_transcript(key, digest, media.stat().st_size)
        if prior is not None:
            temp=entry.with_suffix('.tmp')
            temp.write_text(json.dumps(prior,ensure_ascii=False))
            temp.replace(entry)
            d.update(segments=prior['segments'],moss_id=prior['moss_id'],asr_source='prior_job')
            return
        with httpx.Client(timeout=300) as c:
            if 'moss_id' not in d:
                d['status']='MOSS 转写中'
                save(d)
                with (ROOT/key/d['media']).open('rb') as f:
                    r=c.post(MOSS,files={'file':(d['media'],f)})
                r.raise_for_status()
                d['moss_id']=r.json()['id']
                save(d)
            url=MOSS+'/'+d['moss_id']
            for _ in range(7200):
                r=c.get(url)
                r.raise_for_status()
                state=r.json()['status']
                if state in ('done','waiting_review'):
                    break
                if state in ('failed','cancelled'):
                    raise ValueError('MOSS 转写失败')
                time.sleep(2)
            else:
                raise ValueError('等待 MOSS 超时')
            r=c.get(url+'/segments')
            r.raise_for_status()
            segments=r.json()['segments']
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
        start_chapters(d)


def start_chapters(d):
    return chapters.start(STATE/(d['id']+'.chapters'), ROOT/d['id']/d['media'], d)


@app.on_event('startup')
def resume():
    for path in STATE.glob('*.chapters'):
        result=chapters.read(path)
        if result['status']=='running':
            result.update(status='failed',error='总结已中断，可从未完成段落继续。')
            chapters.write(path,result)
    for p in STATE.glob('*'):
        if re.fullmatch('[a-f0-9]{32}',p.name):
            d=record(p.name)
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


@app.get('/cue-tools.js')
def cue_tools():
    return FileResponse(Path(__file__).with_name('cue-tools.js'),media_type='application/javascript')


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
    export = submitted_export(job, revision, 'json')
    script = {field: export[field] for field in ('frame_rate', 'characters', 'delivery_table', 'normalized_document', 'source_timeline')}
    script.update(synthetic=True, cues=[], review_edition={'job': job, 'revision': revision})
    for cue in export['cues'] + export['unplaced_cues']:
        fields = {key: value for key, value in cue.items() if key in
                  ('character', 'text', 'reel', 'in', 'out', 'recording_note', 'source_row', 'section') and value is not None}
        fields['id'] = cue['cue_id']
        if 'in' not in fields or 'out' not in fields:
            fields.update(timing_unresolved=True, reel='待核对', source_timecode='')
            fields['in'] = '00:00:00:00'
            fields.pop('out', None)
        script['cues'].append(fields)
    return workbench_preview_call('submit', dict(token=token, script=script))


@app.get('/')
def home():
    return FileResponse(Path(__file__).with_name('index.html'))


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


def create_document(key,script,rate,origin,timing,pace):
    try:
        if timing not in ('auto','tap'):raise ValueError('请选择排时方式')
        lines=read_document(script.filename or '',script.file.read(32_000_001))
        d=dict(id=key,kind='document',title=Path(script.filename or '台词本').stem,revision=1,status='待校对',
               lines=lines,source_format=Path(script.filename or '').suffix.lower()[1:],segments=[],rate=rate or '25',origin=origin or '00:00:00:00',timing=timing,pace=pace,open_frame=None)
        dt.initialize(d)
        save(d)
    except Exception as exc:
        raise HTTPException(422,str(exc) if isinstance(exc,ValueError) else '无法读取文档，请检查格式、加密或扫描内容')
    return {'id':key}


@app.get('/document')
def document_page():
    return FileResponse(Path(__file__).with_name('document.html'))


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


DOC_EDIT_FIELDS=('rows','other_rows','groups','intervals','duration','timing','pace','open_frame')
DOC_EDIT_NAMES={'add':'添加字幕','range':'区段调整','line':'本行编辑','split':'拆句','merge':'合并','move':'调序',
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


@app.put('/api/jobs/{key}/document')
def save_document(key:str,body:dict,request:Request=None):
    with lock:
        job=record(key)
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
                job['last_document_action']=token;job['revision']+=1;save(job)
                return result()
            job.pop('redo_stack',None)
            if media and action in ('merge_selected','split','merge'):
                affected=body.get('rows',[]) if action=='merge_selected' else ([idx-1,idx] if action=='merge' and type(idx)==int else [idx])
                if isinstance(affected,list) and any(type(i)==int and 0<=i<len(d['rows']) and d['rows'][i].get('screen_hint') for i in affected):
                    raise ValueError('独立上屏提示请单独编辑')
            if media and action=='merge_selected':
                merge_track_selection(job,d,body.get('rows'))
                job['last_document_action']=token;job['revision']+=1;save(job)
                return result()
            if media and action=='insert_speech':
                accept_speech_insertion(job,d,body)
                job['last_document_action']=token;job['revision']+=1;save(job)
                return result()
            initial=copy.deepcopy(d) if media else None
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
                mw.apply(job,d,initial,action,body,dialogue_text,split_media_row,DOC_EDIT_NAMES.get(action,'手拍拍点'))
            else:remember_document_edit(d,before,action)
            job['last_document_action']=token
            job['revision']+=1;save(job)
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


@app.get('/api/jobs/{key}')
def get(key:str):
    return review_view(record(key))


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
        for r,a,b in zip(parts,(start,mid),(mid,end)):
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
    rows=d.get('rows',[])
    known,heads,_,_=structure or analyse(d.get('lines',[]),{r['role'] for r in rows if r.get('role') and r.get('ids')})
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


def review_view(d):
    if d.get('kind')=='document':
        rows,others=dt.with_labels(d)
        return {**{k:v for k,v in d.items() if k not in ('structure_undo','document_undo','legacy_note_archive','redo_stack')},'rows':rows,'other_rows':others,'actor_colors':actor_colors(rows),
                **document_undo_state(d)}
    public={k:v for k,v in d.items() if k not in ('undo_stack','legacy_note_archive','redo_stack')}
    rows=d.get('rows',[])
    structure=analyse(d.get('lines',[]),{r['role'] for r in rows if r.get('role') and r.get('ids')})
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
    for i,r in enumerate(rows):
        copy=dict(r)
        recovered=historical_split_role(d,r) if not r.get('speaker_parts') else None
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
        display_rows.append(copy)
    section=''
    note=''
    by_line={}
    for idx,r in enumerate(display_rows):by_line.setdefault(r['line'],[]).append((idx,r))
    for i,raw in enumerate(d['lines']):
        if dt.SCENE.search(raw) or dt.SECTION.fullmatch(raw.strip()):section,note=raw.strip(),''
        for idx,r in sorted(by_line.get(i,[]),key=lambda pair:pair[1]['a']):
            if r.get('kind')=='note':
                note=dialogue_text(d,r)
            elif r['status'] in ('ready','review'):
                r['section']=section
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
    public['rows']=display_rows
    context=speech_additions.contexts(d,structure)
    public['speech_context']=context
    public['added_subtitles']=speech_additions.decorate(d,context)
    public['actor_colors']=actor_colors(display_rows+[{'role':name} for name in [*roles.values(),*(ctx['role'] for ctx in structure[1].values())]])
    public.update(role_headings={i:ctx['role'] for i,ctx in structure[1].items() if i not in structure[3]},role_hints=roles,delivery_hints=delivery,metadata_lines=sorted(structure[3]),
                  undo_depth=len(d.get('undo_stack',[])),redo_depth=len(d.get('redo_stack',[])))
    return public


@app.get('/api/jobs/{key}/chapters')
def chapter_list(key:str):
    record(key)
    return chapters.read(STATE/(key+'.chapters'))


@app.post('/api/jobs/{key}/chapters',status_code=202)
def generate_chapters(key:str):
    job=record(key)
    if job.get('kind')=='document':raise HTTPException(409,'纯文档没有音频总结')
    if job['status']!='待校对':
        raise HTTPException(409,'请等待对白处理完成')
    return start_chapters(job)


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
    if 'media' not in job or chunk < 0 or chunk * WAVE_SECONDS >= job['duration']:
        raise HTTPException(404, '这个区段没有音轨')
    try:
        peaks = wave_peaks(ROOT / key / job['media'], chunk)
    except (OSError, subprocess.SubprocessError) as exc:
        raise HTTPException(503, '无法读取音轨波形') from exc
    return Response(peaks, media_type='application/octet-stream')


@app.get('/api/jobs/{key}/media')
def media_file(key:str):
    d=record(key)
    if 'media' not in d:raise HTTPException(404,'纯文档没有媒体轨')
    return FileResponse(ROOT/key/d['media'])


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


def classify_manuscript(d, body):
    rows = d['rows']
    dialogue = body['action'] in ('book_dialogue','book_candidate')
    idx = body.get('row')
    if idx is not None:
        if type(idx) is not int or not 0 <= idx < len(rows) or rows[idx]['status'] == 'merged':
            raise ValueError('所选台词已变化')
    else:
        spans = manuscript_ranges(d, body)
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
    row = rows[idx]
    if body['action']=='book_candidate':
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
        row.pop('kind',None)
        row.update(review_lane=0,status='review',reason='台词待定位确认',human_confirmed=False,subtitle_group='对白',
                   ids=[i for i,v in enumerate(d['segments']) if v['start']*rate<end and v['end']*rate>start],
                   **{'in':clock(origin+start,rate,drop),'out':clock(origin+end,rate,drop)})
    elif dialogue:
        row.pop('kind', None)
        row.pop('subtitle_group', None)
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
    if not any(r['status'] in ('ready','review') or r.get('kind')=='non_dialogue' for r in d['rows']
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
        target = classify_manuscript(d, body)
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


@app.patch('/api/jobs/{key}')
def edit(key:str,body:dict):
    with lock:
        d=record(key)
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
            save(d)
            return review_view(d)
        d.pop('redo_stack',None)
        if d.get('subtitle_settings',{}).get('open_frame') is not None:raise HTTPException(409,'请先结束手拍入点')
        try:
            if body.get('action') in ('screen_hint','book_remove','book_margin_note','book_add','book_delete','book_merge','book_dialogue','book_candidate','book_non_dialogue'):
                target = manuscript_edit(d,body)
                d['revision']+=1
                save(d)
                return {**review_view(d), 'classified_row':target}
            if body.get('action')=='resolve_speech':
                resolve_speech(d,body)
                d['revision']+=1
                save(d)
                return review_view(d)
            if body.get('action')=='adopt_selection':
                indices=body.get('rows')
                if not isinstance(indices,list) or not indices or any(type(i)!=int or not 0<=i<len(d['rows']) for i in indices) or len(set(indices))!=len(indices):
                    raise ValueError('请选择有效的候选行')
                before=[]
                for i in indices:
                    r=d['rows'][i]
                    if r['status']!='review' or r.get('human_confirmed'):
                        raise ValueError('所选候选状态已变化，请刷新')
                    before.append(dict(index=i,before=dict(r)))
                    adopt_row(d,i,{'action':'accept_match'})
                history.append(dict(**before[0],others=before[1:],label='批量采用时段'))
                d['revision']+=1
                save(d)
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
                save(d)
                return review_view(d)
            idx=body['row']
            if type(idx)!=int or not 0<=idx<len(d['rows']):
                raise ValueError('无效行号')
            row=d['rows'][idx]
            change=dict(index=idx,before=dict(row))
            action=body.get('action')
            if row['status']=='merged':
                raise ValueError('请编辑合并后的剧本行')
            if action=='bind_role':
                name=body.get('name')
                kind=role_type(body.get('role_type'))
                if not isinstance(name,str) or not name.strip() or len(name)>200 or kind not in ROLE_TYPES or row['status']=='excluded':
                    raise ValueError('请选择台词并填写角色名称和类型')
                name=name.strip()
                change['role_library']=dict(d.get('role_library',{}))
                d.setdefault('role_library',{})[name]=kind
                row.pop('speaker_parts',None)
                row.update(role=name,bound_role=True,role_conflict=False)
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
                row.update(role=role,role_conflict=not bool(role),subtitle_text=text.strip(),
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
            save(d)
        except (KeyError,TypeError,ValueError,AttributeError) as e:
            raise HTTPException(422,str(e))
        return review_view(d)


@app.post('/api/jobs/{key}/submissions')
def submit_edition(key:str,body:dict):
    with lock:
        d=record(key)
        rev=d['revision']
        if body.get('revision')!=rev:
            raise HTTPException(409,'内容已有修改，请刷新后重新提交')
        if d.get('open_frame') is not None or d.get('subtitle_settings',{}).get('open_frame') is not None:
            raise HTTPException(409,'请先完成本句手拍')
        render_export(d,'json')
        path=STATE/(key+'.submitted.'+str(rev))
        if not path.exists():
            tmp=path.with_suffix('.'+str(rev)+'.tmp')
            snapshot={k:v for k,v in d.items() if k not in ('undo_stack','document_undo','structure_undo','legacy_note_archive','redo_stack')}
            snapshot['delivery_layout_version']=2
            tmp.write_text(json.dumps(snapshot,ensure_ascii=False))
            tmp.replace(path)
        d['submitted_revision']=rev
        save(d)
        return {'revision':rev}


@app.get('/api/jobs/{key}/submissions/{revision}/{kind}')
def submitted_export(key:str,revision:int,kind:str):
    record(key)
    path=STATE/(key+'.submitted.'+str(revision))
    if not path.is_file():
        raise HTTPException(404,'找不到该审校版')
    data=json.loads(path.read_text())
    if kind=='print':return print_script(data,True)
    return render_export(data,kind,submitted=True)


def print_script(data,submitted):
    if data.get('notes_version'):return render_export(data,'print',submitted=submitted)
    view=export_view(data)
    if view.get('status')!='待校对':raise HTTPException(409,'台本尚未就绪')
    view['submitted_revision']=data.get('submitted_revision')
    def words(row):
        return dt.text_of(view,row) if view.get('kind')=='media' else dialogue_text(view,row)
    page=script_sheet.print_page(view,words,submitted)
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
    return render_export(data,kind,body.get('columns'),body.get('edition','full'),submitted,notes)


@app.get('/api/jobs/{key}/export/{kind}')
def export(key:str,kind:str,columns:str|None=None,edition:str='full',revision:int|None=None):
    try:layout=json.loads(columns) if columns else None
    except ValueError:raise HTTPException(422,'导出列配置无效')
    data=record(key)
    if revision is not None and revision!=data['revision']:
        raise HTTPException(409,'校对版本已更新，请刷新后导出对应版本')
    return render_export(data,kind,layout,edition)


def export_view(data):
    if not data.get('media'):return review_view(data)
    view=editor_view(data)
    for r,pair in zip(view['rows'],view['intervals']):
        if r['status']=='excluded':r['status']='ready' if pair else 'review'
    return view


def render_export(data,kind,layout=None,edition='full',submitted=False,private_notes=None):
    if edition not in ('full','source'):raise HTTPException(422,'请选择有效的台本版本')
    d=export_view(data)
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
    legacy=submitted and not data.get('notes_version')
    old_layout=submitted and not data.get('delivery_layout_version')
    if old_layout and layout is None:layout=[['time'],['role'],['text'],['note']]
    try:columns=(text_exports.legacy_columns if legacy else text_exports.columns)(layout,kind)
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
        text=dt.text_of(d,r) if d.get('kind')=='media' else dialogue_text(d,r)
        char=roles.setdefault(r.get('role') or '未分角色','r'+str(len(roles)+1))
        cues.append(dict(id=f'c{i+1}',reel='台本',character=char,text=text,source_row=None if r.get('added') else r['line']+1,**{'in':r.get('in'),'out':r.get('out')}))
        if r.get('added'):
            authors=r.get('added_by') or []
            source_note='【新增字幕｜添加者 '+('、'.join(authors) or '未记录')+'】'
            cues[-1].update(added=True,added_by=authors,source_note=source_note)
        if r.get('delivery'):
            cues[-1]['delivery']=r['delivery']
        recording_note=r.get('note','') if legacy else cue_notes.plain_hint(r.get('note'))
        if legacy:recording_note=' '.join(filter(None,(recording_note,cues[-1].get('source_note',''))))
        if r.get('cue_id'):cues[-1]['cue_id']=r['cue_id']
        if recording_note:cues[-1]['recording_note']=recording_note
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
            hint=cue_notes.screen_information(r,d['lines'])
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
        page=script_sheet.print_page(d,None,submitted,table,styled_cells)
        return Response(page,media_type='text/html',headers={'Cache-Control':'no-store'})
    if kind in text_exports.FORMATS:
        return Response(text_exports.content(kind,table,cues,d,annotations,submitted,styled_cells),media_type=text_exports.FORMATS[kind],
                        headers={'Content-Disposition':f'attachment; filename="{filename}"','X-Cue-Revision':str(revision)})
    if kind=='json':
        subtitle_only=d.get('kind')=='document' and not any(r.get('role') for r in d['rows'])
        characters=[dict(id=role_id,name=name) for name,role_id in roles.items()]
        if subtitle_only:
            for character in characters:character['is_subtitle']=True
        return dict(frame_rate=dict(numerator=rate.numerator,denominator=rate.denominator,nominal=round(rate),drop_frame=';' in d['origin']),
                    characters=characters,cues=[c for c in cues if c['in'] and c['out']],
                    unplaced_cues=[c for c in cues if not(c['in'] and c['out'])],delivery_table=True,normalized_document=bool(subtitle_only),source_timeline=True,revision=revision,edition=edition)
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
