"""Present matched media rows to the same editor as an imported document."""
import cue_notes
import copy
import math
import re

import document_timing as dt
from matching import frame


def pending_candidate(row):
    return row['status']=='review' and not row.get('human_confirmed') and row.get('reason')!='人工确认'


def history_start(rows):
    return min((row['in'] for row in rows if row.get('in')), default=None)


def assign_review_lanes(rows):
    """Place isolated dialogue on the primary lane. Stationary cues get first choice."""
    timed=[r for r in rows if r.get('in') and r.get('out') and r.get('status') in ('ready','review')]
    primary=[]
    for row in sorted(timed,key=lambda r:(r.get('timing_edit',0),r.get('subtitle_group')=='对白',r['in'],r['line'],r['a'])):
        shared=pending_candidate(row) or any(a<row['out'] and row['in']<b for a,b in primary)
        row['review_lane']=int(shared)
        if not shared:primary.append((row['in'],row['out']))


def workspace(job, view, text_of, source_review=False):
    rate, drop, origin = dt.base(job)
    catalog = []
    metadata=set(view.get('metadata_lines',[]))
    for index, raw in enumerate(view['rows']):
        kind = raw.get('kind')
        if raw['status'] == 'merged' or (raw['status'] == 'excluded' and kind not in ('note', 'screen_caption')):
            continue
        role = '' if raw.get('role_disposition') else (raw.get('role') or view['role_hints'].get(index, ''))
        if kind == 'screen_caption':
            group = '画面字幕'
        elif kind == 'note':
            group = '备注'
        elif raw.get('subtitle_group'):
            group=raw['subtitle_group']
        elif raw['line'] in metadata and not role and not raw.get('in'):
            line=job['lines'][raw['line']].strip()
            group='标题／段标' if dt.SECTION.fullmatch(line) or re.match(r'^第[零〇一二三四五六七八九十百0-9]+[集章幕]',line) or line.endswith('剧本') else '备注'
        elif view['delivery_hints'].get(index) or dt.VOICE.search(role):
            group = '旁白／心声'
        else:
            group = '对白' if role or raw.get('role_disposition') == 'unnamed' else '正文'
        row = dict(raw, source=index, group=group, role=role)
        if raw.get('spans') or 'subtitle_text' in raw:
            row['corrected_text'] = raw.get('subtitle_text', text_of(job, raw))
        if 'review_text' in raw:row['corrected_text']=raw['review_text']
        if raw.get('in') and raw.get('out'):
            row['held_interval'] = [frame(raw[k], rate, drop)-origin for k in ('in','out')]
        catalog.append(row)
    # Use original document order until the user explicitly reorders or splits a row.
    catalog.sort(key=lambda r:(r['line'],r['a'],r['source']))
    for index,row in enumerate(catalog):
        row['order'] = row.get('subtitle_order', index)
    catalog.extend(dict(r) for r in view.get('added_subtitles',job.get('added_subtitles',[])))
    catalog.sort(key=lambda r:r['order'])
    for index,row in enumerate(catalog):
        row['order']=index
    prefs=job.get('subtitle_settings',{})
    groups=prefs.get('groups', [g for g in dt.GROUPS if g not in ('备注','画面字幕','标题／段标') and any(r['group']==g for r in catalog)])
    if job.get('added_subtitles') and prefs.get('include_added',True) and '新增字幕' not in groups:groups=[*groups,'新增字幕']
    def included(r):
        if r['status']=='excluded' and r.get('role_disposition')=='non_role':return False
        return r['status'] in ('ready','review') if source_review else r['group'] in groups
    rows=[r for r in catalog if included(r)]
    history=job.get('undo_stack',[])
    return dict(id=job['id'],kind='media',title=job.get('title') or '字幕编辑',revision=job['revision'],media=job['media'],
                duration=job['duration'],status=job['status'],segments=job['segments'],lines=job['lines'],
                rate=job['rate'],origin=job['origin'],rows=rows,other_rows=[r for r in catalog if not included(r)],
                intervals=[r.get('held_interval') for r in rows],timing=prefs.get('timing','auto'),pace=prefs.get('pace',220),
                groups=groups,open_frame=prefs.get('open_frame'),split_version=2,undo_depth=len(history),
                track_comments=view.get('track_comments',job.get('track_comments',[])),
                undo_label=history[-1].get('label','原文核对') if history else '',can_undo_structure=bool(history))


def select_groups(d, groups):
    if not isinstance(groups,list) or not groups or any(g not in dt.GROUPS for g in groups):
        raise ValueError('请选择有效的字幕内容')
    catalog=sorted(d['rows']+d['other_rows'],key=lambda r:r['order'])
    def included(row):
        return row['group'] in groups and not (row['status']=='excluded' and row.get('role_disposition')=='non_role')
    rows=[r for r in catalog if included(r)]
    if not rows:raise ValueError('所选内容没有可上字幕的句子')
    d.update(groups=groups,rows=rows,other_rows=[r for r in catalog if not included(r)],
             intervals=[r.get('held_interval') for r in rows])


def apply(job, work, initial, action, body, text_of, split_source, label):
    raw=job['rows']
    old=copy.deepcopy(raw)
    previous_settings=job.get('subtitle_settings')
    original=initial['rows']
    rows=work['rows']
    rate,drop,origin=dt.base(job)
    limit=math.ceil(job['duration']*rate)
    if any(p and p[1]>limit for p in work['intervals']) or (work['open_frame'] is not None and work['open_frame']>=limit):
        raise ValueError('时间码超出素材时长，请调整区段或字速')
    idx=body.get('row')
    if action=='track_delete' and not original[idx].get('added'):
        removed=raw[original[idx]['source']]
        removed.update(status='excluded',reason='从交付字幕删除',human_confirmed=False)
        removed.pop('kind',None)
    if action=='split' and not rows[idx].get('added'):
        left,right=rows[idx:idx+2]
        source=left['source']
        status=raw[source]['status']
        if status=='excluded':raw[source]['status']='review'
        split_source(job,source,body['cursor'],body.get('note_side'))
        if status=='excluded':raw[source]['status']=raw[-1]['status']='excluded'
        right['source']=len(raw)-1
        for part in (left,right):
            raw[part['source']].update(subtitle_text=dt.text_of(work,part),role=part['role'])
    if action=='merge' and not original[idx].get('added'):
        first,second=[r['source'] for r in original[idx-1:idx+1]]
        def spans(r):
            return r.get('spans') or [{k:r[k] for k in ('line','a','b')}]
        raw[first]['spans']=spans(raw[first])+spans(raw[second])
        raw[first]['subtitle_text']=dt.text_of(work,rows[idx-1])
        if raw[first].get('cue_id') and raw[second].get('cue_id'):
            cue_notes.merge_owners(raw[first],(raw[first],raw[second]))
        if raw[second].get('note_anchors'):
            raw[first]['note_anchors']=[*raw[first].get('note_anchors',[]),*raw[second]['note_anchors']]
        raw[first]['note']='；'.join(dict.fromkeys(n for r in (raw[first],raw[second]) for n in r.get('note','').split('；') if n))
        if pending_candidate(raw[second]):
            raw[first].update(status='review',human_confirmed=False,reason=raw[second].get('reason','待确认'))
        raw[second].update(status='merged',merged_into=first)
    previous={r['source']:(r,p) for r,p in zip(original,initial['intervals']) if not r.get('added')}
    for i,(entry,pair) in enumerate(zip(rows,work['intervals'])):
        if entry.get('added'):continue
        source=entry['source']
        row=raw[source]
        prior,was=previous.get(source,(entry,entry.get('held_interval')))
        if pair!=was or action=='split' and i in (idx,idx+1) or action=='merge' and i==idx-1:
            if pair:
                row.update({k:entry[k] for k in ('in','out')})
                row['ids']=[j for j,s in enumerate(job['segments']) if s['start']*float(rate)<pair[1] and s['end']*float(rate)>pair[0]]
            else:
                row.pop('in',None);row.pop('out',None);row['ids']=[]
            if entry['group'] in ('备注','标题／段标') and not row.get('kind'):row['subtitle_group']=entry['group']
            if action not in ('range','split','merge') and not (action=='line' and was and pair) and row['status']!='excluded':
                row.update(status='ready' if pair else 'review',human_confirmed=bool(pair))
        if action=='line' and i==idx:
            if entry.get('note','')!=prior.get('note',''):row['literal_note']=True
            row.update(role=entry['role'],note=entry.get('note',''),note_edited=True)
            if entry['role']:
                row.pop('role_disposition',None)
            if entry['role']!=prior['role']:
                row.pop('speaker_parts',None)
                row.update(bound_role=True,role_conflict=not bool(entry['role']))
            if dt.text_of(work,entry)!=dt.text_of(initial,prior):
                row.update(subtitle_text=dt.text_of(work,entry),words_edited=True)
    reorder = action in ('add','split','merge','move')
    if reorder:
        for entry in rows+work['other_rows']:
            if not entry.get('added'):raw[entry['source']]['subtitle_order']=entry['order']
    if action=='range' and work['intervals'][idx]!=initial['intervals'][idx]:
        moved=rows[idx] if rows[idx].get('added') else raw[rows[idx]['source']]
        moved['timing_edit']=job['revision']+1
    previous_added=job.get('added_subtitles',[])
    added=[dict(r,held_interval=pair) for r,pair in zip(rows,work['intervals']) if r.get('added')]
    added.extend(r for r in work['other_rows'] if r.get('added'))
    if previous_added and not reorder:
        # Workspace order is a display rank. Writing it back alongside raw source
        # ranks shifts additions (and their neighbours) on each timing edit.
        updated = {r['added_id']: r for r in added}
        added = [dict(updated[r['added_id']], order=r['order']) for r in previous_added
                 if r['added_id'] in updated]
    if added or previous_added:job['added_subtitles']=added
    prefs={k:work[k] for k in ('timing','pace','open_frame')}
    if added:prefs['include_added']='新增字幕' in work['groups']
    if action in ('groups','add') or previous_settings and 'groups' in previous_settings:prefs['groups']=work['groups']
    job['subtitle_settings']=prefs
    diff=[(i,r) for i,r in enumerate(old) if r!=raw[i]]
    if diff or len(old)!=len(raw) or previous_settings!=prefs or added!=previous_added:
        if action=='track_delete':label='删除交付字幕'
        job.setdefault('undo_stack',[]).append(dict(workspace=True,label=label,rows=diff,length=len(old),settings=previous_settings))
        if added!=previous_added:job['undo_stack'][-1]['added']=previous_added
        if action=='track_delete':
            removed=original[idx]
            decisions=job.get('speech_decisions',{})
            remaining={k:v for k,v in decisions.items() if not (
                (removed.get('added') and v.get('mode')=='standalone' and v.get('added_id')==removed['added_id']) or
                (not removed.get('added') and v.get('mode')=='insert' and v.get('target')==removed['source']))}
            if remaining!=decisions:
                job['undo_stack'][-1]['speech_decisions']=decisions
                job['speech_decisions']=remaining
        if action=='track_delete' or body.get('track_edit') is True and action in ('line','split','merge'):
            before=original[idx-1:idx+1] if action=='merge' else [original[idx]]
            after={'line':rows[idx:idx+1],'split':rows[idx:idx+2],'merge':rows[idx-1:idx],'track_delete':[]}[action]
            lines=sorted({s['line'] for r in before if not r.get('added') for s in r.get('spans') or [r]})
            if not lines:lines=sorted({r['speech_anchor'] for r in before if isinstance(r.get('speech_anchor'),int)})
            if not lines:
                nearby=min((r for r in original if not r.get('added')),key=lambda r:abs(r['order']-original[idx]['order']),default=None)
                if nearby:lines=[nearby['line']]
            comments=job.setdefault('track_comments',[])
            job['undo_stack'][-1]['comment_count']=len(comments)
            comments.append(dict(lines=lines or [0],source_ranges=cue_notes.source_ranges(before),action=action,before=[dt.text_of(initial,r) for r in before],
                                 targets=[r['added_id'] if r.get('added') else r['source'] for r in after],
                                 after=[dt.text_of(work,r) for r in after], **{'in':history_start(after) or history_start(before)}))


def restore_track_mark(job, index):
    comments = job.get('track_comments', [])
    if type(index) is not int or not 0 <= index < len(comments):
        raise ValueError('这条标记已变化，请刷新后核对')
    wanted = comments[index]
    # Walk the existing undo log on a private view to identify the exact before/after
    # states. Other rows may have been edited since this mark was made.
    shadow = dict(job, rows=list(job['rows']), track_comments=list(comments),
                  undo_stack=list(job.get('undo_stack', [])))
    historic_index = index
    while shadow['undo_stack']:
        step = shadow['undo_stack'][-1]
        if (step.get('comment_count') == historic_index and historic_index < len(shadow['track_comments'])
                and shadow['track_comments'][historic_index] == wanted):
            break
        if 'restore_comment_index' in step and step['restore_comment_index'] <= historic_index:
            historic_index += 1
        undo(shadow)
    else:
        raise ValueError('缺少这条编辑的原始记录，无法恢复')
    after = list(shadow['rows'])
    added_after = shadow.get('added_subtitles', [])
    decisions_after = shadow.get('speech_decisions', {})
    undo(shadow)
    before = shadow['rows']
    current = job['rows']
    conflict = '这条台词之后还有相关编辑，请先撤销后续修改'
    if len(before) != len(after) and len(current) != len(after):
        raise ValueError(conflict)
    updates = {}
    missing = object()
    for i, previous in enumerate(before):
        revised = after[i] if i < len(after) else {}
        if previous == revised:
            continue
        if i >= len(current) or current[i].get('cue_id') != revised.get('cue_id'):
            raise ValueError(conflict)
        restored = dict(current[i])
        for field in previous.keys() | revised.keys():
            if field == 'review_lane' or previous.get(field,missing)==revised.get(field,missing):
                continue
            if current[i].get(field,missing)!=revised.get(field,missing):
                raise ValueError(conflict)
            if field in previous:
                restored[field]=previous[field]
            else:
                restored.pop(field,None)
        updates[i]=restored
    if current[len(before):len(after)]!=after[len(before):]:
        raise ValueError(conflict)
    undo_step = dict(restore_comment_index=index,comment=wanted,length=len(current),
                     rows=[(i,current[i]) for i in sorted(set(updates) | set(range(len(before),len(after))))])
    replacements = {}
    for field, post, default in [('added_subtitles',added_after,[]),('speech_decisions',decisions_after,{})]:
        prior = shadow.get(field,default)
        if prior != post:
            if job.get(field,default)!=post:
                raise ValueError(conflict)
            undo_step[field]=job.get(field,default)
            replacements[field]=prior
    job.update(replacements)
    for i, row in updates.items():
        current[i]=row
    if len(after)>len(before):
        del current[len(before):]
    comments.pop(index)
    job['undo_stack'].append({**undo_step,'label':'删除编辑标记'})


def undo(job):
    history=job.get('undo_stack',[])
    if not history:raise ValueError('没有可撤销的编辑')
    change=history.pop()
    if 'restore_comment_index' in change:
        job['track_comments'].insert(change['restore_comment_index'],change['comment'])
        for i,row in change['rows']:
            if i==len(job['rows']):
                job['rows'].append(row)
            else:
                job['rows'][i]=row
        for field in ('added_subtitles','speech_decisions'):
            if field in change:
                job[field]=change[field]
        return
    if 'comment_count' in change:del job['track_comments'][change['comment_count']:]
    rows=job['rows']
    if 'speech_decisions' in change:job['speech_decisions']=change['speech_decisions']
    if change.get('speech_only'):return
    if 'heading_names' in change:job['heading_names']=change['heading_names']
    if 'role_library' in change:job['role_library']=change['role_library']
    if change.get('workspace'):
        if 'added' in change:job['added_subtitles']=change['added']
        del rows[change['length']:]
        for idx,row in change['rows']:rows[idx]=row
        if change['settings'] is None:job.pop('subtitle_settings',None)
        else:job['subtitle_settings']=change['settings']
    else:
        if 'appended' in change:rows.pop(change['appended'])
        if change['before'] is None:rows.pop(change['index'])
        else:rows[change['index']]=change['before']
        for other in change.get('others',[]):rows[other['index']]=other['before']
