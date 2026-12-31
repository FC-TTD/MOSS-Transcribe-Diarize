"""Trial-only proposals. The working script remains readable throughout analysis."""
import copy
import json
import uuid
from collections import defaultdict
from fastapi import HTTPException

MANUAL=('human_confirmed','timing_edit','words_edited','foreign_review_kept_time','spans','kind')
METADATA=('scr_scenario_explicit','scr_scenario','scr_reference_corrections','scr_relative_source',
          'scr_fixed_script','scr_sheet_zero','subtitle_settings','scr_media_name','scr_shared_ref',
          'scr_media_generation','scr_trial_media','scr_project_source_revision','track_comments',
          'added_subtitles','speech_decisions','heading_names','role_library','scr_director_confirmation','legacy_note_archive','notes_version')


def protected(row):
    return any(row.get(f) for f in MANUAL) or row.get('status') in ('merged','excluded') or row.get('reason') in ('人工确认','台词待定位确认')


def value(row):
    return row.get('subtitle_text',row.get('corrected_text',''))


def stamp(row):
    raw=(row.get('source_values') or {}).get('in','') or ''
    return raw+':00' if len(raw)==8 else raw


def merge_script(old, new):
    """Only migrate unambiguous cells. Refuse destructive or ambiguous edits."""
    if not old.get('rows'):
        return []
    by_id,by_time,by_text=(defaultdict(list) for _ in range(3))
    for i,r in enumerate(old['rows']):
        src=r.get('source_values') or {}
        if r.get('cue_id'):by_id[r['cue_id']].append(i)
        if stamp(r):by_time[stamp(r)].append(i)
        if src.get('text'):by_text[src['text']].append(i)
    used=set()
    changed=[]
    for n,row in enumerate(new['rows']):
        src=row.get('source_values') or {}
        # Generated document row IDs can be index based. A moved line needs corroboration.
        stable=by_id.get(row.get('cue_id')) or []
        if stable and old.get('source_format')!='project':
            stable=[i for i in stable if (stamp(row) and stamp(old['rows'][i])==stamp(row))
                    or (src.get('text') and (old['rows'][i].get('source_values') or {}).get('text')==src['text'])]
        options=stable or by_time.get(stamp(row)) or by_text.get(src.get('text')) or []
        if len(options)>1:
            options=[i for i in options if old['rows'][i].get('role')==row.get('role') and
                     (old['rows'][i].get('source_values') or {}).get('text')==src.get('text')]
        if len(options)!=1 or options[0] in used:
            changed.append(n)
            continue
        i=options[0]
        prior=old['rows'][i]
        used.add(i)
        base=prior.get('source_values') or {}
        if prior.get('spans') or prior.get('status')=='merged':
            raise HTTPException(409,'原稿含人工拆并句，请先核对第 %s 行，当前稿已保留'%(i+1))
        target='subtitle_text' if 'subtitle_text' in row else 'corrected_text'
        text,role=value(row),row.get('role','')
        for name,current,incoming,field in [('text',value(prior),text,target),('role',prior.get('role',''),role,'role')]:
            if not base.get(name) and not protected(prior):continue
            if current==base.get(name) or current==incoming:continue
            if incoming!=base.get(name):
                raise HTTPException(409,'第 %s 行与人工修改冲突，当前稿已保留'%(i+1))
            row[field]=current
        timing_change=(stamp(row)!=stamp(prior) or (src.get('out') or '')!=(base.get('out') or ''))
        if timing_change and (prior.get('timing_edit') or prior.get('human_confirmed')):
            raise HTTPException(409,'第 %s 行已有人工对点，请核对新版时间码'%(i+1))
        diff=timing_change or value(row)!=value(prior) or row.get('role')!=prior.get('role')
        if diff:changed.append(n)
        # Use the new document coordinates, but keep manual annotations and stable references.
        for key,val in prior.items():
            if key in ('line','a','b','order','source_values','role','group','section','source_reel',
                       'corrected_text','subtitle_text','source','source_row'):continue
            if diff and key in ('ids','reason','status','scr_match_automatic'):continue
            if timing_change and key in ('in','out'):continue
            row[key]=copy.deepcopy(val)
        if diff and prior.get('status')!='excluded':
            row.update(status='review',reason='台本有更新，待核对',ids=[])
    for i,row in enumerate(old['rows']):
        if i not in used and (protected(row) or row.get('note') or row.get('ids') or
                              row.get('recording_note') or row.get('scr_notes')):
            raise HTTPException(409,'第 %s 行无法唯一对应新版，原稿和人工修改均已保留'%(i+1))
    for key in METADATA:
        if key in old:new[key]=copy.deepcopy(old[key])
    if old.get('segments') and old.get('media_sha256') and old.get('media_sha256')==new.get('media_sha256'):
        new['segments']=copy.deepcopy(old['segments'])
        new['scr_reuse']=True
        new['scr_changed']=changed
    return changed


def summary(draft):
    token=draft['scr_proposal']
    return dict(token=token['token'],base=token['base'],reason=token['reason'],state=draft.get('scr_analysis'),
                message=draft.get('scr_analysis_message'),name=draft.get('scr_media_name') or '',
                script=(draft.get('scr_document_asset') or {}).get('name',''))


def differences(old,new):
    before={r.get('cue_id') or i:r for i,r in enumerate(old['rows'])}
    def describe(row):
        return ' · '.join(str(v) for v in [row.get('in'),row.get('out'),row.get('role'),value(row),row.get('note'),{'ready':'已对齐','review':'待核对','excluded':'已排除','merged':'已合并'}.get(row.get('status')),row.get('reason')] if v)
    changes=[]
    for n,row in enumerate(new['rows']):
        prev=before.pop(row.get('cue_id') or n,None)
        a,b=describe(prev or {}),describe(row)
        if (prev or {}).get('ids')!=row.get('ids'):
            def ids(item):
                return '、'.join(str(i+1) for i in (item or {}).get('ids') or []) or '未关联'
            if a:a+=' · 原声 '+ids(prev)
            if b:b+=' · 原声 '+ids(row)
        if a!=b:
            changes.append(dict(line=n+1,old=a,new=b))
    changes.extend(dict(line=None,old=describe(r),new='') for r in before.values())
    return changes


def proposal(path):
    return json.loads(path.read_text()) if path.exists() else None


def mark(new,old,reason):
    new.update(scr_proposal=dict(token=uuid.uuid4().hex,base=old['revision'],reason=reason),
               scr_analysis_message='',scr_analysis='queued' if new.get('media') else 'ready')
