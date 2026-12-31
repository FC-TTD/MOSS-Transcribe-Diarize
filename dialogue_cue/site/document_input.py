"""Read common screenplay, lyric, office and subtitle documents locally."""
import scr_features
import csv
import io
import re
import subprocess
import tempfile
from html.parser import HTMLParser
from pathlib import Path
from zipfile import ZipFile
from xml.etree import ElementTree as ET
from striprtf.striprtf import rtf_to_text


class VisibleText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style', 'head'):
            self.skip += 1
        elif tag in ('br', 'p', 'div', 'tr', 'li', 'section','h1','h2','h3'):
            self.parts.append('\n')
        elif tag == 'td':
            self.parts.append('\t')

    def handle_endtag(self, tag):
        if tag in ('script', 'style', 'head'):
            self.skip = max(0, self.skip - 1)
        elif tag in ('p', 'div', 'tr', 'li'):
            self.parts.append('\n')

    def handle_data(self, text):
        if not self.skip:
            self.parts.append(text)


def html_lines(text):
    parser=VisibleText()
    parser.feed(text)
    return ''.join(parser.parts).splitlines()


def decode(data):
    if data.startswith((b'\xff\xfe', b'\xfe\xff')):
        return data.decode('utf-16')
    for encoding in ('utf-8-sig', 'gb18030', 'big5'):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ValueError('无法识别文档编码，请另存为 UTF-8')


def office_lines(ext, data, flat_word=False, preserve_table=False):
    with ZipFile(io.BytesIO(data)) as z:
        if sum(i.file_size for i in z.infolist()) > 96_000_000 or len(z.infolist()) > 6000:
            raise ValueError('解压后的文档过大')
        def xml(path):
            blob=z.read(path)
            if b'<!DOCTYPE' in blob.upper():
                raise ValueError('不支持带有 DTD 的文档')
            return ET.fromstring(blob)
        if ext in ('odt','odp','ods'):
            return [''.join(p.itertext()) for p in xml('content.xml').iter() if p.tag.rsplit('}',1)[-1] in ('p','h')]
        if ext=='xlsx':
            strings=[''.join(t.text or '' for t in s.findall('.//{*}t')) for s in xml('xl/sharedStrings.xml')] if 'xl/sharedStrings.xml' in z.namelist() else []
            rows=[]
            for sheet in sorted((p for p in z.namelist() if re.fullmatch(r'xl/worksheets/sheet\d+\.xml',p)),key=lambda s:int(re.search(r'(\d+)\.xml',s)[1])):
                for r in xml(sheet).findall('.//{*}row'):
                    values=[]
                    for c in r.findall('{*}c'):
                        value=c.findtext('{*}v','')
                        if c.get('t')=='s': value=strings[int(value)]
                        elif c.get('t')=='inlineStr': value=''.join(t.text or '' for t in c.findall('.//{*}t'))
                        if preserve_table:
                            address=re.match('[A-Z]+', c.get('r',''))
                            column=0
                            for char in address[0] if address else '':
                                column=column*26+ord(char)-ord('A')+1
                            if column:
                                values.extend(['']*max(0,column-1-len(values)))
                        values.append(value)
                    rows.append('\t'.join(values))
            return rows
        if ext=='docx' and not flat_word:
            body=xml('word/document.xml').find('{*}body')
            def paragraph(p):
                return ''.join((n.text or '') if n.tag.endswith('}t') else '\t' if n.tag.endswith('}tab') else '\n'
                               for n in p.iter() if n.tag.rsplit('}',1)[-1] in ('t','tab','br','cr'))
            output=[]
            for block in body:
                if block.tag.endswith('}tbl'):
                    separator = '\n' if preserve_table else ' '
                    structured = preserve_table and scr_features.enhanced_tables()
                    rows=[]
                    for row in block.findall('{*}tr'):
                        cells=[]
                        for cell in row.findall('{*}tc'):
                            value=separator.join(paragraph(p) for p in cell.findall('.//{*}p'))
                            # Word tabs inside one cell are not column separators.
                            cells.append(value.replace('\t','    ') if structured else value)
                            span=cell.find('{*}tcPr/{*}gridSpan')
                            if structured and span is not None:
                                width=int(next((v for k,v in span.attrib.items() if k.endswith('}val')), '1'))
                                cells.extend(['']*(min(width,64)-1))
                        rows.append('\t'.join(cells))
                    output.extend(rows if preserve_table else table_dialogue(rows))
                else:
                    output.extend(paragraph(p) for p in block.iter() if p.tag.endswith('}p'))
            return output
        if ext=='docx':
            files=['word/document.xml']
        else:
            files=sorted((p for p in z.namelist() if re.fullmatch(r'ppt/slides/slide\d+\.xml',p)),key=lambda s:int(re.search(r'(\d+)\.xml',s)[1]))
        return [''.join(n.text or '' if n.tag.endswith('}t') else '\t' if n.tag.endswith('}tab') else '\n'
                        for n in p.iter() if n.tag.rsplit('}',1)[-1] in ('t','tab','br','cr'))
                for path in files for p in xml(path).findall('.//{*}p')]


def converted(ext,data):
    def command(args, timeout=60):
        result=subprocess.run(args,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=timeout,check=True)
        if len(result.stdout)>12_000_000:
            raise ValueError('转换后的文档过大')
        return result.stdout
    with tempfile.TemporaryDirectory() as tmp:
        path=Path(tmp)/('document.'+ext)
        path.write_bytes(data)
        if ext=='pdf':
            info=command(['pdfinfo',str(path)]).decode(errors='replace')
            pages=int(re.search(r'^Pages:\s*(\d+)',info,re.M)[1])
            if pages>500:raise ValueError('PDF 超过 500 页，请分卷导入')
            raw=command(['pdftotext','-layout',str(path),'-']).decode().split('\f')
            lines=[]
            for i in range(pages):
                page=raw[i] if i<len(raw) else ''
                if not page.strip():
                    root=str(Path(tmp)/'page')
                    command(['pdftoppm','-f',str(i+1),'-l',str(i+1),'-singlefile','-scale-to','2000','-png',str(path),root])
                    page=command(['tesseract',root+'.png','stdout','-l','chi_sim+chi_tra+eng']).decode()
                lines.extend(page.splitlines())
            return lines
        if ext in ('png','jpg','jpeg','tif','tiff','webp'):
            return command(['tesseract',str(path),'stdout','-l','chi_sim+chi_tra+eng']).decode().splitlines()
        args={'doc':['antiword','-m','UTF-8.txt','-w','0'],'xls':['xls2csv','-d','utf-8'],'ppt':['catppt','-d','utf-8']}[ext]
        text=command([*args,str(path)]).decode('utf-8',errors='replace')
        return ['\t'.join(row) for row in csv.reader(io.StringIO(text))] if ext=='xls' else text.splitlines()


def table_dialogue(lines):
    header=None
    output=[]
    for raw in lines:
        cells=[s.strip() for s in raw.split('\t')]
        body_col=next((i for i,v in enumerate(cells) if v in ('台词','原台词','台词原文','对白','歌词','正文','文本','字幕文本')),None)
        if len(cells)>1 and body_col is not None:
            role_col=next((i for i,v in enumerate(cells) if v in ('人物','角色','角色名','说话人')),None)
            header=(body_col,role_col)
            continue
        if header and header[0]<len(cells):
            text=cells[header[0]]
            role=cells[header[1]] if header[1] is not None and header[1]<len(cells) else ''
            if text:output.append(role+'：'+text if role else text)
        else:
            output.append(raw)
    return output


def read_document(name,data,flat_word=False,preserve_table=False):
    if len(data)>32_000_000: raise ValueError('文档超过 32 MB，请分卷导入')
    ext=Path(name).suffix.lower().lstrip('.')
    if ext=='doc' and data.lstrip().startswith(b'{\\rtf'):ext='rtf'
    if ext=='doc' and re.search(br'<(?:html|body)\b',data[:1500],re.I):ext='html'
    if ext in ('docx','pptx','xlsx','odt','ods','odp'):
        lines=office_lines(ext,data,flat_word,preserve_table)
    elif ext=='rtf':
        # Cocoa RTF uses escaped physical newlines for paragraph breaks.
        rtf=re.sub(r'\\\r?\n',lambda _:r'\par ',data.decode('latin1'))
        lines=rtf_to_text(rtf).splitlines()
    elif ext in ('doc','pdf','xls','ppt','png','jpg','jpeg','tif','tiff','webp'):
        lines=converted(ext,data)
    elif ext in ('txt','md','markdown','fountain','srt','vtt','lrc','html','htm','csv','tsv','ass','ssa'):
        text=decode(data)
        lines=text.splitlines()
        if ext in ('html','htm'): lines=html_lines(text)
        elif ext in ('csv','tsv'): lines=['\t'.join(r) for r in csv.reader(io.StringIO(text),delimiter=',' if ext=='csv' else '\t')]
        elif ext in ('srt','vtt') and not preserve_table:
            lines=[]
            for block in re.split(r'\n\s*\n',text.replace('\r\n','\n')):
                parts=block.splitlines()
                idx=next((i for i,v in enumerate(parts) if '-->' in v),None)
                if idx is not None: lines.extend(html_lines('\n'.join(parts[idx+1:])))
        elif ext=='lrc':
            lines=[re.sub(r'^\s*(?:\[\d+:\d+(?:[.:]\d+)?\])+','',s) for s in lines if not re.match(r'^\s*\[[a-z]+:',s,re.I)]
        elif ext in ('ass','ssa'):
            lines=[re.sub(r'\{[^}]*\}','',s.split(',',9)[-1]).replace(r'\N','\n') for s in lines if s.lower().lstrip().startswith('dialogue:')]
        elif ext in ('md','markdown'):
            lines=[re.sub(r'^\s*(?:#{1,6}\s+|[-*+]\s+|>\s*)','',s) for s in lines]
    else: raise ValueError('不支持该扩展名，请选择文本、办公文档、字幕、PDF 或扫描图片')
    if not preserve_table and ext in ('csv','tsv','xls','xlsx','html','htm'):lines=table_dialogue(lines)
    keep_rows = preserve_table and ext in ('csv','tsv','xlsx','xls','docx')
    cleaned = []
    for item in lines:
        if keep_rows and '\t' in item:
            if item.strip():cleaned.append(item)
        else:
            cleaned.extend(line.strip(' ' if preserve_table else None) for line in item.splitlines() if line.strip())
    lines = cleaned
    if not lines or sum(map(len,lines))>500000 or max(map(len,lines))>12000:
        raise ValueError('未提取到可用文字，或超过 50 万字／单行 12000 字，请检查文档')
    return lines
