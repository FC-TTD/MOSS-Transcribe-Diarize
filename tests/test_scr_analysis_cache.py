import json
from uuid import uuid4

import pytest


def test_nas_cache_routes_analysis_and_preserves_legacy(monkeypatch, tmp_path):
    import service

    state = tmp_path/'state'
    state.mkdir()
    nas = tmp_path/'nas'
    nas.mkdir()
    monkeypatch.setattr(service,'STATE',state)
    monkeypatch.setenv('CUE_SCR_ANALYSIS_CACHE',str(nas))
    project, key, generation = str(uuid4()), uuid4().hex, uuid4().hex
    draft=dict(id=key,scr_cache_project=project,scr_media_generation=generation)
    stem=key+'-'+generation
    archived=state/(stem+'.chapters')
    original=json.dumps(dict(status='done',items=[dict(summary='虚构段落')]))
    archived.write_text(original)
    raw=state/(stem+'.asr-parts')
    raw.mkdir()
    (raw/'R1').mkdir()
    (raw/'R1'/'0-90000.json').write_text('{"job":"previous-part"}')
    (raw/'R1'/'source.wav').write_bytes(b'fixture')
    assert service.scr_media_cache(draft,'chapters')==archived
    chapters=service.scr_media_cache(draft,'chapters',write=True)
    assert chapters==nas/project/archived.name and json.loads(chapters.read_text())==json.loads(original)
    assert service.scr_media_cache(draft,'chapters')==chapters
    parts=service.scr_media_cache(draft,'asr-parts',write=True)
    assert parts.parent==nas/project
    assert (parts/'R1'/'0-90000.json').read_text()=='{"job":"previous-part"}'
    assert not (parts/'R1'/'source.wav').exists()
    assert archived.read_text()==original and (raw/'R1'/'source.wav').read_bytes()==b'fixture'
    other=dict(draft,scr_cache_project=str(uuid4()))
    assert service.scr_media_cache(other,'chapters',write=True)!=chapters
    monkeypatch.setenv('CUE_SCR_ANALYSIS_CACHE',str(tmp_path/'missing'))
    with pytest.raises(ValueError,match='NAS 分析缓存'):
        service.scr_media_cache(draft,'translations',write=True)
    assert not (state/(stem+'.translations')).exists()
