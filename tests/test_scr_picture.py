"""Frame clock and authorization regressions. Generated material only."""
import asyncio
from array import array
import json
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

import pytest
from fastapi import HTTPException
from starlette.requests import Request

SITE=Path(__file__).resolve().parents[1]/'dialogue_cue'/'site'
with patch.object(sys,'path',[str(SITE),*sys.path]):
    import scr_picture as picture
    import service


class Client:
    async def is_disconnected(self):
        return False


@pytest.fixture
def slate(tmp_path):
    path=tmp_path/'sync.mov'
    # At 24000/1001 with a 48 kHz clock, every video frame lasts exactly 2002 samples.
    # Flash + audio clicks on frames 0, 1, 24 and 47 in successive fragments.
    vf="color=black:s=320x180:r=24000/1001,drawbox=c=white:t=fill:enable='eq(n,0)+eq(n,49)+eq(n,120)+eq(n,191)+eq(n,192)'"
    clicks='+'.join(f'between(n,{frame*2002},{frame*2002+383})' for frame in [0,49,120,191,192])
    af=f"aevalsrc='0.9*sin(2*PI*1000*t)*({clicks})':s=48000"
    subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i',vf,'-f','lavfi','-i',af,
                    '-t','9.009','-c:v','prores_ks','-profile:v','0','-pix_fmt','yuv422p10le',
                    '-c:a','pcm_s24le',str(path)],check=True)
    return path


@pytest.mark.parametrize('lightweight',[False,True])
def test_sync_at_starts_ends_and_after_seek(slate,lightweight):
    info=picture.describe(slate)
    index_files=list(slate.parent.iterdir())
    for i,frame in [(0,0),(3,47),(4,0),(1,1),(2,24)]:
        response=asyncio.run(picture.fragment(slate,info['version'],i,Client(),lightweight=lightweight))
        assert 'no-store' in response.headers['cache-control']
        mp4=response.body
        def read(*args):
            return subprocess.check_output(['ffmpeg','-v','error','-i','pipe:0',*args,'pipe:1'],input=mp4)
        y=read('-an','-vf','scale=1:1','-pix_fmt','gray','-f','rawvideo')
        assert len(y)==(24 if i==4 else 48)
        assert [j for j,luma in enumerate(y) if luma>180]==[frame]
        audio=array('h',read('-vn','-ac','1','-ar','48000','-f','s16le'))
        onset=next(j for j,a in enumerate(audio) if abs(a)>3000)
        offset=onset-frame*2002
        print('segment',i,'flash',frame,'audio sample',onset,'delta ms',round(offset/48,3))
        assert abs(offset)<48
        streams=json.loads(subprocess.check_output(['ffprobe','-v','error','-of','json','-show_entries',
            'stream=start_time,duration,r_frame_rate','pipe:0'],input=mp4))['streams']
        assert streams[0]['r_frame_rate']=='24000/1001'
        assert all(abs(float(item['start_time']))<.0001 for item in streams)
        assert abs(float(streams[0]['duration'])-float(streams[1]['duration']))<.001
    assert list(slate.parent.iterdir())==index_files


def test_stale_cancel_and_wrong_scope(slate,monkeypatch):
    version=picture.describe(slate)['version']
    class Gone(Client):
        async def is_disconnected(self):
            return True
    for index,client,code in [(-1,Client(),416),(5,Client(),416),(0,Gone(),499)]:
        with pytest.raises(HTTPException) as failed:
            asyncio.run(picture.fragment(slate,version,index,client))
        assert failed.value.status_code==code
    req=Request({'type':'http','headers':[]})
    monkeypatch.setattr(service,'scr_trial',lambda _:False)
    with pytest.raises(HTTPException) as denied:
        asyncio.run(service.scr_picture_chunk('a'*32,version,0,req))
    assert denied.value.status_code==404
    monkeypatch.setattr(service,'scr_trial',lambda _:True)
    with pytest.raises(HTTPException) as denied:
        asyncio.run(service.scr_picture_chunk('a'*32,version,0,req,'foreign'))
    assert denied.value.status_code==403
    slate.touch()
    with pytest.raises(HTTPException) as stale:
        asyncio.run(picture.fragment(slate,version,0,Client()))
    assert stale.value.status_code==409


def test_local_file_scope_and_server_fallback(slate, monkeypatch):
    import httpx
    with patch.object(sys, 'path', [str(SITE.parent),*sys.path]):
        import local_picture
    origin='https://script-review.ttd.honeywave.net'
    token='a'*48
    app=local_picture.application([slate],origin,token)
    async def verify():
        base='http://127.0.0.1:17946'
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url=base) as client:
            params={'name':slate.name,'size':slate.stat().st_size}
            headers={'Origin':origin,'X-TTD-Playback':token}
            for overrides in ({'Origin':'https://other.invalid'},{'X-TTD-Playback':'wrong'},{'Host':'other.invalid'}):
                assert (await client.get('/picture-info',headers=headers|overrides,params=params)).status_code==403
            assert (await client.get('/picture-info',headers=headers,params=params|{'name':'other.mov'})).status_code==404
            info=(await client.get('/picture-info',headers=headers,params=params)).json()
            q=dict(version=info['version'],index=0)
            assert (await client.get('/picture-chunk',headers=headers,params=q)).content[4:8]==b'ftyp'
            slate.touch()
            assert (await client.get('/picture-chunk',headers=headers,params=q)).status_code==409
    asyncio.run(verify())
