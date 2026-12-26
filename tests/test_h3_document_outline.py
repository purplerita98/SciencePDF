"""Dokumentgliederung aus Kopfzeilen: Seitenparität + Klammernummern (Kapitel 1, §5).

Buchkonvention: gerade Seite traegt das Kapitel, ungerade den aktuellen Abschnitt.
Die Klammer ``[1, §5]`` liefert Kapitelnummer und Abschnittsnummer; die Kapitelzuordnung
eines Abschnitts kommt per kNN von der naechsten geraden Seite. Semantische Rollen
(chapter_header/section_header) haben Vorrang, alte Tags (chapter/section) dienen als
Alias - Modus ``auto`` nimmt semantisch, wenn vorhanden, sonst paritaetisch.
"""
import json
import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.request import Request, urlopen

from sciencepdf.pipeline.v4.document_outline import document_outline

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / 'ui-work/quality-q2f/review-runs/6bd42156694d431c9f6f72567b5bac55'
RUN, PAGE = 'e' * 32, 'p000014'


def head(uid, role, text, family='margin'):
    return {'id': uid, 'role': role, 'level': None, 'text': text, 'role_family': family}


PAGES = [
    ('p000051', [head('d0003', 'section', '[1, §5] RATIONAL NUMBERS')]),
    ('p000052', [head('s7136', 'chapter', '[1, §5] NUMBERS')]),
    ('p000054', [head('d0003', 'chapter', '[1, §5] NUMBERS')]),
    ('p000055', [head('d0003', 'section', '[1, §5] RATIONAL NUMBERS')]),
    ('p000056', [head('d0003', 'chapter', '[1, §5] NUMBERS')]),
]


class HeaderOutline(unittest.TestCase):
    def setUp(self):
        self.out = document_outline(PAGES)
        self.chapters = [n for n in self.out['nodes'] if n['level'] == 1]
        self.sections = [n for n in self.out['nodes'] if n['level'] == 2]

    def test_bracket_yields_chapter_and_section_numbers(self):
        self.assertEqual([n['number'] for n in self.chapters], [1])
        self.assertEqual([n['number'] for n in self.sections], [5])
        self.assertEqual(self.chapters[0]['title'], 'Kapitel 1 NUMBERS')
        self.assertEqual(self.sections[0]['title'], '§5 RATIONAL NUMBERS')

    def test_repeated_headers_do_not_create_duplicates(self):
        self.assertEqual(len(self.chapters), 1)
        self.assertEqual(len(self.sections), 1)
        self.assertEqual(self.chapters[0]['pages'], ['p000052', 'p000054', 'p000056'])
        self.assertEqual(self.sections[0]['pages'], ['p000051', 'p000055'])

    def test_section_belongs_to_nearest_even_page_chapter(self):
        # p51 (ungerade) -> Kapitel der naechsten geraden Seite p52.
        self.assertEqual(self.sections[0]['parent'], self.chapters[0]['id'])
        self.assertEqual([c['title'] for c in self.chapters[0]['children']],
                         ['§5 RATIONAL NUMBERS'])
        self.assertEqual(self.out['report']['orphans'], [])

    def test_odd_page_without_header_is_reported(self):
        out = document_outline([('p000051', [head('d0003', 'section', '[1, §5] A')]),
                                ('p000052', [head('d0004', 'chapter', '[1, §5] B')]),
                                ('p000053', [])])
        self.assertEqual([p['page'] for p in out['report']['pages_without_header']],
                         ['p000053'])

    def test_semantic_roles_win_and_legacy_tags_are_the_fallback(self):
        semantic = [('p000052', [head('d0001', 'chapter_header', '[2, §9] ANALYSIS'),
                                 head('d0002', 'chapter', '[1, §5] ALT')])]
        auto = document_outline(semantic)
        self.assertEqual([n['number'] for n in auto['nodes']], [2])
        legacy = document_outline(semantic, mode='parity')
        self.assertEqual([n['number'] for n in legacy['nodes']], [1])

    def test_same_chapter_title_with_and_without_number_is_reported(self):
        # Realfall p52: dort fehlt die Klammer, also entsteht 'Kapitel NUMBERS' neben
        # 'Kapitel 1 NUMBERS' - das ist ein Befund, keine zweite Gliederung.
        pages = [('p000052', [head('a', 'chapter', 'NUMBERS')]),
                 ('p000054', [head('b', 'chapter', '[1, §5] NUMBERS')])]
        out = document_outline(pages)
        self.assertEqual(len(out['report']['duplicates']), 1, out['report'])
        found = out['report']['duplicates'][0]
        self.assertEqual(found['title'], 'NUMBERS')
        self.assertEqual(sorted(str(n) for n in found['numbers']), ['1', 'None'])
        self.assertEqual(found['pages'], ['p000052', 'p000054'])

    def test_missing_even_neighbour_falls_back_to_previous_even_page(self):
        pages = [('p000054', [head('d0001', 'chapter_header', '[1, §5] NUMBERS')]),
                 ('p000057', [head('d0002', 'section_header', '[1, §5] RATIONAL NUMBERS')])]
        out = document_outline(pages)
        self.assertEqual(out['nodes'][1]['parent'], out['nodes'][0]['id'])


class OutlineCacheRoute(unittest.TestCase):
    """GET /api/outline cached ueber outline.json, Fingerabdruck = Revision/Journal je Seite."""

    @classmethod
    def setUpClass(cls):
        if not FIXTURE.is_dir():
            raise unittest.SkipTest('Fixture fehlt: %s (ui-work/ ist nicht versioniert)' % FIXTURE)

    def setUp(self):
        from sciencepdf.pipeline.v4 import q2f
        self.q2f = q2f
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.run_dir = self.root / 'review-runs' / RUN
        self.run_dir.mkdir(parents=True)
        shutil.copy2(FIXTURE / 'document.json', self.run_dir)
        shutil.copytree(FIXTURE / PAGE, self.run_dir / PAGE)
        for key, value in dict(APP=self.root, RUNS=self.run_dir.parent, JOBS=self.root / 'jobs',
                               STORES=self.root / 'knowledge').items():
            self.enterContext(patch.object(q2f, key, value))
        server = q2f.LocalServer(('127.0.0.1', 0), q2f.Handler)
        server.app = q2f.App(server.server_port)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.url = 'http://' + server.app.host
        self.token = server.app.token

    def call(self, suffix, data=None):
        hdr = {'X-App-Token': self.token, 'Origin': self.url, 'Content-Type': 'application/json'}
        with urlopen(Request(self.url + suffix, headers=hdr,
                             data=None if data is None else json.dumps(dict(run=RUN, page=PAGE, **data)).encode()),
                     timeout=30) as resp:
            return json.load(resp)

    def outline(self, mode=None):
        suffix = '/api/outline?run=' + RUN + ('&mode=' + mode if mode else '')
        with urlopen(Request(self.url + suffix, headers={'X-App-Token': self.token}), timeout=30) as resp:
            return json.load(resp)

    def counted_present(self):
        calls, real = [], self.q2f.present_page

        def wrapper(*args, **kwargs):
            calls.append(args[0].get('page') if args else None)
            return real(*args, **kwargs)
        return calls, patch.object(self.q2f, 'present_page', wrapper)

    def stored_outline(self):
        return json.loads((self.run_dir / 'outline.json').read_text(encoding='utf-8'))

    def test_second_call_with_unchanged_pages_hits_outline_json_without_recomputing(self):
        calls, patched = self.counted_present()
        with patched:
            first = self.outline()
            self.assertFalse(first['cached'])
            self.assertEqual(len(calls), 1)
            second = self.outline()
            self.assertTrue(second['cached'])
            self.assertEqual(len(calls), 1, 'Cache-Treffer darf present_page nicht erneut aufrufen')
        self.assertEqual(second['nodes'], first['nodes'])
        stored = self.stored_outline()
        self.assertEqual(stored['schema'], 'q2f-outline-1')
        self.assertEqual(stored['mode'], 'auto')
        fingerprint = stored['fingerprint']
        self.assertEqual(fingerprint['schema'], 'q2f-outline-1')
        self.assertEqual(fingerprint['mode'], 'auto')
        self.assertEqual([p['page'] for p in fingerprint['pages']], [PAGE])
        self.assertEqual(fingerprint['pages'][0]['revision'], 0)
        self.assertTrue(fingerprint['pages'][0]['journal'])

    def test_page_edit_revision_change_invalidates_and_recomputes(self):
        review = self.call('/api/page-review?run=%s&page=%s' % (RUN, PAGE))
        unit = next(u for u in review['units'] if u['id'] == 'd0002')
        fields = dict(group_id=unit['id'], revision=review['revision'], snapshot=unit['snapshot'],
                      receipt=unit['receipt'], displayed=unit['members'])
        calls, patched = self.counted_present()
        with patched:
            first = self.outline()
            self.assertFalse(first['cached'])
            self.assertEqual(len(calls), 1)
            self.call('/api/page-edit', dict(data=dict(fields, action='map', actor='Isolated test fixture',
                                                       human_confirmed=True, bbox=[20, 20, 100, 60],
                                                       reason='Cache-Test: neue Revision')))
            self.assertEqual(len(sorted((self.run_dir / 'review' / PAGE).glob('*.json'))), 1)
            after_edit = len(calls)  # Present-Patch der Schreibantwort: ein zusaetzlicher present_page-Aufruf
            self.assertEqual(after_edit, 2)
            second = self.outline()
            self.assertFalse(second['cached'], 'Geaenderte Seite/Revision muss den Cache verwerfen')
            self.assertEqual(len(calls), after_edit + 1)
        self.assertEqual(self.stored_outline()['fingerprint']['pages'][0]['revision'], 1)

    def test_missing_or_corrupt_outline_json_recomputes(self):
        calls, patched = self.counted_present()
        with patched:
            self.outline()
            self.assertEqual(len(calls), 1)
            (self.run_dir / 'outline.json').unlink()
            missing = self.outline()
            self.assertFalse(missing['cached'])
            self.assertEqual(len(calls), 2)
            (self.run_dir / 'outline.json').write_text('{kaputt', encoding='utf-8')
            corrupt = self.outline()
            self.assertFalse(corrupt['cached'])
            self.assertEqual(len(calls), 3)
        self.assertEqual(self.stored_outline()['schema'], 'q2f-outline-1')

    def test_changed_mode_invalidates_the_cache(self):
        calls, patched = self.counted_present()
        with patched:
            first = self.outline('auto')
            self.assertEqual(first['mode'], 'auto')
            self.assertEqual(len(calls), 1)
            parity = self.outline('parity')
            self.assertFalse(parity['cached'], 'Anderer Modus darf nicht den alten Cache liefern')
            self.assertEqual(parity['mode'], 'parity')
            self.assertEqual(len(calls), 2)
            self.assertEqual(self.stored_outline()['fingerprint']['mode'], 'parity')


if __name__ == '__main__':
    unittest.main()
