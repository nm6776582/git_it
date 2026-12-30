"""Render model-supplied data in the task container; never execute its content."""
import json

from document_tools import python_command


PACKAGE_WRITER = r'''
import hashlib,json,os,tempfile,zipfile
from pathlib import Path

def render_package(archive_path, files):
    target = Path(archive_path)
    if target.suffix.lower() != '.zip' or not 1 <= len(files) <= 20:
        raise ValueError('Choose a ZIP output path and 1..20 substantive files')
    names = [item['name'] for item in files]
    if len(set(names)) != len(names) or any(Path(n).name != n or n in ('', '.', '..') or '\\' in n for n in names):
        raise ValueError('Use unique ZIP-root filenames, without directory traversal')
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='render-package-') as directory:
        root = Path(directory)
        receipt = []
        for item in files:
            path = root / item['name']
            content, kind = item['content'], item['format']
            metadata = {}
            if not isinstance(content, str) or not content.strip():
                raise ValueError('Every file needs actual nonempty content')
            suffixes = {'xlsx':'.xlsx','pdf':'.pdf','dxf':'.dxf'}
            if (kind in suffixes and path.suffix.lower() != suffixes[kind]) or (kind == 'text' and path.suffix.lower() in suffixes.values()):
                raise ValueError('File extension must match its rendered format')
            if kind == 'text':
                path.write_text(content, encoding='utf-8')
            elif kind == 'xlsx':
                import openpyxl
                data = json.loads(content)
                template = data.get('template')
                if not template:
                    candidate = Path('templates')/(path.stem+'_template.xlsx')
                    if candidate.is_file(): template = str(candidate)
                if template:
                    book = openpyxl.load_workbook(template)
                else:
                    book = openpyxl.Workbook(); book.remove(book.active)
                cells = sum(v is not None for ws in book for row in ws.iter_rows(min_row=2,values_only=True) for v in row)
                seen = set()
                for sheet in data.get('sheets',[]):
                    if sheet['name'] in seen:
                        raise ValueError('Use unique worksheet names')
                    seen.add(sheet['name'])
                    if template:
                        if sheet['name'] not in book.sheetnames:
                            raise ValueError('Sheet is not in the supplied template')
                        ws = book[sheet['name']]
                        headers = [cell.value for cell in ws[1]]
                        if 'headers' in sheet and sheet['headers'] != headers:
                            raise ValueError('Headers disagree with the supplied template')
                    else:
                        headers = sheet['headers']
                        if not headers: raise ValueError('Use nonempty worksheet headers')
                        ws = book.create_sheet(sheet['name']); ws.append(headers)
                    for row in sheet['rows']:
                        if len(row) != len(headers):
                            raise ValueError('Each row must match its worksheet headers')
                        ws.append(row); cells += sum(v is not None for v in row)
                    ws.freeze_panes = 'A2'; ws.auto_filter.ref = ws.dimensions
                if not book.sheetnames:
                    raise ValueError('Specify worksheets or an actual workbook template')
                if not cells:
                    if data.get('incomplete') is not True or not isinstance(data.get('limitations'),str) or not data['limitations'].strip():
                        raise ValueError('Uncomputed tables need incomplete:true and specific limitations; never invent placeholder design values')
                    from openpyxl.comments import Comment
                    book.worksheets[0]['A1'].comment = Comment('INCOMPLETE: '+data['limitations'],'Render package')
                    metadata.update(incomplete=True,limitations=data['limitations'])
                book.save(path)
                reopened = openpyxl.load_workbook(path)
                if reopened.sheetnames != book.sheetnames:
                    raise ValueError('Workbook failed reopen check')
                reopened.close(); book.close()
            elif kind == 'pdf':
                from reportlab.lib.pagesizes import letter
                from reportlab.lib.styles import getSampleStyleSheet
                from reportlab.platypus import SimpleDocTemplate,Paragraph,Spacer
                from xml.sax.saxutils import escape
                styles = getSampleStyleSheet(); story = []
                for line in content.splitlines():
                    story.append(Paragraph(escape(line) if line.strip() else '&#160;', styles['BodyText']))
                    story.append(Spacer(1, 4))
                SimpleDocTemplate(str(path), pagesize=letter).build(story)
                import pymupdf
                with pymupdf.open(path) as pdf:
                    if not len(pdf) or not any(p.get_text().strip() for p in pdf):
                        raise ValueError('PDF failed text/page validation')
            elif kind == 'dxf':
                os.environ.setdefault('XDG_CACHE_HOME',str(root/'cache'))
                import ezdxf
                data = json.loads(content)
                template = data.get('template')
                if not template:
                    candidate = Path('templates')/(path.stem+'_template.dxf')
                    if candidate.is_file(): template = str(candidate)
                doc = ezdxf.readfile(template) if template else ezdxf.new('R2010')
                doc.units = {'ft':2,'in':1,'m':6,'mm':4}[data['units']]
                for layer in data['layers']:
                    if layer not in doc.layers: doc.layers.new(layer)
                space = doc.modelspace()
                for entity in data['entities']:
                    attributes = {'layer':entity['layer']}
                    if entity['type'] == 'line':
                        space.add_line(entity['start'], entity['end'], dxfattribs=attributes)
                    elif entity['type'] == 'polyline':
                        space.add_lwpolyline(entity['points'], close=entity.get('closed',False), dxfattribs=attributes)
                    elif entity['type'] == 'text':
                        attributes.update(insert=entity['point'],height=entity.get('height',2.5))
                        space.add_text(entity['text'],dxfattribs=attributes)
                    else: raise ValueError('Unsupported DXF entity type')
                if not len(space): raise ValueError('Empty drawing is not substantive work')
                doc.saveas(path)
                if ezdxf.readfile(path).audit().has_errors:
                    raise ValueError('DXF failed reopen/audit check')
            else:
                raise ValueError('Supported formats: text, xlsx, pdf, dxf')
            data = path.read_bytes()
            if not data: raise ValueError('Rendered file is empty')
            receipt.append({'name':path.name,'bytes':len(data),'sha256':hashlib.sha256(data).hexdigest(),**metadata})
        # Render and validate every member before replacing any previous package.
        with tempfile.NamedTemporaryFile(prefix='.package-', suffix='.zip', dir=target.parent, delete=False) as handle:
            staging = Path(handle.name)
        try:
            with zipfile.ZipFile(staging,'w',zipfile.ZIP_DEFLATED) as archive:
                for name in names: archive.write(root/name,name)
            with zipfile.ZipFile(staging) as archive:
                if archive.testzip() is not None or archive.namelist() != names:
                    raise ValueError('ZIP validation failed')
            staging.replace(target)
        finally:
            staging.unlink(missing_ok=True)
    return {'ok':True,'archive':str(target),'files':receipt,
            'scope':'Format and archive checks only. Source truth, engineering correctness and completeness are not certified.'}
'''


def package_command(archive_path, files):
    if not isinstance(archive_path, str) or not isinstance(files, list):
        raise ValueError('archive_path must be text and files must be a list')
    args = json.dumps([archive_path, files], allow_nan=False)
    return python_command(PACKAGE_WRITER + '\nprint(json.dumps(render_package(*json.loads(' +
                          repr(args) + ')), allow_nan=False))')
