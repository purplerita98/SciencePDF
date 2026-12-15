"""H3.2.2 Paket B, Runde 2: Arbeitsvorschau, Huelle und Korrekturweg im Browser.

Alles auf Temp-Kopien importierter Arbeitskopien; keine Live-Daten, keine Originale,
keine Freigaben, keine Serverstarts gegen Produktivdaten.
"""
import hashlib
import json
import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch as mock_patch

from sciencepdf.pipeline.v4 import q2f, web
from sciencepdf.pipeline.v4.review_engine import ReviewEngine

try:
    from playwright.sync_api import expect, sync_playwright
except ImportError:  # pragma: no cover - optional browser dependency
    sync_playwright = None

SCRATCH = Path.home() / 'AppData/Local/hermes/cache/scratch'
ROOT = Path(__file__).resolve().parents[1]
IMPORTS = ROOT / 'ui-work/quality-q2f/review-runs'
LANG = '02ea306d31f9498695ef6a1fd2a1781b'
DALEN = '43da163a76cf4ac19ec8cb724a701415'
P41, P42, P55 = 'p000041', 'p000042', 'p000055'
ACTOR = 'Isolated replay, not a human approval'


@unittest.skipIf(sync_playwright is None, 'Optional: Playwright and Chrome')
class Workbench(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(
            tempfile.TemporaryDirectory(prefix='h322-b-r2-ui-', dir=SCRATCH)))
        self.runs, self.posts, self.events = {}, [], {}

    def add_page(self, run, page):
        target = self.folder / run
        target.mkdir(exist_ok=True)
        existing = IMPORTS / run
        if not (target / 'document.json').exists():
            document = json.loads((existing / 'document.json').read_text(encoding='utf8'))
            pdf = Path(shutil.copy2(Path(document['pdf']), self.folder / (run[:8] + '.pdf')))
            document['pdf'] = str(pdf)
            (target / 'document.json').write_text(json.dumps(document), encoding='utf8')
        shutil.copytree(existing / page, target / page)
        if (existing / 'review' / page).exists():
            shutil.copytree(existing / 'review' / page, target / 'review' / page)
        from sciencepdf.extraction.core.extract import render, resolve_tool
        metadata = json.loads((target / page / 'source/page.json').read_text(encoding='utf8'))
        dpi = metadata['page']['render']['dpi']
        pdf = Path(json.loads((target / 'document.json').read_text(encoding='utf8'))['pdf'])
        render(resolve_tool('pdftoppm'), pdf, int(page[1:]), dpi, self.folder)
        self.assertEqual(hashlib.sha256((self.folder / 'page.png').read_bytes()).hexdigest(),
                         metadata['page']['render']['sha256'], 'Renderbindung der Temp-Kopie')
        self.runs[run] = target
        self.events[(run, page)] = len(web._events(target, page))
        return ReviewEngine(target).view(page)

    def serve(self):
        self.enterContext(mock_patch.multiple(q2f, APP=self.folder, RUNS=self.folder,
                                               JOBS=self.folder / 'jobs', STORES=self.folder / 'knowledge'))
        server = q2f.LocalServer(('127.0.0.1', 0), q2f.Handler)
        server.app = q2f.App(server.server_port)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.url = 'http://' + server.app.host
        return self.url

    def browser(self):
        pw = self.enterContext(sync_playwright())
        browser = pw.chromium.launch(channel='chrome', headless=True)
        self.addCleanup(browser.close)
        page = browser.new_page(viewport={'width': 1440, 'height': 960})
        page.set_default_timeout(9000)
        self.errors = []
        page.on('pageerror', lambda error: self.errors.append(str(error)))
        page.on('request', lambda request: self.posts.append(request.post_data_json['data'])
                if request.method == 'POST' and request.url.endswith('/api/page-edit') else None)
        page.on('dialog', lambda dialog: dialog.accept())
        return page

    def open_page(self, page, run, number):
        page.goto(f'{self.url}/?review={run}&page={number}')
        page.wait_for_function('() => prReady')
        self.assertEqual(self.errors, [])

    def pane(self, page, ident):
        card = page.locator(f'.pr-card[data-id="{ident}"]')
        card.locator('.pr-title').click()
        pane = card.locator('.pr-candidates')
        expect(pane).to_be_visible()
        return card, pane

    def choose(self, page, pane, index=0):
        """Open the candidate block and invoke the option handler exactly once."""
        option = pane.locator('.pr-candidate-option').nth(index)
        option.wait_for(state='attached', timeout=40000)
        pane.locator('.pr-candidate-wrap').evaluate('element => { element.open = true }')
        page.wait_for_timeout(200)
        option.evaluate('element => element.click()')
        page.wait_for_timeout(200)
        return option


class RealComparePreview(Workbench):
    """Befund 1: ordered, render-bound parts from the real q2f.compare."""

    def test_real_compare_shows_ordered_render_bound_parts(self):
        self.add_page(DALEN, P41)
        self.serve()
        page = self.browser()
        view = ReviewEngine(self.runs[DALEN]).view(P41)
        self.open_page(page, DALEN, 41)
        card, pane = self.pane(page, 'd0007')
        comparison = q2f.compare(self.runs[DALEN], P41, 'd0007')
        segments = comparison['candidates'][0]['segments']
        self.assertEqual([s['ids'] for s in segments], [['b0005'], ['b0006'], ['b0008'], ['b0009']])
        expect(pane.locator('.pr-candidate-option')).to_have_count(1)
        self.choose(page, pane)
        parts = pane.locator('.pr-segments li')
        expect(parts).to_have_count(len(segments))
        for index, segment in enumerate(segments):
            text = parts.nth(index).inner_text()
            self.assertIn(segment['ids'][0], text)
            self.assertIn(', '.join(str(value) for value in segment['bbox']), text)
            self.assertIn(segment['method'], text)
            self.assertIn('PDF-Seite 41', text)
            self.assertIn(segment['image_sha256'][:12], text)
        expect(pane.locator('.pr-segments')).to_contain_text('pdfplumber:text-line')
        expect(pane.locator('.pr-tier')).to_contain_text('Lesereihenfolge')
        rects = page.locator('#pr-svg rect')
        expect(rects).to_have_count(len(segments))
        drawn = [rects.nth(i).evaluate(
            'element => [element.getAttribute("x"), element.getAttribute("y"),'
            ' element.getAttribute("width"), element.getAttribute("height")].map(Number)')
            for i in range(len(segments))]
        for box, segment in zip(drawn, segments):
            self.assertEqual(box, [segment['bbox'][0], segment['bbox'][1],
                                   segment['bbox'][2] - segment['bbox'][0],
                                   segment['bbox'][3] - segment['bbox'][1]])
        expect(pane.locator('.pr-adopt')).to_be_disabled()
        expect(card.locator('.pr-checked')).to_be_disabled()
        expect(page.locator('#pr-source')).to_contain_text('Navigation')
        self.assertEqual(len(web._events(self.runs[DALEN], P41)), self.events[(DALEN, P41)])
        self.assertEqual(view['revision'], ReviewEngine(self.runs[DALEN]).view(P41)['revision'])

    def test_partial_text_anchor_is_orientation_only(self):
        self.add_page(DALEN, P42)
        self.serve()
        page = self.browser()
        self.open_page(page, DALEN, 42)
        card, pane = self.pane(page, 'd0031')
        comparison = q2f.compare(self.runs[DALEN], P42, 'd0031')
        joined = [candidate for candidate in comparison['candidates'] if len(candidate['ids']) > 1]
        self.assertTrue(joined, 'Paket A muss die Fortsetzung von d0031 anbieten')
        expect(pane.locator('.pr-candidate-option').first).to_contain_text('Mehrblock')
        expect(pane.locator('.pr-candidate-option').first).to_contain_text('Hülle, nur Navigation')
        # A single block that does not reproduce the unit text stays orientation only.
        partial = pane.locator('.pr-candidate-option').nth(1)
        self.assertIn('Text weicht ab', partial.inner_text())
        self.choose(page, pane, 1)
        expect(pane.locator('.pr-tier')).to_contain_text('nur Orientierung')
        expect(page.locator('#pr-source')).to_contain_text('Orientierung')
        expect(pane.locator('.pr-adopt')).to_be_disabled()
        expect(card.locator('.pr-map')).to_be_disabled()
        expect(pane.locator('.pr-crop')).to_be_hidden()
        self.assertEqual(len(web._events(self.runs[DALEN], P42)), self.events[(DALEN, P42)])

    def test_tier_classification_never_turns_a_fragment_into_a_region(self):
        self.add_page(DALEN, P42)
        self.serve()
        page = self.browser()
        self.open_page(page, DALEN, 42)
        tiers = page.evaluate("""() => {
          const unit = {id: 'd9', text: 'The class of derivations is inductively defined, we can mimic'};
          const candidate = (over) => ({ids: ['b1'], segments: [{ids: ['b1']}], basis: 'text_similarity',
                                       source_text: 'The class of derivations', ...over});
          return {
            fragment: prTier(candidate({}), unit),
            complete: prTier(candidate({source_text: unit.text}), unit),
            foreign: prTier(candidate({source_text: 'Definition 2.4.1'}), unit),
            hull: prTier(candidate({ids: ['b1', 'b2'], segments: [{ids: ['b1']}, {ids: ['b2']}]}), unit),
            shared: prTier(candidate({context: {anchor_node: 'd7'}}), unit),
          };
        }""")
        self.assertEqual(tiers['fragment']['kind'], 'partial')
        self.assertIn('keine Region', tiers['fragment']['label'])
        self.assertEqual(tiers['complete']['kind'], 'complete')
        self.assertEqual(tiers['foreign']['kind'], 'divergent')
        self.assertIn('keine Region', tiers['foreign']['label'])
        self.assertEqual(tiers['hull']['kind'], 'layout')
        self.assertEqual(tiers['shared']['kind'], 'shared')
        self.assertIn('unabhängig nicht belegt', tiers['shared']['label'])

    def test_multiblock_offer_after_package_a_is_ordered(self):
        """Ordered parts for d0031/d0054 from the real compare, and no hull for d0008."""
        self.add_page(DALEN, P42)
        self.serve()
        page = self.browser()
        self.open_page(page, DALEN, 42)
        expected = {'d0031': ['b0034', 'b0035'], 'd0054': ['b0046', 'b0047', 'b0048']}
        for ident, blocks in expected.items():
            candidates = q2f.compare(self.runs[DALEN], P42, ident)['candidates']
            joined = [candidate for candidate in candidates if len(candidate['ids']) > 1]
            self.assertEqual([candidate['ids'] for candidate in joined], [blocks],
                             'Paket A: ein geordneter Mehrblockkandidat für %s' % ident)
            self.assertEqual(joined[0]['basis'], 'text_exact')
            card, pane = self.pane(page, ident)
            self.choose(page, pane)
            parts = pane.locator('.pr-segments li')
            expect(parts).to_have_count(len(blocks))
            for index, block in enumerate(blocks):
                self.assertIn(block, parts.nth(index).inner_text())
            expect(pane.locator('.pr-adopt')).to_be_disabled()
            expect(page.locator('#pr-svg rect')).to_have_count(len(blocks))
        joined = [candidate for candidate in q2f.compare(self.runs[DALEN], P42, 'd0008')['candidates']
                  if len(candidate['ids']) > 1]
        self.assertEqual(joined, [], 'd0008/b0007+b0008 darf nicht als Hülle zurückkehren')


class SharedRegion(Workbench):
    """Befund 3: van Dalen 41 d0009 is the layout anchor of d0007."""

    def test_shared_anchor_is_labelled_reference_only(self):
        self.add_page(DALEN, P41)
        self.serve()
        page = self.browser()
        before = ReviewEngine(self.runs[DALEN]).view(P41)
        self.open_page(page, DALEN, 41)
        card, pane = self.pane(page, 'd0009')
        self.choose(page, pane)
        expect(pane.locator('.pr-tier')).to_contain_text('Gemeinsame Fundstelle mit d0007')
        expect(pane.locator('.pr-tier')).to_contain_text('unabhängig nicht belegt')
        expect(page.locator('#pr-source')).to_contain_text('Gemeinsame Fundstelle mit d0007')
        self.assertNotIn('Unbestätigter Vorschlag', page.locator('#pr-source').inner_text())
        expect(pane.locator('.pr-adopt')).to_be_disabled()
        expect(card.locator('.pr-checked')).to_be_disabled()
        expect(card.locator('.pr-map')).to_be_disabled()
        rect = page.locator('#pr-svg rect').first
        self.assertEqual(rect.get_attribute('stroke-dasharray'), '12 8')
        self.assertEqual(ReviewEngine(self.runs[DALEN]).view(P41)['revision'], before['revision'])
        self.assertEqual(len(web._events(self.runs[DALEN], P41)), self.events[(DALEN, P41)])


class ProposedParent(Workbench):
    """Befund 4: Lang 55 d0011 has an unconfirmed parent proposal."""

    def test_proposed_parent_is_visible_and_separate(self):
        self.add_page(LANG, P55)
        self.serve()
        page = self.browser()
        before = ReviewEngine(self.runs[LANG]).view(P55)
        self.open_page(page, LANG, 55)
        card = page.locator('.pr-card[data-id="d0011"]')
        expected = card.locator('.pr-proposed-parent')
        expect(expected).to_have_count(1)
        expect(expected).to_contain_text('d0007')
        expect(expected).to_contain_text('unbestätigt')
        expect(expected).to_contain_text('keine Hierarchieänderung')
        self.assertEqual(card.locator('.pr-parent').count(), 0)
        self.assertIsNone(card.evaluate('element => element.dataset.parent ?? null'))
        card.locator('summary', has_text='Gliederung').click()
        parent = card.locator('select[aria-label="Übergeordnete Einheit"]')
        expect(parent).to_have_value('')
        self.assertEqual(len(web._events(self.runs[LANG], P55)), self.events[(LANG, P55)])
        self.assertEqual(ReviewEngine(self.runs[LANG]).view(P55)['revision'], before['revision'])


class JointMembersUi(Workbench):
    """Befund 5: a joint correction can address one member per item."""

    def test_joint_dialog_addresses_member_per_item(self):
        self.add_page(DALEN, P41)
        self.serve()
        page = self.browser()
        before = ReviewEngine(self.runs[DALEN]).view(P41)
        nodes = {node['id']: node for node in before['nodes']}
        new_member = nodes['d0010']['text'].replace(r'\frac', r'\dfrac')
        self.open_page(page, DALEN, 41)
        card = page.locator('.pr-card[data-id="d0007"]')
        card.get_by_role('button', name='Gemeinsam korrigieren').click()
        page.locator('#pr-joint-other').select_option('d0009')
        page.locator('#pr-joint-add').click()
        units = page.locator('#pr-joint-units fieldset')
        expect(units).to_have_count(2)
        units.nth(0).locator('textarea').fill(nodes['d0007']['text'] + ' Nachtrag.')
        member = units.nth(1).locator('.pr-joint-member')
        expect(member).to_be_visible()
        member.select_option('d0010')
        textarea = units.nth(1).locator('textarea')
        expect(textarea).to_have_value(nodes['d0010']['text'])
        textarea.fill(new_member)
        expect(page.locator('#pr-joint-preview')).to_contain_text('d0009/d0010')
        page.locator('#pr-joint-actor').fill(ACTOR)
        page.locator('#pr-joint-save').click()
        expect(page.locator('#pr-status')).to_contain_text('atomar korrigiert')
        self.assertEqual(len(self.posts), 1)
        self.assertEqual([item['group_id'] for item in self.posts[0]['items']], ['d0007', 'd0009'])
        self.assertNotIn('member_id', self.posts[0]['items'][0])
        self.assertEqual(self.posts[0]['items'][1]['member_id'], 'd0010')
        after = {node['id']: node for node in ReviewEngine(self.runs[DALEN]).view(P41)['nodes']}
        self.assertEqual(after['d0010']['text'], new_member)
        self.assertEqual(len(web._events(self.runs[DALEN], P41)), before['revision'] + 1)
        self.assertEqual(self.errors, [])


if __name__ == '__main__':
    unittest.main()
