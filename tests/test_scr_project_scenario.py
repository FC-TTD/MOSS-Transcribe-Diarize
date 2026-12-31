"""Project script type routing and truthful matching results, isolated from customer data."""
import copy
from pathlib import Path
import sys
from unittest.mock import patch

SITE = Path(__file__).resolve().parents[1]/'dialogue_cue'/'site'
with patch.object(sys, 'path', [str(SITE),*sys.path]):
    import service


def project(title, **kwargs):
    return dict(title=title,revision=2,frame_rate=dict(numerator=25,denominator=1,drop_frame=False),
                cues=[dict(text='这里是一座海岛。',role='解说',start='00:00:01:00',
                           end='00:00:02:00',id='island',reel='R1')],**kwargs)


def test_project_mode_respects_explicit_choices_and_non_trial():
    source=project('海岛来信_中文配音本')
    assert service.scr_import.import_project(source)['scr_scenario']=='original'
    token=service.scr_features.trial.set(True)
    try:
        draft=service.scr_import.import_project(source)
        assert draft['scr_scenario']=='foreign'
        assert service.scr_import.import_project(project('海岛来信',scenario='foreign'))['scr_scenario']=='foreign'
        manual=service.scr_import.import_project(dict(source,scenario='original'))
        assert service.scr_import.project_scenario(manual)=='original'
    finally:
        service.scr_features.trial.reset(token)


def test_recognized_foreign_speech_uses_existing_semantic_match(monkeypatch):
    job=service.scr_import.import_project(project('海岛来信'))
    job.update(id='c'*32,scr_detect_scenario=True)
    service.scr_attach_media(job,Path('sample.mov'),'1'*64,9,True)
    calls=[]
    def transcribe(key,draft,checkpoint):
        draft['segments']=[dict(start=1+i*2,end=2+i*2,text=text)
                           for i,text in enumerate(['An island.', 'In the ocean.', 'Far from here.'])]
    def translate(segments,folder,ask,progress):
        for s in segments:s.update(zh='一座岛。')
        calls.append('translate')
    def align(originals,speech,*args,**kwargs):
        assert originals==['这里是一座海岛。']
        assert speech[0]['original']=='An island.' and speech[0]['text']=='一座岛。'
        assert kwargs['references'][0]['role']=='解说'
        calls.append('match')
        return [dict(line=0,ids=[0],status='ready',reason='同义')]
    monkeypatch.setattr(service,'record',lambda key:copy.deepcopy(job))
    monkeypatch.setattr(service,'save',lambda state:job.update(copy.deepcopy(state)))
    monkeypatch.setattr(service,'transcribe',transcribe)
    monkeypatch.setattr(service.scr_reel,'translate',translate)
    monkeypatch.setattr(service,'align',align)
    service.process_scr_media(job['id'])
    assert calls==['translate','match'] and job['scr_scenario']=='foreign'
    assert job['scr_analysis']=='ready' and job['scr_analysis_steps']==['transcribe','translate','match','save']
    assert service.scr_import.match_counts(job)==dict(matched=1,pending=0)
    assert job['rows'][0]['subtitle_text']=='这里是一座海岛。'
    assert service.scr_import.project_scenario(dict(job,scr_scenario='original',scr_scenario_explicit=True))=='original'
    assert service.scr_import.project_scenario(dict(job,scr_scenario='original',segments=[dict(text='一座小岛')]*5))=='original'


def test_asr_or_candidate_times_alone_are_not_matches():
    job=dict(segments=[dict(text='An island.')],rows=[
        {'status':'review','ids':[0],'in':'01:00:01:00','out':'01:00:02:00'},
        {'status':'review','ids':[]}, {'status':'excluded','ids':[0]},
        {'status':'ready','ids':[]}, {'status':'ready','ids':[3]}])
    assert service.scr_import.match_counts(job)==dict(matched=0,pending=2)


def test_unknown_asr_never_replays_or_waits(tmp_path, monkeypatch):
    (tmp_path/'clip.wav').write_bytes(b'fixture')
    import pytest
    monkeypatch.setattr(service,'STATE',tmp_path)
    monkeypatch.setattr(service.shared_media,'draft_path',lambda *args: tmp_path/'clip.wav')
    monkeypatch.setattr(service,'historical_transcript',lambda *args: None)
    with patch.object(service.httpx,'Client') as client, patch.object(service.time,'sleep',side_effect=AssertionError('stale polling')):
        api = client.return_value.__enter__.return_value
        api.get.return_value.json.return_value = dict(status='unknown',error='node_unavailable')
        for long in (False,True):
            d=dict(media='clip.wav',moss_id='fixture',media_sha256='a'*64,resume_long_review=long)
            with pytest.raises(ValueError,match='转写节点暂不可用') as error:
                service.transcribe('fixture',d)
            assert not isinstance(error.value,service.ReviewTranscriptionUnavailable)
        api.post.assert_not_called()
        assert api.get.call_count==2


def test_stalled_model_is_advisory_and_resumes_same_id(tmp_path, monkeypatch):
    import time
    (tmp_path/'clip.wav').write_bytes(b'fixture')
    monkeypatch.setattr(service,'STATE',tmp_path)
    monkeypatch.setattr(service.shared_media,'draft_path',lambda *args: tmp_path/'clip.wav')
    monkeypatch.setattr(service,'historical_transcript',lambda *args: None)
    stale=dict(status='loading_model',updated_at=time.time()-360)
    assert not service.scr_reel.waiting_for_model(dict(stale,updated_at=time.time()))
    assert not service.scr_reel.waiting_for_model(dict(stale,status='transcribing'))
    with patch.object(service.httpx,'Client') as client, patch.object(service.time,'sleep'):
        api = client.return_value.__enter__.return_value
        api.get.return_value.json.side_effect=[stale,stale,dict(status='done'),dict(segments=[{'text':'ok'}])]
        d=dict(media='clip.wav',moss_id='fixture',media_sha256='a'*64)
        log=[]
        service.transcribe('fixture',d,lambda item:log.append(item['asr_waiting']))
        assert log==[True,False] and d['segments']==[{'text':'ok'}]
        api.post.assert_not_called()


def test_chunked_unknown_never_resubmits(tmp_path):
    import pytest,time
    reel=service.scr_reel
    reel.put(tmp_path/'0-30000.json',{'job':'fixture'})
    with patch.object(service.httpx,'Client') as client, patch.object(service.time,'sleep'):
        api=client.return_value
        api.get.return_value.json.side_effect=[dict(status='loading_model',updated_at=time.time()-400),
            dict(status='unknown',error='node_unavailable')]
        log=[]
        with pytest.raises(reel.TranscriptionUnconfirmed,match='转写节点暂不可用'):
            reel.chunk(api,'https://example.invalid',None,tmp_path,0,30000,notify=log.append)
        assert log==[True]
        api.post.assert_not_called()
