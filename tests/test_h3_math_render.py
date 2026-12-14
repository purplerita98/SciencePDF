"""H3.2 – mathematischer Renderer im Seitenreview.

Deckt drei Ebenen ab:
1. Node-Goldens + Haengerfaelle (tests/js/math-render.test.js als Kindprozess),
2. statische Invarianten (kein externer Abruf, keine zweite Renderer-Kopie,
   unveraenderte CSP, beide neuen Routen),
3. Live-Antworten der neuen GET-Routen ueber einen eigenen Fixture-Server
   (Muster aus test_h3_q2f.Q2FFixture, ohne Playwright).
"""
import hashlib
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
V4 = ROOT / 'src' / 'sciencepdf' / 'pipeline' / 'v4'
NODE_TEST = ROOT / 'tests' / 'js' / 'math-render.test.js'
MATH_RENDER = V4 / 'math-render.js'
PAGE_REVIEW_JS = V4 / 'page-review.js'
Q2F_HTML = V4 / 'q2f.html'
Q2F_PY = V4 / 'q2f.py'
MATHJAX = ROOT / 'webui' / 'assets' / 'mathjax-3.2.1.js'

CSP = ("default-src 'none'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; "
       "img-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")

URL = re.compile(r'(?:https?:)?//([A-Za-z0-9.-]+)')
ALLOWED_HOSTS = {'www.w3.org'}          # XML-Namespaces (SVG/XHTML), kein Netzabruf
FORBIDDEN = ('cdn', 'unpkg', 'jsdelivr')

sys.path.insert(0, str(ROOT))
from sciencepdf.pipeline.v4 import q2f  # noqa: E402


def node_bin():
    return shutil.which('node') or shutil.which('node.exe')


class NodeRendererTests(unittest.TestCase):
    """Der Node-Test ist die eigentliche Verhaltenspruefung des Renderers."""

    def test_node_suite_green(self):
        node = node_bin()
        if not node:
            self.skipTest('node nicht installiert')
        r = subprocess.run([node, str(NODE_TEST)], cwd=str(ROOT), capture_output=True,
                           text=True, encoding='utf-8', errors='replace', timeout=180)
        self.assertEqual(0, r.returncode, 'Node-Test rot:\n' + (r.stdout or '')[-4000:] + (r.stderr or '')[-2000:])
        self.assertIn('alle Pruefungen bestanden', r.stdout)
        self.assertIn('terminiert brace <1s', r.stdout)
        self.assertIn('terminiert brace_equation <1s', r.stdout)

    def test_node_reports_hang_without_timeout(self):
        """Der Haengerfall muss im Kindprozess mit Zeitlimit laufen (kein Haenger der Suite)."""
        node = node_bin()
        if not node:
            self.skipTest('node nicht installiert')
        r = subprocess.run([node, str(NODE_TEST), '--case', 'brace'], cwd=str(ROOT),
                           capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=20)
        self.assertEqual(0, r.returncode, r.stderr)
        self.assertEqual('ab', r.stdout.strip())


class StaticInvariantTests(unittest.TestCase):
    def test_no_external_urls(self):
        for path in (Q2F_HTML, MATH_RENDER, PAGE_REVIEW_JS):
            text = path.read_text(encoding='utf-8')
            hosts = {h for h in URL.findall(text) if h}
            self.assertTrue(hosts <= ALLOWED_HOSTS,
                            '%s zieht externe Ressourcen: %s' % (path.name, sorted(hosts - ALLOWED_HOSTS)))
            low = text.lower()
            for token in FORBIDDEN:
                self.assertNotIn(token, low, '%s nennt "%s" – kein externer Abruf erlaubt' % (path.name, token))

    def test_html_has_no_own_renderer(self):
        html = Q2F_HTML.read_text(encoding='utf-8')
        self.assertNotIn('function parseMath', html, 'zweite Renderer-Kopie in q2f.html')
        self.assertNotIn('readRaw', html, 'zweite Renderer-Kopie in q2f.html')
        self.assertIn('<script src="/math-render.js"></script>', html)
        self.assertIn('window.SPDFMath.render', html)

    def test_renderer_exports_contract(self):
        js = MATH_RENDER.read_text(encoding='utf-8')
        for name in ('render:', 'needsMathJax:', 'engineOf:'):
            self.assertTrue(name in js, 'Schnittstelle unvollstaendig: ' + name)
        self.assertTrue('global.SPDFMath=SPDFMath' in js, 'window.SPDFMath fehlt')
        self.assertTrue("typeof window!=='undefined'?window:globalThis" in js, 'window als global fehlt')
        self.assertTrue('module.exports=SPDFMath' in js, 'Node-Export fehlt')
        self.assertNotIn('http://', js)
        self.assertNotIn('https://', js)

    def test_python_routes_and_csp(self):
        src = Q2F_PY.read_text(encoding='utf-8')
        self.assertIn("elif u.path=='/math-render.js'", src)
        self.assertIn("elif u.path=='/assets/mathjax-3.2.1.js'", src)
        self.assertIn("'application/javascript; charset=utf-8'", src)
        self.assertIn("Asset nicht freigegeben", src)       # Whitelist
        self.assertIn("resolve()", src)
        self.assertIn(CSP, src, 'CSP wurde veraendert')
        self.assertEqual(1, src.count("default-src 'none'"), 'CSP darf nur an einer Stelle stehen')

    def test_derivation_path_stays_native(self):
        js = PAGE_REVIEW_JS.read_text(encoding='utf-8')
        self.assertIn("renderForEditor({kind:'display_math',text:'$$'+x.latex+'$$'},{engine:'native'})", js)

    def test_native_flag_reaches_array_cells(self):
        """F1: das native Flag darf in Array-Zellen nicht verloren gehen."""
        js = MATH_RENDER.read_text(encoding='utf-8')
        for needle in ('function arrayTable(src,opts)', 'function htmlTable(text,opts)',
                       'function blockFor(src,opts)', 'function mathInline(src,opts)',
                       'arrayTable(src,opts)', 'arrayTable(t,{native:native})',
                       'richNodes(cell,cellOpts)', 'mathInline(cell,cellOpts)',
                       'Object.assign({},opts,{native:true})'):
            self.assertTrue(needle in js, 'F1: Durchreichen fehlt: ' + needle)
        self.assertNotIn('arrayTable(src)', js.replace('arrayTable(src,opts)', ''))

    def test_needs_mathjax_is_capability_derived(self):
        """F2: keine statische Verlustliste, sondern Ableitung aus SYM/OPS/FUNCS."""
        js = MATH_RENDER.read_text(encoding='utf-8')
        self.assertIn('const KNOWN_CMDS=', js)
        self.assertIn('[SYM,OPS,FUNCS].forEach', js)
        self.assertNotIn('MJ_LOSSY', js, 'statische Verlustliste darf nicht mehr existieren')
        self.assertIn('MJ_NATIVE_ONLY', js)

    def test_table_nodes_carry_metadata(self):
        """F4a: Tabellenknoten werden wie Array-Knoten markiert."""
        js = MATH_RENDER.read_text(encoding='utf-8')
        self.assertIn('function markTable(', js)
        self.assertGreaterEqual(js.count('markTable('), 4, 'markTable muss in allen Tabellenpfaden genutzt werden')

    def test_preview_label_is_accurate(self):
        """G4a: die Vorschau darf nicht mehr als 'eingeschraenkter Renderer' gelten."""
        html = Q2F_HTML.read_text(encoding='utf-8')
        self.assertNotIn('Darstellung (eingeschränkter Renderer)', html)
        self.assertIn('MathJax nur für Befehle, die der eingeschränkte Renderer nicht kennt', html)

    def test_mathjax_badge_present(self):
        """G4b: Knoten mit engine=mathjax bekommen einen sichtbaren Text-Badge."""
        html = Q2F_HTML.read_text(encoding='utf-8')
        self.assertIn('[data-math-engine=mathjax]::after', html)
        self.assertIn('content:"MathJax"', html)
        js = MATH_RENDER.read_text(encoding='utf-8')
        self.assertIn("'Mit MathJax gesetzt", js)

    def test_render_errors_are_caught(self):
        """G1: catch-all im Renderer, kein Stacktrace nach aussen."""
        js = MATH_RENDER.read_text(encoding='utf-8')
        self.assertIn('function markExtractionProblem(', js)
        self.assertIn('Renderfehler', js)
        self.assertGreaterEqual(js.count('catch('), 6, 'catch-all-Pfade fehlen')

    def test_inline_fallback_marks_unrenderable(self):
        """F4b: der Notfall-Renderer in q2f.html darf nicht als normale Darstellung durchgehen."""
        html = Q2F_HTML.read_text(encoding='utf-8')
        self.assertIn("pre.setAttribute('data-math-source','unrenderable')", html)
        self.assertIn("pre.setAttribute('data-math-engine','native')", html)


class LiveRouteTests(unittest.TestCase):
    """Eigener Fixture-Server; Port 18768 wird nicht beruehrt."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        cls.patches = [mock.patch.object(q2f, 'APP', root),
                       mock.patch.object(q2f, 'RUNS', root / 'review-runs'),
                       mock.patch.object(q2f, 'JOBS', root / 'jobs'),
                       mock.patch.object(q2f, 'STORES', root / 'knowledge')]
        for p in cls.patches:
            p.start()
        (root / 'review-runs').mkdir()
        (root / 'jobs').mkdir()
        (root / 'knowledge').mkdir()
        cls.server = q2f.LocalServer(('127.0.0.1', 0), q2f.Handler)
        cls.server.app = q2f.App(cls.server.server_port)
        cls.base = 'http://127.0.0.1:%d' % cls.server.server_port
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)
        for p in cls.patches:
            p.stop()
        cls.tmp.cleanup()

    def get(self, path):
        with urllib.request.urlopen(self.base + path, timeout=10) as r:
            return r, r.read()

    def test_math_render_served(self):
        r, body = self.get('/math-render.js')
        self.assertEqual(200, r.status)
        self.assertEqual('application/javascript; charset=utf-8', r.headers['Content-Type'])
        self.assertEqual('nosniff', r.headers['X-Content-Type-Options'])
        self.assertEqual('no-store', r.headers['Cache-Control'])
        self.assertEqual(CSP, r.headers['Content-Security-Policy'])
        self.assertEqual(hashlib.sha256(MATH_RENDER.read_bytes()).hexdigest(),
                         hashlib.sha256(body).hexdigest())
        self.assertIn(b'SPDFMath', body)

    def test_mathjax_served_from_whitelist(self):
        r, body = self.get('/assets/mathjax-3.2.1.js')
        self.assertEqual(200, r.status)
        self.assertEqual('application/javascript; charset=utf-8', r.headers['Content-Type'])
        self.assertEqual('no-store', r.headers['Cache-Control'])
        self.assertEqual(CSP, r.headers['Content-Security-Policy'])
        self.assertEqual(MATHJAX.stat().st_size, len(body))
        self.assertEqual(hashlib.sha256(MATHJAX.read_bytes()).hexdigest(),
                         hashlib.sha256(body).hexdigest())

    def test_assets_are_not_browsable(self):
        for path in ('/assets/', '/assets/', '/assets/../q2f.py', '/assets/mathjax-3.2.1.js/',
                     '/assets%2Fmathjax-3.2.1.js', '/assets/MathJax-LICENSE.txt'):
            with self.assertRaises(urllib.error.HTTPError, msg=path) as ctx:
                self.get(path)
            self.assertIn(ctx.exception.code, (403, 404), path)

    def test_whitelist_rejects_other_names(self):
        for bad in ('q2f.py', '../q2f.html', 'MathJax-LICENSE.txt', 'mathjax-3.2.1.js.bak', ''):
            with self.assertRaises(ValueError, msg=bad):
                q2f.asset_path(bad)
        self.assertTrue(q2f.asset_path('mathjax-3.2.1.js').is_file())


if __name__ == '__main__':
    unittest.main()
