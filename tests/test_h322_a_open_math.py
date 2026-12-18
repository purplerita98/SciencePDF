"""Runde 2, Befunde 4 und 5: layout-only math stays open; the parent stays a proposal.

Both checks are server-side contract checks. The payload marks a proposal as unconfirmed;
the card rendering belongs to package B.
"""
import copy
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from sciencepdf.pipeline.v4 import page_review, q2f
from sciencepdf.pipeline.v4.review_engine import ReviewEngine

RUNS = Path(__file__).resolve().parents[1] / 'ui-work/quality-q2f/review-runs'
DALEN = '43da163a76cf4ac19ec8cb724a701415'
LANG = '02ea306d31f9498695ef6a1fd2a1781b'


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


def units(run, page, source, clear_parent=None):
    view, snap, ctl = ReviewEngine(run).knowledge_snapshot(page)
    if clear_parent is not None:
        # Die Live-Journalage darf fuer die mittlere Teilaufgabe laengst einen
        # menschlich bestaetigten Parent tragen; der Vorschlagsvertrag wird auf
        # demselben Seitenzustand ohne diesen gespeicherten Link geprueft.
        ctl = copy.deepcopy(ctl)
        for node in ctl['nodes']:
            if node['id'] == clear_parent:
                node.pop('role_parent', None)
    return view, snap, ctl, {u['id']: u for u in page_review.present(view, snap, ctl, [], source)['units']}


class LayoutOnlyMath(unittest.TestCase):
    """A schema the layout check cannot find must not be replaced by prose similarity."""

    def bare(self, run, page, source):
        """The same page without the stored manual region (no migration, no write)."""
        view, snap, ctl = ReviewEngine(run).knowledge_snapshot(page)
        bare = copy.deepcopy(view)
        for group in bare['groups']:
            group.pop('source', None)
        return bare, snap, ctl

    def test_fraction_without_anchor_is_open_instead_of_prose(self):
        run, page, source = sample(DALEN, 41)
        view, snap, ctl = self.bare(run, page, source)
        with patch.object(ReviewEngine, 'knowledge_snapshot', return_value=(view, snap, ctl)):
            for ident in ('d0007', 'd0009'):
                with self.subTest(ident=ident):
                    result = q2f.compare(run, page, ident)
                    self.assertEqual(result['candidates'], [])
                    self.assertEqual(result['source_candidates_open'], 'kein belegter Layoutausschnitt')
                    self.assertNotIn('b0007', json.dumps(result['candidates']))
            cards = {u['id']: u for u in page_review.present(view, snap, ctl, [], source)['units']}
            self.assertEqual(cards['d0007']['source_candidates'], [])
            self.assertEqual(cards['d0007']['source_candidates_open'], 'kein belegter Layoutausschnitt')

    def test_stored_region_keeps_the_layout_candidate(self):
        run, page, source = sample(DALEN, 41)
        view, snap, ctl, cards = units(run, page, source)
        candidate = q2f.compare(run, page, 'd0007')['candidates'][0]
        self.assertEqual(candidate['basis'], 'native_layout')
        self.assertIsNone(q2f.compare(run, page, 'd0007')['source_candidates_open'])
        self.assertIsNone(cards['d0007']['source_candidates_open'])
        self.assertEqual(cards['d0007']['source_candidates'][0], candidate)

    def test_plain_prose_is_not_marked_open(self):
        run, page, source = sample(DALEN, 41)
        view, snap, ctl, cards = units(run, page, source)
        self.assertTrue(cards['d0002']['source_candidates'])
        self.assertIsNone(cards['d0002']['source_candidates_open'])
        self.assertIsNone(q2f.compare(run, page, 'd0002')['source_candidates_open'])


class ParentProposal(unittest.TestCase):
    """Befund 4: the middle subtask gets a proposal, never a parent."""

    def test_middle_subtask_proposal_is_marked_unconfirmed(self):
        run, page, source = sample(LANG, 55)
        view, snap, ctl, cards = units(run, page, source, clear_parent='d0011')
        middle = cards['d0011']
        self.assertIsNone(middle['parent'])
        self.assertEqual(middle['proposed_parent'], 'd0007')
        self.assertIs(middle['proposed_parent_confirmed'], False)
        self.assertEqual(middle['parent_context']['confirmed'], False)
        self.assertEqual(middle['parent_context']['basis'], 'bracketed_subtask')
        ids = middle['parent_context']['block_ids']
        self.assertEqual(len(ids), 3)
        self.assertEqual(len(set(ids)), 3, 'stem, letter and end line are distinct')
        # The proposal is not a stored hierarchy: the neighbouring subtask keeps its own parent.
        self.assertTrue(all(u['parent'] is None for u in cards.values() if u['id'] == 'd0011'))

    def test_proposal_is_not_a_stored_parent(self):
        run, page, source = sample(LANG, 55)
        view, snap, ctl, cards = units(run, page, source, clear_parent='d0011')
        self.assertEqual(cards['d0011']['proposed_parent'], 'd0007')
        # The isolated control carries no role_parent for the middle subtask.
        node = next(n for n in ctl['nodes'] if n['id'] == 'd0011')
        self.assertIsNone(node.get('role_parent'))
        # A unit without proposal carries no confirmation flag at all.
        self.assertIsNone(cards['d0009']['proposed_parent_confirmed'])


if __name__ == '__main__':
    unittest.main()
