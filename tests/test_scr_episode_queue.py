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
