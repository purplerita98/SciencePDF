"""H3.2 / B2 - UI-Anbindung der Semantik im Seitenreview.

Zwei Ebenen, beide ohne Playwright und ohne neue Abhaengigkeiten:

1. Statische Invarianten in ``sciencepdf_v4/page-review.js`` (Kind-Filter,
   ``parent`` im classify-Payload, kein Auto-Save, kein ``confirmed``,
   kein ``innerHTML``).
2. Ein echter Headless-Chrome-Lauf. Chrome wird mit ``--headless=new`` und
   ``--remote-debugging-port`` auf einem freien Port gestartet und ueber das
   DevTools-Protokoll bedient (WebSocket-Handschlag und Frames mit der
   Standardbibliothek). Damit werden Knopf, Dialog, Auswahlfelder, Speichern
   und der 422-Fehlerfall wirklich angeklickt, nicht nur das Markup gelesen.

Der Fixture-Server folgt ``tests/test_h3_q2f.py`` (Port 0, gepatchte
APP/RUNS/JOBS/STORES); alle Schreibvorgaenge landen in einer Kopie im
temporaeren Verzeichnis. Port 18768 wird nicht beruehrt, es gibt keine
automatische Freigabe und keinen Netzabruf.
"""
import base64
import hashlib
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import urlopen

from sciencepdf.pipeline.v4 import web
from test_h3_q2f import FIXTURE, PAGE, RUN, Q2FFixture

ROOT = Path(__file__).resolve().parents[1]
PAGE_REVIEW_JS = ROOT / 'src' / 'sciencepdf' / 'pipeline' / 'v4' / 'page-review.js'
Q2F_HTML = ROOT / 'src' / 'sciencepdf' / 'pipeline' / 'v4' / 'q2f.html'

# Seite mit Ueberschriften, Absaetzen und sechs Listeneintraegen.
LIST_PAGE = 'p000002'
LIST_TASK = 'd0011'          # Ueberschrift "1.2 Modern Applications"
LIST_ITEM = 'd0008'          # erster Listeneintrag
ALLOWED_KINDS = {'heading', 'paragraph', 'list_item', 'caption', 'table', 'display_math'}
BLOCKED_KINDS = {'page', 'list', 'table_row', 'table_cell', 'inline_math'}


# --------------------------------------------------------------------------
# Minimaler DevTools-Client (nur Standardbibliothek)
# --------------------------------------------------------------------------

def free_port():
    sock = socket.socket()
    try:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]
    finally:
        sock.close()


def chrome_binary():
    """Installiertes Chrome finden, ohne etwas zu installieren."""
    candidates = [os.environ.get('CHROME_PATH'), shutil.which('chrome'), shutil.which('chrome.exe'),
                  r'C:\Program Files\Google\Chrome\Application\chrome.exe',
                  r'C:\Program Files (x86)\Google\Chrome\Application\chrome.exe']
    for path in candidates:
        if path and Path(path).is_file():
            return path
    return None


class WebSocket:
    """WebSocket-Client fuer genau einen CDP-Zielendpunkt (RFC 6455, Textframes)."""

    GUID = '258EAFA5-E914-47DA-95CA-C5AB0DC85B11'

    def __init__(self, url, timeout=60):
        parsed = urlparse(url)
        self.sock = socket.create_connection((parsed.hostname, parsed.port), timeout=timeout)
        self.sock.settimeout(timeout)
        key = base64.b64encode(os.urandom(16)).decode('ascii')
        request = ('GET ' + (parsed.path or '/') + ' HTTP/1.1\r\n'
                   'Host: ' + parsed.hostname + ':' + str(parsed.port) + '\r\n'
                   'Upgrade: websocket\r\nConnection: Upgrade\r\n'
                   'Sec-WebSocket-Key: ' + key + '\r\nSec-WebSocket-Version: 13\r\n\r\n')
        self.sock.sendall(request.encode('ascii'))
        raw = b''
        while b'\r\n\r\n' not in raw:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise RuntimeError('WebSocket-Handschlag abgebrochen')
            raw += chunk
        head, self.buffer = raw.split(b'\r\n\r\n', 1)
        status = head.split(b'\r\n')[0]
        if b'101' not in status:
            raise RuntimeError('WebSocket-Handschlag: ' + status.decode('latin1'))
        expected = base64.b64encode(hashlib.sha1((key + self.GUID).encode()).digest())
        if b'sec-websocket-accept: ' + expected.lower() not in head.lower():
            raise RuntimeError('Sec-WebSocket-Accept fehlt')

    def _read(self, size):
        while len(self.buffer) < size:
            chunk = self.sock.recv(max(4096, size - len(self.buffer)))
            if not chunk:
                raise RuntimeError('WebSocket geschlossen')
            self.buffer += chunk
        data, self.buffer = self.buffer[:size], self.buffer[size:]
        return data

    def _frame(self, opcode, payload):
        mask = os.urandom(4)
        header = bytearray([0x80 | opcode])
        size = len(payload)
        if size < 126:
            header.append(0x80 | size)
        elif size < 65536:
            header.append(0x80 | 126)
            header += struct.pack('>H', size)
        else:
            header.append(0x80 | 127)
            header += struct.pack('>Q', size)
        header += mask
        masked = bytes(byte ^ mask[index % 4] for index, byte in enumerate(payload))
        self.sock.sendall(bytes(header) + masked)

    def send(self, text):
        self._frame(0x1, text.encode('utf8'))

    def recv(self):
        chunks = []
        while True:
            first, second = self._read(2)
            fin, opcode = first & 0x80, first & 0x0F
            masked, size = second & 0x80, second & 0x7F
            if size == 126:
                size = struct.unpack('>H', self._read(2))[0]
            elif size == 127:
                size = struct.unpack('>Q', self._read(8))[0]
            mask = self._read(4) if masked else None
            payload = self._read(size) if size else b''
            if mask:
                payload = bytes(byte ^ mask[index % 4] for index, byte in enumerate(payload))
            if opcode == 0x9:
                self._frame(0xA, payload)
                continue
            if opcode == 0xA:
                continue
            if opcode == 0x8:
                raise RuntimeError('WebSocket geschlossen (CDP)')
            chunks.append(payload)
            if fin:
                return b''.join(chunks).decode('utf8')

    def close(self):
        try:
            self._frame(0x8, b'')
        except OSError:
            pass
        self.sock.close()


class DevTools:
    def __init__(self, ws):
        self.ws, self.seq, self.events, self.dialogs = ws, 0, [], 0

    def call(self, method, **params):
        self.seq += 1
        wanted = self.seq
        self.ws.send(json.dumps({'id': wanted, 'method': method, 'params': params}))
        while True:
            message = json.loads(self.ws.recv())
            if message.get('id') == wanted:
                if 'error' in message:
                    raise RuntimeError(method + ': ' + str(message['error'].get('message')))
                return message.get('result', {})
            if message.get('method') == 'Page.javascriptDialogOpening':
                # Kein Haenger an alert/confirm: Blockade aufloesen und mitzaehlen.
                self.dialogs += 1
                self.ws.send(json.dumps({'id': 0, 'method': 'Page.handleJavaScriptDialog',
                                         'params': {'accept': False}}))
                continue
            self.events.append(message)

    def js(self, expression, await_promise=False):
        result = self.call('Runtime.evaluate', expression=expression, returnByValue=True,
                           awaitPromise=await_promise, userGesture=True)
        if 'exceptionDetails' in result:
            detail = result['exceptionDetails']
            raise RuntimeError('JS-Fehler: ' + str(detail.get('text')) + ' ' +
                               json.dumps(detail.get('exception', {}))[:400])
        return result.get('result', {}).get('value')

    def errors(self):
        found = []
        for event in self.events:
            if event.get('method') == 'Runtime.exceptionThrown':
                found.append('exception: ' + str(event['params'].get('exceptionDetails', {}).get('text')))
            elif event.get('method') == 'Log.entryAdded':
                entry = event['params'].get('entry', {})
                if entry.get('level') in ('error', 'warning'):
                    found.append('%s: %s %s' % (entry.get('level'), entry.get('text'), entry.get('url') or ''))
        return found


class Headless:
    def __init__(self, binary):
        self.directory = tempfile.mkdtemp(prefix='h3-b2-chrome-')
        self.port = free_port()
        self.process = subprocess.Popen(
            [binary, '--headless=new', '--disable-gpu', '--no-first-run', '--no-default-browser-check',
             '--disable-extensions', '--disable-background-networking', '--mute-audio',
             '--window-size=1440,1000', '--user-data-dir=' + self.directory,
             '--remote-debugging-port=' + str(self.port), 'about:blank'],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        target = self._target()
        self.ws = WebSocket(target['webSocketDebuggerUrl'])
        self.cdp = DevTools(self.ws)
        self.cdp.call('Page.enable')
        self.cdp.call('Runtime.enable')
        self.cdp.call('Log.enable')

    def _target(self, deadline=40):
        end = time.time() + deadline
        while time.time() < end:
            if self.process.poll() is not None:
                raise RuntimeError('Chrome beendet (rc=%s)' % self.process.returncode)
            try:
                with urlopen('http://127.0.0.1:%d/json/list' % self.port, timeout=2) as response:
                    for item in json.load(response):
                        if item.get('type') == 'page' and item.get('webSocketDebuggerUrl'):
                            return item
            except (OSError, ValueError):
                pass
            time.sleep(0.25)
        raise RuntimeError('DevTools-Ziel nicht erreichbar')

    def goto(self, url):
        self.cdp.call('Page.navigate', url=url)

    def wait(self, expression, timeout=45, label=None):
        end = time.time() + timeout
        last, seen = None, None
        while time.time() < end:
            try:
                seen = self.cdp.js(expression)
                if seen:
                    return True
            except RuntimeError as exc:      # Kontext waehrend der Navigation
                last = exc
            time.sleep(0.15)
        try:
            where = self.cdp.js('document.readyState + " " + location.href')
        except RuntimeError:
            where = 'Kontext nicht lesbar'
        raise AssertionError('Nicht erreicht: ' + (label or expression) +
                             ' (letzter Wert: %r, %s%s)' % (seen, where, ', %s' % last if last else ''))

    def close(self):
        try:
            self.ws.close()
        except OSError:
            pass
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                self.process.kill()
        shutil.rmtree(self.directory, ignore_errors=True)


# --------------------------------------------------------------------------
# Statische Pruefungen
# --------------------------------------------------------------------------

class StaticSemanticsUI(unittest.TestCase):
    """Der Dialogcode darf die Backend-Grenzen nicht unterlaufen."""

    @classmethod
    def setUpClass(cls):
        cls.js = PAGE_REVIEW_JS.read_text(encoding='utf-8')
        cls.html = Q2F_HTML.read_text(encoding='utf-8')

    def test_kind_filter_is_exactly_the_six_classifiable_kinds(self):
        found = re.search(r'prClassifiable\s*=\s*new Set\(\[([^\]]*)\]\)', self.js)
        self.assertIsNotNone(found, 'kein expliziter Kind-Filter prClassifiable gefunden')
        kinds = set(re.findall(r"'([a-z_]+)'", found.group(1)))
        self.assertEqual(kinds, ALLOWED_KINDS)
        self.assertFalse(kinds & BLOCKED_KINDS)
        # Der alte harte Filter darf nicht mehr existieren.
        self.assertNotIn("['heading','paragraph'].includes(u.kind)", self.js)
        self.assertIn('prClassifiable.has(u.kind)', self.js)
        # Das Gliederungsfeld haengt genau an diesem Filter.
        line = next((l for l in self.js.splitlines()
                     if 'prPanelRow(u,pane,' in l and 'prClassifiable' in l), '')
        self.assertIn('prClassifiable.has(u.kind)', line)

    def test_classify_payload_carries_parent_and_never_invents_levels(self):
        self.assertTrue('parent:parent.value' in self.js, 'parent fehlt im classify-Payload')
        spec = re.search(r'spec=\(\)=>\(\{(.*?)\}\);', self.js, re.S)
        self.assertTrue(spec, 'classify-Payload nicht als spec() gefunden')
        body = spec.group(1) if spec else ''
        for key in ('level:', 'target:', 'parent:'):
            self.assertTrue(key in body, 'Payload-Feld fehlt: ' + key)
        # Leeres Levelfeld wird nicht zu einer erfundenen Zahl.
        self.assertTrue("level.value===''?null:Number(level.value)" in body, 'leeres Level ergibt keine Zahl')

    def test_no_automatic_approval_or_save_in_dialog(self):
        lines = [l for l in self.js.splitlines() if re.search(r'(?<!human_)confirmed:true', l)]
        self.assertEqual(1, len(lines), 'nur die bestehende Sammelfreigabe darf confirmed senden')
        self.assertIn('/api/page-batch', lines[0])
        self.assertNotIn('setTimeout', self.js)
        self.assertNotIn('setInterval', self.js)
        self.assertNotIn('autoConfirm', self.js)

    def test_no_html_injection_in_rendered_units(self):
        for forbidden in ('innerHTML', 'insertAdjacentHTML', 'document.write', 'outerHTML'):
            self.assertNotIn(forbidden, self.js, 'kein HTML-Schreibpfad erlaubt: ' + forbidden)

    def test_dialog_exposes_parent_select_and_error_area(self):
        for needle in ("'Übergeordnete Einheit'", '— keine —', 'pr-edit-status', 'prHierarchy.has(other.role_family)'):
            self.assertTrue(needle in self.js, 'Dialogbaustein fehlt: ' + needle)
        self.assertTrue('.pr-parent' in self.html, 'CSS fuer den Hierarchie-Hinweis fehlt')


# --------------------------------------------------------------------------
# Echter Browserlauf
# --------------------------------------------------------------------------

class BrowserSemanticsUI(Q2FFixture):
    """Klickt den Dialog in echtem Chrome durch; ohne Chrome wird klar geskippt."""

    def setUp(self):
        super().setUp()
        shutil.copytree(FIXTURE / LIST_PAGE, self.run / LIST_PAGE)
        binary = chrome_binary()
        if not binary:
            self.skipTest('Chrome nicht installiert (kein --headless=new moeglich)')
        try:
            self.browser = Headless(binary)
        except (OSError, RuntimeError, socket.timeout) as exc:
            self.skipTest('Chrome nicht startbar: %s' % exc)
            return
        self.addCleanup(self.browser.close)
        self.browser.goto('%s/?review=%s&page=%d' % (self.url, RUN, int(LIST_PAGE[1:])))
        self.browser.wait("typeof pr !== 'undefined' && pr && pr.units.some(u => u.id === '%s')" % LIST_ITEM,
                          label='Seitenreview geladen')

    # -- kleine Bausteine ---------------------------------------------------
    def js(self, expression):
        return self.browser.cdp.js(expression)

    def click(self, ident, name='Gliederung'):
        ok = self.js("""(() => {
            const card = document.querySelector('.pr-card[data-id="%s"]');
            if (!card) return 'keine Karte';
            const found = [...card.querySelectorAll('button')].find(b => b.textContent === '%s');
            if (!found) return 'kein Knopf';
            found.click(); return 'ok';
        })()""" % (ident, name))
        self.assertEqual(ok, 'ok', 'Knopf "%s" fehlt an %s' % (name, ident))

    def open_dialog(self, ident):
        # Die Gliederung wird im Kartenformular bearbeitet; Aufklappen ersetzt den alten Dialog.
        opened = self.js("""(() => {
            const card = document.querySelector('.pr-card[data-id="%s"]');
            if (!card) return 'keine Karte';
            const btn = [...card.querySelectorAll('.pr-panel-btn')]
                .find(b => b.textContent === 'Gliederung');
            if (!btn) return 'kein Gliederungsknopf';
            btn.click(); return 'ok';
        })()""" % ident)
        self.assertEqual(opened, 'ok', 'Gliederungsfeld fehlt an %s' % ident)
        self.browser.wait("!!document.querySelector('.pr-edit')", label='Gliederungsformular offen')
        self.assertEqual(self.js("document.querySelector('.pr-edit select[aria-label=\"Strukturtyp\"]') && "
                                 "document.querySelector('.pr-edit select[aria-label=\"Übergeordnete Einheit\"]') "
                                 "? 'ok' : 'fehlt'"), 'ok')

    def choose(self, label, value):
        result = self.js("""(() => {
            const node = document.querySelector('.pr-edit [aria-label="%s"]');
            if (!node) return 'fehlt';
            node.value = %s;
            node.dispatchEvent(new Event('change', {bubbles:true}));
            return node.value;
        })()""" % (label, json.dumps(value)))
        self.assertEqual(result, value)

    def state(self, ident):
        return json.loads(self.js("JSON.stringify(pr.units.find(u => u.id === '%s') || {})" % ident))

    def save(self):
        self.js("""(() => {
            const pane = document.querySelector('.pr-edit');
            [...pane.querySelectorAll('button')].find(b => b.textContent === 'Gliederung speichern').click();
        })()""")

    def events(self):
        return web._events(self.run, LIST_PAGE)

    def console_errors(self):
        return [entry for entry in self.browser.cdp.errors() if 'favicon.ico' not in entry]

    # -- der eigentliche Durchlauf -----------------------------------------
    def test_dialog_parent_hierarchy_and_backend_error(self):
        self.js("(() => {const a=document.getElementById('pr-actor');a.value='Isolated browser test';"
                "a.dispatchEvent(new Event('input',{bubbles:true}))})()")

        # (a) Listeneintrag traegt den Gliederungsknopf.
        self.assertTrue(self.js("""(() => {
            const card = document.querySelector('.pr-card[data-id="%s"]');
            return !!card && [...card.querySelectorAll('.pr-panel-btn')]
                .some(b => b.textContent === 'Gliederung');
        })()""" % LIST_ITEM))

        # Vorbereitung: eine Ueberschrift wird zur Aufgabenueberschrift (Familie outline).
        self.open_dialog(LIST_TASK)
        roles = self.js("JSON.stringify([...document.querySelectorAll('.pr-edit "
                        "select[aria-label=\"Strukturtyp\"] option')].map(o => o.value))")
        roles = json.loads(roles)
        for ident in ('task_heading', 'task', 'subtask', 'list_item'):     # (e)
            self.assertIn(ident, roles, 'Rolle fehlt in der Auswahl: ' + ident)
        self.choose('Strukturtyp', 'task_heading')
        self.assertTrue(self.js("document.querySelector('.pr-edit [aria-label=\"Ebene\"]').required"))
        self.js("document.querySelector('.pr-edit [aria-label=\"Ebene\"]').value='2'")
        self.save()
        self.browser.wait("pr.units.some(u => u.id === '%s' && u.role === 'task_heading')" % LIST_TASK,
                          label='Aufgabenueberschrift gespeichert')
        self.assertFalse(self.js("!!document.querySelector('.pr-edit')"), 'Dialog blieb nach dem Speichern offen')

        # (b)/(c) Listeneintrag: Elternauswahl vorhanden, Ebene nicht Pflicht.
        self.open_dialog(LIST_ITEM)
        options = json.loads(self.js("JSON.stringify([...document.querySelectorAll('.pr-edit "
                                     "select[aria-label=\"Übergeordnete Einheit\"] option')]"
                                     ".map(o => [o.value, o.textContent]))"))
        self.assertIn(['', '— keine —'], options)
        labels = dict(options)
        self.assertIn(LIST_TASK, labels, 'Elternoption fuer die Aufgabenueberschrift fehlt')
        self.assertIn('Aufgabenüberschrift', labels[LIST_TASK])
        self.assertIn(LIST_TASK, labels[LIST_TASK].split(' · ')[-1])
        self.assertIn('1.2 Modern Applications', labels[LIST_TASK])

        self.choose('Strukturtyp', 'list_item')
        self.assertFalse(self.js("document.querySelector('.pr-edit [aria-label=\"Ebene\"]').required"),
                         'Ebene darf fuer list_item nicht Pflicht sein')
        self.choose('Strukturtyp', 'task')
        self.assertTrue(self.js("document.querySelector('.pr-edit [aria-label=\"Ebene\"]').required"),
                        'Ebene muss fuer task Pflicht sein')
        self.assertEqual(self.js("document.querySelector('.pr-edit [aria-label=\"Ebene\"]').value"), '3')

        # U5: Auswahl allein speichert nichts.
        before = len(self.events())
        self.choose('Strukturtyp', 'task')
        self.choose('Übergeordnete Einheit', LIST_TASK)
        self.assertEqual(len(self.events()), before, 'Auswahl hat ohne Klick gespeichert')
        self.assertEqual(self.js('pr.revision'), 1)

        self.save()
        self.browser.wait("(() => {const c=document.querySelector('.pr-card[data-id=\"%s\"]');"
                          "return !!c && c.dataset.parent === '%s'})()" % (LIST_ITEM, LIST_TASK),
                          label='Hierarchie gespeichert')

        # (d) Hierarchie-Hinweis in der Einheitenliste.
        hint = self.js("(document.querySelector('.pr-card[data-id=\"%s\"] .pr-parent') || {}).textContent"
                       % LIST_ITEM)
        self.assertTrue(hint.startswith('↳ unter Aufgabe'), 'Hierarchie-Hinweis fehlt: %r' % hint)
        self.assertEqual(self.state(LIST_ITEM)['parent'], LIST_TASK)

        # Keine stille Freigabe, nur die zwei Klassifikationen im Journal.
        operations = [event.get('operation') for event in self.events()]
        self.assertEqual(operations, ['classify_unit', 'classify_unit'])
        self.assertTrue(all(event['human_confirmed'] is True for event in self.events()))
        self.assertFalse(self.js("pr.units.some(u => u.state === 'approved')"))

        # Fehlerfall: Zyklus ueber die Elternauswahl -> 422, Dialog bleibt offen.
        self.assertEqual(self.console_errors(), [], 'Konsolen-/Seitenfehler im Browser')
        revision = self.js('pr.revision')
        self.open_dialog(LIST_TASK)
        self.choose('Übergeordnete Einheit', LIST_ITEM)
        self.save()
        self.browser.wait("(() => {const p=document.querySelector('.pr-edit .pr-edit-status');"
                          "return !!p && /Zyklische Rollenzuordnung/.test(p.textContent)})()",
                          label='Backend-Fehler im Dialog')
        self.assertTrue(self.js("!!document.querySelector('.pr-edit')"), 'Dialog wurde beim Fehler geschlossen')
        message = self.js("document.querySelector('.pr-edit .pr-edit-status').textContent")
        self.assertIn('Zyklische Rollenzuordnung', message)
        self.assertIn('Nicht gespeichert', message)
        self.assertEqual(self.js('pr.revision'), revision, 'Teilaenderung trotz Fehler')
        self.assertEqual(self.state(LIST_TASK)['parent'], None)
        self.assertEqual(len(self.events()), 2, 'Fehlerfall hat trotzdem geschrieben')

        # Zurücksetzen verwirft die Auswahl ohne Aenderung.
        before_reset = len(self.events())
        self.click(LIST_TASK, 'Zurücksetzen')
        self.assertEqual(len(self.events()), before_reset, 'Zurücksetzen hat geschrieben')

        self.assertFalse([entry for entry in self.console_errors() if entry.startswith('exception:')],
                         'JS-Ausnahme im Browser')
        remaining = self.console_errors()
        self.assertTrue(remaining, 'erwarteter Netzwerkhinweis zum 422 fehlt')
        for entry in remaining:
            self.assertIn('/api/page-edit', entry)
            self.assertIn('422', entry)
        self.assertEqual(self.browser.cdp.dialogs, 0, 'unerwarteter confirm()-Dialog')

    def test_empty_level_is_sent_as_null_and_backend_defaults_to_one(self):
        """U2: list_item ohne Ebene erfindet keine Zahl - null geht raus, das Backend setzt 1."""
        self.js("(() => {const a=document.getElementById('pr-actor');a.value='Isolated browser test';"
                "a.dispatchEvent(new Event('input',{bubbles:true}))})()")
        self.open_dialog(LIST_ITEM)
        self.choose('Strukturtyp', 'list_item')
        self.assertFalse(self.js("document.querySelector('.pr-edit [aria-label=\"Ebene\"]').required"))
        self.js("(() => {const l=document.querySelector('.pr-edit [aria-label=\"Ebene\"]');l.value='';"
                "l.dispatchEvent(new Event('change',{bubbles:true}))})()")
        self.assertEqual(self.js("document.querySelector('.pr-edit [aria-label=\"Ebene\"]').value"), '')
        self.save()
        self.browser.wait("pr.units.some(u => u.id === '%s' && u.role === 'list_item' && u.level === 1)"
                          % LIST_ITEM, label='list_item mit Backend-Standardebene')

        events = self.events()
        self.assertEqual([event['operation'] for event in events], ['classify_unit'])
        self.assertIsNone(events[0]['unit'].get('level'), 'leeres Feld darf nicht als Zahl gesendet werden')
        self.assertEqual(self.state(LIST_ITEM)['level'], 1)
        self.assertFalse(self.console_errors(), 'Konsolenfehler im Browser: %r' % self.console_errors())


if __name__ == '__main__':
    unittest.main()
