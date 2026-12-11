"""Delivery fields derived from the script, with explicit director overrides."""
from difflib import SequenceMatcher
import re

PAREN = re.compile(r'（([^（）]+)）|\(([^()]+)\)')
PERFORMANCE = re.compile(r'笑|气息|吸气|喘|叹|呼气|抽泣|哭|惊呼|旁白|画外|内心|心声|低声|轻声|大声|停顿|耳语|喊|OS|VO', re.I)


def role_fields(label):
    names, notes = [], []
    for part in re.split(r'[/／]', label or ''):
        name = PAREN.sub('', part).strip()
        if name:
            names.append(name)
        notes.extend(f'{name}：{m[0]}' for m in PAREN.finditer(part))
    return '/'.join(names), notes


def extract(text, role, marks=()):
    """Keep a line-internal cue next to a verbatim anchor in the recording note."""
    notes, body, end = [], [], 0
    ranges = {(m.start(),m.end()): role for m in PAREN.finditer(text) if PERFORMANCE.search(m[0])}
    offset = 0
    for mark in marks:
        hint = mark.get('quote','')
        at = text.find(hint,offset) if hint else -1
        if at >= 0:
            ranges[at,at+len(hint)] = mark.get('role') or role
            offset = at+len(hint)
    if not ranges and re.fullmatch(r'(?:一声|一阵|轻轻|用力)?(?:轻笑|苦笑|笑声|叹气|倒吸凉气|喘息|吸气|抽泣)[。！]?',text):
        ranges[0,len(text)] = role
    for (start,stop),owner in sorted(ranges.items()):
        if start<end:continue
        body.append(text[end:start])
        anchor = ''.join(body).rstrip()[-12:]
        place = f'「{anchor}」后' if anchor else '句首'
        notes.append(f'{owner+" · " if owner else ""}{place}{text[start:stop]}')
        end = stop
    return ''.join(body) + text[end:], notes


def role_parts(row, text):
    parts = row.get('speaker_parts') or []
    if not parts:
        return [[text, row.get('role', '')]]
    before = ''.join(piece for piece, _ in parts)
    if before == text:
        return parts
    # Keep ownership through word edits. An edit spanning different speakers
    # has no single attested owner until the editor assigns one.
    owners = [role for piece, role in parts for _ in piece]
    result = []
    for kind, a, b, x, y in SequenceMatcher(None, before, text, autojunk=False).get_opcodes():
        if kind == 'equal':
            result.extend(zip(text[x:y], owners[a:b]))
        else:
            roles = set(owners[a:b] if a < b else owners[max(0,a-1):a+1])
            result.append((text[x:y], roles.pop() if len(roles)==1 else ''))
    runs = []
    for piece, role in result:
        if not piece:
            continue
        if runs and runs[-1][1] == role:
            runs[-1][0] += piece
        else:
            runs.append([piece, role])
    return runs


def split_roles(original, text, cursor, children):
    parts = role_parts(original, text)
    if not original.get('speaker_parts'):
        return
    for child, (lo, hi) in zip(children, ((0, cursor), (cursor, len(text)))):
        selected = []
        start = 0
        for piece, role in parts:
            stop = start + len(piece)
            if start < hi and lo < stop:
                selected.append([piece[max(0, lo-start):hi-start], role])
            start = stop
        if selected:
            selected[0][0] = selected[0][0].lstrip()
            selected[-1][0] = selected[-1][0].rstrip()
        child['speaker_parts'] = [part for part in selected if part[0]]
        child['role'] = ' / '.join(dict.fromkeys(role for piece, role in selected if piece.strip() and role))


def source_boundary(raw, edited, cursor):
    if raw == edited:return cursor
    if len(raw)<2:raise ValueError('原文不足两个字符，无法划分两段原文')
    for tag,a,b,x,y in SequenceMatcher(None,raw,edited,autojunk=False).get_opcodes():
        if x<=cursor<y:
            cut=a+round((cursor-x)*(b-a)/(y-x))
            return max(1,min(len(raw)-1,cut))
    return len(raw)-1


def fields(source, role, row):
    name, heading = role_fields(role)
    spoken, inline = extract(source, name, row.get('performance', ()))
    text = row.get('subtitle_text', row.get('corrected_text', spoken))
    # Newer raw rows can carry a verbatim selection with an embedded direction.
    if text == source:
        text = spoken
    note = row['note'] if row.get('note_edited') else '；'.join(dict.fromkeys(
        n for n in [*heading, *inline, row.get('note', '')] if n))
    return name, text, note


def review_fields(source, role, row):
    """Media proofing keeps the selected source verbatim until a person edits it."""
    name, _ = role_fields(role)
    text = row.get('subtitle_text', source)
    if not text and not row.get('words_edited') and not extract(source, name, row.get('performance', ()))[0]:
        text = source
    return name, text, row.get('note', '')


def clean_review_note(row, source):
    if not row.get('note') or row.get('literal_note'):
        return
    generated = set(extract(source, row.get('role',''), row.get('performance', ()))[1])
    anchors = row.get('note_anchors', [])
    kept = []
    for part in row['note'].split('；'):
        explicit = next((a for a in anchors if a.get('comment')==part), None)
        if explicit is None:
            anchor = next((a for a in anchors if not a.get('comment') and part.endswith(' · '+a['quote'])), None)
            if anchor:
                part = anchor['quote']
            elif part in generated:
                continue
        kept.append(part)
    row['note']='；'.join(kept)


def keep_director_notes(previous, matched):
    by_origin = {}
    for r in matched:
        by_origin.setdefault((r['line'],r['a'],r['b']), []).append(r)
    for old in previous:
        candidates = by_origin.get((old['line'],old['a'],old['b']), [])
        if len(candidates) != 1:
            if old.get('note_edited') or old.get('cue_id'):
                raise ValueError('重新匹配改变了已有台词的范围，已保留现有校对结果')
            continue
        target=candidates[0]
        for field in ('cue_id','cue_origins','split_origins','prompt_version','note_anchors','margin_notes'):
            if field in old:
                target[field]=old[field]
        if old.get('note_edited') or old.get('prompt_version'):
            target.update(note=old.get('note',''),note_edited=bool(old.get('note_edited')))


def separate_notes(note, right_text):
    left, right = [], []
    for piece in (note or '').split('；'):
        if not piece:continue
        match = re.search(r'「([^」]+)」后',piece)
        (right if match and match[1] in right_text else left).append(piece)
    return '；'.join(left), '；'.join(right)
