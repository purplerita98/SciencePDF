import unittest
from pathlib import Path
from legacy.v33.sciencepdf_v33 import native, response
from sciencepdf.review.core.review import open_bundle, binding

ROOT=Path(__file__).resolve().parents[1]

class Quality(unittest.TestCase):
    def test_fenced_json_no_semantic_repair(self):
        self.assertEqual(response.parse('```json\n{"latex":"x"}\n```'),'x')
        for raw in ['before {"latex":"x"}', '{"latex":"x","latex":"y"}', '{"latex":null}', '{"latex":"\\q"}']:
            with self.assertRaises(ValueError): response.parse(raw)

    def test_validator_separates_whitelist_preview(self):
        self.assertEqual(response.validate(r'\binom{n}{j}')[0],'renderable')
        self.assertEqual(response.validate(r'\frac{x}')[0],'invalid')
        self.assertEqual(response.validate(r'\input{a}')[0],'unsupported')
        self.assertEqual(response.validate(r'{x})=1')[0],'invalid')

    def test_real_added_regions(self):
        for number,kind,ids in [(19,'display',{'b0008','b0009','b0010','b0011'}), (12,'inline',{'b0016','b0018','b0019'}), (12,'derivation',{'b0043','b0046','b0049'})]:
            import json
            manifest=ROOT/'benchmark_v32/run1'/f'W{number}'/'page.json'
            b,d=open_bundle(ROOT/json.loads(manifest.read_text(encoding='utf8'))['bundle'])
            rows=native.detect(d,binding(b,d))
            self.assertTrue(any(r['kind']==kind and ids<=set(r['source_block_ids']) for r in rows),(number,kind))
