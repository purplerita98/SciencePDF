"""Independent expectations from the original Poppler render, not the OCR draft."""
import json
from pathlib import Path
import unittest

from sciencepdf.pipeline.v4 import derivation

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / 'ui-work/quality-q2f/review-runs/43da163a76cf4ac19ec8cb724a701415'


def read(path):
    return json.loads(path.read_bytes())


def crop(n, box, run=RUN):
    key = f'p{n:06}'
    data = read(run / key / 'source/page.json')
    return derivation.extract(read(run/'document.json'), data, n,
                              data['page']['render']['sha256'], box)


class OriginalDerivations(unittest.TestCase):
    def test_two_reported_originals(self):
        a = crop(41, [548,131,575,202]); b = crop(41,[127,194,172,291])
        self.assertEqual(a['rows'], ['ψ','𝒟','ϕ'])
        self.assertEqual(a['bars'], [])
        self.assertEqual(a['latex'], r'\substack{\psi \\ \mathcal{D} \\ \varphi}')
        self.assertEqual(b['rows'], ['[ψ]','𝒟','ϕ','σ'])
        self.assertEqual(len(b['bars']),1)
        self.assertEqual(b['latex'], r'\infer{\substack{[\psi] \\ \mathcal{D} \\ \varphi}}{\sigma}{}')

    def test_rule_labels_and_side_by_side_not_merged(self):
        left=crop(41,[385,1126,503,1334]); right=crop(41,[570,1126,707,1334])
        for item, last in [(left,'¬ϕ'),(right,'ϕ')]:
            self.assertEqual(len(item['bars']),1)
            self.assertEqual(item['rows'][-1],last)
        self.assertIn('RAA', right['latex'])
        self.assertIsNone(crop(41,[385,1126,707,1334])['latex'])

    def test_nested_original_keeps_all_rule_geometry_without_guessing_a_tree(self):
        x=crop(40,[124,137,968,481])
        self.assertGreater(len(x['bars']),4)
        self.assertIsNone(x['latex'])
        self.assertFalse(x['verified'])

    def test_following_page_implication_introduction(self):
        x=crop(42,[370,568,429,670])
        self.assertEqual(x['rows'],['[ϕ]','𝒟','ψ','ϕ→ψ'])
        self.assertEqual(len(x['bars']),1)
        self.assertEqual(x['latex'],r'\infer{\substack{[\varphi] \\ \mathcal{D} \\ \psi}}{\varphi\to\psi}{}')

    def test_source_binding_and_clipping(self):
        with self.assertRaises(ValueError):
            derivation.extract(read(RUN/'document.json'),read(RUN/'p000041/source/page.json'),41,'0'*64,[127,194,172,291])
        with self.assertRaises(ValueError):
            crop(41,[145,194,172,291])

    def test_no_fraction_rewrite_without_geometric_evidence(self):
        self.assertIsNone(derivation.simple_latex(['1','2'],[1],''))
        self.assertTrue(derivation.risk(r'If $\frac{A}{B}$ is a derivation, then ...'))
        self.assertFalse(derivation.risk(r'The ratio is $\frac{1}{2}$.'))
