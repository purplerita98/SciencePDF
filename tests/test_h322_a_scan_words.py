"""Runde 2, Befund 3: an OCR candidate may cover a word run inside one TSV line.

The geometry is taken from the hash-checked render only, with the binary the import used.
Nothing is migrated, nothing is written.
"""
import copy
import hashlib
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from sciencepdf.pipeline.v4.review_engine import ReviewEngine
from sciencepdf.pipeline.v4.source_candidates import CandidatePage
from test_h3_q2f import Q2FFixture, RUN

RUNS = Path(__file__).resolve().parents[1] / 'ui-work/quality-q2f/review-runs'
FLETCHER = 'c39a787457fa4115b7793caff40b7048'
PAGE = 'p000042'
LINE, RUN_BOX = 'b0024', [455, 1167, 973, 1195]
TEXT = 'Dividing by 2, we obtain the conclusion.'


def sample(run_id, page):
    run = RUNS / run_id
    path = run / page / 'source/page.json'
    if not path.is_file():
        raise unittest.SkipTest('Lokale PDF-Arbeitskopie nicht vorhanden')
    source = json.loads(path.read_bytes())
    if not Path(source['document']['path']).is_file():
        raise unittest.SkipTest('Lokales Original nicht vorhanden')
    return run, source


def digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


class OcrWordRun(unittest.TestCase):
    def setUp(self):
        self.run, self.source = sample(FLETCHER, PAGE)
        self.view, _, self.control = ReviewEngine(self.run).knowledge_snapshot(PAGE)

    def page(self, source=None, view=None, control=None):
        return CandidatePage(view or self.view, control or self.control, source or self.source)

    def line(self):
        return next(b for b in self.source['blocks'] if b['id'] == LINE)

    def test_word_run_inside_a_line_is_offered_as_a_part(self):
        rows = self.page().candidates('d0038')
        self.assertTrue(rows)
        candidate = rows[0]
        self.assertTrue(all(r['score'] < candidate['score'] for r in rows[1:]), rows)
        self.assertEqual(candidate['ids'], [LINE])
        self.assertEqual(candidate['bbox'], RUN_BOX)
        self.assertEqual(candidate['score'], 1)
        self.assertFalse(candidate['confirmed'])
        part, = candidate['segments']
        self.assertEqual(part['method'], 'tesseract:tsv-word')
        self.assertEqual(part['text'], TEXT)
        self.assertEqual(part['ids'], [LINE])
        # The QED mark at the right margin is not part of the sentence.
        self.assertLess(part['bbox'][2], self.line_bbox()[2])
        self.assertEqual(part['image_sha256'], self.source['page']['render']['sha256'])
        self.assertEqual(part['document_sha256'], self.source['document']['sha256'])
        self.assertEqual(part['physical'], int(PAGE[1:]))

    def line_bbox(self):
        return [int(v) for v in next(g['bbox'] for g in self.control['geometry'] if g['block_id'] == LINE)]

    def test_word_geometry_matches_the_imported_line(self):
        words = self.page().ocr_lines[self.line()['text']]
        box, values = words
        self.assertEqual(box, tuple(self.line_bbox()))
        self.assertEqual(' '.join(w for w, _ in values), self.line()['text'])
        self.assertGreater(len(values), 1)
        self.assertEqual([b for _, b in values], sorted((b for _, b in values), key=lambda b: b[0]))

    def test_foreign_tesseract_binary_is_not_evidence(self):
        # Same page, but the import's binary hash is not confirmed: no word geometry at all.
        source = copy.deepcopy(self.source)
        source['config']['tesseract_sha256'] = '0' * 64
        candidate_page = self.page(source=source)
        self.assertEqual(candidate_page.ocr_lines, {})
        rows = candidate_page.candidates('d0038')
        self.assertTrue(rows)
        self.assertEqual(rows[0]['bbox'], self.line_bbox())
        self.assertNotIn('tesseract:tsv-word', [s['method'] for s in rows[0]['segments']])

    def test_tampered_line_is_not_bound(self):
        source = copy.deepcopy(self.source)
        next(b for b in source['blocks'] if b['id'] == LINE)['text'] += ' Nachtrag'
        rows = self.page(source=source).candidates('d0038')
        self.assertTrue(rows)
        self.assertEqual(rows[0]['bbox'], self.line_bbox())
        self.assertNotIn('tesseract:tsv-word', [s['method'] for s in rows[0]['segments']])

    def test_import_is_not_modified(self):
        before = {name: digest(self.run / PAGE / 'source' / name)
                  for name in ('page.json', 'page.png')}
        self.page().candidates('d0038')
        self.assertEqual({name: digest(self.run / PAGE / 'source' / name) for name in before}, before)


class OcrWholeLinePrecedence(unittest.TestCase):
    """A draft word that has an own line is never replaced by a part of a longer line."""

    def test_own_line_wins(self):
        run, source = sample(FLETCHER, 'p000040')
        page = 'p000040'
        if not (run / page / 'source/page.json').is_file():
            raise unittest.SkipTest('Seite nicht vorhanden')
        view, _, control = ReviewEngine(run).knowledge_snapshot(page)
        rows = CandidatePage(view, control, source).candidates('d0040')
        self.assertTrue(rows)
        self.assertEqual(rows[0]['ids'], ['b0031'])
        self.assertNotIn('tesseract:tsv-word', [s['method'] for s in rows[0]['segments']])


class OcrWordRunApi(Q2FFixture):
    """The word run is offered but never approvable: the server issues no candidate token."""

    def setUp(self):
        with patch('test_h3_q2f.FIXTURE', RUNS / FLETCHER), patch('test_h3_q2f.PAGE', PAGE):
            super().setUp()

    def post(self, path, **doc):
        with patch('test_h3_q2f.PAGE', PAGE):
            return self.call(path, doc)

    def test_word_run_has_no_approval_token(self):
        if not (RUNS / FLETCHER / PAGE / 'source/page.json').is_file():
            raise unittest.SkipTest('Lokale PDF-Arbeitskopie nicht vorhanden')
        candidate = self.call(f'/api/compare?run={RUN}&page={PAGE}&node=d0038')['candidates'][0]
        self.assertEqual(candidate['segments'][0]['method'], 'tesseract:tsv-word')
        self.assertEqual(candidate['bbox'], RUN_BOX)
        self.assertFalse(candidate['confirmed'])
        preview = self.post('/api/q2g/preview', node='d0038', ids=candidate['ids'], manual_box=None)
        self.assertEqual(preview['candidate']['bbox'], RUN_BOX)
        self.assertFalse(preview['actionable'])
        self.assertIsNone(preview['token'])


if __name__ == '__main__':
    unittest.main()
