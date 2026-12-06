"""H3.2 / B1 - Backend-Semantik: Rollenkatalog, Hierarchie, Vorschlagsheuristik, Regionen.

Nur Lesezugriff auf vorhandene Runs (immer als Kopie in ein temporaeres Verzeichnis);
keine Freigaben, kein Netz, kein Playwright.
"""
import shutil
import tempfile
import unittest
from pathlib import Path

from sciencepdf.pipeline.v4 import page_review, web
from sciencepdf.pipeline.v4.page_review import (LEGACY_ROLES, ROLE_GROUPS, ROLE_META, edit_unit,
                                       margin_zone, region_candidates, suggest_role)
from sciencepdf.pipeline.v4.review_engine import ReviewEngine

ROOT = Path(__file__).resolve().parents[1]
SINGLE = ROOT / 'ui-work/quality-q2f/review-runs/6bd42156694d431c9f6f72567b5bac55'
LEGACY = ROOT / 'ui-work/quality-q2f/review-runs/43da163a76cf4ac19ec8cb724a701415'

KNOWN_EVENT_FIELDS = {'engine', 'action', 'operation', 'page', 'group_id', 'previous_revision',
                      'review_sha256', 'control_sha256', 'draft_sha256', 'image_sha256',
                      'actor', 'human_confirmed', 'at', 'unit',
                      # Runde 4: Pflichtfelder der Zustandsstufe. Ein neues Ereignis
                      # nennt Schema, Ursache und den vollstaendigen Uebergang; die
                      # Menge bleibt exakt, damit kein Feld unbemerkt dazukommt.
                      'schema', 'cause', 'transitions', 'previous_state', 'state_after'}


def node(ident, kind, text, parent='d0001', children=(), **extra):
    return dict(id=ident, kind=kind, text=text, parent_id=parent, children=list(children),
                bbox=None, **extra)


def control(*nodes):
    return dict(schema='control-baseline-1', render_bound=False, geometry=[], anchors=[],
                table_regions=[], table_comparisons=[], nodes=list(nodes))


def classify(ident, text, role='body', level=None, target='', **extra):
    spec = dict(role=role, level=level, target=target, text=text, **extra)
    return dict(operation='classify_unit', group_id=ident, unit=spec)


class TempRun(unittest.TestCase):
    """Copy one page of a real run into a scratch directory (never write the original)."""

    def run_copy(self, source, page):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        run = Path(tmp.name) / 'run'
        run.mkdir()
        shutil.copy2(source / 'document.json', run)
        shutil.copytree(source / page, run / page)
        journal = source / 'review' / page
        if journal.is_dir():
            shutil.copytree(journal, run / 'review' / page)
        return run

    def view(self, run, page):
        engine = ReviewEngine(run)
        view, snap, control_graph = engine.knowledge_snapshot(page)
        source = web._object(web._read(engine.path, page, 'source', 'page.json'))
        return engine, view, snap, control_graph, page_review.present(view, snap, control_graph,
                                                                    engine.pages(), source)

    def classify_http(self, engine, view, ident, role, level, parent=None, text=None):
        group = next(g for g in view['groups'] if g['id'] == ident)
        current = next(n for n in view['nodes'] if n['id'] == ident)['text']
        data = dict(group_id=ident, revision=view['revision'], snapshot=group['snapshot'],
                    receipt=group['receipt'], displayed=group['members'], action='classify_unit',
                    actor='Isolierter Semantiktest', human_confirmed=True, role=role,
                    level=level, target='', text=current if text is None else text)
        if parent is not None:
            data['parent'] = parent
        return engine.act(view['page'], data)


class Catalogue(unittest.TestCase):
    def test_task_and_list_roles_exist_with_families(self):
        families = {label: {ident: (family, default) for ident, _, family, default in roles}
                    for label, roles in ROLE_GROUPS}
        self.assertEqual(families['Aufgaben'],
                         {'task_heading': ('outline', 2), 'task': ('task', 3), 'subtask': ('task', 4)})
        self.assertEqual(families['Listen'], {'list_item': ('list', 1)})
        self.assertEqual(ROLE_META['task'], ('task', 3))
        self.assertEqual(ROLE_META['subtask'], ('task', 4))
        self.assertEqual(ROLE_META['task_heading'], ('outline', 2))
        self.assertEqual(ROLE_META['list_item'], ('list', 1))

    def test_existing_roles_and_legacy_set_unchanged(self):
        self.assertEqual(LEGACY_ROLES, {'heading', 'chapter', 'section', 'contents', 'toc_entry', 'body'})
        for ident, family in [('heading', 'outline'), ('chapter', 'outline'), ('section', 'outline'),
                              ('subsection', 'outline'), ('contents', 'outline'), ('toc_entry', 'entry'),
                              ('running_header', 'margin'), ('running_footer', 'margin'),
                              ('page_number', 'margin'), ('body', 'text'), ('definition', 'text'),
                              ('rule', 'text'), ('theorem', 'text'), ('lemma', 'text'),
                              ('corollary', 'text'), ('proof', 'text'), ('example', 'text'),
                              ('exercise', 'text'), ('remark', 'text')]:
            self.assertEqual(ROLE_META[ident][0], family, ident)


class Classification(unittest.TestCase):
    def setUp(self):
        self.graph = control(node('d0001', 'page', '', parent=None),
                             node('d0002', 'list', '- eins\n- zwei', children=['d0003']),
                             node('d0003', 'list_item', 'eins', parent='d0002', children=['d0004']),
                             node('d0004', 'inline_math', '$x$', parent='d0003'),
                             node('d0005', 'caption', 'Abbildung 1', children=['d0006']),
                             node('d0006', 'inline_math', '$y$', parent='d0005'),
                             node('d0007', 'table', 'a\tb', children=[]),
                             node('d0008', 'display_math', '$$\nx=1\n$$'),
                             node('d0009', 'paragraph', 'Ein Absatz.'))
        self.texts = {n['id']: n['text'] for n in self.graph['nodes']}

    def test_list_item_can_be_classified_without_changing_kind(self):
        graph, changed, removed = edit_unit(self.graph, classify('d0003', 'eins', role='remark'),
                                            {'d0001'}, self.texts)
        unit = next(n for n in graph['nodes'] if n['id'] == 'd0003')
        self.assertEqual((unit['kind'], unit['role'], unit['level']), ('list_item', 'remark', None))
        self.assertEqual(changed, ['d0003', 'd0004'])
        self.assertEqual(removed, [])

    def test_caption_table_and_display_math_keep_kind(self):
        for ident, text, role in [('d0005', 'Abbildung 1', 'body'), ('d0007', 'a\tb', 'example'),
                                  ('d0008', '$$\nx=1\n$$', 'lemma')]:
            with self.subTest(ident=ident):
                kind = next(n['kind'] for n in self.graph['nodes'] if n['id'] == ident)
                graph, _, _ = edit_unit(self.graph, classify(ident, text, role=role), {'d0001'}, self.texts)
                unit = next(n for n in graph['nodes'] if n['id'] == ident)
                self.assertEqual((unit['kind'], unit['role'], unit['text']), (kind, role, text))

    def test_protected_kinds_reject_text_changes(self):
        with self.assertRaisesRegex(ValueError, 'Text'):
            edit_unit(self.graph, classify('d0005', 'Andere Bildunterschrift', role='body'),
                      {'d0001'}, self.texts)

    def test_container_and_owned_kinds_stay_blocked(self):
        for ident in ('d0002', 'd0004', 'd0006'):
            with self.subTest(ident=ident):
                with self.assertRaises(ValueError):
                    edit_unit(self.graph, classify(ident, 'egal', role='body'), {'d0001'}, self.texts)

    def test_heading_conversion_keeps_existing_semantics(self):
        graph, _, _ = edit_unit(self.graph, classify('d0009', 'Ein Absatz.', role='section', level=2),
                                {'d0001'}, self.texts)
        unit = next(n for n in graph['nodes'] if n['id'] == 'd0009')
        self.assertEqual((unit['kind'], unit['role'], unit['level']), ('heading', 'section', 2))

    def test_task_level_is_required_list_level_defaults(self):
        graph, _, _ = edit_unit(self.graph, classify('d0003', 'eins', role='task', level=3),
                                {'d0001'}, self.texts)
        self.assertEqual(next(n for n in graph['nodes'] if n['id'] == 'd0003')['level'], 3)
        with self.assertRaises(ValueError):
            edit_unit(self.graph, classify('d0009', 'Ein Absatz.', role='subtask', level=None),
                      {'d0001'}, self.texts)
        graph, _, _ = edit_unit(self.graph, classify('d0009', 'Ein Absatz.', role='list_item'),
                                {'d0001'}, self.texts)
        self.assertEqual(next(n for n in graph['nodes'] if n['id'] == 'd0009')['level'], 1)

    def test_nothing_is_approved_by_classification(self):
        graph, _, _ = edit_unit(self.graph, classify('d0009', 'Ein Absatz.', role='theorem'),
                                {'d0001'}, self.texts)
        unit = next(n for n in graph['nodes'] if n['id'] == 'd0009')
        self.assertFalse(unit.get('visual_verified'))
        self.assertTrue(unit.get('candidate_invalidated'))


class Hierarchy(TempRun):
    def setUp(self):
        self.graph = control(node('d0001', 'page', '', parent=None),
                             node('d0002', 'heading', 'Kapitel', role='section', level=2),
                             node('d0003', 'heading', 'Abschnitt', role='subsection', level=3),
                             node('d0004', 'paragraph', 'Text.'),
                             node('d0005', 'paragraph', 'Text zwei.'),
                             node('d0006', 'list_item', 'Punkt', parent='d0007'),
                             node('d0007', 'list', '- Punkt'))
        self.texts = {n['id']: n['text'] for n in self.graph['nodes']}

    def test_parent_is_stored_and_removed(self):
        graph, _, _ = edit_unit(self.graph, classify('d0004', 'Text.', role='task', level=3,
                                                     parent='d0003'), {'d0001'}, self.texts)
        self.assertEqual(next(n for n in graph['nodes'] if n['id'] == 'd0004')['role_parent'], 'd0003')
        graph, _, _ = edit_unit(graph, classify('d0004', 'Text.', role='task', level=3, parent=None),
                                {'d0001'}, self.texts)
        self.assertNotIn('role_parent', next(n for n in graph['nodes'] if n['id'] == 'd0004'))
        graph, _, _ = edit_unit(graph, classify('d0004', 'Text.', role='task', level=3,
                                                parent='d0003'), {'d0001'}, self.texts)
        graph, _, _ = edit_unit(graph, classify('d0004', 'Text.', role='task', level=3, parent=''),
                                {'d0001'}, self.texts)
        self.assertIsNone(next(n for n in graph['nodes'] if n['id'] == 'd0004').get('role_parent'))

    def test_absent_parent_keeps_existing_assignment(self):
        graph, _, _ = edit_unit(self.graph, classify('d0004', 'Text.', role='task', level=3,
                                                     parent='d0002'), {'d0001'}, self.texts)
        spec = classify('d0004', 'Text.', role='remark')
        spec['unit'].pop('parent', None)
        graph, _, _ = edit_unit(graph, spec, {'d0001'}, self.texts)
        unit = next(n for n in graph['nodes'] if n['id'] == 'd0004')
        self.assertEqual((unit['role'], unit['role_parent']), ('remark', 'd0002'))

    def test_self_reference_cycle_and_foreign_ids_are_rejected(self):
        for parent, message in [('d0004', 'Eine Einheit kann nicht ihr eigenes Elternteil sein'),
                                ('d0009', 'Übergeordnete Einheit unbekannt: Ziel existiert nicht auf dieser Seite'),
                                ('p000099/d0003', 'Übergeordnete Einheit ungültig: keine Einheiten-Id'),
                                ('*', 'Übergeordnete Einheit ungültig: keine Einheiten-Id'),
                                ('d0005', 'Übergeordnete Einheit braucht eine Rolle aus Gliederung, Aufgabe oder Liste')]:
            with self.subTest(parent=parent):
                with self.assertRaises(ValueError) as caught:
                    edit_unit(self.graph, classify('d0004', 'Text.', role='task', level=3, parent=parent),
                              {'d0001'}, self.texts)
                self.assertEqual(str(caught.exception), message)

    def test_indirect_cycle_is_rejected(self):
        graph, _, _ = edit_unit(self.graph, classify('d0004', 'Text.', role='task', level=3,
                                                     parent='d0003'), {'d0001'}, self.texts)
        graph, _, _ = edit_unit(graph, classify('d0005', 'Text zwei.', role='subtask', level=4,
                                                parent='d0004'), {'d0001'}, self.texts)
        with self.assertRaisesRegex(ValueError, 'Zyklisch'):
            edit_unit(graph, classify('d0003', 'Abschnitt', role='subsection', level=3, parent='d0005'),
                      {'d0001'}, self.texts)

    def test_hierarchy_round_trip_in_real_journal(self):
        run = self.run_copy(SINGLE, 'p000002')
        engine, view, snap, graph, first = self.view(run, 'p000002')
        before = web._events(run, 'p000002')
        heading = next(u for u in first['units'] if u['kind'] == 'heading' and not u['role'])
        item = next(u for u in first['units'] if u['kind'] == 'list_item' and not u['role'])
        self.classify_http(engine, view, heading['id'], 'section', 2)
        engine, view, snap, graph, second = self.view(run, 'p000002')
        self.classify_http(engine, view, item['id'], 'remark', None, parent=heading['id'])
        engine, view, snap, graph, third = self.view(run, 'p000002')
        unit = next(u for u in third['units'] if u['id'] == item['id'])
        self.assertEqual((unit['kind'], unit['role'], unit['parent']), ('list_item', 'remark', heading['id']))
        self.assertIsNone(next(u for u in third['units'] if u['id'] == heading['id'])['parent'])
        self.assertEqual(len(web._events(run, 'p000002')), len(before) + 2)
        events = web._events(run, 'p000002')
        self.assertEqual(set(events[-1]), KNOWN_EVENT_FIELDS)
        self.assertEqual(events[-1]['unit']['parent'], heading['id'])
        self.assertEqual(events[-1]['engine'], 'review-page-structure-1')
        # The structural graph keeps its kind/parent edges; only metadata is added.
        node = next(n for n in graph['nodes'] if n['id'] == item['id'])
        self.assertEqual((node['kind'], node['parent_id']), ('list_item', item['parent_id']))
        self.assertEqual(node['role'], 'remark')

    def test_rejected_parent_writes_nothing_and_reports_422(self):
        run = self.run_copy(SINGLE, 'p000002')
        engine, view, snap, graph, page = self.view(run, 'p000002')
        before = len(web._events(run, 'p000002'))
        target = next(u for u in page['units'] if u['kind'] == 'list_item' and not u['role'])
        with self.assertRaises(web._Problem) as caught:
            self.classify_http(engine, view, target['id'], 'remark', None, parent=target['id'])
        self.assertEqual(caught.exception.status, 422)
        self.assertEqual(len(web._events(run, 'p000002')), before)
        engine, view, snap, graph, after = self.view(run, 'p000002')
        self.assertIsNone(next(u for u in after['units'] if u['id'] == target['id'])['role'])

    def test_legacy_journal_without_parent_loads(self):
        run = self.run_copy(LEGACY, 'p000041')
        events = web._events(run, 'p000041')
        self.assertTrue(any(e.get('operation') == 'classify_unit' for e in events))
        self.assertTrue(all('parent' not in e['unit'] for e in events if e.get('operation') == 'classify_unit'))
        engine, view, snap, graph, page = self.view(run, 'p000041')
        self.assertTrue(all('parent' not in n for n in graph['nodes']))
        self.assertEqual({u['parent'] for u in page['units']}, {None})
        self.assertTrue(any(u['role'] for u in page['units']))


class Heuristics(TempRun):
    def test_page_number_variants(self):
        for text, label in [('xii', 'xii'), ('xii', '12'), ('- 12 -', '12'), ('12', '12'),
                            ('S. 12', '12'), ('Seite 12', '12'), ('p. 7', '7'),
                            ('. 12 .', '12'), ('IV', 'iv')]:
            with self.subTest(text=text, label=label):
                self.assertEqual(suggest_role(text, margin=True, pdf_label=label), 'page_number')
        self.assertIsNone(suggest_role('12', margin=False, pdf_label='12'))
        self.assertIsNone(suggest_role('- 12 -', margin=True, pdf_label='13'))
        self.assertIsNone(suggest_role('Kapitel 12', margin=True, pdf_label='12'))

    def test_running_header_and_footer_vs_body_text(self):
        self.assertEqual(suggest_role('KAPITEL 3 GRUPPENTHEORIE', margin=True, pdf_label='12',
                                      zone='top'), 'running_header')
        self.assertEqual(suggest_role('Kapitel 3 - Gruppentheorie', margin=True, pdf_label='12',
                                      zone='top'), 'running_header')
        self.assertEqual(suggest_role('SPRINGER VERLAG', margin=True, pdf_label='12',
                                      zone='bottom'), 'running_footer')
        # Title case plus a section/chapter number is a running head of its own.
        self.assertEqual(suggest_role('2.4 Natural Deduction', margin=True, pdf_label='12',
                                      zone='top'), 'running_header')
        self.assertIsNone(suggest_role('Es gilt 3 = 1 + 2.', margin=True, pdf_label='12', zone='top'))
        self.assertIsNone(suggest_role('Dies ist ein Satz im Fliesstext der Seite.', margin=True,
                                       pdf_label='12', zone='top'))
        self.assertIsNone(suggest_role('KAPITEL 3 GRUPPENTHEORIE', margin=False, pdf_label='12',
                                       zone=None))
        self.assertIsNone(suggest_role('KAPITEL ' + 'X' * 80, margin=True, pdf_label='12', zone='top'))

    def test_titlecase_running_head_is_never_a_page_number(self):
        for text in ('2.2 Semantics 15', '16 2 Propositional Logic'):
            with self.subTest(text=text):
                self.assertEqual(suggest_role(text, margin=True, pdf_label='15', zone='top'),
                                 'running_header')
        self.assertEqual(suggest_role('2.2 Semantics', margin=True, pdf_label='15', zone='bottom'),
                         'running_footer')
        self.assertIsNone(suggest_role('2.2 Semantics 15', margin=False, pdf_label='15', zone=None))
        self.assertIsNone(suggest_role('Es gilt 3 = 1 + 2.', margin=True, pdf_label='15', zone='top'))
        self.assertIsNone(suggest_role('16', margin=True, pdf_label='99', zone='top'))

    def test_margin_zone_comes_from_geometry_with_reading_order_fallback(self):
        self.assertEqual(margin_zone([0, 50, 100, 90], 1000, 'top'), 'top')
        self.assertEqual(margin_zone([0, 340, 100, 400], 1000, 'top'), None)
        self.assertEqual(margin_zone([0, 940, 100, 950], 1000, None), 'bottom')
        self.assertEqual(margin_zone(None, 1000, 'bottom'), 'bottom')
        self.assertEqual(margin_zone([0, 900, 100, 950], None, 'top'), 'top')

    def test_mid_page_unit_at_third_reading_position_gets_no_margin_proposal(self):
        run = self.run_copy(SINGLE, 'p000003')
        engine, view, snap, graph, page = self.view(run, 'p000003')
        source = web._object(web._read(engine.path, 'p000003', 'source', 'page.json'))
        boxes = region_candidates(view, graph, source)
        height = view['size_px'][1]
        unit = next(u for u in page['units']
                    if u['text'].lstrip('#* ').startswith('BASIC MATHEMATICS'))
        box = boxes[unit['id']][0]
        self.assertGreater(box[1] / height, 0.12)
        self.assertLess(box[3] / height, 0.88)
        self.assertNotIn(unit['proposed'], ('running_header', 'running_footer'))

    def test_running_head_is_proposed_on_a_real_page(self):
        run = self.run_copy(SINGLE, 'p000003')
        engine, view, snap, graph, page = self.view(run, 'p000003')
        source = web._object(web._read(engine.path, 'p000003', 'source', 'page.json'))
        boxes = region_candidates(view, graph, source)
        height = view['size_px'][1]
        banded = [u for u in page['units']
                  if u['id'] in boxes and (boxes[u['id']][0][1] / height <= 0.12
                                           or boxes[u['id']][0][3] / height >= 0.88)]
        self.assertTrue(any(u['proposed'] in ('running_header', 'running_footer') for u in banded))

    def test_suggestions_are_never_saved(self):
        run = self.run_copy(LEGACY, 'p000041')
        before = web._events(run, 'p000041')
        engine, view, snap, graph, page = self.view(run, 'p000041')
        suggested = [u for u in page['units'] if u['proposed']]
        self.assertTrue(suggested)
        self.assertTrue(all(u['role'] is None for u in suggested))
        self.assertEqual(web._events(run, 'p000041'), before)


class Regions(unittest.TestCase):
    SHA = '1' * 64

    def setUp(self):
        self.view = dict(size_px=[100, 100], image_sha256=self.SHA, reviewable=True)

    def row(self, block, box):
        return dict(block_id=block, bbox=box, page_ref=dict(render_sha256=self.SHA),
                    coordinate_space='render_px')

    def source(self, blocks):
        return dict(page=dict(render=dict(sha256=self.SHA)),
                    blocks=[dict(id=i, kind='text', text=t) for i, t in blocks])

    def test_short_unique_anchor_is_accepted_but_ranked_lower(self):
        graph = dict(render_bound=True, anchors=[],
                     geometry=[self.row('a', [5, 10, 80, 25]), self.row('b', [6, 30, 70, 41])],
                     nodes=[dict(id='d0002', kind='paragraph', text='Ein langer eindeutiger Satz.'),
                            dict(id='d0003', kind='paragraph', text='ab')])
        blocks = [('a', 'Ein langer eindeutiger Satz.'), ('b', 'ab')]
        out = region_candidates(self.view, graph, self.source(blocks))
        self.assertEqual(list(out), ['d0002', 'd0003'])
        self.assertEqual(out['d0003'][0], [6, 30, 70, 41])

    def test_hyphenation_is_joined(self):
        graph = dict(render_bound=True, anchors=[],
                     geometry=[self.row('a', [5, 10, 80, 25]), self.row('b', [5, 30, 80, 41])],
                     nodes=[dict(id='d0002', kind='paragraph', text='Gruppentheorie')])
        out = region_candidates(self.view, graph, self.source([('a', 'Grup-'), ('b', 'pentheorie')]))
        self.assertEqual(out, {'d0002': ([5, 10, 80, 41], 'Eindeutige Originalzeilen')})

    def test_display_math_and_table_use_whole_blocks(self):
        graph = dict(render_bound=True, anchors=[],
                     geometry=[self.row('a', [5, 10, 80, 25]), self.row('b', [6, 30, 70, 41])],
                     nodes=[dict(id='d0002', kind='display_math', text='$$\nx = 1\n$$'),
                            dict(id='d0003', kind='table', text='a\tb')])
        blocks = [('a', 'x = 1'), ('b', 'a b')]
        out = region_candidates(self.view, graph, self.source(blocks))
        self.assertEqual(out, {'d0002': ([5, 10, 80, 25], 'Originalblock'),
                               'd0003': ([6, 30, 70, 41], 'Originalblock')})

    def test_dedupe_order_and_cap(self):
        rows, nodes = [], []
        for index in range(24):
            rows.append(self.row(f'b{index}', [5, 10 + index * 3, 80, 20 + index * 3]))
            nodes.append(dict(id=f'd{index + 2:04d}', kind='paragraph', text=f'Satz Nummer {index} hier.'))
        blocks = [(f'b{index}', f'Satz Nummer {index} hier.') for index in range(24)]
        out = region_candidates(self.view, dict(render_bound=True, anchors=[], geometry=rows, nodes=nodes),
                               self.source(blocks))
        self.assertEqual(len(out), 20)
        boxes = [box for box, _ in out.values()]
        self.assertEqual(boxes, sorted(boxes, key=lambda b: (b[1], b[0])))
        again = region_candidates(self.view, dict(render_bound=True, anchors=[], geometry=rows, nodes=nodes),
                                 self.source(blocks))
        self.assertEqual(list(out), list(again))

    def test_anchor_beats_table_raster(self):
        graph = dict(render_bound=True,
                     anchors=[dict(status='matched', node_id='d0002', block_id='a')],
                     geometry=[self.row('a', [5, 10, 80, 25])],
                     table_regions=[dict(id='a', bbox=[0, 0, 99, 99], page_ref=dict(render_sha256=self.SHA),
                                         coordinate_space='render_px')],
                     table_comparisons=[dict(node_id='d0002', block_id='a', pairing='sole_candidates')],
                     nodes=[dict(id='d0002', kind='table', text='x')])
        out = region_candidates(self.view, graph, None)
        self.assertEqual(out, {'d0002': ([5, 10, 80, 25], 'Textanker')})

    def test_table_rows_are_candidates_cells_are_not(self):
        region = dict(id='b7', bbox=[5, 10, 95, 40], page_ref=dict(render_sha256=self.SHA),
                      coordinate_space='render_px', row_boundaries=[10, 20, 30, 40],
                      column_boundaries=[5, 50, 95], dimensions=[2, 3])
        graph = dict(render_bound=True, anchors=[], geometry=[self.row('b7', [5, 10, 95, 40])],
                     table_regions=[region],
                     table_comparisons=[dict(node_id='d0002', block_id='b7', pairing='unique_shared_cells')],
                     nodes=[dict(id='d0002', kind='table', text='<table></table>', children=['d0003', 'd0004', 'd0005']),
                            dict(id='d0003', kind='table_row', text='', parent_id='d0002', row=1, children=['d0006']),
                            dict(id='d0004', kind='table_row', text='', parent_id='d0002', row=2, children=[]),
                            dict(id='d0005', kind='table_row', text='', parent_id='d0002', row=3, children=[]),
                            dict(id='d0006', kind='table_cell', text='a', parent_id='d0003', column=1)])
        out = region_candidates(self.view, graph, None)
        self.assertEqual(out['d0003'], ([5, 10, 95, 20], 'Tabellenzeile'))
        self.assertEqual(out['d0004'], ([5, 20, 95, 30], 'Tabellenzeile'))
        self.assertEqual(out['d0005'], ([5, 30, 95, 40], 'Tabellenzeile'))
        self.assertNotIn('d0006', out)
        self.assertEqual(list(out), ['d0003', 'd0004', 'd0005', 'd0002'])

    def test_table_row_without_boundaries_stays_empty(self):
        graph = dict(render_bound=True, anchors=[], geometry=[],
                     table_regions=[dict(id='b7', bbox=[5, 10, 95, 40], page_ref=dict(render_sha256=self.SHA),
                                         coordinate_space='render_px')],
                     table_comparisons=[dict(node_id='d0002', block_id='b7', pairing='unique_shared_cells')],
                     nodes=[dict(id='d0002', kind='table', text='<table></table>'),
                            dict(id='d0003', kind='table_row', text='', parent_id='d0002', row=1)])
        self.assertEqual(region_candidates(self.view, graph, None), {})


class ReviewFindings(TempRun):
    """B1 spec review F1-F4 (structural guard, text tolerance, messages, labels)."""

    def setUp(self):
        self.graph = control(node('d0001', 'page', '', parent=None),
                             node('d0002', 'list', '- eins\n- zwei', children=['d0003', 'd0010']),
                             node('d0003', 'list_item', 'eins', parent='d0002'),
                             node('d0010', 'paragraph', 'Absatz im Listencontainer', parent='d0002'),
                             node('d0004', 'heading', 'Kapitel', role='section', level=2, children=['d0011']),
                             node('d0011', 'list_item', 'Punkt', parent='d0004'),
                             node('d0005', 'caption', 'Abbildung 1'),
                             node('d0006', 'display_math', '$$\nx=1\n$$'),
                             node('d0007', 'table', '<table>\n<tr><td>a</td></tr>\n</table>'),
                             node('d0008', 'paragraph', 'Ein Absatz.'),
                             node('d0009', 'heading', 'Toter Zweig', role='section', level=2,
                                  role_parent='d9999'))
        self.texts = {n['id']: n['text'] for n in self.graph['nodes']}

    def test_list_container_accepts_only_list_items(self):
        with self.assertRaisesRegex(ValueError, 'Nur eigenständige Einheiten'):
            edit_unit(self.graph, classify('d0010', 'Absatz im Listencontainer', role='section', level=2),
                      {'d0001'}, self.texts)
        graph, changed, _ = edit_unit(self.graph, classify('d0003', 'eins', role='remark'),
                                      {'d0001'}, self.texts)
        self.assertEqual(next(n for n in graph['nodes'] if n['id'] == 'd0003')['role'], 'remark')
        graph, _, _ = edit_unit(self.graph, classify('d0011', 'Punkt', role='remark'),
                                {'d0001'}, self.texts)
        self.assertEqual(next(n for n in graph['nodes'] if n['id'] == 'd0011')['role'], 'remark')

    def test_list_container_cannot_become_a_heading(self):
        with self.assertRaises(ValueError):
            edit_unit(self.graph, classify('d0010', 'Absatz im Listencontainer', role='task', level=3),
                      {'d0001'}, self.texts)

    def test_protected_kinds_accept_normalised_text_but_store_the_original(self):
        for ident, sent, role in [('d0005', '  **Abbildung 1**  ', 'body'),
                                  ('d0006', 'x=1', 'lemma'),
                                  ('d0007', '<table>\n<tr><td>a</td></tr>\n</table>\n', 'example')]:
            with self.subTest(ident=ident):
                original = self.texts[ident]
                graph, _, _ = edit_unit(self.graph, classify(ident, sent, role=role), {'d0001'}, self.texts)
                unit = next(n for n in graph['nodes'] if n['id'] == ident)
                self.assertEqual((unit['role'], unit['text']), (role, original))

    def test_protected_kinds_reject_a_different_core(self):
        for ident, sent in [('d0005', 'Abbildung 2'), ('d0006', 'y=2'), ('d0007', '<table></table>')]:
            with self.subTest(ident=ident):
                with self.assertRaisesRegex(ValueError, 'Textkorrektur'):
                    edit_unit(self.graph, classify(ident, sent, role='body'), {'d0001'}, self.texts)
                unit = next(n for n in self.graph['nodes'] if n['id'] == ident)
                self.assertEqual(unit.get('role'), None)

    def test_parent_error_messages_are_distinct(self):
        cases = [('d0008', 'Eine Einheit kann nicht ihr eigenes Elternteil sein'),
                 ('d0404', 'Übergeordnete Einheit unbekannt: Ziel existiert nicht auf dieser Seite'),
                 ('d9', 'Übergeordnete Einheit ungültig: keine Einheiten-Id'),
                 ('d0009', 'Übergeordnete Einheit unbekannt: Kette verweist auf eine fehlende Einheit')]
        for parent, message in cases:
            with self.subTest(parent=parent):
                with self.assertRaises(ValueError) as caught:
                    edit_unit(self.graph, classify('d0008', 'Ein Absatz.', role='task', level=3,
                                                   parent=parent), {'d0001'}, self.texts)
                self.assertEqual(str(caught.exception), message)

    def test_cycle_message_is_its_own_case(self):
        graph, _, _ = edit_unit(self.graph, classify('d0008', 'Ein Absatz.', role='task', level=3,
                                                     parent='d0004'), {'d0001'}, self.texts)
        with self.assertRaises(ValueError) as caught:
            edit_unit(graph, classify('d0004', 'Kapitel', role='section', level=2, parent='d0008'),
                      {'d0001'}, self.texts)
        self.assertEqual(str(caught.exception), 'Zyklische Rollenzuordnung')

    def test_exercise_keeps_its_display_label_and_prefixes(self):
        labels = {ident: label for _, roles in ROLE_GROUPS for ident, label, _, _ in roles}
        self.assertEqual(labels['exercise'], 'Aufgabe')
        self.assertEqual(labels['task'], 'Aufgabe')
        self.assertEqual(page_review.ROLE_PREFIXES['aufgabe'], 'task')
        self.assertEqual(page_review.ROLE_PREFIXES['exercise'], 'exercise')



if __name__ == '__main__':
    unittest.main()
