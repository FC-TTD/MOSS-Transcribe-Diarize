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
