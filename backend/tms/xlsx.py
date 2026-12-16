from tms.presentation import msg
"""Small streaming OOXML writer. No formulas, macros or third-party runtime needed."""
import math
import re
from datetime import datetime, timezone
from xml.sax.saxutils import escape, quoteattr
from zipfile import ZipFile, ZIP_DEFLATED
from dataclasses import dataclass

NS = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
REL = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
BAD_XML = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]')
STATUS_STYLE = {msg('server.f835ce7192b6'): 4, msg('server.996aa8ede33e'): 5, msg('server.bf22dfeeba8b'): 5, msg('server.78157ae0c597'): 6, msg('server.620f30e76aac'): 7}


@dataclass(frozen=True)
class Link:
    label: str
    url: str
    def __str__(self): return self.label


def column(index):
    result = ''
    while index:
        index, remainder = divmod(index - 1, 26)
        result = chr(65 + remainder) + result
    return result


def cell(ref, value, header=False):
    style = 1 if header else 0
    if isinstance(value, datetime):
        value = value.astimezone(timezone.utc).replace(tzinfo=None)
        value = (value - datetime(1899, 12, 30)).total_seconds() / 86400
        style = 2
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
        return f'<c r="{ref}" s="{style}"><v>{value}</v></c>'
    text = BAD_XML.sub('', str(value if value is not None else ''))
    if len(text.encode('utf-16-le')) // 2 > 32767:
        raise ValueError(msg('server.35be3ec3e53d'))
    if not header:
        style = STATUS_STYLE.get(text, 0)
    # Explicit inline strings prevent formula injection, including =, +, -, @.
    return f'<c r="{ref}" s="{style}" t="inlineStr"><is><t xml:space="preserve">{escape(text)}</t></is></c>'


class Workbook:
    def __init__(self, path, row_limit=1048576):
        self.archive = ZipFile(path, 'w', ZIP_DEFLATED, compresslevel=6)
        self.sheets = []
        self.row_limit = row_limit

    def sheet(self, name, headers, rows, widths=None):
        """Split large datasets into numbered worksheets, never drop rows."""
        iterator = iter(rows)
        sentinel = object()
        pending = next(iterator, sentinel)
        part = 0
        while True:
            part += 1
            title = name if part == 1 else f'{name[:24]} {part}'
            self.sheets.append(title)
            links=[]
            with self.archive.open(f'xl/worksheets/sheet{len(self.sheets)}.xml', 'w', force_zip64=True) as stream:
                def write(value): stream.write(value.encode('utf-8'))
                write(f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><worksheet xmlns="{NS}" xmlns:r="{REL}"><sheetViews><sheetView workbookViewId="0" showGridLines="0"><pane xSplit="1" ySplit="1" topLeftCell="B2" activePane="bottomRight" state="frozen"/></sheetView></sheetViews><sheetFormatPr defaultRowHeight="30"/><cols>')
                for i in range(len(headers)):
                    width = widths[i] if widths and i < len(widths) else 24
                    write(f'<col min="{i+1}" max="{i+1}" width="{width}" customWidth="1"/>')
                write('</cols><sheetData>')
                write('<row r="1" ht="34" customHeight="1">' + ''.join(cell(f'{column(i+1)}1', h, True) for i, h in enumerate(headers)) + '</row>')
                number = 1
                while pending is not sentinel and number < self.row_limit:
                    number += 1
                    if len(pending) != len(headers): raise ValueError(msg('server.d46ab159e328'))
                    for i,v in enumerate(pending):
                        if isinstance(v,Link):
                            if not v.url.startswith(('http://','https://')):raise ValueError(msg('server.ec079967be82'))
                            links.append((f'{column(i+1)}{number}',v.url))
                    lines=max(sum(max(1,math.ceil(len(line)/max(8,(widths[i] if widths and i<len(widths) else 24)*.85))) for line in str(v or '').split('\n')) for i,v in enumerate(pending))
                    height=min(409,max(30,lines*15+6))
                    write(f'<row r="{number}" ht="{height}" customHeight="1">' + ''.join(cell(f'{column(i+1)}{number}', v) for i, v in enumerate(pending)) + '</row>')
                    pending = next(iterator, sentinel)
                write(f'</sheetData><autoFilter ref="A1:{column(len(headers))}{number}"/>')
                if links:write('<hyperlinks>'+''.join(f'<hyperlink ref="{ref}" r:id="rId{i}"/>' for i,(ref,url) in enumerate(links,1))+'</hyperlinks>')
                write('<pageMargins left="0.3" right="0.3" top="0.5" bottom="0.5" header="0.2" footer="0.2"/></worksheet>')
            if links:
                relationships=''.join(f'<Relationship Id="rId{i}" Type="{REL}/hyperlink" Target={quoteattr(url)} TargetMode="External"/>' for i,(ref,url) in enumerate(links,1))
                self.archive.writestr(f'xl/worksheets/_rels/sheet{len(self.sheets)}.xml.rels','<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'+relationships+'</Relationships>')
            if pending is sentinel: break

    def close(self):
        styles = f'''<?xml version="1.0" encoding="UTF-8"?><styleSheet xmlns="{NS}">
<numFmts count="1"><numFmt numFmtId="164" formatCode="dd.mm.yyyy hh:mm:ss"/></numFmts>
<fonts count="2"><font><sz val="11"/><color rgb="FF29243B"/><name val="Arial"/></font><font><b/><sz val="11"/><color rgb="FFFFFFFF"/><name val="Arial"/></font></fonts>
<fills count="7"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill><fill><patternFill patternType="solid"><fgColor rgb="FF34284D"/><bgColor indexed="64"/></patternFill></fill><fill><patternFill patternType="solid"><fgColor rgb="FFE2F3E8"/><bgColor indexed="64"/></patternFill></fill><fill><patternFill patternType="solid"><fgColor rgb="FFFCE3E7"/><bgColor indexed="64"/></patternFill></fill><fill><patternFill patternType="solid"><fgColor rgb="FFFFEEC7"/><bgColor indexed="64"/></patternFill></fill><fill><patternFill patternType="solid"><fgColor rgb="FFF0EDF5"/><bgColor indexed="64"/></patternFill></fill></fills>
<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>
<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>
<cellXfs count="8">'''
        for font, fill, fmt in [(0,0,0),(1,2,0),(0,0,164),(0,0,0),(0,3,0),(0,4,0),(0,5,0),(0,6,0)]:
            styles += f'<xf numFmtId="{fmt}" fontId="{font}" fillId="{fill}" borderId="0" xfId="0" applyAlignment="1" applyNumberFormat="1"><alignment vertical="top" wrapText="1"/></xf>'
        styles += '</cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>'
        self.archive.writestr('xl/styles.xml', styles)
        sheets = ''.join(f'<sheet name={quoteattr(n)} sheetId="{i}" r:id="rId{i}"/>' for i,n in enumerate(self.sheets, 1))
        self.archive.writestr('xl/workbook.xml', f'<?xml version="1.0" encoding="UTF-8"?><workbook xmlns="{NS}" xmlns:r="{REL}"><bookViews><workbookView/></bookViews><sheets>{sheets}</sheets></workbook>')
        relations = ''.join(f'<Relationship Id="rId{i}" Type="{REL}/worksheet" Target="worksheets/sheet{i}.xml"/>' for i in range(1,len(self.sheets)+1))
        relations += f'<Relationship Id="rId{len(self.sheets)+1}" Type="{REL}/styles" Target="styles.xml"/>'
        self.archive.writestr('xl/_rels/workbook.xml.rels', f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">{relations}</Relationships>')
        self.archive.writestr('_rels/.rels', f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="{REL}/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        overrides = ''.join(f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>' for i in range(1,len(self.sheets)+1))
        self.archive.writestr('[Content_Types].xml', '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'+overrides+'</Types>')
        self.archive.close()

    def __enter__(self): return self
    def __exit__(self, kind, value, tb):
        if kind: self.archive.close()
        else: self.close()
