"""H3.2.2 Paket B, Runde 4: Journal als Zustandsautoritaet, geschlossene
Uebergaenge, ein Gate, ehrliche Ereignisse.

Alle Proben laufen auf Temp-Kopien importierter Arbeitskopien. Keine Live-Daten,
keine Originale, kein POST gegen einen laufenden Dienst ausser dem Testserver.
"""
import json
import os
import re
import threading
import time
import unittest
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch as mock_patch

from sciencepdf.pipeline.v4 import q2f, q2g, review_engine, review_gate, web
from sciencepdf.pipeline.v4.review_engine import ReviewEngine
from sciencepdf.pipeline.v4.structure_projection import CORRECTION_ENGINE

try:
    from tests.test_h322_b_r2 import Fixture, DALEN, P41, P42
except ImportError:
    from test_h322_b_r2 import Fixture, DALEN, P41, P42

ACTOR = 'Isolierte Probe Runde 4, keine menschliche Freigabe'
HULL = [134, 329, 828, 355]      # candidates[0] von d0008 auf Dalen p42
DRAWN = [140, 340, 700, 360]     # unabhaengig aufgezogene Fremdregion
SHIFT3 = [137, 332, 831, 358]    # 3 px je Kante verschoben: IoU < 0.97, trotzdem Kopie
INSIDE = [200, 333, 700, 352]    # ganz in der Huelle
STATE_FIELDS = ('schema', 'previous_state', 'state_after', 'transitions', 'actor',
                'human_confirmed', 'cause')


class Probe(Fixture):
    """Gemeinsame Helfer: angebotene Boxen, Einheiten, HTTP-Status, Journal."""

    def engine(self, run=DALEN):
        if not hasattr(self, '_controller'):
            self._controller = self.controller()
        return self._controller.engine(run)

    def offers(self, runid=DALEN):
        def boxes(page, node):
            comparison = q2f.compare(self.runs[runid], page, node)
            return q2g.offered_regions(comparison, comparison['size_px'])
        return boxes

    def group(self, view, ident):
        return next(g for g in view['groups'] if g['id'] == ident)

    def act_args(self, view, ident, action, **extra):
        group = self.group(view, ident)
        payload = dict(group_id=group['id'], revision=view['revision'], snapshot=group['snapshot'],
                       receipt=group['receipt'], displayed=group['members'], actor=ACTOR,
                       human_confirmed=True, action=action)
        payload.update(extra)
        return payload

    def unit(self, page, node, bbox, runid=DALEN):
        view = self.engine(runid).view(page)
        group = self.group(view, node)
        return dict(group_id=node, revision=view['revision'], snapshot=group['snapshot'],
                    receipt=group['receipt'], displayed=group['members'], bbox=bbox)

    def claim(self, page, node, bbox, runid=DALEN):
        """Signierter Vorschau-Beleg aus dem Controller, dessen Engine schreibt."""
        self.engine(runid)
        result = self._controller.preview(runid, page, node, manual_box=bbox)
        self.assertTrue(result['actionable'], result['notice'])
        self.assertIsNotNone(result['token'])
        return result['token']

    def status(self, path, payload=None, base=None, token=None, header='X-App-Token'):
        base = base or self.url
        request = urllib.request.Request(
            base + path, data=None if payload is None else json.dumps(payload).encode('utf8'),
            method='GET' if payload is None else 'POST',
            headers={'Content-Type': 'application/json',
                     header: token if token is not None else self.token,
                     'Origin': base})
        try:
            with urllib.request.urlopen(request, timeout=120) as response:
                return response.status, json.loads(response.read().decode('utf8'))
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read().decode('utf8'))

    def serve_web(self, runid=DALEN):
        """Der Kern-Server aus web.py (Routen /review und /engine)."""
        server = web._server(self.runs[runid], 0)
        server.source.region_offers = self.offers(runid)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.webbase = 'http://' + server.host
        self.webtoken = server.token
        return self.webbase

    def journal(self, run, page):
        files = sorted((run / 'review' / page).glob('*.json'))
        return [json.loads(path.read_text(encoding='utf8')) for path in files], files


class JournalAuthority(Probe):
    """1) `state_after` des letzten Gruppenereignisses ist die Wahrheit."""

    def test_map_writes_proposed_and_complete_state_fields(self):
        self.add_page(DALEN, P42)
        run = self.runs[DALEN]
        engine = self.engine()
        view = engine.view(P42)
        result = engine.act(P42, self.act_args(view, 'd0008', 'map', bbox=DRAWN,
                                               reason='Nur Region vorschlagen'))
        event = result['event']
        for field in STATE_FIELDS:
            self.assertIn(field, event)
        self.assertEqual(event['previous_state'], 'pending')
        self.assertEqual(event['state_after'], 'proposed')
        self.assertEqual(event['transitions'], ['proposed'])
        self.assertEqual(event['schema'], review_gate.EVENT_SCHEMA)
        self.assertEqual(event['cause']['kind'], 'human_proposal')
        # Ein Vorschlag ist NICHT mehr "pending": der Zustand steht im Journal.
        self.assertEqual(self.group(engine.view(P42), 'd0008')['state'], 'proposed')

    def test_state_after_is_read_instead_of_node_flags(self):
        # Die Anzeige darf aus dem Journal abgeleitet werden, nicht umgekehrt:
        # ein manipuliertes `approved` am Kontrollknoten erzeugt keinen Zustand.
        self.add_page(DALEN, P42)
        run = self.runs[DALEN]
        control_path = run / P42 / 'control' / 'result.json'
        control = json.loads(control_path.read_text(encoding='utf8'))
        for node in control['nodes']:
            if node['id'] == 'd0008':
                node['approved'] = True
        control_path.write_text(json.dumps(control), encoding='utf8')
        view = ReviewEngine(run).view(P42)
        self.assertEqual(self.group(view, 'd0008')['state'], 'pending')
        self.assertFalse(next(n for n in view['nodes'] if n['id'] == 'd0008')['approved'])

    def test_broken_chain_is_an_integrity_error_not_a_client_error(self):
        self.add_page(DALEN, P42)
        run = self.runs[DALEN]
        engine = self.engine()
        view = engine.view(P42)
        engine.act(P42, self.act_args(view, 'd0008', 'map', bbox=DRAWN, reason='Vorschlag'))
        view = engine.view(P42)
        engine.act(P42, self.act_args(view, 'd0008', 'confirm'))
        events, files = self.journal(run, P42)
        # `previous_state` des zweiten Ereignisses auf einen anderen Zustand drehen.
        second = json.loads(files[-1].read_text(encoding='utf8'))
        second['previous_state'] = 'confirmed'
        files[-1].write_bytes(web._json(second))
        with self.assertRaises(web._Problem) as caught:
            ReviewEngine(run).view(P42)
        self.assertEqual(caught.exception.status, 500)
        self.assertIn('inkonsistent', str(caught.exception))

    def test_manipulated_state_after_is_rejected_by_the_chain(self):
        self.add_page(DALEN, P42)
        run = self.runs[DALEN]
        engine = self.engine()
        view = engine.view(P42)
        engine.act(P42, self.act_args(view, 'd0008', 'map', bbox=DRAWN, reason='Vorschlag'))
        events, files = self.journal(run, P42)
        last = json.loads(files[-1].read_text(encoding='utf8'))
        last['state_after'] = 'approved'
        files[-1].write_bytes(web._json(last))
        with self.assertRaises(web._Problem) as caught:
            ReviewEngine(run).view(P42)
        self.assertEqual(caught.exception.status, 500)

    def test_legacy_event_without_state_fields_stays_readable_and_marked(self):
        # Altbestand: map mit human_confirmed=True, ohne Zustandsfelder/Schema.
        self.add_page(DALEN, P42)
        run = self.runs[DALEN]
        engine = self.engine()
        view = engine.view(P42)
        result = engine.act(P42, self.act_args(view, 'd0008', 'map', bbox=DRAWN, reason='alt'))
        path = run / 'review' / P42 / f"{result['revision']:012}.json"
        event = json.loads(path.read_text(encoding='utf8'))
        for field in ('schema', 'previous_state', 'state_after', 'transitions', 'cause'):
            event.pop(field, None)
        path.write_bytes(web._json(event))
        after = ReviewEngine(run).view(P42)
        group = self.group(after, 'd0008')
        self.assertTrue(group['legacy'])
        self.assertEqual(group['source']['legacy_assignment'], True)
        self.assertEqual(group['source']['bbox'], DRAWN)
        self.assertEqual(group['state'], 'proposed')
        # Nicht umgeschrieben: die Datei bleibt der Altbestand.
        self.assertNotIn('state_after', json.loads(path.read_text(encoding='utf8')))

    def test_legacy_chain_map_approve_correct_reads_without_state_fields(self):
        """Altjournal map -> (confirm) -> approve -> correct ohne Runde-4-Felder.

        Der Reader darf solche Ereignisse nicht gegen eine Kette pruefen, die sie
        gar nicht tragen: er leitet den Zustand wie vor dem Umbau ab. Ab dem
        ersten Ereignis MIT Feldern gilt die Kette dann strikt.
        """
        self.add_page(DALEN, P42)
        run = self.runs[DALEN]
        engine = self.engine()
        engine.act(P42, self.act_args(engine.view(P42), 'd0008', 'map', bbox=DRAWN,
                                      reason='Altjournal: Region'))
        engine.act(P42, self.act_args(engine.view(P42), 'd0008', 'confirm'))
        engine.act(P42, self.act_args(engine.view(P42), 'd0008', 'approve',
                                      ack_missing_source=False))
        self.assertEqual(self.group(engine.view(P42), 'd0008')['state'], 'approved')
        text = next(n['text'] for n in engine.view(P42)['nodes'] if n['id'] == 'd0008')
        engine.act(P42, self.act_args(engine.view(P42), 'd0008', 'correct', text=text + ' [alt]'))
        drop = ('schema', 'cause', 'transitions', 'previous_state', 'state_after',
                'transition', 'state_scope')
        events, files = self.journal(run, P42)
        for index, event in enumerate(events):
            for field in drop:
                event.pop(field, None)
            event['review_sha256'] = web._sha(web._json(events[:index]))
            files[index].write_bytes(web._json(event))
        legacy = [json.loads(path.read_text(encoding='utf8')) for path in files]
        self.assertFalse(set(drop) & set(legacy[-1]))
        self.assertEqual([e['operation'] for e in legacy[-4:]],
                         ['map', 'confirm', 'approve', 'correct'])
        # Vor dem correct-Ereignis ist der abgeleitete Zustand `approved` -
        # genau der Zustand, den der Writer als `previous_state` verwendet.
        last = files[-1].read_bytes()
        files[-1].unlink()
        self.assertEqual(self.group(ReviewEngine(run).view(P42), 'd0008')['state'], 'approved')
        files[-1].write_bytes(last)
        after = ReviewEngine(run).view(P42)
        group = self.group(after, 'd0008')
        self.assertTrue(group['legacy'])
        # Nur der Name des Zustands ist neu (`confirmed` statt `corrected`).
        self.assertEqual(group['state'], 'confirmed')
        self.assertEqual(next(n['text'] for n in after['nodes'] if n['id'] == 'd0008'),
                         text + ' [alt]')
        # Ab jetzt gilt die Kette strikt: ein neues Ereignis baut auf `confirmed` auf.
        result = engine.act(P42, self.act_args(engine.view(P42), 'd0008', 'approve',
                                               ack_missing_source=False))
        self.assertEqual(result['event']['previous_state'], 'confirmed')


class ClosedTransitions(Probe):
    """2) Geschlossene Tabelle: jeder Uebergang hat eine Vorbedingung."""

    def test_confirm_is_its_own_transition(self):
        self.add_page(DALEN, P42)
        engine = self.engine()
        view = engine.view(P42)
        # Ohne Vorschlag gibt es nichts zu bestaetigen.
        with self.assertRaises(web._Problem) as caught:
            engine.act(P42, self.act_args(view, 'd0008', 'confirm'))
        self.assertEqual(caught.exception.status, 409)
        engine.act(P42, self.act_args(view, 'd0008', 'map', bbox=DRAWN, reason='Vorschlag'))
        view = engine.view(P42)
        result = engine.act(P42, self.act_args(view, 'd0008', 'confirm'))
        self.assertEqual(result['event']['previous_state'], 'proposed')
        self.assertEqual(result['event']['state_after'], 'confirmed')
        # Aus `proposed` ist eine Freigabe nur ueber `confirm` erreichbar.
        self.assertEqual(self.group(engine.view(P42), 'd0008')['state'], 'confirmed')
        result = engine.act(P42, self.act_args(engine.view(P42), 'd0008', 'approve',
                                               ack_missing_source=True))
        self.assertEqual(result['event']['previous_state'], 'confirmed')
        self.assertEqual(result['event']['state_after'], 'approved')
        self.assertEqual(result['event']['transitions'], ['approved'])

    def test_approve_from_proposal_is_rejected(self):
        self.add_page(DALEN, P42)
        engine = self.engine()
        view = engine.view(P42)
        engine.act(P42, self.act_args(view, 'd0008', 'map', bbox=DRAWN, reason='Vorschlag'))
        view = engine.view(P42)
        with self.assertRaises(web._Problem) as caught:
            engine.act(P42, self.act_args(view, 'd0008', 'approve', ack_missing_source=True))
        self.assertEqual(caught.exception.status, 409)
        self.assertIn('bestätigen', str(caught.exception))

    def test_map_after_approval_is_conflict_until_revoked(self):
        self.add_page(DALEN, P42)
        engine = self.engine()
        view = engine.view(P42)
        engine.act(P42, self.act_args(view, 'd0008', 'approve', ack_missing_source=True))
        view = engine.view(P42)
        with self.assertRaises(web._Problem) as caught:
            engine.act(P42, self.act_args(view, 'd0008', 'map', bbox=DRAWN, reason='neu'))
        self.assertEqual(caught.exception.status, 409)
        self.assertIn('widerrufen', str(caught.exception))
        self.assertEqual(self.group(engine.view(P42), 'd0008')['state'], 'approved')

    def test_approval_from_pending_is_one_honest_step(self):
        """pending -> approved ist EIN quittierter Schritt, keine erfundene Stufe.

        Runde 5: Der frueher atomar mitgeschriebene Zwischenschritt `confirmed`
        hat nie stattgefunden - der Mensch hat ohne Quelle freigegeben, nicht
        zuerst bestaetigt. Das Ereignis journalisiert deshalb `transitions:
        ['approved']` und traegt den Grund selbst (`approval_without_source`,
        `acknowledged: 'missing_source'`). Der belegte Weg ueber die Vorschau
        (`map_approve` mit Claim) schreibt weiterhin beide Stufen - siehe
        `test_q2g_confirm_is_a_gated_route`.
        """
        self.add_page(DALEN, P42)
        engine = self.engine()
        view = engine.view(P42)
        result = engine.act(P42, self.act_args(view, 'd0008', 'approve', ack_missing_source=True))
        event = result['event']
        self.assertEqual(event['previous_state'], 'pending')
        self.assertEqual(event['transitions'], ['approved'])
        self.assertEqual(event['state_after'], 'approved')
        self.assertEqual(event['cause']['kind'], 'approval_without_source')
        self.assertEqual(event['cause']['acknowledged'], 'missing_source')
        self.assertIs(event['ack_missing_source'], True)
        self.assertIs(event['human_confirmed'], True)
        # Der Leser kommt ohne Zweitstufe zum selben Zustand.
        self.assertEqual(self.group(engine.view(P42), 'd0008')['state'], 'approved')

    def test_revoke_needs_a_reason_and_leaves_approval(self):
        self.add_page(DALEN, P42)
        run = self.runs[DALEN]
        engine = self.engine()
        view = engine.view(P42)
        engine.act(P42, self.act_args(view, 'd0008', 'approve', ack_missing_source=True))
        view = engine.view(P42)
        for action in ('revoke', 'defer'):
            with self.subTest(action):
                with self.assertRaises(web._Problem) as caught:
                    engine.act(P42, self.act_args(view, 'd0008', action))
                self.assertEqual(caught.exception.status, 400)
        result = engine.act(P42, self.act_args(view, 'd0008', 'revoke', reason='Hülle war nur Angebot'))
        self.assertEqual(result['event']['state_after'], 'revoked')
        self.assertEqual(result['event']['cause']['reason'], 'Hülle war nur Angebot')
        self.assertEqual(self.group(engine.view(P42), 'd0008')['state'], 'revoked')

    def test_unmapped_state_and_reopen(self):
        self.add_page(DALEN, P42)
        engine = self.engine()
        view = engine.view(P42)
        engine.act(P42, self.act_args(view, 'd0008', 'map', bbox=DRAWN, reason='Vorschlag'))
        view = engine.view(P42)
        result = engine.act(P42, self.act_args(view, 'd0008', 'unmap', reason='falsche Stelle'))
        self.assertEqual(result['event']['state_after'], 'pending')
        engine.act(P42, self.act_args(engine.view(P42), 'd0008', 'defer', reason='später'))
        view = engine.view(P42)
        self.assertEqual(self.group(view, 'd0008')['state'], 'deferred')
        result = engine.act(P42, self.act_args(view, 'd0008', 'reopen'))
        self.assertEqual(result['event']['state_after'], 'pending')

    def test_unknown_action_is_default_deny(self):
        self.add_page(DALEN, P42)
        engine = self.engine()
        view = engine.view(P42)
        with self.assertRaises(web._Problem) as caught:
            engine.act(P42, self.act_args(view, 'd0008', 'freigeben'))
        self.assertEqual(caught.exception.status, 422)


class HonestEvents(Probe):
    """4) Ereignisnamen und human_confirmed stimmen mit der Tat ueberein."""

    def test_proposal_and_deferral_name_what_they_are(self):
        self.add_page(DALEN, P42)
        engine = self.engine()
        view = engine.view(P42)
        result = engine.act(P42, self.act_args(view, 'd0008', 'map', bbox=DRAWN, reason='Vorschlag'))
        decisions = result['event']['decisions']
        self.assertTrue(all(d['action'] == 'proposal' for d in decisions))
        self.assertTrue(all(d['human_confirmed'] is False for d in decisions))
        result = engine.act(P42, self.act_args(engine.view(P42), 'd0008', 'defer', reason='später'))
        self.assertTrue(all(d['action'] == 'deferred' for d in result['event']['decisions']))
        self.assertTrue(all(d['human_confirmed'] is False for d in result['event']['decisions']))
        result = engine.act(P42, self.act_args(engine.view(P42), 'd0008', 'reopen'))
        self.assertTrue(all(d['action'] == 'proposal' for d in result['event']['decisions']))

    def test_approval_claims_human_confirmation_on_both_levels(self):
        self.add_page(DALEN, P42)
        engine = self.engine()
        result = engine.act(P42, self.act_args(engine.view(P42), 'd0008', 'approve',
                                               ack_missing_source=True))
        event = result['event']
        # Ereignis- und Entscheidungsebene sagen dasselbe.
        self.assertIs(event['human_confirmed'], True)
        self.assertTrue(event['decisions'])
        self.assertTrue(all(d['human_confirmed'] is True for d in event['decisions']))
        self.assertTrue(all(d['actor'] == ACTOR for d in event['decisions']))
        # ... und der Grund nennt die Tat: Freigabe ohne Quelle, ausdruecklich
        # quittiert. `human_approval` waere hier eine Beschriftung ohne Beleg.
        self.assertEqual(event['cause']['kind'], 'approval_without_source')
        self.assertEqual(event['cause']['actor'], ACTOR)
        self.assertEqual(event['cause']['acknowledged'], 'missing_source')
        # Mit signiertem Beleg heisst dieselbe Handlung `human_approval` - die
        # Ursache folgt dem Weg, nicht dem Aktionsnamen.
        view = engine.view(P42)
        engine.act(P42, self.act_args(view, 'd0008', 'revoke', reason='Region neu pruefen'))
        view = engine.view(P42)
        claim = self.claim(P42, 'd0008', DRAWN)
        result = engine.act(P42, self.act_args(view, 'd0008', 'map_approve', bbox=DRAWN,
                                               reason='Region am Original geprueft', claim=claim))
        self.assertEqual(result['event']['cause']['kind'], 'human_approval')
        self.assertIs(result['event']['human_confirmed'], True)
        self.assertEqual(result['event']['transitions'], ['confirmed', 'approved'])

    def test_correct_units_journals_only_changed_members(self):
        self.add_page(DALEN, P41)
        run = self.runs[DALEN]
        engine = self.engine()
        view = engine.view(P41)
        group = self.group(view, 'd0007')
        text = next(n for n in view['nodes'] if n['id'] == 'd0007')['text']
        prefix = len(web._events(run, P41))
        engine.act(P41, dict(action='correct_units', actor=ACTOR, human_confirmed=True,
                             items=[dict(group_id='d0007', revision=view['revision'],
                                         snapshot=group['snapshot'], receipt=group['receipt'],
                                         displayed=group['members'], text=text + ' Zusatz.')]))
        event = json.loads((run / 'review' / P41 / f'{prefix + 1:012}.json').read_text(encoding='utf8'))
        self.assertEqual(event['schema'], review_gate.EVENT_SCHEMA)
        # Eine Korrektur bestaetigt den Text (`confirmed`), sie erteilt keine Freigabe.
        self.assertEqual(event['state_after'], 'confirmed')
        self.assertEqual(event['transitions'], ['confirmed'])
        self.assertEqual([i['group_id'] for i in event['items']], ['d0007'])
        self.assertEqual(event['items'][0]['previous_state'], 'proposed')
        _snap, _, projection = engine._snapshot(P41)
        record = projection.group_events['d0007'][-1][1]
        self.assertEqual([d['node_id'] for d in record['decisions']], ['d0007'])
        self.assertEqual(self.group(engine.view(P41), 'd0007')['state'], 'confirmed')


class OneGate(Probe):
    """3) Jede Schreibroute geht durch check_route + check_transition + check_confirmation."""

    def test_route_table_is_closed(self):
        import sciencepdf.pipeline.v4.review_gate as gate
        self.assertEqual(set(gate.STATES), {'pending', 'proposed', 'confirmed', 'approved',
                                            'partial', 'deferred', 'conflict', 'revoked'})
        for action in ('map', 'confirm', 'map_approve', 'approve', 'revoke', 'defer', 'unmap',
                       'reopen', 'hint', 'correct', 'correct_units', 'classify_unit', 'add_unit',
                       'remove_unit', 'insert_table_row'):
            self.assertIn(action, gate.TRANSITIONS)
        self.assertEqual(gate.TRANSITIONS['revoke']['from'], ('confirmed', 'approved', 'partial'))
        self.assertEqual(gate.TRANSITIONS['map']['to'], 'proposed')
        self.assertNotIn('approved', gate.TRANSITIONS['map']['from'])
        self.assertNotIn('partial', gate.TRANSITIONS['map']['from'])
        self.assertEqual(gate.TRANSITIONS['confirm']['from'], ('proposed',))
        for route in ('/api/page-edit', '/api/page-batch', '/api/pages/*/review',
                      '/api/pages/*/engine', '/api/editor/correct', '/api/editor/insert-row',
                      '/api/editor/region', '/api/q2g/confirm'):
            self.assertIn(route, gate.ROUTE_ACTIONS)
        # Die Vorschau gibt nur signierte Token aus und schreibt nichts; sie ist
        # deshalb keine Schreibroute und steht nicht in der Tafel. Default Deny
        # bleibt: jede Aktion auf ihr ist 422.
        self.assertNotIn('/api/q2g/preview', gate.ROUTE_ACTIONS)
        with self.assertRaises(web._Problem) as caught:
            gate.check_route('/api/q2g/preview', 'map_approve')
        self.assertEqual(caught.exception.status, 422)

    def test_unknown_route_is_default_deny(self):
        # Faellt `check_route` aus einer Route heraus, wird dieser Test rot:
        # /api/page-edit darf `map_approve` gar nicht erst sehen.
        import sciencepdf.pipeline.v4.review_gate as gate
        for route in ('/api/unbekannt', '/api/pages/*/loeschen'):
            with self.subTest(route):
                with self.assertRaises(web._Problem) as caught:
                    gate.check_route(route, 'map')
                self.assertEqual(caught.exception.status, 422)
        with self.assertRaises(web._Problem) as caught:
            gate.check_route('/api/page-edit', 'map_approve')
        self.assertEqual(caught.exception.status, 422)

    def test_page_edit_route_has_no_inline_action_list(self):
        self.add_page(DALEN, P42)
        self.serve()
        status, body = self.status('/api/page-edit', dict(run=DALEN, page=P42, data=dict(
            action='map_approve', actor=ACTOR, human_confirmed=True, bbox=DRAWN)))
        self.assertEqual(status, 422, body)
        status, body = self.status('/api/page-edit', dict(run=DALEN, page=P42, data=dict(
            action='erfunden', actor=ACTOR, human_confirmed=True)))
        self.assertEqual(status, 422, body)

    def test_node_route_cannot_approve_a_group_member(self):
        # Beweis aus Runde 3: d0007 wurde ueber /review ohne Gate freigegeben.
        self.add_page(DALEN, P41)
        base = self.serve_web()
        snap = self.status('/api/pages/%s' % P41, base=base, token='', header='X-Review-Token')[1]
        node = next(n for n in snap['nodes'] if n['id'] == 'd0007')
        status, body = self.status('/api/pages/%s/review' % P41, dict(
            action='approve', node_id='d0007', draft_sha256=snap['draft_sha256'],
            node_sha256=node['node_sha256'], revision=node['revision'], text=None),
            base=base, token=self.webtoken, header='X-Review-Token')
        self.assertEqual(status, 409, body)
        self.assertIn('group review endpoint', body['error'])
        # Kein Ereignis ohne actor/human_confirmed/region_origin im Journal.
        events, _ = self.journal(self.runs[DALEN], P41)
        self.assertFalse([e for e in events if e.get('node_id') == 'd0007'])

    def test_engine_route_requires_actor_and_attested_receipt(self):
        self.add_page(DALEN, P42)
        base = self.serve_web()
        view = self.status('/api/pages/%s/engine' % P42, base=base, token=self.webtoken, header='X-Review-Token')[1]
        group = self.group(view, 'd0008')
        payload = dict(group_id='d0008', revision=view['revision'], snapshot=group['snapshot'],
                       receipt=group['receipt'], displayed=group['members'], action='approve',
                       ack_missing_source=True)
        for extra, expected in ((dict(human_confirmed=True), 400),
                                (dict(actor=ACTOR), 400),
                                (dict(actor=ACTOR, human_confirmed=True,
                                      receipt=dict(issued=1, signature='00' * 32)), 409)):
            with self.subTest(expected):
                status, body = self.status('/api/pages/%s/engine' % P42, dict(payload, **extra),
                                           base=base, token=self.webtoken,
                                           header='X-Review-Token')
                self.assertEqual(status, expected, body)

    def test_engine_route_rejects_an_offered_hull(self):
        self.add_page(DALEN, P42)
        base = self.serve_web()
        view = self.status('/api/pages/%s/engine' % P42, base=base, token=self.webtoken, header='X-Review-Token')[1]
        for box in (HULL, SHIFT3, INSIDE):
            with self.subTest(box):
                payload = dict(self.act_args(view, 'd0008', 'map_approve', bbox=box, reason='Hülle'))
                status, body = self.status('/api/pages/%s/engine' % P42, payload,
                                           base=base, token=self.webtoken,
                                           header='X-Review-Token')
                self.assertEqual(status, 422, body)

    def test_batch_route_rejects_a_hull_and_a_three_pixel_copy(self):
        self.add_page(DALEN, P42)
        self.serve()
        review = self.get('/api/page-review?run=%s&page=%s' % (DALEN, P42))
        unit = next(u for u in review['units'] if u['id'] == 'd0008')
        for box in (HULL, SHIFT3, INSIDE):
            with self.subTest(box):
                status, body = self.status('/api/page-batch', dict(
                    run=DALEN, page=P42, actor=ACTOR, confirmed=True,
                    units=[dict(group_id=unit['id'], revision=review['revision'],
                                snapshot=unit['snapshot'], receipt=unit['receipt'],
                                displayed=unit['members'], bbox=box)]))
                self.assertEqual(status, 422, body)

    def test_preview_never_attests_a_shifted_hull(self):
        self.add_page(DALEN, P42)
        controller = self.controller()
        for box in (HULL, SHIFT3, INSIDE):
            with self.subTest(box):
                result = controller.preview(DALEN, P42, 'd0008', manual_box=box)
                self.assertIsNone(result['token'])
                self.assertFalse(result['actionable'])

    def test_q2g_confirm_is_a_gated_route(self):
        self.add_page(DALEN, P42)
        self.serve()
        preview = self.post('/api/q2g/preview', dict(
            run=DALEN, page=P42, node='d0008', ids=None, manual_box=DRAWN))
        self.assertIsNotNone(preview['token'])
        status, body = self.status('/api/q2g/confirm', dict(
            token=preview['token'], actor=ACTOR, confirmed=True))
        self.assertEqual(status, 200, body)
        event, _ = self.journal(self.runs[DALEN], P42)[0][-1], None
        self.assertEqual(event['state_after'], 'approved')
        self.assertEqual(event['transitions'], ['confirmed', 'approved'])
        self.assertEqual(event['region_origin'], 'drawn_attested')
        self.assertEqual(self.group(ReviewEngine(self.runs[DALEN]).view(P42), 'd0008')['state'],
                         'approved')
        # Zweite Bestaetigung derselben (jetzt freigegebenen) Einheit: 409, kein Gate-Bypass.
        status, body = self.status('/api/q2g/confirm', dict(
            token=preview['token'], actor=ACTOR, confirmed=True))
        self.assertEqual(status, 409, body)

    def test_check_confirmation_is_not_dead_code(self):
        import sciencepdf.pipeline.v4.review_gate as gate
        group = dict(state='approved')
        with self.assertRaises(web._Problem) as caught:
            gate.check_confirmation(group, 'map_approve', bbox=DRAWN, origin='drawn')
        self.assertEqual(caught.exception.status, 409)
        # Quittierte Freigabe ohne Quelle ist genau ein Schritt (Runde 5).
        self.assertEqual(gate.check_confirmation(dict(state='pending'), 'approve',
                                                 acknowledged=True, require_ack=True,
                                                 attested=True), ['approved'])
        # Der belegte Weg bleibt zweistufig: der Claim rechtfertigt `confirmed`.
        self.assertEqual(gate.check_confirmation(dict(state='pending'), 'map_approve',
                                                 acknowledged=False, require_ack=False,
                                                 attested=True), ['confirmed', 'approved'])
        with self.assertRaises(web._Problem) as caught:
            gate.check_confirmation(dict(state='pending'), 'approve', acknowledged=False,
                                    require_ack=True, attested=True)
        self.assertEqual(caught.exception.status, 409)
        # Kein toter Code: der Schreiber ruft die Funktion wirklich auf.
        self.add_page(DALEN, P42)
        engine = self.engine()
        view = engine.view(P42)
        real, calls = review_engine.check_confirmation, []

        def spy(*args, **kwargs):
            calls.append((args, kwargs))
            return real(*args, **kwargs)

        with mock_patch.object(review_engine, 'check_confirmation', side_effect=spy):
            engine.act(P42, self.act_args(view, 'd0008', 'approve', ack_missing_source=True))
        self.assertEqual(len(calls), 1, 'approve ohne Gate-Pruefung')
        self.assertEqual(calls[0][0][1], 'approve')
        self.assertIs(calls[0][1].get('acknowledged'), True)
        self.assertIs(calls[0][1].get('attested'), False)


class ErrorStatus(Probe):
    """5) Fehlerstatus: 500 fuer Integritaet, 400 fuer Eingaben, 503 fuer Vergleiche."""

    def test_missing_parameter_is_400(self):
        self.add_page(DALEN, P42)
        self.serve()
        status, body = self.status('/api/page-edit', dict(
            run=DALEN, page=P42, data={'action': 'approve', 'actor': ACTOR}))
        self.assertEqual(status, 400, body)

    def test_unavailable_comparison_is_503_not_conflict(self):
        self.add_page(DALEN, P42)
        broken = q2g.Controller(lambda run: self.runs[run],
                                lambda *a: (_ for _ in ()).throw(RuntimeError('kaputt')), q2f.norm)
        with self.assertRaises(web._Problem) as caught:
            broken.preview(DALEN, P42, 'd0008', manual_box=DRAWN)
        self.assertIn(caught.exception.status, (500, 503))

    def test_publish_oserror_maps_only_permission_errors_to_conflict(self):
        self.add_page(DALEN, P42)
        run = self.runs[DALEN]
        engine = self.engine()
        view = engine.view(P42)
        payload = self.act_args(view, 'd0008', 'map', bbox=DRAWN, reason='Vorschlag')
        for error, expected in ((PermissionError('gesperrt'), 409), (OSError('Platte voll'), 500)):
            with self.subTest(expected):
                with mock_patch('os.link', side_effect=error):
                    with self.assertRaises(web._Problem) as caught:
                        engine.act(P42, payload)
                self.assertEqual(caught.exception.status, expected)

    def test_two_threads_publishing_get_exactly_one_winner(self):
        self.add_page(DALEN, P42)
        run = self.runs[DALEN]
        engine = self.engine()
        view = engine.view(P42)
        first = self.act_args(view, 'd0008', 'map', bbox=DRAWN, reason='Vorschlag A')
        second = dict(self.act_args(view, 'd0008', 'defer', reason='später B'))
        results, errors = [], []

        def run_one(payload):
            try:
                results.append(engine.act(P42, payload))
            except web._Problem as problem:
                errors.append(problem)

        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(run_one, (first, second)))
        self.assertEqual(len(results), 1, errors)
        self.assertEqual(len(errors), 1, errors)
        self.assertEqual(errors[0].status, 409)
        events, _ = self.journal(run, P42)
        self.assertEqual(len(web._events(run, P42)), view['revision'] + 1)
        self.assertTrue(all('schema' in event for event in events[view['revision']:]))


if __name__ == '__main__':
    unittest.main()
