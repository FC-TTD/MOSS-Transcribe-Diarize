"""Consume the employee identity asserted by this application's trusted IAM ingress."""
import hmac
import hashlib
import os
import re
import secrets
from pathlib import Path
from uuid import UUID

from fastapi.responses import JSONResponse


def employee_gateway_tls():
    # The deployed employee listener requires a gateway client certificate at TLS.
    return (os.environ.get('CUE_ACCESS_MODE') == 'employee-workspace'
            and os.environ.get('CUE_INGRESS_CLIENT_TLS') == '1')


def ingress_identity(headers):
    """The gateway overwrites both headers after it has authorized the application."""
    try:
        if not employee_gateway_tls():
            path = os.environ.get('CUE_INGRESS_SECRET_FILE')
            if not path:
                return None
            secret = Path(path).read_bytes().strip()
            proof = headers.get('x-cue-ingress-proof', '').encode('ascii')
            if len(secret) < 32 or not hmac.compare_digest(secret, proof):
                return None
        subject = headers.get('x-auth-subject', '')
        if not re.fullmatch(r'iam:[0-9a-f-]{36}', subject):
            return None
        if str(UUID(subject[4:])) != subject[4:]:
            return None
        return subject
    except (OSError, ValueError):
        return None


async def identify_request(request, call_next):
    if os.environ.get('CUE_ACCESS_MODE') in ('workspace-preview','private-test-workspace') and not os.environ.get('CUE_INGRESS_SECRET_FILE'):
        from scr_workspace import authorize_scope
        return await authorize_scope(request, call_next)
    if os.environ.get('CUE_ACCESS_MODE') == 'browser-preview' and not os.environ.get('CUE_INGRESS_SECRET_FILE'):
        cookie_name = 'dialogue_cue_preview_browser'
        token = request.cookies.get(cookie_name, '')
        new_browser = not re.fullmatch(r'[0-9a-f]{64}', token)
        if new_browser:
            token = secrets.token_hex(32)
        request.state.author = 'preview:' + hashlib.sha256(token.encode('ascii')).hexdigest()
        response = await call_next(request)
        if new_browser:
            response.set_cookie(cookie_name, token, max_age=60 * 60 * 24 * 90,
                                httponly=True, samesite='lax', secure=request.url.scheme == 'https')
        return response
    identity = ingress_identity(request.headers)
    if not identity:
        return JSONResponse({'detail': '请通过 TTD 统一登录入口访问台本工作台'}, status_code=401,
                            headers={'Cache-Control': 'no-store'})
    request.state.author = identity
    # ASGI exposes HTTP header bytes through Latin-1. The IAM proxy sends UTF-8.
    raw_name = request.headers.get('x-auth-user', '').encode('latin-1')
    try:
        name = raw_name.decode('utf-8').strip()
    except UnicodeDecodeError:
        name = ''
    if name and name.isprintable() and len(name) <= 80:
        request.state.account_name = name
    from scr_workspace import authorize_scope
    return await authorize_scope(request, call_next)
