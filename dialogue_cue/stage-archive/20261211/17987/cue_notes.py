"""Persistent cue identities and conservative migration of historical recording notes."""
import json
import sqlite3
from contextlib import closing
from uuid import NAMESPACE_URL, uuid4, uuid5


def migrate(job):
    # Same raw version read twice before a save must produce identical identities.
    seen = set()
    for group in ('rows', 'other_rows', 'added_subtitles'):
        for index, row in enumerate(job.get(group, [])):
            ref = row.get('cue_id')
            if not ref or ref in seen:
                origin = [job['id'], group, index, row.get('added_id'), row.get('line'), row.get('a'), row.get('b')]
                ref = uuid5(NAMESPACE_URL, json.dumps(origin)).hex
                row['cue_id'] = ref
            seen.add(ref)
            if 'prompt_version' in row:
                continue
            raw = row.get('note', '')
            if raw:
                # A binding is usable only when both the saved quote and the full
                # comment agree. Free text can contain any punctuation, including ；.
                bound = [a for a in row.get('note_anchors', []) if valid_anchor(job,row,a)]
                proven = list(dict.fromkeys(a['comment'] for a in bound))
                archive = job.setdefault('legacy_note_archive', {})
                archive[ref] = dict(raw=raw, anchors=row.get('note_anchors', []),
                                    review_needed=not proven or raw!='；'.join(proven))
                row['note'] = '；'.join(proven) if raw=='；'.join(proven) else ''
            row['prompt_version'] = 1
    job['notes_version'] = 1


def plain_hint(value):
    """Remove one presentation wrapper only when it surrounds the entire hint."""
    value=(value or '').strip()
    if not value or (value[0],value[-1]) not in (('(',')'),('（','）')):
        return value
    depth=0
    for i,ch in enumerate(value):
        if ch==value[0]:depth+=1
        if ch==value[-1]:depth-=1
        if depth==0 and i<len(value)-1:return value
    return value[1:-1].strip() if depth==0 else value


def screen_information(row, lines):
    """Present the saved hint with its marked source excerpts, as in video preview."""
    value = row.get('note') or ''
    if row.get('screen_hint') or not value:
        return value
    groups = {}
    directions=set()
    for part in row.get('note_anchors') or []:
        line = part.get('line')
        if not isinstance(line, int) or not 0 <= line < len(lines):
            continue
        quote = lines[line][part['a']:part['b']]
        if quote:
            comment=part.get('comment') or part.get('quote') or value
            groups.setdefault(comment, []).append(quote)
            if part.get('inline_direction'):directions.add(comment)
    comments = sorted(groups, key=len, reverse=True)
    blocks = []
    while value:
        match = next((c for c in comments if value == c or value.startswith(c+'；')), None)
        if match is None:
            block, _, value = value.partition('；')
        else:
            quote = '\n'.join(groups[match])
            body = match[len(quote):].removeprefix('］').removeprefix(']').lstrip() if match.startswith(quote) else match
            block = plain_hint(match) if match in directions else '“'+quote+'”'+('\n'+body if body else '')
            value = value[len(match)+1:]
        blocks.append(block)
    return plain_hint('；'.join(blocks))


def valid_anchor(job, row, anchor):
    if not isinstance(anchor, dict) or not isinstance(anchor.get('comment'),str):
        return False
    line, a, b = (anchor.get(k) for k in ('line','a','b'))
    return (all(type(v) is int for v in (line,a,b)) and 0 <= line < len(job['lines'])
            and 0 <= a < b <= len(job['lines'][line]) and job['lines'][line][a:b] == anchor.get('quote')
            and (anchor.get('bound') is True or any(p.get('line')==line and p.get('a',-1)<=a and b<=p.get('b',-1)
                for p in row.get('spans') or [row])))


def bind_new(row):
    row.update(cue_id=uuid4().hex, prompt_version=1)


def split_owners(left, right):
    prior=list(dict.fromkeys([left['cue_id'], *left.get('cue_origins',[]), *left.get('split_origins',[])]))
    for child in (left,right):
        bind_new(child)
        child.pop('cue_origins',None)
        child['split_origins']=prior


def merge_owners(target, rows):
    target['cue_origins'] = list(dict.fromkeys(ref for row in rows
        for ref in [row['cue_id'], *row.get('cue_origins', [])] if ref != target['cue_id']))
    pending=list(dict.fromkeys(ref for row in rows for ref in row.get('split_origins',[])))
    if pending:target['split_origins']=pending



class WorkNotes:
    """Only author-scoped operations are exposed. No private data enters job JSON."""
    def __init__(self, directory):
        self.path = directory / 'work-notes.sqlite3'

    def connect(self):
        db = sqlite3.connect(self.path)
        db.execute('''CREATE TABLE IF NOT EXISTS notes (
            project TEXT NOT NULL, author TEXT NOT NULL, target TEXT NOT NULL, body TEXT NOT NULL,
            PRIMARY KEY (project, author, target))''')
        db.execute('''CREATE TABLE IF NOT EXISTS split_assignments (
            project TEXT NOT NULL, author TEXT NOT NULL, original TEXT NOT NULL, child TEXT NOT NULL,
            PRIMARY KEY (project,author,original,child))''')
        db.execute('''CREATE TABLE IF NOT EXISTS work_note_ranges (
            project TEXT NOT NULL, author TEXT NOT NULL, target TEXT NOT NULL,
            line INTEGER NOT NULL, a INTEGER NOT NULL, b INTEGER NOT NULL,
            PRIMARY KEY (project,author,target,line,a,b))''')
        return db

    def read(self, project, author):
        with closing(self.connect()) as db:
            return dict(db.execute('SELECT target, body FROM notes WHERE project=? AND author=?',(project,author)))

    def ranges(self, project, author):
        result={}
        with closing(self.connect()) as db:
            for target,line,a,b in db.execute(
                'SELECT target,line,a,b FROM work_note_ranges WHERE project=? AND author=? ORDER BY line,a',
                (project,author)):
                result.setdefault(target,[]).append(dict(line=line,a=a,b=b))
        return result

    def write(self, project, author, target, body, ranges=()):
        with closing(self.connect()) as db, db:
            if body:
                db.execute('INSERT INTO notes VALUES (?,?,?,?) ON CONFLICT(project,author,target) '
                           'DO UPDATE SET body=excluded.body', (project,author,target,body))
                db.executemany('INSERT OR IGNORE INTO work_note_ranges VALUES (?,?,?,?,?,?)',
                               [(project,author,target,s['line'],s['a'],s['b']) for s in ranges])
            else:
                db.execute('DELETE FROM work_note_ranges WHERE project=? AND author=? AND target=?',(project,author,target))
                db.execute('DELETE FROM notes WHERE project=? AND author=? AND target=?',(project,author,target))

    def pending(self, project, author, job):
        notes=self.read(project,author)
        rows=[row for name in ('rows','other_rows','added_subtitles') for row in job.get(name,[])]
        present={ref for row in rows for ref in (row['cue_id'],*row.get('cue_origins',[]),*row.get('split_origins',[]))}
        with closing(self.connect()) as db:
            resolved={origin for origin,child in db.execute(
                'SELECT original,child FROM split_assignments WHERE project=? AND author=?',(project,author)) if child in present}
        pending={}
        for row in rows:
            if row.get('status') in ('excluded','merged'):continue
            sources={ref:notes[ref] for ref in row.get('split_origins',[]) if ref in notes and ref not in resolved}
            if sources:pending[row['cue_id']]=sources
        return pending

    def assign(self, project, author, original, child):
        # Keep the old binding for undo and exports of earlier editions.
        with closing(self.connect()) as db, db:
            db.execute('INSERT INTO notes SELECT project,author,?,body FROM notes WHERE project=? AND author=? AND target=? '
                       'ON CONFLICT(project,author,target) DO UPDATE SET body=notes.body || char(10) || excluded.body',
                       (child,project,author,original))
            db.execute('INSERT OR IGNORE INTO work_note_ranges SELECT project,author,?,line,a,b '
                       'FROM work_note_ranges WHERE project=? AND author=? AND target=?',(child,project,author,original))
            db.execute('INSERT INTO split_assignments VALUES (?,?,?,?)',(project,author,original,child))


def source_ranges(rows):
    result=[]
    for row in rows:
        spans=row.get('script_hits',[]) if row.get('added') else row.get('spans') or [row]
        for span in spans:
            if all(isinstance(span.get(k),int) for k in ('line','a','b')):
                result.append({k:span[k] for k in ('line','a','b')})
    return result


def active_targets(job):
    targets={'p:'+str(i) for i in range(len(job['lines']))}
    for group in ('rows','other_rows','added_subtitles'):
        for row in job.get(group,[]):
            if row.get('status') not in ('excluded','merged'):
                targets.update([row['cue_id'], *row.get('cue_origins',[])])
    return targets


def for_row(notes, row):
    targets = [row.get('cue_id'), *row.get('cue_origins', [])]
    if not row.get('added'):
        targets.extend('p:'+str(part['line']) for part in row.get('spans') or [row])
    return '\n'.join(notes[t] for t in dict.fromkeys(targets) if t in notes)
