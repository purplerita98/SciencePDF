"""Runde 2, Befund 1: geometry establishes a run, text similarity scores it.

Real pages stay read-only; the synthetic fixtures pin the rule itself, not an id.
"""
import json
from pathlib import Path
import unittest

from sciencepdf.pipeline.v4 import q2f
from sciencepdf.pipeline.v4.source_candidates import CandidatePage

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


def fixture(rows, draft, kind='paragraph'):
    """A bound page with OCR lines; no PDF, no external process."""
    ref = dict(physical=1, bundle_id='b' * 64, document_sha256='d' * 64, render_sha256='a' * 64)
    render = dict(size_px=[500, 700], sha256=ref['render_sha256'])
    blocks = [dict(id=f'b{i}', kind='text', text=text, method='tesseract:tsv-line')
              for i, (text, _) in enumerate(rows)]
    geometry = [dict(block_id=b['id'], kind='text', bbox=box, coordinate_space='render_px',
                     page_ref=ref.copy()) for b, (_, box) in zip(blocks, rows)]
    nodes = [dict(id='draft', kind=kind, text=draft, line_range=[1, 1])]
    view = dict(reviewable=True, page='p000001', size_px=render['size_px'],
                image_sha256=render['sha256'], groups=[], nodes=nodes)
    control = dict(page_ref=ref.copy(), render_bound=True, geometry=geometry, nodes=nodes)
    source = dict(page=dict(physical=1, rotation=0, route='ocr', render=render),
                  bundle_id=ref['bundle_id'], document=dict(sha256=ref['document_sha256']), blocks=blocks)
    return view, control, source


class ContinuationRule(unittest.TestCase):
    """The rule, not the sample: indentation only starts a run, a column is never skipped."""

    def test_indented_first_line_starts_a_run(self):
        top = [55, 20, 445, 40]
        below = [25, 43, 400, 63]
        args = fixture([('The first clause', top), ('keeps going here', below)],
                       'The first clause keeps going here')
        rows = CandidatePage(*args).candidates('draft')
        self.assertEqual([c['ids'] for c in rows], [['b0', 'b1']])
        self.assertEqual(rows[0]['score'], 1)
        self.assertEqual([p['bbox'] for p in rows[0]['segments']], [top, below])

    def test_second_line_may_not_be_set_in(self):
        # Only the run's first line is a paragraph indent; a later shift is another column.
        boxes = ([25, 20, 445, 40], [55, 43, 445, 63], [85, 66, 445, 86])
        args = fixture([('The first clause', boxes[0]), ('keeps going here', boxes[1]),
                        ('and ends now', boxes[2])], 'The first clause keeps going here and ends now')
        self.assertFalse(any(len(c['ids']) > 1 for c in CandidatePage(*args).candidates('draft')))

    def test_column_step_is_not_a_continuation(self):
        args = fixture([('The first clause', [25, 20, 215, 40]), ('keeps going', [270, 43, 480, 63])],
                       'The first clause keeps going')
        self.assertFalse(any(len(c['ids']) > 1 for c in CandidatePage(*args).candidates('draft')))

    def test_unneeded_neighbour_cannot_improve_the_extent(self):
        args = fixture([('Alpha beta gamma delta', [25, 20, 215, 40]), ('and more', [25, 43, 215, 63])],
                       'Alpha beta gamma delta')
        rows = CandidatePage(*args).candidates('draft')
        self.assertEqual([c['ids'] for c in rows], [['b0']])
        self.assertEqual(rows[0]['score'], 1)

    def test_extra_line_cannot_raise_the_score(self):
        # Same draft, but the second line belongs to the text: the full run explains it better.
        args = fixture([('Alpha beta gamma', [25, 20, 215, 40]), ('delta epsilon', [25, 43, 215, 63])],
                       'Alpha beta gamma delta epsilon')
        rows = CandidatePage(*args).candidates('draft')
        self.assertEqual([c['ids'] for c in rows], [['b0', 'b1']])

    def test_single_line_similarity_threshold_is_unchanged(self):
        import difflib
        from sciencepdf.pipeline.v4.source_candidates import normalized
        draft = 'completely different wording'
        line = 'quite unlike the draft'
        ratio = difflib.SequenceMatcher(None, normalized(draft), normalized(line), autojunk=False).ratio()
        self.assertLess(ratio, .35)
        args = fixture([(line, [25, 20, 215, 40])], draft)
        self.assertEqual(CandidatePage(*args).candidates('draft'), [])


class ExistingRuns(unittest.TestCase):
    """Runs that round 1 lost although the page carries them."""

    def assert_run(self, run, page, ident, ids, floor):
        rows = q2f.compare(run, page, ident)['candidates']
        self.assertTrue(rows, ident)
        best = rows[0]
        self.assertEqual(best['ids'], ids, ident)
        self.assertGreaterEqual(best['score'], floor)
        self.assertLessEqual(best['score'], 1)
        self.assertFalse(best['confirmed'])
        boxes = [p['bbox'] for p in best['segments']]
        self.assertEqual(len(boxes), len(ids))
        self.assertEqual([b[1] for b in boxes], sorted(b[1] for b in boxes), 'reading order')
        for part in best['segments']:
            self.assertTrue(part['method'])
            self.assertEqual(part['physical'], int(page[1:]))
        return best

    def test_dalen_shared_definition_line_keeps_its_run(self):
        # The draft drops three glyphs the page prints; the run is still one explanation.
        run, page, _ = sample(DALEN, 41)
        best = self.assert_run(run, page, 'd0069',
                               [f'b{i:04d}' for i in range(46, 51)], .90)
        self.assertEqual(best['basis'], 'text_similarity')

    def test_fletcher_recognised_run_survives_unknown_glyphs(self):
        run, page, _ = sample(FLETCHER, 42)
        best = self.assert_run(run, page, 'd0042',
                               [f'b{i:04d}' for i in range(27, 33)], .94)
        self.assertEqual(best['basis'], 'text_similarity')

    def test_fletcher_first_line_indent_belongs_to_the_paragraph(self):
        run, page, _ = sample(FLETCHER, 40)
        best = self.assert_run(run, page, 'd0013',
                               [f'b{i:04d}' for i in range(13, 20)], .98)
        self.assertEqual(best['basis'], 'text_similarity')

    def test_dalen_two_line_run_after_indented_first_line(self):
        run, page, _ = sample(DALEN, 42)
        best = self.assert_run(run, page, 'd0031', ['b0034', 'b0035'], 1)
        self.assertEqual(best['basis'], 'text_exact')

    def test_dalen_three_line_run_keeps_reading_order(self):
        run, page, _ = sample(DALEN, 42)
        best = self.assert_run(run, page, 'd0054', ['b0046', 'b0047', 'b0048'], 1)
        self.assertEqual(best['basis'], 'text_exact')

    def test_definition_never_unions_with_the_previous_paragraph(self):
        # b0006 is the previous paragraph's last line; the vertical break keeps it out.
        run, page, _ = sample(DALEN, 42)
        rows = q2f.compare(run, page, 'd0008')['candidates']
        self.assertTrue(rows)
        self.assertEqual(rows[0]['ids'], ['b0007'])
        self.assertTrue(all('b0006' not in c['ids'] for c in rows))


if __name__ == '__main__':
    unittest.main()
