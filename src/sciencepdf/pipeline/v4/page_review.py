"""Versioned unit edits and page presentation for the integrated review."""
import copy
import re

from .control import _Draft
from .regions import bbox_ok, enclosing_box
from .structure_projection import substructure

EDIT = 'review-page-structure-1'
BATCH = 'review-page-batch-1'
UNIT_ID = r'(?:d[0-9]{4,}|s[0-9a-f]{32})'
# The role is semantic metadata; kind still controls parsing and review ownership.
# Existing identifiers are never renamed or removed: journals of finished runs are
# replayed against this catalogue. `exercise` stays readable as the legacy alias of
# the new canonical 'task' role (old journals and old approvals keep their value).
ROLE_GROUPS = (
    ('Gliederung', (('heading', 'Überschrift', 'outline', 1), ('chapter', 'Kapitel', 'outline', 1),
                    ('section', 'Abschnitt', 'outline', 2), ('subsection', 'Unterabschnitt', 'outline', 3))),
    ('Aufgaben', (('task_heading', 'Aufgabenüberschrift', 'outline', 2), ('task', 'Aufgabe', 'task', 3),
                  ('subtask', 'Teilaufgabe', 'task', 4))),
    ('Listen', (('list_item', 'Listeneintrag', 'list', 1),)),
    ('Verzeichnis', (('contents', 'Inhaltsverzeichnis', 'outline', 1),
                     ('toc_entry', 'Verzeichniseintrag', 'entry', 1))),
    # Kopfzeilen-Kontext: die gerade Seite traegt das Kapitel, die ungerade den Abschnitt.
    # Eigene Rollen, damit die Gliederung semantisch gelesen wird (Alias: chapter/section).
    ('Kopfzeilen-Kontext', (('chapter_header', 'Kapitel-Kopfzeile', 'margin', None),
                            ('section_header', 'Abschnitts-Kopfzeile', 'margin', None))),
    ('Seitenelemente', (('running_header', 'Kopfzeile', 'margin', None), ('running_footer', 'Fußzeile', 'margin', None),
                        ('page_number', 'Seitenzahl (gedruckt)', 'margin', None))),
    ('Inhalt', (('body', 'Absatz / Fließtext', 'text', None), ('definition', 'Definition', 'text', None),
                ('rule', 'Regel', 'text', None), ('theorem', 'Satz / Theorem', 'text', None),
                ('lemma', 'Lemma', 'text', None), ('corollary', 'Folgerung', 'text', None),
                ('proof', 'Beweis', 'text', None), ('example', 'Beispiel', 'text', None),
                ('exercise', 'Aufgabe', 'text', None), ('remark', 'Bemerkung', 'text', None))),
)
ROLE_META = {ident: (family, default) for _, roles in ROLE_GROUPS for ident, _, family, default in roles}
LEGACY_ROLES = {'heading', 'chapter', 'section', 'contents', 'toc_entry', 'body'}
# Families a semantic parent may belong to; level requirements follow ROLE_META.
HIERARCHY_FAMILIES = frozenset({'outline', 'task', 'list'})
# Kinds whose text is owned by parsing: a role may be attached, the node itself stays.
PROTECTED_KINDS = frozenset({'list_item', 'caption', 'table', 'display_math'})


class InvalidRequest(ValueError):
    """Clientseitig falsche Eingabe: 4xx mit Klartext, kein Bestandsfehler."""

    status = 422


def semantic_group(node, by):
    """Section ownership is not approval ownership."""
    nodes = substructure(node, by)
    if node['kind'] == 'heading':
        return [node] + [by[k] for k in node['children'] if by[k]['kind'] == 'inline_math']
    return nodes


# Welche Kindknoten eine Einheit mitprueft. Die Menge ist Vertrag, nicht Heuristik:
# sie entscheidet Anzeige UND Replay (Altjournal-Zustand). Zwei Ableitungen waeren
# genau der Fehler, der `previous_state` vom gelesenen Zustand trennt.
ELIGIBLE_MEMBERS = {
    'table': frozenset({'table_row', 'table_cell', 'inline_math'}),
    'paragraph': frozenset({'inline_math'}),
    'list_item': frozenset({'inline_math'}),
    'heading': frozenset({'inline_math'}),
    'caption': frozenset({'inline_math'}),
}
# Section-Kinder bleiben getrennte Einheiten; nur diese Kinds sind dort erwartbar.
SECTION_KINDS = frozenset({'heading', 'paragraph', 'table', 'table_row', 'table_cell',
                           'inline_math', 'display_math'})
AMBIGUOUS = 'ambiguous relationships'
UNSUPPORTED = 'unsupported descendant kind'


def unit_members(node, by, generated=False):
    """Mitglieder einer Pruefeinheit - eine Ableitung fuer Anzeige und Replay.

    Rueckgabe ``(members, structural, warning)``. `structural` heisst: die Einheit
    ist ihre eigene Struktur (Zeilen/Zellen einer Tabelle usw.). `warning` ist
    `None` oder einer der beiden Texte, die die Ansicht als Seitehinweis fuehrt;
    bei `AMBIGUOUS` ist die Einheit nicht pruefbar (Ansicht: Konflikt).
    """
    eligible = ELIGIBLE_MEMBERS
    members = [node]
    structural = False
    if node['kind'] not in eligible:
        return members, structural, None
    try:
        all_nodes = substructure(node, by)
        if node['kind'] == 'heading' and any(n['kind'] not in eligible[node['kind']]
                                            for n in all_nodes[1:]):
            # Section ownership is not approval ownership: Sectionkinder bleiben
            # eigene Einheiten (nur bei neu erzeugten Wurzeln gilt die semantische
            # Gruppe) - der Hinweis aendert die Mitglieder nicht.
            members = semantic_group(node, by) if generated else [node]
            if any(n['kind'] not in SECTION_KINDS for n in all_nodes[1:]):
                return members, structural, UNSUPPORTED
            return members, structural, None
        if all(n['kind'] in eligible[node['kind']] for n in all_nodes[1:]):
            return all_nodes, True, None
        return members, structural, UNSUPPORTED
    except (ValueError, RecursionError):
        return members, structural, AMBIGUOUS


def _role_parent(value, node, by):
    """Validate a semantic parent inside the same page revision; never a structural edge.

    Empty string and None clear the assignment. The parent must exist on this page, be
    another unit, carry a hierarchy role and must not close a cycle through role_parent.
    """
    if value is None or value == '':
        return None
    if type(value) is not str or not re.fullmatch(UNIT_ID, value):
        raise InvalidRequest('Übergeordnete Einheit ungültig: keine Einheiten-Id')
    parent = by.get(value)
    if parent is None:
        raise InvalidRequest('Übergeordnete Einheit unbekannt: Ziel existiert nicht auf dieser Seite')
    if value == node['id']:
        raise InvalidRequest('Eine Einheit kann nicht ihr eigenes Elternteil sein')
    if ROLE_META.get(parent.get('role'), (None, None))[0] not in HIERARCHY_FAMILIES:
        raise InvalidRequest('Übergeordnete Einheit braucht eine Rolle aus Gliederung, Aufgabe oder Liste')
    seen, current = {node['id']}, parent
    while current is not None:
        link = current.get('role_parent')
        if not link:
            return value
        if link in seen:
            raise InvalidRequest('Zyklische Rollenzuordnung')
        if link not in by:
            raise InvalidRequest('Übergeordnete Einheit unbekannt: Kette verweist auf eine fehlende Einheit')
        seen.add(link)
        current = by[link]
    return value


def text_core(text):
    """Comparable core of a unit text: markdown markers, math delimiters, spacing removed.

    Clients may send the text they display; only the core is compared and the stored
    text is always the one already owned by parsing.
    """
    value = text.strip()
    value = re.sub(r'^(?:#{1,6}\s*)+', '', value)
    value = re.sub(r'^(?:\*\*|__)\s*', '', value)
    value = re.sub(r'\s*(?:\*\*|__)$', '', value)
    for opening, closing in (('$$', '$$'), ('\\(', '\\)'), ('\\[', '\\]')):
        if len(value) > len(opening) + len(closing) and value.startswith(opening) and value.endswith(closing):
            value = value[len(opening):len(value) - len(closing)]
    value = value.replace('**', '').replace('__', '').replace('$', '')
    return ' '.join(value.split())


def edit_unit(control, event, prior_ids, current_text):
    graph = copy.deepcopy(control)
    by = {n['id']: n for n in graph['nodes']}
    operation, target, spec = event['operation'], event['group_id'], event['unit']
    node = by.get(target)
    if not node or type(spec) is not dict or operation not in ('add_unit', 'remove_unit', 'classify_unit'):
        raise ValueError('Einheit oder Strukturaktion ungültig')
    roots = {'paragraph', 'heading', 'display_math', 'table', 'caption'}
    parent = by.get(node.get('parent_id'))
    if operation == 'add_unit':
        if node['kind'] == 'page':
            parent = node
        elif node['kind'] not in roots or not parent or parent['kind'] not in ('page', 'heading'):
            raise ValueError('Einfügung nur nach einer eigenständigen Einheit')
        if set(spec) != {'text', 'ids'} or type(spec['ids']) is not list:
            raise ValueError('Neue Einheit ungültig')
        parsed = parse_unit(spec['text'])
        if parsed[0]['kind'] not in ('paragraph', 'heading', 'display_math', 'table'):
            raise ValueError('Nicht unterstützter Einheitentyp')
        ids = spec['ids']
        if (len(ids) != len(parsed) or any(type(x) is not str or not re.fullmatch(r's[0-9a-f]{32}', x) for x in ids)
                or len(set(ids)) != len(ids) or set(ids) & prior_ids):
            raise ValueError('Neue IDs fehlen, kollidieren oder wurden bereits benutzt')
        replace = dict(zip((n['id'] for n in parsed), ids, strict=True))
        for n in parsed:
            n.update(id=replace[n['id']], parent_id=replace.get(n['parent_id'], parent['id']),
                     children=[replace[k] for k in n['children']], page_ref=copy.deepcopy(node['page_ref']),
                     bbox=None, line_range=None, visual_verified=False)
        position = len(parent['children']) if node is parent else parent['children'].index(target) + 1
        parent['children'].insert(position, ids[0])
        graph['nodes'].extend(parsed)
        return graph, ids, []
    # List containers ('list') stay excluded on purpose: they carry no own text, their
    # group is ownership-only (never actionable), and the item hierarchy is expressed by
    # `parent` on the items, so a container role could never be reviewed or confirmed.
    # A list container may only hold list items, so no paragraph can be promoted to a
    # heading inside a list without the structural edge that a heading needs.
    allowed_parents = ('page', 'heading', 'list') if node['kind'] == 'list_item' else ('page', 'heading')
    if node['kind'] not in roots | {'list_item'} or not parent or parent['kind'] not in allowed_parents:
        raise ValueError('Nur eigenständige Einheiten können strukturell geändert werden')
    members = semantic_group(node, by)
    affected = [n['id'] for n in members]
    if operation == 'remove_unit':
        if node['kind'] not in roots or parent['kind'] not in ('page', 'heading'):
            raise ValueError('Nur eigenständige Einheiten können strukturell geändert werden')
        if spec or len(members) != len(substructure(node, by)):
            raise ValueError('Abschnitt mit Untereinheiten kann nicht gesammelt entfernt werden')
        parent['children'].remove(target)
        graph['nodes'] = [n for n in graph['nodes'] if n['id'] not in affected]
        return graph, [], affected
    fields = {'role', 'level', 'target', 'text'}
    if set(spec) not in (fields, fields | {'parent'}):
        raise ValueError('Umklassifikation: unbekannte Felder')
    role, level, target_label = spec['role'], spec['level'], spec['target']
    if type(role) is not str or role not in ROLE_META:
        raise ValueError('Unbekannter Strukturtyp')
    family, default = ROLE_META[role]
    if family == 'list' and level is None:
        level = 1  # List items carry an optional level; default 1.
    numeric_level = type(level) is int and 1 <= level <= 6
    # Old body records carried a level even though it never changed the outline.
    if (default is not None and not numeric_level or default is None and level is not None
            and not (role == 'body' and numeric_level)):
        raise ValueError('Ebene nur für Gliederung und Verzeichniseinträge (1–6)')
    if role == 'body' and level is None:
        level = 1  # Retain historical storage contract for the existing role.
    if type(target_label) is not str or not re.fullmatch(r'[0-9ivxlcdmIVXLCDM]{0,12}', target_label) or (role != 'toc_entry' and target_label):
        raise ValueError('Ungültige gedruckte Zielseite')
    kind = 'heading' if family == 'outline' else 'paragraph'
    protected = node['kind'] in PROTECTED_KINDS
    if not protected and kind != 'heading' and len(members) != len(substructure(node, by)):
        raise ValueError('Abschnitt mit Untereinheiten muss eine Überschrift bleiben')
    text = spec['text']
    if type(text) is not str or (default is not None or role in LEGACY_ROLES) and ('\n' in text or '\r' in text):
        raise ValueError('Überschriften und Verzeichniseinträge müssen einzeilig sein')
    if protected:
        # List items, captions, tables and formulas stay owned by the parser: the role is
        # metadata, the text is corrected in a separate transaction. Only the core is
        # compared and the stored text stays the existing one.
        if text_core(text) != text_core(current_text[target]):
            raise ValueError('Rollenwechsel ändert keinen Text; Textkorrektur getrennt vornehmen')
        parsed = None
    else:
        parsed = parse_unit('#'*level+' '+text if kind == 'heading' else text)
        if parsed[0]['kind'] != kind or [n['kind'] for n in parsed[1:]] != [n['kind'] for n in members[1:]]:
            raise ValueError('Gliederung darf vorhandene eingebettete Formeln nicht hinzufügen oder entfernen')
    new_parent = _role_parent(spec['parent'], node, by) if 'parent' in spec else node.get('role_parent') or None
    same_text = (text_core(text) == text_core(current_text[target]) if parsed is None
                 else current_text[target] == parsed[0]['text'])
    if (same_text
            and (node['kind'], node.get('role'), node.get('level'), node.get('toc_target'), node.get('role_parent') or None)
            == (node['kind'] if protected else kind, role, level, target_label, new_parent)):
        raise ValueError('Keine Strukturänderung')
    node.update(role=role, level=level, toc_target=target_label,
                candidate_invalidated=True, visual_verified=False)
    if not protected:
        node['kind'] = kind
    if 'parent' in spec:
        if new_parent:
            node['role_parent'] = new_parent
        else:
            node.pop('role_parent', None)
    if parsed is not None:
        for old, new in zip(members, parsed, strict=True):
            old['text'] = new['text']
    return graph, affected, []


def parse_unit(text):
    if type(text) is not str or not text.strip() or len(text)>12000 or any(ord(c)<32 and c not in '\t\n\r' or 0xd800<=ord(c)<=0xdfff for c in text):
        raise ValueError('Ungültiger Einheitentext')
    parser = _Draft({}, text, lambda *a, **k: None)
    parser.parse()
    roots = [n for n in parser.nodes if n.get('parent_id') == parser.root]
    if len(roots) != 1 or len(parser.nodes) > 80:
        raise ValueError('Genau eine Inhaltseinheit eingeben')
    result = substructure(roots[0], parser.by_id)
    allowed = {'paragraph':{'inline_math'},'heading':{'inline_math'},'display_math':set(),
               'table':{'table_row','table_cell','inline_math'}}
    if roots[0]['kind'] not in allowed or any(n['kind'] not in allowed[roots[0]['kind']] for n in result[1:]):
        raise ValueError('Nicht unterstützte Binnenstruktur')
    return result


REGION_LIMIT = 20
# Higher score wins; short anchors stay valid but never outrank a full line match.
REGION_SCORES = dict(unique_multiline=5, unique_line=4, short_anchor=3, table_row=3,
                     block=2, anchor=2, raster=1)


def region_candidates(view, control, source=None):
    """Project existing geometry; never assign by proximity or approve a candidate."""
    size, sha = view.get('size_px'), view.get('image_sha256')
    if not view.get('reviewable') or not size or not sha or not control.get('render_bound'):
        return {}
    def boxes(rows, key):
        result = {}
        for row in rows:
            if (row.get('page_ref', {}).get('render_sha256') != sha
                    or row.get('coordinate_space') != 'render_px'):
                continue
            try:
                result[row[key]] = enclosing_box(row['bbox'], *size)
            except (TypeError, ValueError):
                pass
        return result
    def hull(boxes_):
        return enclosing_box([min(b[0] for b in boxes_), min(b[1] for b in boxes_),
                              max(b[2] for b in boxes_), max(b[3] for b in boxes_)], *size)
    scored = {}
    def offer(node_id, box, label, score):
        previous = scored.get(node_id)
        if previous is None or score > previous[0]:
            scored[node_id] = (score, box, label)
    geometry = boxes(control.get('geometry', []), 'block_id')
    tables = boxes(control.get('table_regions', []), 'id')
    related = {}
    for a in control.get('anchors', []):
        if a.get('status') == 'matched' and a.get('node_id') and a.get('block_id') in geometry:
            related.setdefault(a['node_id'], []).append(geometry[a['block_id']])
    for node_id, found in related.items():
        offer(node_id, hull(found), 'Textanker', REGION_SCORES['anchor'])
    for a in control.get('table_comparisons', []):
        bid = a.get('block_id')
        if a.get('node_id') and bid in geometry and a.get('pairing') in {'sole_candidates','unique_shared_cells'}:
            offer(a['node_id'], tables.get(bid, geometry[bid]), 'Tabellenraster', REGION_SCORES['raster'])
    # Table rows keep the cell text; their box comes from the row boundaries of the table
    # block they belong to. Single cells never become candidates.
    regions = {}
    for region in control.get('table_regions', []):
        if (region.get('page_ref', {}).get('render_sha256') == sha
                and region.get('coordinate_space') == 'render_px' and region.get('id') in geometry):
            regions[region['id']] = region
    matched_rows = {a['node_id']: regions[a['block_id']] for a in control.get('table_comparisons', [])
                    if a.get('node_id') and a.get('block_id') in regions
                    and a.get('pairing') in {'sole_candidates','unique_shared_cells'}}
    def row_box(region, row):
        bounds, columns = region.get('row_boundaries'), region.get('column_boundaries')
        if type(row) is not int or not bounds or not columns or len(bounds) < 2 or len(columns) < 2:
            return None
        if not 1 <= row <= len(bounds) - 1:
            return None
        try:
            return enclosing_box([min(columns), bounds[row - 1], max(columns), bounds[row]], *size)
        except (TypeError, ValueError):
            return None
    for n in control.get('nodes', []):
        if n.get('kind') == 'table_row':
            box = row_box(matched_rows.get(n.get('parent_id')) or {}, n.get('row'))
            if box:
                offer(n['id'], box, 'Tabellenzeile', REGION_SCORES['table_row'])
    # Match whole, consecutive source lines (native or TSV), never a fuzzy substring.
    def key(text):
        return ' '.join(text.strip().lstrip('#').replace('**','').split()).casefold()
    def block_key(text):
        return ' '.join(text.replace('$', ' ').split()).casefold()
    def hyphenated(text):
        # Join a line break inside a word ("Grup-" + "pentheorie").
        return re.sub(r'(?<=[^\s\-])-\s+', '', text)
    page = (source or {}).get('page', {})
    if page.get('render', {}).get('sha256') == sha:
        from collections import Counter, defaultdict
        lines, nodes, blocks = [], defaultdict(list), defaultdict(list)
        for block in source.get('blocks', []):
            if not isinstance(block, dict) or type(block.get('id')) is not str:
                continue
            bbox = geometry.get(block['id']) if 'glyph_mapping' not in block.get('warnings', []) else None
            text = block.get('text') if type(block.get('text')) is str else ''
            if block.get('kind') == 'text':
                lines.append((key(text), bbox))
            if bbox is not None:
                blocks[block_key(text)].append((block['id'], bbox))
        for node in control['nodes']:
            if node['kind'] in {'heading','paragraph','caption','list_item'}:
                nodes[key(node['text'])].append(node['id'])
        matches = defaultdict(list)
        for start in range(len(lines)):
            text, bs = '', []
            for line, box in lines[start:start+12]:
                if not line or box is None or (bs and box[1] < bs[-1][1]):
                    break
                text = f'{text} {line}'.strip()
                bs.append(box)
                for candidate in ((text, hyphenated(text)) if hyphenated(text) != text else (text,)):
                    if len(candidate) < 2 or candidate not in nodes:
                        continue
                    if len(bs) > 1 and len(candidate) < 6:
                        continue  # Short strings are only trusted as one exact line.
                    score = (REGION_SCORES['unique_multiline'] if len(bs) > 1 else
                             REGION_SCORES['unique_line'] if len(candidate) >= 6 else REGION_SCORES['short_anchor'])
                    matches[candidate].append((hull(bs), 'Eindeutige Originalzeile' if len(bs)==1
                                               else 'Eindeutige Originalzeilen', score))
        for text, ids in nodes.items():
            found = matches.get(text, [])
            if len(ids)==1 and len(found)==1:
                offer(ids[0], found[0][0], found[0][1], found[0][2])
        # Blocks whose text is not a paragraph line (formulas, tables) are matched as a whole.
        text_counts = Counter(block_key(n.get('text') or '') for n in control['nodes'])
        for node in control['nodes']:
            if node['kind'] not in ('display_math', 'table'):
                continue
            text = block_key(node.get('text') or '')
            found = blocks.get(text) if text else None
            if found and len(found) == 1 and text_counts[text] == 1:
                offer(node['id'], found[0][1], 'Originalblock', REGION_SCORES['block'])
    ordered = sorted(scored.items(), key=lambda item: (-item[1][0], item[1][1][1], item[1][1][0], item[0]))
    return {node_id: (box, label) for node_id, (_, box, label) in ordered[:REGION_LIMIT]}


# 'exercise' stays proposable because old journals and approvals carry it; the German
# cue now proposes the canonical 'task' role, whose family can carry a hierarchy.
ROLE_PREFIXES = {
    'definition': 'definition', 'theorem': 'theorem', 'satz': 'theorem',
    'lemma': 'lemma', 'corollary': 'corollary', 'korollar': 'corollary',
    'folgerung': 'corollary', 'proof': 'proof', 'beweis': 'proof',
    'example': 'example', 'beispiel': 'example', 'exercise': 'exercise',
    'aufgabe': 'task', 'remark': 'remark', 'bemerkung': 'remark',
    'rule': 'rule', 'regel': 'rule',
}

_ROMAN = {'i': 1, 'v': 5, 'x': 10, 'l': 50, 'c': 100, 'd': 500, 'm': 1000}
_PAGE_NUMBER = re.compile(r'^[-–—.·•]?\s*(?:(?:seite|page|p|s)\.?\s*:?\s*)?'
                          r'([0-9]{1,6}|[ivxlcdm]{1,10})(?:\s*[-–—.·•])?$', re.I)
_HEADER_CUE = re.compile(r'^(?:kapitel|chapter|abschnitt|section|teil|part|anhang|appendix)\b', re.I)
_FORMULA = re.compile(r'=|\d\s*[-+*/<>]\s*\d|\\(?:frac|sum|int|sqrt|text)')


def printed_number(text):
    """Integer a printed page label denotes (arabic or roman), else None."""
    text = str(text).strip().strip('.·•-–—').strip()
    if re.fullmatch(r'[0-9]{1,6}', text):
        return int(text)
    if re.fullmatch(r'[ivxlcdm]{1,10}', text, re.I):
        total = previous = 0
        for char in reversed(text.casefold()):
            value = _ROMAN[char]
            total = total - value if value < previous else total + value
            previous = max(previous, value)
        return total or None
    return None


MARGIN_TOP, MARGIN_BOTTOM = 0.12, 0.88
_NUMBERED_TITLE = re.compile(r'^\d+(?:\.\d+)*\s|\s\d+$')


def margin_zone(box, height, fallback=None):
    """Top/bottom band from geometry; reading order only without a usable box.

    A unit that has a box but sits inside the page body never gets a margin proposal,
    even if reading order puts it in the first or last three units.
    """
    try:
        if box and height:
            if box[1] / height <= MARGIN_TOP:
                return 'top'
            if box[3] / height >= MARGIN_BOTTOM:
                return 'bottom'
            return None
    except (TypeError, ValueError, ZeroDivisionError, IndexError):
        pass
    return fallback


def _margin_text_role(plain, zone):
    """Shape-based header/footer hint inside the margin zone; suggestion only."""
    if zone not in ('top', 'bottom') or not plain or len(plain) > 80:
        return None
    if plain[-1] in '.!?;:':
        return None
    if _FORMULA.search(plain):
        return None
    letters = [c for c in plain if c.isalpha()]
    if not letters:
        return None
    words = plain.split()
    if len(words) < 2 and len(plain) < 8:
        return None  # Single short tokens are usually labels, not running text.
    uppercase = sum(c.isupper() for c in letters) / len(letters) >= 0.6
    # Title case plus a chapter/section number is a running head even without capitals
    # ('2.2 Semantics 15', '16 2 Propositional Logic'). It never becomes a page number,
    # so the number inside a header is not mistaken for the printed page label.
    numbered = bool(_NUMBERED_TITLE.search(plain))
    if not (uppercase or _HEADER_CUE.match(plain) or numbered):
        return None
    return 'running_header' if zone == 'top' else 'running_footer'


def suggest_role(text, *, margin=False, pdf_label=None, zone=None):
    """Only explicit textual cues; never persist or reinterpret a reviewed role."""
    plain = text.strip().lstrip('# ').lstrip('*_').strip()
    if margin:
        found = _PAGE_NUMBER.match(plain)
        if found and pdf_label not in (None, ''):
            printed, label = printed_number(found[1]), printed_number(pdf_label)
            if (printed is not None and printed == label) or plain.casefold() == str(pdf_label).strip().casefold():
                return 'page_number'
        running = _margin_text_role(plain, zone)
        if running:
            return running
    cue = re.match(r'([^\W\d_]+)(?:\s*[:.]|(?:\*\*|__)\s|\s+[0-9]+(?:[.][0-9]+)*\b)', plain, re.I)
    return ROLE_PREFIXES.get(cue[1].casefold()) if cue else None


def present(view, snap, control, pages, source=None, metrics=None):
    """Flatten projected reading order, with explicit and advisory outline labels."""
    from .source_candidates import CandidatePage
    by = {n['id']: n for n in control['nodes']}
    texts = {n['id']: n['text'] for n in view['nodes']}
    groups = {g['id']: g for g in view['groups']}
    root = next(n for n in by.values() if n['kind'] == 'page')
    candidates = region_candidates(view, control, source)
    source_candidates = CandidatePage(view, control, source)
    # Corrections can supersede anchor evidence without altering the original control.
    original = {n['id']: n['original'] for n in snap['nodes']}
    from .derivation import fraction, risk
    derivation_context = risk(snap['draft'])
    units = []
    toc = False
    outline = []
    blocked = {w['id'] for w in view['warnings']}
    ordered = [n for n in substructure(root, by) if n is not root and n['id'] in groups]
    top = {n['id'] for n in ordered[:3]}
    bottom = {n['id'] for n in ordered[-3:]}
    height = (view.get('size_px') or [None, None])[1]
    pdf_label = (source or {}).get('page', {}).get('pdf_label')
    for node in ordered:
        g = groups.get(node['id'])
        if not g or node is root or (node['kind']=='list' and not texts[node['id']].strip()):
            continue
        text = texts[node['id']]
        eligible = not node.get('candidate_invalidated') and text == original[node['id']]
        suggestion, basis = candidates.get(node['id'], (None, None)) if eligible else (None, None)
        advisory = source_candidates.candidates(node['id'])
        task_context = source_candidates.task_context(node['id'])
        proposed = None
        if re.fullmatch(r'(?:table of )?contents|inhaltsverzeichnis', text.strip('# *').strip(), re.I):
            toc = True
            proposed = 'contents'
        elif toc and re.match(r'^\**\s*(?:chapter|kapitel)\s+\d', text, re.I):
            proposed = 'chapter'
        elif toc and re.search(r'(?:\.\s*){3,}\s*\d+\s*$', text, re.M):
            proposed = 'toc_entry'
        role, depth = node.get('role'), node.get('level')
        # Band from geometry; reading order is only a fallback for units without a box.
        zone = margin_zone((candidates.get(node['id']) or (None,))[0], height,
                           'top' if node['id'] in top else 'bottom' if node['id'] in bottom else None)
        if not role and not proposed and node['kind'] in ('paragraph', 'heading', 'list_item'):
            proposed = suggest_role(text, margin=zone is not None, pdf_label=pdf_label, zone=zone)
        if node['kind']=='heading' and type(depth) is int:
            while outline and outline[-1][0] >= depth: outline.pop()
        family = ROLE_META.get(role, (None, None))[0]
        section = outline[-1][1] if outline and family != 'margin' else None
        if node['kind']=='heading' and type(depth) is int: outline.append((depth,text.lstrip('# ')))
        units.append(dict(g, text=text, role=role, level=depth, section=section, role_family=family,
                          toc_target=node.get('toc_target'), proposed=proposed, suggestion=suggestion, suggestion_basis=basis, derivation_risk=derivation_context and fraction(text),
                          parent_id=node.get('parent_id'), parent=node.get('role_parent'), source_candidates=advisory,
                          source_candidates_open=source_candidates.open_reason(node['id']),
                          proposed_parent=task_context['parent'] if task_context else None, parent_context=task_context,
                          proposed_parent_confirmed=None if not task_context else False,
                          member_texts=[texts[k] for k in g['members']],
                          actionable=g['state'] in ('pending','confirmed','revoked') and g['renderable'] and not g['conflict'] and g['id'] not in blocked and g['kind'] not in ('list','table_row','table_cell','inline_math')))
    return dict(page=view['page'], revision=view['revision'], image_sha256=view['image_sha256'],
                size_px=view['size_px'], reviewable=view['reviewable'], units=units,pages=pages,
                root=root['id'], root_review=groups[root['id']], raw_draft=snap['draft'],
                page_class=(metrics or {}).get('page_class') or 'unbekannt',
                hint_count=len(snap['hints']), hint_types=sorted({h['type'] for h in snap['hints'] if 'type' in h}),
                warnings=view['warnings'], role_groups=[dict(label=label,roles=[
                    dict(id=ident,label=name,family=family,default_level=default)
                    for ident,name,family,default in roles]) for label,roles in ROLE_GROUPS])
