import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import PIL
from PIL import Image, ImageDraw, ImageFont
from sciencepdf.extraction.core import extract
from sciencepdf.pipeline.v4.pipeline import process
from sciencepdf.extraction.core.store import digest


class Pipeline(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.pdf = self.root / 'Scan Größe.pdf'
        img = Image.new('RGB', (900, 220), 'white')
        try:
            font = ImageFont.truetype(str(Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Fonts/arial.ttf'), 64)
        except OSError:
            # CI/Linux fallback; Windows retains Arial where available.
            font = ImageFont.truetype('DejaVuSans.ttf', 64)
        ImageDraw.Draw(img).text((28, 50), 'Größe und Maß', fill='black', font=font)
        img.save(self.pdf, 'PDF', resolution=150)
        self.out = self.root / 'out'

    def test_scan_ocr_and_source_refs(self):
        bundle, data, hit = process(self.pdf, 1, self.out, lang='deu')
        self.assertFalse(hit)
        self.assertEqual(data['page']['route'], 'ocr')
        self.assertEqual(data['document']['sha256'], digest(self.pdf))
        # Der Cache-Schluessel muss die Sprachpakete und die Pillow-Version abdecken;
        # sonst identifiziert dieselbe bundle_id unterschiedliche OCR-Ergebnisse.
        self.assertEqual(data['config']['pillow'], PIL.__version__)
        self.assertIn('deu.traineddata', data['config']['traineddata'])
        self.assertEqual(len(data['config']['traineddata']['deu.traineddata']), 64)
        row = json.loads((bundle / 'chunks.jsonl').read_text(encoding='utf8').splitlines()[0])
        self.assertIn('Größe und Maß', row['text'])
        self.assertEqual(row['source']['physical'], 1)
        self.assertEqual(row['source']['coordinate_space'], 'render_px')
        self.assertEqual(row['source']['printed']['origin'], 'unknown')
        self.assertFalse(row['verification']['visual'])

    def test_cache_no_rewrite_and_detects_corruption(self):
        kwargs = dict(mode='native')
        bundle, _, _ = process(self.pdf, 1, self.out, **kwargs)
        path = bundle / 'page.md'
        stamp = path.stat().st_mtime_ns
        self.assertTrue(process(self.pdf, 1, self.out, **kwargs)[2])
        self.assertEqual(stamp, path.stat().st_mtime_ns)
        path.write_text('broken', encoding='utf8')
        with self.assertRaisesRegex(RuntimeError, 'Integritätsfehler'):
            process(self.pdf, 1, self.out, **kwargs)
        self.assertEqual(path.read_text(encoding='utf8'), 'broken')

    def test_missing_and_invalid_pdf_leave_prior_bundle(self):
        bundle, _, _ = process(self.pdf, 1, self.out, mode='native')
        before = digest(bundle / 'manifest.json')
        with self.assertRaisesRegex(ValueError, 'fehlt'):
            process(self.pdf, 2, self.out)
        corrupt = self.root / 'bad.pdf'
        corrupt.write_bytes(b'%PDF-1.7\ntruncated')
        with self.assertRaisesRegex(ValueError, 'PDF'):
            process(corrupt, 1, self.out)
        self.assertEqual(before, digest(bundle / 'manifest.json'))

    def test_formula_preserved_and_not_visually_verified(self):
        _, data, _ = process(self.pdf, 1, self.out, mode='native')
        ann = self.root / 'input.json'
        formula = r'\sum_{n\ge 0} a_n x^n \neq 0'
        annotation = dict(document_sha256=data['document']['sha256'], physical=1, render_sha256=data['page']['render']['sha256'],
                          entries=[dict(kind='formula', method='test-model:v1', latex=formula,
                                        bbox=[0.1, 0.1, 0.3, 0.3])])
        ann.write_text(json.dumps(annotation), encoding='utf8')
        bundle, enriched, _ = process(self.pdf, 1, self.out, mode='native', annotations=ann)
        model = next(b for b in enriched['blocks'] if b['kind'] == 'formula')
        self.assertEqual(model['latex'], formula)
        self.assertFalse(model['verification']['visual'])
        self.assertEqual(model['origin'], 'model_interpretation')
        self.assertIn(formula, (bundle / 'formulas.tex').read_text(encoding='utf8'))
        annotation['entries'][0]['verified'] = True
        ann.write_text(json.dumps(annotation), encoding='utf8')
        with self.assertRaises(ValueError):
            process(self.pdf, 1, self.out, mode='native', annotations=ann)
        del annotation['entries'][0]['verified']
        annotation['physical'] = 2
        ann.write_text(json.dumps(annotation), encoding='utf8')
        with self.assertRaisesRegex(ValueError, 'Quelle'):
            process(self.pdf, 1, self.out, mode='native', annotations=ann)


class TrainedData(unittest.TestCase):
    """Die Sprachpakete gehoeren in den Cache-Schluessel, sonst ist er unvollstaendig."""

    def test_only_requested_language_packs_are_selected(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / 'tessdata'
            folder.mkdir()
            (folder / 'deu.traineddata').write_bytes(b'deutsch')
            (folder / 'eng.traineddata').write_bytes(b'english')
            with mock.patch.dict(os.environ, {'TESSDATA_PREFIX': str(folder)}):
                self.assertEqual(sorted(extract.traineddata('tesseract', 'deu+eng')),
                                 ['deu.traineddata', 'eng.traineddata'])
                self.assertEqual(list(extract.traineddata('tesseract', 'fra')), [])
                self.assertEqual(list(extract.traineddata('tesseract', ' deu ')),
                                 ['deu.traineddata'])
                self.assertEqual(extract.traineddata(None, 'deu'), {})

    def test_tessdata_prefers_the_configured_prefix(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / 'tessdata'
            folder.mkdir()
            with mock.patch.dict(os.environ, {'TESSDATA_PREFIX': str(folder)}):
                self.assertEqual(extract.tessdata_dir('/nonexistent/tesseract'), folder)
