"""Request-local SCR feature gates. Employee requests default to the stable parser."""
from contextvars import ContextVar
import os

trial = ContextVar('scr_trial', default=False)


def enhanced_tables():
    return trial.get() or os.environ.get('CUE_ACCESS_MODE') != 'employee-workspace'
