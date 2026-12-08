"""Read-only PDF input, page-level transactions, explicit provenance."""
import os
import tempfile
from pathlib import Path

import pdfplumber
from pdfplumber.utils.exceptions import PdfminerException
from pdfminer.pdfexceptions import PDFException

from . import extract, export, store
from .annotations import parse


SCHEMA = 2


def process(pdf, physical, output, *, printed=None, dpi=180, poppler=None,
            mode='auto', lang='eng', tesseract=None, annotations=None):
    pdf = Path(pdf).resolve(strict=True)
    output = Path(output).resolve()
    if type(physical) is not int or physical < 1:
        raise ValueError('Physische Seite muss eine positive ganze Zahl sein')
    if type(dpi) is not int or not 72 <= dpi <= 600:
        raise ValueError('DPI außerhalb 72–600')
    if mode not in ('auto', 'native', 'ocr'):
        raise ValueError('Unbekannter Extraktionsmodus')
    if printed is not None and (not isinstance(printed, str) or not printed.strip() or not printed.isprintable()):
        raise ValueError('Gedruckte Seitenzahl muss einzeilig sein')
    tool = extract.resolve_tool('pdftoppm', poppler)
    ocr_tool = None
    if mode != 'native':
        try:
            ocr_tool = extract.resolve_tool('tesseract', tesseract)
        except RuntimeError:
            if mode == 'ocr' or tesseract:
                raise
    sha = store.digest(pdf)
    raw = Path(annotations).read_text(encoding='utf-8-sig') if annotations else None
    code = {p.name: store.digest(p) for p in Path(__file__).parent.glob('*.py')}
    config = dict(schema=SCHEMA, source=pdf.as_uri(), physical=physical, printed=printed, dpi=dpi,
                  mode=mode, lang=lang, annotation_key=store.key(raw), code=code,
                  pdfplumber=pdfplumber.__version__, pillow=extract.pillow_version(),
                  traineddata={name: store.digest(path)
                               for name, path in extract.traineddata(ocr_tool, lang).items()},
                  poppler_sha256=store.digest(tool),
                  tesseract_sha256=store.digest(ocr_tool) if ocr_tool else None)
    identifier = store.key(config)
    parent = output / sha / f'p{physical:06d}'
    bundle = parent / identifier
    if bundle.exists():
        return bundle, store.cache(bundle), True
    try:
        with pdfplumber.open(pdf) as doc:
            if physical > len(doc.pages):
                raise ValueError(f'PDF-Seite {physical} fehlt (PDF hat {len(doc.pages)} Seiten)')
            page = doc.pages[physical - 1]
            blocks = extract.native(page)
            data = dict(schema=SCHEMA, bundle_id=identifier,
                        document=dict(sha256=sha, path=str(pdf), pages=len(doc.pages)),
                        page=dict(physical=physical, uri=f'{pdf.as_uri()}#page={physical}',
                                  printed=dict(value=printed, origin='user_supplied' if printed else 'unknown'),
                                  pdf_label=page.page_obj.label, bbox=list(page.bbox), cropbox=list(page.cropbox),
                                  rotation=page.rotation, warnings=[]), config=config, blocks=blocks)
    except (PDFException, PdfminerException) as exc:
        raise ValueError(f'PDF nicht lesbar: {pdf}: {exc}') from exc
    text = [b for b in blocks if b['kind'] == 'text']
    if not text:
        data['page']['warnings'].append('no_native_text')
    if any(b['warnings'] for b in text):
        data['page']['warnings'].append('native_glyph_mapping')
    mixed = any(b['kind'] == 'image_region' for b in blocks)
    route = 'ocr' if mode == 'ocr' or (mode == 'auto' and (not text or
             (mixed and sum(len(b['text']) for b in text) < 60))) else 'native'
    data['page']['route'] = route
    if mixed and route == 'native':
        data['page']['warnings'].append('image_content_not_ocr_processed')
    if route == 'ocr' and ocr_tool is None:
        raise RuntimeError('OCR erforderlich, aber Tesseract fehlt')
    parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=parent, prefix='.work-') as tmp:
        stage = Path(tmp) / 'bundle'
        stage.mkdir()
        extract.render(tool, pdf, physical, dpi, stage)
        if store.digest(pdf) != sha:
            raise RuntimeError('Eingabe änderte sich während der Verarbeitung')
        png = stage / 'page.png'
        size = extract.image_size(png)
        render_sha = store.digest(png)
        data['page']['render'] = dict(sha256=render_sha, size_px=size, method='poppler:pdftoppm:cropbox', dpi=dpi)
        if route == 'ocr':
            recognized = extract.ocr(ocr_tool, png, lang, dpi)
            blocks.extend(recognized)
            if not recognized:
                data['page']['warnings'].append('ocr_returned_no_text')
        blocks.extend(parse(raw, sha, physical, render_sha))
        for index, block in enumerate(blocks, 1):
            block['id'] = f'b{index:04d}'
            block['verification'] = {'machine': [], 'visual': False}
            if block['origin'] == 'model_interpretation':
                block['verification']['machine'].append('annotation_source_and_bbox_schema_only')
        data['checks'] = ['pdf_sha256_unchanged_after_render', 'png_readable']
        store.write(stage / 'page.json', store.encode(data))
        store.write(stage / 'chunks.jsonl', ''.join(export.chunks(data)))
        store.write(stage / 'formulas.tex', export.latex(data))
        store.write(stage / 'page.md', export.markdown(data))
        store.write(stage / 'manifest.json', store.encode({x.name: store.digest(x) for x in stage.iterdir()}))
        try:
            os.rename(stage, bundle)
        except OSError:
            if not bundle.is_dir():
                raise
            return bundle, store.cache(bundle), True
    return bundle, data, False
