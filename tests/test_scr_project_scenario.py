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
