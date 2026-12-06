"""Runde 4, Befund 1/2/4: Cache-Schlüssel und der native Seitenparse.

Warm und kalt sind verschiedene Schlüssel, nicht verschiedenes Glück: eine klassifizierte
Einheit und eine Einheit mit neuem Anker dürfen nicht aus dem Eintrag der unklassifizierten
Anfrage bedient werden. Und der native Parse ist inhaltsadressiert (Dokument, Seite, Reader)
und prozessweit, damit eine warme Anfrage das PDF nicht erneut öffnet.

Alles lesend gegen die lokalen Arbeitskopien; kein Server, keine Schreibe.
"""
import json
import os
from pathlib import Path
import threading
import unittest
from unittest.mock import patch

from sciencepdf.pipeline.v4 import derivation, scan_geometry, source_candidates
from sciencepdf.pipeline.v4.review_engine import ReviewEngine
from sciencepdf.pipeline.v4.source_candidates import CandidatePage

RUNS = Path(__file__).resolve().parents[1] / 'ui-work/quality-q2f/review-runs'
DALEN = '43da163a76cf4ac19ec8cb724a701415'
PAGE = 'p000041'


def corpus_problem(run_id, page):
    """Why the local copy is unusable — never a bare 'skip'."""
    path = RUNS / run_id / page / 'source/page.json'
    if not path.is_file():
        return f'Arbeitskopie fehlt: {path}'
    source = json.loads(path.read_bytes())
    original = Path(source['document']['path'])
    if not original.is_file():
        return f'Lokales Original fehlt: {original}'
    return None


def need_corpus(run_id, page):
    problem = corpus_problem(run_id, page)
    if problem is None:
        return
    print(f'\nH322a-SKIP-GRUND: {problem}')
    if os.environ.get('H322_REQUIRE_CORPUS') == '1':
        raise AssertionError(problem)
    raise unittest.SkipTest(problem)


def sample(run_id, page):
    need_corpus(run_id, page)
    run = RUNS / run_id
    return run, json.loads((run / page / 'source/page.json').read_bytes())


MARGIN = (25, 12, 300, 32)   # centre 22/700 = 3 % — inside the header band
BODY = (25, 320, 300, 340)
DRAFT = 'Kapiteleins'


def fixture(rows, draft, kind='paragraph', role=None, anchor=None):
    """A bound page with OCR import lines; no PDF, no external process."""
    ref = dict(physical=1, bundle_id='b' * 64, document_sha256='d' * 64, render_sha256='a' * 64)
    render = dict(size_px=[500, 700], sha256=ref['render_sha256'])
    blocks = [dict(id=f'b{i}', kind='text', text=text, method='tesseract:tsv-line')
              for i, (text, _) in enumerate(rows)]
    geometry = [dict(block_id=b['id'], kind='text', bbox=list(box), coordinate_space='render_px',
                     page_ref=ref.copy()) for b, (_, box) in zip(blocks, rows)]
    nodes = [dict(id='draft', kind=kind, text=draft, role=role, line_range=[1, 1])]
    groups = [dict(id='draft', kind=kind, source=dict(bbox=list(anchor)) if anchor else None)]
    view = dict(reviewable=True, page='p000001', size_px=render['size_px'],
                image_sha256=render['sha256'], groups=groups, nodes=nodes)
    control = dict(page_ref=ref.copy(), render_bound=True, geometry=geometry, nodes=nodes)
    source = dict(page=dict(physical=1, rotation=0, route='ocr', render=render),
                  bundle_id=ref['bundle_id'], document=dict(sha256=ref['document_sha256']),
                  blocks=blocks)
    return view, control, source


class ScoreCacheKey(unittest.TestCase):
    """Befund 1: Rolle, Kind und Anker gehören in den Schlüssel des Score-Caches."""

    def setUp(self):
        source_candidates.clear_caches()

    def ids(self, **change):
        rows = CandidatePage(*fixture([('Kapiteleins', MARGIN), ('Kapiteleins', BODY)],
                                      DRAFT, **change)).candidates('draft')
        return [c['ids'] for c in rows]

    def test_role_change_is_not_served_from_the_unclassified_entry(self):
        self.assertEqual(self.ids(), [['b0'], ['b1']])
        # A running header is admissible in the margin band only: b0 stays, b1 cannot.
        self.assertEqual(self.ids(role='running_header'), [['b0']])

    def test_new_anchor_is_not_served_from_the_unanchored_entry(self):
        self.assertEqual(self.ids(), [['b0'], ['b1']])
        self.assertEqual(self.ids(anchor=BODY), [['b1']])

    def test_kind_change_is_not_served_from_the_first_entry(self):
        stacked = [('Alpha beta gamma', (25, 20, 300, 40)), ('delta epsilon', (25, 43, 300, 63))]
        draft = 'Alpha beta gamma delta epsilon'

        def ids(kind):
            rows = CandidatePage(*fixture(stacked, draft, kind=kind)).candidates('draft')
            return [c['ids'] for c in rows]

        self.assertTrue(any(len(ids_) > 1 for ids_ in ids('paragraph')))
        # display_math never takes a multi-line window; the old entry must not answer.
        self.assertFalse(any(len(ids_) > 1 for ids_ in ids('display_math')))

    def test_same_key_is_still_served_from_the_entry(self):
        first = CandidatePage(*fixture([('Kapiteleins', MARGIN)], DRAFT)).candidates('draft')
        second = CandidatePage(*fixture([('Kapiteleins', MARGIN)], DRAFT)).candidates('draft')
        self.assertEqual(first, second)


class NativeParseOnce(unittest.TestCase):
    """Befund 2: ein Parse je (Dokument, Seite, Reader) und Prozess, nicht je Anfrage."""

    def setUp(self):
        source_candidates.clear_caches()
        scan_geometry.clear_caches()
        self.run_dir, self.source = sample(DALEN, PAGE)
        self.view, _, self.control = ReviewEngine(self.run_dir).knowledge_snapshot(PAGE)

    def opens(self):
        """Count the real PDF parses; the pdfplumber seam is where a parse starts."""
        real = derivation.pdfplumber.open
        calls = []

        def counted(*args, **kwargs):
            calls.append(1)
            return real(*args, **kwargs)

        return calls, patch.object(derivation.pdfplumber, 'open', counted)

    def layouts(self, page=PAGE, source=None):
        run_source = source or json.loads((self.run_dir / page / 'source/page.json').read_bytes())
        view, _, control = ReviewEngine(self.run_dir).knowledge_snapshot(page)
        return CandidatePage(view, control, run_source).math_layouts

    def test_two_requests_parse_the_page_once(self):
        calls, patched = self.opens()
        with patched:
            first = self.layouts()
            second = self.layouts()
        self.assertTrue(first)
        self.assertEqual(first, second)
        self.assertEqual(len(calls), 1, 'a warm request must not parse the PDF again')

    def test_another_page_or_document_parses_again(self):
        calls, patched = self.opens()
        with patched:
            self.layouts()
            self.layouts('p000042')
        self.assertEqual(len(calls), 2)

    def test_cleared_cache_parses_again(self):
        calls, patched = self.opens()
        with patched:
            self.layouts()
            source_candidates.clear_caches()
            self.layouts()
        self.assertEqual(len(calls), 2)

    def test_cached_parse_is_bounded(self):
        calls, patched = self.opens()
        with patched:
            for page in ('p000040', 'p000041', 'p000042'):
                self.layouts(page)
        self.assertLessEqual(len(derivation.NATIVE_PAGES), derivation.NATIVE_LIMIT)

    def test_six_parallel_requests_parse_once_and_agree(self):
        calls, patched = self.opens()
        gate, answers = threading.Barrier(6), []

        def work():
            gate.wait()
            answers.append(json.dumps(self.layouts(), sort_keys=True, ensure_ascii=False))

        with patched:
            threads = [threading.Thread(target=work) for _ in range(6)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        self.assertEqual(len(answers), 6)
        self.assertEqual(len(set(answers)), 1)
        self.assertEqual(len(calls), 1, calls)


class FlightCleanup(unittest.TestCase):
    """Befund 4: ein fehlgeschlagener Flug hinterlässt keinen Sperreintrag."""

    def setUp(self):
        scan_geometry.clear_caches()
        derivation.clear_native_cache()

    def test_failed_scan_flight_is_pruned(self):
        def boom():
            raise OSError('Poppler weg')

        with self.assertRaises(OSError):
            scan_geometry._single_flight(('flight', 'boom'), boom, scan_geometry.RENDERS, 4)
        self.assertNotIn(('flight', 'boom'), scan_geometry._FLIGHTS)

    def test_successful_scan_flight_is_pruned(self):
        scan_geometry._single_flight(('flight', 'ok'), lambda: b'x', scan_geometry.RENDERS, 4)
        self.assertNotIn(('flight', 'ok'), scan_geometry._FLIGHTS)

    def test_failed_native_flight_is_pruned_and_not_cached(self):
        run, source = sample(DALEN, PAGE)
        view, _, control = ReviewEngine(run).knowledge_snapshot(PAGE)
        page = CandidatePage(view, control, source)
        original = derivation.native_page
        with patch.object(derivation, '_open_native', side_effect=OSError('Platte weg')):
            with self.assertRaises(OSError):
                derivation.native_page(page.source['document']['path'],
                                       page.ref['document_sha256'], page.ref['physical'])
        self.assertEqual(derivation.NATIVE_PAGES, {})
        self.assertEqual(derivation._FLIGHTS, {})
        self.assertIs(derivation.native_page, original)


if __name__ == '__main__':
    unittest.main()
