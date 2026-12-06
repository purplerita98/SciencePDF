import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sciencepdf.extraction.core.store import digest, key
from legacy.v3.sciencepdf_v3 import semantics, preflight
from sciencepdf.review.core import review
from sciencepdf.review.core.server import state_with_analysis


def fixture():
    texts = [('Title', [10,10,55,26]), ('First line', [10,42,95,50]),
             ('continued.', [10,53,90,61]), ('∑ x² ≥ α (2)', [25,72,85,81]),
             ('Definition 1. A set.', [10,92,95,100]), ('• one', [10,110,60,118])]
    blocks = [dict(id=f'b{i}', kind='text', text=text, bbox=box, coordinate_space='pdfplumber_pt',
                   warnings=[], origin='automatic_extraction', method='fixture', verification={'machine': [], 'visual': False})
              for i,(text,box) in enumerate(texts)]
    return dict(bundle_id='a'*64, document={'sha256':'b'*64}, blocks=blocks,
                page=dict(physical=1, cropbox=[0,0,110,150], rotation=0,
                          uri='file:///fixture.pdf#page=1', printed={'value': None}, warnings=[],
                          render={'sha256':'c'*64, 'size_px':[110,150], 'dpi':180}))


class V3(unittest.TestCase):
    def setUp(self):
        self.data = fixture()
        self.source = dict(bundle_id='a'*64, document_sha256='b'*64, physical=1,
                           render_sha256='c'*64, page_json_sha256='d'*64)
        self.structure = semantics.reconstruct(self.data, self.source)

    def test_structure_order_exact_formula_and_provenance(self):
        before = key(self.data)
        units = self.structure['units']
        self.assertEqual([x['kind'] for x in units], ['heading','paragraph','formula_candidate','definition','list_item'])
        self.assertEqual(units[1]['block_ids'], ['b1','b2'])
        self.assertEqual(units[2]['text'], '∑ x² ≥ α (2)')
        self.assertTrue(units[2]['manual_review'])
        self.assertEqual([i for x in units for i in x['block_ids']], [f'b{i}' for i in range(6)])
        self.assertEqual(units[2]['regions'][0]['bbox'], [25,72,85,81])
        self.assertEqual(before, key(self.data))

    def test_column_order_does_not_interleave(self):
        self.data['blocks'] = [dict(self.data['blocks'][0], id=str(i), text='line.', bbox=box)
                               for i,box in enumerate([[5,10,42,18],[62,10,104,18],[5,21,43,29],[62,21,104,29]])]
        s = semantics.reconstruct(self.data, self.source)
        self.assertEqual(s['reading_order'], ['0','2','1','3'])
        self.assertIn('columns_inferred', s['warnings'])

    def finding(self, replacement='x²'):
        return dict(category='formula', block_id='b3', region=self.structure['units'][2]['regions'][0],
                    explanation='Check exponent', replacement=replacement, uncertainty='high')

    def response(self, *findings):
        return json.dumps(dict(binding=self.source, findings=findings))

    def test_reject_invalid_and_manipulated(self):
        for raw in ('not JSON', '{}', self.response(dict(self.finding(), verified=True)),
                    self.response(dict(self.finding(), region=dict(self.finding()['region'], bbox=[0,0,1,1]))),
                    json.dumps(dict(binding=dict(self.source, physical=2), findings=[]))):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                preflight.validate(raw,self.structure)

    def test_prompt_contains_complete_response_template(self):
        prompt = preflight.make_prompt(self.structure, self.data)
        template = json.dumps({'binding':self.source,'findings':[]})
        self.assertIn(template, prompt)
        self.assertIn(', '.join(sorted(preflight.CATEGORIES)), prompt)

    def test_block_id_resolves_to_original_region(self):
        row = self.finding()
        original = row.pop('region')
        result = preflight.validate(self.response(row), self.structure)
        self.assertEqual(result['findings'][0]['region'], original)
        self.assertFalse(result['visual_verified'])
        with self.assertRaises(ValueError):
            preflight.validate(self.response(dict(row, block_id='not-on-page')), self.structure)
        with self.assertRaises(ValueError):
            preflight.validate(self.response(dict(row, block_id=None, category='missing')), self.structure)
        missing = dict(row, block_id=None, category='missing',
                       region={'coordinate_space':'render_normalized','bbox':[.1,.2,.3,.4]})
        self.assertEqual(preflight.validate(self.response(missing), self.structure)['findings'][0]['region'], missing['region'])

    def test_conflicting_proposals_are_kept_but_flagged(self):
        result=preflight.validate(self.response(self.finding(),self.finding('x³')), self.structure)
        self.assertEqual(result['conflicting_block_ids'], ['b3'])
        self.assertEqual(len(result['findings']),2)
        self.assertFalse(result['visual_verified'])

    def test_offline_and_errors(self):
        self.assertIsNone(preflight.Adapter.from_env({}))
        with self.assertRaises(ValueError):
            preflight.Adapter.from_env({'SCIENCEPDF_MODEL':'one'})
        adapter = preflight.Adapter('https://example.invalid/v1/chat/completions','one','token')
        with patch('legacy.v3.sciencepdf_v3.preflight.urlopen', side_effect=TimeoutError):
            with self.assertRaisesRegex(RuntimeError,'Modellaufruf'):
                adapter.complete('prompt', b'png')
        for raw in (b'{}', b'{"choices": []}'):
            with patch('legacy.v3.sciencepdf_v3.preflight.urlopen') as http:
                http.return_value.__enter__.return_value.read.return_value = raw
                with self.assertRaisesRegex(RuntimeError,'Modellantwort'):
                    adapter.complete('prompt', b'png')

    def test_review_history_unchanged_and_model_not_exported(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); bundle=root/'bundle'; bundle.mkdir()
            (bundle/'page.json').write_text(json.dumps(self.data),encoding='utf-8')
            history=root/'reviews'; source=review.binding(bundle,self.data)
            review.save_decision(bundle,self.data,history,block_id='b0',status='approved',reviewer='T',visual_confirmed=True,expected_revision=0)
            rpath=review.review_path(history,source); before=digest(rpath)
            structure=semantics.reconstruct(self.data,source)
            model_raw=json.dumps(dict(binding=source,findings=[self.finding()]))
            preflight.publish(root/'analysis',bundle,structure,raw=model_raw,model='fixture')
            state=state_with_analysis(bundle,self.data,history,root/'analysis')
            self.assertEqual(state['ai']['status'],'model_result')
            self.assertEqual(state['progress']['resolved'],1)
            self.assertEqual([x['text'] for x in review.verified_rows(bundle,self.data,history)], ['Title'])
            self.assertEqual(digest(rpath),before)
            self.assertEqual(len(review.load_state(history,source,self.data)['history']),1)
