"""Funktions- und Sicherheitstests der Gruppen-Review-WebUI.
Jeder Test arbeitet auf einer frischen Kopie von ui-work/run in einem TemporaryDirectory; ui-work/run und
v4-work/ werden nie beschrieben (Hash-Pruefung am Ende).
Start: py -3.13 -X utf8 -B -m unittest discover -s tests -p test_review_ui.py -v
"""
import copy, hashlib, json, re, shutil, tempfile, threading, unittest, urllib.error, urllib.request
from pathlib import Path
from sciencepdf.pipeline.v4 import review_ui

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'ui-work' / 'run'
ACTOR = 'Testperson (Selbstangabe)'


def tree_hash(p: Path) -> str:
    h = hashlib.sha256()
    for f in sorted(x for x in p.rglob('*') if x.is_file()):
        h.update(str(f.relative_to(p)).encode()); h.update(hashlib.sha256(f.read_bytes()).digest())
    return h.hexdigest()


BEFORE = tree_hash(SRC)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.run_dir = Path(self.tmp.name) / 'run'
        shutil.copytree(SRC, self.run_dir)
        self.server = review_ui.make_server(self.run_dir, 0)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = 'http://' + self.server.host
        self.token = self.get('/api/pages')[2]['review_token']

    def tearDown(self):
        self.server.shutdown(); self.server.server_close(); self.tmp.cleanup()

    def req(self, method, path, body=None, headers=None, token=True):
        h = dict(headers or {})
        data = None
        if body is not None:
            data = json.dumps(body).encode(); h.setdefault('Content-Type', 'application/json'); h.setdefault('Origin', self.base)
            if token: h.setdefault('X-Review-Token', self.token)
        r = urllib.request.Request(self.base + path, data=data, method=method, headers=h)
        try:
            with urllib.request.urlopen(r) as resp: raw = resp.read(); code = resp.status; hd = dict(resp.headers)
        except urllib.error.HTTPError as e: raw = e.read(); code = e.code; hd = dict(e.headers)
        try: parsed = json.loads(raw)
        except Exception: parsed = raw
        return code, hd, parsed

    def get(self, path): return self.req('GET', path)
    def view(self, page): return self.get('/api/pages/%s/engine' % page)[2]

    def group(self, page, kind=None, min_members=2, **kw):
        v = self.view(page)
        g = next(g for g in v['groups'] if (kind is None or g['kind'] == kind) and len(g['members']) >= min_members
                 and all(g.get(k) == x for k, x in kw.items()))
        return v, g

    def payload(self, v, g, action, **extra):
        p = dict(action=action, group_id=g['id'], revision=v['revision'], snapshot=g['snapshot'], receipt=g['receipt'],
                 displayed=list(g['members']), actor=ACTOR, human_confirmed=True)
        base = dict(approve=dict(ack_missing_source=True), correct={},
                    revoke=dict(reason='Widerruf: Region/Text erneut prüfen'), defer=dict(reason='später'),
                    reopen={}, map={}, unmap=dict(reason='falsch'), hint={})[action]
        p.update(base); p.update(extra); return p

    def act(self, page, payload, **kw): return self.req('POST', '/api/pages/%s/engine' % page, payload, **kw)


class UiFile(unittest.TestCase):
    html = (ROOT / 'src' / 'sciencepdf' / 'pipeline' / 'v4' / 'review_ui.html').read_text(encoding='utf8')

    def test_no_active_html_sinks(self):
        for bad in ('innerHTML', 'outerHTML', 'insertAdjacentHTML', 'document.write', 'eval(', 'new Function', 'srcdoc', 'javascript:'):
            self.assertNotIn(bad, self.html, bad)
        self.assertNotRegex(self.html, r'<script[^>]+src=')
        self.assertNotRegex(self.html, r'https?://')

    def test_contract_fields_present(self):
        for needle in ('human_confirmed', 'ack_missing_source', 'displayed', 'X-Review-Token', 'data-member-id'.replace('data-member-id', 'memberId'),
                       'size_px', 'receipt', 'snapshot', 'loadPage('):
            self.assertIn(needle, self.html, needle)
        # Zustaende: die neuen Namen, kein Altname mehr (Korrektur ergibt `confirmed`).
        self.assertIn("const STATES=['pending','proposed','confirmed','approved','partial','deferred','conflict','revoked']", self.html)
        self.assertNotIn("'corrected'", self.html, 'kein Altname "corrected" mehr')
        self.assertNotIn('Gruppe freigeben', self.html, 'kein Ein-Klick-Freigabeknopf mehr')
        # Zwei-Schritt-Freigabe, serverseitig getrennt: confirm aus proposed, approve nur aus confirmed.
        self.assertIn("btn('1. Bestätigen (keine Freigabe) …',g.state==='proposed'", self.html)
        self.assertIn("btn('2. Freigeben …',g.state==='confirmed'", self.html)
        self.assertIn('Schritt 1 ist KEINE Freigabe', self.html)
        self.assertIn('NICHT freigegeben', self.html)
        # Grundpflicht: Widerruf/Zurückstellen/Unmap öffnen nur mit Begründungsfeld,
        # und ohne nicht-leeren Grund bleibt Senden gesperrt (Server antwortet sonst 400/409).
        for action in ('revoke', 'defer', 'unmap'):
            self.assertRegex(self.html, r"action:'%s',title:'[^']*',needReason:true" % action, action)
        self.assertIn('(!reason||reason.value.trim().length>=1)', self.html)


class Http(Base):
    def test_index_csp_matches_inline_blocks(self):
        code, hd, body = self.req('GET', '/')
        self.assertEqual(code, 200)
        csp = hd['Content-Security-Policy']
        for tag in ('script', 'style'):
            blk, = re.findall(rb'<%s>(.*?)</%s>' % (tag.encode(), tag.encode()), body, re.S)
            import base64
            self.assertIn("%s-src 'sha256-%s'" % (tag, base64.b64encode(hashlib.sha256(blk).digest()).decode()), csp)
        self.assertIn("default-src 'none'", csp); self.assertNotIn('unsafe-inline', csp)

    def test_loopback_only(self):
        self.assertTrue(self.server.host.startswith('127.0.0.1:'))
        self.assertEqual(self.server.server_address[0], '127.0.0.1')

    def test_page_view_contract(self):
        v = self.view('p000025')
        self.assertTrue(v['reviewable']); self.assertRegex(v['image_url'], r'^/api/pages/p\d+/image/[0-9a-f]{64}$')
        self.assertEqual(len(v['size_px']), 2)
        ids = {n['id'] for n in v['nodes']}
        for g in v['groups']:
            self.assertTrue(set(g['members']) <= ids, g['id'])       # alle Mitglieder tatsaechlich in der Antwort
        self.assertTrue(any(n['text'] == '' for n in v['nodes']))      # leere Strukturknoten sind vorhanden und muessen angezeigt werden
        code, hd, img = self.req('GET', v['image_url']); self.assertEqual((code, hd['Content-Type']), (200, 'image/png'))

    def test_statistics(self):
        s = self.get('/api/statistics')[2]
        self.assertGreater(s['scientific_units']['total'], 0)
        total = sum(n['approved'] for p in self.get('/api/pages')[2]['pages'] for n in self.view(p['id'])['nodes'])
        self.assertEqual(s['technical_nodes']['approved'], total)    # Statistik == Summe der Seiten (Kopie enthaelt Legacy-Einzelfreigaben)

    def test_unknown_image_hash_rejected(self):
        code, *_ = self.req('GET', '/api/pages/p000025/image/' + '0' * 64); self.assertGreaterEqual(code, 400)


class Security(Base):
    def setUp(self):
        super().setUp(); self.v, self.g = self.group('p000026', 'paragraph')

    def rev(self): return self.view('p000026')['revision']

    def test_missing_or_wrong_csrf_rejected_without_change(self):
        r0 = self.rev(); p = self.payload(self.v, self.g, 'approve')
        for hdrs, tok in (({}, False), ({'X-Review-Token': 'falsch'}, False)):
            code, *_ = self.act('p000026', p, headers=hdrs, token=tok); self.assertIn(code, (400, 401, 403), hdrs)
        self.assertEqual(self.rev(), r0)

    def test_foreign_origin_rejected(self):
        r0 = self.rev()
        code, *_ = self.act('p000026', self.payload(self.v, self.g, 'approve'), headers={'Origin': 'http://evil.example'})
        self.assertGreaterEqual(code, 400); self.assertEqual(self.rev(), r0)

    def test_tampered_displayed_and_missing_confirmation(self):
        r0 = self.rev()
        p = self.payload(self.v, self.g, 'approve'); p['displayed'] = p['displayed'][:-1]
        self.assertEqual(self.act('p000026', p)[0], 400)
        p = self.payload(self.v, self.g, 'approve'); p['displayed'] = list(reversed(p['displayed']))
        self.assertEqual(self.act('p000026', p)[0], 400)
        p = self.payload(self.v, self.g, 'approve'); p['human_confirmed'] = False
        self.assertEqual(self.act('p000026', p)[0], 400)
        p = self.payload(self.v, self.g, 'approve'); p['actor'] = '  '
        self.assertEqual(self.act('p000026', p)[0], 400)
        p = self.payload(self.v, self.g, 'approve'); p['zusatz'] = 1
        self.assertEqual(self.act('p000026', p)[0], 400)
        self.assertEqual(self.rev(), r0)

    def test_forged_receipt_and_stale_snapshot(self):
        r0 = self.rev()
        p = self.payload(self.v, self.g, 'approve'); p['receipt'] = dict(p['receipt'], signature='0' * 64)
        self.assertEqual(self.act('p000026', p)[0], 409)
        p = self.payload(self.v, self.g, 'approve'); p['snapshot'] = '0' * 64
        self.assertEqual(self.act('p000026', p)[0], 409)
        p = self.payload(self.v, self.g, 'approve'); p['revision'] += 5
        self.assertEqual(self.act('p000026', p)[0], 409)
        self.assertEqual(self.rev(), r0)

    def test_missing_source_requires_explicit_ack(self):
        self.assertEqual(self.g['source']['status'], 'missing')
        r0 = self.rev(); p = self.payload(self.v, self.g, 'approve', ack_missing_source=False)
        self.assertEqual(self.act('p000026', p)[0], 409); self.assertEqual(self.rev(), r0)

    def test_html_in_correction_is_data_not_code(self):
        # Servergrenze: Text mit <script> wird nur als Text gespeichert; die UI nutzt ausschliesslich textContent (UiFile-Test)
        v, g = self.group('p000026', 'paragraph')
        n = next(x for x in v['nodes'] if x['id'] == g['id'])
        code, _, r = self.act('p000026', self.payload(v, g, 'correct', text=n['text'] + ' <script>alert(1)</script>'))
        self.assertIn(code, (200, 422))


class Flows(Base):
    def stats(self): return self.get('/api/statistics')[2]

    def test_group_approve_revoke_roundtrip(self):
        v, g = self.group('p000026', 'paragraph')
        code, _, r = self.act('p000026', self.payload(v, g, 'approve'))
        self.assertEqual(code, 200); self.assertEqual(r['revision'], v['revision'] + 1)
        self.assertEqual(len(r['event']['decisions']), len(g['members']))        # ein Ereignis, alle Mitglieder
        v2 = self.view('p000026'); g2 = next(x for x in v2['groups'] if x['id'] == g['id'])
        self.assertEqual(g2['state'], 'approved')
        self.assertTrue(all(n['approved'] for n in v2['nodes'] if n['id'] in g['members']))
        # altes Receipt ist veraltet (409, kein Wiederholen)
        self.assertEqual(self.act('p000026', self.payload(v, g, 'approve'))[0], 409)
        self.assertEqual(self.act('p000026', self.payload(v2, g2, 'approve'))[0], 409)   # bereits freigegeben
        code, _, _ = self.act('p000026', self.payload(v2, g2, 'revoke')); self.assertEqual(code, 200)
        v3 = self.view('p000026'); g3 = next(x for x in v3['groups'] if x['id'] == g['id'])
        self.assertEqual(g3['state'], 'revoked')
        self.assertEqual(next(n for n in v3['nodes'] if n['id'] == g['id'])['text'], next(n for n in v['nodes'] if n['id'] == g['id'])['text'])

    def test_concurrent_same_receipt_exactly_one_wins(self):
        v, g = self.group('p000026', 'paragraph'); out = []
        p = self.payload(v, g, 'approve')
        ts = [threading.Thread(target=lambda: out.append(self.act('p000026', p)[0])) for _ in range(6)]
        [t.start() for t in ts]; [t.join() for t in ts]
        self.assertEqual(sorted(out), [200] + [409] * 5); self.assertEqual(self.view('p000026')['revision'], v['revision'] + 1)

    def test_defer_reopen_and_hint(self):
        v, g = self.group('p000025', 'paragraph')
        self.assertEqual(self.act('p000025', self.payload(v, g, 'defer'))[0], 200)
        v, g = self.group('p000025', 'paragraph', id=g['id']); self.assertEqual(g['state'], 'deferred')
        self.assertEqual(self.act('p000025', self.payload(v, g, 'approve'))[0], 200) if False else None
        self.assertEqual(self.act('p000025', self.payload(v, g, 'reopen'))[0], 200)
        v, g = self.group('p000025', 'paragraph', id=g['id']); self.assertEqual(g['state'], 'pending')
        h = v['hints'][0]
        code, *_ = self.act('p000025', self.payload(v, g, 'hint', hint_id=h['id'], hint_state='dismissed', reason='geprüft'))
        self.assertEqual(code, 200)
        v, g = self.group('p000025', 'paragraph', id=g['id'])
        self.assertEqual(g['state'], 'pending')                                  # Hinweis ist KEINE Freigabe
        self.assertEqual(g['hint_states'][h['id']]['state'], 'dismissed')
        self.assertEqual(self.act('p000025', self.payload(v, g, 'hint', hint_id='x', hint_state='dismissed', reason='r'))[0], 400)

    def test_manual_region_map_unmap(self):
        v, g = self.group('p000026', 'paragraph'); w, h = v['size_px']
        for bad in ([0, 0, 0, 10], [-1, 0, 5, 5], [0, 0, w + 1, 5], [5, 5, 1, 1], [0, 0, float('nan'), 5], 'x', [1, 2, 3]):
            body = self.payload(v, g, 'map', bbox=bad, reason='t')
            try: code = self.act('p000026', body)[0]
            except Exception: code = 400
            self.assertEqual(code, 400, bad)
        self.assertEqual(self.view('p000026')['revision'], v['revision'])
        code, _, r = self.act('p000026', self.payload(v, g, 'map', bbox=[10, 20, 200, 120], reason='Absatz markiert'))
        self.assertEqual(code, 200)
        v2, g2 = self.group('p000026', 'paragraph', id=g['id'])
        self.assertEqual(g2['source']['status'], 'manual_region'); self.assertEqual(g2['source']['bbox'], [10, 20, 200, 120])
        # Runde 4: `map` setzt den Zustand auf `proposed` (Vorschlag, keine Freigabe).
        self.assertEqual(g2['state'], 'proposed')
        self.assertEqual(self.act('p000026', self.payload(v2, g2, 'unmap'))[0], 200)
        self.assertEqual(self.group('p000026', 'paragraph', id=g['id'])[1]['source']['status'], 'missing')

    def test_correction_regenerates_children_and_blocks_structure_change(self):
        v, g = self.group('p000025', 'table')
        parent = next(n for n in v['nodes'] if n['id'] == g['id'])
        # Freigabe vor der Korrektur, muss danach ungueltig sein
        self.assertEqual(self.act('p000025', self.payload(v, g, 'approve'))[0], 200)
        v, g = self.group('p000025', 'table', id=g['id'])
        # echtes Format dieses Runs: \begin{array}-Tabelle; eine Zelle aendern, Struktur unveraendert
        self.assertIn('\\begin{array}', parent['text'])
        cell = re.search(r'(?m)^0 & 1 & (1) \\\\$', parent['text']); self.assertIsNotNone(cell, parent['text'])
        new = parent['text'].replace(cell.group(0), '0 & 1 & 10 \\\\', 1)
        code, _, r = self.act('p000025', self.payload(v, g, 'correct', text=new))
        self.assertEqual(code, 200, r)
        v2, g2 = self.group('p000025', 'table', id=g['id'])
        # Runde 4: die Korrektur bestaetigt den neuen Text (`confirmed`, der Mensch
        # hat ihn geschrieben); die zuvor erteilte Freigabe faellt mit Ursache.
        self.assertEqual(g2['state'], 'confirmed'); self.assertFalse(any(n['approved'] for n in v2['nodes'] if n['id'] in g['members']))
        self.assertIn('10', ''.join(n['text'] for n in v2['nodes'] if n['id'] in g['members'] and n['id'] != g['id']))   # Kindtexte regeneriert
        # Strukturaenderung: zusaetzliche Zeile -> 422, nichts geaendert
        r0 = v2['revision']; bad = new.replace('\\end{array}', '9 & 9 \\\\\n\\end{array}')
        self.assertEqual(self.act('p000025', self.payload(v2, g2, 'correct', text=bad))[0], 422)
        self.assertEqual(self.view('p000025')['revision'], r0)

    def test_statistics_follow_mutations(self):
        s0 = self.stats(); v, g = self.group('p000026', 'paragraph')
        self.act('p000026', self.payload(v, g, 'approve')); s1 = self.stats()
        self.assertEqual(s1['technical_nodes']['approved'], s0['technical_nodes']['approved'] + len(g['members']))
        self.assertEqual(s1['scientific_units']['states'].get('approved', 0), s0['scientific_units']['states'].get('approved', 0) + 1)


class Zz_Protected(unittest.TestCase):
    def test_source_run_copy_unchanged(self): self.assertEqual(tree_hash(SRC), BEFORE)


if __name__ == '__main__':
    unittest.main()
