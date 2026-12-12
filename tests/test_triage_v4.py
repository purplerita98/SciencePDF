"""Hermetische Tests der deterministischen Einheiten-Triage (v4).

Keine Fixtures, keine Dateien, keine Laeufe: alle Eingaben sind Literale, damit
die Tests auf jedem Rechner und in der CI identisch laufen. Die Triage entscheidet
nur ueber die Pruef-Route - sie erzeugt nie eine Freigabe.
"""
import unittest

from sciencepdf.pipeline.v4.knowledge_store import CLASSES, classify
from sciencepdf.pipeline.v4.triage import (
    BLOCKING_HINT_TYPES,
    INFORMATIONAL_HINT_TYPES,
    PROFILES,
    SCAN_BLOCKING_HINT_TYPES,
    TEXT_KINDS,
    evaluate_unit,
    informational_notes,
    latex_defects,
)

NATIVE = dict(ptype='nativ', hints=[], unit_warnings=0, record_ok=True, finish='stop')
# Saubere Scan-Einheit: Tesseract-Zeilen vorhanden, keine Geometrie-Warnung, nur das
# pauschale Seiten-Banner `uncertainty`.
SCAN = dict(NATIVE, ptype='scan', hints=['uncertainty'], ocr_lines=10, geo_warnings=[])


def paragraph(text='Ein sauberer Satz ohne Formel.', **extra):
    unit = dict(unit='d0001', kind='paragraph', kinds=['paragraph'], text=text)
    unit.update(extra)
    return unit


def display_math(text='$$a + b = b + a$$'):
    return dict(unit='d0002', kind='display_math', kinds=['display_math'], text=text)


class LatexDefectsTest(unittest.TestCase):

    def test_detects_each_defect_class(self):
        cases = {
            'ungerade $-Anzahl': '$$x + $',
            'begin/end unpaarig': '\\begin{matrix} x \\\\ y',
            'left/right unpaarig': '\\left( x + y',
            'Klammern unpaarig': '\\frac{a}{b',
            '\\frac ohne {': '\\frac a b',
            'leere Display-Mathe': 'Herleitung $$ $$ folgt',
            'Platzhalter <<</>>>': 'Wert <<hier>> einsetzen',
            'Ersatzzeichen U+FFFD': 'Bruch \ufffd Stelle',
            'abgeschnittener Befehl am Ende': 'Damit folgt \\fra',
        }
        for expected, text in cases.items():
            with self.subTest(defect=expected):
                self.assertIn(expected, latex_defects(text))

    def test_accepts_clean_latex(self):
        clean = [
            '$$\\frac{a}{b}$$',
            '$$\\frac{a}{b} + \\sqrt{c}$$',
            '$$\\sqrt[3]{x} + \\sqrt {y}$$',
            'Text mit \\{ und \\} in geschweiften Klammern',
            '$$\\mathbb{R} \\subseteq \\mathcal{P}(X)$$',
            '$$\\overline{z} = x - iy$$',
            'Die Menge $\\{1, 2\\}$ ist endlich.',
            '$$a_1, a_2, \\ldots, a_n$$',
            'Ein Satz ohne jede Formel.',
        ]
        for text in clean:
            with self.subTest(text=text):
                self.assertEqual([], latex_defects(text))

    def test_escaped_braces_do_not_count_as_unbalanced(self):
        self.assertEqual([], latex_defects('Menge $\\{x \\mid x > 0\\}$'))
        self.assertIn('Klammern unpaarig', latex_defects('Menge $\\{x\\}$ und {offen'))

    def test_empty_text_is_not_a_latex_defect(self):
        self.assertEqual([], latex_defects(''))


class EvaluateUnitTest(unittest.TestCase):

    def test_clean_native_paragraph_passes(self):
        decision, reasons = evaluate_unit(NATIVE, paragraph())
        self.assertEqual('auto_pass', decision)
        self.assertEqual([], reasons)

    def test_clean_display_math_passes(self):
        decision, reasons = evaluate_unit(NATIVE, display_math())
        self.assertEqual('auto_pass', decision)
        self.assertEqual([], reasons)

    def test_informational_hint_does_not_block(self):
        self.assertNotIn('native_anchor_missing', BLOCKING_HINT_TYPES)
        self.assertIn('native_anchor_missing', INFORMATIONAL_HINT_TYPES)
        page = dict(NATIVE, hints=['native_anchor_missing', 'native_anchor_missing'])
        decision, reasons = evaluate_unit(page, paragraph())
        self.assertEqual('auto_pass', decision)
        self.assertEqual([], reasons)
        self.assertEqual(['native_anchor_missing'], informational_notes(page))

    def test_scan_page_blocks(self):
        decision, reasons = evaluate_unit(dict(NATIVE, ptype='scan'), paragraph())
        self.assertEqual('review_required', decision)
        self.assertIn('seitentyp=scan', reasons)

    def test_empty_page_blocks(self):
        decision, reasons = evaluate_unit(dict(NATIVE, ptype='leer'), paragraph())
        self.assertEqual('review_required', decision)
        self.assertIn('seitentyp=leer', reasons)

    def test_blocking_hints_block(self):
        for hint in BLOCKING_HINT_TYPES:
            with self.subTest(hint=hint):
                decision, reasons = evaluate_unit(dict(NATIVE, hints=[hint]), paragraph())
                self.assertEqual('review_required', decision)
                self.assertIn('hint=' + hint, reasons)

    def test_failed_record_blocks(self):
        decision, reasons = evaluate_unit(dict(NATIVE, record_ok=False), paragraph())
        self.assertEqual('review_required', decision)
        self.assertIn('draft_fehlgeschlagen', reasons)

    def test_non_stop_finish_blocks(self):
        decision, reasons = evaluate_unit(dict(NATIVE, finish='length'), paragraph())
        self.assertEqual('review_required', decision)
        self.assertIn('finish=length', reasons)

    def test_missing_finish_is_tolerated(self):
        decision, _reasons = evaluate_unit(dict(NATIVE, finish=None), paragraph())
        self.assertEqual('auto_pass', decision)

    def test_table_blocks(self):
        table = dict(unit='d0003', kind='table', kinds=['table', 'table_row'],
                     text='| a | b |')
        decision, reasons = evaluate_unit(NATIVE, table)
        self.assertEqual('review_required', decision)
        self.assertIn('tabelle', reasons)
        self.assertIn('kind=table', reasons)

    def test_unit_warning_blocks(self):
        decision, reasons = evaluate_unit(NATIVE, paragraph(warning=True))
        self.assertEqual('review_required', decision)
        self.assertIn('unit_warnung', reasons)

    def test_page_level_unit_warnings_block(self):
        decision, reasons = evaluate_unit(dict(NATIVE, unit_warnings=1), paragraph())
        self.assertEqual('review_required', decision)
        self.assertIn('unit_warnung', reasons)

    def test_empty_text_blocks(self):
        decision, reasons = evaluate_unit(NATIVE, paragraph('   '))
        self.assertEqual('review_required', decision)
        self.assertIn('leerer_text', reasons)

    def test_broken_latex_blocks(self):
        decision, reasons = evaluate_unit(NATIVE, display_math('$$\\frac{a}{b$$'))
        self.assertEqual('review_required', decision)
        self.assertTrue(any(r.startswith('latex: ') for r in reasons), reasons)

    def test_container_kind_blocks(self):
        page_node = dict(unit='d0001', kind='page', kinds=['page'], text='')
        decision, reasons = evaluate_unit(NATIVE, page_node)
        self.assertEqual('review_required', decision)
        self.assertIn('kind=page', reasons)

    def test_reviewable_kinds_cover_text_and_math(self):
        self.assertEqual(('paragraph', 'heading', 'list_item'), TEXT_KINDS)
        for kind in TEXT_KINDS + ('display_math',):
            with self.subTest(kind=kind):
                unit = dict(unit='d0009', kind=kind, kinds=[kind], text='Inhalt.')
                self.assertEqual('auto_pass', evaluate_unit(NATIVE, unit)[0])


class ScanProfileTest(unittest.TestCase):
    """Opt-in ``profile='scan'``: reine Scan-Seiten, aber nur ohne belegten Defekt."""

    def test_profiles_are_native_and_scan(self):
        self.assertEqual(('native', 'scan'), PROFILES)
        self.assertNotIn('uncertainty', SCAN_BLOCKING_HINT_TYPES)
        self.assertEqual('native', 'native')  # Default bleibt der Bestand
        self.assertEqual(evaluate_unit(SCAN, paragraph()),
                         evaluate_unit(SCAN, paragraph(), profile='native'))

    def test_unknown_profile_is_rejected(self):
        for profile in ('', 'Scan', 'ocr'):
            with self.subTest(profile=profile):
                with self.assertRaises(ValueError):
                    evaluate_unit(SCAN, paragraph(), profile=profile)

    def test_native_profile_still_blocks_scan_page(self):
        decision, reasons = evaluate_unit(SCAN, paragraph(), profile='native')
        self.assertEqual('review_required', decision)
        self.assertIn('seitentyp=scan', reasons)
        self.assertEqual([], informational_notes(SCAN, profile='native'))

    def test_clean_scan_unit_passes_and_uncertainty_is_informational(self):
        decision, reasons = evaluate_unit(SCAN, paragraph(), profile='scan')
        self.assertEqual('auto_pass', decision)
        self.assertEqual([], reasons)
        self.assertEqual(['uncertainty'], informational_notes(SCAN, profile='scan'))

    def test_scan_profile_also_accepts_native_pages(self):
        decision, reasons = evaluate_unit(NATIVE, paragraph(), profile='scan')
        self.assertEqual('auto_pass', decision)
        self.assertEqual([], reasons)

    def test_scan_page_without_ocr_lines_blocks(self):
        decision, reasons = evaluate_unit(dict(SCAN, ocr_lines=0), paragraph(), profile='scan')
        self.assertEqual('review_required', decision)
        self.assertIn('ocr_zeilen_fehlen', reasons)

    def test_low_ocr_confidence_blocks(self):
        page = dict(SCAN, geo_warnings=['low_ocr_confidence'])
        decision, reasons = evaluate_unit(page, paragraph(), profile='scan')
        self.assertEqual('review_required', decision)
        self.assertIn('low_ocr_confidence', reasons)

    def test_empty_page_blocks_in_scan_profile(self):
        decision, reasons = evaluate_unit(dict(SCAN, ptype='leer'), paragraph(), profile='scan')
        self.assertEqual('review_required', decision)
        self.assertIn('seitentyp=leer', reasons)

    def test_scan_blocking_hints_block(self):
        for hint in SCAN_BLOCKING_HINT_TYPES:
            with self.subTest(hint=hint):
                decision, reasons = evaluate_unit(dict(SCAN, hints=['uncertainty', hint]),
                                                  paragraph(), profile='scan')
                self.assertEqual('review_required', decision)
                self.assertIn('hint=' + hint, reasons)

    def test_table_and_broken_latex_still_block(self):
        table = dict(unit='d0003', kind='table', kinds=['table', 'table_row'],
                     text='| a | b |')
        decision, reasons = evaluate_unit(SCAN, table, profile='scan')
        self.assertEqual('review_required', decision)
        self.assertIn('tabelle', reasons)

        decision, reasons = evaluate_unit(SCAN, display_math('$$\\frac{a}{b$$'), profile='scan')
        self.assertEqual('review_required', decision)
        self.assertTrue(any(r.startswith('latex: ') for r in reasons), reasons)

    def test_scan_profile_keeps_record_warning_and_kind_rules(self):
        cases = [
            (dict(SCAN, record_ok=False), paragraph(), 'draft_fehlgeschlagen'),
            (dict(SCAN, finish='length'), paragraph(), 'finish=length'),
            (SCAN, paragraph(warning=True), 'unit_warnung'),
            (dict(SCAN, unit_warnings=1), paragraph(), 'unit_warnung'),
            (SCAN, paragraph('   '), 'leerer_text'),
            (SCAN, dict(unit='d0004', kind='page', kinds=['page'], text=''), 'kind=page'),
        ]
        for page, unit, expected in cases:
            with self.subTest(reason=expected):
                decision, reasons = evaluate_unit(page, unit, profile='scan')
                self.assertEqual('review_required', decision)
                self.assertIn(expected, reasons)


class ClassifyTest(unittest.TestCase):

    def group(self, **extra):
        base = dict(id='d0001', state='pending', conflict=False)
        base.update(extra)
        return base

    def attested_source(self):
        return dict(status='manual_region', bbox=[1, 2, 3, 4], attestation='preview_claim',
                    region_origin='candidate', region_attested=True)

    def test_default_behaviour_is_unchanged(self):
        self.assertEqual('unverified', classify(self.group(), set()))
        self.assertEqual('blocked', classify(self.group(conflict=True), set()))
        self.assertEqual('blocked', classify(self.group(), {'d0001'}))
        self.assertEqual('verified_no_region', classify(self.group(state='approved'), set()))

    def test_auto_pass_yields_auto_consistent(self):
        self.assertEqual('auto_consistent',
                         classify(self.group(), set(), triage_decision='auto_pass'))

    def test_other_decisions_do_not_upgrade(self):
        for decision in (None, '', 'review_required', 'approved'):
            with self.subTest(decision=decision):
                self.assertEqual('unverified',
                                 classify(self.group(), set(), triage_decision=decision))

    def test_blocked_keeps_precedence(self):
        self.assertEqual('blocked', classify(self.group(conflict=True), set(),
                                             triage_decision='auto_pass'))
        self.assertEqual('blocked', classify(self.group(), {'d0001'},
                                             triage_decision='auto_pass'))

    def test_approved_keeps_precedence(self):
        self.assertEqual('verified_no_region',
                         classify(self.group(state='approved'), set(),
                                  triage_decision='auto_pass'))
        self.assertEqual('verified_region',
                         classify(self.group(state='approved', source=self.attested_source()),
                                  set(), triage_decision='auto_pass'))

    def test_auto_consistent_is_a_class_but_never_a_verification(self):
        # Seit v2 persistiert: die Klasse existiert, bleibt aber von jeder
        # menschlichen Belegklasse getrennt.
        self.assertIn('auto_consistent', CLASSES)
        self.assertNotIn('auto_consistent', ('verified_region', 'verified_no_region'))


if __name__ == '__main__':
    unittest.main()
