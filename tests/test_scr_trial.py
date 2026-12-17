from pathlib import Path
import hashlib
import sys
from unittest.mock import patch
import pytest
from starlette.requests import Request
from fastapi import HTTPException

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1] / "dialogue_cue" / "site"), *sys.path]):
    import service


def test_trial_isolation(monkeypatch):
    monkeypatch.setenv('CUE_ACCESS_MODE','employee-workspace')
    monkeypatch.setenv('CUE_INGRESS_CLIENT_TLS','1')
    user='iam:00000000-0000-0000-0000-000000000001'
    monkeypatch.setenv('SCR_TRIAL_SUBJECT_SHA256', hashlib.sha256(user.encode()).hexdigest())
    for subject,trial in [(user,True),(user+'2',False),('',False)]:
        request=Request({'type':'http','headers':[(b'x-trial',b'1')]})
        request.state.author=subject
        assert (b'scr-build' in service.document_page(request).body)==trial
        assert (b'manageReels' in service.home(request).body)==trial
        for view in [service.cue_tools,service.source_table_script,service.scr_workspace_js]:
            assert ('trial21412' in str(view(request).path))==trial
        if trial:
            logo=service.scr_app_logo(request)
            assert logo.media_type=='image/png' and Path(logo.path).read_bytes().startswith(b'\x89PNG')
        else:
            with pytest.raises(HTTPException) as unavailable:
                service.scr_app_logo(request)
            assert unavailable.value.status_code==404
        with pytest.raises(HTTPException) as err:
            service.scr_reel_video('a'*32,'any',request)
        assert err.value.status_code==(403 if trial else 404)
    request.state.author=user
    monkeypatch.delenv('SCR_TRIAL_SUBJECT_SHA256')
    assert not service.scr_trial(request)


def test_slim_receipts_check_version_and_identity(monkeypatch):
    from copy import deepcopy
    draft=dict(kind="media", status="待校对",revision=3, rows=[dict(cue_id="id",status="review")])
    monkeypatch.setattr(service,"record",lambda key:deepcopy(draft))
    monkeypatch.setattr(service,"save",lambda state:draft.update(state))
    monkeypatch.setattr(service,"review_view",lambda *_:pytest.fail("full render on a receipt"))
    monkeypatch.setattr(service,"adopt_row",lambda *args:None)
    monkeypatch.setattr(service,"apply_foreign_review",lambda *args:None)
    body=dict(row=0,action="accept_match",revision=3,cue_id="id",timeline_receipt=True)
    assert service.edit("job",body)==dict(cue_id="id",revision=4)
    for wrong in [body,dict(body,revision=4,cue_id="other")]:
        with pytest.raises(HTTPException) as e:
            service.edit("job",wrong)
        assert e.value.status_code==409
    assert service.edit("job",dict(body,revision=4,action="foreign_review",choice="align"))==dict(cue_id="id",revision=5)


def test_multi_document_roundtrip():
    import io,zipfile
    from starlette.datastructures import UploadFile
    def source(n):
        text='1\n00:00:01,000 --> 00:00:02,000\n甲：第'+str(n)+'句\n'
        return UploadFile(io.BytesIO(text.encode()),filename=f'片名_R{n}.srt')
    def combine(*ns):
        return service.multi_document([source(n) for n in ns],'25','01:00:00:00','auto',
            [dict(number=n,origin=f'0{n}:00:00:00',duration=30,clockLabel='25 fps') for n in (1,2)])
    name,data,d=combine(2,1)
    assert data==combine(1,2)[1]
    assert len(zipfile.ZipFile(io.BytesIO(data)).namelist())==2
    assert [r['in'] for r in d['rows']]==['01:00:01:00','02:00:01:00']
    assert [r['source_reel'] for r in d['rows']]==['R1','R2']
    for i,row in enumerate(d['rows']):
        row['cue_id']='line-'+str(i)
        row['role']='甲'
    d.update(id='a'*32)
    script=service.recording_script(d,synthetic=True)
    assert [r['reel'] for r in script['cues']]==['R1','R2']
    assert len(script['characters'])==1
    with pytest.raises(HTTPException):combine(1,1)
    with pytest.raises(HTTPException):combine(1,3)


@pytest.mark.parametrize('rate,label',[('24000/1001','23.976 fps'),('24','24 fps'),('25','25 fps')])
def test_media_first_books(rate,label):
    import io
    from starlette.datastructures import UploadFile
    def run(starts,filenames=('第一本','第二本')):
        media=[dict(number=n,origin=tc,duration=30,clockLabel=label,id=str(n)) for n,tc in enumerate(starts,1)]
        uploads=[UploadFile(io.BytesIO('1\n00:00:00,000 --> 00:00:02,000\n甲：测试\n'.encode()),filename=n+'.srt') for n in filenames]
        return service.multi_document(uploads,rate,'01:00:00:00','auto',media)[2]
    stamps=['01:00:00:04','02:00:00:07']
    d=run(stamps)
    assert [r['in'] for r in d['rows']]==stamps
    assert [r['source_values']['in'] for r in d['rows']]==stamps
    assert [r['source_relative']['in'] for r in d['rows']]==['00:00:00,000']*2
    with pytest.raises(HTTPException,match='重叠'):run(stamps[:1]*2)
    with pytest.raises(HTTPException,match='卷号'):run(stamps,('甲','乙'))


def test_in_only_sheet():
    import io
    from starlette.datastructures import UploadFile
    uploads=[UploadFile(io.BytesIO(f'入点\t角色\t台词\n0{i}:00:01:00\t甲\t测试\n'.encode()),filename=f'R{i}.txt') for i in (1,2)]
    draft=service.multi_document(uploads,'25','01:00:00:00','auto')[2]
    assert [r.get('in') for r in draft['rows']]==['01:00:01:00','02:00:01:00']


def test_scr_credits_by_editor(monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setattr(service,'scr_trial',lambda request:True)
    saved=[]
    monkeypatch.setattr(service,'save',lambda job:saved.append(job['revision']))
    data=dict(revision=1,rows=[dict(cue_id='stable',role='甲',corrected_text='初稿')])
    for i,(author,key,value) in enumerate((('A','role','乙'),('B','corrected_text','修订')),2):
        write=service.scr_edit_writer(data,SimpleNamespace(state=SimpleNamespace(author=author)))
        data['rows'][0][key]=value
        data['revision']=i
        write(data)
    assert saved==[2,3]
    assert data['scr_edit_credits']==[dict(revision=2,author='A',changes={'stable':['role']}),
                                      dict(revision=3,author='B',changes={'stable':['text']})]


def test_replace_one_book(tmp_path,monkeypatch):
    import io
    from starlette.datastructures import UploadFile
    monkeypatch.setattr(service,'ROOT',tmp_path)
    def source(n,text='原词',more=''):
        body='1\n00:00:01,000 --> 00:00:02,000\n甲：'+text+'\n'+more
        return UploadFile(io.BytesIO(body.encode()),filename=f'影片_R{n}.srt')
    name,raw,draft=service.multi_document([source(2),source(1)],'25','01:00:00:00','auto')
    draft.update(id='c'*32,scr_document_asset=dict(file='source.zip',sha256=hashlib.sha256(raw).hexdigest()))
    service.cue_notes.migrate(draft)
    draft['rows'][1].update(note='保留备注',corrected_text='手改')
    folder=tmp_path/draft['id']
    folder.mkdir()
    (folder/'source.zip').write_bytes(raw)
    _,_,new,counts=service.revise_book(draft,source(1,'新词','\n2\n00:00:04,000 --> 00:00:06,000\n乙：新增\n'),[])
    assert counts==dict(reel='R1',changed=1,added=1,removed=0)
    assert len(draft['rows'])==2
    assert new['rows'][0]['cue_id']==draft['rows'][0]['cue_id']
    assert new['rows'][0]['corrected_text']=='新词'
    other=new['rows'][2]
    assert other['cue_id']==draft['rows'][1]['cue_id'] and other['note']=='保留备注'
    assert other['corrected_text']=='手改' and other['in']=='02:00:01:00'
    assert new['lines'][other['line']]==draft['lines'][draft['rows'][1]['line']]
    with pytest.raises(HTTPException):service.revise_book(draft,source(2,'冲突'),[])
    with pytest.raises(HTTPException):service.revise_book(draft,source(3),[])


def test_book_preview_save_and_stale_retry(tmp_path,monkeypatch):
    import io
    from starlette.datastructures import UploadFile
    import uuid
    pid=str(uuid.uuid4())
    job=uuid.uuid4().hex
    path='/v1/scr-workspace/projects/'+pid
    state=tmp_path/'state'
    state.mkdir()
    (tmp_path/job).mkdir()
    def mock(request,url,*args):
        if url.endswith('/media'):return dict(reels=[])
        return dict(job=job,project=pid,role='editor')
    monkeypatch.setattr(service,'ROOT',tmp_path)
    monkeypatch.setattr(service,'STATE',state)
    monkeypatch.setattr(service,'scr_trial',lambda _request:True)
    monkeypatch.setattr(service.scr_workspace,'iam',mock)
    monkeypatch.setattr(service.scr_workspace,'enabled',lambda:True)
    def source(n,text='测试'):
        return UploadFile(io.BytesIO(('1\n00:00:01,000 --> 00:00:02,000\n甲：'+text+'\n').encode()),filename=f'R{n}.srt')
    name,data,draft=service.multi_document([source(2),source(1)],'25','01:00:00:00','auto')
    draft.update(id=job,revision=7,scr_document_asset=dict(file='src.zip',sha256=hashlib.sha256(data).hexdigest()))
    (tmp_path/job/'src.zip').write_bytes(data)
    service.save(draft)
    before=service.record(job)
    preview=service.scr_import_preview(None,script=source(2,'新词'),media_project=pid,book_revision=7)
    assert preview['changed']==1 and service.record(job)==before
    def replace():
        return service.replace_scr_media(None,path,None,job,7,draft['origin'],lambda **kw:None,script=source(2,'新词'))
    assert replace()['replaced']
    after=service.record(job)
    assert after['revision']==8 and after['rows'][1]['corrected_text']=='新词'
    assert after['rows'][0]==before['rows'][0]
    assert (state/(job+'.script-before.7')).is_file()
    with pytest.raises(HTTPException) as caught:replace()
    assert caught.value.status_code==409


def test_bulletin_note_trial_only(monkeypatch):
    request=Request({'type':'http','headers':[]})
    project='00000000-0000-0000-0000-000000000003'
    payload=dict(section='picture',version=3,revision=0,note='文件待核对')
    monkeypatch.setattr(service,'scr_trial',lambda _request:False)
    with pytest.raises(HTTPException) as exc:
        service.save_project_bulletin_note(project,request,payload)
    assert exc.value.status_code==404
    monkeypatch.setattr(service,'scr_trial',lambda _request:True)
    monkeypatch.setattr(service.scr_workspace,'enabled',lambda:True)
    monkeypatch.setattr(service.scr_workspace,'iam',lambda *args:args)
    assert service.save_project_bulletin_note(project,request,payload)==(
        request,'/v1/scr-workspace/projects/'+project+'/bulletin/note','POST',payload)


def test_bulletin_uses_task_draft_without_writing(monkeypatch, tmp_path):
    import json
    project = '00000000-0000-0000-0000-000000000003'
    job = 'a' * 32
    request = Request({'type': 'http', 'headers': []})
    monkeypatch.setattr(service, 'scr_trial', lambda req: True)
    monkeypatch.setattr(service.scr_workspace, 'enabled', lambda: True)
    monkeypatch.setattr(service, 'STATE', tmp_path)
    draft = dict(id=job, revision=9, kind='document', title='虚构任务',
                 rows=[dict(corrected_text='人工改词', in_point='01:00:04:00')],
                 scr_project_source_revision=2, scr_source_filename='旧台本.docx',
                 scr_reel_sources=[
                     dict(label='R1', scr_shared_ref='NAS/画面/R1_旧片.mov', media_sha256='a' * 64),
                     dict(label='R2', scr_shared_ref='NAS/画面/R2_旧片.mov')],
                 source_path='/shared/private/source.docx')
    path = tmp_path / job
    path.write_text(json.dumps(draft, ensure_ascii=False))
    saved = path.read_bytes()
    board = dict(project=project, sections=[dict(key='script', history=[])], announcement=dict(note='人工备注'))
    scope = dict(project=project, job=job, source_file=dict(name='新版台本.docx', revision=4, changed=4))
    calls = []
    def iam(req, path):
        calls.append(path)
        return board if path.endswith('/bulletin') else scope
    monkeypatch.setattr(service.scr_workspace, 'iam', iam)
    result = service.project_bulletin(project, request)
    assert calls == ['/v1/scr-workspace/projects/' + project + suffix for suffix in ('/bulletin', '')]
    assert result['working_assets'] == [
        dict(kind='script', name='旧台本.docx'), dict(kind='script', name='新版台本.docx', assigned=True),
        dict(kind='video', name='R1_旧片.mov', reel='R1', fingerprint='a' * 12),
        dict(kind='video', name='R2_旧片.mov', reel='R2')]
    assert board == {k: v for k, v in result.items() if k != 'working_assets'}
    assert path.read_bytes() == saved
    assert '人工改词' not in str(result) and 'NAS/' not in str(result)
    scope.update(job='b' * 32)
    assert service.project_bulletin(project, request)['working_assets'] == []
    scope.update(job=job, has_units=True)
    assert service.project_bulletin(project, request)['working_assets'] == []
    scope.update(project='00000000-0000-0000-0000-000000000004')
    with pytest.raises(HTTPException) as exc:
        service.project_bulletin(project, request)
    assert exc.value.status_code == 409
    assert service.bulletin_working_assets({
        'scr_media_only': True, 'rows': [dict(corrected_text='转写')],
        'media': 'picture.wav', 'scr_media_name': '原声.wav'}, {}) == [
        dict(kind='audio', name='原声.wav')]
