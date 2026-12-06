"""Windows smoke test: real PowerShell launcher, synthetic run, GET only."""
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time
import unittest
from http.client import HTTPConnection

ROOT = Path(__file__).resolve().parents[1]
LAUNCHER = 'Start-SciencePDF-GroupReview.ps1'
POWERSHELL = shutil.which('powershell.exe')
PNG = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jX1sAAAAASUVORK5CYII=')


def hashes(root):
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in root.rglob('*') if p.is_file()}


@unittest.skipUnless(os.name == 'nt' and POWERSHELL and shutil.which('py.exe'),
                     'Windows PowerShell and the Python launcher are required')
class GroupReviewLauncher(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        launcher = ROOT / LAUNCHER
        if not launcher.is_file():
            raise AssertionError(f'New group review launcher missing: {launcher}')
        scratch = Path.home() / 'AppData/Local/hermes/cache/scratch'
        base = scratch if scratch.is_dir() else None
        # Keep synthetic evidence isolated; never copy a real review run.
        cls.sandbox = Path(tempfile.mkdtemp(prefix='sciencepdf-review-p0-', dir=base))
        cls.project = cls.sandbox / 'Project with spaces'
        modules = cls.project / 'src' / 'sciencepdf' / 'pipeline' / 'v4'
        modules.mkdir(parents=True)
        for pkg in (cls.project / 'src' / 'sciencepdf',
                    cls.project / 'src' / 'sciencepdf' / 'pipeline',
                    modules):
            (pkg / '__init__.py').write_text('', encoding='utf-8')
        for name in ('review_ui.py', 'review_ui.html', 'review_engine.py', 'review_gate.py', 'web.py', 'web.html',
                     'control.py', 'structure_projection.py', 'regions.py', 'page_review.py'):
            shutil.copyfile(ROOT / 'src' / 'sciencepdf' / 'pipeline' / 'v4' / name, modules / name)
        shutil.copyfile(launcher, cls.project / LAUNCHER)
        fixture = cls.sandbox / 'synthetic-source'
        page = fixture / 'p000001'
        fmt = 'Synthetic paragraph for launcher smoke test.'
        data = {
            'document.json': {'title': 'Synthetic fixture (not source data)'},
            'p000001/source/page.png': PNG,
            'p000001/draft/page.md': fmt.encode('utf-8'),
            'p000001/draft/record.json': dict(success=True, text=fmt,
                                              image_sha256=hashlib.sha256(PNG).hexdigest()),
            # Ein control/result.json ohne Seitenbindung gilt als Bestandsschaden
            # (500); der synthetische Analyzer schreibt seine Bindung mit.
            'p000001/control/result.json': dict(size_px=[1, 1], hints=[],
                                                page_ref=dict(physical=1,
                                                              render_sha256=hashlib.sha256(PNG).hexdigest()),
                                                nodes=[dict(id='synthetic-node', kind='paragraph', text=fmt)]),
        }
        for name, obj in data.items():
            p = fixture / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(obj if isinstance(obj, bytes) else json.dumps(obj).encode('utf-8'))
        cls.fixture = fixture
        cls.run_copy = cls.project / 'ui-work' / 'synthetic run [copy]'
        shutil.copytree(fixture, cls.run_copy)
        cls.incomplete = cls.project / 'ui-work' / 'incomplete'
        cls.incomplete.mkdir()

    def args(self, *args):
        # Process-only; do not alter the user's persistent execution policy.
        return [POWERSHELL, '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'RemoteSigned',
                '-File', str(self.project / LAUNCHER), *args]

    def rejects(self, expected, *args):
        result = subprocess.run(self.args(*args), cwd=self.sandbox, capture_output=True, timeout=12)
        output = result.stdout + result.stderr
        self.assertNotEqual(result.returncode, 0, output)
        self.assertIn(expected, output)
        self.assertNotIn(b'Open http://', output)

    def test_no_run_does_not_start_even_with_valid_copy_present(self):
        self.rejects(b'-Run', '-Port', '0')

    def test_outside_run_is_rejected(self):
        self.rejects(b'ui-work', '-Run', str(self.fixture), '-Port', '0')

    def test_incomplete_run_is_rejected(self):
        self.rejects(b'document.json', '-Run', str(self.incomplete), '-Port', '0')

    def test_invalid_port_is_rejected(self):
        self.rejects(b'65536', '-Run', str(self.run_copy), '-Port', '65536')

    def test_serves_group_html_and_engine_without_mutating_run(self):
        before = hashes(self.run_copy)
        out = self.sandbox / 'http-smoke.log'
        with out.open('xb') as stream:
            p = subprocess.Popen(self.args('-Run', str(self.run_copy.relative_to(self.sandbox)), '-Port', '0'),
                                 cwd=self.sandbox, stdout=stream, stderr=subprocess.STDOUT)
            try:
                port = self.wait_for_url(p, out)
                status, headers, body = self.get(port, '/')
                self.assertEqual(status, 200)
                html = (self.project / 'src/sciencepdf/pipeline/v4/review_ui.html').read_text(encoding='utf-8')
                self.assertEqual(body, html.encode('utf-8'))
                self.assertIn(b'<title>SciencePDF Review (Gruppen)</title>', body)
                self.assertIn("default-src 'none'", headers['Content-Security-Policy'])
                status, _, raw = self.get(port, '/api/pages')
                self.assertEqual(status, 200)
                self.assertEqual([p['id'] for p in json.loads(raw)['pages']], ['p000001'])
                status, _, raw = self.get(port, '/api/pages/p000001/engine')
                self.assertEqual(status, 200, raw)
                result = json.loads(raw)
                self.assertTrue(result['reviewable'])
                self.assertEqual(result['revision'], 0)
                self.assertEqual([g['members'] for g in result['groups']], [['synthetic-node']])
                status, _, image = self.get(port, result['image_url'])
                self.assertEqual((status, image), (200, PNG))
            finally:
                if p.poll() is None:
                    # Only the test-owned PowerShell process and its descendants.
                    killed = subprocess.run(['taskkill.exe', '/PID', str(p.pid), '/T', '/F'],
                                            capture_output=True, timeout=8)
                    p.wait(timeout=8)
                    self.assertEqual(killed.returncode, 0, killed.stdout + killed.stderr)
        self.assertEqual(hashes(self.run_copy), before)
        self.assertEqual(hashes(self.fixture), before)
        print(f'\nVerified HTTP 200 for /, /api/pages, /api/pages/p000001/engine and the page PNG; '
              f'fixture hashes unchanged. Launcher log: {out}')

    def wait_for_url(self, proc, log):
        end = time.monotonic() + 12
        while time.monotonic() < end:
            raw = log.read_bytes()
            m = re.search(rb'Open http://127\.0\.0\.1:(\d+)/', raw)
            if m:
                return int(m[1])
            if proc.poll() is not None:
                break
            time.sleep(0.05)
        self.fail(f'No loopback URL from launcher (exit={proc.poll()}): {raw!r}')

    @staticmethod
    def get(port, path):
        conn = HTTPConnection('127.0.0.1', port, timeout=4)
        try:
            conn.request('GET', path)
            response = conn.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            conn.close()
