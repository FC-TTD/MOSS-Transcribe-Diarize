"""Authentication and project-scope enforcement for the independent SCR workspace."""
import os
import re
import secrets
import ssl
import sqlite3
import time
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from fastapi import HTTPException
from fastapi.responses import JSONResponse

LOGIN_URL = "https://ttd.honeywave.net/apps/dialogue-cue/sign-in"
COOKIE = 'ttd_scr_preview'
JOB = re.compile(r'(/[a-z-]+)?/api/jobs/([0-9a-f]{32})(?:/|$)')


def enabled():
    return os.environ.get('CUE_ACCESS_MODE') in ('employee-workspace', 'workspace-preview', 'private-test-workspace')


def preview():
    return os.environ.get('CUE_ACCESS_MODE') == 'workspace-preview'


def session_login():
    return preview() or os.environ.get('CUE_ACCESS_MODE') == 'private-test-workspace'


def cookie_name():
    return COOKIE if preview() else 'ttd_scr_material'


def connect():
    path = Path(os.environ['CUE_STATE']) / 'scr-preview-sessions.sqlite3'
    if not path.exists():
        fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
        os.close(fd)
    conn = sqlite3.connect(path)
    conn.execute('CREATE TABLE IF NOT EXISTS sessions (id TEXT PRIMARY KEY, token TEXT NOT NULL, user TEXT NOT NULL, until INTEGER NOT NULL)')
    return conn


def iam(request, path, method='GET', body=None):
    origin = os.environ.get('CUE_SCR_IAM_ORIGIN')
    if not origin:
        raise HTTPException(503, '项目账号服务尚未连接')
    try:
        if session_login():
            token = getattr(request.state, 'scr_token', '')
            response = httpx.request(method, origin+path, headers={'Authorization':'Bearer '+token},
                                     json=body, timeout=8, trust_env=False)
        else:
            proof = Path(os.environ['CUE_SCR_WORKSPACE_PROOF']).read_text().strip()
            ca_file = os.environ.get('CUE_SCR_IAM_CA_FILE')
            trust = ssl.create_default_context(cafile=ca_file) if ca_file else True
            response = httpx.post(origin+'/iam/internal/scr-workspace', headers={'Authorization':'Bearer '+proof},
                                  json={'route':path, 'method':method, 'body':body,
                                        'subject':request.state.author},
                                  timeout=8, trust_env=False, verify=trust)
        result = response.json()
    except (httpx.HTTPError, ValueError, OSError, KeyError):
        raise HTTPException(503, '项目账号服务暂不可用，请重试')
    if not response.is_success:
        raise HTTPException(response.status_code, result.get('message', '账号服务未能完成请求'))
    return result


def sign_in(body):
    if not session_login():
        raise HTTPException(404)
    if body.get('demo') is True:
        demo = os.environ.get('CUE_SCR_DEMO_PASSWORD_FILE')
        if not demo or not preview():
            raise HTTPException(404, '演示账号未启用')
        try:
            username, password = 'scr-demo', Path(demo).read_text().strip()
        except OSError:
            raise HTTPException(503, '演示账号暂不可用，请重试')
    else:
        username, password = body.get('username'), body.get('password')
    if not isinstance(username, str) or not isinstance(password, str) or not 1 <= len(username) <= 120 or not 1 <= len(password) <= 1024:
        raise HTTPException(422, '请填写测试账号和密码')
    origin = os.environ.get('CUE_SCR_IAM_ORIGIN', '')
    try:
        with httpx.Client(base_url=origin, timeout=8, trust_env=False) as client:
            health = client.get('/health').json()
            if health.get('fiction_only') is not preview() or health.get('service') != 'ttd-prompter-accounts':
                raise HTTPException(503, '此入口仅连接 隔离测试账号')
            response = client.post('/v1/login', json={'username':username, 'password':password, 'device':'SCR Web Test'})
            result = response.json()
    except (httpx.HTTPError, ValueError):
        raise HTTPException(503, '隔离测试账号服务暂不可用')
    if not response.is_success:
        raise HTTPException(response.status_code, result.get('message','登录失败'))
    if result.get('user', {}).get('must_change') or result.get('must_change'):
        raise HTTPException(403, '请先在配音工作台修改初始密码')
    from hashlib import sha256
    session = secrets.token_urlsafe(32)
    with connect() as conn:
        conn.execute('DELETE FROM sessions WHERE until<=?', (time.time(),))
        conn.execute('INSERT INTO sessions VALUES(?,?,?,?)',
                     (sha256(session.encode()).hexdigest(), result['token'], result['user']['id'], int(time.time())+3600))
    return session


def preview_session(request, revoke=False):
    from hashlib import sha256
    sid = request.cookies.get(cookie_name(), '')
    if not re.fullmatch(r'[A-Za-z0-9_-]{43}', sid):
        return None
    key = sha256(sid.encode()).hexdigest()
    with connect() as conn:
        if revoke:
            conn.execute('DELETE FROM sessions WHERE id=?', (key,))
            return None
        row = conn.execute('SELECT token,user FROM sessions WHERE id=? AND until>?',(key,time.time())).fetchone()
        return row


def active_preview_token(user):
    # Queued work in the fictional preview uses a live session for this actor.
    # The IAM service still checks the current task grant at each operation.
    with connect() as conn:
        row = conn.execute(
            'SELECT token FROM sessions WHERE user=? AND until>? ORDER BY until DESC LIMIT 1',
            (user, time.time())).fetchone()
    return row[0] if row else ''


async def authorize_scope(request, call_next):
    if not enabled():
        return await call_next(request)
    path = request.url.path
    if session_login():
        session = preview_session(request)
        request.state.scr_token = session[0] if session else ''
        if session:
            request.state.author = 'iam:' + session[1]
        if path in ('/', '/scr-workspace.js', '/scr-workspace.css', '/scr-cast.js', '/scr-cast-panel.css', '/scr-delivery.js', '/scr-review-settings.js',
                    '/scr-source-table.css', '/cue-tools.js', '/api/scr/login', '/api/scr/logout', '/healthz'):
            return await call_next(request)
        if not request.state.scr_token:
            return JSONResponse({'detail':'请先登录台本审校'}, status_code=401)
    if path.startswith(('/api/jobs', '/api/batches')):
        match = JOB.fullmatch(path) or JOB.match(path)
        if match is None or path.endswith('/document-copy'):
            return JSONResponse({'detail':'请从有权限的项目或任务进入'}, status_code=403)
        try:
            from starlette.concurrency import run_in_threadpool
            scope = await run_in_threadpool(iam,request,'/v1/scr-workspace/jobs/'+match[2],
                                    'GET' if request.method in ('GET','HEAD') else 'POST',{} if request.method not in ('GET','HEAD') else None)
            request.state.scr_role = scope['role']
            request.state.scr_delivery = {field: scope.get(field) for field in ('project','submitted','adopted')}
            if scope.get('adoption'):
                request.state.scr_delivery['adoption'] = scope['adoption']
        except HTTPException as err:
            return JSONResponse({'detail':err.detail},status_code=err.status_code)
    return await call_next(request)
