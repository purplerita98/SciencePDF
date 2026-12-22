"""Bibliotheksansicht (Q2F): Cache-Treffer, Invalidierung und Seitenwiederverwendung.

Die Ansicht kostete fuer jede Seite Bildhash, Journal-Replay und Gruppenansicht.
Der Cache stempelt Auftraege, Labels, Laufartefakte, Journalereignisse und
PDF-Metadaten; eine Aenderung an einer Seite darf nur diese Seite neu rechnen.
"""
import hashlib
import json
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sciencepdf.pipeline.v4 import book_library, q2f, web
from sciencepdf.pipeline.v4.review_engine import ReviewEngine

RUN = 'a' * 32
DOC = 'b' * 64
IMAGE = b'\x89PNG\r\n\x1a\nreview fixture'


class LibraryCache(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.runs = self.root / 'review-runs'
        self.run = self.runs / RUN
        self.page = {1: 'p000001', 2: 'p000002'}
        self.write(self.run / 'document.json', {'document_id': DOC, 'pdf': str(self.root / 'book.pdf')})
        self.add_page(1, ['$E=mc^2$', 'Zweiter Absatz'])
        self.add_page(2, ['Nur eine Seite'])
        for key, value in dict(APP=self.root, RUNS=self.runs).items():
            patcher = patch.object(q2f, key, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.library = q2f.App(0).library
        self.job = dict(id=RUN, run_id=RUN, status='ready', pdf=str(self.root / 'book.pdf'), pages='1-2')

    def write(self, path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(value if isinstance(value, bytes) else json.dumps(value).encode())

    def add_page(self, number, texts):
        name = self.page[number]
        folder = self.run / name
        self.write(folder / 'source/page.json', {'page': {'physical': number},
                                                 'document': {'sha256': DOC}, 'blocks': []})
        self.write(folder / 'source/page.png', IMAGE)
        draft = '# Draft\n\n' + '\n\n'.join(texts)
        self.write(folder / 'draft/record.json', {'success': True, 'text': draft,
                                                  'image_sha256': hashlib.sha256(IMAGE).hexdigest()})
        self.write(folder / 'draft/page.md', draft.encode())
        self.control(number, texts)

    def control(self, number, texts, document=DOC):
        self.write(self.run / self.page[number] / 'control/result.json', {
            'size_px': [400, 800],
            'page_ref': {'physical': number, 'render_sha256': hashlib.sha256(IMAGE).hexdigest(),
                         'document_sha256': document},
            'hints': [],
            'nodes': [{'id': f'd000{i}', 'kind': 'paragraph', 'text': text} for i, text in enumerate(texts, 1)]})

    def entry(self, result):
        return next(e for b in result['books'] for e in b['entries'] if e['id'] == RUN)

    def test_cache_hit_and_invalidation(self):
        with patch.object(self.library, '_collect', wraps=self.library._collect) as collect:
            first = self.library.collect([self.job])
            again = self.library.collect([self.job])
            self.assertEqual(first, again)
            self.assertEqual(collect.call_count, 1)
            self.assertEqual(self.entry(first)['review'], {'approved': 0, 'total': 3, 'unavailable': 0})
            first['books'][0]['title'] = 'Vom Aufrufer veraendert'
            self.assertNotEqual(self.library.collect([self.job])['books'][0]['title'], 'Vom Aufrufer veraendert')
            # Geaenderte Seitenkontrolle: neue Gruppe, Ergebnis und Cache werden neu gebaut.
            self.control(1, ['$E=mc^2$', 'Zweiter Absatz', 'Dritter Absatz'])
            changed = self.library.collect([self.job])
            self.assertEqual(collect.call_count, 2)
            self.assertEqual(self.entry(changed)['review']['total'], 4)
            self.assertEqual(self.library.collect([self.job]), changed)
            self.assertEqual(collect.call_count, 2)
            # Manuelle Buchmetadaten sind Teil des Schluessels.
            (self.root / 'book-labels.json').write_text(json.dumps(
                {'schema': 1, 'books': {DOC: {'title': 'Handgebundener Titel'}}}), encoding='utf8')
            labelled = self.library.collect([self.job])
            self.assertEqual(collect.call_count, 3)
            self.assertEqual(labelled['books'][0]['title'], 'Handgebundener Titel')
            self.assertEqual(labelled['books'][0]['title_source'], 'manual')
            # Auftragsliste ist Teil des Schluessels.
            queued = dict(self.job, id='c' * 32, run_id=None, status='waiting')
            self.library.collect([self.job, queued])
            self.assertEqual(collect.call_count, 4)

    def test_only_changed_page_is_recomputed(self):
        calls = []
        real_view = ReviewEngine.view
        def spy(engine, page):
            calls.append(page)
            return real_view(engine, page)
        with patch.object(ReviewEngine, 'view', spy):
            self.library.collect([self.job])
            self.assertEqual(sorted(calls), ['p000001', 'p000002'])
            calls.clear()
            self.control(2, ['Nur eine Seite', 'Neuer Absatz'])
            result = self.library.collect([self.job])
            self.assertEqual(calls, ['p000002'], 'Nur die geaenderte Seite wird neu gelesen')
            self.assertEqual(self.entry(result)['review']['total'], 4)
            calls.clear()
            self.library.collect([self.job])
            self.assertEqual(calls, [], 'Unveraenderter Stand kommt aus dem Cache')

    def test_artifact_damage_is_not_hidden_by_cache(self):
        self.library.collect([self.job])
        (self.run / self.page[1] / 'draft/page.md').write_bytes(b'# Draft\n\nAbweichender Text')
        result = self.library.collect([self.job])
        self.assertEqual(self.entry(result)['review']['unavailable'], 1)
        self.assertIn(1, self.entry(result)['pages'], 'Gebundene Seite bleibt gelistet')

    def test_read_honours_limit_boundary(self):
        for size, expected in ((0, b''), (1, b'x'), (4, b'x' * 4), (5, None), (8, None)):
            path = self.root / f'limit-{size}.bin'
            path.write_bytes(b'x' * size)
            self.assertEqual(web._read(self.root, path.name, limit=4), expected)
        self.assertIsNone(web._read(self.root, 'fehlt.bin'))
        self.assertEqual(book_library.run_stamp(self.run)[0] is not None, True)

    def make_library(self, cache_dir):
        return book_library.Library(self.root, self.runs, lambda rid: self.run, q2f.ReviewEngine, cache_dir=cache_dir)

    def test_cache_dir_lives_in_project_folder_and_can_be_overridden(self):
        from sciencepdf import paths
        root = paths.checkout_root()
        self.assertIsNotNone(root)
        self.assertEqual(paths.cache_dir(), root / '.cache')
        with patch.dict(os.environ, {paths.CACHE_ENV: str(self.root / 'cc')}):
            self.assertEqual(paths.cache_dir(), (self.root / 'cc').resolve())
        with patch.object(paths, 'checkout_root', lambda: None), patch.dict(os.environ, {paths.CACHE_ENV: ''}):
            self.assertIsNone(paths.cache_dir())
        self.assertIsNone(self.library._disk_file, 'Temp-Laeufe ausserhalb des Checkouts schreiben keinen Platten-Cache')

    def test_disk_cache_survives_restart_without_recomputation(self):
        cache = self.root / 'cache'
        first = self.make_library(cache).collect([self.job])
        files = list(cache.glob('library-*.json'))
        self.assertEqual(len(files), 1)
        self.assertGreater(files[0].stat().st_size, 0)
        calls = []
        real_view = ReviewEngine.view
        with patch.object(ReviewEngine, 'view', lambda engine, page: (calls.append(page), real_view(engine, page))[1]):
            restarted = self.make_library(cache)
            result = restarted.collect([self.job])
        self.assertEqual(result, first)
        self.assertEqual(calls, [], 'Neustart liest den Platten-Cache statt neuer Seitenansichten')
        self.assertEqual(len(restarted._pages), 2)

    def test_disk_cache_invalidates_only_changed_page_after_restart(self):
        cache = self.root / 'cache'
        self.make_library(cache).collect([self.job])
        self.control(1, ['$E=mc^2$', 'Zweiter Absatz', 'Dritter Absatz'])
        calls = []
        real_view = ReviewEngine.view
        with patch.object(ReviewEngine, 'view', lambda engine, page: (calls.append(page), real_view(engine, page))[1]):
            changed = self.make_library(cache).collect([self.job])
        self.assertEqual(calls, ['p000001'], 'Nur die geaenderte Seite wird neu gelesen')
        self.assertEqual(self.entry(changed)['review']['total'], 4)
        self.assertEqual(self.make_library(cache).collect([self.job]), changed)

    def test_pdf_labels_are_cached_by_file_stamp(self):
        pdf = self.root / 'book.pdf'
        pdf.write_bytes(b'%PDF-1.4 erste Fassung')
        sha = hashlib.sha256(pdf.read_bytes()).hexdigest()
        self.write(self.run / 'document.json', {'document_id': sha, 'pdf': str(pdf)})
        for number, name in self.page.items():
            self.write(self.run / name / 'source/page.json', {'page': {'physical': number},
                                                             'document': {'sha256': sha}, 'blocks': []})
        self.control(1, ['$E=mc^2$', 'Zweiter Absatz'], document=sha)
        self.control(2, ['Nur eine Seite'], document=sha)
        job = dict(self.job, pdf=str(pdf))
        cache = self.root / 'cache'
        calls = []
        answer = [(sha, {'title': 'Titel A', 'author': 'Autorin A'}, True)]
        def read(path, expected):
            calls.append((path, expected))
            return answer[0]
        with patch.object(book_library, '_read_pdf', read):
            first = self.make_library(cache).collect([job])
            self.assertEqual(len(calls), 1)
            self.assertEqual(first['books'][0]['title'], 'Titel A')
            self.assertEqual(first['books'][0]['title_source'], 'pdf')
            again = self.make_library(cache).collect([job])
            self.assertEqual(len(calls), 1, 'Unveraenderte PDF wird nach Neustart nicht neu gelesen')
            self.assertEqual(again, first)
            pdf.write_bytes(b'%PDF-1.4 zweite Fassung mit anderem Inhalt')
            answer[0] = (hashlib.sha256(pdf.read_bytes()).hexdigest(), {'title': 'Titel B', 'author': ''}, False)
            changed = self.make_library(cache).collect([job])
            self.assertEqual(len(calls), 2, 'Geaenderte PDF wird neu gelesen')
            self.assertEqual(changed['books'][0]['title'], 'book.pdf')
            self.assertEqual(changed['books'][0]['title_source'], 'fallback')

    def test_corrupt_cache_file_is_ignored_and_rewritten(self):
        cache = self.root / 'cache'
        first = self.make_library(cache).collect([self.job])
        (file,) = cache.glob('library-*.json')
        file.write_text('{kaputt', encoding='utf8')
        result = self.make_library(cache).collect([self.job])
        self.assertEqual(result, first)
        data = json.loads(file.read_text(encoding='utf8'))
        self.assertEqual(data['schema'], 1)
        self.assertIn('pages', data)

    def test_signature_equals_run_stamp_and_tracks_changes(self):
        _, stamps = self.library._signature([self.job], None)
        path = os.path.join(str(self.runs), RUN)
        self.assertEqual(stamps[path], book_library.run_stamp(self.run))
        before = stamps[path]
        revdir = self.run / 'review' / self.page[1]
        revdir.mkdir(parents=True, exist_ok=True)
        (revdir / '000000000001.json').write_text('{}', encoding='utf8')
        _, stamps2 = self.library._signature([self.job], None)
        self.assertNotEqual(stamps2[path], before)
        self.assertEqual(stamps2[path], book_library.run_stamp(self.run))
        (self.run / 'unknown-file.txt').write_text('x', encoding='utf8')
        _, stamps3 = self.library._signature([self.job], None)
        self.assertEqual(stamps3[path], stamps2[path], 'Unbekannte Dateien aendern den Stempel nicht')

    def test_no_hardcoded_repo_paths(self):
        from sciencepdf import paths
        root = paths.checkout_root()
        self.assertIsNotNone(root)
        script = (root / 'tools' / 'run-agent52.ps1').read_text(encoding='utf8')
        self.assertNotIn(str(root), script)
        self.assertNotIn('Open-Webui', script)
        self.assertIn('Split-Path -Parent $PSScriptRoot', script)
        html = (root / 'src/sciencepdf/pipeline/v4/q2f.html').read_text(encoding='utf8')
        self.assertIsNone(re.search('[A-Za-z]:' + re.escape(chr(92)), html), 'kein Laufwerkspfad im HTML')
        client = (root / 'src/sciencepdf/extraction/core/pepper_client.py').read_text(encoding='utf8')
        self.assertIn("os.environ.get('WINDIR'", client)


if __name__ == '__main__':
    unittest.main()
