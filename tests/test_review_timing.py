"""Review-Zeitmessung: Route, Validierung und Verdichtung (H3.2).

Prueft den echten HTTP-Pfad von `web._server` gegen eine Run-Kopie: gueltige Meldung,
ungueltige Meldung, fehlendes Token, Verdichtung mehrerer Beats und zweier Sitzungen.
Die Ablage wird ueber SCIENCEPDF_TIMING_ROOT in ein temporaeres Verzeichnis gelenkt -
der Run selbst bleibt unveraendert.
"""
import json
import os
import shutil
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from sciencepdf.pipeline.v4 import web

SOURCE_RUN = Path(__file__).resolve().parents[1] / 'ui-work/quality-q2f/review-runs/7ffd6088daf34c618fa3934dd143bc7e'


class TimingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not SOURCE_RUN.is_dir():
            raise unittest.SkipTest(f'Run-Kopie fehlt: {SOURCE_RUN}')
        cls.tmp = Path(tempfile.mkdtemp(prefix='h3-timing-'))
        cls.run_dir = cls.tmp / 'run'
        shutil.copytree(SOURCE_RUN, cls.run_dir)
        cls.timing_root = cls.tmp / 'timing'
        os.environ['SCIENCEPDF_TIMING_ROOT'] = str(cls.timing_root)
        cls.server = web._server(cls.run_dir, 0)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f'http://{cls.server.host}'
        with urllib.request.urlopen(cls.base + '/api/pages', timeout=10) as response:
            cls.token = json.loads(response.read())['review_token']

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=10)
        os.environ.pop('SCIENCEPDF_TIMING_ROOT', None)
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        # Jeder Test startet mit leerer Zeitablage (deterministische Sitzungszahlen).
        self.timing_file().unlink(missing_ok=True)

    def post(self, body, token=True):
        data = json.dumps(body).encode('utf8') if isinstance(body, (dict, list)) else body
        request = urllib.request.Request(
            self.base + '/api/pages/p000023/time', data=data, method='POST',
            headers={'Content-Type': 'application/json', 'Origin': self.base,
                     **({'X-Review-Token': self.token} if token else {})})
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())

    def timing_file(self, page='p000023'):
        return self.timing_root / self.run_dir.name / f'{page}.json'

    def test_valid_report_is_stored(self):
        status, body = self.post({'session_id': 'aabbccdd01', 'active_ms': 90_000, 'wall_ms': 120_000})
        self.assertEqual(status, 200, body)
        self.assertEqual(body['active_ms'], 90_000)
        self.assertEqual(body['pauses_ms'], 30_000)
        stored = json.loads(self.timing_file().read_text(encoding='utf8'))
        self.assertEqual(stored['schema'], 'review-timing-1')
        self.assertEqual(stored['page'], 'p000023')
        self.assertEqual(stored['session_count'], 1)

    def test_run_artifacts_stay_untouched(self):
        self.assertFalse((self.run_dir / 'review' / 'p000023' / '_timing.json').exists())
        self.assertEqual(sorted(p.name for p in (self.run_dir / 'review' / 'p000023').glob('*.json'))[:1],
                         ['000000000001.json'])

    def test_beats_merge_to_maximum(self):
        self.post({'session_id': 'bbbbbbbb01', 'active_ms': 10_000, 'wall_ms': 20_000})
        status, body = self.post({'session_id': 'bbbbbbbb01', 'active_ms': 40_000, 'wall_ms': 50_000})
        self.assertEqual(status, 200)
        stored = json.loads(self.timing_file().read_text(encoding='utf8'))
        self.assertEqual(stored['sessions']['bbbbbbbb01']['active_ms'], 40_000)
        self.assertEqual(stored['sessions']['bbbbbbbb01']['beats'], 2)

    def test_two_sessions_sum(self):
        self.post({'session_id': 'cccccccc01', 'active_ms': 5_000, 'wall_ms': 6_000})
        status, body = self.post({'session_id': 'dddddddd01', 'active_ms': 7_000, 'wall_ms': 9_000})
        self.assertEqual(status, 200)
        self.assertGreaterEqual(body['active_ms'], 12_000)
        self.assertGreaterEqual(body['session_count'], 2)

    def test_active_longer_than_wall_is_rejected(self):
        status, body = self.post({'session_id': 'eeeeeeee01', 'active_ms': 100_000, 'wall_ms': 10_000})
        self.assertEqual(status, 400, body)
        self.assertIn('Aktive Zeit', body['error'])

    def test_wrong_shape_is_rejected(self):
        status, body = self.post({'session_id': 'ffffffff01', 'active_ms': 10})
        self.assertEqual(status, 400, body)

    def test_missing_token_is_rejected(self):
        status, _ = self.post({'session_id': 'aaaa1111', 'active_ms': 1, 'wall_ms': 2}, token=False)
        self.assertEqual(status, 403)


if __name__ == '__main__':
    unittest.main()
