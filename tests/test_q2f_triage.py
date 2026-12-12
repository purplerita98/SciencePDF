"""Triage-Anreicherung der v4-WebUI (`q2f`): Einstufung, Grenzen und Profilwahl.

Alle Laeufe werden im Test erzeugt (control/result.json, draft/page.md,
draft/record.json) und in einem temporaeren Verzeichnis gehalten: keine
Arbeitskopie, keine Produktionsdatenbank, keine Netzwerkverbindung.

Geprueft wird die Zusage der Anreicherung, nicht die Anzeige: die Triage rechnet
eine Routingeinstufung je Einheit (`auto_pass` / `review_required`) und aendert
weder `state` noch Freigabe, Region oder Pruefstatus einer Einheit.
"""
import copy
import json
import tempfile
import unittest
from pathlib import Path

from sciencepdf.pipeline.v4 import q2f, web

PARAGRAPH = 'Ein sauberer Satz ohne Formel und ohne Defekt.'
PATTERN = ['pdfplumber:text']
SCAN_PATTERN = ['tesseract:tsv'] * 3


def write_page(root, page, *, methods, hints=(), geometry_warnings=(), md=None,
               nodes=(), record=None):
    """Legt eine Seitenkopie mit dem Mindestbestand der Triage an.

    ``methods`` bestimmt den Seitentyp: nur pdfplumber-Zeilen sind native,
    Tesseract-Zeilen ohne native Gegenprobe sind Scan.
    """
    target = Path(root) / page
    (target / 'control').mkdir(parents=True, exist_ok=True)
    (target / 'draft').mkdir(parents=True, exist_ok=True)
    geometry = []
    for index, method in enumerate(methods):
        entry = {'block_id': 'b%d' % index, 'kind': 'text', 'method': method,
                 'bbox': [0, index * 10, 100, index * 10 + 9]}
        if geometry_warnings:
            entry['warnings'] = list(geometry_warnings)
        geometry.append(entry)
    control = {'geometry': geometry,
               'hints': [{'type': name} for name in hints],
               'nodes': list(nodes) or [{'id': 'page', 'kind': 'page', 'children': ['d0001'], 'text': ''},
                                        {'id': 'd0001', 'kind': 'paragraph', 'children': [], 'text': PARAGRAPH}]}
    (target / 'control/result.json').write_text(json.dumps(control), encoding='utf-8')
    (target / 'draft/page.md').write_text(md if md is not None else '# Seite\n\n' + PARAGRAPH * 3,
                                          encoding='utf-8')
    (target / 'draft/record.json').write_text(
        json.dumps(record if record is not None else {'success': True, 'finish': 'stop'}),
        encoding='utf-8')
    return target


def page_payload(units, page='p000001'):
    """Minimalform der Antwort von ``page_review.present`` fuer die Anreicherung."""
    return {'page': page, 'revision': 1, 'pages': [page], 'reviewable': True,
            'units': units, 'role_groups': [], 'raw_draft': ''}


def unit(ident='d0001', kind='paragraph', text=PARAGRAPH, **extra):
    item = {'id': ident, 'kind': kind, 'text': text, 'state': 'pending',
            'approved': False, 'source': {'bbox': [0, 0, 10, 10]}, 'members': [ident]}
    item.update(extra)
    return item


class TriageEnrichment(unittest.TestCase):
    """Seitenantwort der WebUI: Einheit + Zusammenfassung, rein lesend."""

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix='q2f-triage-')))
        write_page(self.root, 'p000001', methods=PATTERN)
        write_page(self.root, 'p000002', methods=SCAN_PATTERN, hints=['uncertainty'])

    def test_native_page_is_auto_pass(self):
        payload = q2f._attach_triage(self.root, 'p000001', page_payload([unit()]))
        self.assertEqual('auto_pass', payload['units'][0]['triage_decision'])
        self.assertEqual([], payload['units'][0]['triage_reasons'])
        self.assertEqual({'profile': 'native', 'auto_pass': 1, 'review_required': 0,
                          'clean': True, 'informational': []}, payload['triage'])

    def test_scan_page_blocks_in_native_profile(self):
        payload = q2f._attach_triage(self.root, 'p000002', page_payload([unit()]))
        item = payload['units'][0]
        self.assertEqual('review_required', item['triage_decision'])
        self.assertIn('seitentyp=scan', item['triage_reasons'])
        self.assertFalse(payload['triage']['clean'])
        self.assertEqual(1, payload['triage']['review_required'])

    def test_scan_page_passes_in_scan_profile(self):
        # ocr_lines > 0 (drei Tesseract-Zeilen) und nur das pauschale Banner `uncertainty`.
        payload = q2f._attach_triage(self.root, 'p000002', page_payload([unit()]), 'scan')
        self.assertEqual('auto_pass', payload['units'][0]['triage_decision'])
        self.assertEqual([], payload['units'][0]['triage_reasons'])
        self.assertEqual(['uncertainty'], payload['triage']['informational'])
        self.assertTrue(payload['triage']['clean'])

    def test_scan_profile_still_blocks_specific_defects(self):
        write_page(self.root, 'p000003', methods=SCAN_PATTERN, hints=['uncertainty', 'formula_incomplete'])
        payload = q2f._attach_triage(self.root, 'p000003', page_payload([unit()]), 'scan')
        self.assertEqual('review_required', payload['units'][0]['triage_decision'])
        self.assertIn('hint=formula_incomplete', payload['units'][0]['triage_reasons'])

    def test_auto_pass_changes_no_state_and_no_approval(self):
        units = [unit('d0001', state='pending'), unit('d0002', state='blocked'),
                 unit('d0003', state='approved', approved=True)]
        before = copy.deepcopy(units)
        payload = q2f._attach_triage(self.root, 'p000001', page_payload(units))
        for original, after in zip(before, payload['units']):
            self.assertEqual(original['state'], after['state'])
            self.assertEqual(original['approved'], after['approved'])
            self.assertEqual(original['source'], after['source'])
            # Die Anreicherung fuegt nur die beiden Triage-Felder hinzu.
            self.assertEqual({'triage_decision', 'triage_reasons'}, set(after) - set(original))
            self.assertNotIn('verified_region', after)
            self.assertNotIn('human_confirmed', after)
        # `auto_pass` erzeugt keine Freigabe: der Zustand bleibt der Serverzustand.
        self.assertEqual(['pending', 'blocked', 'approved'],
                         [item['state'] for item in payload['units']])

    def test_container_units_are_not_scored(self):
        payload = q2f._attach_triage(self.root, 'p000001',
                                     page_payload([unit('page', kind='page', text=''), unit()]))
        self.assertNotIn('triage_decision', payload['units'][0])
        self.assertEqual(1, payload['triage']['auto_pass'])
        self.assertEqual(1, len(payload['units']) - 1)


class TriageProfileSelection(unittest.TestCase):
    """Profilwahl: nur bekannte Profile, sonst ein sauberer Clientfehler (400)."""

    def test_query_defaults_to_native(self):
        self.assertEqual('native', q2f.triage_profile_param({}))
        self.assertEqual('native', q2f.triage_profile_param({'run': ['0' * 32]}))

    def test_query_accepts_known_profiles(self):
        self.assertEqual('native', q2f.triage_profile_param({'triage_profile': ['native']}))
        self.assertEqual('scan', q2f.triage_profile_param({'triage_profile': ['scan']}))

    def test_query_rejects_unknown_profile_with_400(self):
        for value in ('ocr', 'Scan', ''):
            with self.subTest(value=value):
                with self.assertRaises(web._BadRequest) as caught:
                    q2f.triage_profile_param({'triage_profile': [value]})
                self.assertEqual(400, caught.exception.status)
                self.assertIn('native', str(caught.exception))

    def test_enrichment_rejects_unknown_profile(self):
        run = Path(self.enterContext(tempfile.TemporaryDirectory(prefix='q2f-triage-')))
        write_page(run, 'p000001', methods=PATTERN)
        with self.assertRaises(ValueError):
            q2f._attach_triage(run, 'p000001', page_payload([unit()]), 'ocr')


class TriageCompatibility(unittest.TestCase):
    """Bestandsaufrufe ohne `triage_profile` bleiben unveraendert gueltig."""

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix='q2f-triage-')))
        write_page(self.root, 'p000001', methods=PATTERN)
        write_page(self.root, 'p000002', methods=SCAN_PATTERN, hints=['uncertainty'])

    def test_default_profile_equals_native(self):
        for page in ('p000001', 'p000002'):
            with self.subTest(page=page):
                default = q2f._attach_triage(self.root, page, page_payload([unit()]))
                native = q2f._attach_triage(self.root, page, page_payload([unit()]), profile='native')
                self.assertEqual(native, default)

    def test_existing_payload_fields_survive(self):
        payload = page_payload([unit()])
        keys = set(payload)
        q2f._attach_triage(self.root, 'p000001', payload)
        self.assertEqual(keys | {'triage'}, set(payload))
        self.assertEqual('p000001', payload['page'])
        self.assertTrue(payload['reviewable'])
        self.assertEqual('pending', payload['units'][0]['state'])

    def test_overview_reports_per_page_counts(self):
        overview = q2f.triage_overview(self.root, 'native')
        self.assertEqual('native', overview['profile'])
        self.assertEqual(Path(self.root).name, overview['run'])
        self.assertEqual(['p000001', 'p000002'], [row['page'] for row in overview['pages']])
        self.assertEqual({'p000001': 0, 'p000002': 1},
                         {row['page']: row['review_required'] for row in overview['pages']})
        self.assertEqual({'p000001': True, 'p000002': False},
                         {row['page']: row['clean'] for row in overview['pages']})
        self.assertEqual(2, overview['counts']['pages'])
        self.assertEqual(1, overview['counts']['auto_pass'])
        self.assertEqual(1, overview['counts']['review_required'])

    def test_overview_scan_profile_clears_scan_page(self):
        overview = q2f.triage_overview(self.root, 'scan')
        self.assertTrue(all(row['clean'] for row in overview['pages']))
        self.assertEqual(0, overview['counts']['review_required'])
        self.assertEqual({'uncertainty': 1}, overview['informational'])

    def test_overview_rejects_unknown_profile(self):
        with self.assertRaises(ValueError):
            q2f.triage_overview(self.root, 'ocr')


if __name__ == '__main__':
    unittest.main()
