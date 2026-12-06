"""Runde 3, M1/M-1/M-2: Herkunft der Wortsegmente, Einmal-Render, offene Fehlerpfade.

Read-only against the local imports. External tools are replaced only in the test
process; no file of an import is written.
"""
import copy
import hashlib
import json
from pathlib import Path
import subprocess
import threading
import unittest
from unittest.mock import patch

from sciencepdf.pipeline.v4 import scan_geometry, source_candidates
from sciencepdf.pipeline.v4.review_engine import ReviewEngine
from sciencepdf.pipeline.v4.source_candidates import CandidatePage

RUNS = Path(__file__).resolve().parents[1] / 'ui-work/quality-q2f/review-runs'
FLETCHER = 'c39a787457fa4115b7793caff40b7048'
PAGE = 'p000042'
WORD_TEXT = 'Dividing by 2, we obtain the conclusion.'


def sample(run_id, page):
    run = RUNS / run_id
    path = run / page / 'source/page.json'
    if not path.is_file():
        raise unittest.SkipTest('Lokale PDF-Arbeitskopie nicht vorhanden')
    source = json.loads(path.read_bytes())
    if not Path(source['document']['path']).is_file():
        raise unittest.SkipTest('Lokales Original nicht vorhanden')
    return run, source


class Provenance(unittest.TestCase):
    """M1: a segment produced by a second reader says which binary produced it."""

    def setUp(self):
        scan_geometry.clear_caches()
        source_candidates.clear_caches()
        self.run, self.source = sample(FLETCHER, PAGE)
        self.view, _, self.control = ReviewEngine(self.run).knowledge_snapshot(PAGE)
        self.config = self.source['config']

    def page(self, source=None):
        return CandidatePage(self.view, self.control, source or self.source)

    def word_segment(self, source=None):
        rows = self.page(source).candidates('d0038')
        self.assertTrue(rows)
        part, = rows[0]['segments']
        self.assertEqual(part['method'], 'tesseract:tsv-word')
        return part

    def test_word_segment_carries_tool_hash_language_and_dpi(self):
        part = self.word_segment()
        self.assertEqual(part['text'], WORD_TEXT)
        self.assertEqual(part['tool_sha256'], self.config['tesseract_sha256'])
        self.assertEqual(part['lang'], self.config['lang'])
        self.assertEqual(part['dpi'], self.config['dpi'])

    def test_word_segment_is_not_marked_as_raster_evidence(self):
        self.assertIs(self.word_segment()['raster'], False)

    def test_provenance_is_taken_from_the_import_not_the_runtime(self):
        part = self.word_segment()
        self.assertEqual((part['lang'], part['dpi']), ('eng', 180))
        self.assertEqual(part['tool_sha256'], self.config['tesseract_sha256'])
        # Only the second reader's words carry a tool identity; plain import lines do not.
        rows = self.page().candidates('d0008')
        self.assertTrue(rows)
        self.assertTrue(all('tool_sha256' not in s for c in rows for s in c['segments']))


class OneRenderPerPage(unittest.TestCase):
    """M-1: content-addressed render cache, one Poppler run per hash in the process."""

    def setUp(self):
        scan_geometry.clear_caches()
        source_candidates.clear_caches()
        self.run, self.source = sample(FLETCHER, PAGE)
        self.view, _, self.control = ReviewEngine(self.run).knowledge_snapshot(PAGE)

    def render(self):
        return CandidatePage(self.view, self.control, self.source).rendered

    def test_repeated_pages_use_one_poppler_run(self):
        real = subprocess.run
        calls = []

        def counted(cmd, *args, **kwargs):
            calls.append(list(cmd))
            return real(cmd, *args, **kwargs)

        with patch.object(scan_geometry.subprocess, 'run', counted):
            first = self.render()
            second = self.render()
        self.assertTrue(first)
        self.assertEqual(second, first)
        self.assertEqual(len(calls), 1, calls)

    def test_parallel_pages_share_one_render(self):
        real = subprocess.run
        calls = []
        start = threading.Barrier(6)

        def counted(cmd, *args, **kwargs):
            calls.append(list(cmd))
            return real(cmd, *args, **kwargs)

        results = []
        with patch.object(scan_geometry.subprocess, 'run', counted):
            def worker():
                start.wait()
                results.append(self.render())

            threads = [threading.Thread(target=worker) for _ in range(6)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        self.assertEqual(len(results), 6)
        self.assertEqual(len({hashlib.sha256(r).hexdigest() for r in results}), 1)
        self.assertEqual(len(calls), 1, calls)

    def test_parallel_word_runs_share_one_ocr_run(self):
        image = self.render()
        real = subprocess.run
        calls = []
        start = threading.Barrier(6)

        def counted(cmd, *args, **kwargs):
            calls.append(list(cmd))
            return real(cmd, *args, **kwargs)

        results = []
        with patch.object(scan_geometry.subprocess, 'run', counted):
            def worker():
                start.wait()
                results.append(scan_geometry.ocr_word_lines(
                    image, self.source['config']['tesseract_sha256'],
                    self.source['config']['lang'], self.source['config']['dpi']))

            threads = [threading.Thread(target=worker) for _ in range(6)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        self.assertEqual(len(calls), 1, calls)
        self.assertTrue(all(reason is None for _, reason in results))
        self.assertEqual(len({len(lines) for lines, _ in results}), 1)


class OpenErrorPaths(unittest.TestCase):
    """M-2: a failed second reader is reported, never silently turned into 'no evidence'."""

    def setUp(self):
        scan_geometry.clear_caches()
        source_candidates.clear_caches()
        self.run, self.source = sample(FLETCHER, PAGE)
        self.view, _, self.control = ReviewEngine(self.run).knowledge_snapshot(PAGE)
        self.config = self.source['config']

    def test_missing_poppler_binary_is_reported(self):
        page = CandidatePage(self.view, self.control, self.source)
        with patch.object(scan_geometry, 'LOCAL_POPPLER', 'C:/nonexistent/pdftoppm.exe'):
            data, reason = page.render_evidence
        self.assertIsNone(data)
        self.assertEqual(reason, 'render_unavailable')

    def test_broken_poppler_exit_is_reported(self):
        page = CandidatePage(self.view, self.control, self.source)

        def failed(cmd, *args, **kwargs):
            raise subprocess.CalledProcessError(1, cmd)

        with patch.object(scan_geometry.subprocess, 'run', failed):
            data, reason = page.render_evidence
        self.assertIsNone(data)
        self.assertEqual(reason, 'render_unavailable')

    def test_poppler_timeout_is_reported(self):
        page = CandidatePage(self.view, self.control, self.source)

        def slow(cmd, *args, **kwargs):
            raise subprocess.TimeoutExpired(cmd, 15)

        with patch.object(scan_geometry.subprocess, 'run', slow):
            data, reason = page.render_evidence
        self.assertIsNone(data)
        self.assertEqual(reason, 'render_unavailable')

    def test_foreign_poppler_build_is_reported(self):
        source = copy.deepcopy(self.source)
        source['config']['poppler_sha256'] = '0' * 64
        page = CandidatePage(self.view, self.control, source)
        data, reason = page.render_evidence
        self.assertIsNone(data)
        self.assertEqual(reason, 'tool_hash_mismatch')

    def test_missing_tesseract_binary_is_open_not_silent(self):
        page = CandidatePage(self.view, self.control, self.source)
        with patch.object(scan_geometry, 'resolve_tool', side_effect=ValueError('tesseract fehlt')):
            with self.assertLogs('sciencepdf.pipeline.v4.source_candidates', level='WARNING') as logs:
                rows = page.candidates('d0038')
        self.assertNotIn('tesseract:tsv-word', [s['method'] for c in rows for s in c['segments']])
        self.assertEqual(page.open_reason('d0038'), 'ocr_failed')
        message = logs.records[0].getMessage()
        self.assertIn(PAGE, message)
        self.assertIn('42', message)
        self.assertIn('ocr_failed', message)

    def test_tesseract_exit_failure_is_open(self):
        page = CandidatePage(self.view, self.control, self.source)
        real = subprocess.run

        def failed(cmd, *args, **kwargs):
            if 'tesseract' in str(cmd[0]):
                raise subprocess.CalledProcessError(2, cmd, output=b'')
            return real(cmd, *args, **kwargs)

        with patch.object(scan_geometry.subprocess, 'run', failed):
            rows = page.candidates('d0038')
        self.assertNotIn('tesseract:tsv-word', [s['method'] for c in rows for s in c['segments']])
        self.assertEqual(page.open_reason('d0038'), 'ocr_failed')

    def test_tesseract_timeout_is_open(self):
        page = CandidatePage(self.view, self.control, self.source)
        real = subprocess.run

        def slow(cmd, *args, **kwargs):
            if 'tesseract' in str(cmd[0]):
                raise subprocess.TimeoutExpired(cmd, 60)
            return real(cmd, *args, **kwargs)

        with patch.object(scan_geometry.subprocess, 'run', slow):
            rows = page.candidates('d0038')
        self.assertNotIn('tesseract:tsv-word', [s['method'] for c in rows for s in c['segments']])
        self.assertEqual(page.open_reason('d0038'), 'ocr_failed')

    def test_empty_tsv_is_open_and_carries_no_word_evidence(self):
        page = CandidatePage(self.view, self.control, self.source)
        real = subprocess.run
        header = (b'level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\t'
                  b'width\theight\tconf\ttext\n')

        def empty(cmd, *args, **kwargs):
            if 'tesseract' in str(cmd[0]):
                return subprocess.CompletedProcess(cmd, 0, stdout=header, stderr=b'')
            return real(cmd, *args, **kwargs)

        with patch.object(scan_geometry.subprocess, 'run', empty):
            with self.assertLogs('sciencepdf.pipeline.v4.source_candidates', level='WARNING'):
                rows = page.candidates('d0038')
        self.assertNotIn('tesseract:tsv-word', [s['method'] for c in rows for s in c['segments']])
        self.assertEqual(page.open_reason('d0038'), 'ocr_failed')

    def test_healthy_page_stays_closed(self):
        page = CandidatePage(self.view, self.control, self.source)
        self.assertIn('tesseract:tsv-word', [s['method'] for c in page.candidates('d0038')
                                             for s in c['segments']])
        self.assertIsNone(page.open_reason('d0038'))


class HonestDocstring(unittest.TestCase):
    """N-1/N-2: the render path and its protection are stated, the size check is guarded."""

    def test_docstring_names_path_and_output_hash(self):
        text = scan_geometry.bound_render.__doc__ or ''
        self.assertIn('Pfad', text)
        self.assertIn('Hash', text)

    def test_unusable_size_is_a_reported_error_not_a_crash(self):
        def original():
            raise AssertionError('must not open the document with an unusable size')
        data, reason = scan_geometry.bound_render(
            original, 1, None, 'a' * 64, 'a' * 64,
            dict(method='poppler:pdftoppm:cropbox', dpi=180), 'b' * 64)
        self.assertIsNone(data)
        self.assertEqual(reason, 'render_unavailable')


if __name__ == '__main__':
    unittest.main()
