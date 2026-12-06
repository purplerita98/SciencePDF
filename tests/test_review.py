import http.client
import json
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

from sciencepdf.extraction.core import store
from sciencepdf.review.core import review
from sciencepdf.pipeline.v4.pipeline import process
from sciencepdf.review.core.server import make_handler
from test_table import grid_pdf


class ReviewTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        pdf = self.root / 'grid.pdf'
        grid_pdf(pdf)
        self.bundle, self.data, _ = process(pdf, 1, self.root / 'artifacts', mode='native')
        self.reviews = self.root / 'reviews'
        self.text = next(b for b in self.data['blocks'] if b['kind'] == 'text')
        self.table = next(b for b in self.data['blocks'] if b['kind'] == 'table')

    def decide(self, block=None, **extra):
        values = dict(block_id=(block or self.text)['id'], status='approved', reviewer='Testprüfer',
                      visual_confirmed=True, corrected_content='', note='', expected_revision=0)
        values.update(extra)
        return review.save_decision(self.bundle, self.data, self.reviews, **values)

    def test_verified_export_separate_source_unchanged(self):
        before = store.digest(self.bundle / 'manifest.json')
        self.assertEqual(list(review.verified_rows(self.bundle, self.data, self.reviews)), [])
        first = self.decide()
        self.assertEqual(first['revision'], 1)
        rows = list(review.verified_rows(self.bundle, self.data, self.reviews))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['verification']['reviewer'], 'Testprüfer')
        self.assertTrue(rows[0]['verification']['visual'])
        self.assertEqual(rows[0]['text'], self.text['text'])
        raw = json.loads((self.bundle / 'chunks.jsonl').read_text(encoding='utf8').splitlines()[0])
        self.assertFalse(raw['verification']['visual'])
        exportpath = self.root / 'exports' / 'verified.jsonl'
        review.export_file(self.bundle, self.data, self.reviews, exportpath)
        self.assertEqual(json.loads(exportpath.read_text(encoding='utf8').strip()), rows[0])
        with self.assertRaises(ValueError):
            review.export_file(self.bundle, self.data, self.reviews, self.bundle / 'test.jsonl')
        self.assertEqual(store.digest(self.bundle / 'manifest.json'), before)
        self.assertEqual(len(store.cache(self.bundle)['blocks']), len(self.data['blocks']))

    def test_corrected_rejected_history_and_reset(self):
        with self.assertRaisesRegex(ValueError, 'visuelle Bestätigung'):
            self.decide(visual_confirmed=False)
        first = self.decide(status='corrected', corrected_content='A (nach Sichtprüfung)', note='Glyph korrigiert')
        with self.assertRaisesRegex(RuntimeError, 'zwischenzeitlich'):
            self.decide(expected_revision=0)
        second = self.decide(expected_revision=1, status='rejected', visual_confirmed=False)
        self.assertEqual(second['revision'], 2)
        self.assertEqual(len(second['history']), 2)
        self.assertEqual(list(review.verified_rows(self.bundle, self.data, self.reviews)), [])
        self.decide(expected_revision=2, status='corrected', corrected_content='A (korrigiert)')
        row = list(review.verified_rows(self.bundle, self.data, self.reviews))[0]
        self.assertEqual(row['text'], 'A (korrigiert)')
        self.assertEqual(row['verification']['review_status'], 'corrected')
        self.assertEqual(review.load_state(self.reviews, review.binding(self.bundle, self.data), self.data)['revision'], 3)

    def test_reject_empty_identical_or_unrequested_correction(self):
        with self.assertRaisesRegex(ValueError, 'neuen'):
            self.decide(status='corrected', corrected_content='  ')
        with self.assertRaisesRegex(ValueError, 'neuen'):
            self.decide(status='corrected', corrected_content=self.text['text'])
        with self.assertRaisesRegex(ValueError, 'nur bei'):
            self.decide(status='approved', corrected_content='unrequested')
        with self.assertRaisesRegex(ValueError, 'Unbekannte Block'):
            self.decide(block_id='missing')
        with self.assertRaisesRegex(ValueError, 'Feld'):
            self.decide(reviewer='')

    def test_review_binding_detects_tampering(self):
        state = self.decide()
        path = review.review_path(self.reviews, review.binding(self.bundle, self.data))
        obj = json.loads(path.read_text(encoding='utf8'))
        obj['binding']['render_sha256'] = 'f'*64
        path.write_text(json.dumps(obj), encoding='utf8')
        with self.assertRaisesRegex(ValueError, 'Quelle'):
            review.load_state(self.reviews, review.binding(self.bundle, self.data), self.data)
        self.assertEqual(state['revision'], 1)

    def test_geometry_normalization_crop_px_and_rotation(self):
        page = dict(cropbox=[100, 200, 300, 600], rotation=0, render=dict(size_px=[400, 800]))
        self.assertEqual(review.normalized_box(dict(bbox=[150, 300, 250, 500], coordinate_space='pdfplumber_pt'), page),
                         [0.25, 0.25, 0.75, 0.75])
        self.assertEqual(review.normalized_box(dict(bbox=[100, 200, 300, 400], coordinate_space='render_px'), page),
                         [0.25, 0.25, 0.75, 0.5])
        self.assertEqual(review.normalized_box(dict(bbox=[0.1, 0.2, 0.9, 0.8], coordinate_space='render_normalized'), page),
                         [0.1, 0.2, 0.9, 0.8])
        page['rotation'] = 90
        self.assertIsNone(review.normalized_box(dict(bbox=[150, 300, 250, 500], coordinate_space='pdfplumber_pt'), page))

    def test_reviewer_directory_cannot_modify_bundle(self):
        with self.assertRaisesRegex(ValueError, 'nicht im Extraktions-Bundle'):
            review.save_decision(self.bundle, self.data, self.bundle / 'review',
                                 block_id=self.text['id'], status='approved',
                                 reviewer='Test', visual_confirmed=True,
                                 note='', corrected_content='', expected_revision=0)

    def test_cache_corruption_rejected(self):
        (self.bundle / 'page.png').write_bytes(b'not a png')
        with self.assertRaisesRegex(RuntimeError, 'Integritätsfehler'):
            review.open_bundle(self.bundle)

    def test_http_ui_and_post_csrf(self):
        token = 'test-session-token'
        handler = make_handler(self.bundle, self.data, self.reviews, token)
        server = ThreadingHTTPServer(('127.0.0.1', 0), handler)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(lambda: (server.shutdown(), server.server_close(), worker.join(timeout=3)))

        def query(method, path, body=None, headers=None):
            conn = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=3)
            conn.request(method, path, body=body, headers=headers or {})
            result = conn.getresponse()
            content = result.read()
            status = result.status
            conn.close()
            return status, content

        code, html = query('GET', '/')
        self.assertEqual(code, 200)
        self.assertIn(b'Original-Rendering', html)
        self.assertIn(token.encode('ascii'), html)
        self.assertEqual(query('GET', '/page.png')[0], 200)
        self.assertEqual(query('GET', '/verified.jsonl')[1], b'')
        request = dict(block_id=self.text['id'], status='approved', reviewer='Webtester',
                       visual_confirmed=True, corrected_content='', note='', expected_revision=0)
        body = json.dumps(request).encode('utf8')
        base = {'Content-Type': 'application/json'}
        self.assertEqual(query('POST', '/api/decision', body, base)[0], 403)
        self.assertEqual(query('POST', '/api/decision', body, dict(base, **{'X-CSRF-Token': token,
                          'Origin': 'https://evil.example'}))[0], 403)
        self.assertEqual(query('POST', '/api/decision', body, dict(base, **{'X-CSRF-Token': token}))[0], 200)
        self.assertEqual(query('POST', '/api/decision', body, dict(base, **{'X-CSRF-Token': token}))[0], 409)
        data = json.loads(query('GET', '/api/state')[1])
        self.assertEqual(data['revision'], 1)
        self.assertEqual(json.loads(query('GET', '/verified.jsonl')[1])['verification']['reviewer'], 'Webtester')


if __name__ == '__main__':
    unittest.main()
