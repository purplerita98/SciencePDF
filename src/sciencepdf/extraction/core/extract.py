"""Adapters for the existing pdfplumber and Poppler installations."""
import csv
import io
import re
from collections import defaultdict

from PIL import Image
import shutil
import subprocess
from pathlib import Path

from sciencepdf import paths

ARTIFACT = re.compile(r'\(cid:\d+\)|\ufffd')
# Projektlokale Poppler-Installation (gesucht, nicht verdrahtet); None wenn keine da ist.
LOCAL_POPPLER = paths.local_poppler()


def resolve_tool(name, override=None):
    """Findet ein externes Werkzeug: explizit -> Umgebung -> PATH -> projektlokal.

    Ein explizit genanntes, aber fehlendes Werkzeug ist ein Fehler: wer
    ``--poppler`` oder ``SCIENCEPDF_PDFTOPPM`` setzt, will nicht stillschweigend
    eine andere Installation bekommen.
    """
    if override:
        path = Path(override).expanduser()
        if not path.is_file():
            raise RuntimeError(f'{name}: angegebener Pfad existiert nicht: {override}')
        return path.resolve()
    if name == 'pdftoppm':
        found = paths.poppler_binary()
        if found:
            return found
        raise RuntimeError('pdftoppm nicht gefunden; --poppler, SCIENCEPDF_PDFTOPPM, '
                           'SCIENCEPDF_POPPLER_BIN oder PATH angeben')
    found = shutil.which(name)
    if not found or not Path(found).is_file():
        raise RuntimeError(f'{name} nicht gefunden; vorhandene Installation angeben')
    return Path(found).resolve()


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
