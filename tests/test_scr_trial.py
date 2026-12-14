from pathlib import Path
import hashlib
import sys
from unittest.mock import patch
import pytest
from starlette.requests import Request
from fastapi import HTTPException

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1] / "dialogue_cue" / "site"), *sys.path]):
    import service


def test_trial_isolation(monkeypatch):
    monkeypatch.setenv('CUE_ACCESS_MODE','employee-workspace')
    monkeypatch.setenv('CUE_INGRESS_CLIENT_TLS','1')
    user='iam:00000000-0000-0000-0000-000000000001'
    monkeypatch.setenv('SCR_TRIAL_SUBJECT_SHA256', hashlib.sha256(user.encode()).hexdigest())
    for subject,trial in [(user,True),(user+'2',False),('',False)]:
        request=Request({'type':'http','headers':[(b'x-trial',b'1')]})
        request.state.author=subject
        assert (b'scr-build' in service.document_page(request).body)==trial
        assert (b'manageReels' in service.home(request).body)==trial
        for view in [service.cue_tools,service.source_table_script,service.scr_workspace_js]:
            assert ('trial21412' in str(view(request).path))==trial
        with pytest.raises(HTTPException) as err:
            service.scr_reel_video('a'*32,'any',request)
        assert err.value.status_code==(403 if trial else 404)
    request.state.author=user
    monkeypatch.delenv('SCR_TRIAL_SUBJECT_SHA256')
    assert not service.scr_trial(request)
