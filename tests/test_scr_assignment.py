"""Exercise the task detail and clock controls without customer files or live writes."""
from urllib.parse import urlparse

import pytest
from fastapi import HTTPException
from test_scr_import_context import SITE, TRIAL, TASK, JOB, service, draft


def test_clock_modes(tmp_path,monkeypatch):
    d=draft()
    service.scr_attach_media(d,tmp_path/'a.mov','a'*64,200,False)
    d.update(origin='00:59:59:00',rate='24000/1001',revision=2)
    d['rows'][0]['source_values']['in']='00:00:35:00'
    d['rows'][1]['source_values']['in']='00:00:45:00'
    monkeypatch.setattr(service,'STATE',tmp_path)
    monkeypatch.setattr(service,'scr_trial',lambda r:True)
    monkeypatch.setattr(service.scr_workspace,'enabled',lambda:True)
    monkeypatch.setattr(service.scr_workspace,'iam',lambda *a:dict(job=JOB,role='editor'))
    service.save(d)
    token=service.scr_features.trial.set(True)
    def read():
        return service.read_scr_timecode(TASK,None)
    def change(mode,zero,origin=d['origin']):
        service.save_scr_timecode(TASK,None,dict(id=JOB,revision=read()['revision'],origin=origin,
                                                sheet_zero=zero,clock_mode=mode))
        assert read()['clock_mode']==mode and read()['sheet_zero']==zero
        assert service.record(JOB)['rows'][0]['source_values']['in']=='00:00:35:00'
    try:
        assert read()['clock_mode']=='picture'
        change('offset','00:00:30:00')
        assert service.scr_import.source_intervals(service.record(JOB))[0][0]==120
        change('playback','00:00:00:00')
        assert service.scr_import.source_intervals(service.record(JOB))[0][0]==840
        with pytest.raises(HTTPException):change('picture','00:00:12:00')
        assert read()['clock_mode']=='playback'
        change('picture','00:59:59:00')
    finally:
        service.scr_features.trial.reset(token)


def test_assigned_script(tmp_path):
    play=pytest.importorskip('playwright.sync_api').sync_playwright
    task=dict(id=TASK,role='editor',name='海岛来信 · 第 1 集',has_units=False,ready=False,source_available=True)
    parent=dict(id=TASK[:-1]+'2',role='owner',name='海岛来信',has_units=True,ready=False)
    task.update(parent_id=parent['id'],unit_kind='episode')
    second=dict(task,id=TASK[:-1]+'4',name='海岛来信 · 第 2 集',role='reader')
    pic=dict(id='1:demo:video',kind='video',available=True,field='video',reel=1,
             name='海岛来信_R1.mov',clockLabel='23.976 fps',origin='00:59:59:00')
    settings=dict(id=JOB,revision=1,scenario='foreign',script_clock=True,sheet_zero=pic['origin'],
                  script_name='海岛来信_中文台本_v3.docx',rate='24000/1001',origin=pic['origin'])
    writes,errors,forms,patches=[],[],[],[]
    def route(r):
        path=urlparse(r.request.url).path
        key=path.split('/')[-1]
        pid=TASK if TASK in path else second['id']
        if r.request.method!='GET':writes.append(key)
        if key=='projects':return r.fulfill(json=dict(projects=[parent,task,second],account='test',name='示例编辑'))
        if key=='processing':
            if task['ready'] and pid==TASK:return r.fulfill(json=dict(ready=True,job=JOB,revision=1,media=False))
            return r.fulfill(json=dict(ready=False,state=None))
        if key=='bulletin':
            return r.fulfill(json=dict(project=pid,announcement=dict(note='片尾加长 12 帧，请重新对位。' if pid==TASK else '仅第二集'),
                                       sections=[dict(key='picture',label='R1 · 画面',current=2,
                                                      history=[dict(version=2,name=pic['name'],folder='INPUT/画面')])]))
        if key=='open':
            task.update(ready=True,job=JOB)
            return r.fulfill(json=dict(job=JOB))
        if key=='timecode':
            if r.request.method=='PATCH':patches.append(r.request.post_data_json)
            return r.fulfill(json=settings)
        if key=='shared-media':return r.fulfill(json=dict(choices=[pic],script_name=settings['script_name']))
        if key=='imports':return r.fulfill(status=201,json=dict(run='b'*32))
        if key=='import':
            forms.append(r.request.post_data_buffer)
            return r.fulfill(status=409,json=dict(detail='共享素材已变化，请重新核对'))
        if key=='b'*32:return r.fulfill(json=dict(state='failed',detail='共享素材已变化'))
        if not key:return r.fulfill(path=TRIAL/'scr-workspace.html')
        if key.endswith(('.css','.js')) and (SITE/key).exists():
            return r.fulfill(path=TRIAL/key if (TRIAL/key).exists() else SITE/key)
        return r.fulfill(json=dict(scope=dict(project=pid,director=True,rate='25',origin=pic['origin']),items=[],notes={},rows=[],versions=[]))
    with play() as p:
        browser=p.chromium.launch(channel='chrome',headless=True)
        page=browser.new_page(viewport=dict(width=1360,height=840))
        page.set_default_timeout(4600)
        page.on('pageerror',lambda e:errors.append(str(e)) or print(e))
        page.route('**/*',route)
        page.goto('http://fixture.test/?task='+TASK)
        page.locator('#taskBoardSummary').filter(has_text='片尾加长').wait_for()
        page.locator('#taskProgress').filter(has_text='已就绪').wait_for()
        assert not page.locator('#scriptSubtask #viewBoard').count()
        page.locator('#reviewSummary').filter(has_text='待导入对白轨').wait_for()
        page.screenshot(path=tmp_path/'tasks.png')
        page.set_viewport_size(dict(width=390,height=844))
        page.screenshot(path=tmp_path/'tasks-mobile.png',full_page=True)
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        page.set_viewport_size(dict(width=1360,height=840))
        page.locator('#tasks button').filter(has_text='第 2 集').click()
        page.locator('#taskBoardSummary').filter(has_text='仅第二集').wait_for()
        assert not page.locator('#mediaEntry').is_visible()
        page.locator('#tasks button').filter(has_text='第 1 集').click()
        page.locator('#mediaEntry').click()
        page.locator('#sharedMediaChoices input').check()
        assert settings['script_name'] in page.locator('#importScriptName').inner_text()
        page.screenshot(path=tmp_path/'assign.png')
        page.locator('#closeTaskImport').click()
        assert not writes
        page.locator('#mediaEntry').click()
        page.locator('#sharedMediaChoices input').check()
        page.locator('#importScenario').select_option('foreign')
        page.locator('#singleSubmit').click()
        page.wait_for_function("document.querySelector('#importRuns').textContent.includes('已变化')")
        assert writes.count('open')==len(forms)==1
        assert b'filename=' not in forms[0] and JOB.encode() in forms[0] and b'1:demo:video' in forms[0] and b'foreign' in forms[0]
        page.reload()
        page.locator('#editScrSettings').click()
        page.locator('#sharedMediaChoices input').wait_for()
        page.screenshot(path=tmp_path/'picture.png')
        assert page.locator('#clockMode').input_value()=='picture'
        assert not page.locator('#sheetZero').is_visible()
        page.locator('#singleStart').fill('01:00:00:00')
        assert page.locator('#sheetZero').input_value()=='01:00:00:00'
        page.locator('#clockMode').select_option('playback')
        assert page.locator('#sheetZero').input_value()=='00:00:00:00'
        page.locator('#clockMode').select_option('offset')
        page.locator('#sheetZero').fill('00:00:30:00')
        page.locator('#clockMode').select_option('picture')
        page.locator('#clockMode').select_option('offset')
        assert page.locator('#sheetZero').input_value()=='00:00:30:00'
        page.set_viewport_size(dict(width=390,height=844))
        page.emulate_media(color_scheme='dark')
        page.screenshot(path=tmp_path/'clock.png')
        page.get_by_role('button',name='关联本地视频说明').click()
        assert page.locator('#playbackHelp').is_visible()
        page.keyboard.press('Escape')
        assert page.locator('#singleImport').is_visible()
        assert page.locator('#singleImport').evaluate('el=>el.scrollWidth<=el.clientWidth+1')
        page.locator('#singleSubmit').click()
        page.locator('#singleImport').wait_for(state='hidden')
        assert patches==[dict(id=JOB,revision=1,origin='01:00:00:00',sheet_zero='00:00:30:00',clock_mode='offset')]
        assert not errors
        browser.close()


def test_first_assignment_and_changed_picture(tmp_path,monkeypatch):
    """Use an actual local share fixture and hold the worker queue."""
    import hashlib
    import json
    import wave
    from starlette.requests import Request
    request=Request(dict(type='http',headers=[]))
    request.state.author='iam:fixture'
    scope=dict(project=TASK,job=JOB,role='editor',has_units=False,source_available=True,
               source_file=dict(name='海岛来信.docx'),
               source=dict(title='海岛来信',revision=4,frame_rate=dict(numerator=25,denominator=1,drop_frame=False),
                           cues=[dict(id='line',role='旁白',text='海上。',start='00:00:03:00',end=None,reel='R1')]))
    plan=dict(reels=[],revision=1,roles={})
    for i in (1,2):
        media=tmp_path/f'R{i}.wav'
        with wave.open(str(media),'wb') as w:
            w.setparams((1,2,16000,0,'NONE','NONE'))
            w.writeframes(bytes(16000*2*(6+i)))
        plan['reels'].append(dict(id=f'fixture{i}',number=i,origin='00:00:00:00',video=None,
                                audio='root/'+media.name,audioHash=hashlib.sha256(media.read_bytes()).hexdigest()))
        plan['roles'][f'fixture{i}:audio']=['SCR']
    monkeypatch.setenv('CUE_SHARED_MEDIA_ROOTS',json.dumps(dict(root=str(tmp_path))))
    monkeypatch.setattr(service,'STATE',tmp_path)
    monkeypatch.setattr(service,'ROOT',tmp_path/'jobs')
    service.ROOT.mkdir()
    monkeypatch.setattr(service,'scr_trial',lambda _:True)
    monkeypatch.setattr(service.scr_workspace,'enabled',lambda:True)
    monkeypatch.setattr(service.scr_workspace,'iam',lambda r,path,*args:plan if path.endswith('/media') else scope)
    queued=[]
    monkeypatch.setattr(service.pool,'submit',lambda *args:queued.append(args))
    def assign(i):
        return service.replace_scr_media(request,service.scr_import_scope(TASK),None,JOB,service.record(JOB)['revision'],
                                         '00:00:00:00',lambda **kw:None,
                                         shared_media_id=pool['choices'][i]['id'],scenario='foreign')
    token=service.scr_features.trial.set(True)
    try:
        pool=service.read_shared_scr_media(TASK,request)
        assert pool['script_name']=='海岛来信.docx' and not (tmp_path/JOB).exists()
        assert service.open_shared_script(TASK,request)['job']==JOB
        assert assign(0)['analysis'] and len(queued)==1
        saved=service.record(JOB)
        assert saved['scr_source_filename']=='海岛来信.docx' and saved['scr_shared_ref']=='root/R1.wav'
        assert saved['rows'][0]['source_values']['in']=='00:00:03:00'
        saved.update(scr_analysis='failed',scr_sheet_zero=25,scr_clock_mode='offset')
        service.save(saved)
        candidate=[]
        monkeypatch.setattr(service,'stage_scr',lambda old,new,why:candidate.append(new))
        assert assign(1)['candidate']
        assert 'scr_sheet_zero' not in candidate[0] and 'scr_clock_mode' not in candidate[0]
        assert service.record(JOB)['scr_sheet_zero']==25
        assert not list(service.ROOT.rglob('*.wav'))
    finally:
        service.scr_features.trial.reset(token)


def test_employee_release_is_not_movie_authorization(monkeypatch):
    from types import SimpleNamespace
    import hashlib
    req = SimpleNamespace(state=SimpleNamespace(author='iam:editor'))
    monkeypatch.setenv('SCR_WORKSPACE_RELEASE', '0.10.35')
    monkeypatch.setenv('SCR_TRIAL_SUBJECT_SHA256', hashlib.sha256(b'iam:owner').hexdigest())
    monkeypatch.setattr(service.cue_access, 'employee_gateway_tls', lambda: True)
    assert service.scr_trial(req) and not service.scr_private_subject(req)
    token = service.scr_features.trial.set(True)
    try:
        assert not service.scr_features.private_enabled()
    finally:
        service.scr_features.trial.reset(token)
    req.state.author = 'iam:owner'
    assert service.scr_private_subject(req)
    req.state.author = 'iam:'
    assert not service.scr_trial(req)
    req.state.author = 'iam:editor'
    monkeypatch.setattr(service.cue_access, 'employee_gateway_tls', lambda: False)
    assert not service.scr_trial(req)
