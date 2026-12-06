"""Runde 3, M2: kein erfundener Ähnlichkeitswert; Rang statt Prozentsatz.

A candidate says which basis produced it. Only a computed similarity carries a
`score`; `rank` orders the bases so the UI never has to invent a percentage.
"""
import json
from pathlib import Path
import unittest

from sciencepdf.pipeline.v4 import page_review
from sciencepdf.pipeline.v4.review_engine import ReviewEngine
from sciencepdf.pipeline.v4 import source_candidates
from sciencepdf.pipeline.v4.source_candidates import RANKS, CandidatePage, best_extents, ordered

RUNS = Path(__file__).resolve().parents[1] / 'ui-work/quality-q2f/review-runs'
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


def row(ids, score, basis):
    return dict(ids=list(ids), score=score, basis=basis, rank=RANKS[basis], bbox=[0, 0, 10, 10])


class UncomputedBases(unittest.TestCase):
    def test_native_layout_has_no_similarity_value(self):
        run, page, source = sample(DALEN, 41)
        view, _, control = ReviewEngine(run).knowledge_snapshot(page)
        rows = CandidatePage(view, control, source).candidates('d0007')
        self.assertTrue(rows)
        candidate = rows[0]
        self.assertEqual(candidate['basis'], 'native_layout')
        self.assertIsNone(candidate['score'])
        self.assertEqual(candidate['rank'], RANKS['native_layout'])

    def test_isolated_scan_mark_has_no_similarity_value(self):
        run, page, source = sample(FLETCHER, 42)
        view, _, control = ReviewEngine(run).knowledge_snapshot(page)
        rows = CandidatePage(view, control, source).candidates('d0007')
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['basis'], 'isolated_scan_mark')
        self.assertIsNone(rows[0]['score'])
        self.assertEqual(rows[0]['rank'], RANKS['isolated_scan_mark'])

    def test_computed_bases_still_carry_their_number(self):
        run, page, source = sample(DALEN, 41)
        view, _, control = ReviewEngine(run).knowledge_snapshot(page)
        page_source = CandidatePage(view, control, source)
        candidate = page_source.candidates('d0069')[0]
        self.assertEqual(candidate['basis'], 'text_similarity')
        self.assertIsInstance(candidate['score'], float)
        self.assertLessEqual(candidate['score'], 1)
        self.assertEqual(candidate['rank'], RANKS['text_similarity'])

    def test_candidates_are_json_with_null_score(self):
        run, page, source = sample(DALEN, 41)
        view, _, control = ReviewEngine(run).knowledge_snapshot(page)
        rows = CandidatePage(view, control, source).candidates('d0007')
        text = json.dumps(rows, ensure_ascii=False, allow_nan=False)
        self.assertIn('"score": null', text)


class BasisRank(unittest.TestCase):
    def test_rank_order_is_the_documented_one(self):
        self.assertLess(RANKS['native_layout'], RANKS['text_exact'])
        self.assertLess(RANKS['text_exact'], RANKS['text_similarity'])
        self.assertLess(RANKS['text_similarity'], RANKS['local_context'])
        self.assertLess(RANKS['local_context'], RANKS['isolated_scan_mark'])

    def test_ordered_uses_the_basis_rank_not_the_number(self):
        rows = [row(['c'], None, 'isolated_scan_mark'), row(['d'], .55, 'local_context'),
                row(['b'], 1.0, 'text_exact'), row(['a'], None, 'native_layout')]
        self.assertEqual([r['ids'] for r in ordered(rows)], [['a'], ['b'], ['d'], ['c']])

    def test_ordered_keeps_the_score_order_inside_one_basis(self):
        rows = [row(['a'], .50, 'text_similarity'), row(['b'], .90, 'text_similarity')]
        self.assertEqual([r['ids'] for r in ordered(rows)], [['b'], ['a']])

    def test_ranking_is_total_and_deterministic(self):
        rows = [row(['a'], None, 'native_layout'), row(['b'], None, 'native_layout')]
        self.assertEqual(ordered(rows), ordered(list(reversed(rows))))


class Extents(unittest.TestCase):
    def test_unknown_score_never_displaces_a_scored_tighter_extent(self):
        tight = row(['a'], .50, 'text_similarity')
        wide = row(['a', 'b'], None, 'text_similarity')
        self.assertEqual([r['ids'] for r in best_extents([wide, tight])], [['a']])

    def test_an_unknown_score_does_not_justify_widening(self):
        tight = row(['a'], None, 'text_similarity')
        wide = row(['a', 'b'], 1.0, 'text_exact')
        self.assertEqual([r['ids'] for r in best_extents([wide, tight])], [['a']])

    def test_a_computed_better_wide_extent_still_wins(self):
        tight = row(['a'], .40, 'text_similarity')
        wide = row(['a', 'b'], .80, 'text_similarity')
        self.assertEqual([r['ids'] for r in best_extents([wide, tight])], [['a', 'b']])

    def test_two_unknown_scores_keep_the_tighter_run(self):
        tight = row(['a'], None, 'native_layout')
        wide = row(['a', 'b'], None, 'native_layout')
        self.assertEqual([r['ids'] for r in best_extents([wide, tight])], [['a']])


class CardsExposeRank(unittest.TestCase):
    def test_every_card_candidate_carries_basis_and_rank(self):
        run, page, source = sample(DALEN, 41)
        view, snap, control = ReviewEngine(run).knowledge_snapshot(page)
        units = {u['id']: u for u in page_review.present(view, snap, control, [], source)['units']}
        seen = 0
        for unit in units.values():
            for candidate in unit['source_candidates']:
                seen += 1
                self.assertIn('basis', candidate)
                self.assertEqual(candidate['rank'], RANKS[candidate['basis']])
                if candidate['basis'] in ('native_layout', 'isolated_scan_mark'):
                    self.assertIsNone(candidate['score'])
                else:
                    self.assertIsInstance(candidate['score'], float)
        self.assertGreater(seen, 0)


if __name__ == '__main__':
    unittest.main()
