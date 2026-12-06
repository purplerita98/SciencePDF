"""Runde 3, M-3: eine Prüfkette für Layout-Evidenz, keine zweite in source_candidates.

`derivation._verify` binds page, render, document and pixel frame. `extract` and
`CandidatePage.layout` both go through it; a missing evidence field is not a KeyError.
"""
import inspect
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from sciencepdf.pipeline.v4 import derivation, source_candidates
from sciencepdf.pipeline.v4.review_engine import ReviewEngine
from sciencepdf.pipeline.v4.source_candidates import CandidatePage

RUNS = Path(__file__).resolve().parents[1] / 'ui-work/quality-q2f/review-runs'
DALEN = '43da163a76cf4ac19ec8cb724a701415'
PAGE = 'p000041'


def sample(run_id, page):
    run = RUNS / run_id
    path = run / page / 'source/page.json'
    if not path.is_file():
        raise unittest.SkipTest('Lokale PDF-Arbeitskopie nicht vorhanden')
    source = json.loads(path.read_bytes())
    if not Path(source['document']['path']).is_file():
        raise unittest.SkipTest('Lokales Original nicht vorhanden')
    return run, source


class SharedCheckChain(unittest.TestCase):
    def setUp(self):
        self.run, self.source = sample(DALEN, PAGE)
        self.view, _, self.control = ReviewEngine(self.run).knowledge_snapshot(PAGE)
        self.document = json.loads((self.run / 'document.json').read_bytes())

    def test_verify_rejects_a_foreign_page_binding(self):
        self.assertTrue(callable(getattr(derivation, '_verify', None)))
        with self.assertRaises(ValueError):
            derivation._verify(self.document, self.source, 40,
                               self.source['page']['render']['sha256'], [127, 194, 172, 291])

    def test_verify_rejects_a_foreign_render(self):
        with self.assertRaises(ValueError):
            derivation._verify(self.document, self.source, 41, '0' * 64, [127, 194, 172, 291])

    def test_verify_rejects_an_oversized_region(self):
        width, height = self.source['page']['render']['size_px']
        with self.assertRaises(ValueError):
            derivation._verify(self.document, self.source, 41,
                               self.source['page']['render']['sha256'], [0, 0, width, height])

    def test_verify_returns_the_bound_page(self):
        p, render = derivation._verify(self.document, self.source, 41,
                                       self.source['page']['render']['sha256'], [127, 194, 172, 291])
        self.assertEqual(p['physical'], 41)
        self.assertEqual(render['sha256'], self.source['page']['render']['sha256'])

    def test_extract_uses_the_shared_check(self):
        calls = []
        real = derivation._verify

        def counted(*args, **kwargs):
            calls.append(args[0])
            return real(*args, **kwargs)

        with patch.object(derivation, '_verify', counted):
            derivation.extract(self.document, self.source, 41,
                               self.source['page']['render']['sha256'], [548, 131, 575, 202])
        self.assertEqual(len(calls), 1)

    def test_candidate_layout_uses_the_shared_check(self):
        page = CandidatePage(self.view, self.control, self.source)
        self.assertTrue(page.math_layouts, 'page must still offer layout evidence')
        calls = []
        real = derivation._verify

        def counted(*args, **kwargs):
            calls.append(args[0])
            return real(*args, **kwargs)

        with patch.object(derivation, '_verify', counted):
            fresh = CandidatePage(self.view, self.control, self.source)
            fresh.math_layouts
        self.assertTrue(calls)

    def test_layout_rejects_an_oversized_region_without_touching_the_page(self):
        page = CandidatePage(self.view, self.control, self.source)
        width, height = self.source['page']['render']['size_px']
        with patch.object(derivation, '_layout', side_effect=AssertionError('must not read')):
            with self.assertRaises(ValueError):
                page.layout(None, None, [0, 0, width, height])

    def test_missing_rows_is_not_a_key_error(self):
        page = CandidatePage(self.view, self.control, self.source)
        evidence = dict(schema='derivation-layout-1', verified=False,
                        image_sha256=self.source['page']['render']['sha256'],
                        document_sha256=self.source['document']['sha256'], physical=41,
                        bbox=[0, 0, 1, 1], glyphs=[{'xy': [1, 2, 3, 4], 'text': 'x'}],
                        bars=[], latex=None)
        with patch.object(derivation, '_layout', return_value=evidence):
            self.assertEqual(page.math_layouts, {})
        self.assertNotIn("evidence['rows']", inspect.getsource(source_candidates))


if __name__ == '__main__':
    unittest.main()
