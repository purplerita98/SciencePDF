"""Deterministic graph operations shared by review writes and replay."""
import copy
import re
import xml.etree.ElementTree as ET

from .control import _Draft
from .review_gate import expected_transitions, transition_of

ENGINE = 'review-structure-1'
INSERT = 'insert_table_row'
INSERT_FIELDS = {'position', 'cells', 'row_id', 'cell_ids'}
CORRECTION_ENGINE = 'review-page-corrections-1'
CORRECT_UNITS = 'correct_units'
CORRECTION_FIELDS = {'engine', 'action', 'operation', 'page', 'previous_revision', 'review_sha256',
                     'control_sha256', 'draft_sha256', 'image_sha256', 'actor', 'human_confirmed', 'at', 'items'}
# Additive Journal-Felder: neue Ereignisse nennen den Uebergang und die Ursache,
# aeltere Ereignisse ohne diese Felder bleiben unveraendert lesbar.
CORRECTION_OPTIONAL = {'transition', 'cause', 'schema', 'previous_state', 'state_after',
                       'transitions', 'state_scope'}
# Zustandsfelder eines Korrektur-Items (Runde 4): jede Gruppe bekommt ihre eigene
# Zustandsstufe; der Altbestand hat sie nicht und bleibt lesbar.
ITEM_STATE_FIELDS = {'previous_state', 'state_after', 'transitions'}


def substructure(node, lookup):
    seen = set()
    # Kinderindex einmal je Aufruf: die frueher je Knoten ueber die ganze
    # lookup-Abbildung gescannte Elterpruefung war O(N^2) je Einheit.
    children_of = {}
    for v in lookup.values():
        children_of.setdefault(v.get('parent_id'), []).append(v['id'])
    def walk(n):
        if n['id'] in seen:
            raise ValueError('cycle or duplicate child')
        seen.add(n['id'])
        out = [n]
        declared = n.get('children', [])
        incoming = children_of.get(n['id'], [])
        if (type(declared) is not list or any(type(k) is not str for k in declared)
                or len(declared) != len(set(declared)) or set(declared) != set(incoming)):
            raise ValueError('ambiguous child ownership')
        for key in declared:
            c = lookup.get(key)
            if c is None or c.get('parent_id') != n['id']:
                raise ValueError('nonreciprocal relationship')
            out += walk(c)
        return out
    return walk(node)


def parse_group(root, text, lookup):
    parser = _Draft({}, text, lambda *a, **k: None)
    parser.parse()
    candidates = [n for n in parser.nodes if n.get('parent_id') == parser.root]
    if root['kind'] == 'list_item' and len(candidates) == 1 and candidates[0]['kind'] == 'list':
        candidates = [parser.by_id[k] for k in candidates[0]['children']]
    if len(candidates) != 1 or candidates[0]['kind'] != root['kind']:
        raise ValueError('correction changes group root')
    old = substructure(root, lookup)
    new = substructure(candidates[0], parser.by_id)
    def signature(nodes):
        index = {n['id']: i for i, n in enumerate(nodes)}
        return [(n['kind'], index.get(n.get('parent_id')), n.get('row'), n.get('column')) for n in nodes]
    if signature(old) != signature(new):
        raise ValueError('correction changes topology; structural editing not supported')
    return {a['id']: b['text'] for a, b in zip(old, new, strict=True)}


def correct_inline_member(root, by, before, target, text):
    """Find a unique exact splice proven by a full parse in the owner's context."""
    if (type(target) is not str or target == root['id'] or target not in before
            or by[target]['kind'] != 'inline_math' or by[target].get('children')
            or by[target].get('parent_id') != root['id']):
        raise ValueError('Target is not an inline formula of this unit')
    old = before[target]
    probe = _Draft({}, text, lambda *args, **kwargs: None)
    probe.parse()
    if (len(probe.nodes) != 3 or probe.nodes[1]['kind'] != 'paragraph'
            or probe.nodes[1]['text'] != text or probe.nodes[2]['kind'] != 'inline_math'
            or probe.nodes[2]['text'] != text or probe.nodes[2]['incomplete'] or old == text):
        raise ValueError('Replacement must be one changed, complete inline formula with delimiters')
    owner = before[root['id']]
    if parse_group(root, owner, by) != before or not old or len(owner) + len(text) > 200000:
        raise ValueError('Incoherent or oversized owner; exact formula edit not possible')
    wanted = dict(before)
    wanted[target] = text
    # Do not guess from textual equality: repeated formulas, code spans and escaped
    # markup may contain the very same bytes. Check which actual member would change.
    pos, tries, result = 0, 0, None
    while (start := owner.find(old, pos)) >= 0:
        pos = start + 1
        tries += 1
        if tries > 64:
            raise ValueError('Too many possible formula positions for an exact correction')
        candidate = owner[:start] + text + owner[start + len(old):]
        expected = dict(wanted)
        expected[root['id']] = candidate
        try:
            changes = parse_group(root, candidate, by)
        except ValueError:
            continue
        # Intermediate owners (e.g. an HTML cell) would also need their exact
        # splice proven. Do not silently modify them or unrelated siblings.
        if changes == expected:
            if result is not None:
                raise ValueError('Formula position is ambiguous')
            result = changes
    if result is None:
        raise ValueError('No exact formula splice; other members or topology would change')
    return result


def apply_corrections(projection, index, event):
    """Plan every item against the same prefix; mutate replay state only on success."""
    from .page_review import semantic_group

    items = event.get('items')
    if (not CORRECTION_FIELDS <= set(event) <= CORRECTION_FIELDS | CORRECTION_OPTIONAL
            or event.get('transition') not in (None, 'corrected')
            or type(event.get('cause')) not in (dict, type(None))
            or event['engine'] != CORRECTION_ENGINE
            or event['action'] != 'engine' or event['operation'] != CORRECT_UNITS
            or not projection.strict_binding(event, index)
            or type(items) is not list or not 1 <= len(items) <= 6):
        raise ValueError('Invalid or stale correction transaction')
    by = projection.lookup
    seen, planned = set(), []
    fields = {'group_id', 'displayed', 'text'}
    for item in items:
        if (type(item) is not dict or set(item) - ITEM_STATE_FIELDS not in (fields, fields | {'member_id'})
                or type(item['group_id']) is not str or type(item['text']) is not str
                or not item['text'].strip() or len(item['text']) > 100000):
            raise ValueError('Invalid correction item')
        ident = item['group_id']
        root = by.get(ident)
        if not root or root['kind'] in ('page', 'list', 'inline_math', 'table_row', 'table_cell'):
            raise ValueError('Correction requires an independent review unit')
        members = semantic_group(root, by)
        ids = [n['id'] for n in members]
        if item['displayed'] != ids or seen.intersection(ids):
            raise ValueError('Correction members are overlapping or no longer match')
        seen.update(ids)
        before = {n['id']: (projection.decision(n) or n)['text'] for n in members}
        changes = (correct_inline_member(root, by, before, item['member_id'], item['text'])
                   if 'member_id' in item else parse_group(root, item['text'], by))
        if before == changes:
            raise ValueError('No change in correction item')
        # Journal-Ehrlichkeit: nur Mitglieder, an denen etwas geschieht, erhalten
        # einen Entscheidungseintrag. Ein unveraendertes Mitglied wird nicht als
        # menschlicher Widerruf behauptet; faellt seine Freigabe, benennt der
        # Eintrag den Grund und traegt human_confirmed=False.
        approved = {k: (projection.decision(by[k]) or {}).get('action') == 'approve' for k in ids}
        rewritten = [k for k in ids if changes[k] != before[k]]
        decisions = []
        for k in ids:
            decision = dict(node_id=k, text=changes[k], previous_text=before[k],
                            node_sha256=projection.node_sha(by[k]),
                            draft_sha256=event['draft_sha256'], image_sha256=event['image_sha256'],
                            actor=event['actor'], at=event['at'], group_id=ident, human_confirmed=True)
            if k in rewritten:
                decision.update(action='correct')
                if approved[k]:
                    decision.update(approval_effect='stale', approval_cause=dict(
                        kind='text_correction', group_id=ident,
                        reason='Freigabe entfaellt: der Text dieses Mitglieds wurde korrigiert'))
            elif approved[k]:
                decision.update(action='revoke', text=before[k], human_confirmed=False,
                                approval_effect='revoked', approval_cause=dict(
                                    kind='bound_member_correction', group_id=ident, corrected=rewritten,
                                    reason='Freigabe entfaellt: gebundenes Mitglied der Einheit wurde korrigiert'))
            else:
                continue
            decisions.append(decision)
        # Internal view history only. The durable record is the single outer event.
        # Zustandsautoritaet: der Zielzustand kommt aus der Uebergangstabelle
        # (`confirmed`: menschlich korrigiert/bestaetigt, Freigabe gefallen).
        # Ein Item traegt seine Stufe selbst; Altbestand ohne diese Felder wird
        # nicht umgeschrieben und nicht als Journalstufe behauptet.
        journaled = ITEM_STATE_FIELDS <= set(item)
        if not journaled and event.get('schema'):
            raise ValueError('Correction item lacks its state chain')
        if journaled:
            previous = item['previous_state']
            chain = expected_transitions('correct_units', previous)
            if chain is None or item['transitions'] != chain or item['state_after'] != chain[-1]:
                raise ValueError('Correction item has an inconsistent state chain')
            after = chain[-1]
        else:
            previous = projection.states.get(ident) or 'pending'
            after = transition_of('correct_units')
        planned.append((ident, dict(operation='correct', displayed=ids, decisions=decisions,
                                    previous_state=previous, state_after=after,
                                    transitions=([after] if journaled else []),
                                    schema=event.get('schema')), journaled))
    for ident, record, journaled in planned:
        if journaled:
            # Vor dem Anhaengen pruefen: das laufende Ereignis gehoert noch nicht
            # zum Vorzustand der Gruppe.
            projection._advance(ident, record['previous_state'], record['state_after'],
                                'Korrektur %d' % (index + 1),
                                expected=expected_transitions('correct_units', record['previous_state']),
                                index=index)
        else:
            # Altbestand: keine erfundene Zustandsstufe, die Anzeige leitet ab.
            projection.reset_state(ident)
        projection.group_events.setdefault(ident, []).append((index, record))
        projection.latest.update((d['node_id'], d) for d in record['decisions'])


def insert_row(control,event):
    if type(control) is not dict or type(control.get('nodes')) is not list or type(event) is not dict or set(event)!={'group_id','position','cells','row_id','cell_ids'}:
        raise ValueError('invalid structure operation')
    result=copy.deepcopy(control); raw=result['nodes'];by={n['id']:n for n in raw if type(n) is dict and type(n.get('id')) is str}
    if len(by)!=len(raw):raise ValueError('duplicate or invalid node identifier')
    group_id = event['group_id']
    if type(group_id) is not str:
        raise ValueError('invalid table identifier')
    root=by.get(group_id);pos=event['position'];cells=event['cells'];row_id=event['row_id'];ids=event['cell_ids']
    if not root or root.get('kind')!='table' or type(pos) is not int or type(cells) is not list or type(ids) is not list:
        raise ValueError('invalid table insertion')
    newids=[row_id,*ids]
    if any(type(x) is not str or not re.fullmatch(r's[0-9a-f]{32}',x) for x in newids) or len(set(newids))!=len(newids) or any(x in by for x in newids):raise ValueError('invalid or duplicate identifiers')
    rows=root.get('children')
    substructure(root, by)  # validate reciprocal ownership before projection
    parent = by.get(root.get('parent_id'))
    if parent is None or parent['kind'] not in ('page', 'heading') or parent.get('children', []).count(group_id) != 1:
        raise ValueError('invalid table ownership')
    if type(rows) is not list or not rows or not 0<=pos<=len(rows) or len(set(rows))!=len(rows):raise ValueError('invalid row position or topology')
    oldrows=[by.get(i) for i in rows]
    if any(not r or r.get('kind')!='table_row' or r.get('parent_id')!=root['id'] or type(r.get('children')) is not list for r in oldrows):raise ValueError('invalid row topology')
    width=len(oldrows[0]['children'])
    if not 1<=width<=100 or len(cells)!=width or len(ids)!=width or any(len(r['children'])!=width for r in oldrows):raise ValueError('invalid dimensions')
    for r in oldrows:
        if any(i not in by or by[i].get('kind')!='table_cell' or by[i].get('parent_id')!=r['id'] for i in r['children']):raise ValueError('invalid cell topology')
    if any(type(t) is not str or len(t)>2000 or t != t.strip()
           or any(c in '$\\<>' or ord(c)<32 or 0xD800<=ord(c)<=0xDFFF or ord(c) in (0xFFFE,0xFFFF) for c in t)
           for t in cells):
        raise ValueError('unsupported cell content')
    before_shape = {'rows': len(rows), 'row_widths': [width] * len(rows), 'columns': width}
    if root.get('shape_comparable') is not True or root.get('shape') != before_shape:
        raise ValueError('table is not a comparable rectangular grid')
    if any(type(r.get('row')) is not int or r['row'] != i or
           any(type(by[k].get('column')) is not int or by[k]['column'] != j
               for j, k in enumerate(r['children'], 1)) for i, r in enumerate(oldrows, 1)):
        raise ValueError('invalid row or column index')
    try:
        table=ET.fromstring(root['text'])
    except (KeyError, ET.ParseError, UnicodeError) as e:
        raise ValueError('unsupported table text') from e
    if table.tag!='table' or table.attrib or (table.text or '').strip():
        raise ValueError('unsupported table shape')
    # Browser-originated review corrections may wrap rows in a plain tbody.
    if len(table) == 1 and table[0].tag == 'tbody':
        body = table[0]
        if body.attrib or (body.text or '').strip() or (body.tail or '').strip():
            raise ValueError('unsupported table body')
        table[:] = list(body)
    if any(r.tag!='tr' or r.attrib or (r.text or '').strip() or (r.tail or '').strip() for r in table) or len(table)!=len(rows):
        raise ValueError('unsupported table shape')
    if any(len(r)!=width or any(c.tag not in ('td','th') or c.attrib or len(c) or (c.tail or '').strip() for c in r) for r in table):
        raise ValueError('unsupported cell structure')
    xmlrow=ET.Element('tr')
    for t in cells:ET.SubElement(xmlrow,'td').text=t
    table.insert(pos,xmlrow);root['text']=ET.tostring(table,encoding='unicode',short_empty_elements=False)
    root['children'].insert(pos,row_id)
    row={'id':row_id,'kind':'table_row','parent_id':root['id'],'children':ids.copy(),'text':'','bbox':None,'page_ref':copy.deepcopy(root['page_ref']),'line_range':None,'visual_verified':False,'row':pos+1}
    generated=[row]
    for i,(ident,text) in enumerate(zip(ids,cells,strict=True)):
        generated.append({'id':ident,'kind':'table_cell','parent_id':row_id,'children':[],'text':text,'bbox':None,'page_ref':copy.deepcopy(root['page_ref']),'line_range':None,'visual_verified':False,'column':i+1,'header':False})
    raw.extend(generated)
    for index,rid in enumerate(root['children'],1):
        if rid!=row_id:by[rid]['row']=index
    root['shape'] = {'rows': len(rows), 'row_widths': [width] * len(rows), 'columns': width}
    return result
