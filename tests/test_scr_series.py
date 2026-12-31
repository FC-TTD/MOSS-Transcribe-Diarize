"""Isolated SCR dispatch, reel boundary and edit protection tests."""
import json
import subprocess
from copy import deepcopy

import pytest
from fastapi import HTTPException
from starlette.requests import Request
from test_scr_import_context import TASK, JOB, service as svc


@pytest.fixture
def studio(tmp_path, monkeypatch):
    request=Request(dict(type='http',headers=[]))
    request.state.author='iam:fixture'
    scope=dict(project=TASK,job=JOB,role='editor',has_units=False,source_available=True,assigned_picture=True,
        source=dict(title='分卷 中文配音本',revision=4,scenario='foreign',
                    frame_rate=dict(numerator=25,denominator=1,drop_frame=False),cues=[]))
    plan=dict(revision=3,reels=[],roles={})
    for i in (1,2):
        scope['source']['cues'].append(dict(id=str(i),role='旁白',text='你好。',start=f'0{i}:00:01:00',end=f'0{i}:00:02:00',reel=f'R{i}'))
        media=tmp_path/f'R{i}.mov'
        subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','color=black:s=128x128:r=25:d=3',
                        '-f','lavfi','-i','sine=duration=3','-c:v','libx264','-c:a','aac',str(media)],check=True)
        plan['reels'].append(dict(id=str(i),number=6+i,video='Disney/'+media.name,videoHash=svc.shared_media.attribute_key(media),
                                  origin=f'0{i}:00:00:00',clockLabel='25 fps',duration=3))
        plan['roles'][f'{i}:video']=['SCR']
    monkeypatch.setenv('CUE_SHARED_MEDIA_ROOTS',json.dumps(dict(Disney=str(tmp_path))))
    monkeypatch.setenv('SCR_AUTO_ASSIGNMENT','1')
    monkeypatch.setattr(svc,'STATE',tmp_path)
    monkeypatch.setattr(svc,'ROOT',tmp_path/'jobs')
    svc.ROOT.mkdir()
    monkeypatch.setattr(svc,'scr_trial',lambda _:True)
    monkeypatch.setattr(svc.scr_workspace,'enabled',lambda:True)
    monkeypatch.setattr(svc.scr_workspace,'iam',lambda r,path,*args:plan if path.endswith('/media') else scope)
    calls=[]
    monkeypatch.setattr(svc.pool,'submit',lambda *args:calls.append(args))
    queue=svc.scr_batch.Dispatch(tmp_path/'queue.db',svc.dispatch_episode)
    monkeypatch.setattr(queue,'wake',lambda:None)
    monkeypatch.setattr(svc,'episode_dispatch',queue)
    token=svc.scr_features.trial.set(True)
    try:
        yield request,scope,plan,queue,calls
    finally:
        svc.scr_features.trial.reset(token)


def test_old_project_explicit_open_auto_once_and_two_reels(studio,monkeypatch):
    req,scope,plan,q,calls=studio
    state=svc.scr_processing_view(TASK,req)
    assert state['auto_match'] and state['reel_set']=='3:reels' and not q.status(req.state.author)
    assert svc.auto_match_on_open(TASK,req)['state']=='waiting'
    assert svc.start_project_match(TASK,req)['state']=='existing'
    assert q.step() and not q.step()
    assert q.status(req.state.author)[TASK]['state']=='sent',q.status(req.state.author)
    d=svc.record(JOB)
    assert [v['offset'] for v in d['scr_reel_sources']]==[0,3600] and len(calls)==1
    assert d['duration']==3603
    monkeypatch.setattr(svc.scr_reel,'transcribe_chunks',lambda *a:[dict(id='x',start=1,end=2,text='Hello',zh='你好')])
    monkeypatch.setattr(svc.scr_reel,'translate',lambda *a:None)
    chunks=[]
    def align(lines,segments,*args,**kw):
        chunks.append((len(lines),[v['reel'] for v in segments]))
        return [dict(line=0,ids=[0],status='ready',reason='fixture')]
    monkeypatch.setattr(svc,'align',align)
    svc.process_scr_media(JOB)
    out=svc.record(JOB)
    assert chunks==[(1,['R1']),(1,['R2'])]
    assert out['scr_analysis']=='ready',out.get('scr_analysis_message')
    assert [r['ids'] for r in out['rows']]==[[0],[1]]
    assert [r['source_values'] for r in d['rows']]==[r['source_values'] for r in out['rows']]
    assert svc.auto_match_on_open(TASK,req)['state']=='skipped'
    assert not list(svc.ROOT.rglob('*.mov'))


def test_stop_on_cancel_or_ambiguity(studio):
    req,scope,plan,q,calls=studio
    svc.open_shared_script(TASK,req)
    plan['roles']['2:video']=['QC']
    assert not svc.scr_processing_view(TASK,req).get('auto_match')
    plan['roles']['2:video']=['SCR']
    assert svc.auto_match_on_open(TASK,req)['state']=='waiting'
    ticket=q.status(req.state.author)[TASK]['ticket']
    q.control(req.state.author,TASK,ticket,'cancel')
    assert svc.auto_match_on_open(TASK,req)['state']=='skipped'
    assert not q.step() and not calls


def test_manual_protection_and_wrong_revision(studio):
    req,scope,plan,q,calls=studio
    svc.open_shared_script(TASK,req)
    d=svc.record(JOB)
    d['rows'][0]['human_confirmed']=True
    svc.save(d)
    assert svc.auto_match_on_open(TASK,req)['state']=='skipped'
    assert svc.start_project_match(TASK,req)['state']=='waiting'
    plan['revision']+=1
    assert q.step() and not calls
    assert svc.record(JOB)['rows']==d['rows']


def test_same_cut_explicit_keep_and_duration_guard(studio):
    req,scope,plan,q,calls=studio
    scope['source']['cues'].pop()
    plan['reels'].pop()
    assert svc.auto_match_on_open(TASK,req)['state']=='waiting'
    assert q.step()
    d=svc.record(JOB)
    d.update(scr_analysis='ready',segments=[dict(text='Hello',start=1,end=2)])
    d['rows'][0].update(human_confirmed=True,ids=[0])
    svc.save(d)
    file=svc.STATE/'R2.mov'
    plan['reels'][0].update(video='Disney/R2.mov',videoHash=svc.shared_media.attribute_key(file))
    def replace():
        return svc.replace_scr_media(req,svc.scr_import_scope(TASK),None,JOB,d['revision'],d['origin'],
                  lambda *args,**kw:None,shared_media_id='3:1:video',same_cut=True)
    original=deepcopy(svc.record(JOB))
    d['duration']+=1
    svc.save(d)
    with pytest.raises(HTTPException):replace()
    svc.save(original)
    assert not replace()['analysis']
    result=svc.record(JOB)
    assert result['rows']==original['rows'] and result['segments']==original['segments'] and len(calls)==1


def test_zero_links_uses_transcript_in_candidate_only(studio):
    req,scope,plan,q,calls=studio
    scope['source']['cues'].pop()
    plan['reels'].pop()
    svc.open_shared_script(TASK,req)
    d=svc.record(JOB)
    svc.scr_attach_media(d,svc.STATE/'R1.mov',plan['reels'][0]['videoHash'],3,False)
    d.update(scr_analysis='ready',scr_shared_ref='Disney/R1.mov',revision=4,
             segments=[dict(start=1,end=2,text='Hello')])
    svc.save(d)
    before=(svc.STATE/JOB).read_bytes()
    assert svc.scr_processing_view(TASK,req)['auto_match']
    assert svc.auto_match_on_open(TASK,req)['state']=='waiting'
    assert q.step()
    assert q.status(req.state.author)[TASK]['state']=='sent',q.status(req.state.author)
    assert (svc.STATE/JOB).read_bytes()==before
    candidate=svc.scr_revision.proposal(svc.proposal_path(JOB))
    assert candidate['scr_reuse'] and candidate['segments']==d['segments'] and len(calls)==1
    assert svc.auto_match_on_open(TASK,req)['state']=='skipped'


def test_permission_confirmed_and_old_digest_do_not_read_whole_movie(studio,monkeypatch):
    req,scope,plan,q,calls=studio
    scope['role']='reader'
    assert svc.auto_match_on_open(TASK,req)['state']=='skipped'
    scope['role']='editor'
    svc.open_shared_script(TASK,req)
    d=svc.record(JOB)
    d['scr_confirmed']={'revision':1}
    svc.save(d)
    assert svc.auto_match_on_open(TASK,req)['state']=='skipped'
    plan['reels'][0]['videoHash']='a'*64
    asset=next(svc.shared_media.choices(plan))
    from pathlib import Path
    def no_read(*a,**kw):
        raise AssertionError('unexpected media read')
    monkeypatch.setattr(Path,'open',no_read)
    assert svc.shared_media.verify(asset,lambda:None).name=='R1.mov'
    assert asset['sha256'].startswith('m1-')


def test_browser_opens_only_selected_and_shows_reel_progress(tmp_path):
    from urllib.parse import urlparse
    from test_scr_import_context import TRIAL, SITE
    play=pytest.importorskip('playwright.sync_api').sync_playwright
    parent=dict(id=TASK[:-1]+'2',role='owner',name='隔离样片',has_units=True,ready=False)
    task=dict(id=TASK,role='editor',name='分卷审校',ready=True,job=JOB,has_units=False,source_available=True,
              parent_id=parent['id'],unit_kind='episode')
    second=dict(task,id=TASK[:-1]+'4',name='另一集')
    writes=[]
    errors=[]
    def route(r):
        path=urlparse(r.request.url).path
        key=path.split('/')[-1]
        if r.request.method!='GET':
            writes.append(path)
        if key=='projects':
            return r.fulfill(json=dict(projects=[parent,task,second],account='test',name='示例',server_queue=True))
        if key=='bulletin':
            return r.fulfill(json=dict(project=TASK,announcement=dict(note='请核对各卷首帧'),
                                       sections=[dict(key='picture',label='R1 · 画面',current=1,
                                            history=[dict(version=1,name='示例_R1.mov',folder='INPUT/画面')])]))
        if key=='auto-match':
            return r.fulfill(json=dict(state='waiting'))
        if key=='processing':
            if not writes or TASK not in path:
                return r.fulfill(json=dict(ready=True,job=JOB,revision=1,match_available=True,auto_match=True,media=False))
            return r.fulfill(json=dict(ready=True,job=JOB,revision=2,media=True,scr_analysis='transcribing',
                                scr_analysis_phase='transcribe',scr_analysis_message='第 2/3 卷 · MOSS 识别原声 · 1/6 段'))
        if not key:
            return r.fulfill(path=TRIAL/'scr-workspace.html')
        if key.endswith(('.css','.js')) and (SITE/key).exists():
            return r.fulfill(path=TRIAL/key if (TRIAL/key).exists() else SITE/key)
        return r.fulfill(json=dict(scope=dict(project=TASK,director=True,rate='25',origin='01:00:00:00'),items=[],notes={},rows=[],versions=[]))
    with play() as p:
        browser=p.chromium.launch(channel='chrome',headless=True)
        page=browser.new_page(viewport=dict(width=1360,height=840))
        page.set_default_timeout(6500)
        page.on('pageerror',lambda e:errors.append(str(e)))
        page.route('**/*',route)
        page.goto('http://fixture.test/?task='+TASK)
        page.locator('#taskProgress').filter(has_text='第 2/3 卷').wait_for()
        page.locator('#reviewSummary').filter(has_text='待导入对白轨').wait_for()
        page.locator('#taskBoardSummary').filter(has_text='核对各卷').wait_for()
        for width in (1360,390):
            page.set_viewport_size(dict(width=width,height=840))
            assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
            page.screenshot(path=tmp_path/f'automatch-{width}.png',full_page=True)
        assert len(writes)==1 and writes[0].endswith(TASK+'/auto-match') and not errors
        browser.close()
