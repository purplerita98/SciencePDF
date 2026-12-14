"""H3.2 / C - Seitenreview als einziger Schreibweg, schreibfreie Diagnose, laufende Version.

Ebenen:

1. Statische Invarianten: CSP-Zeile, keine externen Ressourcen, kein neuer
   POST-Pfad, Version nur ueber GET.
2. ``/api/version`` als echter HTTP-Aufruf gegen den Fixture-Server: Felder,
   64 Hex-Zeichen Build-Hash ueber die vier Startdateien, PID des laufenden
   Fixture-Prozesses, plausibler Startzeitpunkt.
3. Echter Headless-Chrome-Lauf ueber das DevTools-Protokoll (Muster aus
   ``tests/test_h3_semantics_ui.py``): Diagnose-Umschalter, Banner, jeder
   schreibende Knopf wird programmatisch geklickt, Netzwerk und Journal
   werden beobachtet, Rueckweg ins Seitenreview.

Alle Schreibvorgaenge liegen in einer Kopie im temporaeren Verzeichnis.
Port 18768 wird nicht beruehrt, es gibt keine automatische Freigabe.
"""
import hashlib
import json
import os
import re
import socket
import sys
import time
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
# Sowohl ``py -m unittest tests.test_h3_diagnostics_version`` (direkt) als auch der
# discover-Lauf aus tests/ importieren die Nachbarmodule flach - daher beide Pfade setzen.
for _path in (ROOT, ROOT / 'tests'):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from sciencepdf.pipeline.v4 import web  # noqa: E402
from test_h3_q2f import PAGE, RUN, Q2FFixture  # noqa: E402
from test_h3_semantics_ui import Headless, chrome_binary  # noqa: E402

Q2F_PY = ROOT / 'src' / 'sciencepdf' / 'pipeline' / 'v4' / 'q2f.py'
Q2F_HTML = ROOT / 'src' / 'sciencepdf' / 'pipeline' / 'v4' / 'q2f.html'
PAGE_REVIEW_JS = ROOT / 'src' / 'sciencepdf' / 'pipeline' / 'v4' / 'page-review.js'

VERSION_TEXT = 'Diagnose – nur lesend. Bearbeitung und Freigabe nur im Seitenreview.'
BANNER_TEXT = VERSION_TEXT
WRITE_CONTROLS = ['editor-save', 'editor-map', 'editor-region', 'editor-preview',
                  'editor-insert', 'adopt', 'import', 'review-confirm']
CSP_LINE = ("self.send_header('Content-Security-Policy',\"default-src 'none'; style-src 'self' 'unsafe-inline'; "
            "script-src 'self' 'unsafe-inline'; img-src 'self'; connect-src 'self'; base-uri 'none'; "
            "form-action 'none'; frame-ancestors 'none'\")")
# Unveraenderte POST-Oberflaeche (C4: keine neuen Schreib- oder Freigaberouten).
# Nachtraeglich bewusst ergaenzt: /api/job-delete raeumt nur ein Importprotokoll in den
# Papierkorb (JOBS/.trash) - kein Review-, Freigabe- oder Originalpfad.
POST_PATHS = {'/api/browse', '/api/book-labels', '/api/adopt', '/api/import', '/api/resume',
              '/api/job-delete',
              '/api/editor/correct', '/api/editor/insert-row', '/api/editor/region',
              '/api/page-edit', '/api/page-batch', '/api/derivation-layout',
              '/api/q2g/preview', '/api/q2g/confirm', '/api/q2g/status',
              '/api/review', '/api/knowledge-sync', '/api/search', '/api/source'}


def expected_build_digest(directory=Q2F_HTML.parent):
    """Unabhaengige Nachbildung des dokumentierten Build-Hash-Vertrags."""
    digest = hashlib.sha256()
    for name in ('q2f.py', 'q2f.html', 'page-review.js', 'math-render.js', 'page-review.css'):
        digest.update(name.encode('utf8') + b'\0' + (directory / name).read_bytes() + b'\0')
    return digest.hexdigest()


class StaticDiagnosticsVersion(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.py = Q2F_PY.read_text(encoding='utf8')
        cls.html = Q2F_HTML.read_text(encoding='utf8')
        cls.js = PAGE_REVIEW_JS.read_text(encoding='utf8')

    def test_csp_line_is_exactly_the_existing_one(self):
        hits = [line.strip() for line in self.py.splitlines() if "default-src 'none'" in line]
        self.assertEqual(len(hits), 1, 'genau eine CSP-Zeile erwartet')
        self.assertIn(CSP_LINE, hits[0], 'CSP-Zeile wurde veraendert')
        self.assertNotIn('unsafe-eval', hits[0])
        self.assertNotIn('http:', hits[0])

    def test_no_external_resources(self):
        for text, name in ((self.html, 'q2f.html'), (self.js, 'page-review.js')):
            self.assertNotRegex(text, r'<script[^>]+src="https?://', name)
            self.assertNotRegex(text, r'<link[^>]+href="https?://', name)
            self.assertNotRegex(text, r'url\(\s*["\']?https?://', name)
            self.assertNotRegex(text, r'fetch\(\s*["\']?https?://', name)
        html_without_page_review_css = self.html.replace('<link rel="stylesheet" href="/page-review.css">', '')
        self.assertNotRegex(html_without_page_review_css, r'<link\b', 'q2f.html')
        self.assertIn('<link rel="stylesheet" href="/page-review.css">', self.html)
        self.assertIn('<script src="/math-render.js"></script>', self.html)
        self.assertIn('<script src="/page-review.js"></script>', self.html)

    def test_version_route_is_get_only_and_adds_no_post_path(self):
        get_part = self.py.split('def do_GET', 1)[1].split('def do_POST', 1)[0]
        post_part = self.py.split('def do_POST', 1)[1].split('def sync_result', 1)[0]
        self.assertIn("u.path=='/api/version'", get_part, 'GET-Route /api/version fehlt')
        found = set(re.findall(r"'(/api/[a-z0-9/-]+)'", post_part))
        self.assertEqual(found, POST_PATHS, 'POST-Oberflaeche veraendert')
        self.assertNotIn('/api/version', post_part)

    def test_version_payload_has_no_paths_or_secrets(self):
        branch = self.py.split("u.path=='/api/version'", 1)[1].split('elif', 1)[0]
        self.assertIn('version_info()', branch)
        body = self.py.split('def version_info', 1)[1].split('def job', 1)[0]
        for forbidden in ('token', 'secret', 'ROOT', 'APP', 'RUNS', 'HTML', 'str('):
            self.assertNotIn(forbidden, body, 'keine Pfade/Geheimnisse in /api/version: ' + forbidden)

    def test_read_only_is_derived_from_panel_state(self):
        panel = self.html.split('function diagPanelVisible()', 1)[1].split('\n', 1)[0]
        self.assertIn("comparison-panel", panel)
        self.assertIn("integrated-editor", panel)
        self.assertIn('hidden', panel)
        guard = self.html.split('function diagnosticsReadOnly()', 1)[1].split('\n', 1)[0]
        self.assertIn('diagMode', guard)
        self.assertIn('diagPanelVisible()', guard)

    def _diag_controls_source(self):
        return self.html.split('const diagControlIds=[', 1)[1].split('];', 1)[0]

    def test_page_navigation_closes_diagnostics_first(self):
        entry = self.html.split('async function openEntry', 1)[1].split('\nfunction fillNodes', 1)[0]
        self.assertIn('closeDiagnostics(false)', entry,
                      'Seitenwechsel muss den Diagnosezustand vorher abraeumen')
        self.assertLess(entry.index('closeDiagnostics(false)'),
                        entry.index("$('page-review').hidden=true"))
        review_js = PAGE_REVIEW_JS.read_text(encoding='utf8')
        opener = review_js.split('async function openPageReview', 1)[1][:600]
        self.assertIn('closeDiagnostics(false)', opener)
        close = self.html.split('function closeDiagnostics', 1)[1].split('\n}', 1)[0]
        for fragment in ("$('diag-banner').hidden=true", "aria-expanded','false'", "$('page-review').hidden=false"):
            self.assertIn(fragment, close)

    def test_single_open_path_and_permanent_back_path(self):
        self.assertNotIn("for(const id of ['comparison-panel','integrated-editor','knowledge-panel'])",
                         self.html, 'direkter Unhide in openEntry darf nicht zurueckkehren')
        self.assertEqual(self.html.count("$('comparison-panel').hidden=false"), 1,
                         'nur openDiagnostics darf die Einzelansicht einblenden')
        opener = self.html.split('function openDiagnostics()', 1)[1].split('\n}', 1)[0]
        self.assertIn("$('comparison-panel').hidden=false", opener)
        self.assertIn("$('integrated-editor').hidden=false", opener)
        entry = self.html.split('async function openEntry', 1)[1].split('\nfunction fillNodes', 1)[0]
        self.assertIn('openDiagnostics();', entry, 'compare/editor muss ueber openDiagnostics laufen')
        self.assertNotIn("comparison-panel').hidden=false", entry)
        back = self.html.split("$('diag-back').onclick", 1)[1].split('};', 1)[0]
        self.assertIn('diagPanelVisible()', back, 'Rueckweg muss am Panelzustand haengen')
        self.assertNotIn('diagnosticsReadOnly()', back)
        self.assertIn('returnToPageReview(entry,page)', back)

    def test_library_write_paths_are_locked_in_diagnostics(self):
        self.assertIn("writeButton('Metadaten speichern','meta:'+id,", self.html)
        self.assertIn("writeButton('Import fortsetzen','resume:'+e.id+':continue',", self.html)
        self.assertIn("$('import').onclick=async()=>{if(diagnosticsReadOnly())", self.html)
        self.assertIn("if(diagnosticsReadOnly())lockDiagnosticsNode(b)", self.html)
        for path in ("'/api/import'", "'/api/resume'", "'/api/book-labels'"):
            self.assertIn(path, self.html.split('const diagWritePaths', 1)[1][:400])

    def test_every_write_handler_carries_the_read_only_guard(self):
        for opener in ("$('editor-save').onclick=", "$('editor-map').onclick=",
                       "$('editor-insert').onclick=", "$('editor-preview').onclick=",
                       "$('editor-region').onclick=", "$('review-confirm').onclick=",
                       "$('adopt').onclick="):
            segment = self.html.split(opener, 1)[1][:200]
            self.assertIn('diagnosticsReadOnly()', segment, 'Guard fehlt in ' + opener)
        preview = self.html.split('async function showReviewPreview', 1)[1][:260]
        self.assertIn('diagnosticsReadOnly()', preview, 'Guard fehlt in showReviewPreview')
        api = self.html.split('async function api(path,data)', 1)[1][:220]
        self.assertIn('diagWritePaths.has(path)', api, 'Zentraler Schreibschutz fehlt in api()')
        for path in ("'/api/editor/correct'", "'/api/editor/insert-row'", "'/api/editor/region'",
                     "'/api/q2g/preview'", "'/api/q2g/confirm'", "'/api/page-edit'",
                     "'/api/page-batch'", "'/api/adopt'"):
            self.assertIn(path, self.html.split('const diagWritePaths', 1)[1][:320])
        self.assertNotIn('innerHTML', self.html.split('const diagMessage', 1)[1][:4000])

    def test_diagnostics_toggle_keeps_id_and_names_read_only_mode(self):
        self.assertIn('<button id="pr-legacy" aria-expanded="false" aria-controls="comparison-panel">'
                      'Diagnose (nur lesend)</button>', self.html)
        self.assertIn('aria-live="polite" tabindex="-1"', self.html)
        self.assertIn("node.textContent='SciencePDF · Version nicht verfügbar'", self.html)
        self.assertIn("'/api/review'", self.html.split('const diagWritePaths', 1)[1][:460])
        self.assertIn("'review',", self._diag_controls_source())
        self.assertIn("x==='review'&&diagnosticsReadOnly()", self.html)
        self.assertIn("$('review').onclick=async()=>{if(diagnosticsReadOnly())", self.html)
        self.assertIn('id="diag-banner"', self.html)
        self.assertIn('Diagnose – nur lesend. Bearbeitung und Freigabe nur im Seitenreview.', self.html)
        self.assertIn('id="diag-back"', self.html)


class VersionEndpoint(Q2FFixture):
    def get_json(self, suffix):
        with urlopen(self.url + suffix, timeout=30) as response:
            return json.load(response)

    def test_api_version_describes_the_running_process(self):
        payload = self.get_json('/api/version')
        self.assertEqual(set(payload), {'version', 'build_sha256', 'pid', 'started_ns', 'python', 'port'})
        self.assertRegex(payload['version'], r'^\d+\.\d+-h3\.\d+$')
        self.assertRegex(payload['build_sha256'], r'^[0-9a-f]{64}$')
        self.assertEqual(payload['build_sha256'], expected_build_digest())
        self.assertEqual(payload['pid'], os.getpid())
        self.assertEqual(payload['port'], int(self.url.rsplit(':', 1)[1]))
        self.assertEqual(payload['python'], sys.version.split()[0])
        self.assertIsInstance(payload['started_ns'], int)
        now = time.time_ns()
        self.assertGreater(payload['started_ns'], 0)
        self.assertLessEqual(payload['started_ns'], now)
        self.assertLess(now - payload['started_ns'], 24 * 3600 * 10 ** 9)

    def test_version_is_stable_between_requests_and_uncached(self):
        with urlopen(self.url + '/api/version', timeout=30) as response:
            first, headers = json.load(response), {k.lower(): v for k, v in response.headers.items()}
        second = self.get_json('/api/version')
        self.assertEqual(first, second, 'Version darf sich zwischen Anfragen nicht aendern')
        self.assertEqual(headers.get('cache-control'), 'no-store')
        self.assertIn("default-src 'none'", headers.get('content-security-policy', ''))
        self.assertEqual(headers.get('x-content-type-options'), 'nosniff')


class BrowserDiagnostics(Q2FFixture):
    def setUp(self):
        super().setUp()
        binary = chrome_binary()
        if not binary:
            self.skipTest('Chrome nicht installiert (kein --headless=new moeglich)')
        try:
            self.browser = Headless(binary)
        except (OSError, RuntimeError, socket.timeout) as exc:
            self.skipTest('Chrome nicht startbar: %s' % exc)
            return
        self.addCleanup(self.browser.close)
        self.browser.cdp.call('Network.enable')
        self.browser.goto('%s/?review=%s&page=%d' % (self.url, RUN, int(PAGE[1:])))
        self.browser.wait("typeof pr !== 'undefined' && pr && pr.units.length > 0",
                          label='Seitenreview geladen')
        self.browser.wait("!document.getElementById('page-review').hidden", label='Seitenreview sichtbar')

    # -- Bausteine ----------------------------------------------------------
    def js(self, expression):
        return self.browser.cdp.js(expression)

    def posts(self):
        """Netzwerkereignisse einsammeln und POSTs auf /api/ zurueckgeben."""
        self.js('1')                      # Roundtrip: haengende Events abholen
        time.sleep(0.25)
        self.js('1')
        out = []
        for event in self.browser.cdp.events:
            if event.get('method') != 'Network.requestWillBeSent':
                continue
            request = event['params']['request']
            if request.get('method') == 'POST' and '/api/' in request.get('url', ''):
                out.append(request['url'].split('127.0.0.1')[-1])
        return out

    def enter_diagnostics(self):
        self.js("document.getElementById('pr-legacy').click()")
        self.browser.wait("document.getElementById('page-review').hidden === true",
                          label='Seitenreview ausgeblendet')
        self.browser.wait("document.getElementById('comparison-panel').hidden === false",
                          label='Diagnosebereich sichtbar')

    def console_errors(self):
        return [entry for entry in self.browser.cdp.errors() if 'favicon.ico' not in entry]

    # -- (e) Anzeige im Kopf ------------------------------------------------
    def test_header_shows_running_version_and_build_prefix(self):
        payload = json.loads(urlopen(self.url + '/api/version', timeout=30).read())
        prefix = payload['build_sha256'][:8]
        self.browser.wait("(() => {const n=document.getElementById('app-version');"
                          "return !!n && !n.hidden && n.textContent.includes('%s');})()" % payload['version'],
                          label='Versionsanzeige mit Version')
        text = self.js("document.getElementById('app-version').textContent")
        self.assertEqual(text, 'SciencePDF %s · Build %s · PID %d' % (payload['version'], prefix, payload['pid']))
        title = self.js("document.getElementById('app-version').title")
        self.assertIn(payload['build_sha256'], title)
        self.assertRegex(title, r'\d{1,2}\.\d{1,2}\.\d{4}')

    # -- (a)/(b) Umschalter, Banner, keine Schreibpfade ---------------------
    def test_toggle_banner_and_no_write_request_from_diagnostics(self):
        self.assertEqual(self.js("document.getElementById('pr-legacy').textContent.trim()"),
                         'Diagnose (nur lesend)')
        before_events = len(web._events(self.run, PAGE))
        revision = self.js('pr.revision')
        before_posts = len(self.posts())
        self.enter_diagnostics()
        self.browser.wait("document.querySelectorAll('#comparison h3').length > 0",
                          label='Vergleichsansicht vor dem Klicktest geladen')

        banner = json.loads(self.js("""(() => {
            const b = document.getElementById('diag-banner');
            if (!b) return JSON.stringify({found:false});
            const r = b.getBoundingClientRect();
            return JSON.stringify({found:true, role:b.getAttribute('role'), hidden:b.hidden,
                visible:r.width>0 && r.height>0, text:b.textContent.replace(/\\s+/g,' ').trim()});
        })()"""))
        self.assertTrue(banner['found'], 'Diagnose-Banner fehlt')
        self.assertIn(banner['role'], ('note', 'status'), 'Banner braucht role=note/status')
        self.assertTrue(banner['visible'], 'Banner ist nicht sichtbar')
        self.assertIn(BANNER_TEXT, banner['text'])
        self.assertEqual(self.js('document.activeElement.id'), 'diag-banner',
                         'Fokus muss beim Wechsel auf den Banner gehen')
        self.assertTrue(self.js("document.getElementById('review').disabled"),
                        'Gruppenreview-Knopf muss in der Diagnose gesperrt sein')

        controls = json.loads(self.js("""JSON.stringify(%s.map(id => {
            const node = document.getElementById(id);
            return {id:id, found:!!node, disabled:!!node && node.disabled};
        }))""" % json.dumps(WRITE_CONTROLS)))
        for control in controls:
            self.assertTrue(control['found'], 'Bedienelement fehlt: ' + control['id'])
            self.assertTrue(control['disabled'], 'Schreibendes Bedienelement nicht deaktiviert: ' + control['id'])

        # Programmatischer Klick: click() und dispatchEvent (umgeht disabled-Optik).
        clicked = self.js("""(() => {
            const out = [];
            for (const id of %s) {
                const node = document.getElementById(id);
                node.click();
                node.dispatchEvent(new MouseEvent('click', {bubbles:true, cancelable:true, view:window}));
                out.push(id);
            }
            return out.length;
        })()""" % json.dumps(WRITE_CONTROLS))
        self.assertEqual(clicked, len(WRITE_CONTROLS))

        # Dynamisch erzeugte Freigabeknoepfe der Vergleichsansicht sind ebenfalls gesperrt.
        approval = json.loads(self.js("""(() => {
            const out = [];
            for (const b of document.querySelectorAll('#comparison button')) {
                if (!/freigeben|Region prüfen|Mehrblock/i.test(b.textContent)) continue;
                out.push({text:b.textContent.trim(), disabled:b.disabled});
                b.click();
                b.dispatchEvent(new MouseEvent('click', {bubbles:true, cancelable:true, view:window}));
            }
            return JSON.stringify(out);
        })()"""))
        self.assertTrue(approval, 'keine Freigabeknoepfe in der Vergleichsansicht gefunden')
        self.assertTrue(all(item['disabled'] for item in approval),
                        'Freigabeknopf in der Diagnose aktiv: %s' % approval)

        # Direkter Aufruf der alten Vorschau darf ebenfalls keinen Request ausloesen.
        direct = self.js("""(() => {
            if (typeof showReviewPreview !== 'function') return 'fehlt';
            showReviewPreview(null, [20, 20, 100, 80], typeof shownComparison === 'undefined' ? null : shownComparison);
            return document.getElementById('compare-status').textContent;
        })()""")
        self.assertIn('nur lesend', str(direct).lower())

        for target in ('editor-result', 'importError', 'review-status'):
            self.assertIn('nur lesend', self.js("document.getElementById('%s').textContent" % target).lower(),
                          'Guard hat den Klick nicht sichtbar abgewiesen: ' + target)
        self.assertEqual(self.posts()[before_posts:], [], 'Diagnose hat einen Schreib-Request erzeugt')
        self.assertEqual(len(web._events(self.run, PAGE)), before_events, 'Journal wurde in der Diagnose veraendert')
        self.assertEqual(self.js('pr.revision'), revision, 'Revision wurde in der Diagnose veraendert')
        self.assertFalse(self.js("pr.units.some(u => u.state === 'approved')"))

    # -- (c) Diagnosefunktionen bleiben bedienbar ---------------------------
    def test_diagnostics_stay_usable(self):
        self.enter_diagnostics()
        self.browser.wait("document.querySelectorAll('#comparison h3').length > 0",
                          label='Vergleichsansicht geladen')
        comparison = self.js("document.querySelector('#comparison h3').textContent")
        self.assertRegex(comparison, r'd\d{4}')

        nodes = json.loads(self.js("JSON.stringify([...document.getElementById('node').options].map(o => o.value))"))
        self.assertTrue(nodes, 'Knotenliste ist leer')
        self.assertIn(self.js("document.getElementById('node').value"), nodes)
        pages = json.loads(self.js("JSON.stringify([...document.getElementById('page').options].map(o => o.value))"))
        self.assertTrue(pages, 'Seitenwechsel fehlt')

        # Korrekturhistorie wird geladen (GET /api/editor), nicht geschrieben.
        self.browser.wait("document.getElementById('editor-state').textContent.includes('Revision')",
                          label='Editor-/Historienansicht geladen')
        self.assertTrue(self.js("!!document.getElementById('editor-history')"))
        self.assertTrue(self.js("!!document.getElementById('editor-history-panel')"))
        self.js("document.getElementById('editor-history-panel').open = true")
        self.assertTrue(self.js("document.getElementById('editor-history-panel').open"))

        # Quellen-/Journalansicht bleibt abrufbar (POST, aber rein lesend).
        before = len(web._events(self.run, PAGE))
        self.js("(() => {const u=document.getElementById('unit');"
                "u.value='%s/%s';document.getElementById('source').click();})()"
                % (PAGE, nodes[0]))
        self.browser.wait("document.getElementById('knowledge').children.length > 0",
                          label='Quellenansicht antwortet')
        self.assertEqual(len(web._events(self.run, PAGE)), before, 'Quellenabruf hat geschrieben')

        # Vergleich neu laden ueber die Knotenliste.
        self.js("document.getElementById('compare').click()")
        self.browser.wait("document.querySelector('#comparison h3') && "
                          "document.getElementById('compare-status').textContent.includes('Angezeigt')",
                          label='Vergleich erneut geladen')

    # -- (e2) Bibliotheksweg: Quellenvergleich oeffnet die Einzelansicht ----
    def goto_library(self):
        self.browser.goto(self.url + '/')
        self.browser.wait("document.querySelectorAll('#books button').length > 0", label='Bibliothek geladen')
        self.assertTrue(self.js("document.getElementById('page-review').hidden"),
                        'Seitenreview darf auf der Startseite nicht offen sein')

    def open_library_compare(self):
        self.js("""(() => {
            const b = [...document.querySelectorAll('#books button')]
                .find(x => x.textContent.trim() === 'Quellenvergleich');
            if (!b) throw new Error('Quellenvergleich fehlt');
            b.click();
        })()""")
        self.browser.wait("document.getElementById('comparison-panel').hidden === false",
                          label='Bibliotheksweg oeffnet die Einzelansicht')

    def test_library_compare_is_read_only_and_returns(self):
        before_events = len(web._events(self.run, PAGE))
        self.goto_library()
        self.open_library_compare()
        self.browser.wait("document.querySelectorAll('#comparison h3').length > 0",
                          label='Vergleich aus der Bibliothek geladen')
        self.assertTrue(self.js("diagnosticsReadOnly()"), 'Panelzustand muss den Lesemodus erzwingen')
        self.assertEqual(self.js("document.getElementById('diag-banner').getAttribute('role')"), 'note')
        self.assertFalse(self.js("document.getElementById('diag-banner').hidden"))
        self.assertTrue(self.js("document.getElementById('editor-save').disabled"),
                        'editor-save war ueber den Bibliotheksweg aktiv')
        approval = json.loads(self.js("""JSON.stringify([...document.querySelectorAll('#comparison button')]
            .filter(b => /freigeben|Region prüfen|Mehrblock/i.test(b.textContent))
            .map(b => ({text:b.textContent.trim(), disabled:b.disabled})))"""))
        self.assertTrue(approval, 'keine Freigabeknoepfe in der Vergleichsansicht')
        self.assertTrue(all(item['disabled'] for item in approval), 'Freigabeknopf aktiv: %s' % approval)

        before_posts = len(self.posts())
        self.js("""(() => {
            const b = [...document.querySelectorAll('#comparison button')]
                .find(x => /freigeben/i.test(x.textContent));
            b.click(); b.dispatchEvent(new MouseEvent('click',{bubbles:true,cancelable:true,view:window}));
            return true;
        })()""")
        self.assertIn('nur lesend',
                      self.js("document.getElementById('compare-status').textContent").lower())
        self.js("""(() => {for (const b of document.querySelectorAll('#comparison button')) {
            b.click(); b.dispatchEvent(new MouseEvent('click',{bubbles:true,cancelable:true,view:window}));
            } return true})()""")
        self.assertEqual(self.posts()[before_posts:], [], 'Bibliotheksweg hat einen POST erzeugt')
        self.assertEqual(len(web._events(self.run, PAGE)), before_events, 'Journal wurde veraendert')

        self.js("document.getElementById('diag-back').click()")
        self.browser.wait("document.getElementById('page-review').hidden === false",
                          label='Rueckweg aus dem Bibliotheksweg')
        self.browser.wait("typeof pr !== 'undefined' && pr && pr.units.length > 0",
                          label='Seitenreview nach Rueckweg geladen')
        self.assertTrue(self.js("document.getElementById('comparison-panel').hidden"))
        self.assertFalse(self.js("document.getElementById('adopt').disabled"))
        self.assertFalse(self.js("document.getElementById('import').disabled"))
        self.assertEqual(self.console_errors(), [], 'Konsolen-/Seitenfehler im Browser')

    def test_disabled_state_is_restored_exactly(self):
        self.goto_library()
        self.assertFalse(self.js("document.getElementById('adopt').disabled"))

        self.js("document.getElementById('adopt').disabled = true")
        self.js("document.getElementById('adopt').title = 'Eigener Titel'")
        self.open_library_compare()
        self.assertTrue(self.js("document.getElementById('adopt').disabled"))
        self.js("document.getElementById('diag-back').click()")
        self.browser.wait("typeof pr !== 'undefined' && pr && pr.units.length > 0", label='Rueckweg 1')
        self.assertTrue(self.js("document.getElementById('adopt').disabled"),
                        'vorher deaktiviertes #adopt darf nicht entsperrt werden')
        self.assertEqual(self.js("document.getElementById('adopt').getAttribute('title')"), 'Eigener Titel',
                         'title muss exakt wiederhergestellt werden')

        self.js("document.getElementById('adopt').disabled = false")
        self.open_library_compare()
        self.assertTrue(self.js("document.getElementById('adopt').disabled"))
        self.js("document.getElementById('diag-back').click()")
        self.browser.wait("typeof pr !== 'undefined' && pr && pr.units.length > 0", label='Rueckweg 2')
        self.assertFalse(self.js("document.getElementById('adopt').disabled"),
                         'vorher aktives #adopt muss wieder aktiv sein')

    def test_switch_to_page_review_from_diagnostics_resets_state(self):
        before_posts = len(self.posts())
        self.enter_diagnostics()
        self.assertTrue(self.js('diagMode'))
        self.browser.wait("document.querySelectorAll('#books button').length > 0", label='Bibliothek geladen')
        self.js("""(() => {
            const b = [...document.querySelectorAll('#books button')]
                .find(x => x.textContent.trim() === 'Seitenreview');
            if (!b) throw new Error('Seitenreview-Knopf fehlt');
            b.click();
        })()""")
        self.browser.wait("typeof pr !== 'undefined' && pr && pr.units.length > 0 && "
                          "document.getElementById('page-review').hidden === false",
                          label='Seitenreview ueber die Bibliothek geoeffnet')
        self.assertFalse(self.js('diagMode'), 'diagMode blieb nach dem Seitenwechsel true')
        self.assertFalse(self.js('diagnosticsReadOnly()'), 'Seitenreview waere still schreibgesperrt')
        self.assertTrue(self.js("document.getElementById('comparison-panel').hidden"))
        self.assertTrue(self.js("document.getElementById('diag-banner').offsetParent === null"))
        self.assertEqual(self.js("document.getElementById('pr-legacy').getAttribute('aria-expanded')"), 'false')
        self.assertFalse(self.js("document.getElementById('review').disabled"))
        self.assertEqual(self.js("pr.page"), PAGE, 'Seitenreview zeigt die gewaehlte Seite')
        self.browser.wait("document.activeElement.id === 'pr-legacy'",
                          label='Fokus nach dem Bibliothekswechsel auf dem Umschalter')

        # Der Umschalter ist wieder bedienbar und oeffnet die Diagnose erneut.
        self.js("document.getElementById('pr-legacy').click()")
        self.browser.wait("document.getElementById('comparison-panel').hidden === false", label='erneut Diagnose')
        self.assertTrue(self.js("!document.getElementById('diag-banner').hidden"))
        self.assertEqual(self.posts()[before_posts:], [], 'Sequenz hat einen POST erzeugt')
        self.assertEqual(self.console_errors(), [], 'Konsolen-/Seitenfehler im Browser')

    def test_version_fallback_when_api_fails(self):
        self.browser.cdp.call('Network.setBlockedURLs', urls=['*api/version*'])
        self.browser.goto(self.url + '/')
        self.browser.wait("!document.getElementById('app-version').hidden", label='Fallback sichtbar')
        self.assertIn('Version nicht verfügbar',
                      self.js("document.getElementById('app-version').textContent"))
        self.assertTrue(self.js("document.getElementById('app-version').title.length > 0"))
        self.browser.wait("document.querySelectorAll('#books button').length > 0",
                          label='App bleibt bedienbar')

    # -- (d) Rueckweg -------------------------------------------------------
    def test_return_to_page_review_restores_the_working_path(self):
        self.enter_diagnostics()
        self.assertEqual(self.js("document.getElementById('diag-back').textContent.trim()"),
                         'Zurück zum Seitenreview')
        self.js("document.getElementById('diag-back').click()")
        self.browser.wait("document.getElementById('page-review').hidden === false",
                          label='Seitenreview wieder sichtbar')
        self.assertTrue(self.js("document.getElementById('comparison-panel').hidden"))
        self.assertTrue(self.js("document.getElementById('integrated-editor').hidden"))
        self.assertFalse(self.js("document.getElementById('adopt').disabled"),
                         'Arbeitskopie uebernehmen blieb nach dem Rueckweg gesperrt')
        self.assertEqual(self.js("document.getElementById('pr-legacy').textContent.trim()"),
                         'Diagnose (nur lesend)')
        self.assertEqual(self.js('document.activeElement.id'), 'pr-legacy',
                         'Fokus muss nach dem Rueckweg auf dem Umschalter liegen')
        self.assertFalse(self.js("document.getElementById('review').disabled"),
                         'Gruppenreview-Knopf muss nach dem Rueckweg wieder aktiv sein')

        # Und wieder hinein: der Zustand ist sichtbar und der Schalter wirkt erneut.
        self.enter_diagnostics()
        self.assertFalse(self.js("document.getElementById('diag-banner').hidden"))
        self.assertTrue(self.js("document.getElementById('editor-save').disabled"))
        self.assertEqual(self.js('document.activeElement.id'), 'diag-banner',
                         'Fokus muss beim Wechsel in die Diagnose auf dem Banner liegen')
        # Laufende Lesezugriffe abwarten, damit der Browser sauber schliesst.
        self.browser.wait("document.querySelectorAll('#comparison h3').length > 0",
                          label='Vergleich nach erneutem Umschalten')
        self.browser.wait("document.getElementById('editor-state').textContent.includes('Revision')",
                          label='Editor nach erneutem Umschalten')
        self.assertEqual(self.console_errors(), [], 'Konsolen-/Seitenfehler im Browser')


if __name__ == '__main__':
    unittest.main()
