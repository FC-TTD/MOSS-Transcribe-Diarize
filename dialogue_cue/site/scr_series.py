"""An ordered, revision-bound view of SCR video assignments. No media concatenation."""
import re
from fastapi import HTTPException


def roster(plan, choices):
    videos=sorted((v for v in choices if v['kind']=='video'), key=lambda v:v['reel'])
    if not videos or len(videos)>23 or not all(v['available'] for v in videos):
        return []
    if len(videos)!=sum(bool(r.get('video')) for r in plan['reels']):
        return []
    if len(videos)>1:
        first=videos[0]['reel']
        if any(v['reel']!=first+i for i,v in enumerate(videos)):
            return []
        if len({v['reference'] for v in videos})!=len(videos):
            return []
    return videos


def labels(draft,videos):
    rows=draft['rows']
    names={str(r.get('source_reel','')).upper() for r in rows}
    numbered=['R'+str(v['reel']) for v in videos]
    canonical=['R'+str(i+1) for i in range(len(videos))]
    if names==set(numbered):
        return numbered
    if names==set(canonical):
        return canonical
    raise HTTPException(409,'台本和视频卷号不能一一对应，请在素材管理中核对')


def recognize(draft,folder,transcribe,resolve,progress):
    folder.mkdir(parents=True,exist_ok=True)
    speech=[]
    parts=draft['scr_reel_sources']
    for n,part in enumerate(parts,1):
        label=part['label']
        if not re.fullmatch(r'R[0-9]+',label):
            raise ValueError('分卷标识无效')
        def report(message):
            progress('transcribe',f'第 {n}/{len(parts)} 卷 · {message}')
        report('正在读取原声')
        rows=transcribe(resolve(part),part['duration'],folder/label,report)
        for row in rows:
            speech.append({**row,'id':f"{label}-{row['id']}",'reel':label,
                           'start':part['offset']+row['start'],'end':part['offset']+row['end']})
    return speech


def match(draft,indices,originals,speech,references,speakers,align):
    """Map each reel's local line and ASR indices back to the immutable project order."""
    candidates=[]
    for part in draft['scr_reel_sources']:
        label=part['label']
        lines=[n for n,i in enumerate(indices) if str(draft['rows'][i].get('source_reel','')).upper()==label]
        ids=[i for i,s in enumerate(speech) if s.get('reel')==label]
        if not ids or not lines:
            continue
        result=align([originals[i] for i in lines],[speech[i] for i in ids],
                     None if references is None else [references[i] for i in lines],
                     None if speakers is None else [speakers[i] for i in lines])
        for item in result:
            candidates.append({**item,'line':lines[item['line']],'ids':[ids[i] for i in item['ids']]})
    return candidates
