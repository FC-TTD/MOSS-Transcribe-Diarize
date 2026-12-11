"""Four-column dialogue script shared by the delivery editor and print exports."""
from html import escape
import re

HEADERS = ('时间码（IN / OUT）', '角色名', '台词内容', '备注')
WEIGHTS = dict(zip(HEADERS, (16, 10, 51, 23)))
SIGNOFF = '编制 ______________　　审校 ______________　　日期 ______________'


def title(data):
    first, second = (data.get('lines', []) + ['', ''])[:2]
    if '《' in first and len(first) < 65 and re.match(r'^第.{1,6}集', second) and len(second) < 90:
        return first.strip() + '　' + second.strip()
    return data.get('title') or '配音项目'


def metadata(data, submitted):
    label = '审校版' if submitted else '工作稿'
    return f"{label} v{data['revision']}　·　{data['rate']} fps"


def annotations(data, row, text):
    items = []
    if row.get('added'):
        source = '、'.join(row.get('added_by') or []) or ('语音转写' if row.get('from_transcript') else '未记录')
        items.append(dict(kind='addition', text='新增 · '+source, marks=[]))
    if row.get('revised'):
        items.append(dict(text=text, marks=row.get('revision_marks', [])))
    target = row.get('added_id') if row.get('added') else row.get('source')
    labels = {'line':'交付改词', 'split':'交付拆句', 'merge':'交付合并', 'track_delete':'交付删句'}
    for change in data.get('track_comments', []):
        if target not in change['targets'] or (change['action']=='line' and not row.get('added')):
            continue
        def quotes(parts):
            return '、'.join('「'+part+'」' for part in parts)
        if change['action']=='speech_insert':
            items.append(dict(text='转写增词 · '+quotes(change['after']),marks=[]))
            continue
        value = labels.get(change['action'], '交付修改')+' · '+quotes(change['before'])
        if change['after']:
            value += ' → '+quotes(change['after'])
        items.append(dict(text=value, marks=[]))
    return items


def runs(item):
    pos = 0
    for start, end in item['marks']:
        yield item['text'][pos:start], False
        yield item['text'][start:end], True
        pos = end
    yield item['text'][pos:], False


def print_page(data, read_text, submitted, table=None, styled_cells=None):
    name = escape(title(data))
    version = escape(metadata(data, submitted))
    rows = []
    for row in sorted(data['rows'] if table is None else [], key=lambda r:r.get('in') or '99'):
        if row['status'] not in ('review','ready'):
            continue
        text = read_text(row)
        timing = (escape(row['in'])+'<br>'+escape(row['out'])
                  if row.get('in') and row.get('out') else '待定位')
        if row['status']=='review' and row.get('in'):
            timing += '<br>待确认'
        notes = [escape(row.get('note') or '')] if row.get('note') else []
        for item in annotations(data,row,text):
            notes.append(''.join('<u>'+escape(t)+'</u>' if marked else escape(t) for t,marked in runs(item)))
        rows.append('<tr><td>'+timing+'</td><td>'+escape(row.get('role') or '')+'</td><td>'+
                    escape(text)+'</td><td>'+'<br>'.join(notes)+'</td></tr>')
    columns = ''.join(f'<col style="width:{w}%">' for w in WEIGHTS.values())
    heads = '<th>时间码<br>IN / OUT</th>'+''.join('<th>'+s+'</th>' for s in HEADERS[1:])
    if table is not None:
        weights = [WEIGHTS.get(h,23) for h in table[0]]
        columns = ''.join(f'<col style="width:{w/sum(weights)*100:.2f}%">' for w in weights)
        heads = ''.join('<th>'+escape(h)+'</th>' for h in table[0])
        def cell_html(i,j,value):
            runs=(styled_cells or {}).get((i,j))
            if not runs:return escape(str(value))
            return ''.join('<i>'+escape(text)+'</i>' if italic else escape(text) for text,italic in runs)
        rows = ['<tr>'+''.join('<td>'+cell_html(i,j,v)+'</td>' for j,v in enumerate(values))+'</tr>'
                for i,values in enumerate(table[1:],1)]
    return f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{name} · 配音台词本 · {version}</title><style>
*{{box-sizing:border-box}}html{{color:#1e1e1e;background:#edefee;font:14px/1.45 system-ui,sans-serif}}body{{margin:0}}
nav{{position:sticky;top:0;background:#f8faf9;border-bottom:1px solid #cad1cd;padding:9px 16px;display:flex;gap:12px;align-items:center;justify-content:center;z-index:1;flex-wrap:wrap}}
button,a{{font:inherit}}button{{padding:6px 14px;border:1px solid #255941;border-radius:5px;background:#255941;color:white;cursor:pointer}}a{{color:#285c45}}
article{{width:min(210mm,100%);margin:14px auto;padding:14mm;background:white;box-shadow:0 2px 12px #172d201a}}
header{{border-top:3px solid #262626;padding:9px 0 8px}}h1{{font-size:20px;line-height:1.35;margin:3px 0 4px}}header p{{margin:0;font-size:12px}}
table{{width:100%;table-layout:fixed;border-collapse:collapse;font-size:10pt;line-height:1.36}}th,td{{border:1px solid #979797;padding:3px 5px;text-align:left;vertical-align:top;white-space:pre-wrap;overflow-wrap:anywhere}}
th{{background:#efefef;font-weight:650}}td:first-child{{font:9pt/1.4 ui-monospace,monospace}}thead{{display:table-header-group}}tr{{break-inside:avoid}}
footer{{border-top:1px solid #777;padding-top:8px;margin-top:14px;text-align:right;font-size:12px;break-inside:avoid}}u{{text-underline-offset:2px}}
@media screen and (max-width:580px){{article{{padding:10px}}td,th{{padding:3px}}col:first-child{{width:26%!important}}col:nth-child(3){{width:41%!important}}}}
@page{{size:A4 portrait;margin:13mm 12mm 15mm;@bottom-center{{content:counter(page) " / " counter(pages);font:9pt sans-serif;color:#444}}}}
@media print{{html,body{{background:white}}nav{{display:none}}article{{width:100%;margin:0;padding:0;box-shadow:none}}thead{{break-inside:avoid}}}}
</style><nav><button onclick="window.print()">打印 / 存储为 PDF</button>{edition_links(data,submitted) if table is None else ''}</nav>
<article><header><p>配音台词本</p><h1>{name}</h1><p>{version}　·　{len(rows)} 条</p></header>
<table><colgroup>{columns}</colgroup><thead><tr>{heads}</tr></thead><tbody>{''.join(rows)}</tbody></table>
<footer>{SIGNOFF}</footer></article></html>'''


def edition_links(data, submitted):
    base = '../..' if submitted else '.'
    rev = data['revision'] if submitted else data.get('submitted_revision')
    if submitted:
        route = f'{base}/submissions/{rev}'
        return f'<a href="{route}/docx">下载 Word</a><a href="{route}/xlsx">下载 Excel</a><a href="{base}/print">查看当前工作稿</a>'
    if rev:
        return f'<a href="{base}/submissions/{rev}/print">查看审校版 v{rev}</a>'
    return ''
