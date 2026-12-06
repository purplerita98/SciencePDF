"""Small geometry regressions without a PDF, external process or live store."""
from copy import deepcopy
import unittest

from PIL import Image, ImageDraw
from sciencepdf.pipeline.v4.scan_geometry import scan_square
from sciencepdf.pipeline.v4.source_candidates import MARGIN_FAR, MARGIN_SHARE, CandidatePage, in_margin


def fixture(rows, draft, kind='paragraph'):
    ref = dict(physical=1, bundle_id='b'*64, document_sha256='d'*64, render_sha256='a'*64)
    render = dict(size_px=[500, 700], sha256=ref['render_sha256'])
    blocks = [dict(id=f'b{i}', kind='text', text=text, method='tesseract:tsv-line')
              for i, (text, _) in enumerate(rows)]
    geometry = [dict(block_id=b['id'], kind='text', bbox=box, coordinate_space='render_px', page_ref=ref.copy())
                for b, (_, box) in zip(blocks, rows)]
    nodes = [dict(id='draft', kind=kind, text=draft, line_range=[1, 1])]
    view = dict(reviewable=True, page='p000001', size_px=render['size_px'], image_sha256=render['sha256'],
                groups=[], nodes=nodes)
    control = dict(page_ref=ref.copy(), render_bound=True, geometry=geometry, nodes=nodes)
    source = dict(page=dict(physical=1, rotation=0, route='ocr', render=render),
                  bundle_id=ref['bundle_id'], document=dict(sha256=ref['document_sha256']), blocks=blocks)
    return view, control, source


class Boundaries(unittest.TestCase):
    def test_partial_binding_is_not_evidence(self):
        args = fixture([('Example sentence', [25, 20, 210, 40])], 'Example sentence')
        for mutate in (lambda v,c,s: c.pop('render_bound'),
                       lambda v,c,s: c['page_ref'].pop('bundle_id'),
                       lambda v,c,s: s['page']['render'].pop('size_px'),
                       lambda v,c,s: v.update(page='p000002'),
                       lambda v,c,s: c['geometry'][0]['page_ref'].update(physical=2)):
            fresh = deepcopy(args)
            mutate(*fresh)
            self.assertFalse(CandidatePage(*fresh).candidates('draft'))

    def test_exact_multiline_does_not_cross_columns_or_visible_break(self):
        for box in ([270, 42, 480, 62], [55, 42, 260, 62], [25, 54, 245, 74]):
            with self.subTest(box=box):
                args = fixture([('The first clause', [25, 20, 215, 40]), ('keeps going', box)],
                               'The first clause keeps going')
                self.assertFalse(any(len(c['segments']) > 1 for c in CandidatePage(*args).candidates('draft')))

    def test_exact_multiline_keeps_individual_boxes_and_source_order(self):
        top = [25, 20, 215, 40]
        bottom = [25, 43, 180, 63]
        args = fixture([('keeps going', bottom), ('The first clause', top)], 'The first clause keeps going')
        rows = CandidatePage(*args).candidates('draft')
        self.assertEqual(len(rows), 1)
        self.assertEqual([p['bbox'] for p in rows[0]['segments']], [top, bottom])
        self.assertEqual(rows[0]['ids'], ['b1', 'b0'])
        self.assertFalse(rows[0]['confirmed'])

    def test_hollow_mark_requires_sides_and_isolation(self):
        for shape in ('square', 'filled', 'horizontal', 'attached', 'oval'):
            with self.subTest(shape=shape):
                im = Image.new('L', (500, 700), 255)
                draw = ImageDraw.Draw(im)
                box = (425, 104, 440, 119)
                if shape == 'oval':
                    draw.ellipse(box, outline=0)
                elif shape == 'horizontal':
                    draw.line((425, 104, 440, 104), fill=0)
                    draw.line((425, 119, 440, 119), fill=0)
                else:
                    draw.rectangle(box, outline=0, fill=0 if shape == 'filled' else None)
                if shape == 'attached':
                    draw.line((405, 110, 425, 110), fill=0)
                self.assertEqual(scan_square(im, (100, 95, 441, 128)),
                                 (425, 104, 441, 120) if shape == 'square' else None)


class MarginBand(unittest.TestCase):
    """The margin band is one constant, and its far edge is inclusive on the bit."""

    def test_centre_exactly_on_the_far_edge_is_still_margin(self):
        # .82 is not 1 - .18 in binary: the literal keeps a header on the border inside.
        self.assertTrue(in_margin([0, 1640, 10, 1640], 2000))
        self.assertTrue(in_margin([0, 20, 10, 20], 2000))
        self.assertFalse(in_margin([0, 1000, 10, 1000], 2000))

    def test_band_is_a_single_constant(self):
        self.assertEqual((MARGIN_SHARE, MARGIN_FAR), (.18, .82))
