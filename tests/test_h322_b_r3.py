"""H3.2.2 Paket B, Runde 3: Toleranz, Batch-Sperre, Zustandssperre, Journal-Ehrlichkeit.

Abnahmekriterium: die Huelle ist kein Freigabebeleg. Eine angebotene Geometrie
(Huelle oder Teilbox, mit 2 px Koinzidenztoleranz) darf weder im Vorschau- noch im
Batch-Pfad zu einer Freigabe fuehren. Alle Proben laufen auf Temp-Kopien
importierter Arbeitskopien: keine Live-Daten, keine Originale, kein POST gegen
den laufenden Dienst.
"""
import json
import os
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch as mock_patch

from sciencepdf.pipeline.v4 import q2e, q2f, review_engine, q2g, web
from sciencepdf.pipeline.v4.q2g import Controller
from sciencepdf.pipeline.v4.review_engine import ReviewEngine
from sciencepdf.pipeline.v4.structure_projection import CORRECTION_ENGINE, CORRECT_UNITS, apply_corrections

try:
    from tests.test_h322_b_r2 import Fixture, DALEN, P41, P42
except ImportError:
    from test_h322_b_r2 import Fixture, DALEN, P41, P42

ACTOR = 'Isolierte Probe Runde 3, keine menschliche Freigabe'
HULL = [134, 329, 828, 355]      # candidates[0] von d0008 auf Dalen p42
DRAWN = [140, 340, 700, 360]     # unabhaengig aufgezogene Fremdregion
NUDGE = [134, 329, 829, 355]     # 1 px rechts


class Probe(Fixture):
    """Gemeinsame Helfer: angebotene Boxen, Einheiten, HTTP-Status."""

    def engine(self, run):
        """Der Engine des Controllers: nur er signiert die Quittungen der Vorschau."""
        if not hasattr(self, '_controller'):
            self._controller = self.controller()
        return self._controller.engine(run)

    def offers(self, runid=DALEN):
        def boxes(page, node):
            comparison = q2f.compare(self.runs[runid], page, node)
            return q2g.offered_regions(comparison, comparison['size_px'])
        return boxes

    def unit(self, page, node, bbox, runid=DALEN, claim=None):
        view = self.engine(runid).view(page)
        group = next(g for g in view['groups'] if g['id'] == node)
        item = dict(group_id=node, revision=view['revision'], snapshot=group['snapshot'],
                    receipt=group['receipt'], displayed=group['members'], bbox=bbox)
        if claim is not None:
            item['claim'] = claim
        return item

    def claim(self, page, node, bbox, runid=DALEN):
        """Signierter Vorschau-Beleg aus demselben Controller, dessen Engine schreibt.

        Runde 5: eine Freigabe mit Region braucht diesen Beleg; ein blosses `bbox`
        im Batch ist kein Beleg (409/422). Ein angebotener Kandidat oder eine
        Kopie davon liefert keinen Token - genau dafuer ist er da.
        """
        self.engine(runid)  # legt self._controller an; nur er signiert
        result = self._controller.preview(runid, page, node, manual_box=bbox)
        self.assertTrue(result['actionable'], result['notice'])
        self.assertIsNotNone(result['token'])
        return result['token']

    def http_claim(self, page, node, bbox, run=DALEN):
        """Beleg ueber die HTTP-Vorschau des laufenden Servers (eigener Secret)."""
        result = self.preview(run, page, node, manual_box=bbox)
        self.assertTrue(result['actionable'], result['notice'])
        self.assertIsNotNone(result['token'])
        return result['token']

    def get_status(self, path):
        try:
            with urllib.request.urlopen(self.url + path, timeout=120) as response:
                return response.status, json.loads(response.read().decode('utf8'))
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read().decode('utf8'))

    def post_status(self, path, payload):
        request = urllib.request.Request(
            self.url + path, data=json.dumps(payload).encode('utf8'), method='POST',
            headers={'Content-Type': 'application/json', 'X-App-Token': self.token,
                     'Origin': self.url})
        try:
            with urllib.request.urlopen(request, timeout=120) as response:
                return response.status, json.loads(response.read().decode('utf8'))
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read().decode('utf8'))

    def page_batch(self, page, boxes, run=DALEN, claims=None):
        """Batch-POST; `claims` bildet Knoten auf signierte Vorschau-Belege ab.

        Ohne Beleg nimmt der Batch nur bereits bestaetigte Einheiten mit ihrer
        gebuchten Region - fuer eine frische Freigabe ist `claims` Pflicht.
        """
        claims = claims or {}
        review = self.get('/api/page-review?run=%s&page=%s' % (run, page))
        units = []
        for node, bbox in boxes.items():
            unit = next(u for u in review['units'] if u['id'] == node)
            item = dict(group_id=unit['id'], revision=review['revision'],
                        snapshot=unit['snapshot'], receipt=unit['receipt'],
                        displayed=unit['members'], bbox=bbox)
            if node in claims:
                item['claim'] = claims[node]
            units.append(item)
        return self.post_status('/api/page-batch', dict(run=run, page=page, actor=ACTOR,
                                                        confirmed=True, units=units))


class Tolerance(Probe):
    """F1: Koinzidenz mit 2 px Toleranz und IoU-Schwelle statt Pixelgleichheit."""

    def test_offered_hull_variants_are_not_independent(self):
        self.add_page(DALEN, P42)
        controller = self.controller()
        cases = {'exakt': HULL,
                 '1px': NUDGE,
                 '2px': [136, 329, 828, 355],
                 'float': [134.2, 328.6, 827.9, 355.4],
                 'iou': [131, 329, 828, 355]}
        for name, box in cases.items():
            with self.subTest(name):
                result = controller.preview(DALEN, P42, 'd0008', manual_box=box)
                self.assertFalse(result['actionable'])
                self.assertIsNone(result['token'])
                self.assertFalse(result['candidate']['manual_box_independent'])
                self.assertIn('unabhängig', result['notice'])
        # Der IoU-Fall liegt ausserhalb der 2-px-Kanten und muss ueber die Ueberdeckung fallen.
        self.assertGreater(max(abs(a - b) for a, b in zip(cases['iou'], HULL)), 2)
        self.assertGreaterEqual(review_engine.region_iou(cases['iou'], HULL), 0.97)
        self.assertTrue(review_engine.region_coincident(cases['iou'], HULL))

    def test_offered_part_of_a_multiblock_candidate_is_not_independent(self):
        self.add_page(DALEN, P41)
        controller = self.controller()
        comparison = q2f.compare(self.runs[DALEN], P41, 'd0007')
        parts = [part['bbox'] for part in comparison['candidates'][0]['segments']]
        self.assertGreater(len(parts), 1)
        for part in parts:
            nudged = [part[0] + 1, part[1] - 1, part[2], part[3]]
            result = controller.preview(DALEN, P41, 'd0007', manual_box=nudged)
            self.assertIsNone(result['token'], nudged)
            self.assertFalse(result['candidate']['manual_box_independent'], nudged)
        self.assertEqual(comparison['candidates'][0]['segments'][0]['bbox'], parts[0])

    def test_independently_drawn_region_keeps_its_token(self):
        self.add_page(DALEN, P42)
        controller = self.controller()
        # Runde 4: eine 3-px-Verschiebung ist eine Kopie der angebotenen Huelle und
        # keine Zeichnung (REGION_NEAR_TOLERANCE_PX = 4). Unabhaengig ist eine
        # Region, die deutlich ausserhalb liegt - hier unten/seitlich verschoben.
        independent = [144, 344, 690, 362]
        for box in (DRAWN, independent):
            with self.subTest(box):
                result = controller.preview(DALEN, P42, 'd0008', manual_box=box)
                self.assertTrue(result['actionable'])
                self.assertTrue(result['candidate']['manual_box_independent'])
                self.assertIsNotNone(result['token'])
                self.assertEqual(result['token']['claim']['bbox'], box)
        shifted = [137, 332, 825, 352]
        result = controller.preview(DALEN, P42, 'd0008', manual_box=shifted)
        self.assertFalse(result['actionable'])
        self.assertIsNone(result['token'])
        self.assertFalse(result['candidate']['manual_box_independent'])
        self.assertIn('unabhängig', result['notice'])
        self.assertGreater(max(abs(a - b) for a, b in zip(shifted, HULL)), 2)
        import sciencepdf.pipeline.v4.review_gate as gate
        self.assertTrue(gate.region_near(shifted, HULL))


class BatchChoke(Probe):
    """F2: /api/page-batch und ReviewEngine.batch lehnen angebotene Geometrie ab."""

    def test_engine_batch_rejects_offered_hull_and_nudge(self):
        """Huelle/Nudge bleiben unmoegliche Freigaben - nur ist der Weg enger.

        Runde 5 verlangt je Batch-Einheit einen signierten Vorschau-Beleg
        (`claim`). Fuer eine angebotene Huelle gibt es keinen: die Vorschau
        liefert `token=None`. Der Batch mit blossem `bbox` faellt daher schon vor
        der Regionspruefung mit 422 (Beleg fehlt) - eine Huelle kann gar nicht
        erst als Beleg angeboten werden. Die Zusicherung bleibt: kein Ereignis,
        keine Freigabe.
        """
        self.add_page(DALEN, P42)
        run = self.runs[DALEN]
        offers = self.offers()
        events = len(web._events(run, P42))
        for box in (HULL, NUDGE):
            with self.subTest(box):
                self.engine(DALEN)  # legt den signierenden Controller an
                preview = self._controller.preview(DALEN, P42, 'd0008', manual_box=box)
                self.assertFalse(preview['actionable'])
                self.assertIsNone(preview['token'], 'angebotene Geometrie ist kein Beleg')
                engine = self.engine(DALEN)
                with self.assertRaises(web._Problem) as caught:
                    engine.batch(P42, ACTOR, True, [self.unit(P42, 'd0008', box)],
                                 region_offers=offers)
                self.assertEqual(caught.exception.status, 422)
                self.assertIn('Beleg', str(caught.exception))
                self.assertEqual(len(web._events(run, P42)), events)
                group = next(g for g in self.engine(DALEN).view(P42)['groups'] if g['id'] == 'd0008')
                self.assertEqual(group['state'], 'pending')

    def test_mixed_batch_commits_nothing(self):
        self.add_page(DALEN, P42)
        run = self.runs[DALEN]
        events = len(web._events(run, P42))
        offered = self.offers()(P42, 'd0007')[0]
        units = [self.unit(P42, 'd0008', DRAWN, claim=self.claim(P42, 'd0008', DRAWN)),
                 self.unit(P42, 'd0007', offered)]
        with self.assertRaises(web._Problem) as caught:
            self.engine(DALEN).batch(P42, ACTOR, True, units, region_offers=self.offers())
        self.assertEqual(caught.exception.status, 422)
        self.assertEqual(len(web._events(run, P42)), events, 'kein Teil-Commit')
        states = {g['id']: g['state'] for g in self.engine(DALEN).view(P42)['groups']}
        self.assertEqual((states['d0008'], states['d0007']), ('pending', 'pending'))

    def test_batch_cannot_skip_the_region_check(self):
        self.add_page(DALEN, P42)
        run = self.runs[DALEN]
        events = len(web._events(run, P42))
        with self.assertRaises(TypeError):
            self.engine(DALEN).batch(P42, ACTOR, True, [self.unit(P42, 'd0008', DRAWN)])
        self.assertEqual(len(web._events(run, P42)), events)

    def test_http_batch_rejects_offered_hull_copy(self):
        self.add_page(DALEN, P42)
        self.serve()
        before = self.get('/api/page-review?run=%s&page=%s' % (DALEN, P42))['revision']
        # Die Vorschau gibt fuer eine Kopie der Huelle keinen Beleg aus ...
        preview = self.preview(DALEN, P42, 'd0008', manual_box=NUDGE)
        self.assertIsNone(preview['token'])
        # ... und ohne Beleg ist der Batch keine Freigabe (422, Text nennt den Beleg).
        status, body = self.page_batch(P42, {'d0008': NUDGE})
        self.assertEqual(status, 422, body)
        # 4xx-Antworten tragen den Grund als Text (5xx bleiben nichtssagend).
        self.assertIn('Beleg', body)
        review = self.get('/api/page-review?run=%s&page=%s' % (DALEN, P42))
        unit = next(u for u in review['units'] if u['id'] == 'd0008')
        self.assertEqual(unit['state'], 'pending')
        self.assertEqual(review['revision'], before)

    def test_http_batch_accepts_an_independently_drawn_region(self):
        self.add_page(DALEN, P42)
        self.serve()
        claim = self.http_claim(P42, 'd0008', DRAWN)
        status, body = self.page_batch(P42, {'d0008': DRAWN}, claims={'d0008': claim})
        self.assertEqual(status, 200, body)
        review = self.get('/api/page-review?run=%s&page=%s' % (DALEN, P42))
        unit = next(u for u in review['units'] if u['id'] == 'd0008')
        self.assertEqual(unit['state'], 'approved')
        self.assertEqual(unit['source']['bbox'], DRAWN)
        # Eine belegte Zeichnung heisst `drawn_attested`; `drawn` bleibt die
        # unbelegte Body-Behauptung (Runde 4/5).
        self.assertEqual(unit['source']['region_origin'], 'drawn_attested')


class FailClosed(Probe):
    """F3: Vergleichsfehler duerfen nicht als 'nichts angeboten' gelten.

    Runde 4: ein nicht rechenbarer Vergleich ist ein Serverzustand, kein
    Konflikt der Anfrage - 503 (fail-closed) statt 409.
    """

    def boom(self, run, page, node):
        raise RuntimeError('Vergleich ausgefallen')

    def test_comparison_error_yields_no_token(self):
        self.add_page(DALEN, P42)
        controller = Controller(lambda run: self.runs[run], self.boom, q2f.norm)
        with self.assertRaises(web._Problem) as caught:
            controller.preview(DALEN, P42, 'd0008', manual_box=DRAWN)
        self.assertEqual(caught.exception.status, 503)
        self.assertIn('nicht prüfbar', str(caught.exception))
        with self.assertRaises(RuntimeError):
            controller.offered_boxes(self.runs[DALEN], P42, 'd0008', [1099, 1666])

    def test_http_comparison_error_is_503_without_token(self):
        self.add_page(DALEN, P42)
        self.serve()
        self.server.app.q2g.compare = self.boom
        status, body = self.post_status('/api/q2g/preview', dict(run=DALEN, page=P42, node='d0008',
                                                                 ids=None, manual_box=DRAWN))
        self.assertEqual(status, 503, body)
        self.assertNotIn('token', body)
        # 5xx-Texte sind fuer den Client bewusst nichtssagend; die Details stehen
        # im Serverlog. Entscheidend ist: kein Beleg, kein 200.
        self.assertIn('Interner Fehler', body['error'])


class StateLock(Probe):
    """Zustandssperre: freigegebene Gruppen sind fuer alle Schreibrouten gesperrt."""

    def test_approved_group_is_locked_for_every_edit_route(self):
        self.add_page(DALEN, P42)
        self.serve()
        run = self.runs[DALEN]
        events = len(web._events(run, P42))
        status, body = self.page_batch(P42, {'d0008': DRAWN},
                                       claims={'d0008': self.http_claim(P42, 'd0008', DRAWN)})
        self.assertEqual(status, 200, body)
        self.assertEqual(len(web._events(run, P42)), events + 1)
        review = self.get('/api/page-review?run=%s&page=%s' % (DALEN, P42))
        unit = next(u for u in review['units'] if u['id'] == 'd0008')
        engine = self.engine(DALEN)
        view = engine.view(P42)
        group = next(g for g in view['groups'] if g['id'] == 'd0008')
        base = dict(group_id='d0008', revision=view['revision'], snapshot=group['snapshot'],
                    receipt=group['receipt'], displayed=group['members'], actor=ACTOR,
                    human_confirmed=True)
        # Eine bestehende Freigabe wird nie stillschweigend neu freigegeben.
        # Der erste ehrliche Riegel ist 422: fuer eine freigegebene Einheit gibt
        # die Vorschau keinen Beleg, und ohne Beleg ist `map_approve` unmoeglich.
        # Zusaetzlich sperrt die Uebergangstafel selbst mit 409.
        for payload in (dict(base, action='map_approve', bbox=DRAWN, reason='Probe'),):
            with self.subTest(payload['action']):
                with self.assertRaises(web._Problem) as caught:
                    engine.act(P42, payload)
                self.assertEqual(caught.exception.status, 422)
                self.assertIn('Beleg', str(caught.exception))
        import sciencepdf.pipeline.v4.review_gate as review_gate
        with self.assertRaises(web._Problem) as caught:
            review_gate.check_transition(group, 'map_approve')
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(len(web._events(run, P42)), events + 1)
        after = next(g for g in self.engine(DALEN).view(P42)['groups'] if g['id'] == 'd0008')
        self.assertEqual(after['state'], 'approved')
        self.assertEqual(after['source']['bbox'], DRAWN)
        # Eine Korrektur ist die dokumentierte Ausnahme (Schnitt 2): sie ersetzt die
        # ganze Einheit, setzt den Zustand auf `confirmed` (menschlich bestaetigt,
        # nicht freigegeben) und laesst keine Freigabe stehen - der Schritt wird als
        # `corrected` journalisiert.
        status, body = self.post_status('/api/page-edit', dict(run=DALEN, page=P42, data=dict(
            action='correct_units', actor=ACTOR, human_confirmed=True,
            items=[dict(group_id='d0008', revision=review['revision'], snapshot=unit['snapshot'],
                        receipt=unit['receipt'], displayed=unit['members'],
                        text=unit['text'] + ' Zusatz.')])))
        self.assertEqual(status, 200, body)
        self.assertEqual(len(web._events(run, P42)), events + 2)
        self.assertEqual(body['event']['transition'], 'corrected')
        self.assertEqual(body['event']['cause']['kind'], 'human_correction')
        final = self.engine(DALEN).view(P42)
        corrected = next(g for g in final['groups'] if g['id'] == 'd0008')
        self.assertEqual(corrected['state'], 'confirmed')
        self.assertFalse(any(n['approved'] for n in final['nodes'] if n['id'] in corrected['members']))

    def test_preview_and_map_approve_share_the_state_table(self):
        self.add_page(DALEN, P42)
        run = self.runs[DALEN]
        engine = self.engine(DALEN)
        # Derselbe Controller signiert Beleg und schreibt das Ereignis.
        controller = self._controller
        view = engine.view(P42)
        group = next(g for g in view['groups'] if g['id'] == 'd0008')
        self.assertTrue(review_engine.editable(group, 'map_approve'))
        # Widerrufene Gruppen sind in beiden Routen wieder bearbeitbar (F10-Dissens).
        unit = self.unit(P42, 'd0008', DRAWN, claim=self.claim(P42, 'd0008', DRAWN))
        engine.batch(P42, ACTOR, True, [unit], region_offers=self.offers())
        view = engine.view(P42)
        group = next(g for g in view['groups'] if g['id'] == 'd0008')
        engine.act(P42, dict(group_id='d0008', revision=view['revision'], snapshot=group['snapshot'],
                             receipt=group['receipt'], displayed=group['members'], actor=ACTOR,
                             human_confirmed=True, action='revoke', reason='Probe: Region neu prüfen'))
        view = engine.view(P42)
        group = next(g for g in view['groups'] if g['id'] == 'd0008')
        self.assertEqual(group['state'], 'revoked')
        self.assertTrue(review_engine.editable(group, 'map_approve'))
        result = controller.preview(DALEN, P42, 'd0008', manual_box=DRAWN)
        self.assertTrue(result['actionable'])
        self.assertIsNotNone(result['token'])
        engine.act(P42, dict(group_id='d0008', revision=view['revision'], snapshot=group['snapshot'],
                             receipt=group['receipt'], displayed=group['members'], actor=ACTOR,
                             human_confirmed=True, action='map_approve', bbox=DRAWN,
                             reason='Probe erneut', claim=result['token']))
        view = engine.view(P42)
        group = next(g for g in view['groups'] if g['id'] == 'd0008')
        self.assertEqual(group['state'], 'approved')
        self.assertFalse(review_engine.editable(group, 'map_approve'))
        self.assertFalse(controller.preview(DALEN, P42, 'd0008', manual_box=DRAWN)['actionable'])
        with self.assertRaises(web._Problem):
            # Derselbe (jetzt veraltete) Beleg belegt keine neue Freigabe.
            engine.act(P42, dict(group_id='d0008', revision=view['revision'], snapshot=group['snapshot'],
                                 receipt=group['receipt'], displayed=group['members'], actor=ACTOR,
                                 human_confirmed=True, action='map_approve', bbox=DRAWN,
                                 reason='Probe erneut', claim=result['token']))

    def test_correct_on_approved_group_drops_every_approval(self):
        # Dokumentierter Vertrag der WebUI: eine Korrektur ersetzt die ganze Einheit,
        # deshalb faellt jede Freigabe - sie wird nicht stillschweigend uebernommen.
        self.add_page(DALEN, P42)
        self.serve()
        status, body = self.page_batch(P42, {'d0008': DRAWN},
                                       claims={'d0008': self.http_claim(P42, 'd0008', DRAWN)})
        self.assertEqual(status, 200, body)
        run = self.runs[DALEN]
        engine = self.engine(DALEN)
        view = engine.view(P42)
        group = next(g for g in view['groups'] if g['id'] == 'd0008')
        text = next(n for n in view['nodes'] if n['id'] == 'd0008')['text']
        result = engine.act(P42, dict(action='correct', group_id='d0008', revision=view['revision'],
                                      snapshot=group['snapshot'], receipt=group['receipt'],
                                      displayed=group['members'], actor=ACTOR,
                                      human_confirmed=True, text=text + ' Zusatz.'))
        after = engine.view(P42)
        group = next(g for g in after['groups'] if g['id'] == 'd0008')
        self.assertEqual(group['state'], 'confirmed')
        self.assertFalse(any(n['approved'] for n in after['nodes'] if n['id'] in group['members']))
        self.assertEqual(after['revision'], result['revision'])

    def test_one_transition_table_for_every_write_route(self):
        # Die Autoritaet liegt im Gate-Modul, nicht in einer Route.
        import sciencepdf.pipeline.v4.review_gate as gate
        self.assertIs(review_engine.EDITABLE_STATES, gate.TRANSITIONS)
        table = gate.TRANSITIONS
        # Runde 4 hat die Tabelle um die geschlossenen Uebergaenge erweitert
        # (confirm, defer, unmap, reopen, hint, ...). Die Runde-3-Aktionen bleiben
        # vollstaendig darin; jede Aktion nennt from/to und nur bekannte Zustaende.
        self.assertLessEqual({'map', 'map_approve', 'approve', 'correct',
                              'correct_units', 'revoke'}, set(table))
        for action, spec in table.items():
            with self.subTest(action):
                self.assertIn('to', spec)
                self.assertIsInstance(spec['from'], tuple)
                self.assertTrue(set(spec['from']) <= set(gate.STATES))
                for state in spec.get('atomic_from', ()):
                    self.assertIn(state, gate.STATES)
                if spec['to'] is not None:
                    self.assertIn(spec['to'], gate.STATES)
        for action in ('map_approve', 'approve'):
            # Eine Freigabe entsteht nie aus einer bestehenden Freigabe ...
            self.assertNotIn('approved', table[action]['from'])
            self.assertNotIn('partial', table[action]['from'])
            # ... und eine frische Einheit ist weiterhin freigebbar: `approve`
            # als quittierter Direktuebergang pending -> approved
            # (`approval_without_source`), `map_approve` atomar, weil der Beleg
            # den Schritt ueber `confirmed` rechtfertigt. Keine erfundene Stufe.
            reachable = (table[action]['from'] + table[action].get('atomic_from', ())
                         + table[action].get('direct_from', ()))
            self.assertIn('pending', reachable)
        # `correct`/`correct_units` sind die dokumentierte Ausnahme: die ganze
        # Einheit wird ersetzt, die Freigaben fallen mit Ursache (kein stilles
        # Ueberschreiben) und der Mensch bestaetigt den neuen Text (`confirmed`).
        for action in ('correct', 'correct_units'):
            # Eine bestehende Freigabe wird nie still ersetzt: sie faellt zuerst
            # dokumentiert (`revoke_from` -> revoke mit cause `replaced`), dann
            # wird der korrigierte Text als `confirmed` bestaetigt.
            states = table[action]['from'] + table[action].get('revoke_from', ())
            self.assertIn('approved', states)
            self.assertIn('partial', states)
            self.assertEqual(table[action]['to'], 'confirmed')
        # Widerruf ist der einzige Weg aus einer Freigabe heraus.
        self.assertIn('approved', table['revoke']['from'])
        self.assertIn('partial', table['revoke']['from'])
        self.assertEqual(table['revoke']['to'], 'revoked')
        self.assertTrue(table['revoke'].get('reason'))
        self.assertEqual(table['map']['to'], 'proposed')
        self.assertEqual(table['map_approve']['to'], 'approved')
        self.assertEqual(table['confirm']['to'], 'confirmed')
        for route, actions in gate.ROUTE_ACTIONS.items():
            self.assertIsInstance(actions, tuple)
        self.assertIn('map_approve', gate.ROUTE_ACTIONS['/api/page-batch'])
        self.assertIn('map_approve', gate.ROUTE_ACTIONS['/api/pages/*/engine'])
        # Die Vorschau ist kein Schreibpfad und steht deshalb nicht in der Tafel
        # (Default Deny: die Route ist unbekannt, jede Aktion dort ist 422).
        self.assertNotIn('/api/q2g/preview', gate.ROUTE_ACTIONS)
        with self.assertRaises(web._Problem) as caught:
            gate.check_route('/api/q2g/preview', 'map_approve')
        self.assertEqual(caught.exception.status, 422)


class JournalHonesty(Probe):
    """Unveraenderte Mitglieder behaupten keinen menschlichen Widerruf."""

    def correct_owner(self, run, engine, page='d0007'):
        before = engine.view(P41)
        group = next(g for g in before['groups'] if g['id'] == page)
        nodes = {n['id']: n for n in before['nodes']}
        return engine.act(P41, dict(action='correct_units', actor=ACTOR, human_confirmed=True,
                                    items=[dict(group_id=page, revision=before['revision'],
                                                snapshot=group['snapshot'], receipt=group['receipt'],
                                                displayed=group['members'],
                                                text=nodes[page]['text'] + ' Zusatz.')]))

    def test_unchanged_member_is_not_a_human_revoke(self):
        self.add_page(DALEN, P41)
        run = self.runs[DALEN]
        engine = self.engine(DALEN)
        before = engine.view(P41)
        text_before = {n['id']: n['text'] for n in before['nodes']}
        approved_before = {n['id']: n['approved'] for n in before['nodes']}
        events = len(web._events(run, P41))
        self.correct_owner(run, engine)
        snap, _, projection = ReviewEngine(run)._snapshot(P41)
        record = projection.group_events['d0007'][-1][1]
        decisions = {d['node_id']: d for d in record['decisions']}
        # Die Einheit wird vollstaendig dokumentiert, aber nur veraenderte Mitglieder
        # erhalten einen Eintrag - kein Widerruf ohne Widerrufenden.
        self.assertEqual(record['displayed'], ['d0007', 'd0008'])
        self.assertEqual(decisions['d0007']['action'], 'correct')
        self.assertIs(decisions['d0007']['human_confirmed'], True)
        self.assertNotIn('d0008', decisions, 'unveraendertes Mitglied ohne Widerruf')
        self.assertEqual([d for d in record['decisions'] if d['action'] == 'revoke'], [])
        self.assertEqual(len(web._events(run, P41)), events + 1)
        self.assertEqual(snap['history'][-1]['engine'], CORRECTION_ENGINE)
        after = ReviewEngine(run).view(P41)
        nodes = {n['id']: n for n in after['nodes']}
        self.assertEqual(nodes['d0008']['text'], text_before['d0008'])
        self.assertEqual(nodes['d0008']['approved'], approved_before['d0008'])
        self.assertEqual(next(g for g in after['groups'] if g['id'] == 'd0007')['state'], 'confirmed')

    def test_falling_approval_is_documented_with_its_cause(self):
        self.add_page(DALEN, P41)
        run = self.runs[DALEN]
        prefix = len(web._events(run, P41))
        self.correct_owner(run, self.engine(DALEN))
        source = run / 'review' / P41 / f'{prefix + 1:012}.json'
        event = json.loads(source.read_text(encoding='utf8'))
        # Der Prefix ohne diese Korrektur: dieselbe Projektion, die act() gesehen hat.
        source.unlink()
        fresh = ReviewEngine(run)
        snap, _, projection = fresh._snapshot(P41)
        node = projection.lookup['d0008']
        projected = (projection.decision(node) or node)['text']
        # Die Zustandssperre versperrt diesen Weg ueber die API; hier wird die
        # Projektionsregel direkt gegen eine zuvor erteilte Freigabe geprueft.
        projection.latest['d0008'] = dict(node_id='d0008', action='approve', text=projected,
                                          node_sha256=projection.node_sha(node),
                                          draft_sha256=snap['draft_sha256'],
                                          image_sha256=snap['image_sha256'], actor=ACTOR,
                                          at=datetime.now(timezone.utc).isoformat(),
                                          group_id='d0007', human_confirmed=True)
        self.assertEqual(projection.decision(node)['action'], 'approve')
        # Die Freigabe steht nur in der Projektion, nicht im Journal. Der Replay leitet den
        # Vorzustand der Korrekturstufe aus dieser Projektion ab und uebernimmt ihn nicht
        # aus dem Ereignis (H3.2.2 P1). Die Kettenpruefung selbst: test_h322_blocker_journal.
        from sciencepdf.pipeline.v4.review_gate import expected_transitions
        derived = projection.legacy_state('d0007', prefix)
        chain = expected_transitions('correct_units', derived)
        for item in event['items']:
            if item['group_id'] == 'd0007':
                item.update(previous_state=derived, transitions=chain, state_after=chain[-1])
        apply_corrections(projection, prefix, event)
        decision = projection.latest['d0008']
        self.assertEqual(decision['action'], 'revoke')
        self.assertIs(decision['human_confirmed'], False)
        self.assertEqual(decision['approval_effect'], 'revoked')
        self.assertEqual(decision['approval_cause']['kind'], 'bound_member_correction')
        self.assertEqual(decision['approval_cause']['corrected'], ['d0007'])
        self.assertIn('Mitglied', decision['approval_cause']['reason'])
        # Die Freigabe ist gefallen, der Text bleibt unveraendert.
        self.assertEqual(projection.decision(node)['action'], 'revoke')
        self.assertEqual(projection.decision(node)['text'], projected)


class RegionOrigin(Probe):
    """F4: Provenienz der Region wird validiert und in source persistiert."""

    def act_args(self, view, group, **extra):
        return dict(dict(group_id=group['id'], revision=view['revision'], snapshot=group['snapshot'],
                         receipt=group['receipt'], displayed=group['members'], actor=ACTOR,
                         human_confirmed=True, action='map_approve', bbox=DRAWN,
                         reason='Probe Region'), **extra)

    def test_region_origin_is_validated_and_persisted(self):
        self.add_page(DALEN, P42)
        run = self.runs[DALEN]
        engine = self.engine(DALEN)
        view = engine.view(P42)
        events = len(web._events(run, P42))
        group = next(g for g in view['groups'] if g['id'] == 'd0008')
        # Runde 5: die Herkunft kommt ausschliesslich aus dem signierten Beleg.
        # Jede Angabe im Body ist ein Eingabefehler (400) - auch `offered`.
        for value in ('offered', 'gezeichnet', 'drawn'):
            with self.subTest(value):
                payload = self.act_args(view, group)
                payload['region_origin'] = value
                with self.assertRaises(web._Problem) as caught:
                    engine.act(P42, payload)
                self.assertEqual(caught.exception.status, 400)
                self.assertIn('Freigabebeleg', str(caught.exception))
        self.assertEqual(len(web._events(run, P42)), events)
        # Mit Beleg entsteht die Freigabe; die gebuchte Herkunft ist `drawn`.
        engine.act(P42, self.act_args(view, group, claim=self.claim(P42, 'd0008', DRAWN)))
        after = next(g for g in ReviewEngine(run).view(P42)['groups'] if g['id'] == 'd0008')
        self.assertEqual(after['source']['region_origin'], 'drawn_attested')
        self.assertEqual(after['state'], 'approved')

    def test_legacy_map_approve_without_origin_stays_readable(self):
        self.add_page(DALEN, P42)
        run = self.runs[DALEN]
        prefix = len(web._events(run, P42))
        engine = self.engine(DALEN)
        view = engine.view(P42)
        group = next(g for g in view['groups'] if g['id'] == 'd0008')
        engine.act(P42, self.act_args(view, group, claim=self.claim(P42, 'd0008', DRAWN)))
        path = run / 'review' / P42 / f'{prefix + 1:012}.json'
        event = json.loads(path.read_text(encoding='utf8'))
        event.pop('region_origin')
        path.write_bytes(web._json(event))
        after = next(g for g in ReviewEngine(run).view(P42)['groups'] if g['id'] == 'd0008')
        self.assertEqual(after['state'], 'approved')
        self.assertNotIn('region_origin', after['source'])
        self.assertEqual(after['source']['bbox'], DRAWN)


class ErrorPaths(Probe):
    """F6: Fehlerpfade nach dem Commit und interne Ausnahmen."""

    def test_failed_temp_cleanup_does_not_fail_the_commit(self):
        self.add_page(DALEN, P42)
        self.serve()
        run = self.runs[DALEN]
        review = run / 'review' / P42
        prefix = len(web._events(run, P42))
        real_unlink = os.unlink

        def flaky(name, *args, **kwargs):
            if Path(name).parent == review and Path(name).suffix != '.json':
                raise OSError('Datei gesperrt')
            return real_unlink(name, *args, **kwargs)

        claim = self.http_claim(P42, 'd0008', DRAWN)
        with mock_patch('os.unlink', side_effect=flaky):
            status, body = self.page_batch(P42, {'d0008': DRAWN}, claims={'d0008': claim})
        self.assertEqual(status, 200, body)
        self.assertTrue((review / f'{prefix + 1:012}.json').is_file())
        leftovers = [p for p in review.iterdir() if p.suffix != '.json']
        self.assertEqual(len(leftovers), 1, 'die gesperrte Temp-Datei bleibt liegen')
        self.assertEqual(ReviewEngine(run).view(P42)['revision'], prefix + 1)

    def test_internal_failure_is_500_with_a_fixed_message(self):
        self.add_page(DALEN, P42)
        self.serve()
        with mock_patch.object(q2f, 'present_page', side_effect=RuntimeError('Boom im Kern')):
            status, body = self.get_status('/api/page-review?run=%s&page=%s' % (DALEN, P42))
        self.assertEqual(status, 500)
        self.assertNotIn('Boom', body['error'])
        self.assertIn('Interner Fehler', body['error'])
        with mock_patch.object(ReviewEngine, 'batch', side_effect=RuntimeError('Boom im Kern')):
            status, body = self.page_batch(P42, {'d0008': DRAWN},
                                           claims={'d0008': self.http_claim(P42, 'd0008', DRAWN)})
        self.assertEqual(status, 500)
        self.assertNotIn('Boom', body['error'])
        self.assertIn('Interner Fehler', body['error'])

    def test_confirm_after_commit_reports_recorded_but_unverified(self):
        self.add_page(DALEN, P42)
        self.serve()
        run = self.runs[DALEN]
        preview = self.preview(DALEN, P42, 'd0008', manual_box=DRAWN)
        self.assertIsNotNone(preview['token'])
        prefix = len(web._events(run, P42))
        # Die erste Ansicht gehoert zur Vorbedingung, die zweite zur Verifikation
        # nach dem Commit; nur die zweite faellt hier aus.
        real_view, calls = ReviewEngine.view, []

        def flaky_view(engine, page):
            calls.append(page)
            if len(calls) > 1:
                raise RuntimeError('Verifikation ausgefallen')
            return real_view(engine, page)

        with mock_patch.object(ReviewEngine, 'view', autospec=True, side_effect=flaky_view):
            status, body = self.post_status('/api/q2g/confirm', dict(token=preview['token'],
                                                                    actor=ACTOR, confirmed=True))
        self.assertEqual(status, 200, body)
        self.assertIs(body['recorded'], True)
        self.assertIs(body['verified'], False)
        self.assertIn('Zustand', body['notice'])
        self.assertEqual(len(web._events(run, P42)), prefix + 1)
        group = next(g for g in ReviewEngine(run).view(P42)['groups'] if g['id'] == 'd0008')
        self.assertEqual(group['state'], 'approved')


class Perf(Probe):
    """F5: collect_checked einmal pro Anfrage statt mehrfach."""

    def test_confirm_checks_the_knowledge_contract_once(self):
        self.add_page(DALEN, P42)
        self.serve()
        real = q2e.collect_checked
        calls = []

        def counted(run, *args, **kwargs):
            calls.append(str(run))
            return real(run, *args, **kwargs)

        with mock_patch.object(q2f, 'sync_result', return_value={'status': 'skipped'}), \
                mock_patch.object(q2e, 'collect_checked', side_effect=counted):
            preview = self.preview(DALEN, P42, 'd0008', manual_box=DRAWN)
            self.assertEqual(len(calls), 1)
            status, body = self.post_status('/api/q2g/confirm', dict(token=preview['token'],
                                                                   actor=ACTOR, confirmed=True))
        self.assertEqual(status, 200, body)
        self.assertEqual(len(calls), 2, 'je Anfrage genau eine Integritaetspruefung')


class Gate(Probe):
    """Eine Zustands-/Provenienztafel im Gate-Modul; jede Route geht hindurch."""

    def act_base(self, view, group, **extra):
        return dict(dict(group_id=group['id'], revision=view['revision'], snapshot=group['snapshot'],
                         receipt=group['receipt'], displayed=group['members'], actor=ACTOR,
                         human_confirmed=True), **extra)

    def test_attestation_needs_documented_provenance(self):
        import sciencepdf.pipeline.v4.review_gate as gate
        claim = dict(run=DALEN, page=P42, group='d0008', revision=3, snapshot='s',
                     receipt='r', bbox=DRAWN, hashes={}, provenance={'kind': 'manual'})
        # Runde 4: eine geprueft belegte Zeichnung heisst `drawn_attested`
        # (ATTESTED_ORIGIN), nicht `drawn` - `drawn` bleibt die Body-Behauptung.
        self.assertTrue(gate.check_attestation(claim, 'drawn_attested'))
        # Ein angebotener Kandidat ist keine unabhaengig belegte Region.
        self.assertTrue(gate.check_attestation(dict(claim, provenance={'kind': 'candidate'}), 'candidate'))
        for broken in (dict(claim, receipt=None), dict(claim, provenance={}),
                       dict(claim, provenance={'kind': 'erfunden'})):
            with self.subTest(broken):
                with self.assertRaises(web._Problem) as caught:
                    gate.check_attestation(broken, 'drawn_attested')
                self.assertEqual(caught.exception.status, 422)
        with self.assertRaises(web._Problem) as caught:
            gate.check_attestation(claim, 'candidate')
        self.assertIn('widerspricht', str(caught.exception))
        # Unattestierte Body-Herkunft ist kein Beleg fuer eine Zeichnung.
        with self.assertRaises(web._Problem) as caught:
            gate.check_attestation(claim, 'drawn')
        self.assertEqual(caught.exception.status, 422)

    def test_route_table_blocks_unlisted_actions(self):
        import sciencepdf.pipeline.v4.review_gate as gate
        self.assertTrue(gate.check_route('/api/page-batch', 'map_approve'))
        self.assertTrue(gate.check_route('/api/page-edit', 'correct_units'))
        for route, action in (('/api/page-batch', 'approve'), ('/api/page-batch', 'correct_units'),
                              ('/api/q2g/preview', 'map_approve')):
            with self.subTest((route, action)):
                with self.assertRaises(web._Problem) as caught:
                    gate.check_route(route, action)
                self.assertEqual(caught.exception.status, 422)
        # Die HTTP-Route selbst weist die Aktion ebenfalls ab (Default Deny = 422,
        # nicht mehr 400: die Huellenpruefung greift vor der Payload-Validierung).
        self.add_page(DALEN, P42)
        self.serve()
        status, body = self.post_status('/api/page-edit', dict(run=DALEN, page=P42, data=dict(
            action='map_approve', actor=ACTOR, human_confirmed=True, bbox=DRAWN)))
        self.assertEqual(status, 422, body)

    def test_revoke_is_the_only_way_out_of_an_approval(self):
        self.add_page(DALEN, P42)
        run = self.runs[DALEN]
        engine = self.engine(DALEN)
        view = engine.view(P42)
        group = next(g for g in view['groups'] if g['id'] == 'd0008')
        # Widerruf ohne Freigabe ist kein Uebergang. (Der Grund ist seit Runde 4
        # Pflicht, darum wird er hier mitgegeben, damit die Zustandsregel greift.)
        with self.assertRaises(web._Problem) as caught:
            engine.act(P42, self.act_base(view, group, action='revoke',
                                          reason='Probe: nichts freigegeben'))
        self.assertEqual(caught.exception.status, 409)
        self.assertIn('nicht erlaubt', str(caught.exception))
        engine.batch(P42, ACTOR, True,
                     [self.unit(P42, 'd0008', DRAWN, claim=self.claim(P42, 'd0008', DRAWN))],
                     region_offers=self.offers())
        view = engine.view(P42)
        group = next(g for g in view['groups'] if g['id'] == 'd0008')
        result = engine.act(P42, self.act_base(view, group, action='revoke',
                                               reason='Probe: Region neu pruefen'))
        event = result['event']
        self.assertEqual(event['transition'], 'revoked')
        self.assertEqual(event['cause']['kind'], 'human_revoke')
        self.assertEqual(len(web._events(run, P42)), view['revision'] + 1)
        after = next(g for g in engine.view(P42)['groups'] if g['id'] == 'd0008')
        self.assertEqual(after['state'], 'revoked')
        self.assertEqual(after['source']['revoked_cause']['kind'], 'human_revoke')

    def test_proposal_step_claims_no_human_decision(self):
        self.add_page(DALEN, P42)
        engine = self.engine(DALEN)
        view = engine.view(P42)
        group = next(g for g in view['groups'] if g['id'] == 'd0008')
        result = engine.act(P42, self.act_base(view, group, action='map', bbox=DRAWN,
                                               reason='Nur Region vorschlagen'))
        event = result['event']
        self.assertEqual(event['transition'], 'proposed')
        self.assertEqual(event['region_origin'], 'drawn')
        self.assertTrue(all(d['human_confirmed'] is False for d in event['decisions']))
        self.assertTrue(all(d['cause']['kind'] == 'state_change' for d in event['decisions']))
        # Ein Vorschlag ist keine Freigabe - und seit Runde 4 ein eigener Zustand.
        after = next(g for g in engine.view(P42)['groups'] if g['id'] == 'd0008')
        self.assertEqual(after['state'], 'proposed')

    def test_correction_event_names_transition_and_cause(self):
        self.add_page(DALEN, P41)
        run = self.runs[DALEN]
        engine = self.engine(DALEN)
        before = engine.view(P41)
        group = next(g for g in before['groups'] if g['id'] == 'd0007')
        nodes = {n['id']: n for n in before['nodes']}
        prefix = len(web._events(run, P41))
        engine.act(P41, dict(action='correct_units', actor=ACTOR, human_confirmed=True,
                             items=[dict(group_id='d0007', revision=before['revision'],
                                         snapshot=group['snapshot'], receipt=group['receipt'],
                                         displayed=group['members'],
                                         text=nodes['d0007']['text'] + ' Zusatz.')]))
        path = run / 'review' / P41 / f'{prefix + 1:012}.json'
        event = json.loads(path.read_text(encoding='utf8'))
        self.assertEqual(event['transition'], 'corrected')
        self.assertEqual(event['cause']['kind'], 'human_correction')
        self.assertEqual(event['cause']['groups'], ['d0007'])
        # Aeltere Ereignisse ohne die additiven Felder bleiben lesbar.
        for key in ('transition', 'cause'):
            event.pop(key)
        path.write_bytes(web._json(event))
        after = ReviewEngine(run).view(P41)
        # Runde 4: die Korrektur setzt die Einheit auf `confirmed` (menschlich
        # bestaetigt, nicht freigegeben; `transition` bleibt "corrected").
        self.assertEqual(next(g for g in after['groups'] if g['id'] == 'd0007')['state'], 'confirmed')


class PresentBudget(Probe):
    """Vorgabe: present() im Kontrollfall van Dalen p000041 <= 350 ms (gemessen)."""

    def test_present_stays_within_budget(self):
        import time
        self.add_page(DALEN, P41)
        run = self.runs[DALEN]
        engine = self.engine(DALEN)
        view, snap, control = engine.knowledge_snapshot(P41)
        from sciencepdf.pipeline.v4 import page_review
        source = web._object(web._read(engine.path, P41, 'source', 'page.json'))
        samples = []
        for _ in range(5):
            start = time.perf_counter()
            page_review.present(view, snap, control, engine.pages(), None, None)
            samples.append((time.perf_counter() - start) * 1000)
        samples.sort()
        self.assertLess(samples[len(samples) // 2], 350, samples)
        print('present p000041 ms: %s' % [round(x, 1) for x in samples])


if __name__ == '__main__':
    unittest.main()
