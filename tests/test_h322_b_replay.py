"""Real imported pages and original-PDF render checks, on isolated copies only."""
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from sciencepdf.pipeline.v4 import q2e, q2f, web
from sciencepdf.pipeline.v4.review_engine import ReviewEngine

SCRATCH = Path.home() / 'AppData/Local/hermes/cache/scratch'
IMPORTS = Path(__file__).resolve().parents[1] / 'ui-work/quality-q2f/review-runs'
LANG = '02ea306d31f9498695ef6a1fd2a1781b'
DALEN = '43da163a76cf4ac19ec8cb724a701415'
P41, P42, P55 = 'p000041', 'p000042', 'p000055'
ACTOR = 'Isolated replay, not a human approval'


class TempReplay(unittest.TestCase):
    def copy_page(self, run, page):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory(prefix='h322-b-', dir=SCRATCH)))
        self.folder, self.page = folder, page
        existing = IMPORTS / run
        target = folder / run
        target.mkdir()
        doc = json.loads((existing / 'document.json').read_text(encoding='utf8'))
        original = Path(doc['pdf'])
        pdf = Path(shutil.copy2(original, folder / 'copy.pdf'))
        doc['pdf'] = str(pdf)
        (target / 'document.json').write_text(json.dumps(doc), encoding='utf8')
        shutil.copytree(existing / page, target / page)
        if (existing / 'review' / page).exists():
            shutil.copytree(existing / 'review' / page, target / 'review' / page)
        from sciencepdf.extraction.core.extract import render, resolve_tool
        metadata = json.loads((target / page / 'source/page.json').read_text(encoding='utf8'))
        dpi = metadata['page']['render']['dpi']
        render(resolve_tool('pdftoppm'), pdf, int(page[1:]), dpi, folder)
        expected = metadata['page']['render']['sha256']
        self.assertEqual(hashlib.sha256((folder / 'page.png').read_bytes()).hexdigest(), expected)
        print(f'Temp-PDF replay {run[:8]} / {page} @ {dpi} dpi: SHA-256 {expected}', flush=True)
        self.run = target
        self.e = ReviewEngine(target)
        return self.e.view(page)

    def unit(self, view, ident):
        return next(g for g in view['groups'] if g['id'] == ident)

    def fields(self, view, ident, text, **kw):
        g = self.unit(view, ident)
        return dict(group_id=ident, revision=view['revision'], snapshot=g['snapshot'],
                    receipt=g['receipt'], displayed=g['members'], text=text, **kw)

    def correct(self, *items):
        return self.e.act(self.page, dict(action='correct_units', actor=ACTOR,
                                         human_confirmed=True, items=list(items)))

    def test_joint_is_one_event_and_rejects_entire_invalid_edit(self):
        before = self.copy_page(DALEN, P41)
        nodes = {n['id']: n for n in before['nodes']}
        a = self.fields(before, 'd0007', nodes['d0007']['text'].replace('infer', 'frac'))
        b = self.fields(before, 'd0009', nodes['d0009']['text'].replace('frac', 'dfrac'))
        prefix = web._events(self.run, P41)
        with self.assertRaises(web._Problem) as invalid:
            self.correct(a, dict(b, text='no longer has the required inline formula'))
        self.assertEqual(invalid.exception.status, 422)
        self.assertEqual(web._events(self.run, P41), prefix)
        with self.assertRaises(web._Problem) as stale_receipt:
            self.correct(a, dict(b, receipt=a['receipt']))
        self.assertEqual(stale_receipt.exception.status, 409)
        with self.assertRaises(web._Problem) as duplicate:
            self.correct(a, a)
        self.assertEqual(duplicate.exception.status, 422)
        self.assertEqual(web._events(self.run, P41), prefix)
        result = self.correct(a, b)
        self.assertEqual(result['revision'], before['revision'] + 1)
        self.assertEqual(web._events(self.run, P41)[:-1], prefix)
        self.assertEqual(len(web._events(self.run, P41)), len(prefix) + 1)
        after = ReviewEngine(self.run).view(P41)
        self.assertEqual({n['id'] for n in before['nodes']}, {n['id'] for n in after['nodes']})
        self.assertEqual([self.unit(after, i)['source'] for i in ('d0007','d0009')],
                         [self.unit(before, i)['source'] for i in ('d0007','d0009')])
        for edit in (a, b):
            self.assertEqual(next(n['text'] for n in after['nodes'] if n['id'] == edit['group_id']), edit['text'])
            # Menschliche Korrektur bestaetigt den Text (`confirmed`), sie erteilt
            # aber keine Freigabe; die bleibt ein eigener Schritt.
            self.assertEqual(self.unit(after, edit['group_id'])['state'], 'confirmed')
        with self.assertRaises(web._Problem) as stale:
            self.correct(a, b)
        self.assertEqual(stale.exception.status, 409)
        pack = q2e.collect_checked(self.run)
        edited = {u['group_id']:u['verification_class'] for u in pack['units'] if u['group_id'] in ('d0007','d0009')}
        self.assertEqual(edited, {'d0007':'unverified', 'd0009':'unverified'})
        from sciencepdf.pipeline.v4.q2g import Controller
        history = Controller(lambda _: self.run, q2f.compare, q2f.norm).editor_view(DALEN, P41, 'd0007')['history']
        self.assertEqual(history[-1]['revision'], after['revision'])
        self.assertEqual(history[-1]['operation'], 'correct_units')
        web.export(self.run, self.folder / 'export')
        draft = self.run / P41 / 'draft/page.md'
        self.assertEqual((self.folder / 'export/drafts' / (P41 + '.md')).read_bytes(), draft.read_bytes())

    def test_single_derived_part_never_issues_block_confirmation(self):
        before = self.copy_page(DALEN, P42)
        _, _, control = self.e.knowledge_snapshot(P42)
        source = next(g for g in control['geometry'] if g['block_id'] == 'b0007')
        segment = dict(ids=['b0007'], bbox=source['bbox'], method='pdfplumber:word-cluster',
                       image_sha256=before['image_sha256'], physical=42,
                       document_sha256=self.e.document['document_id'])
        candidate = dict(ids=['b0007'], bbox=source['bbox'], segments=[segment], basis='native_layout')
        def compare(*_):
            return dict(revision=before['revision'], snapshot=self.unit(before, 'd0008')['snapshot'],
                        candidates=[candidate])
        from sciencepdf.pipeline.v4.q2g import Controller
        controller = Controller(lambda _: self.run, compare, q2f.norm)
        result = controller.preview(DALEN, P42, 'd0008', ids=['b0007'])
        self.assertIsNone(result['token'])
        self.assertTrue(result['candidate']['bbox_navigation_only'])
        segment['image_sha256'] = '0' * 64
        with self.assertRaisesRegex(web._Problem, 'Originalbindung'):
            controller.preview(DALEN, P42, 'd0008', ids=['b0007'])


    def test_dalen42_legacy_multiblock_preview_retains_ordered_bound_parts(self):
        before = self.copy_page(DALEN, P42)
        # Replay the retired two-block proposal with actual bound source blocks.
        # The current comparison may reject this fuzzy join; this does not change its ranking.
        ids = ['b0007', 'b0008']
        _, _, control = self.e.knowledge_snapshot(P42)
        geom = {row['block_id']: row['bbox'] for row in control['geometry']}
        boxes = [geom[k] for k in ids]
        hull = [min(b[0] for b in boxes), min(b[1] for b in boxes),
                max(b[2] for b in boxes), max(b[3] for b in boxes)]
        def historic_compare(run, page, node):
            self.assertEqual((Path(run), page, node), (self.run, P42, 'd0008'))
            return dict(revision=before['revision'], snapshot=self.unit(before, node)['snapshot'],
                        candidates=[dict(ids=ids, bbox=hull)])
        from sciencepdf.pipeline.v4.q2g import Controller
        controller = Controller(lambda _: self.run, historic_compare, q2f.norm)
        prefix = web._events(self.run, P42)
        result = controller.preview(DALEN, P42, 'd0008', ids=ids)
        self.assertIsNone(result['token'])
        self.assertFalse(result['actionable'])
        self.assertTrue(result['candidate']['bbox_navigation_only'])
        segments = result['candidate']['segments']
        self.assertEqual([s['ids'] for s in segments], [[k] for k in ids])
        self.assertEqual([s['bbox'] for s in segments], boxes)
        for part in segments:
            self.assertEqual(part['image_sha256'], before['image_sha256'])
            self.assertEqual(part['physical'], 42)
            self.assertEqual(part['document_sha256'], self.e.document['document_id'])
            self.assertTrue(part['method'])
        self.assertEqual(web._events(self.run, P42), prefix)


    def test_chrome_joint_posts_once_and_formula_targets_member(self):
        try:
            from playwright.sync_api import expect, sync_playwright
        except ImportError:
            self.skipTest('Optional: Playwright and Chrome')
        import threading
        from unittest.mock import patch as mock_patch

        before = self.copy_page(DALEN, P41)
        dalen_run = self.run
        lang = self.copy_page(LANG, P55)
        lang_run = self.run
        # One scratch run parent; both original PDFs have independent scratch copies.
        lang_run = Path(shutil.move(lang_run, dalen_run.parent / LANG))
        self.enterContext(mock_patch.multiple(q2f, APP=dalen_run.parent, RUNS=dalen_run.parent,
                                               JOBS=dalen_run.parent/'jobs', STORES=dalen_run.parent/'knowledge'))
        source_view = self.copy_page(DALEN, P42)
        p42_run = self.run
        shutil.copytree(p42_run / P42, dalen_run / P42)
        shutil.copytree(p42_run / 'review' / P42, dalen_run / 'review' / P42)
        _, _, control42 = self.e.knowledge_snapshot(P42)
        source_ids = ['b0007', 'b0008']
        source_geom = {g['block_id']:g for g in control42['geometry']}
        segments = [dict(ids=[key], bbox=source_geom[key]['bbox'], method='control:source-block',
                         image_sha256=source_view['image_sha256'], physical=42,
                         document_sha256=self.e.document['document_id']) for key in source_ids]
        boxes = [s['bbox'] for s in segments]
        historical = dict(ids=source_ids, segments=segments, score=.6, confirmed=False,
                          bbox=[min(b[0] for b in boxes), min(b[1] for b in boxes),
                                max(b[2] for b in boxes), max(b[3] for b in boxes)])
        server = q2f.LocalServer(('127.0.0.1', 0), q2f.Handler)
        server.app = q2f.App(server.server_port)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        pw = self.enterContext(sync_playwright())
        browser = pw.chromium.launch(channel='chrome', headless=True)
        self.addCleanup(browser.close)
        page = browser.new_page(viewport={'width': 1440, 'height': 960})
        page.set_default_timeout(7000)
        changes = []
        page.on('request', lambda req: changes.append(req.post_data_json['data'])
                if req.method == 'POST' and req.url.endswith('/api/page-edit') else None)
        page.on('dialog', lambda dialog: dialog.accept())
        url = 'http://' + server.app.host
        page.goto(f'{url}/?review={DALEN}&page=41')
        page.wait_for_function('() => prReady')
        card = page.locator('.pr-card[data-id="d0007"]')
        card.get_by_role('button', name='Gemeinsam korrigieren').click()
        page.locator('#pr-joint-other').select_option('d0009')
        page.locator('#pr-joint-add').click()
        preview = page.locator('#pr-joint-preview')
        expect(preview).to_contain_text('Fragmentzusammenführung bleibt offen')
        raw = {n['id']:n['text'] for n in before['nodes']}
        textareas = page.locator('#pr-joint-units textarea')
        textareas.nth(0).fill(raw['d0007'] + ' Test.')
        textareas.nth(1).fill(raw['d0009'].replace('frac', 'dfrac'))
        page.locator('#pr-joint-actor').fill(ACTOR)
        page.locator('#pr-joint-save').click()
        expect(page.locator('#pr-status')).to_contain_text('atomar korrigiert')
        self.assertEqual(len(changes), 1)
        self.assertEqual([x['group_id'] for x in changes[0]['items']], ['d0007', 'd0009'])
        self.assertEqual(len(web._events(dalen_run, P41)), before['revision'] + 1)

        page.wait_for_load_state('networkidle')
        page.goto(f'{url}/?review={LANG}&page=55')
        page.wait_for_function('() => prReady')
        card = page.locator('.pr-card[data-id="d0009"]')
        card.get_by_role('button', name='Formel d0010 korrigieren').click()
        old = next(n['text'] for n in lang['nodes'] if n['id'] == 'd0010')
        card.locator('textarea').fill(old.replace(r'\frac', r'\dfrac').replace(r'\tfrac', r'\dfrac'))
        page.locator('#pr-actor').fill(ACTOR)
        card.get_by_role('button', name='Speichern (keine Freigabe)').click()
        expect(page.locator('#pr-status')).to_contain_text('Gespeichert')
        self.assertEqual(len(changes), 2)
        self.assertEqual(changes[1]['items'][0]['member_id'], 'd0010')
        self.assertEqual(len(web._events(lang_run, P55)), lang['revision'] + 1)

        # Exercise how the browser presents the historic comparison, not whether
        # A's newer matcher should re-introduce a fuzzy proposal.
        def legacy_parts(route):
            response = route.fetch()
            route.fulfill(response=response, json=dict(response.json(), candidates=[historical]))
        page.route('**/api/compare?*page=p000042*node=d0008', legacy_parts)
        page.wait_for_load_state('networkidle')
        page.goto(f'{url}/?review={DALEN}&page=42')
        page.wait_for_function('() => prReady')
        card = page.locator('.pr-card[data-id="d0008"]')
        card.locator('.pr-title').click()
        pane = card.locator('.pr-candidates')
        details = pane.locator('details').first
        expect(pane.locator('.pr-candidate-option')).to_have_count(1)
        details.evaluate('element => {element.open = true}')
        pane.locator('.pr-candidate-option').click()
        expect(pane.locator('.pr-segments li')).to_have_count(2)
        self.assertIn('b0007', pane.locator('.pr-segments li').nth(0).inner_text())
        self.assertIn('b0008', pane.locator('.pr-segments li').nth(1).inner_text())
        expect(pane.locator('.pr-segments')).to_contain_text('control:source-block')
        expect(page.locator('#pr-svg rect')).to_have_count(2)
        expect(pane.locator('.pr-crop')).to_be_hidden()
        expect(pane.locator('.pr-adopt')).to_be_disabled()
        expect(card.locator('.pr-checked')).to_be_disabled()
        self.assertEqual(len(web._events(dalen_run, P42)), source_view['revision'])


    def test_lang_nested_formula_updates_owner_without_topology_change(self):
        before = self.copy_page(LANG, P55)
        nodes = {n['id']: n for n in before['nodes']}
        old = nodes['d0010']['text']
        new = old.replace(r'\frac', r'\dfrac').replace(r'\tfrac', r'\dfrac')
        edit = self.fields(before, 'd0009', new, member_id='d0010')
        for bad in (dict(edit, member_id='d0009'), dict(edit, text='prose $x$'), dict(edit, text='$\\frac{$')):
            with self.assertRaises(web._Problem):
                self.correct(bad)
        self.assertEqual(len(web._events(self.run, P55)), before['revision'])
        self.correct(edit)
        after = ReviewEngine(self.run).view(P55)
        after_nodes = {n['id']: n for n in after['nodes']}
        self.assertEqual(after_nodes['d0010']['text'], new)
        self.assertEqual(after_nodes['d0009']['text'], nodes['d0009']['text'].replace(old, new))
        self.assertEqual(self.unit(after, 'd0009')['source'], self.unit(before, 'd0009')['source'])
        self.assertEqual(after['structure']['structure_sha256'], before['structure']['structure_sha256'])
        self.assertEqual({k: (n['text'], n['approved']) for k, n in after_nodes.items() if k not in ('d0009', 'd0010')},
                         {k: (n['text'], n['approved']) for k, n in nodes.items() if k not in ('d0009', 'd0010')})
        self.assertFalse(after_nodes['d0010']['approved'])
        q2e.collect_checked(self.run)

    def test_address_distinguishes_repeated_formulas_in_same_owner(self):
        before = self.copy_page(DALEN, P41)
        nodes = {n['id']: n for n in before['nodes']}
        self.assertEqual(nodes['d0016']['text'], nodes['d0018']['text'])
        old = nodes['d0018']['text']
        new = old.replace(' I', ' \\! I')
        self.correct(self.fields(before, 'd0015', new, member_id='d0018'))
        after = {n['id']: n for n in self.e.view(P41)['nodes']}
        self.assertEqual(after['d0018']['text'], new)
        self.assertEqual(after['d0016']['text'], old)
        self.assertEqual(after['d0015']['text'], new.join(nodes['d0015']['text'].rsplit(old, 1)))

