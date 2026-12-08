"""Tests fuer den Wissensrenderer (Entwicklungstests, Selbsttest - keine unabhaengige Pruefung).
Ausfuehren: py -3.13 -X utf8 -B -m unittest sciencepdf_logic.test_renderer -v   (kein jsonschema/RUML noetig)
"""
import copy, json, unittest
from . import formula as fm, renderer as R
from .pilot_data import DATA_AVAILABLE, DATA_ERROR, OBJECTS

if not DATA_AVAILABLE:
    raise unittest.SkipTest(DATA_ERROR)

IDX = {o['id']: o for o in OBJECTS}
NATIVE = R.load_native()


def ctx(q, ids, objs=None, extra=(), budget=3000):
    return R.assemble(q, ids, objects=objs, extra_checks=extra, token_budget=budget, native=NATIVE)


class Reference(unittest.TestCase):
    def test_book_tables_match_independent_semantics(self):
        for oid in ('vd.tt.and', 'vd.tt.or', 'vd.tt.not', 'vd.tt.imp', 'vd.tt.iff', 'vd.tt.contraposition'):
            self.assertEqual([r['status'] for r in R.verify_object(IDX[oid])], ['verified'], oid)

    def test_known_results(self):
        self.assertEqual(fm.classify(fm.parse('(phi → psi) ↔ (¬psi → ¬phi)'))['kind'], 'tautology')
        self.assertEqual(fm.classify(fm.parse('⊥ ↔ (phi ∧ ¬phi)'))['kind'], 'tautology')
        self.assertEqual(fm.classify(fm.parse('(phi → ¬phi) ↔ ¬phi'))['kind'], 'tautology')
        self.assertEqual(fm.classify(fm.parse('¬(phi → ¬phi)'))['kind'], 'contingent')
        self.assertFalse(fm.consequence([fm.parse('phi → psi'), fm.parse('psi')], fm.parse('phi'))['consequence'])
        self.assertTrue(fm.consequence([fm.parse('phi'), fm.parse('phi → psi')], fm.parse('psi'))['consequence'])

    def test_missing_valuation_is_not_false(self):
        with self.assertRaises(fm.FormulaError): fm.evaluate(fm.parse('p ∧ q'), {'p': 1})
        self.assertIsNone(fm.evaluate_k3(fm.parse('p ∧ q'), {'p': 1}))
        self.assertEqual(fm.evaluate_k3(fm.parse('p ∧ q'), {'p': 0}), 0)

    def test_parser_limits_no_code_execution(self):
        for bad in ('__import__("os")', 'p ∧ q ∨ r', 'p → q → r', 'p;q', '(' * 60 + 'p' + ')' * 60, 'x' * 500):
            with self.assertRaises(fm.FormulaError): fm.parse(bad)
        with self.assertRaises(fm.FormulaError): fm.truth_table([fm.parse(' ∧ '.join('v%d' % i for i in range(11)))])


class Renderer(unittest.TestCase):
    def test_deterministic_bytes(self):
        a = ctx('Q', ['vd.tt.imp']); b = ctx('Q', ['vd.tt.imp'])
        self.assertEqual(a['markdown'], b['markdown']); self.assertEqual(a['audit'], b['audit'])

    def test_required_content_present(self):
        c = ctx('Was ist Γ ⊨ φ?', ['vd.def.2.2.4.iii'], extra=[dict(kind='consequence', premises=['phi → psi', 'psi'], conclusion='phi')])
        m, a = c['markdown'], c['audit']
        for needle in ('Semantische Folgerung', 'Geltungsbereich', 'S. 18 (PDF-Seite 26)', '**Keine menschliche Freigabe.**',
                       'NICHT', 'Gegenbelegung', 'Definition 2.2.1', 'Anwendungsgrenzen', 'nicht** verwendet'):
            self.assertIn(needle, m, needle)
        self.assertTrue(a['consistent']); self.assertEqual(a['rule_evaluation'], 'not_used')
        self.assertTrue(all(i['snippets']['status'] == 'ok' for i in a['included']), [i for i in a['included'] if i['snippets']['status'] != 'ok'])

    def test_counterexample_is_correct(self):
        c = ctx('Q', ['vd.def.2.2.4.iii'], extra=[dict(kind='consequence', premises=['phi → psi', 'psi'], conclusion='phi')])
        chk = [x for x in c['audit']['checks'] if x['kind'] == 'consequence' and x['object'] is None][0]
        self.assertFalse(chk['data']['holds']); self.assertEqual(chk['data']['countermodel'], {'phi': 0, 'psi': 1})

    def test_tampered_table_is_reported_not_corrected(self):
        objs = copy.deepcopy(OBJECTS)
        o = [x for x in objs if x['id'] == 'vd.tt.imp'][0]; o['formal']['printed_rows'] = [[1, 1], [1, 1]]
        c = ctx('Q', ['vd.tt.imp'], objs=objs)
        self.assertFalse(c['audit']['consistent']); self.assertEqual(c['audit']['check_counts'], {'mismatch': 1})
        self.assertIn('ABWEICHUNG', c['markdown']); self.assertIn('gedruckt 1 ≠ berechnet 0', c['markdown'])

    def test_tampered_snippet_detected(self):
        objs = copy.deepcopy(OBJECTS)
        o = [x for x in objs if x['id'] == 'vd.tt.imp'][0]; o['native_snippets'] = [dict(phys=25, text='dieser Text steht nicht im Buch')]
        c = ctx('Q', ['vd.tt.imp'], objs=objs)
        self.assertEqual(c['audit']['included'][0]['snippets']['status'], 'missing')
        self.assertIn('0/1', c['markdown'])

    def test_missing_source_text_layer_is_not_ok(self):
        c = R.assemble('Q', ['vd.tt.imp'], native=None)
        self.assertEqual(c['audit']['included'][0]['snippets']['status'], 'not_checked')

    def test_unresolved_reference_flagged(self):
        objs = copy.deepcopy(OBJECTS)
        [x for x in objs if x['id'] == 'vd.tt.imp'][0]['relations']['requires'].append('vd.nicht.vorhanden')
        c = ctx('Q', ['vd.tt.imp'], objs=objs)
        self.assertFalse(c['audit']['complete']); self.assertIn('vd.nicht.vorhanden', c['markdown'])

    def test_unknown_target_rejected(self):
        with self.assertRaises(KeyError): ctx('Q', ['vd.gibt.es.nicht'])

    def test_truncation_never_drops_essentials(self):
        c = ctx('Q', ['vd.thm.2.2.6'], budget=500)    # absichtlich viel zu klein
        m, a = c['markdown'], c['audit']
        self.assertTrue(a['budget_exceeded_essential'])
        for needle in ('Substitutionssatz', 'p ist ein Atom', 'Definition 2.2.5', 'Keine menschliche Freigabe'): self.assertIn(needle, m)
        big = ctx('Q', ['vd.thm.2.2.6'], budget=100000)
        self.assertGreaterEqual(len(big['markdown']), len(m))
        self.assertEqual(a['dropped'] != [], len(a['dropped']) > 0)

    def test_unsupported_formal_block_is_labelled(self):
        c = ctx('Q', ['vd.ex.2.2.ex4'])
        self.assertEqual(c['audit']['check_counts'], {'unsupported': 1}); self.assertIn('nicht ausgewertet', c['markdown'])

    def test_audit_is_json_serialisable_and_hashed(self):
        c = ctx('Q', ['vd.tt.contraposition'], extra=[dict(kind='equivalence', left='phi → psi', right='¬psi → ¬phi')])
        json.dumps(c['audit']); self.assertEqual(len(c['audit']['output_sha256']), 64)
        self.assertEqual(c['audit']['check_counts'], {'computed': 1, 'verified': 1})


if __name__ == '__main__':
    unittest.main()
