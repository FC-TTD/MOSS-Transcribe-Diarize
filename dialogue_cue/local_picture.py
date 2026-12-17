"""Opt-in Chrome playback helper. Only the files given at launch are available."""
import argparse
import hmac
from pathlib import Path
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
from urllib.parse import urlsplit

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.middleware.cors import CORSMiddleware

sys.path.insert(0, str(Path(__file__).resolve().parent / 'site'))
import scr_picture as picture

HOST = '127.0.0.1'
PORT = 17946


def application(files, origin, token):
    selected = {}
    versions = {}
    for source in files:
        path = Path(source).resolve(strict=True)
        if not path.is_file():
            raise ValueError('仅可指定文件')
        identity = picture.stamp(path)
        key = (path.name, identity[3])
        if key in selected:
            raise ValueError('存在同名同大小的视频，请只选择当前版本')
        selected[key] = identity

    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)

    @app.middleware('http')
    async def authorize(request: Request, call_next):
        headers = request.headers
        if (headers.get('host') != f'{HOST}:{PORT}' or headers.get('origin') != origin
                or request.method != 'GET'
                or not hmac.compare_digest(headers.get('x-ttd-playback', '').encode(), token.encode())):
            return JSONResponse({}, status_code=403)
        response = await call_next(request)
        response.headers['Cache-Control'] = 'no-store'
        return response

    @app.get('/picture-info')
    def info(name: str, size: int):
        identity = selected.get((name, size))
        if not identity or picture.stamp(identity[0]) != identity:
            raise HTTPException(404)
        result = picture.inspect(identity)
        if result.get('version'):
            versions[result['version']] = identity
        return result

    @app.get('/picture-chunk')
    async def chunk(version: str, index: int, request: Request):
        identity = versions.get(version)
        if not identity:
            raise HTTPException(404)
        return await picture.fragment(identity[0], version, index, request)

    return CORSMiddleware(app, allow_origins=[origin], allow_methods=['GET'],
                          allow_headers=['X-TTD-Playback'])


def main():
    parser = argparse.ArgumentParser(description='本次 Chrome 审校允许使用的本机或已挂载 NAS 文件')
    parser.add_argument('--open', required=True, help='已登录的审校任务网址')
    parser.add_argument('files', nargs='+', type=Path)
    args = parser.parse_args()
    page = urlsplit(args.open)
    if (page.scheme != 'https' or page.netloc not in {'ttd.honeywave.net','script-review.ttd.honeywave.net'}
            or page.path not in {'/document','/apps/dialogue-cue/document'} or not re.fullmatch('[a-f0-9]{32}', page.fragment)):
        parser.error('请使用工作台内的 HTTPS 审校任务链接')
    token = secrets.token_hex(24)
    app = application(args.files, 'https://' + page.netloc, token)
    with socket.socket() as sock:
        sock.bind((HOST, PORT))
        server = uvicorn.Server(uvicorn.Config(app, log_level='warning', access_log=False))
        # The capability is in the fragment, never sent to the project server.
        def open_browser():
            for _ in range(100):
                if server.started:
                    subprocess.run(['open', '-a', 'Google Chrome', args.open+'~local-'+token], check=True)
                    return
                time.sleep(.1)
        threading.Thread(target=open_browser,daemon=True).start()
        server.run(sockets=[sock])


if __name__ == '__main__':
    main()
