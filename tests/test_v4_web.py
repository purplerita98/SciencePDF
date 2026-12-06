import hashlib
import json
import os
import subprocess
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from pathlib import Path

from sciencepdf.pipeline.v4 import web


class ReviewTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.run = self.root / 'run'
        self.page = self.run / 'p000012'
        self.image = b'\x89PNG\r\n\x1a\nreview fixture'
        self.write('document.json', {'title': 'Review fixture'}, base=self.run)
        self.write('source/page.png', self.image)
        self.record = {'success': True, 'text': '# Draft\n\n$E=mc^2$',
                       'image_sha256': hashlib.sha256(self.image).hexdigest()}
        self.write('draft/record.json', self.record)
        self.write('draft/page.md', b'# Draft\n\n$E=mc^2$')
        self.write('alternative/page.md', b'Alternative only')
        # Ein control/result.json des v4-Analyzers traegt seine Seitenbindung; ohne
        # page_ref gilt die Kontrolle als Bestandsschaden (500), nicht als
        # einladende Leerseite. Die Fixtur bildet den Analyzer nach.
        self.control = {'size_px': [400, 800],
                        'page_ref': {'physical': 12,
                                     'render_sha256': hashlib.sha256(self.image).hexdigest()},
                        'hints': [{'type': 'math', 'message': 'Check formula', 'bbox': [1, 2, 30, 50]}],
                        'nodes': [{'id': 'a', 'kind': 'math', 'text': '$x$'},
                                  {'id': 'b', 'kind': 'text', 'text': 'Do not verify me'}]}
        self.write('control/result.json', self.control)

    def write(self, relative, value, *, base=None):
        path = (base or self.page) / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(value if isinstance(value, bytes) else json.dumps(value).encode())

    def start(self):
        self.server = web._server(self.run, 0)
        self.addCleanup(self.server.server_close)
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': .02})
        self.thread.start()
        self.addCleanup(self.thread.join, 5)
        self.addCleanup(self.server.shutdown)
        self.port = self.server.server_address[1]
        self.origin = f'http://127.0.0.1:{self.port}'
        return self.api('/api/pages')['review_token']

    def request(self, path, *, data=None, headers=None):
        conn = HTTPConnection('127.0.0.1', self.port, timeout=3)
        try:
            conn.request('GET' if data is None else 'POST', path,
                         None if data is None else json.dumps(data), headers or {})
            reply = conn.getresponse()
            return reply.status, dict(reply.getheaders()), reply.read()
        finally:
            conn.close()

    def api(self, path):
        status, _, body = self.request(path)
        self.assertEqual(status, 200, body)
        return json.loads(body)

    def decision(self, token, page, action, *, text=None, **changes):
        node = page['nodes'][0]
        data = {'node_id': node['id'], 'draft_sha256': page['draft_sha256'],
                'node_sha256': node['node_sha256'], 'revision': node['revision'],
                'action': action}
        if text is not None:
            data['text'] = text
        return self.request('/api/pages/p000012/review', data=data, headers={
            'Origin': self.origin, 'Content-Type': 'application/json', 'X-Review-Token': token,
        } | changes)

    def test_review_preserves_originals_and_exports_only_explicit_approvals(self):
        token = self.start()
        self.assertEqual(self.server.server_address[0], '127.0.0.1')
        self.assertEqual([p['id'] for p in self.api('/api/pages')['pages']], ['p000012'])
        url = '/api/pages/p000012'
        page = self.api(url)
        self.assertEqual(page['hints'][0]['bbox'], [1, 2, 30, 50])
        self.assertEqual(page['alternative'], 'Alternative only')
        self.assertEqual(self.request(page['image_url'])[2], self.image)
        originals = {p: p.read_bytes() for p in self.page.rglob('*') if p.is_file()}
        self.assertEqual(self.decision(token, page, 'correct', text='$y$')[0], 200)
        corrected = self.api(url)
        self.assertEqual(corrected['nodes'][0]['text'], '$y$')
        self.assertFalse(corrected['nodes'][0]['approved'])
        no_approval = self.root / 'pending'
        web.export(self.run, no_approval)
        self.assertEqual(list((no_approval / 'verified').iterdir()), [])
        self.assertEqual(self.decision(token, page, 'approve')[0], 409)
        self.assertEqual(self.decision(token, corrected, 'approve')[0], 200)
        self.assertEqual([event['action'] for event in self.api(url)['history']], ['correct', 'approve'])
        dest = self.root / 'export'
        web.export(self.run, dest)
        self.assertEqual((dest / 'drafts/p000012.md').read_bytes(), originals[self.page / 'draft/page.md'])
        approved = json.loads((dest / 'verified/p000012.json').read_text(encoding='utf-8'))
        self.assertEqual([(item['node_id'], item['text']) for item in approved['items']], [('a', '$y$')])
        self.assertEqual(approved['items'][0]['draft_sha256'], page['draft_sha256'])
        self.assertEqual({p: p.read_bytes() for p in originals}, originals)
        current = self.api(url)
        self.assertEqual(self.decision(token, current, 'correct', text='$z$')[0], 200)
        self.assertFalse(self.api(url)['nodes'][0]['approved'])

    def test_stale_node_and_draft_never_export(self):
        token = self.start()
        url = '/api/pages/p000012'
        initial = self.api(url)
        self.assertEqual(self.decision(token, initial, 'approve')[0], 200)
        self.control['nodes'][0]['text'] = 'changed node'
        self.write('control/result.json', self.control)
        self.assertFalse(self.api(url)['nodes'][0]['approved'])
        self.assertEqual(self.decision(token, initial, 'approve')[0], 409)
        self.assertEqual(self.decision(token, self.api(url), 'approve')[0], 200)
        self.write('draft/page.md', b'changed draft')
        self.assertFalse(self.api(url)['nodes'][0]['approved'])
        dest = self.root / 'stale'
        web.export(self.run, dest)
        self.assertEqual(list((dest / 'verified').iterdir()), [])

    def test_http_restricts_origin_host_token_and_paths(self):
        token = self.start()
        status, headers, markup = self.request('/')
        self.assertEqual(status, 200)
        self.assertIn(b'<textarea', markup)
        self.assertIn("default-src 'none'", headers['Content-Security-Policy'])
        self.assertNotIn('unsafe-inline', headers['Content-Security-Policy'])
        self.assertEqual(headers['X-Content-Type-Options'], 'nosniff')
        url = '/api/pages/p000012'
        page = self.api(url)
        self.assertEqual(self.request(url, headers={'Host': 'other.test'})[0], 403)
        self.assertEqual(self.request(url, headers={'Origin': 'https://other.test'})[0], 403)
        self.assertEqual(self.decision(token, page, 'approve', Origin='https://other.test')[0], 403)
        self.assertEqual(self.decision('wrong', page, 'approve')[0], 403)
        for path in ('/document.json', '/api/pages/%2e%2e', '/api/pages/p000012/../../document.json',
                     '/api/pages/p000012/draft/record.json', '//api/pages'):
            with self.subTest(path=path):
                self.assertEqual(self.request(path)[0], 404)
        self.assertEqual(self.api(url)['history'], [])

    def test_stale_control_cannot_be_approved_against_new_draft(self):
        self.write('document.json', {'document_id': 'fixture'}, base=self.run)
        self.control['draft_sha256'] = hashlib.sha256(self.record['text'].encode()).hexdigest()
        self.control['page_ref'] = {'physical': 12, 'document_sha256': 'fixture',
                                    'render_sha256': self.record['image_sha256']}
        self.control['render_bound'] = True
        self.write('control/result.json', self.control)
        token = self.start()
        url = '/api/pages/p000012'
        before = self.api(url)
        self.assertEqual(self.decision(token, before, 'approve')[0], 200)
        self.record['text'] = '# Different draft'
        self.write('draft/record.json', self.record)
        self.write('draft/page.md', self.record['text'].encode())
        page = self.api(url)
        self.assertFalse(page['reviewable'])
        self.assertEqual(page['nodes'], [])
        self.assertEqual(self.decision(token, before, 'approve')[0], 409)

    def test_approval_survives_restart_and_can_be_revoked(self):
        token = self.start()
        url = '/api/pages/p000012'
        self.assertEqual(self.decision(token, self.api(url), 'approve')[0], 200)
        # Another server instance reads the same committed events from disk.
        token = self.start()
        self.assertTrue(self.api(url)['nodes'][0]['approved'])
        self.assertEqual(self.decision(token, self.api(url), 'revoke')[0], 200)
        target = self.root / 'revoked'
        web.export(self.run, target)
        self.assertEqual(list((target / 'verified').iterdir()), [])

    def test_export_refuses_run_paths_and_existing_snapshot(self):
        with self.assertRaises(ValueError):
            web.export(self.run, self.page / 'draft' / 'extra')
        target = self.root / 'snapshot'
        web.export(self.run, target)
        with self.assertRaises(FileExistsError):
            web.export(self.run, target)

    def test_mismatched_render_and_duplicate_node_ids_are_not_reviewable(self):
        token = self.start()
        url = '/api/pages/p000012'
        old = self.api(url)
        self.write('source/page.png', self.image + b'changed')
        self.assertEqual(self.request(old['image_url'])[0], 404)
        self.assertFalse(self.api(url)['reviewable'])
        self.assertEqual(self.decision(token, old, 'approve')[0], 409)
        self.write('source/page.png', self.image)
        self.control['nodes'][1]['id'] = 'a'
        self.write('control/result.json', self.control)
        # Doppelte Struktur-Ids sind Bestandsschaden: die Seite wird gar nicht
        # geliefert (500, fixer Text), statt still ohne Knoten als leere,
        # "pruefbare" Seite zu erscheinen.
        status, _, body = self.request(url)
        self.assertEqual(status, 500)
        self.assertIn('Bestand konnte nicht gelesen'.encode(), body)

    def test_linked_artifacts_are_not_read(self):
        outside = self.root / 'outside'
        self.write('page.md', b'private', base=outside)
        draft = self.page / 'draft'
        for entry in draft.iterdir():
            entry.unlink()
        draft.rmdir()
        if os.name == 'nt':
            subprocess.run(f'cmd.exe /d /c mklink /j "{draft}" "{outside}"', check=True, capture_output=True)
        else:
            draft.symlink_to(outside, target_is_directory=True)
        self.addCleanup(draft.rmdir if os.name == 'nt' else draft.unlink)
        self.start()
        page = self.api('/api/pages/p000012')
        self.assertNotEqual(page['draft'], 'private')
        self.assertFalse(page['reviewable'])
