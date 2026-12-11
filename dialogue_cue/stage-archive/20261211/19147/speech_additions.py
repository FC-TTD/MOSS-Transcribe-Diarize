"""Locate independent ASR additions without changing manuscript text or timing."""
from bisect import bisect_left, bisect_right
import re


def contexts(job, structure):
    segments = job.get('segments', [])
    lines = job.get('lines', [])
    if not segments or not lines:
        return {}
    # Use placed source dialogue to bound the local passage in manuscript order.
    owners = {}
    for row in job.get('rows', []):
        if row.get('status') != 'ready' or not row.get('in'):
            continue
        for k in row.get('ids', []):
            owners.setdefault(k, set()).add(row['line'])
    placed = sorted(owners)
    result = {}
    for k, seg in enumerate(segments):
        left, right = bisect_right(placed, k)-1, bisect_left(placed, k)
        prev = max(owners[placed[left]]) if left >= 0 else None
        nxt = min(owners[placed[right]]) if right < len(placed) else None
        nearest = prev if prev is not None else nxt
        if prev is not None and nxt is not None:
            if seg['start']-segments[placed[left]]['end'] > segments[placed[right]]['start']-seg['end']:
                nearest = nxt
        anchor = nearest if nearest is not None else 0
        context = dict(line=anchor,role='')
        lo = prev if prev is not None else max(0,anchor-8)
        hi = nxt if nxt is not None else min(len(lines)-1,anchor+8)
        phrase = re.sub(r'^[\W_]+|[\W_]+$', '', seg['text'])
        if phrase and 0 <= hi-lo <= 32:
            matches = []
            for line in range(lo,hi+1):
                info = structure[2].get(line)
                if not info or not info.get('role') or line in structure[1] or line in structure[3]:
                    continue
                for m in re.finditer(r'(?<!\w)'+re.escape(phrase)+r'(?!\w)',lines[line]):
                    heading = info.get('heading_line')
                    name = job.get('heading_names', {}).get(str(heading),info['role'])
                    matches.append(dict(line=line,a=m.start(),b=m.end(),role=name))
            if len(matches)==1:
                context=matches[0]
        result[k]=context
    return result


def decorate(job, context):
    additions=[]
    for original in job.get('added_subtitles', []):
        row=dict(original)
        additions.append(row)
        if not row.get('from_transcript') and '语音转写' not in (row.get('added_by') or []):
            continue
        matches=[context[k] for k in row.get('ids',[]) if k in context]
        if not matches:
            continue
        row['from_transcript']=True
        row['speech_anchor']=row.get('speech_anchor', matches[0]['line'])
        roles={m['role'] for m in matches}
        if not row.get('role') and len(roles)==1:
            row['role']=next(iter(roles))
        row['script_hits']=[{key:m[key] for key in ('line','a','b')} for m in matches if 'a' in m]
    return additions
