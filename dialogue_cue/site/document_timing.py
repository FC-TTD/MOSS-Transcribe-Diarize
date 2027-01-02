"""Frame-based timing for documents without a media track."""
import re
import cue_notes
import delivery
from fractions import Fraction

from matching import RATES, clock, frame
from script_context import analyse, SCENE, SCREEN, VOICE


GROUPS = ('对白', '旁白／心声', '歌词', '正文', '画面字幕', '标题／段标', '备注', '新增字幕')
DEFAULT_GROUPS = GROUPS[:4]
PERFORMANCE_SOUND = re.compile(r'[（(](?:[^（）()]*?(?:笑|喘|叹气|吸气|气息|抽泣))[^（）()]*[）)]')
SECTION = re.compile(r'(?<!\S)[\[【(（]?(?:INTRO|VERSE|PRE[- ]?CHORUS|CHORUS|BRIDGE|OUTRO|主歌|副歌|桥段|前奏|尾声)(?:\s*[0-9一二三四五六七八九十]+)?[\]】)）]?(?=\s|$)')
LYRIC_HEADING = re.compile(r'^(?:全角色版|完整版|分角色版)?歌词(?:本)?$')
CJK_SPACE = re.compile(r'(?<=[\u3400-\u9fff，。！？、；])\s+(?=[\u3400-\u9fff])')
END = re.compile(r'[。！？!?；;]+[”’」』"]*|(?<=\w)\.(?=\s|$)')
CAPTION = re.compile(r'^(?:'+'|'.join(map(re.escape, SCREEN | {'字幕','屏显','屏幕字幕','地点卡'}))+r')\s*[：:]\s*')
NOTE = re.compile(r'^(?:镜头|画面|备注|场景|地点|时间|说明|标题|HUD)\s*[：:]')
SPEAKER = re.compile(r'([\w·・/／]{1,90})(?:[（(][^()（）]+[)）])*\s*[：:].+')


def classify(lines, title='', lyric_file=False):
    likely = {m[1] for s in lines if (m := SPEAKER.fullmatch(s)) and m[1] != "歌词" and not CAPTION.match(s) and not NOTE.match(s)}
    # Descriptive labels must not become the speaker of the following lines.
    _, heads, contexts, meta = analyse(lines, likely)
    sections = [list(SECTION.finditer(s)) for s in lines]
    lyric = (lyric_file or '歌词' in title or any(LYRIC_HEADING.fullmatch(s) for s in lines)
             or any(ms and (ms[0].start() == 0 or len(ms) > 1) for ms in sections))
    rows = []

    def add(line, a, b, group, role=''):
        s = lines[line]
        while a < b and s[a].isspace(): a += 1
        while b > a and s[b-1].isspace(): b -= 1
        if a < b:
            rows.append(dict(line=line, a=a, b=b, role=role, group=group,
                             order=len(rows), ids=[], status='review'))

    def phrases(i, a, b, group, role, spaced=False):
        fragment = lines[i][a:b]
        cuts = {m.end() for m in END.finditer(fragment)}
        if spaced:
            cuts.update(m.end() for m in CJK_SPACE.finditer(fragment))
        start = a
        for end in sorted(cuts | {len(fragment)}):
            add(i, start, a+end, group, role)
            start = a+end

    for i, s in enumerate(lines):
        if caption := CAPTION.match(s):
            phrases(i, caption.end(), len(s), '画面字幕', '')
            continue
        heading = LYRIC_HEADING.fullmatch(s) or (
            i == 0 and lyric and len(lines) > 1 and LYRIC_HEADING.fullmatch(lines[1]))
        if heading or i in meta or i in heads:
            add(i, 0, len(s), '标题／段标')
            continue
        ms = sections[i] if lyric else []
        if not ms and PERFORMANCE_SOUND.fullmatch(s.strip()):
            add(i,0,len(s),'对白',contexts.get(i,{}).get('label',''))
            continue
        if not ms and (SCENE.search(s) or NOTE.match(s) or re.fullmatch(r'[（(【\[].*[）)】\]]',s)):
            add(i, 0, len(s), '备注')
            continue
        ctx = contexts.get(i, {})
        role = ctx.get('role', '')
        source_label = ctx.get('label') or role
        start = 0
        if role and ctx.get('heading_line') == i and (prefix := re.match(r'^\s*'+re.escape(source_label)+r'\s*[：:]\s*', s)):
            start = prefix.end()
        group = '旁白／心声' if ctx.get('delivery') or role and VOICE.search(role) else '对白' if role else '歌词' if lyric else '正文'
        if lyric_prefix := re.match(r'^歌词\s*[：:]\s*',s):
            start, group, role = lyric_prefix.end(), '歌词', ''
        for marker in ms:
            phrases(i, start, marker.start(), group, role, group == '歌词')
            add(i, marker.start(), marker.end(), '标题／段标')
            start = marker.end()
        phrases(i, start, len(s), group, role, group == '歌词')
    if not rows:
        raise ValueError('没有可拆句的正文')
    return rows


def prepare(lines):
    return [r for r in classify(lines) if r['group'] in DEFAULT_GROUPS]


def initialize(d):
    rows = classify(d['lines'], d['title'], d.get('source_format')=='lrc')
    available = {r['group'] for r in rows}
    selected = [g for g in DEFAULT_GROUPS if g in available] or [g for g in GROUPS if g in available]
    d.update(groups=selected, rows=[r for r in rows if r['group'] in selected],
             other_rows=[r for r in rows if r['group'] not in selected], split_version=2)
    d['rows'],d['other_rows']=with_labels(d)
    assign(d, automatic(d, d['pace']) if d['timing']=='auto' else [None]*len(d['rows']))


def text_of(d, row):
    return row['corrected_text'] if 'corrected_text' in row else d['lines'][row['line']][row['a']:row['b']]


def count(text):
    return max(1, sum(c.isalnum() for c in text))


def reading_frames(text, rate, pace):
    return max(1, round(count(text) * 60 * rate / pace))


def base(d):
    rate=Fraction(d['rate'])
    if rate not in RATES:raise ValueError('不支持的帧率')
    drop=';' in d['origin']
    if drop and rate!=Fraction(30000,1001):raise ValueError('丢帧时间码须使用 29.97 fps')
    origin=frame(d['origin'],rate,drop)
    return rate,drop,origin


def automatic(d, pace):
    if type(pace)!=int or not 1<=pace<=2000:raise ValueError('字速应为 1 至 2000 的整数')
    rate,_,_=base(d)
    end=0
    intervals=[]
    for row in d['rows']:
        start=end
        end=start+reading_frames(text_of(d,row),rate,pace)
        intervals.append([start,end])
    return intervals


def assign(d, intervals):
    if len(intervals)!=len(d['rows']):raise ValueError('台词行数与文档不符')
    rate,drop,origin=base(d)
    latest=0
    for row,pair in zip(d['rows'],intervals):
        if pair is None:
            row.pop('in',None);row.pop('out',None);row['status']='review'
            continue
        if not isinstance(pair,list) or len(pair)!=2 or not all(type(x)==int for x in pair):
            raise ValueError('请按原文顺序拍点')
        start,end=pair
        if start<0 or end<=start or end+origin>=frame('23:59:59'+(';' if drop else ':')+f'{round(rate)-1:02}',rate,drop)+1:
            raise ValueError('每句须有正时长，时间码须在当日范围内')
        latest=max(latest,end)
        row.update(status='ready',**{'in':clock(origin+start,rate,drop),'out':clock(origin+end,rate,drop)})
    d['intervals']=intervals
    d['duration']=float(latest/rate)


def add_subtitle(d, body):
    text,role,note=(body.get(key,'') for key in ('text','role','note'))
    for value,limit in ((text,12000),(role,200),(note,1000)):
        if not isinstance(value,str) or len(value)>limit or any(ord(c)<32 and c not in '\t\n' for c in value):
            raise ValueError('请检查字幕内容、角色和说明')
    author=body.get('author')
    if not isinstance(author,str) or not author.strip() or len(author)>80 or not author.isprintable():
        raise ValueError('请填写添加者姓名或署名（最多 80 个字符）')
    if not (text.strip() or note.strip()):raise ValueError('请填写台词或表演备注')
    rate,drop,offset=base(d)
    pair=[frame(body[k],rate,drop)-offset for k in ('in','out')]
    rows=d['rows']
    index=next((i for i,p in enumerate(d['intervals']) if p and p[0]>pair[0]),len(rows))
    catalog=rows+d.get('other_rows',[])
    for i,r in enumerate(catalog):r.setdefault('order',i)
    order=rows[index]['order'] if index<len(rows) else max((r['order'] for r in catalog),default=-1)+1
    for r in catalog:
        if r['order']>=order:r['order']+=1
    rows.insert(index,dict(added=True,added_by=[author.strip()],added_id=body.get('action_id'),line=0,a=0,b=0,
                           corrected_text=text.strip(),role=role.strip(),note=note.strip(),
                           section='',group='新增字幕',order=order,ids=[],status='ready'))
    cue_notes.bind_new(rows[index])
    if isinstance(d.get('groups'),list) and '新增字幕' not in d['groups']:d['groups'].append('新增字幕')
    intervals=d['intervals'][:]
    intervals.insert(index,pair)
    assign(d,intervals)
    if any(r.get('added') for r in d.get('other_rows',[])):
        change_groups(d,d['groups'])


def change_groups(d, groups, allow_reset=False):
    if not isinstance(groups,list) or not groups or not all(g in GROUPS for g in groups):
        raise ValueError('至少选一种字幕内容')
    def included(row):
        return row['group'] in groups and not (row['status']=='excluded' and row.get('role_disposition')=='non_role')
    if any(r.get('added') for r in d['rows']+d.get('other_rows',[])):
        # Authored cues carry explicit times. Keep existing edit points across category changes.
        for r,p in zip(d['rows'],d['intervals']):r['held_interval']=p
        catalog=sorted(d['rows']+d.get('other_rows',[]),key=lambda r:r['order'])
        if not any(included(r) for r in catalog):raise ValueError('请选择至少一类有内容的台词')
        d.update(rows=[r for r in catalog if included(r)],
                 other_rows=[r for r in catalog if not included(r)],groups=groups)
        assign(d,[r.get('held_interval') for r in d['rows']])
        return
    if d['timing']=='auto' and d['intervals']!=automatic(d,d['pace']) and not allow_reset:
        raise ValueError('组合变化后，将按当前速度重新计算已手调的时间码')
    catalog = sorted(d['rows'] + d['other_rows'], key=lambda r:r['order'])
    chosen = [r for r in catalog if included(r)]
    if not chosen:
        raise ValueError('所选内容没有可上字幕的句子')
    pairs = {r['order']:p for r,p in zip(d['rows'],d['intervals'])}
    intervals = []
    waiting = False
    for row in chosen:
        pair = pairs.get(row['order'], row.get('held_interval'))
        if pair and waiting:
            if d['timing']=='tap' and not allow_reset:
                raise ValueError('组合变化后，新增句之后的拍点需要重拍')
            pair = None
        intervals.append(pair)
        if not pair: waiting = True
    for row in catalog:
        if row['order'] in pairs:
            row['held_interval'] = pairs[row['order']] if d['timing']=='tap' else None
    d.update(rows=chosen, other_rows=[r for r in catalog if not included(r)],
             groups=[g for g in GROUPS if g in groups])
    assign(d,automatic(d,d['pace']) if d['timing']=='auto' else intervals)


def edit_boundary(d, action, index, cursor=None, note_side=None):
    d['rows'],d['other_rows']=with_labels(d)
    rows, intervals = d['rows'], d['intervals']
    if type(index)!=int or not 0<=index<len(rows):
        raise ValueError('请选择一句')
    recalculate = d['timing']=='auto' and intervals==automatic(d,d['pace'])
    row = rows[index]
    text = text_of(d,row)
    if action=='split':
        if type(cursor)!=int or not 0<cursor<len(text) or not all(t.strip() for t in (text[:cursor],text[cursor:])):
            raise ValueError('请把光标放在两段文字之间')
        pair = intervals[index]
        parts = [text[:cursor].rstrip(),text[cursor:].lstrip()]
        replacement = [None,None]
        if pair and not recalculate:
            length = pair[1]-pair[0]
            if length<2: raise ValueError('本句不足两帧，请先延长时间区间')
            weights = [count(part) for part in parts]
            mid = pair[0]+max(1,min(length-1,round(Fraction(length*weights[0],sum(weights)))))
            replacement = [[pair[0],mid],[mid,pair[1]]]
        for other in rows + d['other_rows']:
            if other['order']>row['order']: other['order']+=1
        right = dict(row,order=row['order']+1,note='')
        if row.get('cue_id'):
            cue_notes.split_owners(row,right)
        if row.get('prompt_version') and row.get('note') and (row.get('added') or d.get('kind')!='media'):
            if note_side not in ('left','right'):raise ValueError('请选择上屏提示归上一句还是下一句')
            if note_side=='right':right['note'],row['note']=row['note'],''
        else:
            row['note'],right['note']=delivery.separate_notes(row.get('note',''),parts[1])
        if 'corrected_text' in row:
            row['corrected_text'],right['corrected_text'] = parts
            right['join_before'] = text[len(parts[0]):len(text)-len(parts[1])]
        else:
            right['a'] = row['a']+len(text)-len(parts[1])
            row['b'] = row['a']+len(parts[0])
        delivery.split_roles(row,text,cursor,(row,right))
        rows.insert(index+1,right)
        intervals[index:index+1] = replacement
    else:
        prev = rows[index-1] if index else None
        if not prev or prev['role']!=row['role'] or prev['group']!=row['group'] or prev.get('section')!=row.get('section'):
            raise ValueError('请选择相邻且角色、内容类型一致的两句')
        if any(prev['order']<r['order']<row['order'] for r in d['other_rows']):
            raise ValueError('两句之间还有未选入的原文')
        a,b = intervals[index-1:index+1]
        if bool(a)!=bool(b):
            raise ValueError('请先完成两句的拍点，或撤销上一句拍点后合并')
        gap = ' '
        contiguous = prev['line']==row['line'] and prev['b']<=row['a'] and not d['lines'][row['line']][prev['b']:row['a']].strip()
        if contiguous:
            gap = d['lines'][row['line']][prev['b']:row['a']]
        if 'join_before' in row: gap=row['join_before']
        if contiguous and 'corrected_text' not in prev and 'corrected_text' not in row:
            prev['b']=row['b']
        else:
            prev['corrected_text']=text_of(d,prev)+gap+text
        if prev.get('added') and row.get('added'):
            prev['added_by']=list(dict.fromkeys((prev.get('added_by') or ['未记录'])+(row.get('added_by') or ['未记录'])))
        if prev.get('cue_id') and row.get('cue_id'):cue_notes.merge_owners(prev,(prev,row))
        prev['note']=' · '.join(dict.fromkeys(n for n in (prev.get('note'),row.get('note')) if n))
        rows.pop(index)
        intervals[index-1:index+1] = [[min(a[0],b[0]),max(a[1],b[1])] if a else None]
    assign(d,automatic(d,d['pace']) if recalculate else intervals)


def with_labels(d):
    """Resolve labels from source order once, including hidden structural rows in old jobs."""
    rows = [dict(r) for r in d['rows']]
    others = [dict(r) for r in d.get('other_rows', [])]
    catalog = sorted(rows+others,key=lambda r:(r['line'],r['a']))
    section = note = ''
    for row in catalog:
        if row.get('added'):continue
        text = text_of(d,row).strip()
        if row.get('group')=='标题／段标' and SECTION.fullmatch(text):
            section, note = text, ''
        elif row.get('group')=='备注':
            if SCENE.search(text):
                section,note=text,''
            else:
                note=re.sub(r'^(?:备注|说明)\s*[：:]\s*','',text)
            continue
        row.setdefault('section',section)
        if d.get('kind')!='media' and 'source_values' not in row and not row.get('role_disposition') and row.get('group') not in ('标题／段标','画面字幕','备注'):
            name,spoken,direction=delivery.fields(d['lines'][row['line']][row['a']:row['b']],row['role'],row)
            row['role']=name
            if not row.get('prompt_version'):row['note']=direction
            if spoken!=text_of(d,row):row['corrected_text']=spoken
        if row.get('group')!='标题／段标':note=''
    return rows,others


def reorder(d, source, target):
    rows=d['rows']
    if not all(type(i)==int and 0<=i<len(rows) for i in (source,target)) or source==target:
        raise ValueError('请选择要移动的句子和目标位置')
    calculated=d['timing']=='auto' and d['intervals']==automatic(d,d['pace'])
    rows,d['other_rows']=with_labels(d)
    positions=[r['order'] for r in rows]
    rows.insert(target,rows.pop(source))
    for row,pos in zip(rows,positions):row['order']=pos
    d['rows']=rows
    assign(d,automatic(d,d['pace']) if calculated else d['intervals'])
