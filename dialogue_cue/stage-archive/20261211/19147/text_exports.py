from io import BytesIO
from fractions import Fraction
from math import ceil
from unicodedata import east_asian_width
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.enum.section import WD_ORIENT
from openpyxl.styles import Border, Side, PatternFill
from openpyxl.utils import get_column_letter
import script_sheet
from docx import Document
from docx.shared import Pt, Cm
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font
from matching import frame


FORMATS = {
    'docx':'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    'xlsx':'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    'txt':'text/plain',
    'srt':'application/x-subrip',
}


def legacy_columns(layout,kind):
    names=('时间码（IN / OUT）','角色名','台词内容','备注')
    default=[['time'],['role'],['text'],['note']]
    if layout is None:layout=default
    if isinstance(layout,list) and len(layout)==3:layout=[*layout,[]]
    allowed=({'time'},{'role','section','note'},{'role','section','note','text'},{'note'})
    if (not isinstance(layout,list) or len(layout)!=4 or not any(layout)
        or not all(isinstance(fs,list) and all(isinstance(f,str) and f in valid for f in fs)
                   and len(fs)==len(set(fs)) for fs,valid in zip(layout,allowed))):
        raise ValueError('请选择有效的导出列和内容')
    if kind=='srt' and not layout[2]:raise ValueError('SRT 需要在第三列选择字幕内容')
    return list(zip(names,layout))


FIELD_NAMES = {'time':'时间码（IN / OUT）','role':'角色名','text':'台词内容','note':'上屏提示',
               'work_note':'工作备注','history':'编辑记录','section':'段落标签'}


def columns(layout, kind):
    if layout is None:
        layout = [['time'], ['role'], ['text','note'], []]
    if isinstance(layout,list) and len(layout)==3:
        layout = [*layout, []]
    if (not isinstance(layout,list) or len(layout)!=4 or not any(layout)
        or any(not isinstance(fields,list) or any(not isinstance(k,str) or k not in FIELD_NAMES for k in fields)
               or len(set(fields))!=len(fields) for fields in layout)):
        raise ValueError('请选择有效的导出列和内容')
    if kind=='srt' and not any(k in ('text','note') for k in layout[2]):
        raise ValueError('SRT 请选择台词内容或上屏提示')
    return [('台词内容' if fields==['text','note'] else ' / '.join(FIELD_NAMES[k] for k in fields), fields) for fields in layout]


def content(kind, table, cues, data, annotations=None, submitted=False, styled_cells=None):
    if kind=='txt':
        return ('\r\n'.join('\t'.join(row) for row in table)+'\r\n').encode('utf-8-sig')
    if kind=='srt':
        rate=Fraction(data['rate'])
        drop=';' in data['origin']
        offset=frame(data['origin'],rate,drop)
        def stamp(tc):
            millis=round((frame(tc,rate,drop)-offset)*1000/rate)
            s,ms=divmod(millis,1000)
            m,s=divmod(s,60)
            h,m=divmod(m,60)
            return f'{h:02}:{m:02}:{s:02},{ms:03}'
        # SRT readers vary in how they display simultaneous entries. Emit a single
        # multiline entry for the shared portion, keeping each cue's exact edges.
        events={}
        for i,cue in enumerate(cues):
            events.setdefault(cue['in'],[]).append((i,True))
            events.setdefault(cue['out'],[]).append((i,False))
        active=set()
        blocks=[]
        previous=None
        for tc in sorted(events):
            if active and previous is not None:
                content='\r\n'.join(cues[i]['text'].replace('\n','\r\n') for i in sorted(active,key=lambda i:cues[i].get('display_order',i)))
                blocks.append(f'{len(blocks)+1}\r\n{stamp(previous)} --> {stamp(tc)}\r\n'+content)
            for i,enter in events[tc]:
                if enter:active.add(i)
                else:active.discard(i)
            previous=tc
        return ('\r\n\r\n'.join(blocks)+'\r\n').encode('utf-8-sig')
    return office_file(kind, table, data, annotations or [], submitted, styled_cells or {})


def office_file(kind, table, data, annotations, submitted, styled_cells):
    buf = BytesIO()
    title = data.get('paper_subtitle', script_sheet.title(data))
    meta = data.get('edition_label') or script_sheet.metadata(data, submitted)
    landscape = data.get('landscape',False)
    weights = data.get('column_weights') or [script_sheet.WEIGHTS.get(h,23) for h in table[0]]
    widths = [(27.3 if landscape else 18.6) * w / sum(weights) for w in weights]
    section_rows = data.get('section_rows',())
    if kind == 'docx':
        doc = Document()
        section = doc.sections[0]
        if landscape:section.orientation = WD_ORIENT.LANDSCAPE
        section.page_width, section.page_height = (Cm(29.7), Cm(21)) if landscape else (Cm(21), Cm(29.7))
        section.left_margin = section.right_margin = Cm(1.2)
        section.top_margin, section.bottom_margin = Cm(1.3), Cm(1.5)
        normal = doc.styles['Normal']
        normal.font.name = 'Arial'
        normal.element.get_or_add_rPr().rFonts.set(qn('w:eastAsia'), '宋体')
        normal.font.size = Pt(10)
        normal.paragraph_format.space_after = Pt(1)
        normal.paragraph_format.line_spacing = 1.1
        formal=data.get('formal_paper') or 'brief' in data
        if formal:
            normal.font.size=Pt(11)
            normal.paragraph_format.space_after=Pt(3)
            normal.paragraph_format.line_spacing=1.25
        label=doc.add_paragraph(data.get('document_label','配音台词本'))
        if formal:
            label.runs[0].bold=True
            label.runs[0].font.size=Pt(18)
            label.paragraph_format.space_after=Pt(5)
        heading = doc.add_paragraph().add_run(title)
        heading.bold, heading.font.size = True, Pt(16)
        edition=doc.add_paragraph(meta)
        edition.paragraph_format.space_after=Pt(8)
        grid = doc.add_table(rows=0, cols=len(widths))
        grid.style, grid.autofit = 'Table Grid', False
        for col, width in zip(grid.columns, widths):
            col.width = Cm(width)
        for i, values in enumerate(table):
            row = grid.add_row()
            props = row._tr.get_or_add_trPr()
            props.append(OxmlElement('w:cantSplit'))
            if not i:props.append(OxmlElement('w:tblHeader'))
            if i in section_rows:
                paragraph = row.cells[0].merge(row.cells[-1]).paragraphs[0]
                paragraph.paragraph_format.keep_with_next = True
                paragraph.add_run(values[0]).bold = True
                continue
            for j, (cell, value, width) in enumerate(zip(row.cells, values, widths)):
                cell.width = Cm(width)
                if formal and not i:
                    shading=OxmlElement('w:shd')
                    shading.set(qn('w:fill'),'EEF2F0')
                    cell._tc.get_or_add_tcPr().append(shading)
                if i and table[0][j] in (script_sheet.HEADERS[0], script_sheet.REC_SCRIPT[0]):
                    value = stacked_time(value)
                runs=styled_cells.get((i,j))
                if runs:
                    for text,italic in runs:
                        cell.paragraphs[0].add_run(text).italic=italic
                    continue
                run = cell.paragraphs[0].add_run(value)
                run.bold = not i
                if i and j==0 and table[0][j] in (script_sheet.HEADERS[0], script_sheet.REC_SCRIPT[0]):
                    run.font.name, run.font.size = 'Consolas', Pt(9)
                if i and table[0][j]=='备注' and annotations:
                    for item in annotations[i-1]:
                        paragraph = cell.add_paragraph() if value or len(cell.paragraphs)>1 else cell.paragraphs[0]
                        for word, changed in script_sheet.runs(item):
                            span = paragraph.add_run(word)
                            span.underline = changed
                            span.font.color.rgb = RGBColor.from_string('151515')
                        value = item['text']
        for start,count in data.get('time_spans',{}).items():
            grid.cell(start,0).merge(grid.cell(start+count-1,0))
        if data.get('brief'):
            brief=doc.add_paragraph()
            brief.paragraph_format.space_before=Pt(10)
            brief.add_run('角色说明').bold=True
            doc.add_paragraph(data['brief'])
        signoff = data.get('signoff',script_sheet.SIGNOFF)
        if signoff:
            sign = doc.add_paragraph(signoff)
            sign.paragraph_format.space_before=Pt(14)
            sign.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        footer = section.footer.paragraphs[0]
        footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
        page = OxmlElement('w:fldSimple')
        page.set(qn('w:instr'), 'PAGE')
        footer._p.append(page)
        doc.save(buf)
    elif kind == 'xlsx':
        wb = Workbook()
        sheet = wb.active
        sheet.title = data.get('sheet_label','台词本')
        # Keep the importable header, time ranges and plain note values on sheet one.
        label = data.get('document_label','配音台词本')
        signoff = data.get('signoff',script_sheet.SIGNOFF)
        write_sheet(sheet, table, widths, title, meta, label=label, signoff=signoff, landscape=landscape)
        printable = wb.create_sheet(data.get('sheet_print_label','打印台本'))
        copy = [table[0]]
        for i, values in enumerate(table[1:]):
            row = list(values)
            if script_sheet.HEADERS[0] in table[0]:
                col = table[0].index(script_sheet.HEADERS[0])
                row[col] = stacked_time(row[col])
            if '备注' in table[0] and annotations:
                col = table[0].index('备注')
                row[col] = '\n'.join(filter(None,[row[col],*(n['text'] for n in annotations[i])]))
            copy.append(row)
        write_sheet(printable, copy, widths, title, meta, paper=True, label=label, signoff=signoff, landscape=landscape)
        for start,count in data.get('time_spans',{}).items():
            printable.merge_cells(start_row=start+3,start_column=1,end_row=start+count+2,end_column=1)
            for index in range(start+1,start+count):
                cell=sheet.cell(index+1,1)
                cell.value=table[start][0];cell.data_type='s'
        for i in section_rows:
            printable.merge_cells(start_row=i+3,start_column=1,end_row=i+3,end_column=len(widths))
            printable.cell(i+3,1).font=Font(name='宋体',size=10,bold=True,color='151515')
        if styled_cells:
            from openpyxl.cell.rich_text import CellRichText, TextBlock
            from openpyxl.cell.text import InlineFont
            for (i,j),runs in styled_cells.items():
                value=CellRichText([TextBlock(InlineFont(i=True),text) if italic else text for text,italic in runs])
                sheet.cell(i+1,j+1).value=value
                printable.cell(i+3,j+1).value=value
        if annotations and '备注' in table[0]:
            from openpyxl.cell.rich_text import CellRichText, TextBlock
            from openpyxl.cell.text import InlineFont
            column = table[0].index('备注')
            for i, items in enumerate(annotations):
                if not any(item['marks'] for item in items):continue
                rich = CellRichText()
                if table[i+1][column]:rich.append(table[i+1][column])
                for item in items:
                    if rich:rich.append('\n')
                    for part, marked in script_sheet.runs(item):
                        if part:rich.append(TextBlock(InlineFont(u='single',color='151515'),part) if marked else part)
                printable.cell(i+4,column+1).value = rich
        wb.save(buf)
    else:
        raise ValueError('未知导出格式')
    return buf.getvalue()


def stacked_time(value):
    start, separator, end = value.partition(' – ')
    return start+'\n'+end if separator else value


def write_sheet(sheet, table, widths, title, meta, paper=False, *, label='配音台词本', signoff=script_sheet.SIGNOFF, landscape=False):
    edge = Side(style='thin',color='A8A8A8')
    border = Border(left=edge,right=edge,top=edge,bottom=edge)
    chars = [max(8, w*5.7) for w in widths]
    for j,width in enumerate(chars,1):
        sheet.column_dimensions[get_column_letter(j)].width = width
    if paper:
        for i,value in enumerate([title+' · '+label,meta],1):
            sheet.merge_cells(start_row=i,start_column=1,end_row=i,end_column=len(widths))
            cell=sheet.cell(i,1,value);cell.data_type='s'
            cell.font=Font(name='宋体',size=14 if i==1 else 10,bold=i==1,color='151515')
            cell.alignment=Alignment(vertical='center',wrap_text=True)
            sheet.row_dimensions[i].height=36 if i==1 else 19
    header_row = 3 if paper else 1
    for i, values in enumerate(table,header_row):
        sheet.append(values)
        lines = 1
        for cell,width in zip(sheet[i],chars):
            cell.data_type = 's'
            cell.font = Font(name='宋体',size=10,bold=i==header_row,color='151515')
            cell.border = border
            cell.alignment = Alignment(wrap_text=True,vertical='top')
            if i==header_row:cell.fill = PatternFill('solid',fgColor='EEEEEE')
            if cell.value:
                lines = max(lines,sum(max(1,ceil(sum(2 if east_asian_width(c) in 'FWA' else 1
                                                     for c in part)/max(1,width-2))) for part in cell.value.split('\n')))
        sheet.row_dimensions[i].height = min(409,max(18,lines*14+3))
    sheet.freeze_panes = 'A'+str(header_row+1)
    if paper and signoff:
        last=sheet.max_row+1
        sheet.merge_cells(start_row=last,start_column=1,end_row=last,end_column=len(widths))
        sign=sheet.cell(last,1,signoff)
        sign.font=Font(name='宋体',size=10)
        sign.alignment=Alignment(horizontal='right',vertical='center')
        sheet.row_dimensions[last].height=25
    if not paper:sheet.auto_filter.ref = sheet.dimensions
    sheet.print_title_rows = f'{header_row}:{header_row}'
    sheet.print_area = sheet.dimensions
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.page_setup.paperSize = sheet.PAPERSIZE_A4
    sheet.page_setup.orientation = 'landscape' if landscape else 'portrait'
    sheet.page_setup.fitToWidth, sheet.page_setup.fitToHeight = 1, 0
    sheet.page_margins.left = sheet.page_margins.right = .43
    sheet.page_margins.top, sheet.page_margins.bottom = .85, .65
    if not paper:
        sheet.oddHeader.center.text = (title+' · '+label+' · '+meta).replace('&','&&')[:240]
        sheet.oddFooter.left.text = (signoff.replace('&','&&') if label!='配音台词本' or signoff!=script_sheet.SIGNOFF
                                     else '编制 ________    审校 ________    日期 ________')
    sheet.oddFooter.right.text = '&P / &N'


def caption_file(kind,film,title,subtitle,blocks,*,signoff=script_sheet.SIGNOFF):
    buf=BytesIO()
    if kind=='docx':
        doc=Document()
        for text,size in ((film,17),(title,21),(subtitle,11)):
            para=doc.add_paragraph()
            para.alignment=WD_ALIGN_PARAGRAPH.CENTER
            run=para.add_run(text)
            run.bold=size>11
            run.font.size=Pt(size)
        for heading,block in blocks:
            para=doc.add_paragraph()
            para.paragraph_format.space_after=Pt(4 if heading else 0)
            para.paragraph_format.keep_with_next=True
            if heading:
                para.paragraph_format.left_indent=Cm(5)
                run=para.add_run(heading)
                run.bold=True
                run.font.size=Pt(12)
            table=doc.add_table(rows=0,cols=2)
            table.autofit=False
            table.columns[0].width=Cm(5)
            table.columns[1].width=Cm(10)
            for label,names in block:
                left,right=table.add_row().cells
                left.width=Cm(5)
                right.width=Cm(10)
                left.text=label
                left.paragraphs[0].alignment=WD_ALIGN_PARAGRAPH.RIGHT
                right.text=names
        doc.add_paragraph(signoff)
        doc.save(buf)
    else:
        book=Workbook()
        sheet=book.active
        sheet.title='配音字幕表'
        sheet.sheet_view.showGridLines=False
        sheet.column_dimensions['A'].width=22
        sheet.column_dimensions['B'].width=58
        for i,text in enumerate((film,title,subtitle),1):
            sheet.merge_cells(start_row=i,start_column=1,end_row=i,end_column=2)
            cell=sheet.cell(i,1,text)
            cell.data_type='s'
            cell.alignment=Alignment(horizontal='center')
            cell.font=Font(size=(16,20,11)[i-1],bold=i<3)
            sheet.row_dimensions[i].height=30
        for heading,block in blocks:
            sheet.append([''])
            if heading:
                sheet.append(['',heading])
                sheet.cell(sheet.max_row,2).font=Font(size=12,bold=True)
            for label,names in block:
                sheet.append([label,names])
                sheet.cell(sheet.max_row,1).alignment=Alignment(horizontal='right',vertical='top')
                sheet.cell(sheet.max_row,2).alignment=Alignment(wrap_text=True)
        sheet.append(['',signoff])
        book.save(buf)
    return buf.getvalue()
