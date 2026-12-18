"""Dokumentgliederung aus Kopfzeilen (semantisch, mit paritaetischem Alias).

Buchkonvention: die gerade Seite traegt das Kapitel, die ungerade den aktuellen Abschnitt.
Die Klammer ``[1, §5]`` nennt Kapitel- und Abschnittsnummer. Ein Abschnitt gehoert zum
Kapitel der **naechstgelegenen geraden Seite** (kNN), weil auf ihr das Kapitel steht.

Modi:
  semantic  nur die Rollen chapter_header/section_header
  parity    nur die alten Tags chapter/section als Kopfzeilen-Alias
  auto      semantisch, wenn vorhanden, sonst paritaetisch (Default)

Reine Funktion, deterministisch, kein Journalzugriff.
"""
import re
import unicodedata

OUTLINE_SCHEMA = 'q2f-outline-1'
SEMANTIC_ROLES = {'chapter_header': 'chapter', 'section_header': 'section'}
LEGACY_ROLES = {'chapter': 'chapter', 'section': 'section'}
BRACKET = re.compile(r'\[\s*(\d+)\s*,\s*§\s*(\d+)\s*\]')
_MARKUP = re.compile(r'^#+\s*')


def clean_title(text):
    """Titel ohne Markdown-Rauschen: '## RATIONAL NUMBERS' -> 'RATIONAL NUMBERS'."""
    value = _MARKUP.sub('', (text or '').strip())
    return re.sub(r'\s+', ' ', unicodedata.normalize('NFC', value)).strip()


def source_stats(entries):
    """Statistik der Quelldateien: sortiert und vergleichbar, ohne Inhalte zu lesen."""
    return sorted([[name, int(mtime), int(size)] for name, mtime, size in entries])


def outline_fingerprint(pages, mode='auto', sources=None, schema=OUTLINE_SCHEMA):
    """Leichtgewichtiger Zustands-Fingerabdruck fuer outline.json.

    ``pages`` traegt je Seite Revision und Journal-Signatur. Der Fingerabdruck bindet
    Schema, Modus, die Seitenmenge (Seiten hinzu/entfernt) und optional die
    Quelldatei-Statistik - ohne Inhalte zu lesen oder das Journal zu replayen.
    """
    ordered = sorted(({'page': row['page'], 'revision': int(row['revision']), 'journal': row['journal']}
                      for row in pages), key=lambda row: row['page'])
    result = {'schema': schema, 'mode': mode, 'pages': ordered}
    if sources is not None:
        result['sources'] = sorted([[name, int(mtime), int(size)] for name, mtime, size in sources])
    return result


def outline_is_fresh(stored, fingerprint, schema=OUTLINE_SCHEMA):
    """Gilt das gespeicherte outline.json noch? Nur bei gleichem Schema, Modus und
    identischem Fingerabdruck (Revision/Journal je Seite, Quellen) - sonst neu ableiten."""
    if not isinstance(stored, dict) or stored.get('schema') != schema:
        return False
    if not isinstance(fingerprint, dict) or fingerprint.get('schema') != schema:
        return False
    if stored.get('mode') != fingerprint.get('mode'):
        return False
    return stored.get('fingerprint') == fingerprint


def _bare_title(label):
    """Titel ohne Zaehler: 'Kapitel 1 NUMBERS' -> 'NUMBERS'."""
    return re.sub(r'^(Kapitel|§)\s*\d*\s*', '', label or '').strip()


def page_number(page):
    digits = re.sub(r'\D', '', page or '')
    return int(digits) if digits else 0


def _context(units, mode):
    """Kopfzeilen einer Seite: Art -> (id, Titel, Rohtext), plus Klammernummern."""
    semantic, legacy = {}, {}
    for unit in units or []:
        raw = unit.get('text') or ''
        entry = (unit.get('id'), clean_title(BRACKET.sub('', raw)), raw)
        kind = SEMANTIC_ROLES.get(unit.get('role'))
        if kind:
            semantic.setdefault(kind, entry)
            continue
        kind = LEGACY_ROLES.get(unit.get('role'))
        if kind:
            legacy.setdefault(kind, entry)
    if mode == 'semantic':
        chosen = semantic
    elif mode == 'parity':
        chosen = legacy
    else:
        chosen = semantic or legacy
    # Nummern zuerst aus der gewaehlten Kopfzeile, sonst aus irgendeiner Einheit der Seite
    # (in den Daten steht die Klammer oft als eigene Einheit neben der Kopfzeile).
    chapter_no = section_no = None
    for source in (list(chosen.values()), [(None, None, u.get('text') or '') for u in units or []], ):
        for _, _, raw in source:
            match = BRACKET.search(raw)
            if match:
                chapter_no, section_no = int(match.group(1)), int(match.group(2))
                break
        if chapter_no is not None:
            break
    return chosen, chapter_no, section_no


def document_outline(pages, mode='auto'):
    """Baut Kapitel/Abschnitte aus den Kopfzeilen; ``pages`` in Lesereihenfolge."""
    contexts = []
    for page, units in pages:
        headers, chapter_no, section_no = _context(units, mode)
        contexts.append({'page': page, 'number': page_number(page), 'headers': headers,
                         'chapter': chapter_no, 'section': section_no,
                         'odd': page_number(page) % 2 == 1})

    chapter_pages, section_pages, without = {}, {}, []
    for ctx in contexts:
        kind = 'section' if ctx['odd'] else 'chapter'
        header = ctx['headers'].get(kind)
        if header is None:
            without.append({'page': ctx['page'], 'expected': kind})
            continue
        if kind == 'chapter':
            number = ctx['chapter']
            key = ('chapter', number, header[1]) if number is not None else ('chapter', header[1])
            chapter_pages.setdefault(key, {'id': 'chapter:%s' % (number if number is not None else header[1]),
                                           'number': number, 'title': header[1], 'pages': []})
            chapter_pages[key]['pages'].append(ctx['page'])
        else:
            number = ctx['section']
            key = ('section', number, header[1]) if number is not None else ('section', header[1])
            section_pages.setdefault(key, {'id': 'section:%s' % (number if number is not None else header[1]),
                                           'number': number, 'title': header[1], 'pages': []})
            section_pages[key]['pages'].append(ctx['page'])

    chapter_nodes = []
    for data in chapter_pages.values():
        label = ('Kapitel %s %s' % (data['number'], data['title'])) if data['number'] is not None \
            else ('Kapitel %s' % data['title'])
        chapter_nodes.append({'id': data['id'], 'role': 'chapter', 'level': 1, 'number': data['number'],
                              'title': label, 'page': data['pages'][0], 'pages': sorted(data['pages']),
                              'parent': None, 'children': []})
    section_nodes = []
    for data in section_pages.values():
        label = ('§%s %s' % (data['number'], data['title'])) if data['number'] is not None \
            else data['title']
        section_nodes.append({'id': data['id'], 'role': 'section', 'level': 2, 'number': data['number'],
                              'title': label, 'page': data['pages'][0], 'pages': sorted(data['pages']),
                              'parent': None, 'children': []})

    # kNN: Abschnitt -> Kapitel der naechstgelegenen geraden Seite (bei Gleichstand die naechste).
    orphans = []
    chapter_slots = [{'page': p, 'node': node} for node in chapter_nodes for p in node['pages']]
    for node in section_nodes:
        best = None
        for slot in chapter_slots:
            distance = abs(page_number(slot['page']) - page_number(node['page']))
            forward = 0 if page_number(slot['page']) > page_number(node['page']) else 1
            key = (distance, forward)
            if best is None or key < best[0]:
                best = (key, slot['node'])
        if best is None:
            orphans.append({'id': node['id'], 'title': node['title'], 'level': 2,
                            'page': node['page'], 'pages': list(node['pages'])})
            continue
        node['parent'] = best[1]['id']
        best[1]['children'].append(node)

    missing_neighbour = [{'page': p['page'], 'title': p['title']}
                         for p in orphans]
    # Gleicher Kapiteltitel mit und ohne Nummer (Realfall p52: Klammer fehlt) ist ein
    # Befund, keine zweite Gliederung. Titel ohne Nummer wird dabei verglichen.
    by_bare = {}
    for node in chapter_nodes:
        by_bare.setdefault(_bare_title(node['title']).casefold(), []).append(node)
    duplicates = []
    for group in by_bare.values():
        if len({node['number'] for node in group}) < 2:
            continue
        duplicates.append({'kind': 'chapter', 'title': _bare_title(group[0]['title']),
                           'numbers': sorted({node['number'] for node in group},
                                             key=lambda value: (value is None, value or 0)),
                           'pages': sorted({page for node in group for page in node['pages']})})
    report = {'orphans': orphans, 'level_jumps': [], 'duplicates': duplicates,
              'pages_without_header': without, 'missing_even_neighbour': missing_neighbour}
    return {'mode': mode, 'nodes': chapter_nodes + section_nodes, 'report': report}
