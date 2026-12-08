"""Regression checks using Q2F and temporary copies of imported pages, never live writes."""
import json
import shutil
import subprocess
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from test_h3_q2f import Q2FFixture, ROOT, RUN
from sciencepdf.pipeline.v4 import web

try:
    from playwright.sync_api import expect, sync_playwright
except ImportError:
    expect = None
    sync_playwright = None

PILOT = ROOT / 'ui-work/quality-q2f/review-runs/43da163a76cf4ac19ec8cb724a701415'
if not PILOT.is_dir():
    raise unittest.SkipTest('Fixture fehlt: %s (ui-work/ ist nicht versioniert)' % PILOT)
P41, P42 = 'p000041', 'p000042'


class FollowupFixture(Q2FFixture):
    def setUp(self):
        with patch('test_h3_q2f.FIXTURE', PILOT), patch('test_h3_q2f.PAGE', P41):
            super().setUp()
        shutil.copytree(PILOT / P42, self.run / P42)

    def get(self, path, page, node=None):
        return self.call(f'{path}?run={RUN}&page={page}' + (f'&node={node}' if node else ''))

    def post(self, path, page, **doc):
        with patch('test_h3_q2f.PAGE', page):
            return self.call(path, doc)

    def multi(self):
        """A run the page really carries: two lines after an indented first line."""
        result = self.get('/api/compare', P42, 'd0031')
        return next(c for c in result['candidates'] if len(c['ids']) > 1)


class FollowupAPI(FollowupFixture):
    def test_distinct_semantic_suggestions_do_not_mutate_nodes(self):
        one = self.get('/api/page-review', P41)
        two = self.get('/api/page-review', P42)
        unit = lambda view, ident: next(u for u in view['units'] if u['id'] == ident)
        self.assertEqual(unit(one, 'd0003')['proposed'], 'page_number')
        u = unit(two, 'd0008')
        self.assertEqual((u['kind'], u['role'], u['proposed']), ('paragraph', None, 'definition'))
        self.assertEqual(web._events(self.run, P42), [])

    def test_multi_candidate_has_bound_crop_and_manual_path_but_no_candidate_token(self):
        c = self.multi()
        self.assertEqual(c['ids'], ['b0034', 'b0035'])
        preview = self.post('/api/q2g/preview', P42, node='d0031', ids=c['ids'], manual_box=None)
        self.assertEqual(preview['candidate']['ids'], c['ids'])
        self.assertEqual([p['ids'] for p in preview['candidate']['segments']], [['b0034'], ['b0035']])
        boxes = [p['bbox'] for p in preview['candidate']['segments']]
        self.assertEqual(boxes, [p['bbox'] for p in c['segments']])
        self.assertEqual(boxes, sorted(boxes, key=lambda box: box[1]))
        self.assertFalse(preview['actionable'])
        self.assertIsNone(preview['token'])
        box = preview['candidate']['bbox']
        self.assertEqual(self.post('/api/q2g/preview', P42, node='d0031', ids=None, manual_box=box)['candidate']['bbox'], box)
        with self.assertRaises(HTTPError):
            self.post('/api/q2g/preview', P42, node='d0031', ids=list(reversed(c['ids'])), manual_box=None)
        self.assertEqual(web._events(self.run, P42), [])


NODE_BIN = shutil.which('node')
CHROME_BIN = next((str(p) for p in (
    Path('C:/Program Files/Google/Chrome/Application/chrome.exe'),
    Path('C:/Program Files (x86)/Google/Chrome/Application/chrome.exe')) if p.exists()), None)
DRIVER = ROOT / 'tests/js/review-provenance.test.js'


@unittest.skipIf(not (NODE_BIN and CHROME_BIN), 'Optional: node und Chrome (CDP, ohne Playwright)')
class FollowupProvenanceChrome(FollowupFixture):
    """Zeichenweg und Vorschlagsweg getrennt – im echten Chrome über CDP.

    Playwright ist hier nicht nötig: tests/js/review-provenance.test.js startet ein temporäres
    headless-Chrome, verbindet sich über das DevTools-Protokoll (WebSocket ist in Node >= 22
    eingebaut) und bedient die Produktionsseite mit echten Zeiger- und Tastatureingaben.
    Der Testserver schreibt jeden /api/q2g/preview-Aufruf mit, damit "kein manual_box-POST"
    nicht aus der Oberfläche, sondern serverseitig belegt ist.
    """

    def drive(self, ui=None):
        from sciencepdf.pipeline.v4 import q2g
        calls = []
        original = q2g.Controller.preview

        def record(self_, runid, page, node, ids=None, manual_box=None):
            calls.append({'node': node, 'ids': ids,
                          'manual_box': None if manual_box is None else list(manual_box)})
            return original(self_, runid, page, node, ids=ids, manual_box=manual_box)

        cmd = [NODE_BIN, str(DRIVER), '--url', self.url, '--chrome', CHROME_BIN,
               '--run', RUN, '--page', P42, '--node', 'd0031']
        if ui:
            cmd += ['--ui', ui]
        with patch.object(q2g.Controller, 'preview', record):
            done = subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8', timeout=240)
        lines = [line for line in done.stdout.splitlines() if line.startswith('{')]
        self.assertTrue(lines, 'Treiber ohne JSON-Ausgabe: ' + done.stderr[-800:])
        return json.loads(lines[-1]), calls

    def test_candidate_marking_never_opens_a_manual_review_path(self):
        out, calls = self.drive()
        self.assertTrue(out['ok'], out)
        self.assertEqual(out['consoleErrors'], [])

        mark = out['steps']['mark']
        self.assertIsNone(mark['drawn'], 'Anzeige der Kandidatenbox darf keine Zeichnung erzeugen')
        self.assertIsNone(mark['drawnOwn'], 'manual_box-Quelle muss ohne Zeichnung leer bleiben')
        self.assertEqual(mark['origin'], 'candidate')
        self.assertIn('nur Orientierung', mark['selected'])

        # Anzeige-Wahrheit: der Serverbefund hat Vorrang, ohne Messwert keine Prozentzahl.
        t = out['steps']['tiers']
        self.assertEqual(t['layout']['kind'], 'layout')
        self.assertIn('Layout-Ausschnitt', t['layout']['short'])
        self.assertEqual(t['mark']['kind'], 'layout')
        self.assertIn('Rastermarke', t['mark']['short'])
        self.assertEqual(t['serverMulti']['kind'], 'layout',
                         'bbox_navigation_only des Servers darf nicht als Teilanker/Abweichung gelten')
        self.assertEqual(t['shared']['kind'], 'shared')
        self.assertEqual(t['labelNull'], 'ohne Ähnlichkeitswert · Basis: Layout-Ausschnitt')
        self.assertIn('Rastermarke', t['labelNullMark'])
        self.assertNotIn('%', t['labelNull'])
        self.assertIn('Ähnlichkeit', t['labelNumber'])
        self.assertEqual(t['cardNull'], 'Basis: Rastermarke')
        self.assertNotIn('Ähnlichkeit', t['cardNull'])
        self.assertIn('Ähnlichkeit', t['cardNumber'])

        # Offener Befund der Quellensuche ist in der Karte sichtbar.
        open_ = out['steps']['openFinding']
        self.assertTrue(open_['showsReason'], open_['text'][:300])
        self.assertTrue(open_['showsDraw'], open_['text'][:300])

        # Pfeiltasten auf der Vorschlagsbox: ehrlich als verschobener Vorschlag, keine Zeichnung.
        nudge = out['steps']['nudge']
        self.assertIsNone(nudge['drawn'])
        self.assertIsNone(nudge['drawnOwn'])
        self.assertEqual(nudge['origin'], 'suggestion-nudged')
        self.assertIn('Vorschlag verschoben', nudge['selected'])
        self.assertIn('keine eigene Region', nudge['selected'])
        self.assertNotEqual(nudge['chosen'], mark['chosen'], 'Nudge muss die Anzeige bewegen')

        # Prüfdialog der Hülle: manual_draw_required sichtbar, kein Prüfweg, confirm gesperrt.
        dialog = out['steps']['dialog']
        self.assertTrue(dialog['manualDrawRequired'], dialog['text'][:400])
        self.assertTrue(dialog['confirmDisabled'])
        self.assertFalse(dialog['adoptDrawn'])
        self.assertEqual(dialog['origin'], 'offered', 'Hülle ohne Beleg: Herkunft offered')
        self.assertIn('kein Tokenweg', dialog['originText'])
        self.assertIn('Herkunft der Region', dialog['text'])
        self.assertFalse([b for b in dialog['buttons'] if 'Gezogene Region prüfen' in b])

        # Prüfpfad mit Vorschlagsbox: abgelehnt, kein POST.
        check = out['steps']['checkSuggestion']
        self.assertFalse(check['dialog'], 'Vorschlagsbox darf keinen Prüfdialog öffnen')
        self.assertIn('Nur eine selbst am Original aufgezogene Region ist prüfbar', check['status'])

        # Eigener Zeigerzug: jetzt entsteht die einzige prüfbare Region.
        drag = out['steps']['drag']
        self.assertEqual(drag['origin'], 'drawn')
        self.assertEqual(len(drag['drawn'] or []), 4)
        self.assertEqual(drag['drawnOwn'], drag['drawn'], 'manual_box ist genau die eigene Zeichnung')

        # Positivkontrolle: derselbe Pfad sendet jetzt manual_box – der Test erkennt ihn also.
        self.assertIn('d0031', out['steps']['checkDrawn']['title'])
        drawn = out['steps']['checkDrawn']
        self.assertEqual(drawn['origin'], 'drawn_attested', 'eigene Zeichnung ist belegt (Token vorhanden)')
        self.assertIn('drawn_attested', drawn['originText'])
        self.assertTrue(drawn['confirmEnabled'], 'mit belegter Zeichnung ist der Prüfweg offen')
        # Reihenfolge zählt: erst die Kandidatenvorschau mit ids, dann genau ein manual_box-POST
        # aus der eigenen Zeichnung – vorher nie einer.
        self.assertEqual(len(calls), 2, calls)
        self.assertEqual(calls[0]['ids'], ['b0034', 'b0035'])
        self.assertIsNone(calls[0]['manual_box'])
        self.assertEqual(calls[1]['manual_box'], drag['drawn'])
        self.assertIsNone(calls[1]['ids'])
        # Keine Schreiboperation, keine Freigabe.
        self.assertEqual(web._events(self.run, P42), [])

    def review_ui_server(self):
        from sciencepdf.pipeline.v4 import review_ui
        server = review_ui.make_server(self.run, 0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return 'http://' + server.host

    def test_review_ui_two_step_confirmation_and_reason_rule(self):
        """UI-Runde 4: Bestaetigen ist keine Freigabe, Freigeben setzt confirmed voraus.

        Der Treiber faehrt im echten Chrome: Zeichnung am Original -> map (proposed) ->
        Bestaetigen (confirmed) -> Freigeben (approved) -> Widerruf ohne Grund (gesperrt).
        Serverseitig wird jede engine-Aktion mitgeschrieben, damit "nichts gesendet" und
        "map erzeugt proposed, nicht approved" nicht aus der Oberflaeche behauptet werden.
        """
        from sciencepdf.pipeline.v4 import review_engine
        acts = []
        original = review_engine.ReviewEngine.act

        def record(self_, page, data, route=None):
            try:
                out = original(self_, page, data, route=route)
            except Exception as exc:
                acts.append({'action': data.get('action'), 'reason': data.get('reason'),
                             'status': getattr(exc, 'status', None)})
                raise
            event = (out or {}).get('event') or {}
            acts.append({'action': data.get('action'), 'reason': data.get('reason'),
                         'status': 200, 'state': event.get('state_after'),
                         'previous': event.get('previous_state'),
                         'transitions': event.get('transitions'),
                         'decision': event.get('decision')})
            return out

        ui = self.review_ui_server()
        with patch.object(review_engine.ReviewEngine, 'act', record):
            out, calls = self.drive(ui=ui)
        self.assertTrue(out['ok'], out)
        self.assertEqual(out['consoleErrors'], [])
        self.assertEqual(len(calls), 2, calls)

        steps = out['steps']
        # (0) Ausgangslage: pending ist weder bestaetigbar noch freigebbar.
        initial = steps['uiInitial']
        self.assertEqual((initial['state'], initial['stateAttr']), ('pending', 'pending'))
        self.assertIn('pending', initial['gstate'])
        self.assertFalse(initial['confirmEnabled'], 'pending darf nicht bestaetigbar sein')
        self.assertFalse(initial['approveEnabled'], 'aus pending darf kein Freigabeknopf aktiv sein')

        # (3a) Eigene Zeichnung ist Voraussetzung fuer map.
        self.assertEqual(len(steps['uiDrawn']['drawBox'] or []), 4)
        self.assertTrue(steps['uiDrawn']['mapEnabled'])

        # (4) Grundpflicht: ohne Begruendung bleibt Senden gesperrt (kein POST).
        no_reason = steps['uiMapNoReason']
        self.assertTrue(no_reason['disabledWithoutReason'], no_reason)
        self.assertTrue(no_reason['stillDisabled'], 'Klick auf gesperrtes Senden darf nichts ausloesen')
        self.assertTrue(steps['uiMapDialog']['reason'], 'Grund muss im Dialog sichtbar sein')
        self.assertTrue(steps['uiMapDialog']['sendDisabledBeforeAttest'])
        self.assertTrue(steps['uiMapReady'])

        # (5) map erzeugt proposed – nicht approved, und Bestaetigen ist ein eigener Schritt.
        proposed = steps['uiProposed']
        self.assertEqual((proposed['state'], proposed['stateAttr']), ('proposed', 'proposed'))
        self.assertIn('proposed', proposed['gstate'])
        self.assertIn('NICHT freigegeben', proposed['gstate'])
        self.assertFalse(proposed['approveEnabled'], 'proposed darf NICHT freigebbar sein')
        self.assertTrue(proposed['confirmEnabled'], 'proposed muss bestaetigbar sein')

        # (6) Schritt 1 sagt selbst, dass er keine Freigabe ist.
        confirm = steps['uiConfirmDialog']
        self.assertIn('Schritt 1', confirm['title'])
        self.assertIn('KEINE Freigabe', confirm['text'])
        self.assertEqual(confirm['state'], 'proposed')
        confirmed = steps['uiConfirmed']
        self.assertEqual((confirmed['state'], confirmed['stateAttr']), ('confirmed', 'confirmed'))
        self.assertIn('NICHT freigegeben', confirmed['gstate'])
        self.assertFalse(confirmed['confirmEnabled'], 'confirmed ist nicht erneut bestaetigbar')
        self.assertTrue(confirmed['approveEnabled'], 'erst confirmed macht Freigeben moeglich')

        # Schritt 2 ist die Freigabe und traegt den Zustand confirmed.
        approve = steps['uiApproveDialog']
        self.assertIn('Schritt 2', approve['title'])
        self.assertEqual(approve['state'], 'confirmed')
        approved = steps['uiApproved']
        self.assertEqual((approved['state'], approved['stateAttr']), ('approved', 'approved'))
        self.assertFalse(approved['approveEnabled'])
        self.assertTrue(approved['revokeEnabled'])

        # (7) Widerruf ohne Grund: Senden gesperrt, Server lehnt denselben Payload ab.
        revoke = steps['uiRevokeNoReason']
        self.assertEqual(revoke['reason'], '')
        self.assertTrue(revoke['sendDisabled'], 'Widerruf ohne Grund darf nicht sendbar sein')
        self.assertEqual(steps['uiRevokeRejected']['status'], 400, steps['uiRevokeRejected'])
        self.assertIn('Pflicht', steps['uiRevokeRejected']['body'])
        self.assertIn('revoke', steps['uiRevokeRejected']['body'])
        self.assertTrue(steps['uiRevokeWithReason']['sendEnabledWithReason'])
        self.assertEqual(steps['uiFinal']['state'], 'approved', 'kein stiller Widerruf')

        # Serverseitig: genau map, confirm, approve (200) plus der abgelehnte Widerruf (400).
        self.assertEqual([(a['action'], a['status']) for a in acts],
                         [('map', 200), ('confirm', 200), ('approve', 200), ('revoke', 400)], acts)
        self.assertEqual([a['state'] for a in acts[:3]], ['proposed', 'confirmed', 'approved'])
        self.assertTrue(acts[0]['reason'], 'map braucht einen Grund im Journal')
        self.assertIsNone(acts[3]['reason'], 'der abgelehnte Widerruf hatte keinen Grund')

        # Journal: drei getrennte Aktionen, keine Sammel-/Abkuerzungsaktion.
        events = web._events(self.run, P42)
        self.assertEqual([e['operation'] for e in events], ['map', 'confirm', 'approve'])
        self.assertEqual([e.get('state_after') for e in events], ['proposed', 'confirmed', 'approved'])
        self.assertEqual([e.get('previous_state') for e in events], ['pending', 'proposed', 'confirmed'])
        decisions = [d['action'] for e in events for d in e['decisions']]
        self.assertEqual(decisions, ['proposal', 'confirm', 'approve'],
                         'Entscheidungen heissen proposal/confirm/approve')
        # map ist ein Zustandswechsel, keine menschliche Entscheidung; confirm/approve sind es.
        self.assertEqual([d['human_confirmed'] for e in events for d in e['decisions']],
                         [False, True, True])
        self.assertNotIn('map_approve', [e['operation'] for e in events],
                         'keine Abkuerzung: map und Freigabe bleiben getrennte Ereignisse')

    def test_proposed_parent_stays_an_unconfirmed_row(self):
        """Regression: der Elternvorschlag bleibt reine Hinweiszeile, keine Hierarchieänderung.

        Die sichtbare Seite prüft test_h322_b_r2_ui.ProposedParent mit Playwright; hier steht der
        DOM-freie Riegel, damit die Zusicherung auch ohne Browser läuft.
        """
        source = (ROOT / 'src' / 'sciencepdf' / 'pipeline' / 'v4' / 'page-review.js').read_text(encoding='utf-8')
        hits = [l for l in source.splitlines() if 'proposed_parent' in l]
        self.assertEqual(len(hits), 1,
                         'Der Elternvorschlag darf nur in der Hinweiszeile gelesen werden')
        line = hits[0]
        self.assertIn('Elternvorschlag (unbestätigt)', line)
        self.assertIn('keine Hierarchieänderung', line)
        self.assertIn("pr-proposed-parent", line)
        self.assertNotIn('dataset.parent', line, 'Vorschlag darf kein bestätigtes Elternfeld setzen')
        self.assertNotIn('value=', line, 'Vorschlag darf kein Auswahlfeld vorbelegen')
        self.assertIn('card.dataset.parent=u.parent', source)
        self.assertNotIn('dataset.parent=u.proposed_parent', source)

    def test_only_a_drawn_box_can_become_a_manual_box(self):
        """Struktur der Produktionsstellen: manual_box entsteht nur aus ownBox()."""
        source = (ROOT / 'src' / 'sciencepdf' / 'pipeline' / 'v4' / 'q2f.html').read_text(encoding='utf-8')
        self.assertIn('function ownBox(){return drawnBox&&drawnBoxKey===currentKey()?drawnBox.slice():null}', source)
        self.assertIn('function manualBoxCandidate(){return ownBox()}', source)
        self.assertNotIn('showReviewPreview(null,chosenBox', source)
        self.assertEqual(source.count('showReviewPreview(null,'), 4,
                         'nur: Dialog-Übernahme, typisierte Eingabe (2x), Editor-Knopf')
        self.assertIn('const own=manualBoxCandidate();', source)
        self.assertIn("pendingPreview=independent?", source)


@unittest.skipIf(sync_playwright is None, 'Optional: Playwright and Chrome')
class FollowupChrome(FollowupFixture):
    def browser_page(self):
        pw = self.enterContext(sync_playwright())
        browser = pw.chromium.launch(channel='chrome', headless=True)
        self.addCleanup(browser.close)
        page = browser.new_page(viewport={'width':1440,'height':960})
        page.set_default_timeout(7000)
        self.errors = []
        page.on('pageerror', lambda exc: self.errors.append(str(exc)))
        page.goto(f'{self.url}/?review={RUN}&page=42')
        page.wait_for_function('() => prReady')
        return page

    def test_comparison_tracks_fast_page_and_node_switch_and_blocks_old_dialog(self):
        page = self.browser_page()
        page.locator('.pr-card[data-id="d0008"] button').first.click()
        page.locator('#pr-legacy').click()
        expect(page.locator('#node')).to_have_value('d0008')
        expect(page.locator('#comparison h3')).to_contain_text('d0008')
        held = []
        def hold(route):
            if not held:
                held.append((route, route.fetch()))
            else:
                route.continue_()
        page.route('**/api/compare?*', hold)
        page.locator('#page').select_option(P41)
        page.wait_for_timeout(250)
        self.assertTrue(held)
        expect(page.locator('#comparison h3')).to_have_count(0)
        expect(page.locator('#editor-region')).to_be_disabled()
        page.locator('#page').select_option(P42)
        page.locator('#node').select_option('d0041')
        expect(page.locator('#comparison h3')).to_contain_text('d0041')
        route, response = held[0]
        route.fulfill(response=response)
        expect(page.locator('#comparison h3')).to_contain_text('d0041')
        self.assertIn('page=p000042&sha=', page.locator('#image').get_attribute('src'))
        manual = page.locator('#comparison details').last
        manual.locator('summary').click()
        manual.locator('input').fill('20, 20, 100, 80')
        manual.get_by_role('button',name='Manuelle Region prüfen').click()
        expect(page.locator('#review-confirm')).to_be_enabled()
        page.locator('#review-actor').fill('Test fixture')
        page.locator('#review-check').check()
        # Simulate a selection change while the native modal is open (normal mouse input is modal).
        page.locator('#node').evaluate("e=>{e.value='d0008';e.dispatchEvent(new Event('change'))}")
        expect(page.locator('#review-status')).to_contain_text('Freigabe gesperrt')
        expect(page.locator('#review-confirm')).to_be_disabled()
        page.locator('#review-cancel').click()
        expect(page.locator('#editor-state')).to_contain_text('d0008')
        self.assertEqual(web._events(self.run,P42),[])
        self.assertEqual(self.errors,[])

    def test_slow_original_and_failed_comparison_cannot_enable_old_preview(self):
        page = self.browser_page()
        page.locator('.pr-card[data-id="d0008"] button').first.click()
        page.locator('#pr-legacy').click()
        expect(page.locator('#comparison h3')).to_contain_text('d0008')
        held = []
        def hold_image(route):
            held.append((route, route.fetch()))
        page.route('**/api/image?*page=p000041*',hold_image)
        page.locator('#page').select_option(P41)
        page.wait_for_function("() => document.querySelector('#compare-status').textContent.includes('geladen')")
        for _ in range(30):
            if held:
                break
            page.wait_for_timeout(50)
        self.assertTrue(held)
        expect(page.locator('#image')).to_be_hidden()
        expect(page.locator('#review-confirm')).to_be_disabled()
        page.locator('#page').select_option(P42)
        page.locator('#node').select_option('d0031')
        expect(page.locator('#comparison h3')).to_contain_text('d0031')
        route, response = held[0]
        route.fulfill(response=response)
        sha = self.get('/api/compare',P42,'d0031')['image_sha256']
        expect(page.locator('#image')).to_have_attribute('src',f'/api/image?run={RUN}&page={P42}&sha={sha}')
        button = page.get_by_role('button',name='Mehrblock-Region ansehen').first
        button.click()
        # Die Diagnose ist nur lesend: aus der Huelle fuehrt kein Pruefweg in den Freigabedialog,
        # confirm bleibt gesperrt. Den Zeichenweg selbst belegt tests/js/review-provenance.test.js.
        expect(page.locator('#compare-status')).to_contain_text('Keine Vorschau geöffnet')
        expect(page.locator('#review-dialog')).not_to_be_visible()
        expect(page.locator('#review-confirm')).to_be_disabled()
        expect(page.get_by_role('button',name='Als manuelle Region prüfen')).to_have_count(0)
        expect(page.get_by_role('button',name='Gezogene Region prüfen')).to_have_count(0)
        page.route('**/api/compare?*node=d0041',lambda route:route.abort())
        page.locator('#node').select_option('d0041')
        expect(page.locator('#compare-status')).to_contain_text('nicht verfügbar. Freigabe gesperrt')
        expect(page.locator('#image')).to_be_hidden()
        expect(page.locator('#editor-region')).to_be_disabled()
        self.assertEqual(web._events(self.run,P42),[])
        self.assertEqual(self.errors,[])

    def test_classification_in_seitenreview_and_compare(self):
        page = self.browser_page()
        card = page.locator('.pr-card[data-id="d0008"]')
        expect(card.locator('button').first).to_contain_text('Definition')
        page.locator('#pr-actor').fill('Isolierter Strukturtest')
        card.get_by_role('button',name='Gliederung').click()
        roles = card.get_by_label('Strukturtyp')
        self.assertTrue({'page_number','body','lemma','theorem','definition','toc_entry'} <= set(roles.locator('option').evaluate_all('xs=>xs.map(x=>x.value)')))
        expect(roles).to_have_value('definition')
        roles.select_option('lemma')
        card.get_by_role('button',name='Speichern (keine Freigabe)').click()
        expect(card.locator('button').first).to_contain_text('Lemma')
        expect(card.locator('button').first).not_to_contain_text('Vorschlag')
        page.locator('#pr-legacy').click()
        expect(page.locator('#comparison h3')).to_contain_text('Lemma')
        event, = web._events(self.run,P42)
        self.assertEqual((event['operation'],event['unit']['role']),('classify_unit','lemma'))
        self.assertEqual(self.errors,[])
