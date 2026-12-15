"""H3.2.2 Paket B, Runde 2: Vorschau, Huelle und Korrekturweg.

Alle Proben laufen auf Temp-Kopien importierter Arbeitskopien. Keine Live-Daten,
keine Originale, keine Freigaben.
"""
import hashlib
import json
import shutil
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch as mock_patch

from sciencepdf.pipeline.v4 import q2f, web
from sciencepdf.pipeline.v4.q2g import Controller
from sciencepdf.pipeline.v4.review_engine import ReviewEngine

SCRATCH = Path.home() / 'AppData/Local/hermes/cache/scratch'
ROOT = Path(__file__).resolve().parents[1]
IMPORTS = ROOT / 'ui-work/quality-q2f/review-runs'
LANG = '02ea306d31f9498695ef6a1fd2a1781b'
DALEN = '43da163a76cf4ac19ec8cb724a701415'
P41, P42, P53, P55 = 'p000041', 'p000042', 'p000053', 'p000055'
ACTOR = 'Isolated replay, not a human approval'


class Fixture(unittest.TestCase):
    """Copies real imported pages into one scratch parent and serves them."""

    def setUp(self):
        self.folder = Path(self.enterContext(
            tempfile.TemporaryDirectory(prefix='h322-b-r2-', dir=SCRATCH)))
        self.runs = {}

    def add_page(self, run, page):
        target = self.folder / run
        target.mkdir(exist_ok=True)
        existing = IMPORTS / run
        if not (target / 'document.json').exists():
            document = json.loads((existing / 'document.json').read_text(encoding='utf8'))
            pdf = Path(shutil.copy2(Path(document['pdf']), self.folder / (run[:8] + '.pdf')))
            document['pdf'] = str(pdf)
            (target / 'document.json').write_text(json.dumps(document), encoding='utf8')
        shutil.copytree(existing / page, target / page)
        if (existing / 'review' / page).exists():
            shutil.copytree(existing / 'review' / page, target / 'review' / page)
        from sciencepdf.extraction.core.extract import render, resolve_tool
        metadata = json.loads((target / page / 'source/page.json').read_text(encoding='utf8'))
        dpi = metadata['page']['render']['dpi']
        pdf = Path(json.loads((target / 'document.json').read_text(encoding='utf8'))['pdf'])
        render(resolve_tool('pdftoppm'), pdf, int(page[1:]), dpi, self.folder)
        self.assertEqual(hashlib.sha256((self.folder / 'page.png').read_bytes()).hexdigest(),
                         metadata['page']['render']['sha256'])
        self.runs[run] = target
        return target

    def serve(self):
        import threading
        self.enterContext(mock_patch.multiple(q2f, APP=self.folder, RUNS=self.folder,
                                               JOBS=self.folder / 'jobs', STORES=self.folder / 'knowledge'))
        server = q2f.LocalServer(('127.0.0.1', 0), q2f.Handler)
        server.app = q2f.App(server.server_port)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.server, self.url = server, 'http://' + server.app.host
        self.token = self.get('/api/session')['token']
        return self.url

    def get(self, path):
        with urllib.request.urlopen(self.url + path, timeout=60) as response:
            return json.loads(response.read().decode('utf8'))

    def post(self, path, payload, expect_error=False):
        request = urllib.request.Request(
            self.url + path, data=json.dumps(payload).encode('utf8'), method='POST',
            headers={'Content-Type': 'application/json', 'X-App-Token': self.token,
                     'Origin': self.url})
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                return json.loads(response.read().decode('utf8'))
        except urllib.error.HTTPError as error:
            if expect_error:
                return json.loads(error.read().decode('utf8'))
            raise

    def preview(self, run, page, node, ids=None, manual_box=None):
        return self.post('/api/q2g/preview', dict(run=run, page=page, node=node,
                                                  ids=ids, manual_box=manual_box))

    def controller(self):
        return Controller(lambda run: self.runs[run], q2f.compare, q2f.norm)


class ManualRegion(Fixture):
    """Befund 2: a candidate hull must never reach the manual confirmation path."""

    def test_manual_box_identical_to_offered_region_gets_no_token(self):
        self.add_page(DALEN, P42)
        self.serve()
        comparison = self.get('/api/compare?run=%s&page=%s&node=d0008' % (DALEN, P42))
        hull = comparison['candidates'][0]['bbox']
        self.assertEqual(len(comparison['candidates'][0]['ids']), 1)
        result = self.preview(DALEN, P42, 'd0008', manual_box=hull)
        self.assertFalse(result['actionable'])
        self.assertIsNone(result['token'])
        self.assertEqual(result['candidate']['bbox'], hull)
        self.assertFalse(result['candidate']['manual_box_independent'])
        self.assertIn('unabhängig', result['notice'])
        self.assertFalse(result['manual_draw_required'])

    def test_offered_multiblock_hull_gets_no_manual_token(self):
        self.add_page(DALEN, P41)
        self.serve()
        comparison = self.get('/api/compare?run=%s&page=%s&node=d0007' % (DALEN, P41))
        candidate = comparison['candidates'][0]
        self.assertGreater(len(candidate['segments']), 1)
        for box in [candidate['bbox']] + [part['bbox'] for part in candidate['segments']]:
            result = self.preview(DALEN, P41, 'd0007', manual_box=box)
            self.assertIsNone(result['token'], box)
            self.assertFalse(result['actionable'], box)
            self.assertFalse(result['candidate']['manual_box_independent'], box)

    def test_independently_drawn_region_stays_confirmable(self):
        self.add_page(DALEN, P42)
        self.serve()
        drawn = [140, 340, 700, 360]
        result = self.preview(DALEN, P42, 'd0008', manual_box=drawn)
        self.assertTrue(result['actionable'])
        self.assertTrue(result['candidate']['manual_box_independent'])
        self.assertIsNotNone(result['token'])
        self.assertEqual(result['token']['claim']['bbox'], drawn)
        self.assertEqual(result['token']['claim']['provenance']['kind'], 'manual')

    def test_page_source_never_forwards_a_candidate_box(self):
        html = (ROOT / 'src' / 'sciencepdf' / 'pipeline' / 'v4' / 'q2f.html').read_text(encoding='utf8')
        self.assertFalse('manual_box:x.candidate' in html,
                         'Kandidatenhülle wird als manuelle Box an den Bestätigungspfad übergeben')
        self.assertFalse('showReviewPreview(null,x.candidate' in html,
                         'Kandidatenbbox gelangt in den manuellen Bestätigungspfad')
        self.assertTrue('manual_draw_required' in html, 'Hinweis auf eigenständig aufzuziehende Region fehlt')


class SharedAnchor(Fixture):
    """Befund 3: the same layout region for d0009 is a reference, not evidence."""

    def test_shared_anchor_candidate_is_reference_only(self):
        self.add_page(DALEN, P41)
        comparison = q2f.compare(self.runs[DALEN], P41, 'd0009')
        candidate = comparison['candidates'][0]
        self.assertEqual(candidate['context']['anchor_node'], 'd0007')
        result = self.controller().preview(DALEN, P41, 'd0009', ids=candidate['ids'])
        self.assertFalse(result['actionable'])
        self.assertIsNone(result['token'])
        self.assertEqual(result['candidate']['shared_anchor'], 'd0007')
        self.assertIn('Gemeinsame Fundstelle mit d0007', result['notice'])
        self.assertIn('unabhängig nicht belegt', result['notice'])

    def test_own_anchor_is_not_reported_as_shared(self):
        self.add_page(DALEN, P41)
        comparison = q2f.compare(self.runs[DALEN], P41, 'd0007')
        candidate = comparison['candidates'][0]
        result = self.controller().preview(DALEN, P41, 'd0007', ids=candidate['ids'])
        self.assertIsNone(result['candidate']['shared_anchor'])
        self.assertIsNone(result['token'])
        self.assertTrue(result['candidate']['bbox_navigation_only'])


class PartialAnchors(Fixture):
    """Befund 1: an incomplete text anchor never becomes a confirmable region."""

    def test_partial_single_block_candidate_cannot_be_confirmed(self):
        self.add_page(DALEN, P42)
        comparison = q2f.compare(self.runs[DALEN], P42, 'd0031')
        partial = [c for c in comparison['candidates'] if len(c['ids']) == 1][0]
        controller = self.controller()
        try:
            result = controller.preview(DALEN, P42, 'd0031', ids=partial['ids'])
        except ValueError as error:
            self.assertIn('nicht eindeutig passend', str(error))
        else:
            self.assertFalse(result['actionable'])
            self.assertIsNone(result['token'])
        joined = [c for c in q2f.compare(self.runs[DALEN], P42, 'd0008')['candidates']
                  if len(c['ids']) > 1]
        self.assertEqual(joined, [])


class CompleteAnchor(Fixture):
    """Struktur der Gruppenreview: deckt ein gematchter Textanker den Einheitstext mit genau
    einem Block vollstaendig, ist die Blockbox die belegte Struktur der Einheit.

    Nutzerfall Seite 52: der einzige Kandidat ist ein pdfplumber-Textzeilen-Block; die
    Extraktionsgeometrie gilt sonst als "nur Navigation". Der gematchte Anker belegt hier
    aber, dass die Zeile den Einheitstext vollstaendig enthaelt - die Region ist belegbar.
    """

    def test_complete_anchor_block_is_attestable(self):
        self.add_page(LANG, P53)
        result = self.controller().preview(LANG, P53, 'd0002', ids=['b0002'])
        self.assertTrue(result['actionable'], result['notice'])
        self.assertIsNotNone(result['token'], result['notice'])
        self.assertFalse(result['manual_draw_required'])
        self.assertTrue(result['token']['claim']['provenance'].get('complete_native_anchor'))


class JointMembers(Fixture):
    """Befund 5: one transaction, one addressable part per member."""

    def test_joint_event_addresses_one_member_per_item(self):
        self.add_page(DALEN, P41)
        engine, page = ReviewEngine(self.runs[DALEN]), P41
        before = engine.view(page)
        nodes = {n['id']: n for n in before['nodes']}
        unit = lambda ident: next(g for g in before['groups'] if g['id'] == ident)
        item = lambda ident: dict(group_id=ident, revision=before['revision'],
                                  snapshot=unit(ident)['snapshot'], receipt=unit(ident)['receipt'],
                                  displayed=unit(ident)['members'])
        new_member = nodes['d0010']['text'].replace(r'\frac', r'\dfrac')
        events = len(web._events(self.runs[DALEN], page))
        result = engine.act(page, dict(action='correct_units', actor=ACTOR, human_confirmed=True,
                                       items=[dict(item('d0007'), text=nodes['d0007']['text'] + ' Test.'),
                                              dict(item('d0009'), member_id='d0010', text=new_member)]))
        self.assertEqual(result['revision'], before['revision'] + 1)
        self.assertEqual(len(web._events(self.runs[DALEN], page)), events + 1)
        after = {n['id']: n for n in ReviewEngine(self.runs[DALEN]).view(page)['nodes']}
        self.assertEqual(after['d0010']['text'], new_member)
        self.assertEqual(after['d0009']['text'], nodes['d0009']['text'].replace(nodes['d0010']['text'], new_member))
        self.assertEqual(after['d0007']['text'], nodes['d0007']['text'] + ' Test.')


if __name__ == '__main__':
    unittest.main()
