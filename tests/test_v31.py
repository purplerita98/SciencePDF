import json
import unittest
from pathlib import Path

from sciencepdf.review.core import review
from legacy.v3.sciencepdf_v3 import semantics
from legacy.v3.sciencepdf_v3 import spancheck as sc
from test_v3 import fixture


def row(bid='b1', old='First', new='F irst', kind='spacing'):
    return dict(block_id=bid, error_type=kind, original_span=old, suggested_span=new,
                reason='fixture', uncertainty='high')


class SpanChecks(unittest.TestCase):
    def setUp(self):
        self.data = fixture()
        self.binding = {'physical': 1}

    def test_context_and_offsets(self):
        text = '∞ Whatthatmeansisthis: suppose we have a problem.'
        patch = sc.plan(text, 'Whatthatmeansisthis', 'What that means is this', 'spacing')
        self.assertEqual(patch['start'], 2)
        self.assertEqual(sc.replay(text, patch), '∞ What that means is this: suppose we have a problem.')
        with self.assertRaises(ValueError):
            sc.replay(text + '!', patch)

    def test_reject_ambiguous_overlapping_and_lossy(self):
        for args in [('aaa test','aa','a a','spacing'), ('xy xy','xy','x y','spacing'),
                     ('some sentence','unknown','x','glyph'), ('some sentence','some sentence','some','glyph'),
                     ('whatnext: suffix','whatnext:','what next','spacing'), ('prefix xyz suffix','xyz','x','glyph')]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                sc.plan(*args)

    def test_diagnosis_layout_and_math_independent(self):
        notes = [row(new=None), row('b0',None,None,'chapter_number'), row('b3','x²','x^{2}','math'),
                 row('b0','Title','Other','page_number')]
        out = sc.evaluate({'binding':self.binding,'findings':notes},self.binding,self.data)
        self.assertEqual([r['patch_status'] for r in out['findings']], ['diagnosis','diagnosis','preview','rejected'])
        self.assertTrue(out['findings'][2]['manual_review'])
        self.assertFalse(out['visual_verified'])

    def test_crop_and_reading_order(self):
        self.data['page']['cropbox'] = [0,30,110,150]
        out = sc.evaluate({'binding':self.binding,'findings':[row('b0',None,None,'artifact_outside_crop'),
                          row('b1','First','F irst')]},self.binding,self.data)
        self.assertEqual(out['findings'][0]['crop_relation'],'outside')
        self.assertEqual(out['findings'][1]['crop_relation'],'inside')

    def test_publication_never_replaces_previous_result(self):
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as directory:
            path = Path(directory)/'result.v31.json'
            payload = {'binding':self.binding,'findings':[row()]}
            sc.publish(path,payload,self.binding,self.data,'test')
            before = path.read_bytes()
            with self.assertRaises(FileExistsError):
                sc.publish(path,dict(payload,findings=[]),self.binding,self.data,'test')
            self.assertEqual(path.read_bytes(),before)
            self.assertEqual(len(sc.load(path,self.binding,self.data)['findings']),1)

    def test_historical_ten_not_reinterpreted_as_whole_block_patches(self):
        root = Path(__file__).resolve().parents[1]
        sidecar, = (root/'analysis/live-qwen-8081').rglob('*.v3.json')
        old = json.loads(sidecar.read_text(encoding='utf8'))
        source = old['structure']['binding']
        bundle, data = review.open_bundle(root/'artifacts'/source['document_sha256']/'p000009'/source['bundle_id'])
        history = json.loads(old['raw'])['findings']
        self.assertEqual(len(history),10)
        by_id = {b['id']:b for b in data['blocks']}
        for f in history:
            with self.subTest(block=f['block_id']):
                b = by_id[f['block_id']]
                if f['replacement'] is not None:
                    with self.assertRaises(ValueError):
                        sc.plan(b['text'],b['text'],f['replacement'],'glyph')
                else:
                    result = sc.evaluate({'binding':source,'findings':[row(b['id'],None,None,'layout')]}, source,data)
                    self.assertIsNone(result['findings'][0]['patch'])
        self.assertEqual(semantics.reconstruct(data,review.binding(bundle,data)),old['structure'])
