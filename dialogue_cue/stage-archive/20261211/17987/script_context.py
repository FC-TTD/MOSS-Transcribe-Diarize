"""Explicit screenplay structure and conservative recovery from existing ASR."""
import re
import unicodedata
from collections import Counter
from difflib import SequenceMatcher

CAST = re.compile(r'^(?:登场角色|主要角色|人物表|出场人物|角色表)\s*[:：]?\s*(.*)$')
SCENE = re.compile(r'^(?:内|外|内转外|外转内)[\s·.／/－-]+(?:日|夜|晨|昏)|^(?:INT|EXT)\.|^第[零一二三四五六七八九十\d]+场')
VOICE = re.compile(r'内心独白|内心旁白|心声旁白|心声|内心|独白|画外音|旁白|通讯\s*[Oo][.．]?[Ss]|[Oo][.．]?[Ss][.．]?|[Vv][.．]?[Oo][.．]?')
ROLE_LABEL = re.compile(r'^\s*(?:角色名?|说话人)\s*[:：]\s*([\w·・]{1,20})\s*$')
NAME = re.compile(r'[\w·・]{1,20}')
PREFIX = re.compile(r'^\s*([^（）():：]{1,120}?)((?:\s*(?:（[^（）\n]{1,160}）|\([^()\n]{1,160}\)))*)\s*(?:[：:]\s*(.*)|$)')
SCREEN = {'画面字幕','屏显文字','屏幕文字','画面文字','屏显字幕','地点字幕','HUD 视角闪现','HUD显示','HUD 显示','HUD提示'}


def analyse(lines,attested=()):
    names={'旁白','独白','画外音','群杂','众人'}|{re.split('[（(]',role,1)[0].strip() for role in attested}
    cast_line=None
    for i,raw in enumerate(lines):
        label=ROLE_LABEL.fullmatch(raw)
        if label:names.add(label[1])
        title=CAST.fullmatch(raw.strip())
        if title:
            listing=title[1] or (lines[i+1] if i+1<len(lines) else '')
            items=[x.strip() for x in re.split('[、,，;/；]',listing)]
            items=[re.sub(r'[（(].*?[）)]|若干$', '', x).strip() for x in items]
            valid={x for x in items if NAME.fullmatch(x)}
            if valid:
                names.update(valid)
                if cast_line is None:cast_line=i
        m=PREFIX.fullmatch(raw.strip())
        if m and m[2] and VOICE.fullmatch(m[2].strip()[1:-1].strip()) and NAME.fullmatch(m[1].strip()):
            names.add(m[1].strip())

    heads={};explicit={};active=None
    voice_prefix=re.compile(r'^\s*[（(【]('+VOICE.pattern+r')[）)】]\s*[:：]?\s*',re.I)
    for i,raw in enumerate(lines):
        text=raw.strip()
        if SCENE.search(text):active=None
        label=ROLE_LABEL.fullmatch(text)
        if label:
            active={'role':label[1],'delivery':'','heading_line':i}
            heads[i]=active
            continue
        marker=voice_prefix.match(text)
        if marker:
            context={'role':active['role'] if active else ('旁白' if marker[1]=='旁白' else ''),
                     'delivery':marker[1],'heading_line':i}
            if marker.end()==len(text):
                active=context
                heads[i]=context
            else:
                explicit[i]=context
            continue
        m=PREFIX.fullmatch(text)
        if m and (m[1].strip() in names or all(part.strip() in names for part in re.split('[/／]',m[1]))):
            role=m[1].strip()
            tone=m[2].strip()[1:-1].strip() if m[2] and VOICE.fullmatch(m[2].strip()[1:-1].strip()) else ''
            if not tone and role in {'旁白','独白','画外音'}:tone=role
            active={'role':role,'label':(m[1]+m[2]).strip(),'delivery':tone,'heading_line':i}
            if not m[3]:
                heads[i]=active
                continue
        if active:
            explicit[i]=active
    # This preamble form has a cast list, named background sections, then a
    # scene heading. Stop early if a character starts speaking before the scene.
    metadata=set()
    if cast_line is not None:
        boundary=next((i for i in range(cast_line+1,len(lines)) if SCENE.search(lines[i].strip())),None)
        if boundary is not None and any(x.strip() in {'主要场景','剧情呈现','参考资料','故事梗概','剧情梗概'} for x in lines[:boundary]):
            possible_speech=any(i in heads or (i in explicit and explicit[i]['heading_line']==i)
                                or re.match(r'^\s*[\w·]{1,12}[：:]\s*[“「"]',lines[i])
                                for i in range(boundary) if i not in (cast_line,cast_line+1))
            if not possible_speech:
                # Keep unrecognised material before the cast heading. Only a
                # short, recognisable cover/title is part of the preamble.
                metadata.update(range(cast_line,boundary))
                for i in range(cast_line):
                    title=lines[i].strip()
                    if len(title)<=100 and (('剧本' in title and ('《' in title or title.endswith('剧本'))) or
                            re.match(r'^第[零一二三四五六七八九十百\d]+[集话話][《：:\s]',title)):
                        metadata.add(i)
    return names,heads,explicit,metadata


def normalized(text):
    # Only for retrieval. Use the unmodified source slices for exported text.
    text=re.sub(r'[（(](?:口头禅|心声|内心独白|旁白|画外音|OS|VO)[)）]','',text,flags=re.I)
    return ''.join(c for c in unicodedata.normalize('NFKC',text).casefold() if c.isalnum())


def recover_matches(rows,lines,segments):
    """Look for a unique lexical match inside independently located neighbours."""
    asr=[normalized(s['text']) for s in segments]
    used=Counter(k for r in rows for k in r['ids'])
    following={};right=None
    for i in reversed(range(len(rows))):
        following[i]=right
        if rows[i]['status']=='ready' and rows[i]['ids']:right=min(rows[i]['ids'])
    previous=None
    for i,row in enumerate(rows):
        ids=row['ids']
        if row['status']=='ready' and ids:
            previous=max(ids)
            continue
        right=following[i]
        if row['status']!='review' or not row['role'] or previous is None or right is None:
            continue
        if right<=previous or right-previous>30:
            continue
        query=normalized(lines[row['line']][row['a']:row['b']])
        if len(query)<5:continue
        options=[]
        for start in range(previous+1,right):
            for end in range(start+1,min(start+4,right)+1):
                candidate=list(range(start,end))
                if any(used[k]>(1 if k in ids else 0) for k in candidate):continue
                phrase=''.join(asr[start:end])
                if not phrase:continue
                score=SequenceMatcher(None,query,phrase,autojunk=False).ratio()
                options.append((score,candidate))
        if not options:continue
        options.sort(key=lambda x:-x[0])
        score,best=options[0]
        if ids and best!=ids:continue
        if score<0.82 or (len(options)>1 and score-options[1][0]<0.08):continue
        if not ids:
            row['ids']=best
            used.update(best)
            row['reason']='前后对白之间有相近语音，请核对'
        if score==1 and len(query)>=6:
            row.update(status='ready',reason='前后对白之间原文唯一吻合')


def clear_timed_matches(rows, lines, segments):
    """Reassess proposed intervals, without searching for a new time or speaker."""
    uses = Counter(k for row in rows for k in row['ids'])
    timed = [i for i, row in enumerate(rows) if row['ids'] and row['status'] in {'ready', 'review'}]
    matches = {}
    for pos, i in enumerate(timed):
        row = rows[i]
        ids = row['ids']
        if (row['status'] != 'review' or row.get('reason') not in
                {'请定位或核对', '前后对白之间有相近语音，请核对'} or not row.get('role')
                or row.get('human_confirmed') or row.get('role_conflict') or row.get('kind')
                or not row.get('in') or not row.get('out')):
            continue
        left = rows[timed[pos-1]]['ids'][-1] if pos else -1
        right = rows[timed[pos+1]]['ids'][0] if pos+1 < len(timed) else len(segments)
        if (ids != list(range(ids[0], ids[-1]+1)) or any(uses[k] != 1 for k in ids)
                or left != ids[0]-1 or right != ids[-1]+1):
            continue
        clips = [segments[k] for k in ids]
        if (len({s.get('speaker') for s in clips}) != 1
                or any(float(b['start']) - float(a['end']) > 1 for a, b in zip(clips, clips[1:]))):
            continue
        raw = lines[row['line']]
        script = normalized(raw[row['a']:row['b']])
        spoken = normalized(''.join(s['text'] for s in clips))
        if min(len(script), len(spoken)) < 5:
            continue
        if script == spoken:
            matches[i] = '相邻时段衔接，连续对白与原句一致'
            continue
        # Hesitation, delivery particles and a pronoun after a vocative may disappear in speech.
        def core(text):
            return re.sub(r'的(?!确|士|卢)', '', text.removeprefix('哦').rstrip('啊呀啦呢嘛'))
        if core(script) == core(spoken) and len(core(script)) >= 5:
            matches[i] = '相邻时段衔接，仅语气或助词有差异'
            continue
        vocative = re.match(r'^\s*([^，,。！？!?\s]{1,6})[，,]\s*你(?!们)', raw[row['a']:row['b']])
        if vocative and spoken == normalized(vocative[1]) + script[len(normalized(vocative[1]))+1:]:
            matches[i] = '称呼和后半句一致，成片省略了称呼后的代词'
            continue
        # The two accepted variants express taking on the same task. Require the entire
        # utterance, a script catchphrase annotation, and the speaking character's name.
        role = re.escape(normalized(row['role']))
        forms = (rf'(?:任务收到|收到任务){role}(?:威武|出马)', rf'{role}出马(?:使命必达|保证完成任务)')
        if ('口头禅' in raw and any(re.fullmatch(a, script) and re.fullmatch(b, spoken)
                                   for a, b in (forms, forms[::-1]))):
            matches[i] = '同一角色承接任务的口头禅改写，前后时段衔接'
    return matches
