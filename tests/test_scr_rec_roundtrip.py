"""Fictional studio round trip. Only ASR and account transport use replay data."""
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import patch
import sys, copy, json, io, wave, zipfile
import pytest
from fastapi import HTTPException, UploadFile

with patch.object(sys,'path',[str(Path(__file__).resolve().parents[1]/'dialogue_cue'/'site'),*sys.path]):
    import service as s

KEY='c'*32
PID='aaaabbbb-1111-4000-8000-aaaa11112222'


def studio():
    rows=[]
    lines=['我们去东港。','明天见。']
    for i,line in enumerate(lines):
        a=1+2*i
        rows.append(dict(cue_id='cue'+str(i),line=i,role='小林',status='ready',corrected_text=line,
                         a=0,b=len(line),order=i,group='对白',note='',human_confirmed=True,
                         **{'in':f'00:00:0{a}:00','out':f'00:00:0{a+1}:00'}))
    return dict(id=KEY,title='海岛来信',revision=1,kind='document',status='待校对',rate='25',
                origin='00:00:00:00',rows=rows,lines=lines,other_rows=[],intervals=[[25,50],[75,100]],
                groups=['对白'],duration=6,notes_version=2,delivery_layout_version=2,pace=220,open_frame=None)


def setup(tmp_path,monkeypatch):
    monkeypatch.setattr(s,'ROOT',tmp_path)
    monkeypatch.setattr(s,'STATE',tmp_path/'state')
    s.STATE.mkdir()
    (tmp_path/KEY).mkdir()
    scope=dict(job=KEY,project=PID,director=True,submitted=1,adopted=1,role='owner',recorder=True)
    monkeypatch.setattr(s,'delivery_scope',lambda *a:scope)
    monkeypatch.setattr(s,'scr_trial',lambda req:True)
    req=SimpleNamespace(state=SimpleNamespace(author='iam:tester'))
    job=studio()
    s.save(job)
    (s.STATE/(KEY+'.submitted.1')).write_text(json.dumps(job))
    return job,req,scope


def test_rec_conflicts_and_undo(monkeypatch,tmp_path):
    job,req,_=setup(tmp_path,monkeypatch)
    source=dict(edition=1,revision=9,unresolved=0,changes=[
        dict(id='cue0',prior='我们去东港。',text='我们去西港。'),
        dict(id='cue1',prior='明天见。',text='再见。')])
    monkeypatch.setattr(s,'rec_word_source',lambda *a:source)
    job['rows'][1]['corrected_text']='下周见。'
    s.save(job)
    view=s.rec_words(KEY,req)
    assert [r['conflict'] for r in view['rows']]==[False,True]
    for body in [dict(view,selected=['cue1']),dict(view,selected=['cue0'],rec_revision=8),
                 dict(view,selected=['cue0'],revision=0)]:
        with pytest.raises(HTTPException) as err:s.adopt_rec_words(KEY,req,body)
        assert err.value.status_code==409
    s.adopt_rec_words(KEY,req,dict(view,selected=['cue0'],text='不可写入'))
    new=s.record(KEY)
    assert [r['corrected_text'] for r in new['rows']]==['我们去西港。','下周见。']
    assert new['revision']==2 and new['intervals']==job['intervals'] and new['lines']==job['lines']
    assert new['scr_edit_credits'][-1]['changes']=={'cue0':['text']}
    assert s.read_submission(KEY,1)['lines']==job['lines']
    s.history_move(new,'undo',False)
    assert new['rows']==job['rows']
    s.history_move(new,'redo',False)
    assert new['rows'][0]['corrected_text']=='我们去西港。'


def test_dub_review_to_signed_package(monkeypatch,tmp_path):
    job,req,scope=setup(tmp_path,monkeypatch)
    def replay(key,work,checkpoint,**kwargs):
        assert work['media'].endswith('.wav')
        work['segments']=[dict(start=1,end=2,text='我们去西港。'),dict(start=3,end=4,text='明天见。')]
    monkeypatch.setattr(s,'transcribe',replay)
    monkeypatch.setattr(s.pool,'submit',lambda f,*args:f(*args))
    def submit(seconds,seen=1):
        data=io.BytesIO()
        with wave.open(data,'wb') as out:
            out.setparams((1,2,48000,0,'NONE',''))
            out.writeframes(bytes(96000*seconds))
        data.seek(0)
        return s.submit_return(PID,req,UploadFile(data,filename='对白.wav'),1,'25',job['origin'],None,None,'none','stereo',seen)
    for args in [(5,), (6,0)]:
        with pytest.raises(HTTPException) as err:submit(*args)
        assert err.value.status_code in (409,422)
    submit(6)
    def current():return s.flow_state(s.record(KEY))
    state=current()
    work=state['return']
    assert work['status']=='ready',work
    assert len(work['findings'])==1 and work['findings'][0]['kind']=='改词'
    def sign():return s.sign_delivery(PID,req,dict(revision=current()['revision'],task_revision=1))
    with pytest.raises(HTTPException):sign()
    s.review_return(PID,req,dict(revision=state['revision'],finding=work['findings'][0]['id'],choice=dict(action='actual')))
    receipt=sign()
    assert receipt['task_revision']==2
    assert s.record(KEY)['rows'][0]['corrected_text']=='我们去西港。'
    assert s.read_submission(KEY,1)['rows'][0]['corrected_text']=='我们去东港。'
    for kind in ('docx','xlsx'):
        for part in ('script','combined','all'):
            result=s.final_download(PID,req,dict(format=kind,part=part,reference=work['id'],task_revision=2))
            with zipfile.ZipFile(io.BytesIO(result.body)) as archive:
                assert archive.testzip() is None
                if part=='all':assert len(archive.namelist())==3
                if kind=='docx' and part=='script':
                    xml=archive.read('word/document.xml').decode()
                    assert '西港' in xml and '东港' not in xml and '最终版 v2' in xml
    scope['submitted']=3
    with pytest.raises(HTTPException):s.final_download(PID,req,dict(format='docx',part='script'))
