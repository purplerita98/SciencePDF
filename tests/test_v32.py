import unittest
from pathlib import Path
from sciencepdf.review.core import review
from legacy.v3.sciencepdf_v3 import mathregions as m

ROOT=Path(__file__).resolve().parents[1]

class MathRegions(unittest.TestCase):
    def test_real_fragment_groups(self):
        for page, groups in [(12,[{'b0034','b0035','b0036'}]),(18,[{'b0005','b0006','b0007','b0008'},{'b0011','b0012','b0013'},{'b0019','b0020','b0021'},{'b0047','b0048','b0049','b0050','b0051','b0052','b0053'}])]:
            b,d=review.open_bundle(next((ROOT/'artifacts').glob(f'*/p{page:06d}/*/page.json')).parent)
            regions=m.detect(d,review.binding(b,d))
            for group in groups:
                with self.subTest(page=page,group=group):
                    self.assertTrue(any(group==set(r['source_block_ids']) for r in regions), [r['source_block_ids'] for r in regions])

    def test_validation_and_rendering(self):
        with self.assertRaises(ValueError): m.parse('{"latex":"x","region_id":"wrong"}', 'right')
        self.assertEqual(m.syntax(r'\frac{x}{1-x-x^2}')[0],'renderable')
        self.assertEqual(m.syntax(r'\input{other}')[0],'invalid')
        self.assertEqual(m.syntax(r'\frac{x')[0],'invalid')

    def test_symbolic_separate(self):
        self.assertEqual(m.symbolic('(x+1)^2=x^2+2*x+1')['status'],'equivalent')
        self.assertEqual(m.symbolic('x=x+1')['status'],'not_identity')
        self.assertEqual(m.symbolic('x/x=1')['status'],'inconclusive')
        self.assertEqual(m.symbolic(r'A=\sum_{n}x^n')['status'],'inconclusive')
