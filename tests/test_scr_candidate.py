"""Only synthetic jobs in temporary state directories."""
import copy
import json
from types import SimpleNamespace
import pytest
from fastapi import HTTPException
from test_scr_import_context import service,TASK,JOB
import scr_batch
import scr_revision


def test_server_dispatch(tmp_path,monkeypatch):
    seen=[]
    def run(author,item,check):
        seen.append(item['project'])
        if len(seen)==1:raise OSError()
        check(True)
    q=scr_batch.Dispatch(tmp_path/'queue',run)
    monkeypatch.setattr(q,'wake',lambda:None)
    monkeypatch.setattr(scr_batch.time,'sleep',lambda seconds:None)
    items=[dict(project=str(i),asset='m',revision=1,job='j') for i in range(3)]
    q.enqueue('fiction',items)
    assert not q.status('other')
    assert q.enqueue('fiction',items)[0]['state']=='existing'
    assert q.enqueue('other',items)[0]['state']=='busy'
    states=q.status('fiction')
    with pytest.raises(HTTPException):q.control('other','1',states['1']['ticket'],'cancel')
    q.control('fiction','1',states['1']['ticket'],'cancel')
    q.control('fiction','2',states['2']['ticket'],'first')
    with q.connect() as db:db.execute("UPDATE queue SET state='reading' WHERE project='0'")
    q.recover()
    while q.step():pass
    assert seen==['2','2','0']
    assert q.status('fiction')['1']['state']=='cancelled'
    assert q.status('fiction')['0']['state']=='sent'


def test_candidate_preserves_concurrent(tmp_path,monkeypatch):
    scope=dict(job=JOB,role='editor')
    monkeypatch.setattr(service,'STATE',tmp_path)
    monkeypatch.setattr(service.scr_workspace,"enabled",lambda:True)
    monkeypatch.setattr(service,'scr_trial',lambda r:True)
    monkeypatch.setattr(service.scr_workspace,'iam',lambda *a:scope)
    old=dict(id=JOB,kind='document',revision=7,status='待校对',rows=[dict(cue_id='a',role='甲',subtitle_text='原稿',note='保留')])
    service.cue_notes.migrate(old)
    nextjob=copy.deepcopy(old)
    nextjob['rows'][0]['subtitle_text']='改词'
    service.save(old)
    service.stage_scr(old,nextjob,'新台本')
    info=service.inspect_candidate(TASK,None)
    assert len(info['changes'])==1 and service.record(JOB)==old
    action=dict(action='adopt',token=info['token'])
    scope['role']='reader'
    with pytest.raises(HTTPException):service.decide_candidate(TASK,None,action)
    scope['role']='editor'
    old['revision']+=1
    service.save(old)
    with pytest.raises(HTTPException):service.decide_candidate(TASK,None,action)
    service.decide_candidate(TASK,None,dict(action,action='discard'))
    assert service.record(JOB)==old
    service.stage_scr(old,nextjob,'再次核对')
    with pytest.raises(HTTPException):service.decide_candidate(TASK,None,action)
    action['token']=service.inspect_candidate(TASK,None)['token']
    service.decide_candidate(TASK,None,action)
    assert service.record(JOB)['revision']==9 and service.record(JOB)['rows'][0]['subtitle_text']=='改词'
    assert json.loads(next(tmp_path.glob('*.before-*')).read_text())==old
    with pytest.raises(HTTPException):service.decide_candidate(TASK,None,action)


def test_manual_conflict():
    r=dict(cue_id='k',role='甲',source_values=dict(text='旧',role='甲'),subtitle_text='人工',note='重要')
    old=dict(rows=[r])
    new=dict(rows=[dict(r,subtitle_text='旧')])
    assert not scr_revision.merge_script(old,new)
    assert new['rows'][0]['subtitle_text']=='人工'
    new['rows'][0]['subtitle_text']='第三版'
    with pytest.raises(HTTPException):scr_revision.merge_script(old,new)


def test_separate_clock(tmp_path,monkeypatch):
    from test_scr_import_context import draft
    d=draft()
    service.scr_attach_media(d,tmp_path/'a.mov','a'*64,200,False)
    d.update(origin='00:59:59:00',rate='24000/1001',revision=2)
    d['rows'][0]['source_values']['in']='00:00:35:00'
    d['rows'][1]['source_values']['in']='00:00:45:00'
    scope=dict(job=JOB,role='editor')
    monkeypatch.setattr(service,'STATE',tmp_path)
    monkeypatch.setattr(service,'scr_trial',lambda r:True)
    monkeypatch.setattr(service.scr_workspace,'enabled',lambda:True)
    monkeypatch.setattr(service.scr_workspace,'iam',lambda *a:scope)
    service.save(d)
    token=service.scr_features.trial.set(True)
    try:
        service.save_scr_timecode(TASK,None,dict(id=JOB,revision=2,origin=d['origin'],sheet_zero='00:00:30:00'))
        saved=service.record(JOB)
        assert saved['origin']==d['origin'] and saved['rows'][0]['source_values']['in']=='00:00:35:00'
        assert service.scr_import.source_intervals(saved)[0][0]==120
    finally:service.scr_features.trial.reset(token)
