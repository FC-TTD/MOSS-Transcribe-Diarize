"""Compare returned dialogue and assemble frozen multilingual deliverables."""
from collections import Counter, defaultdict
from difflib import SequenceMatcher
from fractions import Fraction
from hashlib import sha256
from io import BytesIO
import json
import re
from unicodedata import normalize
from zipfile import ZIP_DEFLATED, ZipFile

from matching import clock, frame
from text_exports import content, FORMATS, write_sheet


# The legacy vocabulary is also needed to recover saved word-choice indices.
_LEGACY_DIRECTION = re.compile(r'[（(]\s*(?:气|吸气|呼气|喘气|喘息|笑|轻笑|苦笑|叹气|停顿|编|画外音|旁白|OS|VO)\s*[）)]', re.I)
_PARENTHESES = re.compile(r'（([^（）()]*)）|\(([^（）()]*)\)')
_DIRECTION_WORDS = frozenset("""
气 吸气 呼气 喘气 喘息 笑 轻笑 苦笑 叹气 停顿 编 画外音 旁白 os vo
打斗气 打斗喘气 大喘气 深吸气 倒吸气 换气 出气 咳 咳嗽 干咳 清嗓 清嗓子
大笑 笑声 冷笑 失笑 笑着 笑着说 哭 泣 哭声 抽泣 哽咽 呻吟 惊呼
低声 轻声 小声 压低声音 压低嗓音 提高音量 大声 喊 叫 吼 叫喊 喊叫 尖叫 大叫 吼叫 大吼 低吼 耳语
短暂停顿 稍顿 顿了顿 稍停 长停顿 低语 气声 带笑 气喘 急促 吞咽
紧张 紧张的呼吸 生气 愤怒 激动 惊讶 犹豫 不耐烦 无奈 不屑 疑惑 慌张 急切 尴尬
""".split())


def direction_spans(text):
    for match in _PARENTHESES.finditer(text):
        body = normalize('NFKC', match[1] if match[1] is not None else match[2]).casefold()
        words = re.split(r'[\s,、/;!?.…·+]+', body.strip(' \t,、/;!?.…·+'))
        if len(words)>1 and words[-1]=='连续':
            words.pop()
        if words and all(word in _DIRECTION_WORDS for word in words):
            yield match.span()


def spoken_projection(text):
    """Readable dialogue and its offsets in the original production script."""
    hidden = {i for start, end in direction_spans(text) for i in range(start, end)}
    kept = [(i, ch) for i, ch in enumerate(text) if i not in hidden]
    if not hidden:
        return text, {i:i for i in range(len(text))}
    projected = ''.join(ch for _, ch in kept)
    if not any(ch.isalnum() for ch in projected):
        return '', {}
    start = len(projected) - len(projected.lstrip())
    stop = len(projected.rstrip())
    return projected[start:stop], {i: offset for offset, (i, _) in enumerate(kept[start:stop])}


def spoken_text(text):
    return spoken_projection(text)[0]


def spoken_chars(text, *, legacy=False):
    spans = (match.span() for match in _LEGACY_DIRECTION.finditer(text)) if legacy else direction_spans(text)
    silent = {i for start, end in spans for i in range(start, end)}
    letters, positions = [], []
    for pos, char in enumerate(text):
        if pos in silent:
            continue
        for folded in normalize('NFKC', char).casefold():
            if folded.isalnum():
                letters.append(folded)
                positions.append(pos)
    return ''.join(letters), positions


def normalized(text):
    return spoken_chars(text)[0]


def literal_changes(source, actual, *, anchors=False, legacy=False):
    before, src_positions = spoken_chars(source,legacy=legacy)
    after, dst_positions = spoken_chars(actual,legacy=legacy)
    changes = []
    for op, a, b, c, d in SequenceMatcher(None, before, after, autojunk=False).get_opcodes():
        if op != 'equal':
            changes.append(dict(kind={'replace':'替换','insert':'多读','delete':'漏读'}[op],
                                source=src_positions[a:b], actual=dst_positions[c:d]))
            if anchors:
                changes[-1]['anchor'] = (src_positions[a] if a<len(src_positions) else
                                         src_positions[-1]+1 if src_positions else len(source))
    return changes


def project_finding(finding):
    """Keep persisted part indices when projecting earlier comparison results."""
    source, before = spoken_projection(finding['source'])
    actual, after = spoken_projection(finding['actual'])
    if finding['kind'] == '增录' and not actual:
        return None
    result = {**finding, 'source':source, 'actual':actual}
    if finding['kind'] != '改词':
        return result
    if normalized(source) == normalized(actual):
        return None
    changes = []
    for change in word_changes(finding, legacy='changes' not in finding):
        a = [before[i] for i in change['source'] if i in before]
        b = [after[i] for i in change['actual'] if i in after]
        if a or b:
            anchor = next((offset for i, offset in before.items() if i >= change['anchor']),len(source))
            changes.append(dict(kind='替换' if a and b else '漏读' if a else '多读',
                                source=a, actual=b, anchor=anchor))
        else:
            changes.append(None)
    return {**result, 'changes':changes}


def word_changes(finding, *, legacy=False):
    if 'changes' in finding:
        return finding['changes']
    return literal_changes(finding['source'],finding['actual'],anchors=True,legacy=legacy)


def complete_word_choice(finding, choice):
    if choice.get('action') != 'partial':
        return choice
    changes = word_changes(finding)
    parts = choice['parts']
    if any(change and str(i) not in parts for i,change in enumerate(changes)):
        return choice
    text, _, _ = render_review_words(finding,changes,parts)
    return {**choice,'action':'keep' if text==finding['source'] else 'edit','text':text,'role':''}


def divide_transcript(text, cue_words):
    """Split a merged ASR sentence only when every cue has literal anchors."""
    actual, positions = spoken_chars(text)
    expected = ''.join(cue_words)
    if not actual or any(not words for words in cue_words):
        return None
    blocks = SequenceMatcher(None, expected, actual, autojunk=False).get_matching_blocks()
    anchors = {a+i:b+i for a,b,size in blocks for i in range(size)}
    bounds, start = [0], 0
    for index, words in enumerate(cue_words):
        end = start + len(words)
        hits = [anchors[k] for k in range(start, end) if k in anchors]
        if len(hits) * 2 < len(words):
            return None
        if index:
            # Keep unmatched suffixes/prefixes with their closest aligned words.
            first = next(k for k in range(start, end) if k in anchors)
            boundary = max(previous_hit + 1, hits[0] - (first - start))
            bounds.append(positions[boundary])
        previous_hit = hits[-1]
        start = end
    bounds.append(len(text))
    return [text[a:b].strip() for a,b in zip(bounds, bounds[1:])]


def compare(script, segments, rate, origin, *, cue_matches=None):
    drop = ';' in origin
    zero = frame(origin,rate,drop)
    segments = [{**s,'text':spoken_text(s['text'])} if isinstance(s.get('text'),str)
                and 0<=s['start']<s['end'] else {**s,'start':0,'end':0,'text':''} for s in segments]
    eligible = [i for i,seg in enumerate(segments) if seg['text'].strip()]
    starts = [round(Fraction(str(seg['start']))*rate) for seg in segments]
    ends = [round(Fraction(str(seg['end']))*rate) for seg in segments]
    words = [normalized(seg['text']) for seg in segments]
    covered = set()
    result = []

    def finding(kind, cue, text, left, right, segments=()):
        target = cue['id'] if cue else None
        ref = sha256(json.dumps([kind,target,left,right,text],ensure_ascii=False).encode()).hexdigest()[:20]
        result.append(dict(id=ref,kind=kind,cue=target,source=cue['text'] if cue else '',actual=text,
                           start=clock(zero+left,rate,drop) if left is not None else '',
                           end=clock(zero+right,rate,drop) if right is not None else '',
                           segments=list(segments)))
        if kind=='改词':
            result[-1]['changes'] = word_changes(result[-1])

    timed, pending = [], []
    for cue in script['cues']:
        if not spoken_text(cue['text']).strip():
            continue
        if cue.get('timing_unresolved') or not cue.get('out'):
            pending.append(cue)
            continue
        left,right = [frame(cue[k],rate,drop)-zero for k in ('in','out')]
        timed.append((left, right, cue, normalized(cue['text'])))
    timed.sort(key=lambda entry:entry[0])
    assigned = defaultdict(list)
    active, cursor = [], 0
    for i in sorted(eligible, key=starts.__getitem__):
        a,b = starts[i],ends[i]
        active = [n for n in active if timed[n][1]>a]
        while cursor<len(timed) and timed[cursor][0]<b:
            if timed[cursor][1]>a and timed[cursor][3]:
                active.append(cursor)
            cursor += 1
        matches = []
        for n in active:
            left,right,_,expected = timed[n]
            overlap = min(b,right)-max(a,left)
            if overlap>0 and overlap*3>=min(b-a,right-left):
                matches.append(n)
        if not matches:
            continue
        pieces = None
        if len(matches)>1 and all(timed[x][1]<=timed[y][0] for x,y in zip(matches,matches[1:])):
            pieces = divide_transcript(segments[i]['text'], [timed[n][3] for n in matches])
        if pieces:
            for n,piece in zip(matches,pieces):
                assigned[n].append((i,piece,True))
        else:
            def rank(n):
                left,right,_,expected = timed[n]
                return (expected==words[i], min(b,right)-max(a,left), -abs(a-left))
            n = max(matches,key=rank)
            assigned[n].append((i,segments[i]['text'],False))
        covered.add(i)

    unused_by_text = defaultdict(list)
    for i in eligible:
        if i not in covered:
            unused_by_text[words[i]].append(i)
    for n,(left,right,cue,expected) in enumerate(timed):
        chunks = assigned[n]
        if not expected:
            finding('待回听',cue,'',left,right)
            continue
        if not chunks:
            nearby = [i for i in unused_by_text[expected] if i not in covered and abs(starts[i]-left)<=round(3*rate)]
            if len(nearby)!=1:
                finding('漏录',cue,'',left,right)
                continue
            i, = nearby
            covered.add(i)
            chunks = [(i,segments[i]['text'],False)]
        matched = [i for i,_,_ in chunks]
        actual = ' '.join(piece for _,piece,_ in chunks)
        a,b = starts[matched[0]],max(ends[i] for i in matched)
        if expected!=normalized(actual):
            finding('改词',cue,actual,a,b,matched)
        shared = any(shared for _,_,shared in chunks)
        if cue_matches is not None:
            cue_matches[cue['id']] = dict(actual=actual,start=clock(zero+a,rate,drop) if not shared and b>a else '',
                                          end=clock(zero+b,rate,drop) if not shared and b>a else '')
        if not shared and (
                abs(a-left)>max(2,round(rate/4)) or abs(b-right)>max(2,round(rate/2))):
            finding('时间偏移',cue,actual,a,b,matched)
    # Locate untimed lines only when both the script and the unassigned speech have a unique match.
    remaining = defaultdict(list)
    for i in eligible:
        if i not in covered:
            remaining[words[i]].append(i)
    counts = Counter(normalized(cue['text']) for cue in pending)
    for cue in pending:
        text = normalized(cue['text'])
        candidates = remaining[text]
        if text and counts[text]==1 and len(candidates)==1:
            hit=candidates[0]
            covered.add(hit)
            finding('待定位',cue,segments[hit]['text'],starts[hit],ends[hit],[hit])
        else:
            finding('待定位',cue,'',None,None)
    for i in eligible:
        if i not in covered:
            finding('增录',None,segments[i]['text'],starts[i],ends[i],[i])
    return result


def review_choice(value, finding):
    if not isinstance(value,dict) or value.get('action') not in ('keep','actual','edit','retake'):
        raise ValueError('请选择保留台本、采纳实录、修本或退回补录')
    action = value['action']
    allowed = ('text','role')
    fields = {name:value.get(name,'') for name in allowed}
    if any(not isinstance(v,str) or len(v)>(12000 if k=='text' else 200)
           for k,v in fields.items()):
        raise ValueError('请核对修订台词和角色')
    if action=='actual' and not finding['actual']:
        raise ValueError('此项没有可采纳的实录台词')
    if action=='edit' and not fields['text'].strip():
        raise ValueError('请填写修订后的台词')
    if action in ('actual','edit') and finding['cue'] is None and not fields['role'].strip():
        raise ValueError('采用增录前请指定角色')
    if action=='retake' and finding['cue'] is None:
        raise ValueError('增录项请选择是否保留或纳入台词本')
    return {'action':action,**fields}


def review_word_choice(value, finding, previous, index):
    changes = word_changes(finding)
    if finding['kind']!='改词' or type(index) is not int or not 0<=index<len(changes) or not changes[index]:
        raise ValueError('这处字词差异已更新')
    action = value.get('action') if isinstance(value,dict) else None
    text = value.get('text','') if isinstance(value,dict) else ''
    if action not in ('actual','keep','edit') or not isinstance(text,str) or len(text)>12000:
        raise ValueError('请核对字词处理方式')
    parts = dict(previous.get('parts',{}))
    if not parts and previous.get('action') in ('keep','actual'):
        parts = {str(i):{'action':previous['action']} for i in range(len(changes))}
    if not parts and previous.get('action')=='edit':
        raise ValueError('本句已有整句修订，请使用修改整句')
    parts[str(index)] = {'action':action,'text':text}
    if any(change and str(i) not in parts for i,change in enumerate(changes)):
        return dict(action='partial',parts=parts)
    result, _, _ = render_review_words(finding, changes, parts)
    if not result.strip() or len(result)>12000:
        raise ValueError('请核对修订后的整句台词')
    return dict(action='keep' if result==finding['source'] else 'edit', text=result,role='',parts=parts)


def render_review_words(finding, changes, parts):
    source = [(pos, char, None) for pos, char in enumerate(finding['source'])]
    pending = set()
    for i, change in reversed(list(enumerate(changes))):
        if change is None:
            continue
        part = parts.get(str(i))
        if not part or part['action']=='retake':
            pending.update(change['source'])
            continue
        if part['action']=='keep':
            continue
        indices = change['actual']
        replacement = (spoken_text(part['text']) if part['action']=='edit' else
                       finding['actual'][indices[0]:indices[-1]+1] if indices else '')
        removed = set(change['source'])
        if part['action']=='actual' and replacement:
            # When ASR replaces several words with one phrase, their internal
            # punctuation belongs to the old phrase. Keep performance cues.
            boundary = '，。！？、；：,.!?;:…'
            for left,right in zip(change['source'],change['source'][1:]):
                gap = finding['source'][left+1:right]
                if gap and all(char.isspace() or char in boundary for char in gap):
                    removed.update(range(left+1,right))
        for pos in sorted(removed,reverse=True):
            del source[pos]
        adopted_kind = change['kind'] if part['action']=='actual' and indices else None
        source.insert(change['anchor'], (None, replacement, adopted_kind))
    text, marks, adopted, offset = [], [], defaultdict(list), 0
    for original, value, adopted_kind in source:
        text.append(value)
        if original in pending:
            marks.append(offset)
        if adopted_kind:
            adopted[adopted_kind].extend(range(offset, offset+len(value)))
        offset += len(value)
    return ''.join(text), marks, adopted


def review_text_preview(finding, choice):
    changes = word_changes(finding)
    parts = choice.get('parts')
    if parts:
        text, marks, adopted = render_review_words(finding, changes, parts)
    elif choice.get('action') in ('actual','edit'):
        text = finding['actual'] if choice['action']=='actual' else spoken_text(choice['text'])
        marks, adopted = [], defaultdict(list)
        if choice['action']=='actual':
            for change in changes:
                if change and (positions := change['actual']):
                    adopted[change['kind']].extend(range(positions[0],positions[-1]+1))
    else:
        text, marks, adopted = render_review_words(finding, changes, {})
        if choice.get('action')=='keep':
            marks = []
    return dict(changes=changes,preview_text=text,preview_marks=marks,
                preview_adopted=sorted(pos for group in adopted.values() for pos in group),
                preview_insertions=adopted.get('多读',[]))


def credit_rows(rows):
    keys = {'role','translated_role','name','credit','translated_credit','order'}
    if not isinstance(rows,list) or len(rows)>500:
        raise ValueError('署名表最多 500 行')
    validated = []
    for row in rows:
        if not isinstance(row,dict) or set(row)!=keys:
            raise ValueError('请检查署名列')
        if type(row['order']) is not int or row['order']<0 or row['order']>9999:
            raise ValueError('署名排序须为 0 至 9999')
        for name in keys-{'order'}:
            if not isinstance(row[name],str) or len(row[name])>200 or any(ord(c)<32 for c in row[name]):
                raise ValueError('署名与岗位须为 200 字以内的单行文字')
        if not row['role'].strip() or not row['name'].strip():
            raise ValueError('署名须填写岗位或角色和姓名')
        validated.append({key:value.strip() if isinstance(value,str) else value for key,value in row.items()})
    return sorted(validated,key=lambda item:item['order'])


def apply_cue_edits(cues, edits, timing=None):
    rows = {cue['id']: dict(cue) for cue in cues}
    for cue_id, edit in (edits or {}).items():
        if edit.get('deleted'):
            rows.pop(cue_id,None)
        elif cue_id in rows or 'character' in edit:
            rows.setdefault(cue_id,{'id':cue_id}).update(edit)
    for cue_id, pair in (timing or {}).items():
        if cue := rows.get(cue_id):
            cue.update({'in':pair['start'],'out':pair['end']})
            cue.pop('timing_unresolved',None)
    return sorted(rows.values(),key=lambda row:row['in'])


def signed_script(script, findings, decisions, timing=None, edits=None):
    copy = [dict(cue) for cue in script['cues']]
    rows = {cue['id']:cue for cue in copy}
    for finding in findings:
        choice = decisions[finding['id']]
        action = choice['action']
        if action=='keep':
            continue
        if action=='retake':
            raise ValueError('还有待补录台词，请回交新版音频并复核')
        cue = rows.get(finding['cue'])
        if cue is None:
            cue = {'id':finding['id'],'character':'','text':'','in':finding['start'],'out':finding['end'],'reel':'台本'}
            copy.append(cue)
        if action=='edit' or finding['kind']!='时间偏移':
            if choice.get('parts'):
                cue['text'] = review_text_preview(finding,choice)['preview_text']
            else:
                cue['text'] = choice['text'] if action=='edit' else finding['actual']
        if action=='actual' and finding['kind'] in ('时间偏移','待定位'):
            cue.pop('timing_unresolved',None)
            cue.update({'in':finding['start'],'out':finding['end']})
        if choice['role']:
            cue['final_role'] = choice['role']
    return apply_cue_edits(copy,edits,timing)


DEFAULT_LABELS = {
    'zh': [('角色／岗位','role'),('姓名','name'),('署名','credit'),('交付署名','translated_credit')],
    'en': [('Role','translated_role'),('Name','name'),('Credit','translated_credit')],
}
DELIVERY_COLUMNS = {'role','translated_role','name','credit','translated_credit'}


def layout_options(language, columns, parallel):
    if language not in DEFAULT_LABELS or type(parallel) is not bool:
        raise ValueError('请检查交付语言和并列署名选项')
    if columns is None:
        return DEFAULT_LABELS[language]
    if (not isinstance(columns,list) or not 1<=len(columns)<=6 or
        any(not isinstance(col,list) or len(col)!=2 or not isinstance(col[0],str) or
            not 1<=len(col[0])<=80 or not isinstance(col[1],str) or col[1] not in DELIVERY_COLUMNS for col in columns)):
        raise ValueError('请按顺序填写栏目名称和字段')
    return [tuple(col) for col in columns]


def names_table(rows, columns, parallel, language):
    def cell(row,key):
        return row[key] or (row['role'] if key=='translated_role' else
                            row['credit'] or row['name'] if key=='translated_credit' else
                            row['name'] if key=='credit' else '')
    header = [label for label,_ in columns]
    if not parallel:
        return [header]+[[cell(row,key) for _,key in columns] for row in rows]
    groups = {}
    for row in rows:
        groups.setdefault(cell(row,'translated_role' if language=='en' else 'role'),[]).append(row)
    joiner = ' / ' if language=='en' else '、'
    grouped = [[joiner.join(dict.fromkeys(cell(row,key) for row in group)) for _,key in columns]
               for group in groups.values()]
    return [header,*grouped]


def display_roles(script):
    return {r['id']:'' if r.get('is_subtitle') else r['name'] for r in script['characters']}


def deliver(final, kind, part, language='zh', columns=None, parallel=False):
    if kind not in ('docx','xlsx') or part not in ('script','cast','crew','combined','all'):
        raise ValueError('请选择 Word 或 Excel，以及交付范围')
    fields = layout_options(language,columns,parallel)
    english = language=='en'
    titles = (('Dialogue','Cast','Dubbing Crew') if english else ('最终台词本','配音演员表','录音职员表'))
    script = final['script']
    role_names = display_roles(script)
    heads = ['In','Out','Role','Dialogue'] if english else ['入点','出点','角色','台词']
    dialogue = [heads, *[[cue['in'],cue.get('out','') or '',cue.get('final_role') or
                          role_names.get(cue['character'],''),text] for cue in final['cues']
                          if not cue.get('screen_hint') and (text := spoken_text(cue['text']))]]
    tables = dict(zip(('script','cast','crew'),(
        dialogue,names_table(final['cast'],fields,parallel,language),names_table(final['crew'],fields,parallel,language))))
    labels = dict(zip(tables,titles))
    revision=final.get('task_revision') or script['review_edition']['revision']
    data = dict(revision=revision,rate=final['rate'],origin=final['origin'],
                title=final['title'],lines=[],edition_label=('Final v' if english else '最终版 v')+
                str(revision)+' · '+final['rate']+' fps',
                signoff=('Prepared by ______________    Approved by ______________    Date ______________'
                         if english else '编制 ______________　　签定 ______________　　日期 ______________'))
    name = f'final-v{data["revision"]}'
    if not data['revision']:
        name = 'final-'+final['reference'][-12:]
        data['edition_label']=('Reviewed supplied script' if english else '人工定稿复核签定版')+' · '+final['rate']+' fps'
    if part=='all':
        memory = BytesIO()
        with ZipFile(memory,'w',compression=ZIP_DEFLATED) as archive:
            for key,table in tables.items():
                archive.writestr(labels[key]+'.'+kind,content(kind,table,[],{**data,'document_label':labels[key]},submitted=True))
        return memory.getvalue(),'application/zip',name+'.zip'
    if part=='combined':
        if kind=='xlsx':
            from openpyxl import Workbook
            book = Workbook()
            book.remove(book.active)
            book.properties.title = data['title']
            book.properties.subject = data['edition_label']
            for key,table in tables.items():
                target = book.create_sheet(labels[key])
                widths = [3.1,3.1,3.2,9.2] if key=='script' else [18.6/len(table[0])]*len(table[0])
                write_sheet(target,table,widths,data['title'],data['edition_label'],label=labels[key],signoff=data['signoff'])
            target = BytesIO()
            book.save(target)
            return target.getvalue(),FORMATS[kind],name+'.'+kind
        from docx import Document
        doc = Document()
        doc.add_heading(data['title'] + ' · v' + str(data['revision']),0)
        for key,table in tables.items():
            doc.add_heading(labels[key],1)
            section = doc.add_table(rows=0,cols=len(table[0]))
            section.style='Table Grid'
            for values in table:
                cells=section.add_row().cells
                for cell,value in zip(cells,values):
                    cell.text=value
        target=BytesIO()
        doc.save(target)
        return target.getvalue(),FORMATS[kind],name+'.'+kind
    return content(kind,tables[part],[],{**data,'document_label':labels[part]},submitted=True),FORMATS[kind],name+'-'+part+'.'+kind
