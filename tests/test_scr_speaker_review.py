import hashlib
import subprocess

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from test_scr_import_context import service as s

PROJECT='00000000-0000-0000-0000-000000000001'
ACTOR='iam:00000000-0000-0000-0000-000000000010'
LEFT='a'*32
RIGHT='b'*32


def create_clip(path,video):
    subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','sine=frequency=440:sample_rate=16000',
                    *(['-f','lavfi','-i','color=c=blue:s=160x90:r=25','-c:v','libx264'] if video else []),
                    '-t','5',str(path)],check=True)


def draft(root,job,video):
    folder=root/job
    folder.mkdir()
    media=folder/('fixture.mp4' if video else 'fixture.wav')
    create_clip(media,video)
    rows=[]
    segments=[]
    words=['台词甲','台词乙','台词丙','台词丁']
    for i,text in enumerate(words):
        segments.append(dict(id=('90-0' if i==3 else '0-'+str(i)),speaker='S01',
                             start=i,end=i+0.8,text=text))
        rows.append(dict(line=i,a=0,b=len(text),order=i,role='',status='review',
                         subtitle_text=text,ids=[i],cue_id=job[0]*31+str(i),transcript_line=True,
                         **{'in':f'01:00:0{i}:00','out':f'01:00:0{i}:20'}))
    return dict(id=job,revision=1,kind='media',lines=words,rows=rows,segments=segments,
                scr_media_only=True,scr_scenario='video',media=media.name,rate='25',origin='01:00:00:00',
                duration=5,status='待校对',media_sha256=hashlib.sha256(media.read_bytes()).hexdigest())


@pytest.mark.parametrize('video',[True,False])
def test_cross_task_speaker_review_uses_iam_and_actual_streams(tmp_path,monkeypatch,video):
    state=tmp_path/'state'
    root=tmp_path/'data'
    cache=tmp_path/'analysis'
    for folder in (state,root,cache):
        folder.mkdir()
    monkeypatch.setenv('CUE_ACCESS_MODE','employee-workspace')
    monkeypatch.setenv('CUE_INGRESS_CLIENT_TLS','1')
    monkeypatch.setenv('SCR_WORKSPACE_RELEASE','0.10.36')
    monkeypatch.setenv('CUE_SCR_ANALYSIS_CACHE',str(cache))
    monkeypatch.setattr(s,'STATE',state)
    monkeypatch.setattr(s,'ROOT',root)
    tasks={job:dict(id=PROJECT[:-1]+str(i),parent_id=PROJECT,job=job,name=f'第{i}集',role='editor')
           for i,job in enumerate((LEFT,RIGHT),2)}
    hidden=set()
    def iam(request,path,method='GET',body=None):
        if path=='/v1/scr-workspace':
            return [task for jid,task in tasks.items() if jid not in hidden]
        if path.startswith('/v1/scr-workspace/jobs/'):
            job=path.split('/')[-1]
            if job in hidden:
                raise HTTPException(403,'无此任务权限')
            task=tasks[job]
            if task['role']=='reader' and method=='POST':
                raise HTTPException(403,'只读')
            return dict(project=task['id'],role=task['role'])
        raise AssertionError(path)
    monkeypatch.setattr(s.scr_workspace,'iam',iam)
    for job in (LEFT,RIGHT):
        fixture=draft(root,job,video)
        fixture['rows'][1].update(role='人工姓名',role_edited=True)
        fixture['rows'][2].update(role_disposition='unnamed',bound_role=True)
        s.save(fixture)

    main=f'/api/jobs/{LEFT}/speaker-review'
    sibling=f'/api/jobs/{RIGHT}/speaker-review'
    with TestClient(s.app,headers={'X-Auth-Subject':ACTOR}) as client:
        groups=client.get(main).json()['groups']
        left=next(g for g in groups if g['job']==LEFT)
        right=next(g for g in groups if g['job']==RIGHT)
        assert [g['total'] for g in groups]==[3,1,3,1]
        assert left['retained']==right['retained']==2
        mode='video' if video else 'audio'
        assert left['kind']==right['kind']==mode
        change=dict(action='name',name='验收角色',revision=0)
        assert client.post(main,json={'from':left['id'],**change}).json()=={'revision':1}
        assert client.post(main,json={'from':left['id'],**change}).status_code==409
        assert client.get('/api/jobs/'+RIGHT).json()['rows'][0]['role']==''
        proof=[dict(id=group['cues'][0]['id'],mode=mode) for group in (left,right)]
        link=dict(action='link',**{'from':left['id'],'to':right['id']},revision=1,checked=proof)
        assert client.post(main,json=link).status_code==422
        assert client.post(main,json={**link,'confirmed':True}).status_code==422
        for route,pick in zip((main,sibling),proof):
            clip=f"{route}/clip/{pick['id']}?mode={mode}"
            response=client.get(clip,headers={'Range':'bytes=0-63'})
            assert response.status_code==206 and response.content[4:8]==b'ftyp'
            if not video:
                assert client.get(clip.replace('mode=audio','mode=video')).status_code==404
        hidden.add(RIGHT)
        assert client.get(sibling+'/clip/'+proof[1]['id'],params={'mode':mode}).status_code==403
        assert client.post(main,json={**link,'confirmed':True}).status_code==422
        hidden.clear()
        tasks[RIGHT]['role']='reader'
        assert client.post(main,json={**link,'confirmed':True}).status_code==403
        tasks[RIGHT]['role']='editor'
        assert client.post(main,json={**link,'confirmed':True}).json()=={'revision':2}
        for job in (LEFT,RIGHT):
            result=client.get('/api/jobs/'+job).json()['rows']
            assert [r['role'] for r in result]==['验收角色','人工姓名','','']
            assert result[2]['role_disposition']=='unnamed'
            assert result[0]['speaker_group']!=result[3]['speaker_group']
            assert s.record(job)['rows'][0]['role']==''
        left_snapshot=s.record(LEFT)
        left_snapshot['rows']=s.scr_speakers.projected(left_snapshot,left_snapshot['rows'],state)
        left_snapshot['scr_speaker_frozen']=True
        assert client.post(main,json={**change,'from':left['id'],'revision':2,'name':'更新角色'}).json()=={'revision':3}
        assert s.review_view(left_snapshot)['rows'][0]['role']=='验收角色'
        assert client.get('/api/jobs/'+RIGHT).json()['rows'][0]['role']=='更新角色'
