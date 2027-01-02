"""Task-local progress, NAS reference and server queue with fictional episodes."""
from pathlib import Path
from urllib.parse import urlparse

import pytest

SITE = Path(__file__).resolve().parents[1]/'dialogue_cue'/'site'
TRIAL = SITE/'trial21412'


def test_episode_queue(tmp_path):
    play = pytest.importorskip('playwright.sync_api').sync_playwright
    root = dict(id='00000000-0000-0000-0000-000000000000', name='海岛来信', role='owner', has_units=True)
    tasks = [dict(id=root['id'][:-1]+str(i), name=f'海岛来信 · 第 {i} 集', unit_kind='episode',
                  parent_id=root['id'], role='editor', ready=True, job=str(i)*32) for i in range(1, 10)]
    tasks[4].update(role='reader')
    tasks[5].update(submitted=3)
    tasks[8].update(source_available=True, ready=False, job=None)
    states = {t['id']: dict(ready=t['ready'], job=t['job'], revision=3, media=i in (1,2,3,4,8),
                            cues=201, segments=0, scr_analysis='off') for i,t in enumerate(tasks,1)}
    states[tasks[0]['id']].update(scr_analysis='transcribing', scr_analysis_phase='transcribe',
                                  scr_analysis_message='MOSS 识别原声 · 3/31 段')
    states[tasks[7]['id']].update(scr_analysis='ready',segments=100)
    writes, errors, pending = [], [], []

    def serve(route):
        req = route.request
        path = urlparse(req.url).path
        name = path.split('/')[-1]
        if not name:
            return route.fulfill(path=TRIAL/'scr-workspace.html')
        if name.endswith(('.css','.js')):
            return route.fulfill(path=TRIAL/name if (TRIAL/name).exists() else SITE/name)
        if name=='projects':
            return route.fulfill(json=dict(projects=[root,*tasks],name='试用',account='fake'))
        key = path.split('/')[-2]
        if req.method!='GET':
            writes.append((key,name))
        if name=='dialogue-analysis':
            if key=='2'*32:
                return route.fulfill(status=409,json=dict(detail='台本已更新，请重新核对'))
            states[tasks[int(key[0])-1]['id']].update(scr_analysis='queued')
            return route.fulfill(json=dict(scr_analysis='queued'))
        if name=='processing':
            return route.fulfill(json=states[key])
        if name=='timecode':
            return route.fulfill(json=dict(id=states[key]['job'], revision=3, scenario='original',rate='25',
                origin='00:59:59:00', media_name='已关联.mov' if states[key]['media'] else ''))
        if name=='shared-media':
            return route.fulfill(json=dict(choices=[dict(name='海岛来信_第9集.mov',id='registered-video',available=True,
                   field='video',reel=1,clockLabel='25 fps')] if key.endswith('9') else []))
        if name=='open':
            states[key].update(ready=True, job='9'*32)
            tasks[8].update(ready=True, job='9'*32)
            return route.fulfill(json=dict(job='9'*32))
        if name=='imports':
            return route.fulfill(status=201,json=dict(run='f'*32))
        if name=='import':
            assert b'registered-video' in req.post_data_buffer and b'filename=' not in req.post_data_buffer
            pending.append(route)
            return
        if name=='f'*32:
            return route.fulfill(json=dict(state='preparing'))
        if name=='cancel':
            return route.fulfill(json=dict(state='cancelled'))
        return route.fulfill(json=dict(items=[],scope={},notes={},rows=[],versions=[]))

    with play() as p:
        browser=p.chromium.launch(channel='chrome',headless=True)
        page=browser.new_page(viewport=dict(width=1350,height=850),color_scheme='dark')
        page.set_default_timeout(5000)
        page.on('pageerror',lambda e:errors.append(str(e)))
        page.route('**/*',serve)
        page.goto('https://fixture.test/?task='+tasks[0]['id'])
        def status(text):
            page.locator('#taskMessage').filter(has_text=text).wait_for()
        status('第 3 / 31 段')
        queued,stalled=page.evaluate('''()=>{
          const state={job:'wait-case',media:true,scr_scenario:'video',scr_analysis_at:Date.now()/1000-130};
          return [taskSummary({...state,scr_analysis:'queued'}),
                  taskSummary({...state,scr_analysis:'transcribing',scr_analysis_phase:'transcribe'})];
        }''')
        assert '已排队' in queued and '可关闭页面' in queued and '分钟' in queued
        assert '歌词' in stalled and '已等待' in stalled and '无需重复提交' in stalled and '预计' not in stalled
        assert page.locator('#scriptSubtask #taskProgress:visible').count()==1
        assert page.locator('.import-run').count()==0
        assert '预计还需' in page.evaluate("""()=>{
          const saved=Date.now;let time=0;Date.now=()=>time;
          try{
            let message;
            for(const step of [1,2,3]){
              time+=30000;
              message=analysisProgress({job:'x',scr_analysis_phase:'transcribe',scr_analysis_message:step+'/12 段'});
            }
            return message;
          } finally {Date.now=saved}
        }""")
        assert page.locator('#episodes').is_hidden()
        page.locator('#batch').click()
        page.locator('#episodes').click()
        page.locator('#allEpisodes:enabled').wait_for()
        assert not writes
        assert page.locator('#episodeList input:enabled').count()==4
        page.locator('#allEpisodes').check()
        page.screenshot(path=tmp_path/'episodes.png')
        page.set_viewport_size(dict(width=390,height=810))
        assert page.locator('#episodeDialog').evaluate('e=>e.scrollWidth<=e.clientWidth')
        page.screenshot(path=tmp_path/'episodes-mobile.png')
        page.locator('#submitEpisodes').click()
        status('台本已更新')
        page.locator('#tasks button').filter(has_text='第 3 集').click()
        status('已排队')
        page.locator('#tasks button').filter(has_text='第 9 集').click()
        status('校验 NAS')
        page.locator('#taskAction').scroll_into_view_if_needed()
        page.screenshot(path=tmp_path/'progress-mobile.png')
        page.set_viewport_size(dict(width=1350,height=850))
        page.screenshot(path=tmp_path/'progress.png')
        assert page.locator('#taskAction:visible').count()==1
        assert page.get_by_text('正在校验 NAS 素材',exact=False).count()==1
        page.locator('#taskAction').click()
        status('已取消')
        assert sorted(k for k,n in writes if n=='dialogue-analysis')==[str(i)*32 for i in (2,3,4)]
        assert [k for k,n in writes if n=='open']==[tasks[8]['id']]
        assert len(pending)==1
        page.locator('#tasks button').filter(has_text='第 1 集').click()
        status('正在识别对白')
        assert page.locator('#taskAction').is_hidden()
        page.reload()
        page.locator('#tasks button').filter(has_text='第 4 集').click()
        status('已排队')
        assert not errors
        browser.close()


def test_dispatched_progress_and_review(tmp_path):
    play=pytest.importorskip('playwright.sync_api').sync_playwright
    root=dict(id='00000000-0000-0000-0000-000000000000',name='海岛来信',role='owner',has_units=True)
    tasks=[dict(id=root['id'][:-1]+str(i),name=f'海岛来信 · 第 {i} 集',unit_kind='episode',
                parent_id=root['id'],role='editor',ready=True,job=str(i)*32) for i in range(1,4)]
    sent=[]
    reviewed=[]
    state=dict(ready=True,revision=2,media=True,cues=20,segments=0,scr_analysis='off')
    def serve(route):
        req=route.request
        path=urlparse(req.url).path
        name=path.split('/')[-1]
        if not name:return route.fulfill(path=TRIAL/'scr-workspace.html')
        if name.endswith(('.css','.js')):
            return route.fulfill(path=TRIAL/name if (TRIAL/name).exists() else SITE/name)
        if name=='projects':return route.fulfill(json=dict(projects=[root,*tasks],name='测试',account='demo',server_queue=True))
        key=path.split('/')[-2]
        if name=='episodes':
            sent.extend(req.post_data_json['items'])
            state.update(dispatch=dict(ticket='xx',state='waiting',created=1))
            return route.fulfill(json=dict(items=[dict(project=r['project'],state='waiting') for r in sent]))
        if name=='processing':return route.fulfill(json=dict(state,job=key[-1]*32))
        if name=='timecode':return route.fulfill(json=dict(id=key[-1]*32,revision=2,scenario='foreign',rate='25',origin='00:00:00:00',media_name='样片.mov'))
        if name=='candidate':
            if req.method=='POST':
                reviewed.append(req.post_data_json)
                state.pop('candidate')
                return route.fulfill(json=dict(action='adopt'))
            return route.fulfill(json=dict(state='ready',token='tok',editable=True,reason='原声重新匹配',changes=[dict(line=6,old='旧时间',new='新时间')]))
        return route.fulfill(json=dict(items=[],scope={},notes={},rows=[],versions=[]))
    with play() as p:
        browser=p.chromium.launch(channel='chrome',headless=True)
        page=browser.new_page(viewport=dict(width=1280,height=800))
        page.set_default_timeout(4000)
        page.route('**/*',serve)
        page.goto('https://fixture.test/?task='+tasks[0]['id'])
        assert page.locator('#episodes').is_hidden()
        page.locator('#batch').click()
        page.locator('#episodes').click()
        page.locator('#allEpisodes:enabled').wait_for()
        assert page.locator('#episodeList input:checked').count()==3
        page.screenshot(path=tmp_path/'queue.png')
        page.locator('#submitEpisodes').click()
        page.get_by_text('后台已接收，排队中',exact=False).first.wait_for()
        assert len(sent)==3
        assert '3 集' in page.locator('#batchProgressSummary').inner_text()
        page.reload()
        page.locator('#batchProgressSummary').filter(has_text='3 集').wait_for()
        page.locator('#dispatchFirst').wait_for()
        state.pop('dispatch')
        state.update(candidate=dict(state='ready'))
        page.reload()
        page.locator('#taskAction').click()
        page.get_by_text('旧时间',exact=False).first.wait_for()
        page.set_viewport_size(dict(width=390,height=760))
        assert page.locator('#candidateReview').evaluate('e=>e.scrollWidth<=e.clientWidth')
        page.screenshot(path=tmp_path/'review.png')
        assert not reviewed
        page.locator('#adoptCandidate').click()
        page.locator('#candidateReview').wait_for(state='hidden')
        assert reviewed==[dict(action='adopt',token='tok')]
        browser.close()
