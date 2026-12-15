"""Dokumentgliederung aus Kopfzeilen: Seitenparität + Klammernummern (Kapitel 1, §5).

Buchkonvention: gerade Seite traegt das Kapitel, ungerade den aktuellen Abschnitt.
Die Klammer ``[1, §5]`` liefert Kapitelnummer und Abschnittsnummer; die Kapitelzuordnung
eines Abschnitts kommt per kNN von der naechsten geraden Seite. Semantische Rollen
(chapter_header/section_header) haben Vorrang, alte Tags (chapter/section) dienen als
Alias - Modus ``auto`` nimmt semantisch, wenn vorhanden, sonst paritaetisch.
"""
import unittest

from sciencepdf.pipeline.v4.document_outline import document_outline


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


if __name__ == '__main__':
    unittest.main()
