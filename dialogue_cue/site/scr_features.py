"""Request-local SCR feature gates. Employee requests default to the stable parser."""
from contextvars import ContextVar
import os

trial = ContextVar('scr_trial', default=False)


def enhanced_tables():
    return trial.get() or os.environ.get('CUE_ACCESS_MODE') != 'employee-workspace'


# The UI rollout must not grant access to account-specific media mounts.
private_media = ContextVar('scr_private_media', default=None)


def private_enabled():
    value = private_media.get()
    if value is not None:
        return value
    return trial.get() and os.environ.get('SCR_WORKSPACE_RELEASE') not in ('0.10.35','0.10.36')
