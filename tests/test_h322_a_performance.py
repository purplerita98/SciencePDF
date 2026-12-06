"""Runde 4, H-2: das Budget gilt dem ausgelieferten Pfad, nicht dem nackten `present()`.

Runde 3 hat `present(..., source=None)` gemessen (Median 3.7 ms) — ein Pfad, den der Server
nie geht. Ausgeliefert wird `knowledge_snapshot(page)` + `present(view, snap, control, pages,
source)` mit echter Quelle; dort kostete jede Anfrage den nativen pdfplumber-Parse erneut.

Deshalb drei getrennte Zahlen: der erste Aufruf nach leerem Cache (Kaltstart, gemessen und
ausgewiesen, nicht als warm verkauft), der Median von fünf warmen Aufrufen (das Budget) und
sechs parallele Anfragen (Threadsicherheit, Gleichheit). Fehlt die lokale Arbeitskopie,
nennt der Test den Grund beim Namen statt still zu überspringen.
"""
import difflib
import hashlib
import json
import os
from pathlib import Path
import statistics
import threading
import time
import unittest

from sciencepdf.pipeline.v4 import derivation, page_review, scan_geometry, source_candidates
from sciencepdf.pipeline.v4.review_engine import ReviewEngine
from sciencepdf.pipeline.v4.source_candidates import CandidatePage, normalized

RUNS = Path(__file__).resolve().parents[1] / 'ui-work/quality-q2f/review-runs'
DALEN = '43da163a76cf4ac19ec8cb724a701415'
PAGE = 'p000041'
BUDGET = .35
WARM_RUNS = 5
# 1453 ratio calls before the round-3 work; 330 remain, and all of them can still
# reach their floor by the two cheap bounds (measured, see test_ratio_...).
RATIO_CALLS = 400
# sha256 over (unit, ids, bbox, source_text, basis) of every offered candidate of the
# page before the round-3 performance work. Score/rank/provenance are not part of it:
# their semantics changed on purpose (M2), the offered regions may not.
PARITY = '62c5df02da65848112bf370d6f89b9b2cc3dca12b2a33f788429bdf905b197d0'


def corpus_problem():
    path = RUNS / DALEN / PAGE / 'source/page.json'
    if not path.is_file():
        return f'Arbeitskopie fehlt: {path}'
    source = json.loads(path.read_bytes())
    original = Path(source['document']['path'])
    if not original.is_file():
        return f'Lokales Original fehlt: {original}'
    return None


def need_corpus():
    problem = corpus_problem()
    if problem is None:
        return
    print(f'\nH322a-SKIP-GRUND: {problem}')
    if os.environ.get('H322_REQUIRE_CORPUS') == '1':
        raise AssertionError(problem)
    raise unittest.SkipTest(problem)


def sample(run_id, page):
    need_corpus()
    run = RUNS / run_id
    return run, json.loads((run / page / 'source/page.json').read_bytes())


def parity(result):
    rows = sorted((u['id'], tuple(c['ids']), tuple(c['bbox']), c['source_text'], c['basis'])
                  for u in result['units'] for c in u['source_candidates'])
    return hashlib.sha256(json.dumps(rows, ensure_ascii=False).encode()).hexdigest()


def delivered(run, source, page=PAGE):
    """The request the server actually serves: fresh snapshot, then the projection."""
    view, snap, control = ReviewEngine(run).knowledge_snapshot(page)
    return page_review.present(view, snap, control, [], source)


class DeliveredBudget(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.run_dir, cls.source = sample(DALEN, PAGE)
        source_candidates.clear_caches()
        scan_geometry.clear_caches()
        derivation.clear_native_cache()
        start = time.perf_counter()
        delivered(cls.run_dir, cls.source)
        cls.cold = time.perf_counter() - start
        cls.warm = []
        for _ in range(WARM_RUNS):
            start = time.perf_counter()
            cls.result = delivered(cls.run_dir, cls.source)
            cls.warm.append(time.perf_counter() - start)
        cls.median = statistics.median(cls.warm)
        print(f'\nH322a ausgelieferter Pfad {PAGE}: kalt {cls.cold:.3f}s, '
              f'warm Median {cls.median:.3f}s (n={WARM_RUNS}, max {max(cls.warm):.3f}s), '
              f'Budget {BUDGET:.3f}s')

    def test_first_request_is_measured_and_not_sold_as_warm(self):
        # The cold number is reported above, never asserted against the warm budget:
        # on a server start it includes the PDF parse and may exceed it by design.
        self.assertGreater(self.cold, 0)
        self.assertEqual(len(self.warm), WARM_RUNS)

    def test_warm_delivered_path_stays_inside_the_budget(self):
        self.assertLess(self.median, BUDGET, [round(t, 3) for t in self.warm])

    def test_warm_path_does_not_parse_the_pdf_again(self):
        real = derivation.pdfplumber.open
        calls = []

        def counted(*args, **kwargs):
            calls.append(1)
            return real(*args, **kwargs)

        derivation.pdfplumber.open = counted
        try:
            delivered(self.run_dir, self.source)
        finally:
            derivation.pdfplumber.open = real
        self.assertEqual(len(calls), 0, 'eine warme Anfrage darf das PDF nicht mehr öffnen')

    def test_six_parallel_requests_agree(self):
        gate, answers, times = threading.Barrier(6), [], []

        def offered(result):
            # The receipt of each request has its own issuance; the candidates must agree.
            return json.dumps([[u['id'], u['source_candidates']] for u in result['units']],
                              sort_keys=True, ensure_ascii=False)

        def work():
            gate.wait()
            start = time.perf_counter()
            answers.append(offered(delivered(self.run_dir, self.source)))
            times.append(time.perf_counter() - start)

        threads = [threading.Thread(target=work) for _ in range(6)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(len(answers), 6)
        self.assertEqual(len(set(answers)), 1)
        print(f'\nH322a 6 parallel: max {max(times):.3f}s, '
              f'Median {statistics.median(times):.3f}s')

    def test_candidate_parity_with_round_two(self):
        self.assertEqual(parity(self.result), PARITY)


class Ratio(unittest.TestCase):
    def test_ratio_is_only_computed_for_windows_that_can_reach_the_floor(self):
        run, source = sample(DALEN, PAGE)
        source_candidates.clear_caches()
        calls = []
        original = difflib.SequenceMatcher.ratio

        def counted(self):
            calls.append((len(self.a), len(self.b)))
            return original(self)

        difflib.SequenceMatcher.ratio = counted
        try:
            delivered(run, source)
        finally:
            difflib.SequenceMatcher.ratio = original
        self.assertLessEqual(len(calls), RATIO_CALLS, len(calls))
        # Nothing below the cheapest possible bound may reach a ratio call.
        self.assertTrue(all(2 * min(a, b) / (a + b) >= .35 for a, b in calls), calls)


class Determinism(unittest.TestCase):
    def test_two_runs_are_byte_identical(self):
        run, source = sample(DALEN, PAGE)

        def stable():
            # The receipt of each request carries its own issuance (number and
            # signature); the offered candidates are what must not move.
            result = delivered(run, source)
            return json.dumps([[u['id'], u['source_candidates']] for u in result['units']],
                              sort_keys=True, ensure_ascii=False)

        first, second = stable(), stable()
        source_candidates.clear_caches()
        third = stable()
        self.assertEqual(first, second)
        self.assertEqual(first, third)


class WindowText(unittest.TestCase):
    def test_cached_window_text_is_the_normalized_concatenation(self):
        run, source = sample(DALEN, PAGE)
        view, _, control = ReviewEngine(run).knowledge_snapshot(PAGE)
        page = CandidatePage(view, control, source)
        self.assertTrue(page.windows)
        for parts, box, text in page.windows:
            self.assertEqual(text, normalized('\n'.join(p.text for p in parts)))
            self.assertEqual(box, source_candidates.hull([p.box for p in parts]))


if __name__ == '__main__':
    unittest.main()
