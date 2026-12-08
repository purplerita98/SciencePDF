"""H3.2.1 regression tests: region plausibility, list candidates, region retention."""
import unittest
from urllib.error import HTTPError

from test_h3_q2f import PAGE, Q2FFixture
from sciencepdf.pipeline.v4 import q2f


class RegionPlausibility(unittest.TestCase):
    def test_list_items_are_comparable(self):
        # M05: list entries carry their own source line and must reach the comparison.
        self.assertIn('list_item', q2f.COMPARE_KINDS)
        self.assertIn('caption', q2f.COMPARE_KINDS)


class StructureChangeKeepsRegion(Q2FFixture):
    def test_compare_is_callable_for_text_unit(self):
        result = q2f.compare(str(self.run), PAGE, 'd0003')
        self.assertEqual(result['kind'], 'paragraph')
        self.assertTrue(result['candidates'])
        self.assertEqual(result['candidates'][0]['confirmed'], False)
    def test_classification_keeps_valid_region_but_not_approval(self):
        box = [20, 20, 100, 60]
        self.edit('d0003', 'map', bbox=box, reason='Isolierter Test: Region vor Freigabe.')
        # Runde 4 trennt Vorschlag und Bestaetigung: `map` liefert `proposed`,
        # die Freigabe verlangt `confirmed`. Der Zwischenschritt gehoert zum
        # neuen Vertrag und aendert nichts an dem, was hier geprueft wird.
        self.edit('d0003', 'confirm')
        # P1c: der Zweischritt map -> confirm -> Batch ist KEINE Freigabe mehr. Eine
        # regionale Freigabe braucht einen signierten Vorschau-Beleg; ohne ihn bleibt
        # die Gruppe `confirmed` und die gebuchte Region unangetastet.
        with self.assertRaises(HTTPError) as caught:
            self.batch([dict(self.fields('d0003'), bbox=box)])
        self.assertEqual(caught.exception.code, 422)
        before = self.call(f'/api/page-review?run={self.run.name}&page={PAGE}')
        unit = next(u for u in before['units'] if u['id'] == 'd0003')
        self.assertEqual(unit['state'], 'confirmed')
        self.assertEqual(unit['source']['status'], 'manual_region')
        self.assertEqual(unit['source']['bbox'], box)
        self.edit('d0003', 'classify_unit', role='contents', level=1, target='', text=unit['text'])
        after = self.call(f'/api/page-review?run={self.run.name}&page={PAGE}')
        unit = next(u for u in after['units'] if u['id'] == 'd0003')
        self.assertEqual(unit['source']['status'], 'manual_region')
        self.assertEqual(unit['source']['bbox'], box)
        self.assertEqual(unit['state'], 'pending')
        pages = self.call(f'/api/pages?run={self.run.name}')
        group = next(g for p in pages['pages'] for g in p['groups'] if g['id'] == 'd0003')
        self.assertEqual(group['role_label'], 'Inhaltsverzeichnis')

    def test_correction_bbox_must_match_stored_region(self):
        box = [20, 20, 100, 60]
        self.edit('d0003', 'map', bbox=box, reason='Isolierter Test: Regionsbindung.')
        with self.assertRaises(HTTPError) as caught:
            self.edit('d0003', 'correct', text='CONTENTS (korrigiert)', bbox='20,20,100,60')
        self.assertEqual(caught.exception.code, 400)
        with self.assertRaises(HTTPError) as caught:
            self.edit('d0003', 'correct', text='CONTENTS (korrigiert)', bbox=[1, 2, 3, 4])
        self.assertEqual(caught.exception.code, 409)
        result = self.edit('d0003', 'correct', text='CONTENTS (korrigiert)', bbox=[20.0, 20.0, 100.0, 60.0])
        self.assertTrue(result)
        after = self.call(f'/api/page-review?run={self.run.name}&page={PAGE}')
        unit = next(u for u in after['units'] if u['id'] == 'd0003')
        self.assertEqual(unit['text'], 'CONTENTS (korrigiert)')
        self.assertEqual(unit['source']['bbox'], box)
        self.assertEqual(unit['state'], 'confirmed')


if __name__ == '__main__':
    unittest.main()
