import copy
import hashlib
import json
import struct
import unittest
import zlib

from sciencepdf.pipeline.v4.control import analyze


def png(width=200, height=100):
    def chunk(kind, data):
        return (struct.pack('>I', len(data)) + kind + data
                + struct.pack('>I', zlib.crc32(kind + data)))
    return (b'\x89PNG\r\n\x1a\n'
            + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 0, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(bytes((width + 1) * height)))
            + chunk(b'IEND', b''))


IMAGE = png()


def page(*blocks, **meta):
    return dict(document={'sha256': 'document'}, bundle_id='bundle',
                page=dict(physical=7, cropbox=[10, 20, 110, 70], rotation=0,
                          render=dict(size_px=[200, 100], sha256=hashlib.sha256(IMAGE).hexdigest()),
                          **meta), blocks=list(blocks))


def native(identifier, text='', **extra):
    return dict(dict(id=identifier, kind='text', text=text, bbox=[15, 25, 60, 30],
                     coordinate_space='pdfplumber_pt', origin='automatic_extraction',
                     method='pdfplumber:text-line', warnings=[]), **extra)


def hints(result, kind):
    return [h for h in result['hints'] if h['type'] == kind]


class ControlTest(unittest.TestCase):
    def test_page_binding_hierarchy_and_no_inferred_coordinates(self):
        data = page(native('n', 'The measured signal remains stable.'))
        original = copy.deepcopy(data)
        draft = ('# Results\n\n## First trial\nThe measured signal remains stable. Inline $x+1$.\n\n'
                 '| Name | Value |\n| --- | --- |\n| Alpha | $y$ |')
        result = analyze(data, IMAGE, draft)
        self.assertEqual(result, analyze(data, IMAGE, draft))
        self.assertEqual(data, original)
        json.dumps(result, allow_nan=False)
        self.assertEqual(result['size_px'], [200, 100])
        self.assertEqual(result['page_ref']['physical'], 7)
        nodes = result['nodes']
        by_id = {n['id']: n for n in nodes}
        self.assertEqual(len(by_id), len(nodes))
        for n in nodes:
            self.assertIsNone(n['bbox'])
            self.assertEqual(n['page_ref'], result['page_ref'])
            if n['parent_id'] is not None:
                self.assertIn(n['id'], by_id[n['parent_id']]['children'])
        self.assertEqual([by_id[n['parent_id']]['kind'] for n in nodes if n['kind'] == 'inline_math'],
                         ['paragraph', 'table_cell'])
        headings = [n for n in nodes if n['kind'] == 'heading']
        self.assertEqual(headings[1]['parent_id'], headings[0]['id'])
        self.assertEqual(result['geometry'][0]['bbox'], [10, 10, 100, 20])
        self.assertEqual(result['anchors'][0]['status'], 'matched')

    def test_native_order_missing_ambiguous_and_model_exclusion(self):
        a = 'The measured signal remains stable.'
        b = 'Another independent observation followed.'
        c = 'This separate observation is missing.'
        d = 'The sample contains repeating text.'
        result = analyze(page(native('a', a), native('b', b), native('c', c), native('d', d),
                              native('x', 'A model annotation cannot be evidence.', origin='model_interpretation'),
                              native('y', 'Tesseract is not native evidence.', method='tesseract:tsv-line')),
                         IMAGE, f'{b}\n\n{a}\n\n{d}\n\n{d}')
        self.assertEqual([a['status'] for a in result['anchors']], ['matched', 'matched', 'missing', 'ambiguous'])
        self.assertTrue(hints(result, 'reading_order'))
        self.assertEqual(hints(result, 'native_anchor_missing')[0]['bbox'], [10, 10, 100, 20])
        self.assertTrue(hints(result, 'draft_repeat'))
        collision = analyze(page(native('a', a), native('b', a)), IMAGE, a)
        self.assertEqual([x['status'] for x in collision['anchors']], ['ambiguous', 'ambiguous'])

    def test_equation_tags_truncation_and_repeat(self):
        draft = ('$$x=2\\tag{2.2}$$\n\n\\[ x=2 \\]\n\n$$x=2\\tag{2.2}$$\n\n'
                 'See (8.8) for context.\n\n$$ y = \\frac{1}{')
        result = analyze(page(native('tag', 'x = 1 (2.1)'), native('cite', 'See discussion (8.8)')),
                         IMAGE, draft)
        self.assertEqual(result['equation_tags'], {'native': ['2.1'], 'draft': ['2.2', '2.2']})
        for kind in ('equation_tag_missing', 'equation_tag_unmatched', 'equation_tag_repeat',
                     'formula_incomplete', 'formula_repeat'):
            self.assertTrue(hints(result, kind), kind)
        self.assertTrue(all(h['bbox'] is None for h in hints(result, 'formula_incomplete')))
        scan = analyze(page(), IMAGE, '$$x=2\\tag{2.2}$$')
        self.assertFalse(hints(scan, 'equation_tag_unmatched'))
        self.assertTrue(hints(scan, 'uncertainty'))

    def test_table_geometry_shape_not_cell_alignment(self):
        grid = native('t', kind='table', method='pdfplumber:line-grid',
                      rows=[['a', 'b'], ['', None]],
                      cells=[[[15, 25, 25, 27], [25, 25, 35, 27]], [[15, 27, 25, 30], None]])
        result = analyze(page(grid), IMAGE, '<table><tr><td>a</td><td>b</td></tr></table>')
        [hint] = hints(result, 'table_shape_mismatch')
        self.assertEqual(hint['bbox'], [10, 10, 100, 20])
        self.assertEqual(result['geometry'][0]['cell_bboxes'][0][0], [10, 10, 30, 14])
        self.assertIsNone(result['geometry'][0]['cell_bboxes'][1][1])
        self.assertTrue(all(n['bbox'] is None for n in result['nodes']))
        latex = analyze(page(grid), IMAGE, '$$\\begin{array}{cc} a & b \\\\ c & d \\end{array}$$')
        self.assertFalse(hints(latex, 'table_shape_mismatch'))
        self.assertEqual([n['shape']['row_widths'] for n in latex['nodes'] if n['kind'] == 'table'], [[2, 2]])
        ambiguous = analyze(page(grid, dict(grid, id='t2')), IMAGE, '| A | B |\n| --- | --- |')
        self.assertFalse(hints(ambiguous, 'table_shape_mismatch'))
        self.assertTrue(hints(ambiguous, 'table_alignment_uncertain'))

    def test_untrusted_render_or_rotation_suppresses_overlay(self):
        data = page(native('pt', 'A sentence long enough to anchor.'))
        for image in (png(300, 100), IMAGE[:-1] + bytes([IMAGE[-1] ^ 1]), b'not a png'):
            result = analyze(data, image, '')
            self.assertIsNone(result['geometry'][0]['bbox'])
            self.assertTrue(hints(result, 'render_binding'))
        data['page']['rotation'] = 90
        self.assertIsNone(analyze(data, IMAGE, '')['geometry'][0]['bbox'])
        self.assertTrue(hints(analyze(data, IMAGE, ''), 'geometry_unavailable'))

    def test_fences_currency_and_escaped_delimiters_not_math(self):
        result = analyze(page(), IMAGE, '```latex\n$$broken\n```\n\nIt costs $5 and $10, not \\$100.')
        self.assertFalse(hints(result, 'formula_incomplete'))
        self.assertNotIn('inline_math', {n['kind'] for n in result['nodes']})

    def test_balanced_display_and_anchored_printed_tag(self):
        draft = ('\\begin{equation}\nx=1\\tag{2.1}\n\\end{equation}\n\n'
                 '$$\ny=2 (2.2)\n$$\n\n\\[ z=3 \\] (2.3)')
        result = analyze(page(), IMAGE, draft)
        self.assertEqual(result['equation_tags']['draft'], ['2.1', '2.2', '2.3'])
        self.assertFalse(hints(result, 'formula_incomplete'))

    def test_partial_inline_formula_remains_page_local(self):
        result = analyze(page(), IMAGE, 'The result is \\(x+1\n\n# Next')
        [hint] = hints(result, 'formula_incomplete')
        self.assertIsNone(hint['bbox'])
        [math] = [n for n in result['nodes'] if n['kind'] == 'inline_math']
        self.assertTrue(math['incomplete'])
        self.assertEqual(math['line_range'], [1, 1])


if __name__ == '__main__':
    unittest.main()
