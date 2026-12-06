import hashlib
import sqlite3
import tempfile
import unittest
from pathlib import Path

from sciencepdf.knowledge.core.selector52 import Selector, Crop
from sciencepdf.knowledge.core.selector52_eval import evaluate


def node(i, text, kind='paragraph', trust='T1'):
    return dict(document='doc', version='v', page=10, node=f'n{i}', kind=kind,
                trust=trust, content_sha256=hashlib.sha256(text.encode()).hexdigest(), text=text)


class SelectorTests(unittest.TestCase):
    def test_cross_language_anchor_keeps_neighbor_formula(self):
        rows = [node(1, 'Cauchy’s inequality for the coefficient'),
                node(2, '$$ a \\le b $$', 'display_math'),
                node(3, 'Misleading OCR', trust='T3')]
        package = Selector(rows).select('Gib die Cauchy-Abschätzung für Koeffizienten an.')
        self.assertEqual(package['status'], 'selected')
        self.assertEqual([i['node'] for i in package['items']], ['n1', 'n2'])
        self.assertEqual(package['items'][1]['text'], rows[1]['text'])

    def test_unknown_topic_does_not_return_generic_series(self):
        package = Selector([node(1, 'series coefficient formula')]).select(
            'Wie berechnet man Koeffizienten per Newton-Polygon?')
        self.assertEqual(package['items'], [])
        self.assertEqual(package['status'], 'insufficient_sources')

    def test_equation_conditions_and_definition_beat_leading_distractors(self):
        rows = [node(1, 'The coefficient sequence'),
                node(2, 'Cauchy’s inequality, which states that'),
                node(3, '$$ a \\le b $$', 'display_math'),
                node(4, 'and which holds for real inputs, where'),
                node(5, '$$ b = 1 $$', 'display_math')]
        result = Selector(rows).select('Cauchy-Abschätzung für Koeffizienten?', max_nodes=4)
        self.assertEqual([i['node'] for i in result['items']], ['n2', 'n3', 'n4', 'n5'])

    def test_exact_crop_geometry_and_integrity(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            path = root / 'snapshot.png'
            path.write_bytes(b'fixture')
            a = Crop('book', 'doc', 9, (1, 2, 4, 5), (10, 10), path.name,
                     hashlib.sha256(b'fixture').hexdigest())
            prompt = 'Quelle book, physische PDF-Seite 9; Ausschnitt [1, 2, 4, 5]'
            selector = Selector([], crops=[a], asset_root=root)
            self.assertEqual(selector.select(prompt)['items'][0]['sha256'], a.sha256)
            self.assertFalse(selector.select(prompt.replace('4, 5', '4, 6'))['items'])
            self.assertFalse(selector.select(prompt.replace('4, 5', '4, x'))['items'])
            path.write_bytes(b'tampered')
            self.assertEqual(selector.select(prompt)['reason'], 'crop_integrity')

    def test_budget_never_truncates_a_node(self):
        selector = Selector([node(1, 'Cauchy inequality for the coefficient')])
        self.assertFalse(selector.select('Cauchy', max_chars=3)['items'])
        self.assertEqual(selector.select('Cauchy'), selector.select('Cauchy'))

    def test_missing_database_is_not_created(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'missing.sqlite'
            with self.assertRaises(sqlite3.OperationalError):
                Selector.from_sqlite(p, document='doc', version='v')
            self.assertFalse(p.exists())

    def test_evidence_scoring_is_not_answer_scoring(self):
        a = node(1, 'Cauchy inequality')
        b = node(2, 'A different claim')
        dataset = {'cases': [{'id': 'q', 'kind': 'science', 'reference':
                              {'outcome': 'answer', 'citation_ids': ['a', 'b']}}],
                   'citations': {'a': a, 'b': b}}
        batch = {'q': Selector([a]).select('Cauchy inequality')}
        score = evaluate(dataset, batch)
        self.assertEqual(score['totals']['science']['reference_recall'], 0.5)
        self.assertFalse(score['cases']['q']['complete'])
        batch['q']['items'][0]['text'] += ' altered'
        with self.assertRaisesRegex(ValueError, 'Invalid text provenance'):
            evaluate(dataset, batch)
