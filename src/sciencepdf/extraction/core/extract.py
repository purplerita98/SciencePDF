"""Adapters for the existing pdfplumber and Poppler installations."""
import csv
import io
import os
import re
from collections import defaultdict

from PIL import Image
import shutil
import subprocess
from pathlib import Path

ARTIFACT = re.compile(r'\(cid:\d+\)|\ufffd')
LOCAL_POPPLER = Path(__file__).resolve().parents[5] / 'poppler-26.09.0/Library/bin/pdftoppm.exe'


def resolve_tool(name, override=None):
    found = override or shutil.which(name) or (LOCAL_POPPLER if name == 'pdftoppm' else None)
    if not found or not Path(found).is_file():
        raise RuntimeError(f'{name} nicht gefunden; vorhandene Installation angeben')
    return Path(found).resolve()


def tessdata_dir(tool):
    """Verzeichnis der Tesseract-Sprachpakete: TESSDATA_PREFIX, sonst neben dem Binary."""
    if not tool:
        return None
    candidates = []
    prefix = os.environ.get('TESSDATA_PREFIX')
    if prefix:
        candidates.append(Path(prefix))
    candidates.append(Path(tool).resolve().parent / 'tessdata')
    for folder in candidates:
        if folder.is_dir():
            return folder
    return None


def traineddata(tool, lang):
    """Sprachpakete zu `lang` ('deu' oder 'deu+eng') als {Dateiname: Pfad}.

    Der Cache-Schluessel eines Bundles enthaelt ihre Digests: gleiche Tesseract-Binary,
    aber ausgetauschte traineddata-Dateien ergaeben sonst dieselbe bundle_id bei
    unterschiedlichem OCR-Ergebnis.
    """
    folder = tessdata_dir(tool)
    if folder is None:
        return {}
    found = {}
    for code in str(lang or '').split('+'):
        name = f'{code.strip()}.traineddata'
        path = folder / name
        if code.strip() and path.is_file():
            found[name] = path
    return found


def pillow_version():
    return Image.__version__


def run(args):
    result = subprocess.run([str(x) for x in args], capture_output=True, timeout=120)
    if result.returncode:
        raise RuntimeError(f'{args[0]}: Exit {result.returncode}: {result.stderr.decode(errors="replace")[:2000]}')
    return result.stdout, result.stderr


def render(tool, path, page, dpi, folder):
    run([tool, '-f', page, '-l', page, '-r', dpi, '-cropbox', '-singlefile', '-png', path, folder / 'page'])
    if not (folder / 'page.png').is_file():
        raise RuntimeError('Poppler hat kein Seitenbild erzeugt')


def box(item):
    return [round(float(item[key]), 4) for key in ('x0', 'top', 'x1', 'bottom')]


def native(page):
    blocks = []
    for line in page.extract_text_lines():
        if line['text'].strip():
            blocks.append(dict(kind='text', text=line['text'], bbox=box(line), method='pdfplumber:text-line',
                               origin='automatic_extraction', warnings=['glyph_mapping'] if ARTIFACT.search(line['text']) else []))
    for block in blocks:
        block['coordinate_space'] = 'pdfplumber_pt'
    for image in page.images:
        blocks.append(dict(kind='image_region', bbox=box(image), coordinate_space='pdfplumber_pt',
                           method='pdfplumber:image-object', origin='automatic_extraction', warnings=['not_semantically_classified']))
    for table in page.find_tables():
        blocks.append(dict(kind='table', bbox=list(table.bbox), coordinate_space='pdfplumber_pt',
                           method='pdfplumber:line-grid', cells=[[list(c) if c else None for c in r.cells] for r in table.rows],
                           rows=table.extract(), origin='automatic_extraction', warnings=['heuristic_grid']))
    return blocks


def ocr(tool, path, lang, dpi):
    raw, _ = run([tool, path, 'stdout', '--dpi', dpi, '-l', lang, 'tsv'])
    groups = defaultdict(list)
    for row in csv.DictReader(io.StringIO(raw.decode('utf-8-sig')), delimiter='\t', quoting=csv.QUOTE_NONE):
        if row['level'] == '5' and row['text'].strip():
            groups[tuple(row[k] for k in ('block_num', 'par_num', 'line_num'))].append(row)
    blocks = []
    for group in groups.values():
        coords = [tuple(int(r[k]) for k in ('left', 'top', 'width', 'height')) for r in group]
        confidences = [float(r['conf']) for r in group]
        blocks.append(dict(kind='text', text=' '.join(r['text'] for r in group),
                           bbox=[min(x for x,y,w,h in coords), min(y for x,y,w,h in coords),
                                 max(x+w for x,y,w,h in coords), max(y+h for x,y,w,h in coords)],
                           coordinate_space='render_px', confidence_min=min(confidences),
                           method='tesseract:tsv-line', origin='automatic_extraction',
                           warnings=['low_ocr_confidence'] if min(confidences) < 70 else []))
    return blocks


def image_size(path):
    with Image.open(path) as image:
        size = image.size
        image.verify()
    return list(size)
