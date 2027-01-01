"""Read SCR source cues without rewriting their original timecodes."""
from bisect import bisect_left, bisect_right
import scr_features
import math
import re
from uuid import uuid5, NAMESPACE_URL
from fractions import Fraction

import document_timing as timing
from script_context import speaker_name
from document_input import html_lines, read_document
from matching import CLOCK, clock, frame


ADDRESS = CLOCK.pattern
TIMED = re.compile(r'(?<![\d:])' + ADDRESS + r'(?!\d)')
SUBTITLE = re.compile(r'(\d{2}:\d{2}:\d{2}[,.]\d{3})\s*-->\s*(\d{2}:\d{2}:\d{2}[,.]\d{3})')
RAW_ASR = re.compile(r'\[(\d{1,6}(?:\.\d{1,6})?)\]\s*(?:\[(S\d{1,4})\]\s*)?([^\[\]]+)\[(\d{1,6}(?:\.\d{1,6})?)\]')
HEADERS = {
    'text': {'台词', '原台词', '台词原文', '台词内容', '对白', '中文对白', '中文台词', '译文台词', '正文', '文本', '字幕文本', 'dialogue', 'line', 'text'},
    'role': {'角色', '角色名', '中文角色名', '中文角色', '说话人', '人物', 'speaker', 'role', 'character'},
    'in': {'in', '起始时间码', '起点', '入点', '开始时间码', 'time in', 'tc in', 'start'},
    'out': {'out', '结束时间码', '出点', '终点', 'time out', 'tc out', 'end'},
    'range': {'时间码', '时间码（in / out）', 'timecode', 'time code'},
    'scene': {'场次', '场景', 'scene'},
}
ROLE_PREFIX = re.compile(r'^([^\s:：]{1,90})\s*[：:]\s*(.+)$')
HEADER_SPACING = re.compile(r'\s+')
DOCUMENT_TITLE = re.compile(r'(?:台词本|台本|配音本|配音稿|剧本)(?:[（(][^）)]*[）)])?\s*$')


def header_fields(cells):
    columns = {}
    for index, cell in enumerate(cells):
        value = HEADER_SPACING.sub(' ', cell.strip().lower())
        for key, aliases in HEADERS.items():
            if value in aliases:
                # A bilingual script can put the original dialogue first.
                # Review the Chinese column and retain both in the source sheet.
                if scr_features.enhanced_tables() and key=='text' and value in ('中文台词','中文对白','译文台词'):
                    columns[key]=index
                else:
                    columns.setdefault(key, index)
                break
    if scr_features.enhanced_tables() and 'text' not in columns and ('role' in columns or 'range' in columns or 'in' in columns):
        for i, cell in enumerate(cells):
            if cell.strip().lower() in ('原文','外文台词','英文台词','英文对白','原文台词','original dialogue','dialog','original'):
                columns['text'] = i
                break
    return columns if 'text' in columns else {}


def row_fields(raw, header):
    cells = raw.split('\t')
    if header and len(cells)>1:
        values = {key: cells[index].strip() for key, index in header.items() if index<len(cells)}
        if 'range' in values:
            stamps = [match[0] for match in TIMED.finditer(values['range'])]
            if not stamps and re.fullmatch(r'\d{2}:[0-5]\d:[0-5]\d',values['range']):
                stamps = [values['range']]
            if stamps:
                values['in'] = stamps[0]
            if len(stamps)>1:
                values['out'] = stamps[1]
        return values
    if len(cells)>=3 and (TIMED.fullmatch(cells[0].strip()) or re.fullmatch(r'\d{2}:[0-5]\d:[0-5]\d',cells[0].strip())):
        if not TIMED.fullmatch(cells[1].strip()):
            return {'in':cells[0].strip(),'role':cells[1].strip(),'text':'\t'.join(cells[2:]).strip()}
    codes = list(TIMED.finditer(raw))
    if codes and codes[0].start()==0:
        end = codes[0].end()
        if len(codes)>1 and re.fullmatch(r'[\s\-–—>~至]*',raw[end:codes[1].start()]):
            end = codes[1].end()
        tail = raw[end:].lstrip(' \t:：-–—>|')
        role, text = speaker_text(tail)
        if '\t' in tail and not role:
            role, text = tail.split('\t', 1)
        values = {'in':codes[0][0], 'role':role, 'text':text}
        if end!=codes[0].end():
            values['out'] = codes[1][0]
        return values
    return None


def speaker_text(text):
    match = ROLE_PREFIX.fullmatch(text)
    return (match[1], match[2]) if match else ('',text)


def raw_asr_segments(raw, duration):
    """Accept complete time pairs when MOSS omits speaker labels in its raw result."""
    segments = []
    for match in RAW_ASR.finditer(raw):
        start, end = map(float,(match[1],match[4]))
        text = match[3].strip()
        if text and 0<=start<end<=duration+0.08:
            segments.append(dict(id=f'seg_{len(segments)+1:04}',start=start,end=min(end,duration),
                                 speaker=match[2] or '',text=text))
    return segments


def subtitle_frames(value, rate):
    h, minute, seconds = value.replace(',', '.').split(':')
    return round((int(h)*3600+int(minute)*60+Fraction(seconds))*rate)


def review_lines(lines):
    # SCR Word has a cover and signoff. Its Excel companion repeats the data on a print sheet.
    stamp=next((i for i,line in enumerate(lines) if re.fullmatch(
        r'(?:(?:工作稿|审校版|交付版|最终版|Final) v[0-9]+|人工定稿复核签定版|Reviewed supplied script)\s*·\s*[^\s]+ fps',line.strip())),None)
    if stamp is None or stamp+1>=len(lines) or '\t' not in lines[stamp+1]:
        return lines
    header=lines[stamp+1]
    if header in lines[:stamp]:
        return lines[:max(0,stamp-1)]
    return [line for line in lines[stamp+1:] if not re.match(r'^(?:编制|Prepared by)\s*_',line)]


_INLINE_TC = re.compile(r'[（(]\s*(?:(\d{1,2})[:：])?([0-5]?\d)[:：]([0-5]\d)\s*[）)]')


def _assign_import(draft, intervals):
    """Expand reliable in-line time addresses on new drafts only. Keep the source intact."""
    if not scr_features.trial.get() or draft.get('scr_source_mode') == 'untimed':
        return timing.assign(draft, intervals)
    rate, drop, origin = timing.base(draft)
    expanded, pairs = [], []
    rows = draft['rows']
    for i, (row, pair) in enumerate(zip(rows, intervals, strict=True)):
        source = row['source_values']
        text = source['text']
        start = source_frame(source.get('in'), rate, drop, 0)
        end = source_frame(source.get('out'), rate, drop, 0)
        limit = end
        if i+1 < len(rows) and rows[i+1].get('source_reel') == row.get('source_reel'):
            next_start = source_frame(rows[i+1]['source_values'].get('in'), rate, drop, 0)
            if next_start is not None and (limit is None or next_start < limit):
                limit = next_start
        cuts = []
        if (not drop and start is not None and draft['lines'][row['line']][row['a']:row['b']] == text
                and not re.search('[,.]', source['in'])):
            for marker in _INLINE_TC.finditer(text):
                hour, minute, second = marker.groups()
                address = f"{int(hour or source['in'].split(':')[0]):02}:{int(minute):02}:{second}:00"
                at = source_frame(address, rate, drop, 0)
                left = cuts[-1][1] if cuts else 0
                if (at is None or at <= (cuts[-1][2] if cuts else start)
                        or limit is not None and at >= limit or not text[left:marker.start()].strip()
                        or not text[marker.end():].strip()):
                    cuts = []
                    break
                cuts.append((marker.start(), marker.end(), at, address))
        if not cuts:
            expanded.append(row)
            pairs.append(pair)
            continue
        stop = source.get('out','')
        points = [(0, 0, start, source['in']), *cuts, (len(text), len(text), end, stop)]
        for n, (_, a, at, address) in enumerate(points[:-1]):
            b, _, until, stop = points[n+1]
            a += len(text[a:b])-len(text[a:b].lstrip())
            value = text[a:b].rstrip()
            part = dict(row, a=row['a']+a, b=row['a']+a+len(value), corrected_text=value, ids=[],
                        inline_time=True, source_values={**source, 'text':value, 'in':address, 'out':stop})
            if n and row.get('cue_id'):
                part['cue_id'] = uuid5(NAMESPACE_URL, f"{row['cue_id']}:{address}").hex
            expanded.append(part)
            pairs.append([at-origin, until-origin] if until is not None and origin <= at < until else None)
    if len(expanded) != len(rows):
        for order, row in enumerate(expanded):
            row['order'] = order
        draft['rows'] = expanded
    timing.assign(draft, pairs)


def import_document(name, data, draft, mode='auto', *, review=False):
    lines = read_document(name,data,preserve_table=True)
    if review:lines=review_lines(lines)
    if mode not in ('auto','timed','untimed'):
        raise ValueError('请选择正确的台本类型')
    draft['lines'] = lines
    rate, drop, origin = timing.base(draft)
    rows, extras, intervals = [], [], []
    header, scene, consumed = {}, '', set()
    first_header = next((i for i,line in enumerate(lines) if header_fields(line.split('\t'))), None)
    source_rows = {r['line']:r for r in reversed(timing.classify(lines,draft['title']))}
    subtitle_source = draft['source_format'] in ('srt','vtt')
    i = 0
    while i<len(lines):
        raw = lines[i]
        line = i
        i += 1
        label = raw.strip(' \t')
        if '\t' not in label:
            heading = timing.SCENE.search(label)
            title = first_header is not None and line<first_header and (
                DOCUMENT_TITLE.search(label) or scr_features.enhanced_tables() and re.fullmatch(r'《.+》|第\s*[零〇一二三四五六七八九十百0-9]+\s*集',label))
            reel = re.fullmatch(r'第[一二三四五六七八九十百0-9]+本',label)
            if heading or title or reel:
                if heading or reel:scene = label
                extras.append(dict(line=line,a=0,b=len(raw),role='',group='标题／段标',order=line,ids=[],status='review'))
                continue
        if fields := header_fields(raw.split('\t')):
            header = fields
            continue
        if subtitle_source and (stamp := SUBTITLE.search(raw)):
            text_lines = []
            while i<len(lines) and not SUBTITLE.search(lines[i]):
                if lines[i].isdigit() and i+1<len(lines) and SUBTITLE.search(lines[i+1]):
                    i += 1
                    break
                text_lines.append(lines[i])
                i += 1
            text = '\n'.join(html_lines('\n'.join(text_lines))).strip()
            role, text = speaker_text(text)
            values = {'text': text, 'role': role, 'in': stamp[1], 'out': stamp[2], 'relative': True}
        elif subtitle_source and (raw.isdigit() or raw.startswith('WEBVTT')):
            continue
        else:
            values = row_fields(raw, header)
        if values is None:
            source = source_rows.get(line)
            if not source or source['group'] not in timing.DEFAULT_GROUPS:
                if source:
                    extras.append(source)
                continue
            a = source['a']
            values = {'role':source['role'], 'text':raw[a:]}
        original = {key:values.get(key,'') for key in ('in','out','role','text')}
        if original['in'] or original['out']:
            consumed.add(line)
        section = values.get('scene') or scene
        if values.get('scene'):
            scene = values['scene']
        if not any(original.values()):
            continue
        text = original['text']
        # A translation or note may repeat the dialogue. Anchor edits to the declared column.
        if scr_features.enhanced_tables() and 'text' in header and len(raw.split('\t')) > header['text']:
            cells = raw.split('\t')
            cell = cells[header['text']]
            at = sum(len(c)+1 for c in cells[:header['text']]) + len(cell)-len(cell.lstrip())
        else:
            at = max(0,raw.rfind(text))
        row = dict(line=line,a=at,b=min(len(raw),at+len(text)),order=line,
                   role=speaker_name(original['role']),corrected_text=text,ids=[],status='review',
                   group='对白' if original['role'] else '正文',section=section,
                   source_values=original)
        pair = None
        if mode!='untimed' and original['in'] and original['out']:
            try:
                if values.get('relative'):
                    a,b = [subtitle_frames(original[k],rate) for k in ('in','out')]
                else:
                    a,b = [frame(original[k],rate,drop)-origin for k in ('in','out')]
                if a>=0 and a<b and clock(b+origin,rate,drop)[:2]<'24':
                    pair = [a,b]
            except ValueError:
                pass
        rows.append(row)
        intervals.append(pair)
    if not rows:
        raise ValueError('没有可导入的对白，请检查台本')
    detected = 'timed' if len(consumed)==len(rows) else 'mixed' if consumed else 'untimed'
    draft.update(rows=rows,other_rows=extras,groups=[g for g in timing.DEFAULT_GROUPS if any(r['group']==g for r in rows)],
                 split_version=2,timing='tap',scr_source_mode=mode,scr_source_type=detected)
    _assign_import(draft, intervals)
    return draft


def preview(draft):
    rows = []
    for row in draft['rows'][:30]:
        original = row['source_values']
        rows.append(dict(line=row['line']+1,scene=row['section'],role=row['role'],text=row['corrected_text'],
                         source_in=original['in'],source_out=original['out'],
                         issue='、'.join(label for label, missing in (
                             ('缺台词',not row['corrected_text']),
                             ('时间码待核对',draft['scr_source_mode']!='untimed' and
                              not row.get('in') and (original['in'] or original['out']))) if missing)))
    # The table is truncated to 30 lines. Check the entire script independently.
    rate, drop, origin = timing.base(draft)
    early = 0
    first = None
    for row in draft['rows']:
        value = row['source_values']['in']
        start = source_frame(value, rate, drop, origin)
        if start is not None and start < 0:
            early += 1
            if first is None:
                first = dict(line=row['line'] + 1, time=value)
    return dict(kind=draft['scr_source_type'], rows=rows, total=len(draft['rows']),
                before_origin=early, first_early=first, origin=draft['origin'])


def project_scenario(job):
    """Respect explicit choices. Only infer a mode for unclassified shared scripts."""
    prior = job.get('scr_scenario') or 'original'
    if (job.get('source_format') != 'project' or job.get('scr_scenario_explicit')
            or prior == 'foreign'):
        return prior
    if re.search(r'译制|中文配音|外语|dubbed', job.get('title') or '', re.I):
        return 'foreign'
    # Older project imports defaulted to original even for English narration.
    speech = [s.get('text','') for s in job.get('segments', []) if s.get('text','').strip()]
    if len(speech) >= 3 and any(re.search(r'[一-鿿]', r.get('subtitle_text','')) for r in job.get('rows', [])):
        foreign = sum(bool(re.search(r'[a-zA-Z]{2,}', text)) and not re.search(r'[一-鿿]', text)
                      for text in speech)
        if foreign >= .8 * len(speech):
            return 'foreign'
    return prior


def match_counts(job):
    """ASR segments, provisional timecodes and candidate links are not accepted matches."""
    lines = [row for row in job.get('rows', []) if row.get('status') not in ('excluded','merged')
             and not row.get('kind') and row.get('role') not in ('画面字幕','上屏字幕','片头字幕')]
    size = len(job.get('segments', []))
    matched = sum(row.get('status') == 'ready' and
                  any(type(i) is int and 0 <= i < size for i in (row.get('ids') or []))
                  for row in lines)
    return dict(matched=matched, pending=sum(row.get('status') == 'review' for row in lines))


def import_project(source):
    """Build a review draft from the shared task's structured dialogue rows."""
    base = source['frame_rate']
    rate = Fraction(base['numerator'], base['denominator'])
    drop = base['drop_frame']
    rows, lines, stamps, starts = [], [], [], []
    for index, cue in enumerate(source['cues']):
        text, role = cue['text'], cue['role']
        start, end = cue['start'] or '', cue['end'] or ''
        lines.append(text)
        rows.append(dict(line=index, a=0, b=len(text), order=index, role=role,
                         corrected_text=text, cue_id=cue['id'], source_reel=cue['reel'], ids=[], status='review',
                         group='对白' if role else '正文', section=cue['reel'],
                         source_values={'in': start, 'out': end, 'role': role, 'text': text}))
        pair = None
        try:
            if start:
                start_frame = frame(start, rate, drop)
                starts.append(start_frame)
                if end:
                    end_frame = frame(end, rate, drop)
                    if start_frame < end_frame and clock(end_frame, rate, drop)[:2] < '24':
                        pair = (start_frame, end_frame)
        except ValueError:
            pass
        stamps.append(pair)
    if not rows:
        raise ValueError('该任务还没有可供审校的中央台本')
    origin = min(starts, default=0)
    intervals = [[pair[0]-origin, pair[1]-origin] if pair else None for pair in stamps]
    has_time = [bool(row['source_values']['in'] or row['source_values']['out']) for row in rows]
    source_type = 'timed' if all(has_time) else 'mixed' if any(has_time) else 'untimed'
    draft = dict(kind='document', title=source['title'], revision=1, status='待校对',
                 source_format='project', segments=[], rate=str(rate), origin=clock(origin, rate, drop),
                 lines=lines, rows=rows, other_rows=[],
                 groups=[g for g in timing.DEFAULT_GROUPS if any(r['group']==g for r in rows)],
                 timing='tap', pace=220, split_version=2, open_frame=None,
                 scr_source_type=source_type, scr_source_mode='auto', scr_scenario='original',
                 scr_director_confirmation=True, scr_project_source_revision=source['revision'])
    if scr_features.trial.get():
        declared = source.get('scr_scenario') or source.get('scenario')
        if declared in ('foreign','original'):
            draft.update(scr_scenario=declared, scr_scenario_explicit=True)
        else:
            draft['scr_scenario'] = project_scenario(draft)
    _assign_import(draft, intervals)
    return draft


def source_frame(value, rate, drop, origin):
    """Convert a sheet address or a relative subtitle timestamp to media frames."""
    if not value:
        return None
    try:
        if re.fullmatch(r'\d{2}:\d{2}:\d{2}[,.]\d{3}', value):
            return subtitle_frames(value, rate)
        if re.fullmatch(r'\d{2}:\d{2}:\d{2}', value):
            value += ';00' if drop else ':00'
        return frame(value, rate, drop) - origin
    except ValueError:
        return None


def _group_starts(starts):
    groups = {}
    for index, start in starts.items():
        groups.setdefault(start, []).append(index)
    return groups


def sheet_origin(job, origin):
    # Preserve the verbatim sheet. Relative IN/OUT use the picture's first frame as zero.
    if job.get('scr_sheet_zero') is not None:return job['scr_sheet_zero']
    return 0 if job.get('scr_relative_source') else origin


def anchor_script(job):
    # Manual calibration defines the script clock at video frame zero.
    # Refresh only imported, unconfirmed source placements, never hand edits or ASR spans.
    job.pop('scr_relative_source', None)
    job['scr_fixed_script'] = True
    intervals = source_intervals(job)
    rate, drop, origin = timing.base(job)
    for i, row in enumerate(job['rows']):
        if (row.get('status')!='review' or not source_timing_pending(row) or row.get('ids')
                or not row.get('reason','').startswith('原台本') or not row.get('source_values')):
            continue
        pair = intervals.get(i)
        if pair:
            row['in'],row['out'] = (clock(origin+at, rate, drop) for at in pair)
        else:
            row.pop('in',None)
            row.pop('out',None)


def source_intervals(job):
    """Map supplied source timecodes to picture-relative review intervals."""
    if 'duration' not in job or job.get('kind') != 'media':
        return {}
    rate, drop, origin = timing.base(job)
    separator = ';' if drop else ':'
    last_frame = frame(f'23:59:59{separator}{round(rate)-1:02}', rate, drop)
    limit = min(math.ceil(job['duration'] * rate), last_frame - origin)
    sources = {}
    for index, row in enumerate(job['rows']):
        if row['status'] in ('excluded', 'merged') or row.get('kind') or row.get('spans'):
            continue
        if row.get('role') in ('画面字幕', '上屏字幕', '片头字幕'):
            continue
        source = row.get('source_values') or {}
        start, end = (source_frame(source.get(field), rate, drop, sheet_origin(job, origin)) for field in ('in', 'out'))
        if start is not None and 0 <= start < limit:
            sources[index] = (start, end)
        elif not source.get('in') and end is not None and 0 < end <= limit:
            sources[index] = (None, end)

    starts = sorted({start for start, _ in sources.values() if start is not None})
    intervals = {}
    for index, (start, end) in sources.items():
        row = job['rows'][index]
        source = row['source_values']
        length = timing.reading_frames(row.get('subtitle_text') or source.get('text', ''), rate, 230)
        length = min(math.ceil(rate * 8), max(math.ceil(rate * 1.2), length))
        if start is None:
            previous = bisect_left(starts, end)
            floor = starts[previous - 1] if previous else 0
            start = max(floor, end - length)
        elif end is None or not start < end <= limit:
            next_start = bisect_right(starts, start)
            ceiling = starts[next_start] if next_start < len(starts) else limit
            end = min(ceiling, start + length)
        if start < end:
            intervals[index] = [start, end]
    return intervals


def source_timing_pending(row):
    return (not row.get('human_confirmed') and not row.get('timing_edit')
            and row.get('reason') not in ('人工确认', '台词待定位确认'))


def place_source_timing(job):
    intervals = source_intervals(job)
    if not intervals:
        return
    rate, drop, origin = timing.base(job)
    for index, pair in intervals.items():
        row = job['rows'][index]
        if not source_timing_pending(row):
            continue
        if job.get('scr_scenario') != 'foreign' and row.get('in') and row.get('out'):
            continue
        start, end = (clock(origin + offset, rate, drop) for offset in pair)
        source = row['source_values']
        reason = '原台本时码，待核对'
        if not source.get('out'):
            reason = '原台本入点，出点待核对'
        elif not source.get('in'):
            reason = '原台本出点，入点待核对'
        row.update({'in': start, 'out': end, 'status': 'review', 'reason': reason})


def cue_references(job):
    """One proposed interval per imported line. None means it needs manual location."""
    from collections import Counter
    if not job.get('scr_source_type') or 'duration' not in job:
        return {}
    rate, drop, origin = timing.base(job)
    limit = math.ceil(job['duration'] * rate)
    refs, starts, fixed = {}, {}, {}
    used = Counter(k for row in job['rows'] if row['status'] in ('ready','review') for k in row.get('ids',[]))
    for i, row in enumerate(job['rows']):
        if row['status'] == 'merged':
            continue
        source = row.get('source_values') or {}
        if not source:
            continue
        unique_match = row.get('ids') and row.get('reason')!='台词待定位确认' and all(used[k]==1 for k in row['ids'])
        if row.get('in') and row.get('out') and (unique_match or row.get('human_confirmed') or row.get('timing_edit') or row['status']=='ready'):
            pair = [source_frame(row[k],rate,drop,origin) for k in ('in','out')]
            if None not in pair and 0 <= pair[0] < pair[1] <= limit:
                fixed[i] = pair
        if job.get('scr_source_mode')!='untimed' and source.get('in'):
            refs[i] = None
            start = source_frame(source['in'],rate,drop,sheet_origin(job, origin))
            if start is not None and 0 <= start < limit:
                starts[i] = start
    # A yellow result is auditioned at the director's original timestamp. A
    # nearby speech segment is evidence for comparison, not a new source IN.
    if job.get('scr_analysis') == 'ready':
        next_start = limit
        for start, indices in sorted(_group_starts(starts).items(), reverse=True):
            for i in indices:
                row = job['rows'][i]
                if (row['status'] != 'review' or row.get('human_confirmed') or row.get('timing_edit')
                        or row.get('reason') in ('人工确认', '台词待定位确认')):
                    continue
                source = row['source_values']
                if source.get('out'):
                    end = source_frame(source['out'],rate,drop,sheet_origin(job, origin))
                else:
                    length = timing.reading_frames(row.get('subtitle_text') or source.get('text',''),rate,230)
                    end = min(next_start, start + max(math.ceil(rate*1.2),length))
                if end is not None and start < end <= limit:
                    fixed[i] = [start,end]
            next_start = start
    counts = Counter(starts.values())
    order = sorted(set(starts)|set(fixed),key=lambda i:(job['rows'][i]['line'],job['rows'][i]['a']))
    for pos,i in enumerate(order):
        if i in fixed:
            refs[i] = fixed[i]
            continue
        row = job['rows'][i]
        start = starts[i]
        end = source_frame(row['source_values'].get('out'),rate,drop,sheet_origin(job, origin))
        if end is None:
            if counts[start] > 1:
                continue
            if pos and order[pos-1] in fixed:
                start = max(start,fixed[order[pos-1]][1])
            next_start = limit
            if pos+1 < len(order):
                following = order[pos+1]
                next_start = fixed[following][0] if following in fixed else starts[following]
            length = timing.reading_frames(row.get('subtitle_text') or row['source_values'].get('text',''),rate,230)
            end = min(next_start,start+max(math.ceil(rate*1.2),length))
        if start < end <= limit:
            refs[i] = [start,end]
    for i, pair in (source_intervals(job).items() if job.get('scr_scenario') else ()):
        row = job['rows'][i]
        if source_timing_pending(row) and not (job['scr_scenario']=='foreign' and row['status']=='ready' and i in fixed):
            refs[i] = pair
    return refs


def video_roles(segments, summaries=(), rows=()):
    """Untrusted hints only. Do not assign a speaker's inferred name to the script."""
    declared = {}
    confirmed = {}
    speaker_groups = {}
    for row in rows:
        ids = row.get('ids') or []
        if (not row.get('role') or not (row.get('role_edited') or row.get('bound_role'))
                or row.get('kind') or row.get('status') not in ('ready','review') or len(ids)!=1
                or not 0 <= ids[0] < len(segments)):
            continue
        index = ids[0]
        speaker = segments[index].get('speaker')
        if speaker not in (None, ''):
            confirmed.setdefault(str(speaker), {}).setdefault(row['role'],index)
    hints = []
    for i, segment in enumerate(segments):
        text = segment.get('text', '').strip()
        speaker = segment.get('speaker')
        if speaker not in (None, ''):
            speaker_groups.setdefault(str(speaker),len(speaker_groups)+1)
        match = re.search(r'(?:^|[，。！？、\s])(?:我叫|我是)([\u4e00-\u9fff]{2,4})(?=[，。！？、\s]|$)', text)
        if match and speaker not in (None, ''):
            declared.setdefault(str(speaker), {}).setdefault(match[1], i)
        hints.append([(match[1], i, '自报身份')] if match else [])
    for i, segment in enumerate(segments):
        speaker = segment.get('speaker')
        names = declared.get(str(speaker), {})
        manual = confirmed.get(str(speaker), {})
        if not hints[i] and len(manual)==1 and set(names)<=set(manual):
            name, at = next(iter(manual.items()))
            hints[i].append((name,at,'同一说话人的其他台词已确认角色'))
        if i and not hints[i] and len(manual)<=1:
            prev = segments[i-1]
            call = re.match(r'^([小老][\u4e00-\u9fff]|[\u4e00-\u9fff]{1,2}(?:队|总|医生|老师))[，！、]', prev['text'].strip())
            if (call and 0 <= segment['start']-prev['end'] <= 4 and
                    re.match(r'^(好|嗯|是|收到|知道|明白|在)', segment['text'].strip())):
                conflict = (speaker not in (None, '') and prev.get('speaker') == speaker) or (names and call[1] not in names)
                hints[i].append((call[1], i-1, '紧接点名应答' + ('；说话人标签冲突，请核听' if conflict else '')))
        if not hints[i] and len(names) == 1 and not manual:
            name, at = next(iter(names.items()))
            hints[i].append((name, at, '同一说话人自报身份'))
    # Restrict summary evidence to the matching scene. Never turn a mere mention into an assignment.
    for scene in summaries:
        summary = scene.get('summary') or ''
        if not summary:
            continue
        start = bisect_left(segments, scene['start'], key=lambda x:x['start'])
        for i in range(start, len(segments)):
            if segments[i]['start'] >= scene['end']:
                break
            for j, (name, at, why) in enumerate(hints[i]):
                if name in summary:
                    hints[i][j] = (name, at, why+'；段落总结提及'+name)
    result = []
    for segment, hint in zip(segments,hints):
        group = speaker_groups.get(str(segment.get('speaker')))
        if hint:
            name, at, why = hint[0]
            result.append(dict(name=name,segment=at,reason=why))
        elif group is not None:
            result.append(dict(speaker_group=group,reason='原声分出了同一说话人，姓名依据不足'))
        else:
            result.append({})
    return result
