import base64
from pathlib import Path
from urllib.parse import urlparse
import pytest


def test_project_board(tmp_path):
    play = pytest.importorskip("playwright.sync_api").sync_playwright
    site = Path(__file__).resolve().parents[1] / 'dialogue_cue' / 'site'
    trial = site / 'trial21412'
    project = '00000000-0000-0000-0000-000000000003'
    task = dict(id=project,role='owner',name='《星港来信》 · 第 2 卷',has_units=False,ready=True,job='a'*32,submitted=3,adopted=2)
    board = dict(project=project,canEdit=True,media=2,basis='basis1',sections=[
        dict(label='台本',key='script',current=2,submitted=3,history=[
            dict(version=3,name='待采纳',author='导演',stamp=1797312000),
            dict(version=2,name='已采纳',author='导演',stamp=1797300000,adopter='录音乙',adopted_at=1797300200)]),
        dict(label='R2 · 画面',key='v',current=2,history=[
            dict(version=2,name='R2_修订版.mov',roles=['REC','QC'],folder='INPUT/画面',note='请重新核对片尾。',author='制片',stamp=1797315100),
            dict(version=1,name='R2.mov',folder='INPUT/画面')]),
        dict(label='R2 · 音轨 B',key='b',current=2,history=[dict(version=2,name='复核版.wav',folder='DIA',roles=['MIX','QC']),dict(version=1,name='参考.wav',folder='DIA')])])
    board['sections'].append(dict(key='pickup',label='R2 · 音轨 A',current=3,history=[
        dict(version=3,folder='OUTPUT/PICKUP',name='R2_修改版.wav',author='混音师',stamp=1797319600,roles=['MIX','QC']),
        dict(version=1,folder='OUTPUT',name='R2_初版.wav',author='混音师',stamp=1797312000)]))
    board['sections'].append(dict(key='qc',label='QC 复核依据',current=1,history=[
        dict(version=1,name='台本 v2 · 素材 v2',author='质检甲',stamp=1797311000)]))
    writes=[]
    def route(r):
        path=urlparse(r.request.url).path
        name=path.split('/')[-1]
        if r.request.method!='GET':
            writes.append(path)
        if name=='note':
            body=r.request.post_data_json
            if 'changes' in body:
                [change]=body['changes']
                pic=board['sections'][1]
                pinned=not pic['pinned']
                v=2 if pinned else 3
                version=pic['history'][3-v]
                assert change==dict(section='pic',version=v,pinned=pinned,pinRevision=pic['pinRevision'],
                                    latest=3,revision=version.get('noteRevision',0),note=version['note'])
                pic.update(current=v,pinned=pinned,pinRevision=pic['pinRevision']+1)
                return r.fulfill(json=board)
            if body['section']=='_announcement':
                assert body==dict(section='_announcement',version=0,revision=0,note='请核对锁画版')
                board['announcement']=dict(note=body['note'],noteRevision=1)
                return r.fulfill(json=board)
            if body['section']=='pic':
                return r.fulfill(status=409,json=dict(detail='版本冲突，请刷新核对'))
            assert body==dict(section='dia',version=2,revision=0,note='后半段请复听。')
            board['sections'][4]['history'][0].update(note=body['note'],noteRevision=1,noteAuthor='制片')
            return r.fulfill(json=board)
        if name=='projects':return r.fulfill(json=dict(projects=[task],name='示例管理员',account='fiction'))
        if name=='bulletin':return r.fulfill(json=board)
        if '/delivery/' in path:return r.fulfill(json=dict(scope=dict(task,director=True)))
        if name=='':return r.fulfill(path=trial/'scr-workspace.html')
        if name=='scr-app-logo.png':return r.fulfill(path=trial/name)
        if name.endswith(('.js','.css')):
            return r.fulfill(path=trial/name if (trial/name).is_file() else site/name)
        return r.fulfill(json=dict(items=[],versions=[],rows=[]))
    with play() as p:
        b=p.chromium.launch(channel='chrome',headless=True)
        page=b.new_page(device_scale_factor=2,viewport=dict(width=1300,height=840))
        page.set_default_timeout(4800)
        page.clock.install(time=1797319800)
        errors=[]
        page.on('pageerror',lambda e:errors.append(str(e)) or print(e))
        page.add_init_script("""(()=>{
          window.pngs=[];
          const draw=CanvasRenderingContext2D.prototype.fillText;
          window.drawn=[];
          CanvasRenderingContext2D.prototype.fillText=function(text,...rest){
            window.drawn.push(text);
            return draw.call(this,text,...rest);
          };
          window.ClipboardItem=class { constructor(content){this.content=content} };
          Object.defineProperty(navigator,'clipboard',{value:{
            writeText:async text=>window.copied=text,
            write:async items=>{
              const blob=await items[0].content['image/png'];
              if(window.rejectCopy)throw Error('denied');
              const image=await createImageBitmap(blob);
              const canvas=document.createElement('canvas');
              canvas.width=image.width;canvas.height=image.height;
              const ctx=canvas.getContext('2d');
              ctx.drawImage(image,0,0);
              const icon=ctx.getImageData(48,46,70,70).data;
              const hasBrandDot=icon.some((r,i)=>i%4===0&&r>195&&icon[i+1]<140&&icon[i+2]<105);
              // At this x, the central portion of each header has uncovered background.
              const strip=ctx.getImageData(580,0,1,image.height).data;
              const fills=new Set();
              for(let i=0;i<strip.length;i+=4)fills.add((strip[i]<<16)|(strip[i+1]<<8)|strip[i+2]);
              // The colour must reach below the heading, through filename and note.
              const edge=ctx.getImageData(58,0,1,image.height).data;
              const fullBlocks=[0xeaf1f8,0xefedf5,0xe8f1f1].every(code=>{
                let run=0;
                for(let i=0;i<edge.length;i+=4){
                  run=((edge[i]<<16)|(edge[i+1]<<8)|edge[i+2])===code?run+1:0;
                  if(run>180)return true;
                }
                return false;
              });
              const hasAppBands=[0xeaf1f8,0xefedf5,0xe8f1f1].every(code=>fills.has(code));
              const url=await new Promise(done=>{let r=new FileReader();r.onload=()=>done(r.result);r.readAsDataURL(blob)});
              pngs.push({url,fullBlocks,hasAppBands,hasBrandDot,width:image.width,height:image.height});
            }
          }});
        })()""")
        def open_editor(index=None):
            page.locator('#boardNotify').click()
            page.locator('#boardCard button.snapshot').wait_for()
            if index is not None:
                page.locator('.shareControls button').last.click()
                assert page.locator('#boardCard button.snapshot').is_disabled()
                assert page.locator('#boardCard .imCopy').is_disabled()
                page.locator('.shareToggle').nth(index).check()
        def snapshot(index, name):
            open_editor(index)
            page.evaluate('drawn.length=0')
            before=page.evaluate('pngs.length')
            page.locator('#boardCard button.snapshot').click()
            page.wait_for_function('n=>pngs.length===n+1',arg=before)
            png=page.evaluate('pngs.at(-1)')
            assert png['hasBrandDot'] and png['width']==960 and png['height']>240
            (tmp_path/f'snapshot-{name}.png').write_bytes(base64.b64decode(png['url'].split(',')[1]))
            page.locator('#boardNotify').click()
            return png['height']
        page.route('**/*',route)
        page.goto('http://fixture.test/?task='+project+'&panel=notify')
        page.locator('#boardCard .shareExtra').fill('请确认本次改动')
        page.locator('#boardCard .imCopy').click()
        page.wait_for_function("window.copied?.includes('请确认本次改动')")
        assert 'SCR 台本' in page.evaluate('window.copied')
        page.locator('#boardCard .shareBoard').click()
        assert page.locator('#boardCard .shareExtra').input_value()=='请确认本次改动'
        page.locator('#boardClose').click()
        assert page.locator('#taskBoardSummary .fileSummary>span:first-child').all_inner_texts()[:3]==['台本','视频','音频']
        page.locator('#viewBoard').click()
        page.locator('#boardRows .mediaGroup').first.wait_for()
        assert page.locator('#boardRows .mediaGroup').all_inner_texts()[:3]==['台本','视频','音频']
        page.locator('#projectBoard').screenshot(path=tmp_path/'media-board.png')
        page.locator('#boardClose').click()
        page.locator('#taskNotify').click()
        page.locator('#boardCard .imCopy').wait_for()
        page.locator('#projectBoard').screenshot(path=tmp_path/'task-notice.png')
        page.locator('#boardClose').click()
        page.goto('http://fixture.test/?task='+project+'&panel=bulletin')
        assert page.locator('.modes [aria-pressed=true]').inner_text()=='文件夹'
        assert [t.split()[0] for t in page.locator('.flowTitle').all_inner_texts()]==['INPUT','内部协作','OUTPUT']
        assert '画面' in page.locator('.flow').first.inner_text()
        assert page.locator('.versionAge').nth(1).inner_text()=='时间未记录'
        assert 'PICKUP' in page.locator('.flow').last.inner_text()
        assert page.locator('.flow .item').all_inner_texts()==['画面','DIA','PICKUP']
        app_bands=['rgb(234, 241, 248)','rgb(239, 237, 245)','rgb(232, 241, 241)']
        backgrounds='nodes=>nodes.map(e=>getComputedStyle(e).backgroundColor)'
        assert page.locator('.flowTitle').evaluate_all(backgrounds)==app_bands
        assert not page.locator('.flow button.snapshot, .modeBar button.snapshot').count()
        assert page.locator('#boardNotify').inner_text().strip()=='通知协作者'
        assert page.locator('#boardNotify').evaluate("e=>getComputedStyle(e).backgroundColor!=='rgba(0, 0, 0, 0)'")
        open_editor()
        cameras=page.locator('button.snapshot svg')
        assert cameras.count()==1
        assert cameras.evaluate_all('icons=>new Set(icons.map(i=>i.firstElementChild.getAttribute("d"))).size===1')
        assert cameras.evaluate_all("icons=>icons.every(i=>getComputedStyle(i).color==='rgb(16, 109, 114)')")
        page.locator('#boardNotify').click()
        single=snapshot(0,'single')
        assert not page.locator('.flow details[open]').count()
        assert snapshot(None,'batch')>single
        assert page.evaluate('pngs.at(-1).hasAppBands')
        assert page.evaluate('pngs.at(-1).fullBlocks')
        text=page.evaluate('drawn')
        assert text.index('客户提供')<text.index('内部协作')<text.index('团队输出')
        assert text.index('INPUT / 画面')<text.index('R2_修订版.mov')<text.index('请重新核对片尾。')
        assert 'OUTPUT / PICKUP' in text and 'DIA' in text and '查看项目公告' in text
        assert 'R2_初版.wav' not in text and '共 3 份文件' in text
        page.evaluate('window.rejectCopy=true')
        open_editor(-1)
        page.locator('#boardCard button.snapshot').click()
        page.locator('.snapshotPreview img').wait_for()
        assert page.locator('.snapshotPreview img').evaluate('i=>i.src.startsWith("blob:")')
        page.locator('.snapshotPreview button').click()
        page.evaluate('window.rejectCopy=false')
        assert page.evaluate('pngs.length')==2
        page.locator('.shareNote').last.fill('这次只')
        page.keyboard.press('End')
        page.keyboard.insert_text('替换对白')
        page.locator('.imFolder b').last.click()
        assert page.locator('#boardCard button.snapshot').is_disabled()
        page.locator('.imFolder b').last.click()
        assert page.locator('.shareNote').last.inner_text()=='这次只替换对白'
        page.locator('.shareExtra').fill('请先核对')
        page.locator('#boardCard .imCopy').click()
        page.wait_for_function("window.copied?.includes('这次只替换对白')")
        assert '请先核对' in page.evaluate('window.copied') and 'INPUT' not in page.evaluate('window.copied')
        page.evaluate('drawn.length=0')
        page.locator('#boardCard button.snapshot').click()
        page.wait_for_function('pngs.length===3')
        assert {'这次只替换对白','请先核对'}<=set(page.evaluate('drawn'))
        page.locator('#boardNotify').click()
        page.locator('.flow').last.locator('summary .history').click()
        assert '初版.wav' in page.locator('.flow').last.inner_text()
        for width in (1300,390,320):
            page.set_viewport_size(dict(width=width,height=850))
            assert page.locator('#projectBoard').evaluate('e=>e.scrollWidth<=e.clientWidth+1')
            page.screenshot(scale='css',path=tmp_path/f'folders-{width}.png')
            page.locator('#projectBoard').screenshot(path=tmp_path/f'groups-{width}.png')
            page.emulate_media(color_scheme='dark')
            page.screenshot(scale='css',path=tmp_path/f'folders-dark-{width}.png')
            page.emulate_media(color_scheme='light')
        page.locator('#boardNotify').click()
        page.locator('#boardCard a').wait_for()
        assert page.locator('#boardCard select').count()==0
        assert page.locator('.shareNote').last.inner_text()==''
        assert page.locator('.shareExtra').input_value()==''
        assert page.locator('.shareToggle:checked').count()==3
        assert page.locator('#boardCard .imFile').evaluate_all(backgrounds)==app_bands
        assert page.locator('#boardCard img.imMark').evaluate('async img=>{await img.decode();return img.naturalWidth===128}')
        page.locator('#boardCard .imCopy').click()
        page.wait_for_function("window.copied?.includes('INPUT/画面')")
        assert 'R2_修订版.mov' in page.evaluate('window.copied')
        for scheme in ('light','dark'):
            page.emulate_media(color_scheme=scheme)
            copy=page.locator('#boardCard .imCopy')
            copy.hover()
            assert copy.evaluate('e=>getComputedStyle(e).backgroundColor!==getComputedStyle(e).color')
            page.locator('#projectBoard').screenshot(scale='css',path=tmp_path/f'manual-{scheme}.png')
        page.emulate_media(color_scheme='light')
        for width in (390,320):
            page.set_viewport_size(dict(width=width,height=850))
            assert page.locator('#projectBoard').evaluate('e=>e.scrollWidth<=e.clientWidth+1')
            assert page.locator('#boardCard .imFiles small').all_inner_texts()==['客户提供','内部协作','团队输出']
            assert page.locator('.imFolder b').all_inner_texts()==['INPUT/画面','DIA','OUTPUT/PICKUP']
            assert page.locator('.imCurrent span:last-child').all_text_contents()==['v2  R2_修订版.mov','v2  复核版.wav','v3  R2_修改版.wav']
            assert page.locator('.imPrevious').count()==0
            for shared in (page.locator('#boardCard').inner_text(),page.evaluate('window.copied')):
                assert '请重新核对片尾。' in shared
                assert not any(old in shared for old in ['上版','R2.mov','参考.wav','初版.wav'])
            assert page.locator('.imHeadline').inner_text()=='项目公告'
            assert page.locator('.imFileNote').inner_text().endswith('请重新核对片尾。')
            assert '音轨' not in page.locator('#boardCard').inner_text()
            assert page.locator('.imFile').evaluate_all('nodes=>nodes.every(e=>e.scrollWidth<=e.clientWidth+1)')
            page.locator('#boardCard .imBox').screenshot(path=tmp_path/f'folders-im-{width}.png')
            page.emulate_media(color_scheme='dark')
            page.locator('#boardCard .imBox').screenshot(path=tmp_path/f'folders-im-dark-{width}.png')
            page.emulate_media(color_scheme='light')
        page.locator('#boardNotify').click()
        page.set_viewport_size(dict(width=1300,height=850))
        assert '「按类型」' in page.locator('#boardRows').inner_text()
        page.get_by_role('button',name='按类型',exact=True).click()
        assert page.locator('.modes [aria-pressed=true]').inner_text()=='按类型'
        page.locator('#boardRows summary').first.click()
        assert '待采纳 v3' in page.locator('#boardRows summary').first.inner_text()
        assert '录音乙' in page.locator('#boardRows').inner_text()
        page.locator('#boardCheck').click()
        page.get_by_text('已核对',exact=True).wait_for()
        assert not writes
        for width in (1300,390):
            page.set_viewport_size(dict(width=width,height=850))
            assert page.locator('#projectBoard').evaluate('e=>e.scrollWidth<=e.clientWidth+1')
            assert page.locator('#boardRows .item').evaluate_all("items=>items.every(item=>item.clientHeight<=35)")
            page.locator('#projectBoard').screenshot(path=tmp_path/f'panel-{width}.png')
            page.screenshot(scale='css',path=tmp_path/f'board-{width}.png')
            page.emulate_media(color_scheme='dark')
            page.screenshot(scale='css',path=tmp_path/f'dark-{width}.png')
            page.emulate_media(color_scheme='light')
        page.locator('#boardNotify').click()
        page.locator('#boardCard a').wait_for()
        assert page.locator('#boardCard .imName').inner_text()==task['name']
        page.locator('#boardCard .imCopy').click()
        page.wait_for_function("window.copied?.includes('待采纳')")
        assert page.evaluate('window.copied').startswith('项目公告\n'+task['name'])
        for width in (390,1300,320):
            page.set_viewport_size(dict(width=width,height=850))
            assert page.locator('#projectBoard').evaluate('e=>e.scrollWidth<=e.clientWidth+1')
            assert 'v2' in page.locator('#boardCard').inner_text() and 'v3' in page.locator('#boardCard').inner_text()
            assert '复核版.wav' not in page.locator('#boardCard').inner_text()
            page.emulate_media(color_scheme='light')
            page.locator('#boardCard .imBox').screenshot(path=tmp_path/f'im-{width}.png')
            page.locator('#projectBoard').screenshot(scale='css',path=tmp_path/f'card-{width}.png')
            page.emulate_media(color_scheme='dark')
            page.locator('#projectBoard').screenshot(path=tmp_path/f'card-dark-{width}.png')
        assert page.locator('#boardCard a').get_attribute('href').endswith('?task='+project+'&panel=bulletin')
        page.locator('.shareBoard').click()
        assert page.locator('.shareToggle:checked').count()==0
        assert page.locator('#boardCard button.snapshot').is_disabled()
        page.locator('.imFolder b').last.click()
        page.locator('.shareToggleDesk').check()
        page.locator('.imCopy').click()
        page.wait_for_function("window.copied.includes('OUTPUT/PICKUP') && window.copied.includes('待采纳')")
        assert 'INPUT' not in page.evaluate('window.copied')
        assert page.locator('#projectBoard').evaluate('e=>e.scrollWidth<=e.clientWidth+1')
        page.locator('.shareBoard').click()
        assert '待采纳' in page.locator('#boardCard').inner_text()
        page.locator('#boardNotify').click()
        page.locator('#boardRows summary').nth(2).click()
        assert '参考.wav' in page.locator('#boardRows').inner_text()
        assert page.locator('#boardCard').is_hidden()
        board['sections'][-1]['stale']=True
        board['basis']='basis2'
        page.locator('#boardNotify').click()
        page.get_by_text('公告已更新，请重新核对后再通知').wait_for()
        assert page.locator('#boardCard').is_hidden() and not writes
        assert page.locator('#boardCheck').is_enabled()
        page.locator('#boardRefresh').click()
        page.locator('#boardRows summary').first.wait_for()
        assert 'Cannot read' not in page.locator('body').inner_text()
        page.get_by_role('button',name='文件夹',exact=True).click()
        board['sections'][2]['history'][0].pop('folder')
        page.set_viewport_size(dict(width=1300,height=850))
        page.locator('#boardRefresh').click()
        page.locator('.flowTitle').first.wait_for()
        assert [t.split()[0] for t in page.locator('.flowTitle').all_inner_texts()]==['INPUT','OUTPUT']
        page.screenshot(scale='css',path=tmp_path/'folders-only.png')
        page.locator('#boardNotify').click()
        page.locator('#boardCard a').wait_for()
        assert page.locator('#boardCard .imFiles small').all_inner_texts()==['客户提供','团队输出']
        page.locator('#boardNotify').click()
        for section in board['sections']:
            for h in section['history']:h.pop('folder',None)
        page.locator('#boardRefresh').click()
        page.locator('.emptyFolders').wait_for()
        # Same folder with multiple items, a first registration, and a metadata-only revision.
        longname='R2_'+'对白参考修改版_'*9+'015.wav'
        board['sections'][1]['history']=[dict(version=2,name=longname,folder='DIA')]
        for item in board['sections'][2]['history']:
            item.update(folder='DIA',name='same.wav',fingerprint='fa0123')
        page.set_viewport_size(dict(width=320,height=850))
        page.locator('#boardRefresh').click()
        page.locator('.flowTitle').first.wait_for()
        page.locator('#boardNotify').click()
        page.locator('#boardCard a').wait_for()
        assert page.locator('.imFile').count()==2
        assert page.locator('.imStatus').all_inner_texts()==['首次登记','文件未变']
        assert longname in page.locator('#boardCard').inner_text()
        assert page.locator('#projectBoard').evaluate('e=>e.scrollWidth<=e.clientWidth+1')
        assert not writes
        page.emulate_media(color_scheme='light')
        # Three registered customer files with separate histories and notes.
        board['sections'][1:3]=[
            dict(key='pic',label='R2 · 画面',current=3,history=[
                dict(version=3,name='R2_锁画版.mov',folder='INPUT/画面',note='片尾加长 12 帧，请重新对位。',noteAuthor='制片',noteRevision=1),
                dict(version=2,name='R2_修订版.mov',folder='INPUT/画面',note='片尾暂未定稿。',noteAuthor='制片'),
                dict(version=1,name='R2.mov',folder='INPUT/画面')]),
            dict(key='source',label='客户台本',current=2,history=[
                dict(version=2,name='R2_中文台本.docx',folder='INPUT/台本',note='第 18 场改词，见红字。'),
                dict(version=1,name='R2_初稿.docx',folder='INPUT/台本')]),
            dict(key='audio',label='R2 · 原声',current=1,history=[
                dict(version=1,name='R2_原声.wav',folder='INPUT/音频',note='仅供对白参考。')]),
            dict(key='dia',label='R2 · 对白',current=2,history=[
                dict(version=2,name='R2_对白复核.wav',folder='DIA'),
                dict(version=1,name='R2_对白.wav',folder='DIA')])]
        board['sections'][-2]['history'][0]['folder']='OUTPUT/PICKUP'
        board['sections'][-2]['history'][1]['folder']='OUTPUT'
        board['sections'][-1]['stale']=False
        now=page.evaluate('Math.floor(Date.now()/1000)')
        for section,seconds in zip(board['sections'][1:6],[300,7200,86400,1620,10]):
            section['history'][0]['stamp']=now-seconds
        board['sections'][1]['history'][0]['noteStamp']=now
        board['sections'][-2]['history'][0]['note']='仅替换第 18 场补录。'
        page.locator('#boardNotify').click()
        page.set_viewport_size(dict(width=1300,height=930))
        page.locator('#boardRefresh').click()
        page.locator('.flow').first.locator('summary').nth(2).wait_for()
        assert page.locator('.flow').first.locator('.item').all_inner_texts()==['画面','台本','音频']
        assert '协作岗位' not in page.locator('#boardRows').inner_text()
        page.emulate_media(color_scheme='dark')
        snapshot(None,'full')
        assert page.evaluate('pngs.at(-1).hasAppBands')
        assert page.evaluate('pngs.at(-1).fullBlocks')
        page.emulate_media(color_scheme='light')
        snapshot(-1,'output')
        assert page.locator('.flow .fileNote').count()==5
        ages=page.locator('.versionAge')
        assert ages.all_inner_texts()==['5 分钟前','2 小时前','1 天前','27 分钟前','刚刚']
        assert '2026' in ages.first.get_attribute('datetime')
        assert '版本登记时间' in ages.first.get_attribute('title')
        for width in (1300,810,796,795,681,680,390,320):
            page.set_viewport_size(dict(width=width,height=930))
            assert page.locator('#projectBoard').evaluate('e=>e.scrollWidth<=e.clientWidth+1')
            assert page.locator('.flow summary').evaluate_all('''rows=>rows.every(row=>{
                const rect=sel=>row.querySelector(sel).getBoundingClientRect();
                const age=rect('.versionAge'),history=rect('.history'),folder=rect('.item');
                const center=r=>r.y+r.height/2;
                return age.right<=history.left && folder.right<=age.left &&
                    Math.abs(center(age)-center(history))<1 && Math.abs(center(age)-center(folder))<1 &&
                    (innerWidth<=680 || (Math.abs(center(age)-center(rect('.latest')))<1 &&
                    rect('.latest').height<30 && rect('.fileNote').height<40));
            })''')
            page.wait_for_function('''()=>Array.from(document.querySelectorAll('.flow')).every(group=>{
                const tree=group.querySelector('.folderTree'),icon=group.querySelector('.flowTitle svg');
                const labels=[...group.querySelectorAll('summary .item')];
                const nodes=[...tree.querySelectorAll('circle')];
                const rect=node=>node.getBoundingClientRect();
                const mid=node=>rect(node).top+rect(node).height/2;
                return nodes.length===labels.length&&nodes.every((node,i)=>
                    Math.abs(mid(node)-mid(labels[i]))<1&&
                    rect(node).right<=rect(tree).right&&rect(node).right<rect(labels[i]).left&&rect(node).left>rect(icon).right&&
                    getComputedStyle(node).fill===getComputedStyle(icon).color);
            })''')
            page.screenshot(scale='css',path=tmp_path/f'notes-{width}.png')
            page.emulate_media(color_scheme='dark')
            page.screenshot(scale='css',path=tmp_path/f'notes-dark-{width}.png')
            page.emulate_media(color_scheme='light')
        page.set_viewport_size(dict(width=1300,height=930))
        page.clock.fast_forward(61000)
        page.get_by_text('6 分钟前',exact=True).wait_for()
        assert ages.last.inner_text()=='1 分钟前'
        page.locator('.flow summary .history').first.click()
        assert '片尾暂未定稿' in page.locator('.flow .trail').first.inner_text()
        page.screenshot(scale='css',path=tmp_path/'notes-history.png')
        page.locator('.flow summary .item').first.click()
        page.locator('#boardNotify').click()
        page.locator('#boardCard a').wait_for()
        assert page.locator('.imFolder b').all_inner_texts()==['INPUT/画面','INPUT/台本','INPUT/音频','DIA','OUTPUT/PICKUP']
        expected=['片尾加长 12 帧，请重新对位。','第 18 场改词，见红字。','仅供对白参考。','仅替换第 18 场补录。']
        assert page.locator('.imCurrent + .imFileNote span').all_text_contents()==expected
        assert page.locator('.imFile').nth(3).locator('.imFileNote').count()==0
        page.locator('#boardCard .imCopy').click()
        page.wait_for_function("window.copied?.includes('R2_锁画版.mov')")
        for shared in (page.locator('#boardCard').inner_text(),page.evaluate('window.copied')):
            assert all(note in shared for note in expected)
            assert not any(old in shared for old in ['片尾暂未定稿','上版','R2_修订版.mov','初稿.docx','R2_对白.wav','初版.wav'])
        for width,scheme in [(1300,'light'),(390,'dark'),(320,'light')]:
            page.set_viewport_size(dict(width=width,height=1460))
            page.emulate_media(color_scheme=scheme)
            assert page.locator('.imFile').evaluate_all('nodes=>nodes.every(e=>e.scrollWidth<=e.clientWidth+1)')
            page.locator('.imBox').screenshot(scale='css',path=tmp_path/f'current-{width}.png')
        page.set_viewport_size(dict(width=390,height=1450))
        page.locator('.imBox').screenshot(path=tmp_path/'notes-im.png')
        page.locator('#boardNotify').click()
        page.set_viewport_size(dict(width=1300,height=930))
        page.locator('#boardCheck').click()
        page.get_by_text('已核对',exact=True).wait_for()
        page.locator('.fileNote').nth(3).click()
        assert page.locator('#boardRows details[open]').count()==0
        page.locator('#noteText').fill('后半段请复听。')
        page.screenshot(scale='css',path=tmp_path/'notes-edit.png')
        page.locator('#noteCancel').click()
        assert not writes
        page.locator('.fileNote').nth(3).click()
        page.locator('#noteText').fill('后半段请复听。')
        page.locator('#noteSave').click()
        page.get_by_text('后半段请复听。',exact=True).first.wait_for()
        assert not page.locator('#noteDialog').is_visible()
        assert page.locator('#boardCheck').is_enabled()
        assert writes==['/api/scr/projects/'+project+'/bulletin/note']
        page.locator('#boardRefresh').click()
        page.locator('.fileNote').nth(3).wait_for()
        assert '复听' in page.locator('.fileNote').nth(3).inner_text()
        page.locator('.fileNote').first.click()
        page.locator('#noteText').fill('未保存草稿')
        page.locator('#noteSave').click()
        page.get_by_text('版本冲突，请刷新核对').wait_for()
        assert page.locator('#noteText').input_value()=='未保存草稿'
        page.locator('#noteCancel').click()
        before=page.evaluate('pngs.length')
        open_editor()
        board['sections'][1]['history'][0]['note']='备注刚刚更新'
        page.locator('#boardCard button.snapshot').click()
        page.get_by_text('公告有更新，请核对后再复制').wait_for()
        assert page.evaluate('pngs.length')==before
        # A single registered file is a receipt, even when copied with the batch button.
        sections=board['sections']
        item=dict(version=3,folder='OUTPUT/PICKUP',name='R2_对白补录.wav',author='林晓',
                  stamp=1797319600,note='只替换第 18 场，其余保持不变。')
        row=dict(key='audio',label='R2 · 对白',current=3,history=[item,dict(version=2,name='上版.wav',note='历史备注')])
        board['sections']=[row]
        page.goto('http://fixture.test/?task='+project+'&panel=bulletin')
        page.set_viewport_size(dict(width=320,height=690))
        snapshot(None,'registered')
        assert '文件已登记' in page.evaluate('drawn') and '文件已提交' not in page.evaluate('drawn')
        snapshot(0,'registered-one')
        assert page.evaluate('pngs.at(-1).url===pngs.at(-2).url')
        row['submitted']=3
        page.goto('http://fixture.test/?task='+project+'&panel=bulletin')
        snapshot(None,'submitted')
        text=page.evaluate('drawn')
        assert all(value in text for value in ['文件已提交','项目公告',item['name'],'v3',item['note'],'林晓','OUTPUT / PICKUP'])
        assert not any('历史备注' in line or '上版.wav' in line for line in text)
        assert text.index(item['note'])<text.index('文件')<text.index('目录')<text.index('版本')
        assert '查看项目公告' not in text and '第 18 场补录已提交' not in text
        row['label']='R2 · 第 18 场补录'
        page.goto('http://fixture.test/?task='+project+'&panel=bulletin')
        snapshot(None,'scene')
        assert '第 18 场补录已提交' in page.evaluate('drawn')
        row['submitted']=4
        item.update(name='R2_'+'LongFileName中文台本_'*6+'.docx',note='仅替换指定台词，请复核补录。'*9)
        page.goto('http://fixture.test/?task='+project+'&panel=bulletin')
        snapshot(0,'long')
        text=''.join(page.evaluate('drawn'))
        assert '文件已登记' in text and item['name'] in text and item['note'] in text
        sections[1]['history'][0]['note']='片尾加长 12 帧，请重新对位。'
        board['sections']=sections[:4]
        page.goto('http://fixture.test/?task='+project+'&panel=bulletin')
        snapshot(None,'customer')
        text=page.evaluate('drawn')
        assert '共 3 份文件' in text and '客户提供' in text and '文件已提交' not in text
        assert all('INPUT / '+name in text for name in ['画面','台本','音频'])
        for section in sections[1:4]:
            active=section['history'][0]
            assert active['name'] in text and active['note'] in text
        board['sections']=[sections[1],row]
        page.goto('http://fixture.test/?task='+project+'&panel=bulletin')
        snapshot(None,'pair-long')
        content=''.join(page.evaluate('drawn'))
        assert item['name'] in content and item['note'] in content and '文件已提交' not in content
        item.update(name='R2_补录.wav',note='仅替换第 18 场对白。')
        page.goto('http://fixture.test/?task='+project+'&panel=bulletin')
        snapshot(None,'pair')
        board['sections']=sections
        page.goto('http://fixture.test/?task='+project+'&panel=bulletin')
        page.locator('.editAnnouncement').click()
        page.locator('#noteText').fill('请核对锁画版')
        page.locator('#noteSave').click()
        page.locator('.announcementText').wait_for()
        assert page.locator('.announcementText').inner_text()=='请核对锁画版'
        page.locator('.modes button').last.click()
        assert page.locator('.editAnnouncement').is_visible() and page.locator('.announcementText').is_visible()
        sections[1].update(latest=3,pinned=False,pinRevision=0)
        page.goto('http://fixture.test/?task='+project+'&panel=bulletin')
        page.locator('.editAnnouncement').click()
        select=page.locator('#noteFiles select').first
        note=page.locator('#noteFiles textarea').first
        assert select.input_value()=='auto'
        select.select_option('2')
        assert note.input_value()=='片尾暂未定稿。'
        note.fill('这一版的临时备注')
        select.select_option('auto')
        assert '加长' in note.input_value()
        select.select_option('2')
        assert note.input_value()=='这一版的临时备注'
        note.fill('片尾暂未定稿。')
        for width in [320,390,1300]:
            page.set_viewport_size(dict(width=width,height=840))
            assert page.locator('#noteDialog').evaluate('(d)=>d.scrollWidth<=d.clientWidth && d.getBoundingClientRect().right<=innerWidth')
            page.screenshot(path=tmp_path/f'pin-{width}.png')
        page.locator('#noteSave').click()
        page.locator('#noteDialog').wait_for(state='hidden')
        assert 'R2_修订版.mov' in page.locator('.flow .latest').first.inner_text()
        page.locator('.flow details').first.locator('summary .item').click()
        assert '最新登记 · R2_锁画版.mov' in page.locator('.flow .trail').first.inner_text()
        page.locator('.modes button').last.click()
        assert '公告锁定' in page.locator('#boardRows').text_content()
        page.locator('.modes button').first.click()
        snapshot(None,'pinned')
        copied=''.join(page.evaluate('drawn'))
        assert 'R2_修订版.mov' in copied and '片尾暂未定稿。' in copied and 'R2_锁画版.mov' not in copied
        page.locator('.editAnnouncement').click()
        assert select.input_value()=='2'
        select.select_option('auto')
        page.locator('#noteSave').click()
        page.locator('#noteDialog').wait_for(state='hidden')
        assert 'R2_锁画版.mov' in page.locator('.flow .latest').first.inner_text()
        task['role']='reader'
        page.goto('http://fixture.test/?task='+project+'&panel=bulletin')
        page.locator('.fileNote').first.wait_for()
        assert not page.locator('button.fileNote').count()
        assert not page.locator('button.snapshot').count()
        assert '复听' in page.locator('.fileNote').nth(3).inner_text()
        assert len(writes)==5 and not page.locator('.editAnnouncement').count()
        assert not errors
        b.close()


def test_bulletin_working_and_assigned_versions(tmp_path):
    play = pytest.importorskip("playwright.sync_api").sync_playwright
    site = Path(__file__).resolve().parents[1] / 'dialogue_cue' / 'site'
    trial = site / 'trial21412'
    task = dict(id='00000000-0000-0000-0000-000000000003', role='owner', name='虚构任务', has_units=False, ready=True)
    other = dict(task, id=task['id'][:-1]+'4', name='虚构第 2 集')
    script = dict(key='script', label='台本', current=None, history=[])
    board = dict(project=task['id'], canEdit=True, sections=[script], working_assets=[
        dict(kind='script', name='在用台本.docx'), dict(kind='video', name='在用画面.mov', fingerprint='x')])
    other_board = dict(project=other['id'], sections=[script], working_assets=[])
    writes = []
    def route(r):
        path = urlparse(r.request.url).path
        name = path.split('/')[-1]
        if r.request.method != 'GET':
            writes.append(path)
        if name == 'projects':
            return r.fulfill(json=dict(projects=[task, other], name='示例管理员', account='fiction'))
        if name == 'bulletin':
            return r.fulfill(json=board if task['id'] in path else other_board)
        if name == 'processing':
            return r.fulfill(json=dict(state=None, ready=False))
        if '/delivery/' in path:
            return r.fulfill(json=dict(scope=dict(task, director=True, rate='25', origin='00:00:00:00')))
        if not name:
            return r.fulfill(path=trial/'scr-workspace.html')
        for root in (trial, site):
            if name and (root/name).is_file():
                return r.fulfill(path=root/name)
        return r.fulfill(json=dict(items=[], versions=[], rows=[]))

    with play() as p:
        browser = p.chromium.launch(channel='chrome', headless=True)
        page = browser.new_page(viewport=dict(width=1240, height=850), color_scheme='dark')
        page.set_default_timeout(5000)
        page.route('**/*', route)
        base = 'http://fixture.test/?task='
        page.goto(base+task['id'])
        summary = page.locator('#taskBoardSummary')
        summary.get_by_text('在用台本.docx').wait_for()
        assert summary.get_by_text('使用中', exact=True).count() == 2
        assert summary.get_by_text('暂无素材').count() == 1
        page.locator('#viewBoard').click()
        panel = page.locator('#boardRows')
        panel.get_by_text('在用台本.docx').wait_for()
        panel.get_by_role('button', name='按类型').click()
        assert panel.get_by_text('在用台本.docx').is_visible()
        active = dict(version=2, name='管理员分配.mov', roles=['SCR','QC'], folder='INPUT/画面', fingerprint='y', note='请核对片尾。')
        board['sections'].append(dict(key='reel:video', label='R1 · 画面', current=2, history=[active]))
        board['working_assets'].append(dict(kind='script', name='新版台本.docx', assigned=True))
        page.locator('#boardRefresh').click()
        panel.get_by_text('新版台本.docx', exact=True).wait_for()
        for label in ('新版台本.docx', '管理员分配.mov', '当前使用 · 在用台本.docx', '当前使用 · 在用画面.mov'):
            assert panel.get_by_text(label, exact=True).is_visible(), label
        assert panel.get_by_text('分配', exact=True).count() == 2
        panel.get_by_role('button', name='文件夹').click()
        assert panel.get_by_text('分配', exact=True).count() == 2
        assert panel.get_by_text('当前使用 · 在用画面.mov', exact=True).is_visible()
        assert panel.get_by_text('请核对片尾。').is_visible()
        page.screenshot(path=tmp_path/'expanded.png')
        page.keyboard.press('Escape')
        assert summary.get_by_text('分配', exact=True).count() == 2
        for label in ('新版台本.docx', '管理员分配.mov', '当前使用 · 在用台本.docx', '当前使用 · 在用画面.mov'):
            assert summary.get_by_text(label, exact=True).is_visible(), label
        page.screenshot(path=tmp_path/'summary.png')
        page.set_viewport_size(dict(width=800, height=850))
        assert summary.get_by_text('新版台本.docx').is_visible()
        page.screenshot(path=tmp_path/'compact.png')
        # After adoption the secondary line disappears. With assignment removed,
        # the current work remains visible.
        board['working_assets'] = [dict(kind='script', name='新版台本.docx', assigned=True),
            dict(kind='script', name='新版台本.docx'), dict(kind='video', name='在用画面.mov')]
        board['sections'][-1]['history'] = [dict(version=3, name='已移除'), active]
        board['sections'][-1]['current'] = 3
        page.reload()
        summary.get_by_text('新版台本.docx').wait_for()
        assert summary.get_by_text('使用中', exact=True).count() == 1
        assert summary.get_by_text('当前使用', exact=False).count() == 0
        assert summary.get_by_text('管理员分配.mov').count() == 0
        page.goto(base+other['id'])
        summary.get_by_text('暂无素材').first.wait_for()
        assert summary.get_by_text('暂无素材').count() == 3
        assert summary.get_by_text('新版台本.docx').count() == 0
        assert not writes
