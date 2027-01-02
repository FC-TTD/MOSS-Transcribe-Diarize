"""Workflow scope, video-only import and preservation of manual edits."""
from io import BytesIO
from types import SimpleNamespace
import subprocess
import pytest
from fastapi import HTTPException, UploadFile
from test_scr_import_context import service as s, TASK, JOB


def test_independent_workflow(tmp_path, monkeypatch):
    monkeypatch.setattr(s,'scr_trial',lambda *_:True)
    parent = TASK[:-1]+'1'
    child = dict(id=TASK, role='editor', parent_id=parent)
    monkeypatch.setattr(s,'STATE',tmp_path)
    monkeypatch.setattr(s.scr_workspace,'enabled',lambda:True)
    monkeypatch.setattr(s.scr_workspace,'iam',lambda *_:[dict(id=parent,role='owner'),child])
    s.choose_workflow(parent,dict(type='video',revision=0),None)
    s.choose_workflow(TASK,dict(type='foreign',revision=0),None)
    assert s.read_workflow(parent)['type']=='video'
    assert s.read_workflow(TASK)['type']=='foreign'
    with pytest.raises(HTTPException) as e:
        s.choose_workflow(TASK,dict(type='original',revision=0),None)
    assert e.value.status_code==409
    child['unit_kind']='episode'
    del child['parent_id']
    s.choose_workflow(TASK,dict(type='',revision=1),None)
    assert not s.read_workflow(TASK)['type']
    child['role']='reader'
    with pytest.raises(HTTPException) as e:
        s.choose_workflow(TASK,dict(type='original',revision=2),None)
    assert e.value.status_code==403


@pytest.mark.parametrize('extension',['mp4','wav','mp3'])
@pytest.mark.parametrize('lyrics',[False,True])
def test_generated_dialogue_with_optional_roles(tmp_path,monkeypatch,extension,lyrics):
    for field in ('ROOT','STATE'):
        directory=tmp_path/field
        directory.mkdir()
        monkeypatch.setattr(s,field,directory)
    monkeypatch.setattr(s.scr_workspace,'enabled',lambda:True)
    monkeypatch.setattr(s,'scr_trial',lambda *_:True)
    monkeypatch.setattr(s.scr_workspace,'iam',lambda *_:dict(project=TASK,job=JOB,role='owner'))
    monkeypatch.setattr(s,'publish_scr_media',lambda *_:None)
    monkeypatch.setattr(s.pool,'submit',lambda fn,*a:fn(*a))
    request=SimpleNamespace(state=SimpleNamespace(author='iam:demo',scr_role='owner',scr_delivery={'project':TASK}))
    path=tmp_path/'fixture.mp4'
    subprocess.run(['ffmpeg','-loglevel','error','-f','lavfi','-i','color=size=160x90:rate=25','-f','lavfi','-i',
                    'anullsrc=r=16000:cl=mono','-t','10','-c:v','libx264','-preset','ultrafast','-c:a','aac',str(path)],check=True)
    if extension!='mp4':
        sound=path.with_suffix('.'+extension)
        subprocess.run(['ffmpeg','-loglevel','error','-i',str(path),'-vn',str(sound)],check=True)
        path=sound
    segments=[dict(start=0,end=1,text='我是周队，车在楼下。',speaker='A'),
              dict(start=2,end=3,text='小周，先下楼。',speaker='A'),
              dict(start=3.5,end=5,text='好，我在楼下等你。',speaker='B'),
              dict(start=6,end=8,text='记得带上通行证。',speaker='C')]
    if lyrics:
        for seg,text in zip(segments,['纸船轻轻晃','桨声绕过河湾','纸船轻轻晃','岸边一盏灯还亮']):
            seg.update(text=text,speaker='')
    def transcribe(key,draft,checkpoint):
        draft['segments']=segments
    monkeypatch.setattr(s,'transcribe',transcribe)
    monkeypatch.setattr(s,'start_chapters',lambda d:s.chapters.write(s.scr_media_cache(d,'chapters'),
                        dict(status='done',items=[dict(start=0,end=6,summary='周队让小周先下楼。')])))
    def run(media,script=None):
        return s.prepare_scr_import(request,TASK,s.scr_import_scope(TASK),script,'25','01:00:00:00','','auto','video',
           media,False,lambda **_:None)
    media=UploadFile(BytesIO(path.read_bytes()),filename=path.name)
    with pytest.raises(HTTPException):
        run(media,UploadFile(BytesIO(b'bad'),filename='a.txt'))
    run(media)
    draft=s.record(JOB)
    if lyrics:
        script=s.recording_script({**draft,'confirmed_content_only':True},synthetic=True)
        names=s.scr_delivery.display_roles(script)
        assert [(c['text'],names[c['character']],c['in'],c['out']) for c in script['cues']]==[
            ('纸船轻轻晃','','01:00:00:00','01:00:01:00'),('桨声绕过河湾','','01:00:02:00','01:00:03:00'),
            ('纸船轻轻晃','','01:00:03:13','01:00:05:00'),('岸边一盏灯还亮','','01:00:06:00','01:00:08:00')]
        first=draft['rows'][0]
        original=first['out']
        first['out']=first['in']
        s.save(draft)
        with pytest.raises(HTTPException) as invalid:
            s.confirm_recording(JOB,dict(revision=draft['revision']),request)
        assert invalid.value.status_code==422
        first['out']=original
        s.save(draft)
        s.confirm_recording(JOB,dict(revision=draft['revision']),request)
        return
    before_batch=[(r['role'],r['in'],r['out'],r['subtitle_text']) for r in draft['rows']]
    batch=s.edit(JOB,dict(action='adopt_selection',revision=draft['revision'],
                         transcript=True,rows=[0,2]),request)
    assert [row['status'] for row in batch['rows']]==['ready','review','ready','review']
    assert [(r['role'],r['in'],r['out'],r['subtitle_text']) for r in batch['rows']]==before_batch
    draft=s.edit(JOB,dict(action='undo',revision=batch['revision']),request)
    assert all(row['status']=='review' and not row.get('timing_only_confirmed') for row in draft['rows'])
    rows=s.review_view(draft)['rows']
    assert [r['video_hint'].get('name') for r in rows]==['周队','周队','小周',None]
    assert rows[1]['video_hint']['segment']==0 and '段落总结' in rows[1]['video_hint']['reason']
    assert all(not r['role'] for r in rows)
    assert rows[2]['in']=='01:00:03:13'
    assert rows[2]['out']=='01:00:05:00'
    def edit(i,action,**fields):
        s.edit(JOB,dict(revision=s.record(JOB)['revision'],action=action,row=i,**fields),request)
    anonymous=s.recording_script({**draft,'confirmed_content_only':True},synthetic=True)
    assert len(anonymous['cues'])==4 and anonymous['normalized_document']
    assert all(role['is_subtitle'] for role in anonymous['characters'])
    assert set(s.scr_delivery.display_roles(anonymous).values())=={''}
    edit(2,'bind_role',role_disposition='unnamed')
    row=next(row for row in s.editor_view(s.record(JOB))['rows'] if row['source']==2)
    assert row['role_disposition']=='unnamed' and not row['role']
    edit(3,'bind_role',role_disposition='non_role')
    saved=s.record(JOB)
    assert saved['rows'][3]['kind']=='non_dialogue'
    assert saved['lines'][3]==segments[3]['text']
    assert [row['source'] for row in s.editor_view(saved)['rows']]==[0,1,2]
    edit(3,'undo')
    assert not s.record(JOB).get('role_library')
    edit(1,'book_words',text='小周，你先下楼。')
    for i,name in enumerate(['周队','周队','小周','值班员']):
        rows=s.formal_view(s.record(JOB))['rows']
        assert len(rows)==4
        assert all(not r['role'] for r in rows[i:])
        edit(i,'bind_role',name=name,role_type='Role')
        if i==0:
            partial=s.record(JOB)
            mixed=s.recording_script({**partial,'confirmed_content_only':True},synthetic=True)
            roles=s.scr_delivery.display_roles(mixed)
            assert [roles[cue['character']] for cue in mixed['cues']]==['周队','','','']
            s.confirm_recording(JOB,dict(revision=partial['revision'],cues=[partial['rows'][0]['cue_id']]),request)

    current=s.record(JOB)
    assert current['rows'][1]['subtitle_text']=='小周，你先下楼。'
    assert not any(r.get('role_disposition') for r in current['rows'])
    assert current['lines'][1]==segments[1]['text']
    assert len(s.formal_view(current)['rows'])==4
    s.confirm_recording(JOB,dict(revision=current['revision']),request)


def test_answer_conflicts_with_speaker_cluster():
    rows = [dict(text=text, speaker='S01', start=i*2, end=i*2+1)
            for i,text in enumerate(['我是周瑞，车在楼下。','小周，你先下楼。','好，我在楼下等你。'])]
    hint=s.scr_import.video_roles(rows)[2]
    assert hint['name']=='小周' and hint['segment']==1 and '冲突' in hint['reason']
    rows[2]['start']=9
    assert s.scr_import.video_roles(rows)[2]['name']=='周瑞'

def test_recording_review_original_components_and_clock(tmp_path):
    from pathlib import Path
    play = pytest.importorskip('playwright.sync_api').sync_playwright
    site = Path(s.__file__).parent
    with play() as pw:
        browser=pw.chromium.launch(channel='chrome')
        page=browser.new_page()
        errors=[]
        page.on('pageerror',lambda e:errors.append(str(e)))
        page.route('**/*',lambda r:r.fulfill(body='<main id="workspace" data-scr-desk="dubbing"><section id="host"></section></main>',content_type='text/html'))
        page.goto('http://fixture.test/')
        page.add_style_tag(path=site/'scr-source-table.css')
        for js in ['cue-tools.js','scr-delivery.js']:
            page.add_script_tag(path=site/js)
        page.evaluate("""()=>{
          const cues=[{id:'a',text:'等我。',role:'小周',reviewable:true,start:'01:00:59;29',end:'01:01:00;02'},
            {id:'b',text:'好。',role:'周队',reviewable:true,start:'01:01:01;02',end:'01:01:02;10'}];
          const state={scope:{director:true,job:'j'},credits:{},initial_cast:[],revision:1,decisions:{},
            return:{id:'r',status:'ready',can_undo:true,findings:[],retake_cues:[],
              cue_timing:{b:{mode:'manual',start:'01:01:02;03',end:'01:01:03;11'}}}};
          window.ScrReview={load:async(p,path)=>path?{cues,segments:[]}:state,filenames:()=>[],status:()=>'已完成',audioPath:()=>'/audio',processing:()=>false};
          ScrDelivery.mount(document.querySelector('#host'),'p',()=>window.loaded=true,()=>{});
        }""")
        page.wait_for_function("window.loaded || !document.getElementById('finalStatus').textContent.includes('正在读取')",timeout=3000)
        assert not errors and page.evaluate("!!window.loaded"),(errors,page.locator('#finalStatus').inner_text())
        assert page.locator('#reviewOriginal .sourceTimecode').all_inner_texts()==[
            '01:00:59;29-\n01:01:00;02','01:01:02;03-\n01:01:03;11']
        for id in ['reviewFollow','reviewUndo','reviewDirectionLog','submitRetake','deliveryCredits','signFinal','signedFiles']:
            assert page.locator('#'+id).count()==1
        assert page.locator('#reviewUndo').is_enabled()
        assert page.locator('#signedFiles [data-kind]').count()==2
        browser.close()


def test_recording_review_independent_changes_and_undo(monkeypatch):
    from fractions import Fraction
    from scr_delivery import compare, review_choice, signed_script
    cue={'id':'a','in':'01:00:08:12','out':'01:00:11:13','text':'小周，先下楼。','character':'r'}
    script={'cues':[cue]}
    seg=dict(text='小周，快下楼。',start=9,end=11)
    found=compare(script,[seg],Fraction(25),'01:00:00:00')
    assert {f['kind'] for f in found}=={'改词','时间偏移'}
    for selected in ['改词','时间偏移']:
        decisions={f['id']:review_choice(dict(action='actual' if f['kind']==selected else 'keep'),f) for f in found}
        result,=signed_script(script,found,decisions)
        assert result['text']==(seg['text'] if selected=='改词' else cue['text'])
        assert result['in']==('01:00:09:00' if selected=='时间偏移' else cue['in'])
    request=SimpleNamespace(state=SimpleNamespace(author='director'))
    draft={}
    state=s.flow_state(draft)
    work=state['return']=dict(id='ref',findings=found,retake_cues=[])
    s.remember_review_edit(state,work,'director',list(decisions),cue='a')
    state['decisions'].update(decisions)
    work['cue_timing']={'a':dict(start='01:00:09:00',end='01:00:11:00')}
    monkeypatch.setattr(s,'delivery_scope',lambda *_:{})
    monkeypatch.setattr(s,'delivery_record',lambda *_:draft)
    monkeypatch.setattr(s,'save',lambda *_:None)
    s.undo_review(TASK,request,dict(revision=0,reference='ref'))
    assert not work['cue_timing'] and not state['decisions']


def test_episode_clues_authorization_revision_and_status(tmp_path,monkeypatch):
    another=TASK[:-1]+('2' if TASK[-1]!='2' else '3')
    root=TASK[:-1]+('5' if TASK[-1]!='5' else '6')
    member=dict(id=TASK,role='editor',name='第一集',parent_id=root,job=JOB)
    units=[dict(id=root,role='owner',name='长篇'),member,dict(id=another,name='其他项目',role='owner')]
    req=SimpleNamespace(state=SimpleNamespace(author='iam:fixture'))
    monkeypatch.setattr(s,'STATE',tmp_path)
    monkeypatch.setattr(s,'scr_trial',lambda *_:True)
    monkeypatch.setattr(s.scr_workspace,'enabled',lambda:True)
    monkeypatch.setattr(s.scr_workspace,'iam',lambda *_:units)
    monkeypatch.setattr(s.episode_dispatch,'status',lambda *_:{})
    job=dict(id=JOB,revision=7,rows=[dict(role='小周',bound_role=True,status='ready'),dict(role='S02',status='review')],
             scr_analysis='transcribing',scr_analysis_message='第 2/7 段',scr_analysis_phase='transcribe')
    s.save(job)
    initial=s.project_activity(req)['items'][0]
    assert initial['progress']=='2/7 段' and 'notes' not in initial
    body=dict(kind='角色与别名',text='小周又称阿周',revision=0)
    result=s.maintain_clue(TASK,body,req)
    assert result['items'][0]['version']==7
    with pytest.raises(HTTPException) as err:s.maintain_clue(TASK,body,req)
    assert err.value.status_code==409
    s.maintain_clue(TASK,dict(body,id=result['items'][0]['id'],revision=1,text='小周又称阿周、周师傅'),req)
    job.update(revision=8,scr_analysis='ready')
    s.save(job)
    s.chapters.write(s.scr_media_cache(job,'chapters'),dict(status='done',items=[dict(start=0,summary='小周出门。')]))
    root_view=s.project_activity(req,root)['items']
    assert len(root_view)==2
    entry=root_view[1]
    assert entry['state']=='ready' and entry['roles']=={'小周':''} and entry['scenes'][0]['text']=='小周出门。'
    assert entry['notes']['items'][0]['text'].endswith('周师傅') and entry['notes']['items'][0]['version']==7
    assert len(s.project_activity(req,another)['items'])==1
    member['role']='reader'
    with pytest.raises(HTTPException) as err:s.maintain_clue(TASK,body,req)
    assert err.value.status_code==403
    units.remove(member)
    assert len(s.project_activity(req,root)['items'])==1
    with pytest.raises(HTTPException) as err:s.project_activity(req,TASK)
    assert err.value.status_code==403


def test_project_continuity_reads_current_authorized_heads(tmp_path,monkeypatch):
    monkeypatch.setattr(s,'STATE',tmp_path)
    monkeypatch.setattr(s,'scr_trial',lambda *_:True)
    monkeypatch.setattr(s.scr_workspace,'enabled',lambda:True)
    req=SimpleNamespace(state=SimpleNamespace(scr_delivery={'project':TASK}))
    units=[dict(id=TASK,parent_id='serial',job=JOB,name='第 117 集')]
    monkeypatch.setattr(s.scr_workspace,'iam',lambda *_:units)
    draft=dict(id=JOB,scr_scenario='video')
    s.save(draft)
    s.chapters.write(s.scr_media_cache(draft,'chapters'),dict(status='done',items=[dict(start=1,summary='通行证编号已核实')]))
    def write(i,role,root='serial'):
        key=f'{i:032x}'
        assert key!=JOB
        if not any(u['job']==key for u in units):
            units.append(dict(id=str(i),parent_id=root,name=f'第 {i} 集',job=key))
        s.save(dict(id=key,scr_analysis='ready',rows=[dict(status='ready',role=role,role_edited=True,
               subtitle_text='我是周队。',**{'in':'01:00:01:00'})]))
        s.chapters.write(s.STATE/(key+'.chapters'),dict(status='done',items=[
           dict(start=12,summary='发现通行证编号异常' if i==21 else '他们抵达车站')]))
    def result():
        view=dict(draft,rows=[dict(video_hint=dict(name='周队',reason='自报身份'),role='')])
        return s.with_project_roles(view,req)['rows'][0]['video_hint']
    for i in range(1,121):
        if i!=117:write(i,'周明' if i==21 else 'S01')
    write(130,'周林','other')
    assert result()['name']=='周明' and '第 21 集' in result()['reason']
    assert s.chapter_list(JOB,req)['items'][0]['related']==[dict(episode='第 21 集',start=12,text='发现通行证编号异常')]
    assert 'related' not in s.chapter_list(JOB)['items'][0]
    write(21,'周宁')
    assert result()['name']=='周宁'
    write(120,'周洋')
    assert not result()['name'] and '多人' in result()['reason']
    units[:]=units[:1]
    assert result()['name']=='周队'
    assert 'related' not in s.chapter_list(JOB,req)['items'][0]


def test_legacy_audio_analysis_enters_configured_transcript_workflow(tmp_path,monkeypatch):
    monkeypatch.setattr(s,'STATE',tmp_path)
    monkeypatch.setattr(s,'scr_trial',lambda *_:True)
    monkeypatch.setattr(s.scr_workspace,'enabled',lambda:True)
    parent=TASK[:-1]+'1'
    members=[dict(id=parent,role='owner'),dict(id=TASK,role='editor',parent_id=parent)]
    scope=dict(project=TASK,role='editor',job=JOB)
    monkeypatch.setattr(s.scr_workspace,'iam',lambda _request,path:members if path=='/v1/scr-workspace' else scope)
    jobs=[]
    monkeypatch.setattr(s.pool,'submit',lambda fn,*args:jobs.append((fn,args)))
    summarized=[]
    monkeypatch.setattr(s,'start_chapters',lambda d:summarized.append(d['id']))
    req=SimpleNamespace(state=SimpleNamespace(scr_delivery=scope,scr_role='editor'))
    s.choose_workflow(parent,dict(type='video',revision=0),req)
    draft=dict(id=JOB,revision=2,status='待校对',kind='media',rate='25',origin='01:00:00:00',
               duration=5,media='demo.wav',scr_media_only=True,scr_scenario='original',scr_analysis='ready',
               lines=['我是周队。','我接到了。','出发。'],rows=[],segments=[])
    for i,(text,speaker,role) in enumerate(zip(draft['lines'],['S1','S2','S1'],['S1','张姐','S1'])):
        draft['segments'].append(dict(text=text,start=i,end=i+1,speaker=speaker))
        draft['rows'].append(dict(line=i,a=0,b=len(text),order=i,cue_id=str(i+1)*32,
            role=role,role_edited=i==1,subtitle_text=text,status='review',ids=[i],
            **{'in':f'01:00:0{i}:00','out':f'01:00:0{i+1}:00'}))
    s.save(draft)
    original=(tmp_path/JOB).read_bytes()
    staged=dict(draft)
    s.scr_revision.mark(staged,draft,'旧模式的候选')
    staged['scr_analysis']='ready'
    s.scr_reel.put(s.proposal_path(JOB),staged)
    assert s.read_scr_timecode(TASK,req)['scenario']=='video'
    assert (tmp_path/JOB).read_bytes()==original

    result=s.analyze_existing(JOB,dict(scenario='video',revision=2),req)
    assert result['transcript_activated']
    assert (tmp_path/(JOB+'.before-transcript-2')).read_bytes()==original
    assert len(list(tmp_path.glob(JOB+'.prior-workflow-*')))==1
    fn,args=jobs.pop()
    fn(*args)

    current=s.record(JOB)
    assert current['scr_scenario']=='video' and current['scr_analysis']=='ready'
    assert current['segments']==draft['segments'] and current['lines']==draft['lines']
    assert summarized==[JOB]
    assert [[row[k] for k in ('cue_id','in','out')] for row in current['rows']]==[
        [row[k] for k in ('cue_id','in','out')] for row in draft['rows']]
    assert [row['role'] for row in current['rows']]==['','张姐','']
    view=s.review_view(current)
    assert view['rows'][2]['video_hint']['name']=='周队'
    assert view['rows'][2]['video_hint']['segment']==0
    assert not s.proposal_path(JOB).exists()

    revision=current['revision']
    s.analyze_existing(JOB,dict(scenario='video',revision=revision),req)
    fn,args=jobs.pop()
    fn(*args)
    assert s.record(JOB)['rows']==current['rows']
    assert len(summarized)==2
    assert not s.proposal_path(JOB).exists()


def test_role_analysis_shows_a_speaker_group_until_name_is_supported():
    segments=[dict(text='我去开门。',speaker='voice-a',start=i,end=i+1) for i in range(2)]
    segments.append(dict(text='单独一段。',start=3,end=4))
    hints=s.scr_import.video_roles(segments,[dict(start=0,end=4,summary='周队出现')])
    assert [hint.get('speaker_group') for hint in hints]==[1,1,None]
    assert not any(hint.get('name') for hint in hints)
    rows=[dict(status='ready',role='周队',role_edited=True,ids=[0])]
    hint=s.scr_import.video_roles(segments,rows=rows)[1]
    assert hint==dict(name='周队',segment=0,reason='同一说话人的其他台词已确认角色')


def test_legacy_review_reloads_into_transcript_table(tmp_path,monkeypatch):
    from test_scr_import_context import SITE, TRIAL
    from urllib.parse import urlparse
    play=pytest.importorskip('playwright.sync_api').sync_playwright
    monkeypatch.setattr(s,'STATE',tmp_path)
    monkeypatch.setattr(s,'scr_trial',lambda *_:True)
    monkeypatch.setattr(s.scr_workspace,'enabled',lambda:True)
    scope=dict(project=TASK,role='editor',job=JOB)
    req=SimpleNamespace(state=SimpleNamespace(scr_delivery=scope,scr_role='editor',author='fiction'))
    member=dict(id=TASK,role='owner',job=JOB,ready=True,workflow=dict(type='video'),name='虚构项目')
    monkeypatch.setattr(s.scr_workspace,'iam',lambda _request,path:[member] if path=='/v1/scr-workspace' else scope)
    monkeypatch.setattr(s.pool,'submit',lambda fn,*args:fn(*args))
    monkeypatch.setattr(s,'start_chapters',lambda _:None)
    s.choose_workflow(TASK,dict(type='video',revision=0),req)
    media=tmp_path/'fiction.mp4'
    subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','color=size=160x90:rate=25',
        '-t','5','-c:v','libx264','-movflags','+faststart',str(media)],check=True)
    segments=[dict(text='我是周队。',speaker='A',start=0,end=1),
              dict(text='下一站见。',speaker='A',start=2,end=3),
              dict(text='好。',speaker='B',start=3,end=4)]
    draft=dict(id=JOB,revision=2,status='待校对',kind='media',rate='25',origin='00:00:00:00',
               duration=5,media='fiction.mp4',scr_media_only=True,scr_scenario='original',scr_analysis='ready',
               lines=[seg['text'] for seg in segments],segments=segments,rows=[])
    for i,seg in enumerate(segments):
        draft['rows'].append(dict(line=i,a=0,b=len(seg['text']),order=i,cue_id=str(i+1)*32,
            role=seg['speaker'],subtitle_text=seg['text'],status='review',ids=[i],
            **{'in':f"00:00:0{seg['start']}:00",'out':f"00:00:0{seg['end']}:00"}))
    s.save(draft)
    writes=[]
    batch_writes=[]
    def route(r):
        path=urlparse(r.request.url).path
        name=path.rsplit('/',1)[-1]
        if name=='document':
            html=(TRIAL/'document.html').read_text().replace('<title>','<meta name="ttd-scr-workspace" content="1"><title>')
            return r.fulfill(content_type='text/html',body=s.with_cast_panel(html))
        if name=='projects':
            return r.fulfill(json=dict(account='fiction',projects=[member]))
        if name=='workspace':
            d=s.record(JOB)
            return r.fulfill(json=dict(s.get_workspace(JOB,True,req),
                scr_scenario=d['scr_scenario'],scr_analysis=d['scr_analysis']))
        if name==JOB and r.request.method=='PATCH':
            batch_writes.append(r.request.post_data_json)
            return r.fulfill(json=dict(s.edit(JOB,batch_writes[-1],req),scr_role='editor'))
        if name==JOB:
            return r.fulfill(json=dict(s.review_view(s.record(JOB)),scr_role='editor'))
        if name=='dialogue-analysis' and r.request.method=='POST':
            writes.append(r.request.post_data_json)
            return r.fulfill(json=s.analyze_existing(JOB,writes[-1],req))
        if name=='dialogue-analysis':
            return r.fulfill(json=s.dialogue_analysis(JOB))
        if name=='source-review':
            return r.fulfill(path=SITE/'index.html')
        if name=='media':
            return r.fulfill(path=media,content_type='video/mp4')
        for root in (TRIAL,SITE):
            if name.endswith(('.css','.js')) and (root/name).is_file():
                return r.fulfill(path=root/name)
        return r.fulfill(json=dict(items=[],notes={},ranges={},versions=[],rows=[]))
    with play() as browser_tools:
        browser=browser_tools.chromium.launch(channel='chrome',headless=True)
        page=browser.new_page(viewport=dict(width=1400,height=900))
        page.set_default_timeout(8000)
        page.route('**/*',route)
        page.goto('http://fixture.test/document#'+JOB)
        frame=page.frame_locator('#sourceReview')
        frame.get_by_text('下一站见。',exact=True).first.wait_for()
        assert frame.locator('.sourceProjectedRow').count()==0
        page.locator('#scrAnalysisRetry').click()
        page.get_by_role('button',name='开始分析',exact=True).click()
        frame.locator('.sourceProjectedRow.sourceSheetHeader').wait_for()
        assert [loc.inner_text() for loc in frame.locator('.sourceProjectedRow .sourceTimecode').all()]==[
            '00:00:00:00-\n00:00:01:00','00:00:02:00-\n00:00:03:00','00:00:03:00-\n00:00:04:00']
        evidence=frame.locator('.videoEvidence:visible')
        assert evidence.get_by_text('候选 · 周队',exact=True).count()==2
        assert evidence.get_by_text('说话人 2',exact=True).count()==1
        assert evidence.get_by_role('button',name='查看依据',exact=True).count()>=1
        previews=evidence.get_by_role('button',name='查看片段',exact=True)
        assert previews.count()==3
        page.wait_for_function('media.videoWidth===160')
        previews.first.click()
        page.locator('.cue-video-popover').wait_for()
        page.locator('.cue-video-popover').wait_for(state='detached')
        assert writes==[dict(revision=2,scenario='video')]
        page.set_viewport_size(dict(width=390,height=900))
        assert frame.get_by_text('下一站见。',exact=True).first.is_visible()
        frame.get_by_role('button',name='批量确认台词',exact=True).click()
        dialog=frame.get_by_role('dialog',name='批量确认台词')
        dialog.get_by_label('全选当前筛选').check()
        dialog.get_by_role('checkbox').last.uncheck()
        dialog.get_by_role('button',name='确认 2 句').click()
        dialog.wait_for(state='hidden')
        assert len(batch_writes)==1 and batch_writes[0]['rows']==[0,1]
        assert [r['status'] for r in s.record(JOB)['rows']]==['ready','ready','review']
        assert [r['role'] for r in s.record(JOB)['rows']]==['','','']
        assert [r['in'] for r in s.record(JOB)['rows']]==['00:00:00:00','00:00:02:00','00:00:03:00']
        browser.close()


def test_project_type_selector_and_individual_override(tmp_path,monkeypatch):
    from test_scr_import_context import SITE, TRIAL
    from urllib.parse import urlparse
    play=pytest.importorskip('playwright.sync_api').sync_playwright
    monkeypatch.setattr(s,'STATE',tmp_path)
    monkeypatch.setattr(s,'scr_trial',lambda *_:True)
    monkeypatch.setattr(s.scr_workspace,'enabled',lambda:True)
    root=dict(id=TASK[:-1]+'1',role='owner',has_units=True,name='同一项目',job=None)
    child=dict(id=TASK,role='editor',unit_kind='episode',parent_id=root['id'],name='第 1 集',job=None)
    sibling=dict(id=TASK[:-1]+'2',role='editor',unit_kind='episode',parent_id=root['id'],name='第 2 集',job=None)
    operator=dict(id='fixture',name='测试账号')
    members=[root,child,sibling]
    request=SimpleNamespace(state=SimpleNamespace(author='fixture'))
    monkeypatch.setattr(s.scr_workspace,'iam',lambda _,path:operator if path=='/v1/me' else [dict(row) for row in members])
    def route(r):
        path=urlparse(r.request.url).path
        name=path.rsplit('/',1)[-1]
        if name=='workflow':
            return r.fulfill(json=s.choose_workflow(path.split('/')[-2],r.request.post_data_json,request))
        if name=='projects':
            return r.fulfill(json=s.scr_projects(request))
        if name=='processing':
            return r.fulfill(json=dict(ready=False))
        if not name:
            return r.fulfill(path=TRIAL/'scr-workspace.html')
        for folder in (TRIAL,SITE):
            if name.endswith(('.css','.js')) and (folder/name).is_file():
                return r.fulfill(path=folder/name)
        return r.fulfill(json=dict(items=[],notes={},ranges={},versions=[],rows=[]))
    with play() as browser_tools:
        browser=browser_tools.chromium.launch(channel='chrome',headless=True)
        page=browser.new_page(viewport=dict(width=1300,height=900))
        page.set_default_timeout(6000)
        page.route('**/*',route)
        page.goto('http://fixture.test/?task='+TASK)
        page.get_by_role('button',name='项目默认类型',exact=True).click()
        page.locator('#flowOptions [data-kind="foreign"]').click()
        page.locator('#flowDialog').wait_for(state='hidden')
        assert s.read_workflow(root['id'])['type']=='foreign'
        page.locator('#batch').click()
        assert page.locator('#batchType').input_value()=='foreign'
        page.locator('#batchType').select_option('video')
        page.wait_for_function("!document.getElementById('batchType').disabled")
        assert s.read_workflow(root['id'])['type']=='video'
        page.locator('#cancelBatch').click()
        page.get_by_text('第 1 集',exact=True).first.click()
        assert page.locator('#flowName').inner_text()=='音视频转文档'
        page.get_by_role('button',name='修改任务类型').click()
        page.locator('#flowOptions [data-kind="original"]').click()
        page.locator('#flowDialog').wait_for(state='hidden')
        assert page.locator('#flowName').inner_text()=='中文片配音'
        page.get_by_text('第 2 集',exact=True).first.click()
        assert page.locator('#flowName').inner_text()=='音视频转文档'
        page.reload()
        page.get_by_text('第 1 集',exact=True).first.click()
        assert page.locator('#flowName').inner_text()=='中文片配音'
        page.get_by_role('button',name='修改任务类型').click()
        page.get_by_role('button',name='恢复项目默认').click()
        page.locator('#flowDialog').wait_for(state='hidden')
        assert page.locator('#flowName').inner_text()=='音视频转文档'
        page.set_viewport_size(dict(width=390,height=860))
        assert page.get_by_role('button',name='修改任务类型').is_visible()
        members.remove(root)
        assert s.scr_projects(request)['projects'][0]['inherited_type']=='video'
        browser.close()


def test_project_overview_summarizes_actual_task_types():
    import os
    from pathlib import Path
    from urllib.parse import urlparse
    from test_scr_import_context import SITE, TRIAL

    play=pytest.importorskip('playwright.sync_api').sync_playwright
    root=dict(id=TASK[:-1]+'1',role='owner',has_units=True,name='《镇河先生》',job=None)
    children=[
        dict(id=TASK[:-1]+'2',role='editor',unit_kind='episode',parent_id=root['id'],name='001',
             job='a'*32,ready=True,draft_scenario='video'),
        dict(id=TASK,role='editor',unit_kind='episode',parent_id=root['id'],name='002',
             job='b'*32,ready=True,workflow={'type':'original','revision':2}),
    ]
    neighbors=[dict(id=TASK[:-1]+str(i),role='editor',name=name,job=None)
               for i,name in enumerate(('《海岸来信》','《远山》','《夜渡信号》','《江河纪事》','对白验收项目'),4)]
    writes=[]
    def route(call):
        path=urlparse(call.request.url).path
        name=path.rsplit('/',1)[-1]
        if call.request.method not in ('GET','HEAD'):
            writes.append(path)
        if name=='projects':
            return call.fulfill(json=dict(projects=[root,*children,*neighbors],account='fixture',name='预览账号',series_support=True))
        if name=='activity':
            return call.fulfill(json=dict(items=[
                dict(id=task['id'],state='ready',count=count) for task,count in zip(children,(293,231))
            ]))
        if name=='processing':
            task=next(item for item in children if item['id']==path.split('/')[-2])
            return call.fulfill(json=dict(ready=task['ready'],job=task['job'],scr_analysis='ready'))
        if path=='/':
            html=(TRIAL/'scr-workspace.html').read_text().replace('<body>','<body data-workspace-mode="employee">',1)
            return call.fulfill(body=html,content_type='text/html')
        for folder in (TRIAL,SITE):
            if name.endswith(('.css','.js')) and (folder/name).is_file():
                return call.fulfill(path=folder/name)
        return call.fulfill(json=dict(items=[],notes={},ranges={},versions=[],rows=[]))

    with play() as browser_tools:
        browser=browser_tools.chromium.launch(channel='chrome',headless=True)
        page=browser.new_page(viewport=dict(width=1440,height=900),color_scheme='dark')
        page.route('**/*',route)
        page.goto('http://fixture.test/')
        project=page.get_by_role('button',name='《镇河先生》',exact=True)
        project.click()
        panel=page.locator('#projectOverview')
        assert panel.is_visible()
        assert page.locator('#title').inner_text()=='《镇河先生》'
        assert panel.locator('li').all_inner_texts()==['中文片配音\n1 项','音视频转文档\n1 项']
        assert page.locator('#flowStrip').is_hidden()
        assert page.locator('#projectTypeDefault').is_hidden()
        assert page.locator('#scriptSubtask').is_hidden()
        page.locator('#flowDefault').click()
        assert page.locator('#flowDialog').is_visible()
        page.locator('#flowClose').click()
        page.locator('#query').fill('001')
        assert page.locator('#tasks .row').count()==1
        assert panel.locator('li').count()==2
        page.locator('#query').clear()
        page.locator('#tasks .row').first.click()
        assert page.locator('#flowName').inner_text()=='音视频转文档'
        page.locator('#open').wait_for(state='visible')
        project.click()
        assert panel.is_visible()
        if folder:=os.environ.get('SCR_HOME_SCREENSHOTS'):
            screenshots=Path(folder)
            page.mouse.move(1,1)
            page.evaluate('pollActivity()')
            page.screenshot(path=screenshots/'项目管理-深色.png',full_page=True)
            page.emulate_media(color_scheme='light')
            page.screenshot(path=screenshots/'项目管理-浅色.png',full_page=True)
        page.set_viewport_size(dict(width=390,height=850))
        page.emulate_media(color_scheme='dark')
        assert panel.is_visible()
        assert page.evaluate('document.documentElement.scrollWidth === innerWidth')
        if folder:
            page.screenshot(path=screenshots/'项目管理-窄窗.png',full_page=True)

        root['workflow']={'type':'video','revision':1}
        children[1]['workflow']={'type':'','revision':3}
        page.reload()
        project.click()
        assert panel.locator('li').all_inner_texts()==['音视频转文档\n2 项']
        assert page.locator('#projectTypeDefault').inner_text()=='项目默认 · 音视频转文档'

        root.pop('workflow')
        children[1].update(ready=False,job=None)
        page.reload()
        project.click()
        assert panel.locator('li').all_inner_texts()==['音视频转文档\n1 项','待设置类型\n1 项']
        assert not writes
        browser.close()
