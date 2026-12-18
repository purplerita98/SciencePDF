"""Offline regression against existing read-only imports; never publish decisions."""
import copy
import json
from pathlib import Path
import unittest

from sciencepdf.pipeline.v4 import derivation, page_review, q2f
from sciencepdf.pipeline.v4.review_engine import ReviewEngine

RUNS = Path(__file__).resolve().parents[1] / 'ui-work/quality-q2f/review-runs'
LANG = '02ea306d31f9498695ef6a1fd2a1781b'
DALEN = '43da163a76cf4ac19ec8cb724a701415'
FLETCHER = 'c39a787457fa4115b7793caff40b7048'


def sample(run_id, number):
    run = RUNS / run_id
    page = f'p{number:06}'
    path = run / page / 'source/page.json'
    if not path.is_file():
        raise unittest.SkipTest('Lokale PDF-Arbeitskopie nicht vorhanden')
    source = json.loads(path.read_bytes())
    if not Path(source['document']['path']).is_file():
        raise unittest.SkipTest('Lokales Original nicht vorhanden')
    return run, page, source


def cards(run, page, source, clear_parent=None):
    view, snap, ctl = ReviewEngine(run).knowledge_snapshot(page)
    if clear_parent is not None:
        # Live-Journal kann den Parent der mittleren Teilaufgabe bereits gespeichert
        # haben; der Vorschlagsvertrag gilt fuer den Zustand ohne diesen Link.
        ctl = copy.deepcopy(ctl)
        for node in ctl['nodes']:
            if node['id'] == clear_parent:
                node.pop('role_parent', None)
    return {u['id']: u for u in page_review.present(view, snap, ctl, [], source)['units']}


class OriginalSamples(unittest.TestCase):
    def test_lang_three_separate_header_regions_are_advisory(self):
        run, page, source = sample(LANG, 55)
        units = cards(run, page, source)
        for ident, expected in zip(('d0002', 'd0003', 'd0004'),
                                   ((120, 92, 186, 109), (446, 88, 672, 105), (974, 90, 997, 107))):
            with self.subTest(ident=ident):
                rows = q2f.compare(run, page, ident)['candidates']
                self.assertTrue(rows, 'no candidate for visible header fragment')
                candidate = rows[0]
                self.assertTrue(all(abs(x-y) <= 4 for x, y in zip(candidate['bbox'], expected)), candidate)
                self.assertEqual(candidate, units[ident]['source_candidates'][0])
                self.assertFalse(candidate['confirmed'])
                self.assertEqual(candidate['segments'][0]['image_sha256'], source['page']['render']['sha256'])
                self.assertEqual(candidate['ids'], ['b0001'])
                self.assertNotEqual(units[ident]['suggestion'], candidate['bbox'])

    def test_dalen_definition_does_not_absorb_the_neighbor(self):
        run, page, source = sample(DALEN, 42)
        candidates = q2f.compare(run, page, 'd0008')['candidates']
        self.assertTrue(candidates)
        self.assertEqual(candidates[0]['ids'], ['b0007'])
        self.assertEqual(candidates[0], cards(run, page, source)['d0008']['source_candidates'][0])
        self.assertTrue(all('b0006' not in c['ids'] for c in candidates))

    def test_lang_middle_subtask_has_only_an_advisory_parent(self):
        run, page, source = sample(LANG, 55)
        units = cards(run, page, source, clear_parent='d0011')
        middle = units['d0011']
        self.assertIsNone(middle['parent'])
        self.assertEqual(middle.get('proposed_parent'), 'd0007')
        self.assertEqual(units['d0009']['parent'], 'd0007')
        self.assertEqual(units['d0013']['parent'], 'd0007')
        self.assertEqual(q2f.compare(run, page, 'd0007')['candidates'][0]['ids'], ['b0003'])

    def test_dalen_schema_candidate_passes_existing_geometry_check(self):
        run, page, source = sample(DALEN, 41)
        for ident in ('d0007', 'd0009'):
            with self.subTest(ident=ident):
                rows = q2f.compare(run, page, ident)['candidates']
                self.assertTrue(rows)
                candidate = rows[0]
                self.assertEqual(candidate.get('basis'), 'native_layout')
                self.assertFalse(candidate['confirmed'])
                document = json.loads((run / 'document.json').read_bytes())
                evidence = derivation.extract(document, source, 41, source['page']['render']['sha256'], candidate['bbox'])
                self.assertEqual(evidence['rows'], ['[ψ]', '𝒟', 'ϕ', 'σ'])
                self.assertEqual(len(evidence['bars']), 1)
                self.assertNotIn('b0007', candidate['ids'])

    def test_fletcher_repeated_formulas_follow_local_prose(self):
        run, page, source = sample(FLETCHER, 42)
        for ident, block in zip(('d0033', 'd0041', 'd0050'), ('b0019', 'b0026', 'b0035')):
            with self.subTest(ident=ident):
                rows = q2f.compare(run, page, ident)['candidates']
                self.assertTrue(rows)
                self.assertEqual(rows[0]['ids'], [block])
                self.assertEqual(rows[0].get('basis'), 'local_context')

    def test_fletcher_qed_requires_separate_raster_geometry(self):
        run, page, source = sample(FLETCHER, 42)
        units = cards(run, page, source)
        for ident, box in zip(('d0007', 'd0018', 'd0039'),
                              ((1396, 251, 1412, 267), (1395, 389, 1412, 405), (1395, 1174, 1412, 1190))):
            with self.subTest(ident=ident):
                rows = q2f.compare(run, page, ident)['candidates']
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows, units[ident]['source_candidates'])
                self.assertEqual(tuple(rows[0]['bbox']), box)
                self.assertFalse(rows[0]['confirmed'])
                self.assertEqual(rows[0]['basis'], 'isolated_scan_mark')
