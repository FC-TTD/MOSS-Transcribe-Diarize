"""Revision-bound speaker bindings for employee SCR jobs."""
import hashlib
import json
import re
import sqlite3
import subprocess
from contextlib import closing
from functools import lru_cache
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import BoundedSemaphore

from fastapi import HTTPException

import document_timing as dt
from matching import frame
import shared_media

FORMATS = 'mov,matroska,webm,avi,wav,mp3,flac,aac,mpeg,mpegts,ogg,aiff'
SPEAKER = re.compile(r'[A-Za-z0-9_-]{1,32}')
CUE = re.compile(r'[a-f0-9]{32}')
decoders = BoundedSemaphore(2)


def eligible(draft):
    return bool(draft.get('scr_media_only') and draft.get('scr_scenario') in ('video','original')
                and draft.get('media') and draft.get('media_sha256') and draft.get('segments')
                and not draft.get('scr_reel_sources'))


def membership(draft, row):
    ids = row.get('ids') or []
    segments = draft['segments']
    if not ids or any(type(i) is not int or not 0 <= i < len(segments) for i in ids):
        return ''
    values=set()
    for i in ids:
        segment=segments[i]
        label=str(segment.get('speaker') or '')
        if not SPEAKER.fullmatch(label):
            return ''
        # A diarization label is scoped to one MOSS request. Timestamp-prefixed
        # IDs are written by chunk(), and each prefix can start again at S01.
        chunk=re.fullmatch(r'(\d+)-\d+',str(segment.get('id') or ''))
        values.add((chunk[1] if chunk else 'whole',label))
    if len(values)!=1:
        return ''
    part,label=values.pop()
    return f'{part}/{label}'


def protected(row, group):
    return bool(row.get('role_disposition') or row.get('bound_role') or row.get('role_edited')
                or (row.get('human_confirmed') and not row.get('timing_only_confirmed')) or row.get('role_conflict') or row.get('speaker_parts')
                or row.get('kind') or row.get('screen_hint') or row.get('status') in ('excluded','merged')
                or row.get('role') not in (None, '', group.split('/',1)[1]))


def source_version(draft):
    raw = json.dumps([draft['media_sha256'],draft.get('scr_media_generation'),
                      [(segment.get('id'),segment.get('speaker'),segment.get('start'),segment.get('end'))
                       for segment in draft['segments']]],separators=(',',':')).encode()
    return hashlib.sha256(raw).hexdigest()


def token(draft, group, version):
    return ':'.join((draft['id'],version,group))


def interval(draft, row):
    rate,drop,origin=dt.base(draft)
    try:
        first=(frame(row.get('in') or '',rate,drop)-origin)/rate
        last=(frame(row.get('out') or '',rate,drop)-origin)/rate
        if 0<=first<last and last-first<=30 and float(last)<=draft['duration']+1/float(rate):
            return float(first),min(float(last),float(draft['duration']))
    except (ValueError, TypeError, KeyError):
        pass
    return None


def groups(draft):
    if not eligible(draft):
        return {}
    version=source_version(draft)
    result={}
    for row in draft['rows']:
        kind=membership(draft,row)
        if not kind or row.get('kind') or row.get('status') in ('excluded','merged'):
            continue
        key=token(draft,kind,version)
        group=result.setdefault(key,dict(id=key,total=0,retained=0,cues=[]))
        group['total']+=1
        group['retained']+=int(protected(row,kind))
        cue=row.get('cue_id') or ''
        if CUE.fullmatch(cue) and interval(draft,row):
            group['cues'].append(dict(id=cue, start=row['in'],end=row['out'],
                                      text=(row.get('subtitle_text') or '')[:160]))
    return result


class Store:
    def __init__(self,state):
        self.path=state/'scr-speaker-bindings.sqlite3'

    def connect(self):
        conn=sqlite3.connect(self.path, timeout=5)
        conn.execute('''CREATE TABLE IF NOT EXISTS projects
                        (id TEXT PRIMARY KEY, revision INTEGER, bindings TEXT, links TEXT)''')
        conn.execute('''CREATE TABLE IF NOT EXISTS audit
                        (project TEXT, revision INTEGER, actor TEXT, action TEXT, detail TEXT,
                         created TEXT DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(project,revision))''')
        conn.execute('''CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, project TEXT NOT NULL)''')
        return conn

    def read(self,conn,project):
        row=conn.execute('SELECT revision,bindings,links FROM projects WHERE id=?',(project,)).fetchone()
        return (row[0],json.loads(row[1]),json.loads(row[2])) if row else (0,{},[])

    def project(self,project):
        if not self.path.is_file():
            return 0,{},[]
        with closing(self.connect()) as conn:
            return self.read(conn,project)

    def bindings(self,job):
        if not self.path.is_file():
            return {}
        with closing(self.connect()) as conn:
            project=conn.execute('SELECT project FROM jobs WHERE id=?',(job,)).fetchone()
            if not project:
                return {}
            return self.read(conn,project[0])[1]

    def mutate(self,project,actor,revision,visible,change):
        with closing(self.connect()) as conn, conn:
            conn.execute('BEGIN IMMEDIATE')
            current,names,links=self.read(conn,project)
            if type(revision) is not int or revision!=current:
                raise HTTPException(409,'分组设置已变化，请刷新后核对')
            if not isinstance(change.get('from'),str) or change['from'] not in visible:
                raise HTTPException(404,'找不到当前分组')
            left=change['from']
            affected=component(left,links)
            name=names.get(left,'')
            if change.get('action')=='name':
                raw=change.get('name')
                if not isinstance(raw,str) or not raw.strip() or len(raw.strip())>64 or not raw.strip().isprintable():
                    raise HTTPException(422,'请填写有效角色姓名')
                name=raw.strip()
            elif change.get('action')=='link':
                right=change.get('to')
                if not isinstance(right,str) or right not in visible or left.split(':')[0]==right.split(':')[0]:
                    raise HTTPException(422,'请选择同项目内另一个任务的分组')
                if not name or right in affected:
                    raise HTTPException(409,'请先确认来源组姓名，再选择待关联目标')
                other=component(right,links)
                if any(names.get(item) not in (None,name) for item in other):
                    raise HTTPException(409,'目标声组已有不同姓名，请先核对')
                affected |= other
                links.append([left,right])
            else:
                raise HTTPException(422,'未知的角色操作')
            if not affected.issubset(visible) or any(not visible[key]['editable'] for key in affected):
                raise HTTPException(403,'需要所有受影响任务的编辑权限')
            for key in affected:
                names[key]=name
                job=key.split(':',1)[0]
                previous=conn.execute('SELECT project FROM jobs WHERE id=?',(job,)).fetchone()
                if previous and previous[0]!=project:
                    raise HTTPException(409,'该任务已归入另一个项目，请先核对归属')
                conn.execute('INSERT OR IGNORE INTO jobs VALUES(?,?)',(job,project))
            conn.execute('INSERT OR REPLACE INTO projects VALUES(?,?,?,?)',
                         (project,current+1,json.dumps(names,ensure_ascii=False),json.dumps(links)))
            conn.execute('INSERT INTO audit(project,revision,actor,action,detail) VALUES(?,?,?,?,?)',
                         (project,current+1,actor,change['action'],
                          json.dumps(dict(groups=sorted(affected),name=name,evidence=change.get('checked')),ensure_ascii=False)))
            return current+1


def component(group,links):
    result={group}
    queue=[group]
    for key in queue:
        for left,right in links:
            if key in (left,right):
                other=right if key==left else left
                if other not in result:
                    result.add(other)
                    queue.append(other)
    return result


def projected(draft, rows, state):
    if draft.get('scr_speaker_frozen') or not eligible(draft):
        return rows
    names=Store(state).bindings(draft['id'])
    if not names:
        return rows
    version=source_version(draft)
    result=[]
    for row in rows:
        label=membership(draft,row)
        name=names.get(token(draft,label,version))
        result.append(dict(row,role=name,role_from_group=True) if label and name and not protected(row,label) else row)
    return result


@lru_cache(maxsize=256)
def stream_type(path, size, mtime):
    args=['ffprobe','-protocol_whitelist','file','-format_whitelist',FORMATS,'-v','error',
          '-show_entries','stream=codec_type:stream_disposition=attached_pic','-of','json',str(path)]
    data=json.loads(subprocess.run(args,timeout=12,check=True,capture_output=True).stdout)['streams']
    if not any(stream['codec_type']=='audio' for stream in data):
        raise ValueError('素材没有原声音轨')
    return 'video' if any(stream['codec_type']=='video' and not stream.get('disposition',{}).get('attached_pic')
                          for stream in data) else 'audio'


def media(root,draft):
    source=shared_media.draft_path(root,draft)
    stat=source.stat()
    return source,stat,stream_type(source,stat.st_size,stat.st_mtime_ns)


def evidence(root,draft,row,mode,folder,render):
    span=interval(draft,row)
    if span is None:
        raise HTTPException(422,'本句没有可回听的时码')
    try:
        source,stat,kind=media(root,draft)
        if mode not in ('audio','video') or mode=='video' and kind!='video':
            raise HTTPException(404,'此素材只有音频轨')
        key=hashlib.sha256(repr(('r1',draft['media_sha256'],stat.st_size,stat.st_mtime_ns,span,mode)).encode()).hexdigest()
        output=folder/(key+('.mp4' if mode=='video' else '.m4a'))
        if not render:
            return output if output.is_file() else None
        if output.is_file():
            return output
        with decoders:
            folder.mkdir(exist_ok=True,parents=True)
            if output.is_file():
                return output
            with NamedTemporaryFile(dir=folder,prefix='.speaker-',delete=False) as file:
                temp=Path(file.name)
            try:
                cmd=['ffmpeg','-nostdin','-v','error','-y','-protocol_whitelist','file','-format_whitelist',FORMATS,
                     '-ss',f'{span[0]:.6f}','-i',str(source),'-t',f'{span[1]-span[0]:.6f}',
                     '-map','0:a:0','-c:a','aac','-b:a','96k']
                if mode=='video':
                    cmd+=['-map','0:V:0','-vf','scale=min(640\\,iw):-2','-c:v','libx264','-threads','2',
                          '-preset','fast','-crf','24','-pix_fmt','yuv420p']
                else:
                    cmd+=['-vn']
                subprocess.run(cmd+['-movflags','+faststart','-f','mp4',str(temp)],timeout=25,check=True,capture_output=True)
                actual=source.stat()
                if (actual.st_size,actual.st_mtime_ns)!=(stat.st_size,stat.st_mtime_ns):
                    raise HTTPException(409,'原素材已变化，请重新核对')
                if not temp.stat().st_size:
                    raise ValueError('未生成可播放片段')
                temp.replace(output)
            finally:
                temp.unlink(missing_ok=True)
        return output
    except (ValueError,OSError,subprocess.SubprocessError) as error:
        raise HTTPException(503,'无法读取原声片段，请稍后重试') from error
