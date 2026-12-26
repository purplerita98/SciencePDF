"""Karten-Freigabe ohne Seitenreload: zwei Karten nacheinander im echten Chrome (CDP).

Belegt die neue Schreib-Patch-Kette Ende-zu-Ende: Die erste Freigabe liefert
`patch.envelope`; die zweite Karte wird mit diesen frischen Belegen ohne
GET /api/page-review freigegeben. Unbeteiligte Karte, Originalbild und das
pr-Objekt bleiben dieselben DOM-/JS-Objekte (kein Vollreload).
"""
import json
from pathlib import Path
import shutil
import subprocess
import unittest

from test_h3_q2f import PAGE, RUN, Q2FFixture

ROOT = Path(__file__).resolve().parents[1]
NODE_BIN = shutil.which('node')
CHROME_BIN = next((str(p) for p in (
    Path('C:/Program Files/Google/Chrome/Application/chrome.exe'),
    Path('C:/Program Files (x86)/Google/Chrome/Application/chrome.exe')) if p.exists()), None)
DRIVER = ROOT / 'tests/js/card-patch.test.js'


@unittest.skipIf(not (NODE_BIN and CHROME_BIN), 'Optional: node und Chrome (CDP, ohne Playwright)')
class CardPatchChrome(Q2FFixture):
    def test_two_cards_approved_without_page_reload(self):
        cmd = [NODE_BIN, str(DRIVER), '--url', self.url, '--chrome', CHROME_BIN,
               '--run', RUN, '--page', PAGE, '--node-a', 'd0002', '--node-b', 'd0003']
        done = subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8', timeout=240)
        lines = [line for line in done.stdout.splitlines() if line.startswith('{')]
        self.assertTrue(lines, 'Treiber ohne JSON-Ausgabe: ' + done.stderr[-800:])
        out = json.loads(lines[-1])
        self.assertTrue(out.get('ok'), out)
        step_a, step_b = out['steps']['a'], out['steps']['b']

        self.assertEqual(step_a['state'], 'approved')
        self.assertEqual(step_b['state'], 'approved')
        self.assertGreater(step_b['revision'], step_a['revision'])
        self.assertTrue(step_a['samePr'] and step_b['samePr'], 'Seitenzustand wurde neu geladen')
        self.assertTrue(step_a['cardBKept'], 'Unbeteiligte Karte wurde ersetzt')
        self.assertTrue(step_a['imageKept'] and step_b['imageKept'], 'Originalbild wurde neu geladen')
        self.assertTrue(step_a['snapshotFresh'], 'Beleg der zweiten Karte muss frisch sein')
        self.assertTrue(step_a['receiptFresh'], 'Receipt der zweiten Karte muss frisch sein')
        self.assertEqual(out.get('consoleErrors'), [])

    def test_confirmed_attested_region_with_multiblock_candidate_can_be_approved(self):
        """Speichern -> Bestaetigen -> Freigeben darf nicht am Mehrblock-Kandidaten scheitern.

        Repro des gemeldeten Fehlers: 'Keine Freigabe: Unbestätigte Teilregionen in
        Lesereihenfolge...' beim Klick auf 'Freigeben' nach Region speichern + Bestaetigen.
        """
        cmd = [NODE_BIN, str(DRIVER), '--url', self.url, '--chrome', CHROME_BIN,
               '--run', RUN, '--page', PAGE, '--node-a', 'd0002', '--node-b', 'd0003']
        done = subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8', timeout=240)
        lines = [line for line in done.stdout.splitlines() if line.startswith('{')]
        self.assertTrue(lines, 'Treiber ohne JSON-Ausgabe: ' + done.stderr[-800:])
        out = json.loads(lines[-1])
        self.assertTrue(out.get('ok'), out)
        step = out['steps']['confirmFreeze']
        self.assertEqual(step['state'], 'approved', out)
        self.assertEqual(step['beforeConfirm'], {'disabled': True, 'ready': 'false'})
        self.assertEqual(step['afterConfirm'], {'disabled': False, 'ready': 'true'})
        self.assertEqual(step['inlineConfirm'], {'inCard': True, 'preview': True,
                                                 'title': 'Diesen Knoten freigeben?', 'panelActive': True,
                                                 'cropFits': True})
        heights = step['heights']
        self.assertEqual((heights['confirm'], heights['after']), (heights['before'], heights['before']),
                         'Kartenhöhe darf sich vom Dialog bis zur neuen Ansicht nicht ändern')
