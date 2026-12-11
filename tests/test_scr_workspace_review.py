import copy
import sys
from pathlib import Path
from unittest.mock import patch


with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1] / "dialogue_cue" / "site"), *sys.path]):
    import service


def test_employee_subtask_uses_the_scoped_iam_contract(monkeypatch):
    parent = "86b2ab91-d090-462d-82ef-4dc0c5d72906"
    task = "67d957ef-d437-4718-a4e3-8b588eb7c221"
    calls = []
    monkeypatch.setattr(service.scr_workspace, "enabled", lambda: True)
    monkeypatch.setattr(service.scr_workspace, "session_login", lambda: False)
    monkeypatch.setattr(service.scr_workspace, "iam", lambda *args: calls.append(args))

    assert service.new_workspace_unit(None, {"id": task, "parent": parent, "name": " 外语片测试 "}) == {"id": task}
    assert calls == [(None, "/v1/scr-workspace/projects/" + parent + "/tasks", "POST",
                      {"id": task, "name": "外语片测试"})]


def test_original_reanalysis_recovers_reliable_matches_and_keeps_human_edits(monkeypatch):
    opening = {"in": "00:00:01:00", "out": "00:00:02:00"}
    pending = dict(status="review", role="角色甲", reason="对白分析候选，待导演核对", **opening)
    confirmed = dict(status="ready", role="角色乙", reason="人工确认", human_confirmed=True, **opening)
    ambiguous = dict(status="review", role="角色乙", reason="待定位")
    saved = dict(id="0" * 32, revision=1, media="test.wav", duration=10, rate="25", origin="00:00:00:00",
                 scr_scenario="original", rows=[dict(row, cue_id=str(i), subtitle_text="示例对白")
                                               for i, row in enumerate((pending, confirmed, ambiguous))])
    checkpoints = []
    candidates = [
        dict(line=0, status="ready", reason="", ids=[0], **opening),
        dict(line=1, status="ready", reason="", ids=[0], **opening),
        dict(line=2, status="review", reason="多句共用语音段，请核对边界", ids=[0], **opening),
    ]

    def save(draft):
        next_state = copy.deepcopy(draft)
        checkpoints.append(next_state)
        saved.clear()
        saved.update(next_state)

    monkeypatch.setattr(service, "record", lambda key: copy.deepcopy(saved))
    monkeypatch.setattr(service, "save", save)
    monkeypatch.setattr(service, "transcribe",
                        lambda key, draft, checkpoint: draft.update(segments=[{"text": "示例对白", "start": 1, "end": 2}]))
    monkeypatch.setattr(service, "align", lambda *args, **kwargs: candidates)
    service.process_scr_media(saved["id"])

    assert saved["rows"][0]["status"] == "ready"
    assert saved["rows"][0]["reason"] == "对白语义匹配"
    assert {key: saved["rows"][1][key] for key in confirmed} == confirmed
    assert saved["rows"][2]["status"] == "review"
    assert saved["rows"][2]["reason"] == "多句共用语音段，请核对边界"
    assert saved["scr_analysis"] == "ready"
    assert list(dict.fromkeys(draft["scr_analysis_phase"] for draft in checkpoints)) == ["transcribe", "match", "save"]


def test_cast_suffix_and_numbered_speakers_are_not_dialogue():
    lines = ["登场角色\t机器人小五、小男孩阿海、爷爷", "外 日-港口附近"]
    for _ in range(2):
        lines.extend(["小五", "请等等！", "船长A", "现在出发。", "阿海", "好的。"])
    _, heads, contexts, _ = service.analyse(lines)
    assert [v["role"] for v in heads.values()] == ["小五", "船长A", "阿海"] * 2
    assert all(contexts[i+1]["role"] == v["role"] for i, v in heads.items())
    assert all(r["group"] not in service.dt.DEFAULT_GROUPS for r in service.dt.classify(lines) if r["line"] in heads)
    old = dict(line=2, status="review", role="爷爷", bound_role=True, source_values={"role":"爷爷"})
    assert service.legacy_heading(old, heads)
    assert not service.legacy_heading(dict(old, human_confirmed=True), heads)
    assert not service.legacy_heading(dict(old, role="其他"), heads)


def test_original_semantic_match_does_not_require_model_to_repeat_role():
    from fractions import Fraction
    lines = ["快把窗户关上。", "今天他不会回来。"]
    speech = [dict(text="快关窗！", start=1, end=2), dict(text="他今天会回来。", start=4, end=5)]
    def reply(prompt, data):
        assert data["script_roles"][0]["role"] == "船长A"
        return {"lines":[dict(line=i, parts=[dict(quote=text, ids=[i], certain=i==0)])
                         for i,text in enumerate(lines)]}
    rows = service.align(lines, speech, Fraction(25), False, 0, call=reply, script_speakers=["船长A", ""])
    assert [(r["role"], r["status"]) for r in rows] == [("船长A", "ready"), ("", "review")]


def test_role_inference_uses_cast_and_rejects_ambiguous_suffixes_and_shot_numbers():
    lines = ["角色表：机器人小五、男孩阿明、女孩阿明", "小五（着急）", "别走！",
             "小五：等一等！", "船长Ａ（低声）", "停下！", "船长Ａ", "走！",
             "阿明", "阿明", "镜头1", "镜头1", "好的", "好的", "小五，等等！", "小五转身离开。"]
    _, heads, contexts, _ = service.analyse(lines)
    assert set(heads) == {1, 4, 6}
    assert contexts[3]["role"] == "小五"
    assert contexts[7]["role"] == "船长Ａ"


def test_settings_reanalysis_is_idempotent_and_checks_revision(monkeypatch):
    from types import SimpleNamespace
    import pytest
    draft = dict(id="a"*32, media="original.mp4", revision=8, scr_scenario="foreign",
                 scr_analysis="ready", scr_media_name="原片.mp4", rate="25", origin="00:00:00:00",
                 scr_document_asset={"name":"台本.docx"}, rows=[{"human_confirmed":True}])
    settings=service.scr_timecode_view(draft)
    assert (settings["script_name"],settings["media_name"],settings["scenario"])==("台本.docx","原片.mp4","foreign")
    monkeypatch.setattr(service.scr_workspace,"enabled",lambda:True)
    monkeypatch.setattr(service,"record",lambda key:draft)
    monkeypatch.setattr(service,"save",lambda job:None)
    calls=[]
    monkeypatch.setattr(service.pool,"submit",lambda *args:calls.append(args))
    req=SimpleNamespace(state=SimpleNamespace(scr_role="owner"))
    with pytest.raises(service.HTTPException) as error:
        service.analyze_existing(draft["id"],dict(revision=7,scenario="foreign"),req)
    assert error.value.status_code==409
    for _ in range(2):
        assert service.analyze_existing(draft["id"],settings,req)["scr_analysis"]=="queued"
    assert len(calls)==1 and draft["rows"]==[{"human_confirmed":True}]


def test_mark_role_keeps_confirmed_timing_and_respects_next_heading(monkeypatch):
    data=dict(lines=['角色：爷爷','\t阿海（跑过来）','叔叔，求求你……','角色：船长A','等等。'],
              rows=[dict(line=1,role='爷爷',status='review',ids=[]),
                    dict(line=2,role='爷爷',source_values={'role':'爷爷'},bound_role=True,status='ready',
                         human_confirmed=True,ids=[2],**{'in':'00:01:05:18','out':'00:01:06:12'}),
                    dict(line=4,role='船长A',status='ready')])
    monkeypatch.setattr(service,'review_view',lambda d:{'role_headings':{0:'爷爷',3:'船长A'}})
    original=copy.deepcopy(data['rows'])
    service.mark_speaker_heading(data,dict(line=1,start=1,end=3,quote='阿海'))
    assert data['rows'][0]['status']=='excluded'
    assert data['rows'][1]==dict(original[1],role='阿海',role_edited=True)
    assert data['rows'][2]==original[2]
    assert service.analyse(data['lines'],manual=data['heading_names'])[1][1]['role']=='阿海'
    service.history_move(data,'undo',True)
    assert data['rows']==original and not data['heading_names']
    service.history_move(data,'redo',True)
    assert data['rows'][1]['role']=='阿海'


def test_role_directions_keep_source_and_do_not_create_extra_speakers():
    for heading in ('詹妮（温柔）', '  詹妮 (温柔)  ', '詹妮【低声】', '詹妮[温柔]（轻声）',
                    '詹妮（低声（对阿海））', '詹妮（低声：慢一点）', '詹妮（温柔)', '詹妮［轻声］：'):
        lines=['角色表：詹妮、爷爷', '爷爷', '先等等。', '\t'+heading, '别怕。', '爷爷', '回来！']
        _,heads,contexts,_=service.analyse(lines)
        assert heads[3]['role']=='詹妮' and contexts[4]['role']=='詹妮'
        assert contexts[6]['role']=='爷爷'
        rows=service.dt.classify(lines)
        assert next(r for r in rows if r['line']==4)['role']=='詹妮'
        assert not any(r['line']==3 and r['group'] in service.dt.DEFAULT_GROUPS for r in rows)
        assert lines[3]=='\t'+heading


def test_directions_do_not_swallow_dialogue_or_cross_scenes():
    lines=['角色表：詹妮、爷爷', '詹妮（温柔）：别怕。', '（低声）', '请等我（喘气）！',
           '詹妮（没说完', '外 日-港口附近', '别怕。', '爷爷（低声）（画外音）', '你好。']
    _,heads,contexts,_=service.analyse(lines)
    assert not set(range(1,7)).intersection(heads)
    assert 6 not in contexts and contexts[8]['delivery']=='画外音'
    row=next(r for r in service.dt.classify(lines) if r['line']==1)
    assert row['role']=='詹妮' and lines[1][row['a']:row['b']]=='别怕。'


def test_scr_role_cell_preserves_original_direction(monkeypatch):
    lines=['角色\t台词', '詹妮（温柔）\t别怕。', '詹妮\t慢慢来。']
    monkeypatch.setattr(service.scr_import,'read_document',lambda *args,**kwargs:lines)
    draft=service.scr_document('原稿.docx',b'','25','00:00:00:00','auto')
    assert [r['role'] for r in draft['rows']]==['詹妮','詹妮']
    assert draft['rows'][0]['source_values']['role']=='詹妮（温柔）'
    assert draft['lines']==lines


def test_one_click_delivery_and_signed_work_notes(monkeypatch,tmp_path):
    import pytest
    from types import SimpleNamespace
    key='a'*32
    row=dict(line=0,cue_id='line-a',role='甲',status='ready',corrected_text='你好',**{'in':'01:00:01:00','out':'01:00:02:00'})
    draft=dict(id=key,revision=1,kind='media',status='待校对',rate='25',origin='00:00:00:00',
               scr_director_confirmation=True,rows=[row],lines=['你好'],notes_version=1)
    def save(data):
        draft.update(copy.deepcopy(data))
    monkeypatch.setattr(service,'STATE',tmp_path)
    monkeypatch.setattr(service,'record',lambda k:copy.deepcopy(draft))
    monkeypatch.setattr(service,'save',save)
    monkeypatch.setattr(service,'editor_view',lambda d,**kwargs:d)
    monkeypatch.setattr(service.scr_workspace,'enabled',lambda:True)
    deliveries=[]
    def iam(req,url,method,body):
        if 'stage-script' not in url:
            return dict(project='project-a')
        deliveries.append(body['script'])
        return dict(version=body['script']['review_edition']['revision'])
    monkeypatch.setattr(service.scr_workspace,'iam',iam)
    req=SimpleNamespace(state=SimpleNamespace(author='director',scr_delivery=dict(project='project-a',submitted=2)))
    notes=service.cue_notes.WorkNotes(tmp_path)
    notes.write(key,'director','line-a','语速慢一点')
    notes.write(key,'engineer','line-a','保留尾音')
    body=dict(revision=1,share_work_notes=True,cues=['line-a'],columns=[['time'],['role'],['text','note'],['work_note']])
    with pytest.raises(service.HTTPException):
        service.submit_edition(key,dict(body,cues=['unknown']),req)
    assert not deliveries
    assert service.submit_edition(key,body,req)['revision']==1
    assert draft['scr_confirmed']['by']=='director'
    assert deliveries[0]['cues'][0]['scr_note']=='语速慢一点'
    req.state.author='engineer'
    assert service.submit_edition(key,body,req)['revision']==2
    assert deliveries[1]['cues'][0]['scr_note']=='保留尾音'
    assert 'recording_note' not in deliveries[1]['cues'][0]
    service.submit_edition(key,dict(body,revision=2),req)
    assert len(deliveries)==2
    with pytest.raises(service.HTTPException):
        service.submit_edition(key,body,req)
