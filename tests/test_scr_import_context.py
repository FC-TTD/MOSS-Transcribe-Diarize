"""Synthetic Word, NAS and browser checks for the employee trial. No customer files."""
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
from time import perf_counter
from unittest.mock import patch
from urllib.parse import urlparse
import zipfile
import wave

import pytest
from fastapi import HTTPException
from starlette.requests import Request

SITE=Path(__file__).resolve().parents[1]/'dialogue_cue'/'site'
TRIAL=SITE/'trial21412'
with patch.object(sys, 'path', [str(SITE),*sys.path]):
    import service

TASK='00000000-0000-0000-0000-000000000003'
JOB='a'*32


def word(foreign=False):
    def para(text):
        return f'<w:p><w:r><w:t>{text}</w:t></w:r></w:p>'
    data=[['时间码','角色','中文台词'],['00:00:01','解说','这是一座岛。'],['00:00:03','船长','海面很平静。']]
    if foreign:
        for cells,english,note in zip(data,['Original dialogue','An island.','A calm sea.'],['备注','这是一座岛。','']):
            cells[2:]=[english,cells[2],note]
    table=''.join('<w:tr>'+''.join('<w:tc>'+para(col)+'</w:tc>' for col in row)+'</w:tr>' for row in data)
    stream=io.BytesIO()
    with zipfile.ZipFile(stream,'w') as doc:
        doc.writestr('word/document.xml','<w:document xmlns:w="urn:word"><w:body>'+para('《海岛来信》')+para('第 1 集')+'<w:tbl>'+table+'</w:tbl></w:body></w:document>')
    return stream.getvalue(), ['《海岛来信》','第 1 集',*['\t'.join(c) for c in data]]


def draft(foreign=False,mode='auto'):
    raw,lines=word(foreign)
    job=service.scr_document('海岛来信.docx',raw,'25','00:00:00:00',mode)
    assert job['lines']==lines
    assert len(job['rows'])==2
    row=job['rows'][0]
    assert row['role']=='解说' and row['a']==lines[3].index('这是一座岛。')
    assert row['source_values']['in']=='00:00:01'
    job.update(id=JOB,scr_scenario='foreign' if foreign else 'original')
    return job


@pytest.mark.parametrize('foreign',[True,False])
@pytest.mark.parametrize('mode',['auto','untimed'])
def test_full_original(foreign,mode):
    job=draft(foreign,mode)
    original=job['lines'][:]
    service.scr_attach_media(job,Path('synthetic.mp4'),'e'*64,10,False)
    job['rows'][0]['subtitle_text']='人工修改'
    assert service.review_view(job)['lines']==original
    assert service.editor_view(job,True)['lines']==original


@pytest.mark.parametrize('entrypoint',['original','delivery','document'])
def test_non_role_classifies_matching_source_field(tmp_path,monkeypatch,entrypoint):
    content=('时间码\t角色\t中文台词\n00:00:01\t动作说明\t跑到门口。\n'
             '00:00:03\t船长\t靠岸吧。\n00:00:05\t动作说明\t拉开门。\n'
             '00:00:07\t\t无角色台词。')
    job=service.scr_document('海岛.tsv',content.encode(),'25','00:00:00:00','auto')
    job.update(id=JOB,scr_scenario='original',scr_director_confirmation=True)
    if entrypoint!='document':
        service.scr_attach_media(job,Path('synthetic.mp4'),'e'*64,10,False)
    for row in job['rows'][:3]:
        row.update(role='船长',bound_role=True)
    if entrypoint=='original':
        job['rows'][0].update(status='excluded',kind='non_dialogue')
    monkeypatch.setattr(service,'STATE',tmp_path)
    service.save(job)
    original=service.record(JOB)['rows']
    assert len(original)==4
    def write(action,row=None,**fields):
        current=service.record(JOB)
        payload=dict(revision=current['revision'],action=action,**fields)
        if row is not None:
            payload.update(row=row,cue_id=current['rows'][row]['cue_id'])
        if entrypoint=='original':
            service.edit_current_job(JOB,payload,None)
        else:
            service.save_document(JOB,payload)
        return service.record(JOB)
    marked=write('bind_role' if entrypoint=='original' else 'document_role',0,role_disposition='non_role')
    assert marked['lines']==content.splitlines()
    resulting=marked['rows']+marked.get('other_rows',[]) if entrypoint=='document' else marked['rows']
    by_id={row['cue_id']:row for row in resulting}
    for i in (0,2):
        before=original[i]
        row=by_id[before['cue_id']]
        assert (row['role_disposition'],row['status'],row['kind'])==('non_role','excluded','non_dialogue')
        for field in ('in','out','source_values'):
            assert row.get(field)==before.get(field)
    assert by_id[original[1]['cue_id']]==original[1]
    assert by_id[original[3]['cue_id']]==original[3]
    assert {row['cue_id'] for row in service.editor_view(marked)['rows']}=={original[i]['cue_id'] for i in (1,3)}
    assert not ({original[i]['cue_id'] for i in (0,2)} & {row['cue_id'] for row in service.formal_view(marked)['rows']})
    assert write('undo')['rows']==original
    redone=write('redo')
    assert redone['rows']==marked['rows']
    assert redone.get('other_rows')==marked.get('other_rows')


def test_speech_role_defaults_to_confirmed_manuscript_binding(tmp_path,monkeypatch):
    job=draft()
    service.scr_attach_media(job,Path('synthetic.mp4'),'e'*64,10,False)
    row=job['rows'][0]
    row.update(role='向导',bound_role=True,status='excluded',reason='人工排除',ids=[0],
               **{'in':'00:00:01:00','out':'00:00:02:00'})
    job['segments']=[dict(text='这是一座岛！',start=1.0,end=2.0),
                     dict(text='这是一座岛！',start=7.0,end=8.0)]
    monkeypatch.setattr(service,'STATE',tmp_path)
    service.save(job)
    work=service.get_workspace(JOB)
    assert work['speech_insertions'][0]['role']=='向导'
    assert not work['speech_insertions'][1]['role']
    unrelated=job['rows'][1]
    duplicate=dict(row,role=unrelated['role'],ids=[])
    context=service.speech_manuscript_context(job,[row,duplicate],{})
    assert context[0]['role']=='向导'
    assert service.speech_manuscript_context(job,[dict(row,ids=[]),duplicate],{})[0]['role']==''
    assert service.speech_manuscript_context(job,[dict(row,role_disposition='non_role')],{})[0]['role']==''
    payload=dict(action='insert_speech',revision=work['revision'],segment=0,source=None,role='船长')
    service.save_document(JOB,payload)
    saved=service.record(JOB)
    assert saved['added_subtitles'][0]['role']=='船长'
    assert saved['rows'][0]['role']=='向导' and saved['rows'][0]['status']=='excluded'


def test_project_type_follows_configured_scope_or_existing_draft(tmp_path,monkeypatch):
    job=draft(foreign=True)
    job.update(source_format='project',title='海岛来信 · 译制')
    job.pop('scr_scenario',None)
    parent=TASK[:-1]+'1'
    pending=TASK[:-1]+'2'
    projects=[dict(id=parent,job=None,role='owner'),
              dict(id=TASK,parent_id=parent,job=JOB,role='editor'),
              dict(id=pending,parent_id=parent,job=None,role='editor')]
    request=Request({'type':'http','headers':[]})
    request.state.author='iam:fiction'
    def iam(_,path,*args):
        if path=='/v1/scr-workspace':return [dict(row) for row in projects]
        if path=='/v1/me':return dict(name='验收',id='fiction')
        assert path.endswith('/'+TASK)
        return dict(job=JOB,role='editor')
    monkeypatch.setattr(service,'STATE',tmp_path)
    monkeypatch.setattr(service,'scr_trial',lambda _:True)
    monkeypatch.setattr(service.scr_workspace,'enabled',lambda:True)
    monkeypatch.setattr(service.scr_workspace,'iam',iam)
    monkeypatch.setattr(service.episode_dispatch,'status',lambda *_:{})
    service.save(job)
    saved=(tmp_path/JOB).read_bytes()
    def listing():
        return {row['id']:row for row in service.scr_projects(request)['projects']}
    first=listing()
    assert first[TASK]['draft_scenario']==service.read_scr_timecode(TASK,request)['scenario']=='foreign'
    assert 'draft_scenario' not in first[pending]
    assert first[TASK]['workflow']['type']==first[parent]['workflow']['type']==''
    service.choose_workflow(parent,dict(type='original',revision=0),request)
    assert 'draft_scenario' not in listing()[TASK]
    service.choose_workflow(TASK,dict(type='video',revision=0),request)
    result=listing()
    assert result[TASK]['workflow']['type']=='video' and result[parent]['workflow']['type']=='original'
    service.choose_workflow(TASK,dict(type='',revision=1),request)
    assert listing()[TASK]['workflow']['type']==''
    assert service.read_scr_timecode(TASK,request)['scenario']=='foreign'
    assert (tmp_path/JOB).read_bytes()==saved


def test_bilingual_columns_and_offsets():
    text='Timecode\tCharacter\tDialogue\t中文台词\t备注\n00:00:21\tGuide\tWelcome\t欢迎\t欢迎'
    job=service.scr_document('双语.tsv',text.encode(),'25','00:00:00:00','auto')
    row,=job['rows']
    assert row['source_values']==dict(role='Guide',text='欢迎',out='',**{'in':'00:00:21'})
    assert job['lines']==text.splitlines()
    assert row['a']==job['lines'][1].index('欢迎')


def test_ticket_and_nas(tmp_path,monkeypatch):
    request=Request({'type':'http','headers':[]})
    request.state.author='iam:fiction'
    media=tmp_path/'R1.wav'
    with wave.open(str(media),'wb') as handle:
        handle.setparams((1,2,16000,0,'NONE','NONE'))
        handle.writeframes(bytes(16000*2*6))
    plan=dict(revision=3,reels=[dict(id='fixture',number=1,origin='00:00:00:00',video=None,
        audio='root/R1.wav',audioHash=hashlib.sha256(media.read_bytes()).hexdigest())],roles={'fixture:audio':['SCR']})
    monkeypatch.setenv('CUE_SHARED_MEDIA_ROOTS',json.dumps(dict(root=str(tmp_path))))
    monkeypatch.setattr(service,'scr_import_runs',{})
    monkeypatch.setattr(service,'STATE',tmp_path)
    monkeypatch.setattr(service,'scr_trial',lambda _:True)
    monkeypatch.setattr(service.scr_workspace,'enabled',lambda:True)
    monkeypatch.setattr(service.scr_workspace,'iam',lambda r,path,*args:plan if path.endswith('/media') else dict(role='editor',project=TASK,job=JOB,has_units=False))
    run=service.begin_scr_import(TASK,request)['run']
    assert service.scr_processing_view(TASK,request)==dict(state='uploading',ready=False)
    assert service.scr_processing('other',request.state.author) is None
    with pytest.raises(HTTPException) as conflict:service.begin_scr_import(TASK,request)
    assert conflict.value.status_code==409
    service.scr_import_heartbeat(TASK,run,request)
    service.scr_import_runs[run]['updated']-=200
    assert service.scr_processing_view(TASK,request)['state']=='cancelled'
    other=service.begin_scr_import(TASK,request)['run']
    assert service.cancel_scr_import(TASK,other,request)['state']=='cancelled'
    (tmp_path/JOB).write_text(json.dumps(draft()))
    assert service.scr_processing_view(TASK,request)['cues']==2
    choice,=service.read_shared_scr_media(TASK,request)['choices']
    assert choice['available'] and not {'reference','sha256'}.intersection(choice)
    monkeypatch.setattr(service,'ROOT',tmp_path/'service')
    service.ROOT.mkdir()
    path=service.scr_import_scope(TASK)
    asset=service.read_scr_asset(request,path,choice['id'],lambda:None,'','',False)
    assert asset[0]==media.resolve()
    # A registered asset is probed in place. Only the script and job state are staged.
    from starlette.datastructures import UploadFile
    (tmp_path/JOB).unlink()
    doc,lines=word()
    stat=media.stat()
    result=service.prepare_scr_import(request,TASK,path,UploadFile(io.BytesIO(doc),filename='海岛.docx'),
        '25','','','auto','original',None,False,lambda **_:None,choice['id'])
    stored=service.record(result['job'])
    assert stored['lines']==lines and stored['scr_shared_ref']=='root/R1.wav'
    assert not list(service.ROOT.rglob('*.wav'))
    assert media.stat().st_mtime_ns==stat.st_mtime_ns
    assert service.scr_processing_view(TASK,request)['scr_analysis']=='off'
    media.write_bytes(b'new')
    with pytest.raises(HTTPException) as stale:service.read_scr_asset(request,path,choice['id'],lambda:None,'','',False)
    assert stale.value.status_code==409


def test_import_browser(tmp_path):
    play=pytest.importorskip('playwright.sync_api').sync_playwright
    task=dict(id=TASK,role='owner',name='海岛来信 · 第 1 集',has_units=False,ready=False)
    other=dict(task,id=TASK[:-1]+'4',name='海岛来信 · 第 2 集')
    state=dict(ready=False,state=None)
    requests=[]
    errors=[]
    body=[]
    job=draft()
    data={}
    def assign():
        data.clear()
        data.update(service.editor_view(job,True),scr_delivery=dict(project=TASK),scr_role='editor',
            scr_account='fiction',scr_director_confirmation=True,scr_scenario=job.get('scr_scenario','original'),
            scr_analysis=job.get('scr_analysis'),source_format=job['source_format'])
    assign()

    def route(r):
        path=urlparse(r.request.url).path
        name=path.split('/')[-1]
        requests.append((r.request.method,name))
        if name=='projects':return r.fulfill(json=dict(projects=[task,other],account='test',name='示例管理员'))
        if name=='timecode':return r.fulfill(json=dict(id=JOB,revision=1,scenario='foreign',analysis='ready',
            media_name='R1.mov',script_name='海岛来信.docx',rate='25',origin='00:00:00:00'))
        if name=='processing':return r.fulfill(json=state if TASK in path else dict(ready=False,state=None))
        if name=='imports':return r.fulfill(status=201,json=dict(run='b'*32))
        if name=='import':
            body.append(r.request.post_data_buffer)
            return r.fulfill(status=409,json=dict(detail='共享素材内容已变化，请重新登记同版文件'))
        if name=='shared-media' and task.get('ready'):return r.fulfill(json=dict(choices=[]))
        if name=='shared-media':
            return r.fulfill(json=dict(choices=[dict(id='1:demo:video',kind='video',field='video',available=True,
                name='海岛来信_R1.mov',reel=1,clockLabel='25 fps',origin='00:00:00:00')]))
        if name=='b'*32:return r.fulfill(json=dict(state='failed',detail='共享素材已变化，请重新选择'))
        if name=='':return r.fulfill(path=TRIAL/'scr-workspace.html')
        if name=='document':
            return r.fulfill(content_type='text/html',body=(TRIAL/'document.html').read_text().replace(
                '<template id="scrCastPlaceholder"></template>',(SITE/'scr-cast-panel.html').read_text()
                ).replace('<title>','<meta name="ttd-scr-workspace" content="1"><title>'))
        if name=='workspace':return r.fulfill(json=data)
        if name=='picture-chunk':
            from urllib.parse import parse_qs
            path=tmp_path/'source.mov'
            info=service.scr_picture.describe(path)
            query=parse_qs(urlparse(r.request.url).query)
            assert query['version']==[info['version']]
            cmd=service.scr_picture.command(path,info,int(query['index'][0]))
            return r.fulfill(body=subprocess.check_output(cmd),content_type='video/mp4')
        if name=='picture-info':
            if data.get('scr_stream_capable') and not data.get('missing'):
                return r.fulfill(json=service.scr_picture.describe(tmp_path/'source.mov'))
            if data.get('missing'):return r.fulfill(status=404,json={})
            return r.fulfill(json=dict(video=True,codec='prores'))
        if name=='media' and data.get('fixture_mov'):
            if data.get('missing'):return r.fulfill(status=404,json={})
            return r.fulfill(path=tmp_path/'source.mov',content_type='video/quicktime')
        if name=='media' and data.get('scr_preview_mp4'):
            assert 'preview=true' in r.request.url
            payload=(tmp_path/'preview.mp4').read_bytes()
            first=int(r.request.headers.get('range','bytes=0-').split('=')[1].split('-')[0])
            return r.fulfill(status=206,body=payload[first:],content_type='video/mp4',headers={
                'Accept-Ranges':'bytes','Content-Range':f'bytes {first}-{len(payload)-1}/{len(payload)}'})
        if name==JOB:return r.fulfill(json=service.review_view(job))
        if name=='source-review':return r.fulfill(path=SITE/'index.html')
        if name.endswith(('.css','.js')) and (SITE/name).exists():return r.fulfill(path=TRIAL/name if (TRIAL/name).exists() else SITE/name)
        return r.fulfill(json=dict(scope=dict(project=TASK,director=True,rate='25',origin='00:00:00:00'),items=[],notes={},rows=[],versions=[]))

    with play() as p:
        browser=p.chromium.launch(channel='chrome',headless=True)
        page=browser.new_page(viewport=dict(width=1400,height=880))
        page.set_default_timeout(4500)
        page.on('pageerror',lambda e:errors.append(str(e)) or print('ERROR',e))
        page.route('**/*',route)
        page.goto('http://fixture.test/?task='+TASK)
        def expect_status(text):
            page.wait_for_function('s=>document.querySelector("#taskProgress").textContent.includes(s)',arg=text)
        expect_status('尚未导入')
        state.update(state='uploading')
        page.reload()
        expect_status('接收素材')
        assert page.locator('#mediaEntry').is_disabled()
        page.screenshot(path=tmp_path/'pending.png')
        page.locator('#projects button').filter(has_text=other['name']).click()
        expect_status('尚未导入')
        state.update(state=None)
        page.locator('#projects button').filter(has_text=task['name']).click()
        page.locator('#mediaEntry').click()
        page.locator('#importScenario').select_option('original')
        assert not page.locator('#localPlayback').is_visible()
        page.locator('#sharedMediaChoices input').check()
        assert '浏览器不上传' in page.locator('#mediaRoute').inner_text()
        page.screenshot(path=tmp_path/'nas.png')
        page.locator('#singleSubmit').click()
        page.wait_for_function("document.querySelector('#importRuns').textContent.includes('已变化')")
        assert len(body)==1 and b'1:demo:video' in body[0] and b'filename=' not in body[0]
        task.update(ready=True,job=JOB)
        state.update(ready=True,job=JOB,media=True,cues=2,scr_analysis='ready',segments=0)
        page.reload()
        expect_status('未识别到对白')
        page.set_viewport_size(dict(width=390,height=840))
        page.screenshot(path=tmp_path/'mobile.png',full_page=True)
        state.update(segments=317,matched=0,pending=201)
        page.reload()
        expect_status('未匹配到台词')
        page.locator('#editScrSettings').click()
        page.locator('#importScenario:visible').wait_for()
        assert page.locator('#importScenario').input_value()=='foreign'
        page.screenshot(path=tmp_path/'mode-mobile.png')
        page.locator('#importScenario').select_option('original')
        page.locator('#reanalyzeTask').click()
        assert '中文片配音' in page.locator('#reanalyzeSummary').inner_text()
        page.locator('#cancelReanalysis').click()
        page.locator('#closeTaskImport').click()
        state.update(matched=4,pending=197)
        page.reload()
        expect_status('已匹配 4 句 · 待核对 197 句')
        state.update(segments=0,matched=0,pending=2)
        assert page.evaluate('document.body.scrollWidth<=innerWidth+1')
        page.set_viewport_size(dict(width=1400,height=880))
        page.locator('#open').click()
        page.locator('#scrOriginalPage .sourceSheetHeader').wait_for()
        assert '解说' in page.locator('#scrOriginalPage').inner_text()
        page.screenshot(path=tmp_path/'word.png')
        badge=page.locator('#scrOriginalPage').locator('.sourceSheetCell .bookRole[role=button]').first
        badge.click()
        dialog=page.get_by_role('dialog',name='编辑角色')
        dialog.wait_for()
        dialog.get_by_text('取消',exact=True).click()
        dialog.wait_for(state='hidden')

        page.locator('#scrOriginalPage .roleFilter').select_option('解说')
        assert page.locator('#scrOriginalPage mark:visible').count()==1
        page.locator('#scrOriginalPage .roleFilter').select_option('')
        assert page.locator('#scrOriginalPage mark:visible').count()==2
        source=dict(title='海岛来信',revision=1,frame_rate=dict(numerator=25,denominator=1,drop_frame=False),
            cues=[dict(text='这是一座岛。',role='解说',start='00:00:01:00',end='00:00:02:00',id='line1',reel='R1')])
        job=service.scr_import.import_project(source)
        job.update(id=JOB)
        job['rows'][0]['role']='新角色'
        assign()
        page.reload()
        page.locator('#scrOriginalPage .sourceSheetHeader').wait_for()
        assert '解说' in page.locator('#scrOriginalPage').inner_text()
        assert '00:00:01:00' in page.locator('#scrOriginalPage').inner_text()
        assert page.locator('#scrOriginalPage [data-line="0"]').text_content()=='这是一座岛。'
        page.screenshot(path=tmp_path/'central.png')
        badge=page.locator('#scrOriginalPage').locator('.sourceSheetCell .bookRole[role=button]').first
        badge.press('Enter')
        dialog=page.get_by_role('dialog',name='编辑角色')
        dialog.wait_for()
        dialog.get_by_text('取消',exact=True).click()
        dialog.wait_for(state='hidden')

        job['rows'][0]['role']=''
        job['rows'][0]['source_values']['role']=''
        assign()
        page.reload()
        page.locator('#scrOriginalPage .bookRole').filter(has_text='未注明角色').click()
        page.get_by_role('dialog',name='编辑角色').get_by_text('取消',exact=True).click()
        job=draft(True)
        service.scr_attach_media(job,Path('synthetic.mp4'),'e'*64,10,False)
        assign()
        requests.clear()
        page.goto('http://fixture.test/?task='+TASK)
        expect_status('未识别到对白')
        assert page.locator('#scriptSubtask #localPlayback').count()==0
        action=page.locator('#taskImportDialog #localPlayback')
        assert not action.is_visible()
        page.screenshot(path=tmp_path/'task.png')
        page.locator('#editScrSettings').click()
        action.wait_for()
        assert page.locator('#manageReels').is_visible()
        assert action.get_attribute('href')=='./document?panel=local#'+JOB
        page.locator('#closeTaskImport').click()
        assert not action.is_visible()
        task['role']='reader'
        requests.clear()
        page.reload()
        expect_status('未识别到对白')
        page.locator('#editScrSettings').click()
        action.wait_for()
        assert not page.locator('#singleImport').is_visible()
        assert not page.locator('#manageReels').is_visible()
        assert not any(n in ('timecode','shared-media') for m,n in requests)
        page.locator('#closePlayback button').click()
        page.locator('#editScrSettings').click()
        action.click()
        page.locator('#qcImportDialog').wait_for()
        assert page.locator('#pickVideo').inner_text()=='关联本地视频'
        page.locator('#qcImportDialog [popovertarget="videoHelp"]').click()
        assert '不会上传' in page.locator('#videoHelp').inner_text()
        page.keyboard.press('Escape')
        assert page.locator('#qcImportDialog').is_visible()
        movie=tmp_path/'R1.mp4'
        subprocess.run(['ffmpeg','-loglevel','error','-f','lavfi','-i','color=c=teal:size=240x130:rate=25','-t','10','-timecode','00:00:00:00','-c:v','libx264','-preset','ultrafast',str(movie)],check=True)
        page.locator('#qcVideoFile').set_input_files(movie)
        page.wait_for_function("media.src.startsWith('blob:') && media.readyState>=2")
        page.locator('#closeQC').click()
        sheet=page.frame_locator('iframe[src*="source-review"]').locator('#manuscriptText')
        sheet.locator('.sourceSheetHeader').wait_for()
        for value in ['00:00:01','解说','An island.','这是一座岛。','备注']:
            assert value in sheet.inner_text()
        page.screenshot(path=tmp_path/'foreign.png')
        badge=sheet.locator('.sourceSheetCell .bookRole[role=button]').first
        badge.press('Enter')
        dialog=page.frame_locator('iframe[src*="source-review"]').get_by_role('dialog',name='编辑角色')
        dialog.wait_for()
        role_input=dialog.get_by_role('textbox').first
        role_input.fill('测试')
        role_input.press('End')
        role_input.press('Space')
        assert role_input.input_value()=='测试 '
        assert page.evaluate('media.paused')
        dialog.get_by_text('取消',exact=True).click()
        dialog.wait_for(state='hidden')

        assert not any(n in ('media','reel-video') or m!='GET' for m,n in requests)
        assert '未启动对白分析' in page.locator('#scrAnalysisProgress').inner_text()
        page.evaluate('''()=>{d.scr_scenario='original';d.recommended_scenario='foreign';
          d.scr_analysis='ready';updateAnalysis({...d,segment_count:317,matched:0,pending:201})}''')
        assert '未匹配到台词' in page.locator('#scrAnalysisProgress').inner_text()
        page.locator('#scrAnalysisRetry').click()
        scene=page.locator('dialog[open] select[aria-label="项目类型"]')
        assert scene.input_value()=='foreign'
        page.screenshot(path=tmp_path/'rematch.png')
        page.locator('dialog[open] button').filter(has_text='取消').click()
        page.evaluate('''()=>{updateAnalysis({...d,segment_count:317,matched:4,pending:197})}''')
        assert '已匹配 4 句' in page.locator('#scrAnalysisProgress').inner_text()
        for status,expected in [('queued','等待'),('transcribing','分析'),('failed','失败'),('ready','未识别到对白')]:
            page.evaluate('state=>updateAnalysis({...d,scr_analysis:state})',status)
            assert expected in page.locator('#scrAnalysisProgress').inner_text()
        page.locator('#scrAnalysisRetry').click()
        assert page.get_by_text('开始对照',exact=True).is_visible() or page.get_by_text('开始识别',exact=True).is_visible()
        assert not errors
        subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','testsrc2=size=320x180:rate=24000/1001',
                        '-t','19','-c:v','libx264','-g','24','-movflags','+faststart',str(tmp_path/'preview.mp4')],check=True)
        source.update(frame_rate=dict(numerator=24000,denominator=1001,drop_frame=False),
                      cues=[dict(text='海岛来信。'+str(i),role='解说',start=f'00:00:{sec}:00',end=None,
                                 id='cue'+str(i),reel='R1') for i,sec in enumerate([21,30,32,35,42])])
        job=service.scr_import.import_project(source)
        # Legacy project: a single source row contains several bracketed clocks.
        old='海岛来信。3（00:36）小象走向母象。(00:38) 鸟儿飞过。'
        row=job['rows'][3]
        job['lines'][row['line']]=row['source_values']['text']=old
        row.update(b=len(old),corrected_text=old)
        job.update(id=JOB,origin='00:00:30:00',scr_relative_source=True)
        service.scr_attach_media(job,Path('test.mov'),'e'*64,60,True)
        job.update(scr_analysis='ready',duration=19)
        service.scr_import.anchor_script(job)
        row.update(status='ready',reason='',**{'in':'00:00:35:00','out':'00:00:42:00'})
        assign()
        data.update(scr_preview_mp4=True,scr_fixed_script=True)
        page.goto("http://fixture.test/document#"+JOB)
        page.wait_for_function("media.videoWidth===320&&media.readyState>=2")
        sheet=page.frame_locator('iframe[src*="source-review"]').locator('#manuscriptText')
        sheet.locator('[data-sheet-row="4"] .sourceTimecode').click()
        page.wait_for_function("Math.abs(media.currentTime-5.005)<.01 && !media.seeking && stamp(now())==='00:00:35:00'")
        assert '00:00:35:00' in sheet.inner_text()
        page.screenshot(path=tmp_path/'aligned.png')
        original=sheet.locator('[data-sheet-row="4"] .sourceDialogueCell')
        assert original.text_content()==old
        assert original.locator('.inlineSentence').count()==2
        assert original.locator('.inlineTimeBreak').count()==2

        mute=page.locator('#mute')
        volume=page.locator('#playbackVolumePanel')
        mute.click()
        volume.locator('input').press('ArrowDown')
        assert volume.is_visible()
        page.locator('#name').click()
        assert not volume.is_visible()
        mute.click()
        sheet.click(position={'x':2,'y':10})
        assert not volume.is_visible()
        page.wait_for_function("document.getElementById('mute').getAttribute('aria-expanded')==='false'")
        page.evaluate('gotoFrame(120)')
        page.wait_for_function('!media.seeking && now()===120')

        step=page.locator('.timingToolbar #step')
        assert step.input_value()=='2'
        assert step.locator('option').all_inner_texts()==['2秒','5秒','10秒','20秒']
        main_step=page.locator('.timingToolbar #stepNext')
        main_step.click()
        page.wait_for_function("!media.seeking && now()===168")  # 120 + round(23.976 × 2)
        play_button=page.locator('.timingToolbar #play')
        assert play_button.inner_text()==''
        assert play_button.get_attribute('aria-label')=='播放'
        main_step.press('Space')
        page.wait_for_function("!media.paused && $('play').hasAttribute('data-playing')")
        assert play_button.get_attribute('aria-label')=='暂停'
        assert play_button.inner_text()==''
        page.keyboard.down('Space')
        page.wait_for_function("media.paused && !$('play').hasAttribute('data-playing')")
        assert play_button.get_attribute('aria-label')=='播放'
        page.keyboard.down('Space')
        assert page.evaluate("media.paused")
        page.keyboard.up('Space')
        seek=page.locator('#seek')
        seek.focus()
        assert seek.evaluate('e=>getComputedStyle(e).outlineStyle')=='none'
        page.evaluate('docRange.failed=true')
        try:
            seek.press('Space')
            page.wait_for_function('!media.paused')
            seek.press('Space')
            page.wait_for_function('media.paused')
        finally:
            page.evaluate('docRange.failed=false')
        source_time=sheet.locator('[data-sheet-row="4"] .sourceTimecode')
        source_time.click()
        source_time.press('Space')
        page.wait_for_function("!media.paused")
        source_time.press('Space')
        page.wait_for_function("media.paused && !media.seeking")

        badge=sheet.locator('.sourceSheetCell .bookRole[role=button]').first
        badge.click()
        dialog=page.frame_locator('iframe[src*="source-review"]').get_by_role('dialog',name='编辑角色')
        dialog.wait_for()
        dialog.get_by_role('button',name='选择已有角色').click()
        assert dialog.is_visible()
        iframe_box=page.locator('iframe[src*="source-review"]').bounding_box()
        page.mouse.click(iframe_box['x']+2,iframe_box['y']+2)
        dialog.wait_for(state='hidden')
        badge.click()
        dialog.wait_for()
        stage_box=page.locator('#stage').bounding_box()
        page.mouse.click(stage_box['x']+2,stage_box['y']+2)
        dialog.wait_for(state='hidden')
        assert page.evaluate('media.paused')

        sheet.locator('[data-sheet-row="1"] .sourceTimecode').click()
        assert '早于视频首帧' in page.locator('#message').text_content()
        sheet.locator('[data-sheet-row="2"] [data-cue]').first.click()
        page.wait_for_function("media.currentTime===0 && stamp(now())==='00:00:30:00'")
        page.set_viewport_size(dict(width=965,height=720))
        sheet.locator('[data-sheet-row="4"] [data-cue]').first.click()
        page.wait_for_function("Math.abs(media.currentTime-5.005)<.01 && !media.seeking")
        page.screenshot(path=tmp_path/'aligned-narrow.png')
        page.evaluate("""()=>{
          d.segments=[{start:4,end:8,text:'Original speech'}];
          const stage=$('stage'),box=stage.getBoundingClientRect();
          const long=Array.from({length:16},(_,i)=>i+'长句分页显示，保留原文。').join('');
          const shown=Array.from(new Set(Array.from({length:400},(_,i)=>captionPage(long,i,0,400)))).join('');
          if(shown!==long)throw Error('Missing page');
          syncMedia(125);
          $('subtitle').textContent=captionPage(long,1,0,400);
          for(const id of ['speechOverlay','subtitle']){
            const rect=$(id).getBoundingClientRect();
            const top=id==='speechOverlay';
            if(!rect.height||rect.top<box.top||rect.bottom>box.bottom||
               (top?rect.bottom>box.top+box.height*.4:rect.top<box.top+box.height*.6))throw Error(id);
          }
          if($('speechOverlay').textContent!=='Original speech')throw Error('No speech');
        }""")
        caption_background='rgba(7, 21, 16, 0.32)'
        for selector in ('#speechOverlay', '#stage.withCaptions .actorMain'):
            assert page.locator(selector).evaluate('e=>getComputedStyle(e).backgroundColor')==caption_background
        assert page.locator('#stage .videoCaptions').evaluate('e=>getComputedStyle(e).backgroundColor')=='rgba(0, 0, 0, 0)'
        page.screenshot(path=tmp_path/'captions.png')
        def caption_menu(window):
            menu=window.locator('.overlaySizePanel')
            if not menu.is_visible():
                window.get_by_role('button',name='字幕显示',exact=True).click()
            assert menu.is_visible()
            assert menu.evaluate("e=>{const r=e.getBoundingClientRect();return r.x>=0&&r.y>=0&&r.right<=innerWidth&&r.bottom<=innerHeight}")
            return menu

        overlay_frame=page.evaluate('now()')
        menu=caption_menu(page)
        context=menu.get_by_role('checkbox',name='上下文')
        dialogue=menu.get_by_role('checkbox',name='台词字幕')
        assert not context.is_checked()
        assert menu.locator('.captionDisplayRow').evaluate('''row=>{
          const [dialogue,context]=row.querySelectorAll('input');
          return Math.abs(context.getBoundingClientRect().y-dialogue.getBoundingClientRect().y)<1;
        }''')
        context.check()
        assert page.locator('.screen[data-caption-context]').count()==1
        for badge in page.locator('#stage .actorRoleLabel:visible').all():
            assert badge.evaluate('e=>getComputedStyle(e).boxShadow')=='none'
        dialogue.uncheck()
        assert context.is_disabled()
        assert not page.locator('#stage .captionContext:visible').count()
        dialogue.check()
        assert context.is_checked()
        context.uncheck()
        group=menu.locator('.overlaySizeScale')
        larger=group.locator('button[aria-label="放大字号"]')
        smaller=group.locator('button[aria-label="缩小字号"]')
        source_toggle=menu.get_by_role('checkbox',name='原声转写')
        script_toggle=menu.get_by_role('checkbox',name='台词字幕')
        assert source_toggle.is_checked() and script_toggle.is_checked()
        source_toggle.uncheck()
        assert not page.locator('#speechOverlay').is_visible()
        assert page.locator('#subtitle').is_visible()
        source_toggle.check()
        script_toggle.uncheck()
        assert not page.locator('#subtitle').is_visible()
        assert page.locator('#speechOverlay').is_visible()
        script_toggle.check()
        script_toggle.press('Space')
        page.wait_for_function("!media.paused")
        assert script_toggle.is_checked()
        script_toggle.press('Space')
        page.wait_for_function("media.paused")
        assert script_toggle.is_checked()
        page.keyboard.press('Escape')
        assert not menu.is_visible()
        page.evaluate("at=>gotoFrame(at)",overlay_frame)
        page.wait_for_function("at=>!media.seeking && now()===at",arg=overlay_frame)
        assert page.locator('#speechOverlay').is_visible() and page.locator('#subtitle').is_visible()
        caption_menu(page)
        assert group.locator('output').inner_text()=='100%'
        start=page.evaluate("media.currentTime")
        size=page.locator('#subtitle').evaluate('n=>parseFloat(getComputedStyle(n).fontSize)')
        for _ in range(10):larger.click()
        assert larger.is_disabled() and group.locator('output').inner_text()=='200%'
        assert page.locator('#subtitle').evaluate('n=>parseFloat(getComputedStyle(n).fontSize)')>size*1.9
        assert page.evaluate("media.currentTime===%s && media.paused"%start)
        page.evaluate("""()=>{
           const long='长字幕分页显示，保留人工修改。'.repeat(8);
           const el=$('stage').querySelector('.videoCaptions');
           $('subtitle').textContent=captionPage(long,0,0,400);
           syncMedia(125);
           if(el.scrollWidth>el.clientWidth+1||el.scrollHeight>el.clientHeight+1)throw Error('字幕遮挡 '+el.scrollHeight+'/'+el.clientHeight);
           const bar=$('actorFull').parentElement;
           if(bar.scrollWidth>bar.clientWidth+1)throw Error('字号超出边界');
        }""")
        page.screenshot(path=tmp_path/'overlay-narrow.png')
        page.locator('#actorFull').click()
        page.wait_for_function("document.fullscreenElement||actorScreen.classList.contains('actorExpanded')")
        caption_menu(page)
        for selector in ('#speechOverlay','#stage.withCaptions .actorMain'):
            assert page.locator(selector).evaluate('e=>getComputedStyle(e).backgroundColor')==caption_background
        smaller.click()
        assert group.locator('output').inner_text()=='190%'
        page.screenshot(path=tmp_path/'overlay-full.png')
        page.locator('#actorFull').click()
        page.wait_for_function("!document.fullscreenElement&&!actorScreen.classList.contains('actorExpanded')")
        caption_menu(page)
        for _ in range(11):smaller.click()
        assert smaller.is_disabled() and group.locator('output').inner_text()=='80%'
        for _ in range(2):larger.click()
        page.context.route('**/media?asset=*',route)
        page.context.route('**/document?view=video-window',lambda r:r.fulfill(path=SITE/'video-window.html'))
        with page.expect_popup() as opened:
            page.locator('#openVideoWindow').click()
        popup=opened.value
        popup.set_default_timeout(4000)
        popup_menu=caption_menu(popup)
        popup_context=popup_menu.get_by_role('checkbox',name='上下文')
        assert not popup_context.is_checked()
        popup_context.check()
        assert popup.locator('main[data-caption-context]').count()==1
        assert page.locator('.screen[data-caption-context]').count()==0
        popup_context.uncheck()
        popup_menu.get_by_role('button',name='放大字号').click()
        assert popup.locator('.overlaySize output').text_content()=='110%'
        assert group.locator('output').inner_text()=='100%'
        popup.wait_for_function("document.querySelector('video').videoWidth===320 && document.querySelector('video').readyState>=2")
        page.evaluate("d.segments=[{start:0,end:15,text:'Original speech'}];syncMedia(125);$('subtitle').textContent='原文对照。';syncSeparatePicture()")
        popup.wait_for_function('''()=>{
          const speech=document.getElementById('speech'),dialogue=document.getElementById('dialogue');
          return speech.textContent && dialogue.textContent &&
             speech.getBoundingClientRect().bottom < innerHeight*.4 &&
             dialogue.getBoundingClientRect().top > innerHeight*.6;
        }''')
        for selector in ('#speech','#dialogue'):
            assert popup.locator(selector).evaluate('e=>getComputedStyle(e).backgroundColor')==caption_background
        popup_menu.get_by_role('checkbox',name='原声转写').uncheck()
        assert not popup.locator('#speech').is_visible()
        assert page.locator('#speechOverlay').is_visible()
        popup_menu.get_by_role('checkbox',name='原声转写').check()
        popup.keyboard.press('Escape')
        popup.screenshot(path=tmp_path/'overlay-popout.png')
        # The same long cue must reflow in either window without touching the script clock.
        page.evaluate("""()=>{
          const i=timed.find(i=>intervals[i][0]<=now()&&intervals[i][1]>now());
          if(i==null)throw Error('missing active cue');
          window.testCaption={i,row:{...d.rows[i]},clock:media.currentTime,segments:d.segments};
          d.rows[i].status='ready';d.rows[i].screen_hint=false;
          d.rows[i].corrected_text='天色暗了下来。（00:36）小象走向母象。（00:37）母象轻轻转身。(00:38) 一只小鸟飞过河面。（00：39）远处传来低沉的鸣声，象群渐渐消失在树林深处。';
          d.segments=[{start:4,end:13,text:'Only a few families live here.',zh:'只有几户人家住在这里。'}];
          setRangeEditor(i);tick();syncSeparatePicture();
          const parts=sentenceParts(words(i),...intervals[i]);
          if(parts.length!==5||parts[1].at!==144||parts[3].at!==192)throw Error(JSON.stringify([parts,intervals[i],d.scr_sheet_zero]));
          if(sentenceParts('我们（轻声）离开。（33:00）太晚。',120,200).length)throw Error('Unreliable clock');
        }""")
        def check_overlay(window,detached=False):
            check=window.evaluate("""pop=>{
              const el=id=>document.getElementById(id);
              const top=el(pop?'speech':'speechOverlay'),bottom=el(pop?'dialogue':'subtitle');
              const box=pop?el('captionStack'):document.querySelector('.videoCaptions');
              const bounds=(pop?document.querySelector('main'):el('stage')).getBoundingClientRect();
              const row=node=>[node.clientWidth,node.scrollWidth,node.clientHeight,node.scrollHeight];
              if(!pop){
                const role=el('actorRole').getBoundingClientRect(),first=bottom.getBoundingClientRect();
                const delta=role.top+role.height/2-first.top-parseFloat(getComputedStyle(bottom).lineHeight)/2;
                if(!role.width||Math.abs(delta)>1)throw Error('Role offset '+delta);
              }
              const lines=top.textContent.split('\\n');
              const result={speech:lines,text:bottom.textContent,stage:[bounds.width,bounds.height],sizes:[row(box),row(top),row(bottom)]};
              if(getComputedStyle(top).color!=='rgb(255, 230, 174)')throw Error('Speech color');
              if(lines.length!==1||!lines[0].trim()||getComputedStyle(top).whiteSpace!=='nowrap')throw Error(JSON.stringify(result));
              if(top.getBoundingClientRect().height>parseFloat(getComputedStyle(top).lineHeight)+7||
                 top.getBoundingClientRect().bottom>=bottom.getBoundingClientRect().top||
                 result.sizes.some(([w,sw,h,sh])=>!h||sh>h+1||sw>w+1))throw Error(JSON.stringify(result));
              return result;
            }""",detached)
            assert check['text'].strip() and '天色' in check['text']
            assert page.evaluate('media.paused && media.currentTime===testCaption.clock')
        page.set_viewport_size(dict(width=1720,height=1030))
        caption_menu(page)
        larger.click()
        page.wait_for_function("document.getElementById('subtitle').textContent==='天色暗了下来。'")
        check_overlay(page)
        page.locator('.screen').screenshot(path=tmp_path/'clock-lines-110.png')
        strip=page.locator('#docRange .sentenceStrip').first
        assert strip.locator('.rangeSentence').count()==5
        assert strip.text_content()==page.evaluate('words(testCaption.i)')
        strip.locator('[data-at="144"]').click()
        page.wait_for_function("!media.seeking && $('subtitle').textContent==='（00:36）小象走向母象。'")
        popup.wait_for_function("document.getElementById('dialogue').textContent.endsWith('（00:36）小象走向母象。')")
        assert strip.locator('.currentSentence').get_attribute('data-at')=='144'
        assert 'underline' in original.locator('.inlineSentence').first.evaluate('n=>n.style.textDecoration')
        page.screenshot(path=tmp_path/'sentence-view.png')
        original.locator('.inlineSentence').last.click()
        page.wait_for_function("!media.seeking && $('subtitle').textContent==='(00:38) 一只小鸟飞过河面。'")
        page.evaluate('gotoFrame(120)')
        page.wait_for_function("!media.seeking && $('subtitle').textContent==='天色暗了下来。'")
        page.evaluate('''()=>{
          const text='The river flows to the sea.';
          const zh='河水汇入大海。';
          const node=$('speechOverlay'),size=getComputedStyle(node).fontSize;
          activeSpeech=[{start:4,end:13,text,zh}];renderSpeech();
          if(node.textContent!==text+'　'+zh||getComputedStyle(node).fontSize!==size||
            node.clientHeight>parseFloat(getComputedStyle(node).lineHeight)+4)throw Error('Expected one bilingual line');
          const savedFrame=captionFrame;
          activeSpeech=[{start:4,end:13,text:text.repeat(15),zh}];
          captionFrame=4*rate;renderSpeech();
          if(!node.textContent.startsWith(text))throw Error('Missing start of long speech');
          captionFrame=13*rate-1;renderSpeech();
          if(!node.textContent.endsWith(zh)||node.textContent.includes('\\n'))throw Error('Missing end of long speech');
          captionFrame=savedFrame;
          syncMedia(now());
        }''')
        caption_menu(page)
        for _ in range(9):larger.click()
        page.set_viewport_size(dict(width=965,height=720))
        page.wait_for_timeout(100)
        check_overlay(page)
        page.locator('.screen').screenshot(path=tmp_path/'clock-lines-200.png')
        page.evaluate('gotoFrame(216)')
        page.wait_for_function("!media.seeking && $('subtitle').textContent.startsWith('（00：39）')")
        page.locator('.screen').screenshot(path=tmp_path/'sentence-long.png')
        assert page.evaluate('''()=>{
          const role=$('actorRole').getBoundingClientRect(),node=$('subtitle');
          const lineHeight=parseFloat(getComputedStyle(node).lineHeight);
          return node.clientHeight>1.5*lineHeight&&Math.abs(role.top+role.height/2-node.getBoundingClientRect().top-lineHeight/2)<1;
        }''')
        page.evaluate('gotoFrame(120)')
        page.wait_for_function("!media.seeking && $('subtitle').textContent==='天色暗了下来。'")
        page.evaluate("""()=>{
          const demo='天色已暗。（03:58）第一句。（04:05）第二句。';
          const row=sentenceParts(demo,198*24,240*24);
          if(row.length!==3||row[1].at!==208*24||row[2].at!==215*24||
             row.map(p=>p.text).join('')!==demo)throw Error('Offset or content changed');
          const full='这句话足够长，可以重复几遍来测试缩放之后是否丢失字符。'.repeat(7);
          const pages=new Set();
          for(let t=120;t<400;t++)pages.add(captionPage(full,t,120,400,null,'解说'));
          if([...pages].join('').replaceAll('\\n','')!==full)throw Error('Text lost '+JSON.stringify([...pages]));
          if(captionPage('我们（轻声）出发。',120,120,400).includes('\\n'))throw Error('Stage direction');
          syncMedia(125);
        }""")
        popup.set_viewport_size(dict(width=510,height=315))
        popup.wait_for_timeout(120)
        check_overlay(popup,True)
        popup.screenshot(path=tmp_path/'clock-lines-popout.png')
        page.locator('#actorFull').click()
        page.wait_for_function("document.fullscreenElement||actorScreen.classList.contains('actorExpanded')")
        page.wait_for_timeout(150)
        check_overlay(page)
        page.screenshot(path=tmp_path/'clock-lines-full.png')
        page.locator('#actorFull').click()
        page.wait_for_function("!document.fullscreenElement&&!actorScreen.classList.contains('actorExpanded')")
        caption_menu(page)
        for _ in range(12):smaller.click()
        check_overlay(page)
        for _ in range(2):larger.click()
        # A legacy row has one continuous saved interval, but its speech has gaps.
        page.evaluate("""()=>{
          const i=testCaption.i;
          window.speechCase={row:{...d.rows[i]},segments:d.segments,interval:intervals[i].slice()};
          Object.assign(d.rows[i],{ids:[0,1,2],corrected_text:'第一句。（00:36）第二句。(00:38) 第三句。'});
          d.segments=[{text:'First',start:5.12,end:5.72},{text:'Second',start:6.23,end:7.07},{text:'Third',start:8.25,end:10.4}];
          setRangeEditor(i);gotoFrame(152);
        }""")
        page.wait_for_function("!media.seeking && $('subtitle').textContent.includes('第二句')")
        def verify_edges():
            page.evaluate("""()=>{
              const strip=document.querySelector('#docRange .speechAligned');
              const bars=strip.querySelectorAll('.rangeSentence');
              if(bars.length!==3||getComputedStyle(strip).backgroundColor!=='rgba(0, 0, 0, 0)')throw Error('Missing silence');
              bars.forEach((e,n)=>{
                const speech=document.querySelector('#docRange [data-segment="'+n+'"]');
                const a=e.getBoundingClientRect(),b=speech.getBoundingClientRect();
                if(Math.abs(a.left-b.left)>1||Math.abs(a.right-b.right)>1)throw Error('Edges '+JSON.stringify([n,a.left,b.left,a.right,b.right]));
              });
            }""")
        verify_edges()
        page.screenshot(path=tmp_path/'speech-edges.png')
        original.locator('.inlineSentence').last.click()
        page.wait_for_function("!media.seeking && now()===197 && $('subtitle').textContent.includes('第三句')")
        page.evaluate("gotoFrame(175)")
        page.wait_for_function("!media.seeking && !$('subtitle').textContent")
        assert page.locator('.rangeSentence.currentSentence').count()==0
        page.screenshot(path=tmp_path/'speech-pause.png')
        page.evaluate("""()=>{
          const i=testCaption.i,r=d.rows[i],speech=d.segments;
          if(JSON.stringify(intervals[i])!==JSON.stringify(speechCase.interval))throw Error('Changed saved interval');
          r.ids=[0,1];
          const partial=alignedSentences(i);
          if(!partial[0].speech||!partial[1].speech||partial[2].speech)throw Error('Incomplete link');
          r.ids=[0,2];
          const gap=alignedSentences(i);
          if(gap[0].at!==122||gap[1].speech||gap[2].at!==197||gap[2].end!==250)throw Error('Missing middle');
          r.ids=[0,1,2,3];
          d.segments=[speech[0],speech[1],{text:'continued',start:7.1,end:7.6},speech[2]];
          const many=alignedSentences(i);
          if(many[1].at!==149||many[1].end!==183||many[2].at!==197)throw Error('Multiple segments');
          r.timing_edit=3;
          const manual=alignedSentences(i);
          if(manual[0].at!==intervals[i][0]||manual[2].end!==intervals[i][1])throw Error('Manual edges');
          delete r.timing_edit;d.segments=speech;
          r.ids=[];
          if(!alignedSentences(i).every(p=>p.speech))throw Error('Unique speech');
          d.segments=[...speech,{text:'ambiguous',start:6.2,end:7}];
          if(alignedSentences(i)[1].speech)throw Error('Ambiguous speech');
          d.rows[i]=speechCase.row;d.segments=speechCase.segments;
          setRangeEditor(i);gotoFrame(120);
        }""")
        page.wait_for_function("!media.seeking")
        # An unplaced yellow source excerpt stays unplaced when clicked.
        page.evaluate("""()=>{
          const i=d.rows.findIndex(r=>r.source===2),prev=d.rows.findIndex(r=>r.source===1);
          window.yellow={i,prev,rows:d.rows.slice(),times:intervals.slice(),revision:d.revision};
          d.rows[prev]={...d.rows[prev],status:'ready',reason:'',ids:[]};
          d.rows[i]={...d.rows[i],status:'review',human_confirmed:false,timing_edit:null,reason:'待确认',reference_interval:null,ids:[]};
          intervals[prev]=[0,48];intervals[i]=null;
          candidatePreview=null;showState();setRangeEditor(testCaption.i);gotoFrame(80);
          yellow.pair=trackInterval(i);
          const [a,b]=yellow.pair;
          if(a<48||b>120||b<=a||Math.abs(a+b-168)>1)throw Error('Candidate gap '+[a,b]);
        }""")
        page.evaluate('''()=>{
          const lane=document.querySelector('#docRange .rangeLane[data-row="'+yellow.i+'"]');
          if(lane?.dataset.reviewState!=='candidate'||parseFloat(lane.style.top)<30)throw Error('Missing before click');
        }''')
        yellow_link=sheet.locator('[data-sheet-row="3"] [data-cue]').first
        yellow_link.evaluate('el=>{window.testSource=job.rows[2];job.rows[2]={...testSource,in:null,out:null,reference_interval:null}}')
        for start in [10,155]:
            page.evaluate("start=>{window.yellowStart=start;exitCandidate();gotoFrame(start)}",start)
            page.wait_for_function("!media.seeking")
            yellow_link.click()
            page.wait_for_function("!candidatePreview && now()===yellowStart && !media.seeking", timeout=3000)
            page.evaluate("""()=>{
              const lane=document.querySelector('#docRange .rangeLane[data-row="'+yellow.i+'"]');
              if(lane?.dataset.reviewState!=='candidate'||parseFloat(lane.style.top)<30)throw Error('No auxiliary candidate');
              if(intervals[yellow.i]||d.revision!==yellow.revision||!CueTools.pendingCandidate(d.rows[yellow.i]))throw Error('Preview saved');
            }""")
        yellow_link.evaluate('el=>{job.rows[2]=testSource}')
        page.locator('#docRange').scroll_into_view_if_needed()
        page.locator('#docRange').screenshot(path=tmp_path/'yellow-track.png')
        page.screenshot(path=tmp_path/'yellow.png')
        page.evaluate("""()=>{
          exitCandidate();
          d.rows[yellow.prev]={...d.rows[yellow.i],source:1,line:yellow.rows[yellow.prev].line};
          intervals[yellow.prev]=null;
          const first=d.rows.findIndex(r=>r.source===0);
          d.rows[first]={...d.rows[first],status:'ready',human_confirmed:true};
          intervals[first]=[0,10];showState();
          const [a,b]=trackInterval(yellow.prev),[c,e]=trackInterval(yellow.i);
          if(!(10<=a&&a<b&&b<=c&&c<e&&e<=120))throw Error('Candidate order');
          d.rows=yellow.rows;intervals=yellow.times;showState();setRangeEditor(testCaption.i);gotoFrame(120);
        }""")
        page.wait_for_function("!media.seeking")
        page.evaluate("""()=>{
          const saved=testCaption;
          d.rows[saved.i]=saved.row;d.segments=saved.segments;tick();
        }""")
        popup.close()

        header_progress=page.locator('main > header #pictureProgress')
        page.evaluate("""()=>{
          pictureStatus({type:'waiting'});
          pictureStatus({type:'playing'});
        }""")
        page.wait_for_timeout(240)
        assert header_progress.inner_text()==''
        picture_y=page.locator('#stage').bounding_box()['y']
        page.evaluate("pictureStatus({type:'waiting'})")
        page.wait_for_function("document.querySelector('main > header #pictureProgress').textContent==='正在缓冲视频…'")
        assert not page.locator('#pictureNotice').is_visible()
        assert page.locator('#stage').bounding_box()['y']==picture_y
        page.evaluate("""()=>{
          Object.defineProperty(media,'error',{value:{code:3},configurable:true});
          pictureStatus({type:'error'});
          if(!$('pictureNotice').textContent.includes('关联本地'))throw Error('Missing fallback');
          delete media.error;pictureStatus({type:'playing'});
          if(!$('pictureNotice').hidden||$('pictureProgress').textContent)throw Error('Notice persists');
          d.segments=[];tick();
        }""")
        page.evaluate('media.play()')
        page.wait_for_function("media.currentTime>5.2")
        page.evaluate('media.pause()')
        # A new film uses its embedded origin again. The original column is an
        # elapsed cue, while the accepted speech may start several frames later.
        source.update(cues=[dict(text='海岛来信。'+str(i),role='解说',start=f'00:00:{sec:02}:00',end=None,
                                  id='line'+str(i),reel='R1') for i,sec in enumerate([2,5,9])])
        job=service.scr_import.import_project(source)
        job.update(id=JOB,origin='00:59:59:00',scr_relative_source=True,scr_scenario='foreign')
        service.scr_attach_media(job,Path('new.mov'),'f'*64,19,True)
        job.update(scr_analysis='ready',segments=[dict(start=5.5,end=7.0,text='Island.',zh='海岛。')])
        job['rows'][1].update(status='ready',reason='对白语义匹配 · 已对齐原声',ids=[0],
                              **{'in':'01:00:04:12','out':'01:00:06:00'})
        assign()
        data.update(scr_relative_source=True,scr_preview_mp4=True,segment_count=1,matched=1,pending=2)
        page.reload()
        page.wait_for_function('media.videoWidth===320&&media.readyState>=2')
        original=sheet.locator('[data-sheet-row="2"] .sourceTimecode')
        original.click()
        page.wait_for_function("Math.abs(media.currentTime-5.005)<.01 && stamp(now())==='01:00:04:00'")
        page.evaluate('media.play()')
        page.wait_for_function("media.currentTime>5.55 && document.getElementById('subtitle').textContent==='海岛来信。1'")
        page.evaluate('media.pause()')
        assert 'Island.' in page.locator('#speechOverlay').text_content()
        page.evaluate('''()=>{
          const rect=id=>$(id).getBoundingClientRect(),stage=rect('stage');
          if(rect('speechOverlay').bottom>stage.top+stage.height*.4 ||
             rect('subtitle').top<stage.top+stage.height*.6)throw Error('字幕分层');
        }''')
        assert original.inner_text()=='00:00:05:00'
        assert sheet.locator('[data-cue="1"].bookAir').count()>0
        page.screenshot(path=tmp_path/'native-clock.png')
        sheet.locator('[data-sheet-row="3"] .sourceTimecode').click()
        page.wait_for_function("Math.abs(media.currentTime-9.009)<.01 && !media.seeking")
        assert not sheet.locator('[data-cue="1"].bookAir').count()
        # A one-reel assignment must not displace the approved preview, or the local choice.
        assert page.evaluate("media.src.includes('preview=true')")
        page.route('**/shared-media',lambda r:r.fulfill(json=dict(choices=[dict(id='test',kind='video',origin='00:59:59:00',clockLabel='23.976',name='new.mov',available=True,reel=1)])))
        requests.clear()
        page.evaluate('openAssignedPlaylist()')
        assert not any(name=='reel-video' for _,name in requests)
        page.unroute('**/shared-media')
        gaps=page.evaluate("""()=>{
          const buttons=['mediaMenuToggle','download','scrNotify','backProjects'].map(id=>$(id).getBoundingClientRect());
          return buttons.slice(1).map((button,index)=>button.left-buttons[index].right);
        }""")
        assert all(0<=gap<=24 for gap in gaps)
        synthetic_prores(tmp_path/'source.mov',duration=19)
        data.update(scr_preview_mp4=False,fixture_mov=True,missing=True)
        page.reload()
        page.wait_for_function("$('pictureReason').textContent.includes('不可读')")
        data.update(missing=False)
        page.locator('#pictureRetry').click()
        page.wait_for_function("$('pictureReason').textContent.includes('ProRes')",timeout=8000)
        print('synthetic ProRes',page.evaluate("[media.videoWidth,media.videoHeight,media.readyState,media.error?.code]"))
        assert page.locator('#pictureTools').is_visible()
        for width in (1400, 705, 390):
            page.set_viewport_size(dict(width=width,height=880))
            page.screenshot(path=tmp_path/f'picture-{width}.png')
            assert page.evaluate("()=>$('pictureTools').getBoundingClientRect().right<=innerWidth")
        page.locator('#pictureTools').click()
        page.locator('#qcImportDialog').wait_for(state='visible')
        page.screenshot(path=tmp_path/'picture-tools.png')
        page.locator('#closeQC').click()
        data.update(scr_preview_mp4=True,fixture_mov=False)
        page.evaluate('reload()')
        page.wait_for_function("media.videoWidth===320 && !$('pictureNotice').offsetHeight")
        assert page.evaluate("media.src.includes('preview=true')")
        # Both playable native video and a failed request must bypass the encoder.
        data.update(scr_stream_capable=True,fixture_mov=False,scr_preview_mp4=False)
        requests.clear()
        page.set_viewport_size(dict(width=1400,height=880))
        page.route('**/media?*',lambda r:r.fulfill(path=tmp_path/'preview.mp4',content_type='video/mp4'))
        page.reload()
        page.wait_for_function("media.readyState>=2 && media.videoWidth>0")
        assert not any(n in ('picture-info','picture-chunk') for _,n in requests)
        page.evaluate("""()=>{
          for(const code of [1,2]){
            Object.defineProperty(media,'error',{value:{code},configurable:true});
            pictureStatus({type:'error'});
            delete media.error;
          }
          for(const type of ['waiting','stalled'])pictureStatus({type});
        }""")
        assert not any(n in ('picture-info','picture-chunk') for _,n in requests)
        page.unroute('**/media?*')
        data.update(fixture_mov=True,missing=True)
        page.reload()
        page.wait_for_function("$('pictureReason').textContent.includes('不可读')")
        assert not any(n=='picture-chunk' for _,n in requests)
        data.update(missing=False)
        page.locator('#pictureRetry').click()
        page.wait_for_function("pictureStream && media.videoWidth===320 && media.readyState>=2",timeout=9500)
        assert sum(n=='picture-chunk' for _,n in requests)==1
        page.evaluate("""()=>{
           const report=(t,m)=>{window.painted=Math.round(m.mediaTime*24000/1001);media.requestVideoFrameCallback(report)};
           media.requestVideoFrameCallback(report);
        }""")
        for target in (384,383,385,120):
            page.evaluate("n=>gotoFrame(n)",target)
            page.wait_for_function("n=>!media.seeking && window.painted===n && pictureStream.pending===null",arg=target)

        page.wait_for_function("!media.seeking && Math.abs(media.currentTime-5.005)<.002")
        page.screenshot(path=tmp_path/'stream-wide.png')
        page.evaluate('media.play()')
        page.wait_for_function("media.currentTime>6.2&&!media.paused")
        page.evaluate("seekRangeFrame(330,true)")
        page.wait_for_function("media.currentTime>13.76 && !media.seeking && !media.paused")
        page.evaluate("pause()")
        # Replacing dialogue must keep the original ProRes-backed MSE clock and picture.
        import wave
        with wave.open(str(tmp_path/'dub.wav'),'wb') as dub:
            dub.setparams((1,2,16000,0,'NONE','not compressed'))
            dub.writeframes(bytes(19*32000))
        page.route('**/dub.wav',lambda r:r.fulfill(path=tmp_path/'dub.wav',content_type='audio/wav'))
        page.evaluate("""async()=>{
            window.previousMovie=pictureStream;
            const dub=await (await fetch('./dub.wav')).blob();
            qcAssets.audio={kind:'audio',url:URL.createObjectURL(dub),name:'对白'};
            selectQC('audio');gotoFrame(120);run();
        }""")
        for at in [5.1,13.9]:
            if at>10:
                page.evaluate("seekRangeFrame(330,true)")
            page.wait_for_timeout(650)
            print("dub seek",at,page.evaluate("[media.paused,media.currentTime,qcAudio.paused,qcAudio.currentTime,qcAudio.readyState,qcAudio.error?.message,media.readyState,pictureStream.pending,activeQC,document.getElementById('message').textContent]"),flush=True)
            page.wait_for_function("at=>media.currentTime>at && !media.paused && !qcAudio.paused && !qcAudio.seeking && Math.abs(qcAudio.currentTime-media.currentTime)<1/rate",arg=at)
            assert page.evaluate("media.muted && !qcAudio.muted && media.videoWidth===320 && window.previousMovie===pictureStream")
        page.evaluate("pause();selectQC('')")
        assert page.evaluate("qcAudio.paused && !media.muted && window.previousMovie===pictureStream")
        page.set_viewport_size(dict(width=705,height=880))
        page.screenshot(path=tmp_path/'stream-small.png')
        with page.expect_popup() as opened_window:
            page.locator('#openVideoWindow').click()
        separate=opened_window.value
        separate.wait_for_function("document.querySelector('canvas')?.width===320")
        separate.close()
        data.update(scr_preview_mp4=True,fixture_mov=False)
        page.evaluate("reload()")
        page.wait_for_function("!pictureStream && media.src.includes('preview=true') && media.readyState>=2")
        assert not errors
        browser.close()


def test_auto_nas_selection(tmp_path,monkeypatch):
    """Real browser File metadata, isolated read-only server mount and mocked task IAM."""
    play=pytest.importorskip('playwright.sync_api').sync_playwright
    request=Request({'type':'http','headers':[]})
    request.state.author='iam:fiction'
    name='海岛来信_R1.wav'
    media=tmp_path/name
    with wave.open(str(media),'wb') as out:
        out.setparams((1,2,16000,0,'NONE','NONE'))
        out.writeframes(bytes(16000))
    video=tmp_path/'海岛来信_R1.mov'
    video.write_bytes(b'video-metadata-only')
    reel=dict(id='reel',number=1,origin='01:00:00:00',audio='root/'+name,
              audioHash=hashlib.sha256(media.read_bytes()).hexdigest(),video='root/'+video.name,
              videoHash=hashlib.sha256(video.read_bytes()).hexdigest(),
              audioA='root/private.wav',audioAHash='f'*64)
    monkeypatch.setattr(service.scr_workspace,'enabled',lambda:True)
    plan=dict(revision=8,reels=[reel],roles={'reel:audio':['SCR'],'reel:audioA':['QC']})
    monkeypatch.setenv('CUE_SHARED_MEDIA_ROOTS',json.dumps(dict(root=str(tmp_path))))
    monkeypatch.setattr(service,'scr_trial',lambda _:True)
    monkeypatch.setattr(service.scr_workspace,'iam',lambda r,path,*args:plan if path.endswith('/media') else dict(role='editor',project=TASK,has_units=False))
    choices=service.read_shared_scr_media(TASK,request)['choices']
    assert len(choices)==2 and all(c['field']!='audioA' and not {'reference','sha256'}&c.keys() for c in choices)
    picture,sound=choices
    assert sound['size']==media.stat().st_size and sound['modified_ms']==media.stat().st_mtime_ns//1000000
    monkeypatch.setattr(service,'scr_trial',lambda _:False)
    assert all('size' not in c and 'modified_ms' not in c for c in service.read_shared_scr_media(TASK,request)['choices'])
    task=dict(id=TASK,role='owner',name='海岛来信 · 第 1 集',has_units=False,ready=False)
    other=dict(task,id=TASK[:-1]+'4',name='海岛来信 · 第 2 集',unit_kind='episode',parent_id=TASK)
    errors,offers,records,delayed=[],[],[],[]
    settings={'delay':False,'choices':choices}
    pins=[]
    name_on_disk='海岛来信_第01集_中文配音台本_1215修订版.docx'
    picture_slot=dict(key='one:video',label='R1 · 画面',current=3,latest=3,pinned=False,pinRevision=5,
        history=[dict(version=3,folder='INPUT/画面',name='画面_v3.mov'),
                 dict(version=2,folder='INPUT/画面',name='海岛来信_R1_锁画版_原片_1215.mov',note='片尾加长 12 帧。',noteRevision=4),
                 dict(version=1,name='无目录.mov')])
    board=dict(project=TASK,canEdit=True,sections=[dict(key='script',history=[]),picture_slot])
    def route(r):
        path=urlparse(r.request.url).path
        key=path.split('/')[-1]
        if key=='projects':return r.fulfill(json=dict(projects=[task,other],account='test',name='示例管理员'))
        if key=='processing':return r.fulfill(json=dict(ready=task['ready'],job=task.get('job'),state=None))
        if key=='timecode':return r.fulfill(json=dict(id=JOB,revision=4,scenario='foreign',rate='25',origin='01:00:00:00',media_name='旧文件.mov',script_name=settings.get('filename',name_on_disk),script_source='项目台本',script_rows=342,script_revision=7,board_versions=settings.get('can_pin',True)))
        if key=='bulletin':return r.fulfill(json=board)
        if key=='note':
            pins.append(r.request.post_data_json)
            if len(pins)==1:return r.fulfill(status=409,json=dict(detail='公告已变化'))
            picture_slot.update(current=pins[-1]['version'],pinned=pins[-1]['pinned'],pinRevision=picture_slot['pinRevision']+1)
            return r.fulfill(json=board)
        if key=='shared-media':
            if other['id'] in path:return r.fulfill(json=dict(choices=[]))
            if settings['delay']:delayed.append(r);return
            return r.fulfill(json=dict(choices=settings['choices']))
        if key=='imports':return r.fulfill(status=201,json=dict(run='b'*32))
        if key=='import':
            records.append(r.request.post_data_buffer)
            return r.fulfill(status=409,json=dict(detail='共享素材已变化'))
        if key=='b'*32:return r.fulfill(json=dict(state='failed',detail='共享素材已变化'))
        if key=='import-preview':return r.fulfill(json=dict(total=2,kind='timed',before_origin=0))
        if key=='':return r.fulfill(path=TRIAL/'scr-workspace.html')
        if key.endswith(('.css','.js')) and (SITE/key).exists():return r.fulfill(path=TRIAL/key if (TRIAL/key).exists() else SITE/key)
        return r.fulfill(json=dict(scope=dict(project=TASK,director=True,rate='25',origin='00:00:00:00'),items=[],notes={},rows=[],versions=[]))
    with play() as p:
        browser=p.chromium.launch(channel='chrome',headless=True)
        page=browser.new_page(viewport=dict(width=1300,height=830))
        page.set_default_timeout(4000)
        page.on('pageerror',lambda e:errors.append(str(e)))
        page.on('dialog',lambda d:offers.append(d.message) or d.dismiss())
        page.route('**/*',route)
        page.goto('http://fixture.test/?task='+TASK)
        def pick():
            page.locator('#mediaEntry').click()
            page.locator('#importScenario').select_option('original')
            page.locator('#importAudio').set_input_files(media)
        def shared():
            page.locator('#sharedMediaChoices input:checked').wait_for()
            assert '浏览器不上传' in page.locator('#mediaRoute').inner_text()
            assert not page.locator('#importAudio').input_value()
        settings['delay']=True
        pick()
        assert page.locator('#singleSubmit').is_disabled()
        delayed.pop().fulfill(json=dict(choices=choices))
        settings['delay']=False
        shared()
        assert 'undefined' not in page.locator('body').inner_text()
        page.screenshot(path=tmp_path/'auto.png')
        page.locator('#importVideo').set_input_files(video)
        shared()
        assert page.locator('#sharedMediaChoices input').first.is_checked()
        page.locator('#singleSubmit').click()
        page.get_by_text('共享素材已变化',exact=False).first.wait_for()
        assert len(records)==1 and picture['id'].encode() in records[0] and b'filename=' not in records[0]
        for options,msg in [([sound,dict(sound,id='8:two:audio',reel=2)],'多个卷'),
                            ([dict(sound,size=sound['size']+1)],'信息不一致'),
                            ([dict(sound,modified_ms=sound['modified_ms']-10)],'信息不一致'),
                            ([dict(sound,available=False)],'不可读'),([], '未匹配')]:
            settings['choices']=options
            pick()
            page.locator('#mediaRoute').filter(has_text=msg).wait_for()
            assert page.locator('#sharedMediaChoices input:checked').count()==0
            page.locator('#singleSubmit').click()
            assert len(records)==1 and name in offers.pop()
            page.locator('#closeTaskImport').click()
        task.update(ready=True,job=JOB,draft_scenario='foreign')
        settings['choices']=choices
        page.reload()
        page.set_viewport_size(dict(width=390,height=840))
        page.locator('#editScrSettings').click()
        page.locator('#taskImportDialog').wait_for()
        assert page.locator('#flowName').inner_text()=='外语片译制'
        assert page.locator('#flowMode').text_content()=='当前稿件'
        assert page.locator('#importScenario').input_value()=='foreign'
        assert name_on_disk in page.locator('#importScriptName').inner_text()
        assert '导入时项目 v7 · 342 条' in page.locator('#importScriptName').inner_text()
        assert page.locator('#importScriptName').get_attribute('title')==name_on_disk
        assert '旧文件.mov' in page.locator('#importVideoName').inner_text()
        assert '旧文件.mov' not in page.locator('#importScriptName').inner_text()
        assert page.locator('#taskImportDialog h3:visible').all_text_contents()==['播放设置','任务素材','时间码']
        assert page.locator('#importMaterials').evaluate('e=>Boolean(e.querySelector("#importScriptRow").compareDocumentPosition(e.querySelector("#sharedMediaPanel"))&Node.DOCUMENT_POSITION_FOLLOWING)')
        for scheme,w in (('dark',390),('light',1300)):
            page.emulate_media(color_scheme=scheme)
            page.set_viewport_size(dict(width=w,height=840))
            assert page.locator('#singleSubmit').evaluate('e=>e.getBoundingClientRect().bottom<=innerHeight')
            page.screenshot(path=tmp_path/f'material-settings-{scheme}.png')
        page.set_viewport_size(dict(width=390,height=840))
        page.locator('#importAudio').set_input_files(media)
        shared()
        assert page.evaluate('document.querySelector("#taskImportDialog").scrollWidth<=innerWidth')
        page.screenshot(path=tmp_path/'replace.png')
        assert name_on_disk in page.locator('#importScriptName').inner_text()
        def pin(value):
            page.locator('#managePins').click()
            page.locator('#pinVersion').select_option(value)
            assert page.locator('#pinSection option').count()==1 and page.locator('#pinVersion option').count()==3
            page.locator('#pinApply').click()
            assert '协作者' in page.locator('#pinMessage').inner_text()
            assert page.locator('#pinVersion').is_disabled()
        pin('2')
        assert page.evaluate('document.querySelector("#pinDialog").scrollWidth<=innerWidth')
        page.screenshot(path=tmp_path/'pin.png')
        page.locator('#pinCancel').click()
        page.locator('#pinCancel').click()
        assert not pins
        shared()
        pin('2')
        page.locator('#pinApply').click()
        page.locator('#pinMessage').filter(has_text='重新打开核对').wait_for()
        assert not picture_slot['pinned'] and len(pins)==1
        page.locator('#pinCancel').click()
        pin('2')
        page.locator('#pinApply').click()
        page.locator('#pinMessage').filter(has_text='已锁定').wait_for()
        assert len(pins)==2 and pins[-1]==dict(section='one:video',version=2,pinned=True,pinRevision=5,latest=3,revision=4,note='片尾加长 12 帧。')
        page.locator('#pinCancel').click()
        pin('auto')
        assert '锁定 · v2' in page.locator('#pinCurrent').inner_text()
        page.locator('#pinApply').click()
        page.locator('#pinMessage').filter(has_text='恢复跟随最新版本').wait_for()
        page.locator('#pinCancel').click()
        assert len(pins)==3 and not pins[-1]['pinned'] and pins[-1]['pinRevision']==6
        shared()
        page.locator('#singleSubmit').click()
        page.get_by_text('共享素材已变化',exact=False).first.wait_for()
        assert len(records)==2 and sound['id'].encode() in records[1] and b'replace_id' in records[1] and b'filename=' not in records[1]
        page.set_viewport_size(dict(width=1300,height=900))
        page.reload()
        page.locator('#editScrSettings').click()
        page.locator('#managePins').click()
        page.locator('#pinVersion').select_option('2')
        page.screenshot(path=tmp_path/'desktop-pin.png')
        page.locator('#pinCancel').click()
        board['canEdit']=False
        page.locator('#managePins').click()
        page.locator('#pinMessage').filter(has_text='权限').wait_for()
        assert page.locator('#pinApply').is_hidden()
        page.locator('#pinCancel').click()
        board.update(canEdit=True,sections=[])
        page.locator('#managePins').click()
        page.locator('#pinMessage').filter(has_text='暂无可指定').wait_for()
        assert page.locator('#pinApply').is_hidden() and len(pins)==3
        page.locator('#pinCancel').click()
        settings.update(choices=[],filename='',can_pin=False)
        page.reload()
        page.locator('#editScrSettings').click()
        page.locator('#importScriptName').filter(has_text='仅有任务名').wait_for()
        assert page.locator('#managePins').is_hidden()
        assert task['name'] in page.locator('#importScriptName').inner_text()
        page.locator('#sharedMediaStatus').filter(has_text='暂无可用音视频').wait_for()
        page.screenshot(path=tmp_path/'empty.png')
        settings['choices']=choices
        page.locator('#refreshPool').click()
        page.locator('#sharedMediaChoices input').first.check()
        script=tmp_path/'海岛来信_中文台本.docx'
        script.write_bytes(word()[0])
        page.locator('#importScript').set_input_files(script)
        assert page.locator('#sharedMediaChoices input').first.is_checked()
        page.locator('#sharedMediaChoices input').last.check()
        assert script.name in page.locator('#importScriptName').inner_text()
        page.locator('#refreshPool').click()
        page.locator('#sharedMediaChoices input:checked').wait_for()
        assert '更换台本和媒体' in page.locator('#singleSubmit').inner_text()
        page.screenshot(path=tmp_path/'pair.png')
        settings['choices']=[picture]
        page.locator('#refreshPool').click()
        page.locator('#sharedMediaStatus').filter(has_text='原勾选素材已变化').wait_for()
        assert page.locator('#sharedMediaChoices input:checked').count()==0
        page.locator('#sharedMediaChoices input').first.check()
        page.locator('#singleSubmit').click()
        page.get_by_text('共享素材已变化',exact=False).first.wait_for()
        assert picture['id'].encode() in records[-1] and script.name.encode() in records[-1]
        assert b'name="media"' not in records[-1] and records[-1].count(b'filename=')==1
        records.pop()
        settings['choices']=choices
        task.update(ready=False,job=None,workflow={'type':'original','revision':1})
        page.reload()
        page.locator('#batch').click()
        settings['delay']=True
        page.locator('#files').set_input_files(media)
        page.locator('.batchFileTable summary').click()
        target=page.locator('.file-settings select').first
        assert target.input_value()==TASK and page.locator('#submitImport').is_disabled()
        target.select_option(other['id'])
        delayed.pop().fulfill(json=dict(choices=choices))
        page.locator('.file-settings p').filter(has_text='未匹配').wait_for()
        settings['delay']=False
        target.select_option(TASK)
        page.locator('.file-settings p').filter(has_text='已匹配').wait_for()
        nas=page.locator('.file-settings select').nth(2)
        nas.select_option('')
        page.locator('.file-settings p').filter(has_text='本机上传').wait_for()
        page.locator('#submitImport').click()
        assert name in offers.pop() and len(records)==2
        nas.select_option(sound['id'])
        page.screenshot(path=tmp_path/'batch.png')
        page.locator('#submitImport').click()
        page.locator('.batchFileTable').get_by_text('共享素材已变化',exact=False).first.wait_for()
        assert len(records)==3 and sound['id'].encode() in records[2] and b'filename=' not in records[2]
        page.locator('#files').set_input_files(dict(name='第1集.docx',mimeType='application/octet-stream',buffer=word()[0]))
        page.locator('.batchFileTable summary').click()
        page.locator('.file-settings input[type=file]').set_input_files(media)
        page.locator('.file-settings p').filter(has_text='已匹配').wait_for()
        page.locator('#submitImport').click()
        page.locator('.batchFileTable').get_by_text('共享素材已变化',exact=False).first.wait_for()
        assert len(records)==4 and sound['id'].encode() in records[3] and records[3].count(b'filename=')==1 and b'name="media"' not in records[3]
        assert not errors and not offers
        browser.close()


def test_trial_pool_pair_atomic(tmp_path,monkeypatch):
    from starlette.datastructures import UploadFile
    request=Request({'type':'http','headers':[]})
    request.state.author='iam:fixture'
    initial=draft()
    monkeypatch.setenv('CUE_ACCESS_MODE','employee-workspace')
    monkeypatch.setenv('CUE_INGRESS_CLIENT_TLS','1')
    monkeypatch.setenv('SCR_TRIAL_SUBJECT_SHA256',hashlib.sha256(b'iam:fixture').hexdigest())
    monkeypatch.setenv('SCR_TRIAL_MEDIA_ROOTS',json.dumps({'ro':str(tmp_path)}))
    monkeypatch.setattr(service,'STATE',tmp_path)
    monkeypatch.setattr(service,'ROOT',tmp_path/'root')
    (service.ROOT/JOB).mkdir(parents=True)
    initial.update(id=JOB,title='项目名',revision=7,source_format='project',scr_project_source_revision=3)
    (tmp_path/JOB).write_text(json.dumps(initial))
    media=tmp_path/'audio.wav'
    with wave.open(str(media),'wb') as out:
        out.setparams((1,2,16000,0,'NONE','NONE'))
        out.writeframes(bytes(16000*2*10))
    plan=dict(revision=8,reels=[dict(id='one',number=1,origin='00:00:00:00',audio='ro/audio.wav',
        audioHash=hashlib.sha256(media.read_bytes()).hexdigest())],roles={'one:audio':['SCR']})
    scope=dict(role='editor',project=TASK,job=JOB,has_units=False)
    monkeypatch.setattr(service.scr_workspace,'iam',lambda r,path,*args:plan if path.endswith('/media') else scope)
    activity=[]
    monkeypatch.setattr(service.pool,'submit',lambda *args:activity.append(args))
    def submit():
        script=UploadFile(io.BytesIO(word(True)[0]),filename='海岛.docx')
        return service.scr_project_import(TASK,request,script,'25','','','auto','original',None,False,'',JOB,7,'8:one:audio',None)
    view=service.read_scr_timecode(TASK,request)
    assert not view['script_name'] and view['script_source']=='项目台本'
    scope.update(board_versions=True,source_file=dict(name='第1集_1215.docx',revision=5,changed=2))
    view=service.read_scr_timecode(TASK,request)
    assert view['script_name']=='第1集_1215.docx' and view['script_revision']==3 and view['board_versions']
    scope['source_file']['changed']=4
    assert not service.read_scr_timecode(TASK,request)['script_name']
    assert not service.read_shared_scr_media(TASK,request)['choices'][0]['available']
    token=service.scr_features.trial.set(True)
    try:
        assert service.read_shared_scr_media(TASK,request)['choices'][0]['available']
        plan['revision']=9
        with pytest.raises(HTTPException) as err:submit()
        assert err.value.status_code==409 and service.record(JOB)['revision']==7 and not activity
        plan['revision']=8
        assert submit()['analysis']
        job=service.record(JOB)
        assert job['revision']==8 and job['scr_document_asset']['name']=='海岛.docx'
        assert job['scr_media_name']==media.name and job['scr_shared_ref']=='ro/audio.wav'
        assert len(activity)==1 and not list(service.ROOT.rglob('*.wav'))
        assert (tmp_path/(JOB+'.media-before.7')).exists()
    finally:
        service.scr_features.trial.reset(token)
    assert service.shared_media.draft_path(service.ROOT,job)==media.resolve()
    assert service.shared_media.resolve('ro/audio.wav') is None


def test_approved_movie_isolated_native_timeline(tmp_path,monkeypatch):
    movie=tmp_path/'video.mov'
    subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','color=size=48x32:rate=24000/1001',
        '-f','lavfi','-i','anullsrc','-t','24','-timecode','00:59:59:00','-c:v','libx264',
        '-preset','ultrafast','-c:a','pcm_s16le',str(movie)],check=True)
    digest=hashlib.sha256(movie.read_bytes()).hexdigest()
    asset=dict(job=JOB,project=TASK,name='示例_原片.mov',sha256=digest,size=movie.stat().st_size,
        mtime_ns=movie.stat().st_mtime_ns,share='示例',origin='00:59:59:00',clockLabel='23.976 fps',rate='24000/1001')
    request=Request({'type':'http','headers':[]})
    request.state.author='iam:fixture'
    for name,value in dict(CUE_ACCESS_MODE='employee-workspace',CUE_INGRESS_CLIENT_TLS='1',
            SCR_TRIAL_SUBJECT_SHA256=hashlib.sha256(b'iam:fixture').hexdigest(),SCR_TRIAL_MOVIE=json.dumps(asset)).items():
        monkeypatch.setenv(name,value)
    monkeypatch.setattr(service.shared_media,'TRIAL_MOVIE',movie)
    monkeypatch.setattr(service,'STATE',tmp_path)
    monkeypatch.setattr(service,'ROOT',tmp_path/'root')
    (service.ROOT/JOB).mkdir(parents=True)
    initial=service.scr_import.import_project(dict(title='示例',revision=1,
        frame_rate=dict(numerator=25,denominator=1,nominal=25,drop_frame=False),
        cues=[dict(id='line',role='旁白',text='海上。',start='00:00:21:00',end=None,reel='R1')]))
    initial.update(id=JOB,revision=1)
    (tmp_path/JOB).write_text(json.dumps(initial))
    scope=dict(role='editor',project=TASK,job=JOB,has_units=False)
    plan=dict(reels=[],revision=0)
    monkeypatch.setattr(service.scr_workspace,'iam',lambda r,path,*args:plan if path.endswith('/media') else scope)
    queued=[]
    monkeypatch.setattr(service.pool,'submit',lambda *args:queued.append(args))
    def choices(task=TASK):return service.read_shared_scr_media(task,request)['choices']
    def submit(key,scenario=''):return service.scr_project_import(TASK,request,None,'25','','','auto','original',None,False,'',JOB,1,key,None,scenario)
    token=service.scr_features.trial.set(True)
    try:
        option,=choices()
        assert option['available'] and option['relative'] and '01:00:20:00' in option['example']
        assert not set(option)&{'reference','project','job','sha256'}
        assert not choices(TASK[:-1]+'8')
        scope['role']='reader'
        assert not choices()
        scope['role']='editor'
        request.state.author='iam:other'
        assert not choices()
        with pytest.raises(HTTPException):submit(option['id'])
        request.state.author='iam:fixture'
        with pytest.raises(HTTPException):submit('movie:'+'0'*64)
        assert not queued
        with pytest.raises(HTTPException):submit(option['id'],'unknown')
        assert submit(option['id'],'foreign')['analysis'] and len(queued)==1
        job=service.record(JOB)
        assert job['origin']=='00:59:59:00' and job['rate']=='24000/1001'
        assert job['scr_scenario']=='foreign' and job['scr_scenario_explicit']
        assert job['rows'][0]['source_values']['in']=='00:00:21:00'
        assert job['rows'][0]['in']=='01:00:20:00'
        assert service.scr_import.cue_references(job)[0][0]==504
        assert service.shared_media.draft_path(service.ROOT,job)==movie
        assert not list(service.ROOT.rglob('*.mov')) and not choices()
        assert json.loads((tmp_path/(JOB+'.media-before.1')).read_text())==initial
        assert service.media_file(JOB).path==movie
        with pytest.raises(HTTPException):service.media_file(JOB,True)
        cache=tmp_path/'.scr-preview'/(digest+'.mp4')
        cache.parent.mkdir()
        cache.write_bytes(b'proxy')
        assert service.media_file(JOB,True).path==cache
        service.rebase_scr_timecode(job,'00:00:16:00')
        assert service.scr_import.cue_references(job)[0][0]==120
        assert job['rows'][0]['in']=='00:00:21:00'
        service.rebase_scr_timecode(job,'00:00:30:00')
        assert service.scr_import.cue_references(job)[0] is None
        assert 'in' not in job['rows'][0]
        service.rebase_scr_timecode(job,'00:00:16:00')
        assert job['rows'][0]['in']=='00:00:21:00'
        assert job['rows'][0]['source_values']['in']=='00:00:21:00'
    finally:
        service.scr_features.trial.reset(token)
    with pytest.raises(HTTPException):service.media_file(JOB)


def test_review_inline_addresses_preserve_sources():
    importer = service.scr_import
    token = importer.scr_features.trial.set(True)
    try:
        text = '前一句。（32:53）落败的一方（33：02）静静等候。(33:08)问题来了。'
        cue = dict(text=text, role='解说', start='00:32:48:00', end='00:33:16:00', id='a'*32, reel='R1')
        source = dict(title='测试', revision=1, frame_rate=dict(numerator=24000,denominator=1001,drop_frame=False),
                      cues=[cue])
        doc = importer.import_project(source)
        assert doc['lines'] == [text]
        assert [row['in'] for row in doc['rows']] == ['00:32:48:00','00:32:53:00','00:33:02:00','00:33:08:00']
        assert len({row['cue_id'] for row in doc['rows']}) == 4
        for row in doc['rows']:
            assert text[row['a']:row['b']] == row['corrected_text']
            assert row['role'] == '解说'
        for bad in ('句子（轻声）继续','前（32:40）倒序','前（33:03）后（33:01）逆序','前（33:02）','前（33:16）越界','前（32:65）无效'):
            cue['text'] = bad
            assert len(importer.import_project(source)['rows']) == 1
    finally:
        importer.scr_features.trial.reset(token)


def synthetic_prores(path,duration=2):
    subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','testsrc2=size=320x180:rate=24000/1001',
                    '-f','lavfi','-i','sine=duration='+str(duration),'-t',str(duration),'-c:v','prores_ks','-profile:v','0',
                    '-pix_fmt','yuv422p10le','-c:a','pcm_s24le',str(path)],check=True)


def test_scr_picture_probe_uses_authorized_source(tmp_path,monkeypatch):
    request=Request({'type':'http','headers':[]})
    monkeypatch.setattr(service,'scr_trial',lambda _:False)
    with pytest.raises(HTTPException) as denied:service.scr_picture_info(JOB,request)
    assert denied.value.status_code==404
    monkeypatch.setattr(service,'scr_trial',lambda _:True)
    path=tmp_path/'original.mov'
    synthetic_prores(path)
    def selected(key,preview):
        assert key==JOB and not preview
        return service.FileResponse(path)
    monkeypatch.setattr(service,'media_file',selected)
    info=service.scr_picture_info(JOB,request)
    assert info['video'] and info['codec']=='prores' and info['frames']==48 and info['audio']
    path.unlink()
    with pytest.raises(HTTPException) as unavailable:service.scr_picture_info(JOB,request)
    assert unavailable.value.status_code==404


def test_web_split_speech_edges():
    row={'in':'01:00:05:00','out':'01:00:12:00','ids':[0,1],'status':'ready'}
    data=dict(origin='01:00:00:00',rate='24000/1001',rows=[row],segments=[
        dict(text='First',start=5.12,end=6.31),dict(text='Second',start=8.22,end=11.09)])
    token=service.scr_features.trial.set(True)
    try:
        assert service.split_speech_edges(data,row)==[[122,152],[197,266]]
        row['timing_edit']=7
        assert service.split_speech_edges(data,row)==[[120,152],[197,288]]
        data['rows'].append(dict(row,ids=[1]))
        assert service.split_speech_edges(data,row) is None
        data['rows'].pop()
        data['segments'][1]['start']=6.21
        assert service.split_speech_edges(data,row) is None
        assert row['out']=='01:00:12:00'
    finally:
        service.scr_features.trial.reset(token)


@pytest.mark.parametrize('entry',['arrow','popup'])
def test_candidate_approval(tmp_path,entry):
    """Exercise both real UI paths through the review and document writers in memory."""
    play=pytest.importorskip('playwright.sync_api').sync_playwright
    source=dict(title='海岛来信',revision=1,frame_rate=dict(numerator=24000,denominator=1001,drop_frame=False),
        cues=[dict(text=t,role='解说',start=f'00:00:0{s}:00',end=None,id='cue'+str(s),reel='R1')
              for s,t in [(0,'出发。'),(3,'好嘞，祝你顺利，船长！'),(8,'再见。')]])
    source['cues'][-1]['role']='测试角色甲'
    job=service.scr_import.import_project(source)
    job.update(id=JOB,origin='00:00:00:00',scr_relative_source=True)
    service.scr_attach_media(job,Path('test.mov'),'e'*64,12,True)
    job.update(scr_analysis='ready',duration=12,scr_scenario='foreign')
    service.scr_import.anchor_script(job)
    for i,(a,b) in enumerate([(0,1),(3,5),(8,10)]):
        job['rows'][i].update(status='ready',reason='',ids=[],**{'in':f'00:00:{a:02d}:00','out':f'00:00:{b:02d}:00'})
    row=job['rows'][1]
    row.update(status='review',reason='待确认',human_confirmed=False,**{'in':None,'out':None})
    job['segments']=[dict(text='Sure. Good luck. Off you go.',zh='当然。祝你顺利。出发吧。',start=3.4,end=4.8)]
    before=list(job['lines'])
    video=tmp_path/'preview.mp4'
    subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','color=c=teal:size=320x180:rate=24000/1001',
                    '-t','12','-c:v','libx264','-movflags','+faststart',str(video)],check=True)
    writes=[];errors=[]
    def route(r):
        name=urlparse(r.request.url).path.split('/')[-1]
        if r.request.method in ('PUT','PATCH'):
            body=r.request.post_data_json
            writes.append((body['action'],body.get('interval'),body.get('cue_id')))
            with patch.object(service,'record',return_value=job),patch.object(service,'scr_edit_writer',return_value=lambda d:None):
                try:
                    reply=(service.save_document if name=='document' else service.edit)(JOB,body)
                    return r.fulfill(json=reply)
                except HTTPException as exc:
                    errors.append(str(exc.detail))
                    return r.fulfill(status=exc.status_code,json=dict(detail=exc.detail))
        if not name and 'embed=notify' in r.request.url:
            return r.fulfill(content_type='text/html',body=(TRIAL/'scr-workspace.html').read_text().replace(
                '<body>','<body data-workspace-mode="employee">'
                ).replace('<template id="scrCastPlaceholder"></template>',(SITE/'scr-cast-panel.html').read_text()))
        if name=='projects':
            return r.fulfill(json=dict(account='fiction',name='测试账号',projects=[
                dict(id=TASK,name='海岛来信',role='editor',job=JOB,ready=True,has_units=False)]))
        if name=='bulletin':
            return r.fulfill(json=dict(project=TASK,announcement={},sections=[
                dict(key='script',current=1,submitted=None,history=[])
            ],working_assets=[]))
        if name=='document':
            return r.fulfill(content_type='text/html',body=(TRIAL/'document.html').read_text().replace(
                '<template id="scrCastPlaceholder"></template>',(SITE/'scr-cast-panel.html').read_text()
                ).replace('<title>','<meta name="ttd-scr-workspace" content="1"><title>'))
        if name=='json' and '/recording-document/' in r.request.url:
            with patch.object(service.scr_workspace,'enabled',return_value=True):
                document=service.rec_script_document(job,False,'json')
                assert document['sections']
                return r.fulfill(json=document)
        if name=='workspace':
            return r.fulfill(json=dict(service.editor_view(job,True),scr_delivery=dict(project=TASK),scr_role='editor',
                scr_account='fiction',scr_scenario='foreign',scr_analysis='ready',scr_fixed_script=True,scr_preview_mp4=True))
        if name=='media':
            content=video.read_bytes()
            start=int(r.request.headers.get('range','bytes=0-').split('=')[1].split('-')[0])
            return r.fulfill(status=206,body=content[start:],content_type='video/mp4',headers={
                'Accept-Ranges':'bytes','Content-Range':f'bytes {start}-{len(content)-1}/{len(content)}'})
        if name==JOB:return r.fulfill(json=service.review_view(job))
        if name=='source-review':return r.fulfill(path=SITE/'index.html')
        if name.endswith(('.css','.js')):
            asset=TRIAL/name if (TRIAL/name).exists() else SITE/name
            if asset.exists():return r.fulfill(path=asset)
        return r.fulfill(json=dict(scope=dict(project=TASK,director=True),items=[],notes={},rows=[],versions=[]))

    with play() as p:
        browser=p.chromium.launch(channel='chrome',headless=True)
        page=browser.new_page(viewport=dict(width=1400,height=880))
        page.set_default_timeout(5000)
        page.on('pageerror',lambda e:errors.append(str(e)))
        page.route('**/*',route)
        page.goto('http://fixture.test/document#'+JOB)
        page.wait_for_function("media.videoWidth===320 && reviewOpen")
        if entry=='arrow':
            notify=page.get_by_role('button',name='通知协作')
            assert notify.evaluate("(button)=>button.previousElementSibling.id==='download'")
            editor_url=page.url
            notify.click()
            dialog=page.get_by_role('dialog',name='通知协作')
            child=page.frame_locator('#scrNotifyFrame')
            title=child.get_by_text('台本审校交接',exact=True)
            title.wait_for()
            assert dialog.is_visible() and page.url==editor_url
            assert title.evaluate("e=>getComputedStyle(e.parentElement).backgroundColor")=='rgb(0, 111, 101)'
            child.get_by_role('textbox',name='补充说明').fill('测试通知')
            child.get_by_role('button',name='关闭',exact=True).click()
            dialog.wait_for(state='hidden')
            assert notify.evaluate('button=>document.activeElement===button')
        frame=page.frame_locator('iframe[src*="source-review"]')
        mark=frame.locator('#manuscriptText [data-cue="1"]').first
        mark.wait_for()
        preview=frame.get_by_role('button',name='查看片段',exact=True)
        assert preview.count()==0
        # A job from an earlier analysis can retain its old scenario after a task type change.
        page.evaluate("sourceWorkflowType='foreign'")
        mark.evaluate("()=>{job.scr_scenario='video';refreshSourceWorkflow()}")
        assert preview.count()==0
        page.evaluate("sourceWorkflowType='video'")
        mark.evaluate("()=>refreshSourceWorkflow()")
        assert preview.count()>0
        page.evaluate("sourceWorkflowType=''")
        mark.evaluate("()=>{job.scr_scenario='foreign';refreshSourceWorkflow()}")
        assert preview.count()==0
        role=frame.locator('.sourceRoleCell .bookRole').get_by_text('测试角色甲',exact=True)
        for width in (1400,390):
            page.set_viewport_size(dict(width=width,height=880))
            assert role.evaluate('(name)=>name.getClientRects().length')==1
            assert role.evaluate('(name)=>name.parentElement.offsetWidth')<=110
        page.set_viewport_size(dict(width=1400,height=880))
        assert page.locator('#docRange > .railControls .railHeadTools .rangeZoomSlider').is_visible()
        assert page.locator('#docRange .railEditTools #exitCandidate').count()==1
        source_line=frame.locator('#manuscriptText [data-seek-source="2"]')
        source_line.wait_for()
        box=source_line.bounding_box()
        started=perf_counter()
        page.mouse.click(box['x']+box['width']-6,box['y']+box['height']/2)
        page.wait_for_function('!media.seeking && stamp(now())==="00:00:08:00"')
        print('原文空白定位毫秒',round((perf_counter()-started)*1000))
        assert not writes
        lane=page.locator('#docRange .rangeLane[data-row="1"]')
        assert lane.get_attribute('data-review-state')=='candidate'
        pair=page.evaluate("trackInterval(1)")
        assert pair==[81,116], pair
        page.evaluate('''()=>{
          const saved=d.segments;
          d.segments=[...saved,{...saved[0],start:5.2,end:5.9}];arrangeCandidates();
          if(trackInterval(1)[0]===81)throw Error('Repeated translation picked');
          d.segments=saved;arrangeCandidates();
        }''')
        if entry=='popup':
            # The saved IN takes priority over the playhead and the proposed slot.
            mark.evaluate("""el=>{
              window.reportedSource=job.rows[1];
              job.rows[1]={...reportedSource,in:'00:00:06:00',out:'00:00:07:00'};
            }""")
            for start in (20,210):
                page.evaluate("start=>gotoFrame(start)",start)
                page.wait_for_function("!media.seeking")
                mark.click()
                page.wait_for_function('!candidatePreview && !media.seeking && stamp(now())==="00:00:06:00"')
                assert not writes and job['revision']==1
                assert not row.get('in') and not row.get('out')
            mark.evaluate("el=>{job.rows[1]=reportedSource}")
            mark.click()
            page.wait_for_function("!candidatePreview&&!media.seeking")
            assert not writes
            page.screenshot(path=tmp_path/'before.png')
            frame.locator('#bookContext button').filter(has_text='标为台词').click()
        else:
            page.evaluate("gotoFrame(70)")
            page.wait_for_function("!media.seeking && now()===70")
            lane.locator(".rangeBand").hover()
            lane.locator(".rangeBand").focus()
            lane.locator('.approveCue').click()
        try:
            page.wait_for_function("!timelineDrain && d.rows[1].status==='ready'")
            frame.locator('#manuscriptText .bookMatched[data-cue="1"]').first.wait_for()
        finally:
            print(entry,pair,writes,errors,page.locator('#message').text_content())
            page.screenshot(path=tmp_path/'result.png')
        assert writes==[('range',pair,row['cue_id']),('accept_match',None,row['cue_id'])]
        assert not errors and job['lines']==before
        assert lane.get_attribute('data-review-state')=='approved'
        page.reload()
        page.wait_for_function("media.videoWidth===320 && reviewOpen")
        assert lane.get_attribute('data-review-state')=='approved'
        assert page.evaluate('trackInterval(1)')==pair
        page.screenshot(path=tmp_path/'reloaded.png')
        page.set_viewport_size(dict(width=810,height=820))
        page.evaluate('gotoFrame(90)')
        page.wait_for_function('!media.seeking && now()===90')
        assert lane.get_attribute('data-review-state')=='approved'
        page.screenshot(path=tmp_path/'compact.png')
        lane=page.locator('#docRange .rangeAxis')
        before=lane.bounding_box()
        page.evaluate("$('exitCandidate').hidden=false")
        assert lane.bounding_box()==before
        page.evaluate("$('exitCandidate').hidden=true")
        page.locator('#subView').click()
        paper=page.locator('#scheduleDelivery tbody tr').filter(has_text='再见。').first
        paper.wait_for()
        assert page.locator('#scheduleDelivery tbody tr > th').count()==0
        paper_role=paper.locator('td').nth(1)
        assert paper_role.inner_text()=='测试角色甲'
        for width in (1400,390):
            page.set_viewport_size(dict(width=width,height=820))
            assert paper_role.evaluate('''name=>{
              const text=document.createRange();
              text.selectNodeContents(name.querySelector('.paperCell')||name);
              return text.getClientRects().length===1 && name.offsetWidth<=86;
            }''')
            paper_role.click(trial=True)
        page.set_viewport_size(dict(width=810,height=820))
        cell=paper.locator('td').last
        bounds=cell.bounding_box()
        started=perf_counter()
        page.mouse.click(bounds['x']+bounds['width']-4,bounds['y']+bounds['height']/2)
        page.wait_for_function('!media.seeking && stamp(now())==="00:00:08:00"')
        print('交付空白定位毫秒',round((perf_counter()-started)*1000))
        assert paper.get_attribute('aria-current')=='true'
        assert paper.evaluate('(row)=>getComputedStyle(row).backgroundColor')=='rgb(225, 240, 229)'
        assert cell.evaluate("(cell)=>getComputedStyle(cell,'::after').content")=='none'
        page.evaluate('gotoFrame(12)')
        page.wait_for_function("!media.seeking && document.querySelector('#scheduleDelivery tr[aria-current=true]')?.textContent.includes('出发。')")
        assert paper.get_attribute('aria-current') is None
        assert paper.evaluate('(row)=>getComputedStyle(row).backgroundColor')=='rgba(0, 0, 0, 0)'
        page.locator('#docRange .rangeAxis').press('Meta+z')
        page.wait_for_function("!updating && $('message').textContent.startsWith('已撤销')")
        assert writes[-1][0]=='undo'
        page.locator('#docRange .rangeAxis').press('Meta+Shift+z')
        page.wait_for_function("!updating && $('message').textContent==='已重做上一步'")
        assert writes[-1][0]=='redo'

        page.evaluate("""()=>{
          gotoFrame(100);setSelected(1);setRangeEditor(1);
          docRange.zoomAt(160,100,.5);
        }""")
        page.wait_for_function("!media.seeking && now()===100")
        bar=page.locator('#docRange .rangeLane[data-row="1"] .rangeBand')
        rect=bar.bounding_box()
        delta=page.evaluate("12*docRange.lanes.clientWidth/docRange.span")
        x,y=rect['x']+rect['width']/2,rect['y']+rect['height']/2
        time_before,view_before=page.evaluate('[media.currentTime,docRange.lo]')
        page.mouse.move(x,y)
        page.mouse.down()
        page.mouse.move(x+delta,y,steps=8)
        page.wait_for_function("docRange.pointerEditing && docRange.pair[0]===93")
        assert page.evaluate('media.currentTime')==time_before
        assert abs(bar.bounding_box()['x']-rect['x']-delta)<2
        page.mouse.up()
        page.wait_for_function("!docRange.pending && intervals[1][0]===93 && intervals[1][1]===128")
        assert writes[-1]==('range',[93,128],row['cue_id'])
        assert page.evaluate('docRange.lo')==view_before

        page.evaluate("d.rows[1].ids=[0];delete d.rows[1].foreign_align")
        bar.click(button='right')
        menu=page.get_by_role('menu',name='字幕条操作')
        for label in ('对齐原声','改词','拆句','合并','删句','加句','撤销'):
            assert menu.get_by_role('menuitem',name=label).count()==1
        menu.get_by_role('menuitem',name='对齐原声').click()
        page.wait_for_function("!docRange.pending && intervals[1][0]===81 && intervals[1][1]===116")
        assert writes[-1]==('range',pair,row['cue_id'])
        bar.click(button='right')
        menu.get_by_role('menuitem',name='改词',exact=True).click()
        assert page.locator('#trackEditor').is_visible()
        page.locator('#trackEditor .dismiss').click()
        page.locator('#reviewView').click()
        confirmed=frame.locator('#manuscriptText .bookMatched[data-cue="1"]').first
        confirmed.click()
        source_context=frame.locator('#bookContext')
        assert source_context.locator('button').evaluate_all('(buttons)=>buttons.map(b=>b.ariaLabel)')==[
            '改词','拆句','上屏提示','工作备注','移除'
        ]
        source_context.get_by_role('button',name='拆句').click()
        split=frame.get_by_role('dialog').filter(has_text='拆成两句')
        assert split.is_visible()
        split.get_by_role('button',name='取消').click()
        assert not errors
