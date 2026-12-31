"""Seed the isolated project-media review. Never runs against non-fiction IAM."""
import hashlib
import os
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from accounts_service.store import Store

assert os.environ['TTD_ACCOUNTS_FICTION_ONLY'] == '1'
setting = Path(os.environ['TTD_ACCOUNTS_DATA'])
assert setting == Path('/data')
store = Store(setting, fiction_only=True)
username = 'media-review'
password = os.environ['TTD_MEDIA_FIXTURE_PASSWORD']
with store.db() as db:
    initialized = db.execute('SELECT COUNT(*) FROM users').fetchone()[0]
if not initialized:
    store.bootstrap(username, password)
actor = store.actor(store.login(username, password, 'Nest 项目媒体验收', 'nest-fixture')['token'])
root = str(uuid5(NAMESPACE_URL, 'ttd-nest-media-preview'))
base = dict(numerator=25, denominator=1, nominal=25, drop_frame=False)
def sample(name):
    return dict(name=name, sourceLabel='虚构台本', project=dict(synthetic=True, frame_rate=base,
                characters=[dict(id='voice',name='样例角色')],cues=[
                    {'id':'one','character':'voice','reel':'R1','in':'01:00:00:12','out':'01:00:02:00','text':'这是项目素材验收。'},
                    {'id':'two','character':'voice','reel':'R1','in':'01:00:02:04','out':'01:00:04:00','text':'同一份原片可以在不同岗位打开。'}]),
                roster=dict(performers=[],assignments={},wallaRoles=[]),ledger=dict(marks=[],roleMarks=[],cueMarks=[]))
def bind(index):
    return str(uuid5(NAMESPACE_URL, f'ttd-nest-media-preview/ep{index}'))
if not store.projects(actor):
    store.create_project(actor, sample('项目媒体验收样例'), root)
    for index in range(1, 6):
        store.create_project(actor,sample(f'样例剧 S1-{index:02} 台本'),bind(index),parent=root,kind='task')
    prefix = 'TTD/05_工具/11_AAX_TTD Audio Post/安装包/TTD配音提示/测试/项目媒体-Nest-20801/验收素材/'
    directory = Path('/fixture')
    def digest(name):
        with (directory/name).open('rb') as source:
            return hashlib.file_digest(source,'sha256').hexdigest()
    identity = str(uuid5(NAMESPACE_URL,'ttd-nest-media-preview/ep1/reel1'))
    video, audio, subtitle = ('样例剧_EP01_25fps.mp4','样例剧_EP01_对白.wav','样例剧_EP01_字幕.srt')
    store.project_media(actor,bind(1),dict(revision=0,roles={identity+':video':['SCR','REC','MIX','QC'],
                        identity+':audioA':[],identity+':subtitle':[]},reels=[dict(
                            id=identity,namespace='picture.'+identity+'.',number=1,legacyReel='R1',
                            video=prefix+video,videoHash=digest(video),origin='01:00:00:00',
                            start=3600,duration=8.0,split=False,clockLabel='25 fps',
                            audioA=prefix+audio,audioAHash=digest(audio),subtitle=prefix+subtitle,subtitleHash=digest(subtitle))]))
print('Nest project media fixture',root)
