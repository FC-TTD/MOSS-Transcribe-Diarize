"""Versioned casting and scheduling rows, with a portable working workbook."""
from copy import deepcopy
from io import BytesIO
from datetime import datetime
from uuid import UUID
from zipfile import BadZipFile, ZipFile

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill


CAST_STATES = ('备选', '初定', '拟约', '已确认')
RUN_STATES = ('待排期', '计划行程', '录制中', '部分完成', '完成', '待补录')
FIELDS = ('role','actor','credit','scene','cues','casting','planned','recording','take_version')
HEADERS = ('记录 ID','角色','演员姓名','交付署名','场次','台词 ID（逗号分隔）',
           '选角状态','计划时间','录制状态','实录版本')
LONGEST_TEXT = 250


def text(value):
    if not isinstance(value,str) or len(value)>LONGEST_TEXT or any(ord(c)<32 for c in value):
        raise ValueError('姓名、角色、场次和计划时间须为 250 字内的单行文字')
    return value.strip()


def row_id(value):
    if not isinstance(value,str) or str(UUID(value))!=value:
        raise ValueError('选角记录 ID 无效，请从工作表复制')
    return value


def assignment(value, cue_catalog, adopted, existing):
    if not isinstance(value,dict) or set(value)-{'schedule_note'}!=set(FIELDS):
        raise ValueError('填写选角记录的各项信息')
    values = dict(value)
    for key in ('role','actor','credit','scene','planned'):
        values[key] = text(values[key])
    note = text(values.pop('schedule_note',''))
    if note:
        if len(note)+len(values['planned'])+3>250:
            raise ValueError('排期备注过长')
        values['schedule_note'] = note
    if not values['actor']:
        raise ValueError('请填写演员姓名')
    if values['casting'] not in CAST_STATES or values['recording'] not in RUN_STATES:
        raise ValueError('选角或录制状态无效')
    cues = values['cues']
    if not isinstance(cues,list) or any(not isinstance(item,str) for item in cues) or len(set(cues))!=len(cues):
        raise ValueError('台词选择中有无效或重复的标识')
    values['cues'] = sorted(cues)
    recorded = existing and existing['recording'] in ('部分完成','完成')
    if recorded:
        locked = ('actor','role','scene','cues','take_version')
        if any(values[field]!=existing[field] for field in locked):
            raise ValueError('已有实录的演员、场次、版本和台词范围已保留，请为待录或补录另建记录')
        if values['recording'] not in ('部分完成','完成'):
            raise ValueError('已录范围保留实录状态，补录范围另建记录')
    else:
        for cue in cues:
            belonging = cue_catalog.get(cue)
            if belonging is None or belonging.get('cast_only') or (values['role'] and belonging['role']!=values['role']):
                raise ValueError('所选台词已变动，或与所选角色不一致')
        if values['role'] and values['role'] not in {r['role'] for r in cue_catalog.values()}:
            raise ValueError('角色已变动，请重新选择')
    take = values['take_version']
    if values['recording'] in ('录制中','部分完成','完成','待补录'):
        if type(take) is not int or (take!=adopted and not (existing and take==existing['take_version'])):
            raise ValueError('实录状态须绑定 REC 已接收版本')
    elif take is not None:
        raise ValueError('计划记录不应填写实录版本')
    return values


def empty():
    return {'revision':0,'rows':{}}


def active_bindings(state):
    state = state or empty()
    excluded = set(state.get('excluded_roles', []))
    return {key: row for key, row in state['rows'].items() if row['role'] not in excluded}


def schedule_time(value):
    if not value:
        return '待排期'
    try:
        stamp = datetime.fromisoformat(value)
    except ValueError:
        return value
    return f"{stamp.year}年{stamp.month}月{stamp.day}日（星期{'一二三四五六日'[stamp.weekday()]}）{stamp:%H:%M} 起"


def schedule_rows(draft):
    slots = {}
    for row in active_bindings(draft.get('scr_cast')).values():
        if row['casting']!='已确认':
            continue
        actors = slots.setdefault(row['planned'],{})
        roles, notes = actors.setdefault(row['actor'],({},{}))
        roles[row['role'] or '其他角色'] = None
        note = ' · '.join(filter(None,(row['scene'],row.get('schedule_note'))))
        if note:
            notes[note] = None
    rows = []
    for when in sorted(slots,key=lambda value:(not value,value)):
        for index,(actor,(roles,notes)) in enumerate(slots[when].items()):
            rows.append([schedule_time(when) if index==0 else '', '、'.join(roles), actor,'；'.join(notes)])
    return rows


def suggestions(answer, source, existing):
    if not isinstance(answer,dict) or not isinstance(answer.get('drafts'),list):
        raise ValueError('Luna 未返回可用的选角方案')
    people = set(source['actors'])
    result, seen = [], set()
    for item in answer['drafts'][:60]:
        if not isinstance(item,dict):
            continue
        role,actor = item.get('role'),item.get('actor')
        cues = item.get('cues')
        if (not isinstance(role,str) or not isinstance(actor,str) or not isinstance(cues,list)
            or not cues or any(not isinstance(cue,str) or cue not in source['cues'] for cue in cues)
            or not all(source['cues'][cue]['role']==role for cue in cues)):
            continue
        if actor not in people and not any(actor and actor in source['cues'][cue].get('note','') for cue in cues):
            continue
        identity = (role,actor,tuple(sorted(set(cues))))
        related = [r for r in existing.values() if r['role']==role and
                   (not r['cues'] or set(r['cues']) & set(cues))]
        if identity in seen or any(row['actor']==actor for row in related):
            continue
        seen.add(identity)
        result.append({'role':role,'actor':actor,'cues':list(identity[2]),
                      'reason':text(str(item.get('reason',''))[:LONGEST_TEXT].replace('\n',' ')),
                      'conflict':any(row['casting']=='已确认' for row in related)})
    return result


def merge(state, changes, cue_catalog, adopted):
    if not isinstance(changes,list) or len(changes)>500:
        raise ValueError('每次最多合并 500 条选角记录')
    updated = deepcopy(state)
    conflicts = []
    seen = set()
    for edit in changes:
        if not isinstance(edit,dict) or set(edit)!= {'id','base','value'}:
            raise ValueError('工作表缺少合并数据')
        key = row_id(edit['id'])
        if key in seen:
            raise ValueError('同一选角记录出现多次')
        seen.add(key)
        current = updated['rows'].get(key)
        if current==edit['value']:
            continue
        if edit['base'] is not None and not isinstance(edit['base'],dict):
            raise ValueError('工作表的原记录格式无效')
        if current!=edit['base']:
            conflicts.append(dict(id=key,server=current,workbook=edit['value']))
            continue
        values = assignment(edit['value'],cue_catalog,adopted,current)
        if values!=current:
            updated['rows'][key] = values
    if len(updated['rows'])>500:
        raise ValueError('该任务最多保留 500 条选角记录')
    if updated['rows']!=state['rows']:
        updated['revision'] += 1
    return updated, conflicts


def protect_text(sheet):
    for row in sheet.iter_rows():
        for cell in row:
            if isinstance(cell.value,str):
                cell.data_type='s'
                cell.alignment=Alignment(vertical='top',wrap_text=True)


def exchange(cues):
    return ','.join(cues)


def sheet_values(key, value):
    return [key,*(exchange(value[k]) if k=='cues' else value[k] for k in FIELDS),value.get('schedule_note','')]


def workbook(state, task_id, cue_catalog):
    book = Workbook()
    sheet = book.active
    sheet.title = '选角与排期'
    sheet.append((*HEADERS,'排期备注'))
    for key, values in state['rows'].items():
        sheet.append(sheet_values(key,values))
    sheet.freeze_panes='B2'
    sheet.auto_filter.ref=sheet.dimensions
    for column in ('A','F'):
        sheet.column_dimensions[column].hidden = True
    for cell in list(sheet[1]):
        cell.font=Font(bold=True,color='FFFFFF')
        cell.fill=PatternFill('solid',fgColor='285A4F')
        if cell.column_letter not in ('A','F'):
            sheet.column_dimensions[cell.column_letter].width=19
    source = book.create_sheet('台词索引')
    source.append(('台词 ID','角色','场次','台词'))
    for key, cue in cue_catalog.items():
        source.append((key,cue['role'],cue['scene'],cue['text']))
    source.column_dimensions['A'].width=36
    source.column_dimensions['D'].width=72
    source.freeze_panes='B2'
    hidden = book.create_sheet('合并依据')
    hidden.sheet_state='hidden'
    hidden.append([task_id,state['revision']])
    for key, values in state['rows'].items():
        hidden.append(sheet_values(key,values))
    for tab in book:
        protect_text(tab)
        tab.sheet_properties.pageSetUpPr.fitToPage=True
        tab.page_setup.orientation='landscape'
        tab.page_setup.fitToWidth,tab.page_setup.fitToHeight=1,0
        tab.print_title_rows='1:1'
    result = BytesIO()
    book.save(result)
    return result.getvalue()


def sheet_assignment(cells):
    values = dict(zip(FIELDS,cells[1:10]))
    for key in ('role','actor','credit','scene','planned'):
        values[key] = '' if values[key] is None else str(values[key])
    values['cues'] = sorted(filter(None, map(str.strip,str(values['cues'] or '').split(','))))
    values['casting'] = values['casting'] or CAST_STATES[0]
    values['recording'] = values['recording'] or RUN_STATES[0]
    if len(cells)>10 and cells[10]:values['schedule_note'] = str(cells[10])
    return values


def director_rows(name, data):
    from document_input import read_document
    if len(data)>8_000_000:
        raise ValueError('工作表超过 8 MB')
    if name.lower().endswith('.xlsx'):
        from zipfile import is_zipfile
        if not is_zipfile(BytesIO(data)):
            raise ValueError('无法读取 XLSX 文件，请检查工作表格式')
        with ZipFile(BytesIO(data)) as archive:
            if sum(item.file_size for item in archive.infolist())>24_000_000:
                raise ValueError('工作表展开后过大')
            book = load_workbook(BytesIO(data),read_only=True,keep_links=False)
            try:
                if '合并依据' in book.sheetnames:
                    return None
            finally:
                book.close()
    columns = None
    rows = []
    for line in read_document(name,data,preserve_table=True):
        cells = [cell.strip() for cell in (line.strip().strip('|').split('|') if line.strip().startswith('|') else line.split('\t'))]
        labels = [''.join(cell.split()) for cell in cells]
        if any(label in ('演员','演员姓名') for label in labels) and any(label in ('角色','角色名') for label in labels):
            columns = {field: next((i for i,label in enumerate(labels) if label in aliases),None) for field,aliases in
                       [('planned',('时间','录音时间','计划时间')),('role',('角色','角色名')),('actor',('演员','演员姓名')),('schedule_note',('备注','排期备注'))]}
            continue
        if columns is None or not any(cells):
            continue
        row = {field:cells[i] if i is not None and i<len(cells) else '' for field,i in columns.items()}
        if not row['actor'] and rows:
            for field,value in row.items():
                rows[-1][field] += value
        else:
            rows.append(row)
    if not rows or len(rows)>500:
        raise ValueError('请选择含角色、演员两栏，且不超过 500 行的导演排期表')
    return rows


def changes_from_workbook(data, task, make_id):
    if len(data)>8_000_000:
        raise ValueError('工作表超过 8 MB')
    try:
        with ZipFile(BytesIO(data)) as archive:
            if sum(item.file_size for item in archive.infolist())>24_000_000 or len(archive.infolist())>80:
                raise ValueError('工作表展开后过大')
        book = load_workbook(BytesIO(data),read_only=True,keep_links=False)
    except (BadZipFile,KeyError,OSError) as exc:
        raise ValueError('请选择此任务导出的 XLSX 工作表') from exc
    try:
        if not {'选角与排期','合并依据'}<=set(book.sheetnames):
            raise ValueError('工作表缺少任务及合并依据')
        base = book['合并依据'].iter_rows(values_only=True,max_col=11,max_row=502)
        if next(base,(None,))[0]!=task:
            raise ValueError('这份工作表属于另一中央任务')
        prior = {row_id(row[0]):sheet_assignment(row) for row in base if row[0]}
        edit = book['选角与排期'].iter_rows(values_only=True,max_col=11,max_row=502)
        if next(edit,()) not in ((*HEADERS,None),(*HEADERS,'排期备注')):
            raise ValueError('工作表栏目已变更')
        rows = []
        for row in edit:
            if not any(value is not None for value in row):
                continue
            values = sheet_assignment(row)
            key = row_id(row[0]) if row[0] else make_id(values)
            before = prior.get(key)
            if before!=values:
                rows.append(dict(id=key,base=before,value=values))
        return rows
    finally:
        book.close()
