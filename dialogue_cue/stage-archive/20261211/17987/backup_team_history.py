"""Archive the anonymous team's listed projects and submitted editions on the existing NAS."""
import datetime
import json
import os
import re
import tarfile
import tempfile
from pathlib import Path

state = Path('/opt/dialogue-cue-preview/state')
mount = Path('/mnt/TTD')
if not mount.is_mount():
    raise SystemExit('TTD 未挂载')
dest = mount / '04_应用/dialogue-cue-preview/项目历史备份'
dest.mkdir(mode=0o700, exist_ok=True)
files = set()
for entry in (state / 'team-project-history').glob('*'):
    if not re.fullmatch(r'(?:batch-)?[0-9a-f]{32}', entry.name):
        continue
    files.add(entry)
    manifest = state / entry.name
    files.add(manifest)
    jobs = json.loads(manifest.read_text())['jobs'] if entry.name.startswith('batch-') else [entry.name]
    for job in jobs:
        if not re.fullmatch(r'[0-9a-f]{32}', job):
            raise ValueError('项目标识无效')
        if (state / job).is_file():
            files.add(state / job)
            files.update(state.glob(job + '.submitted.[0-9]*'))
if files:
    day = datetime.date.today().isoformat()
    with tempfile.NamedTemporaryFile(dir=dest, suffix='.part') as tmp:
        with tarfile.open(fileobj=tmp, mode='w:gz') as archive:
            for path in sorted(files):
                archive.add(path, arcname=str(path.relative_to(state)), recursive=False)
        tmp.flush()
        os.fsync(tmp.fileno())
        os.chmod(tmp.name, 0o600)
        os.link(tmp.name, dest / (day + '-' + Path(tmp.name).stem + '.tar.gz'))
