"""Exercise inline region selection against the same Q2F comparison API as diagnosis."""
import math
import unittest

import test_h3_review_followup as followup
from test_h3_review_followup import FollowupFixture, P41, P42, expect, sync_playwright
from test_h3_q2f import RUN
from sciencepdf.pipeline.v4 import web


@unittest.skipIf(sync_playwright is None, 'Optional: Playwright and Chrome')
class InlineCandidates(FollowupFixture):
    browser_page = followup.FollowupChrome.browser_page

    def test_empty_search_manual_fallback_and_late_old_page_response(self):
        page = self.browser_page()
        held = []
        page.route('**/api/compare?*node=d0008', lambda route: held.append((route, route.fetch())))
        page.locator('.pr-card[data-id="d0008"] button').first.click()
        for _ in range(30):
            if held:
                break
            page.wait_for_timeout(50)
        self.assertTrue(held)
        page.locator('#pr-page').select_option(P41)
        page.wait_for_function('() => prReady && pr.page === "p000041"')
        card = page.locator('.pr-card[data-id="d0003"]')
        card.locator('button').first.click()
        expect(card.locator('.pr-candidate-status')).to_contain_text('Keine geeigneten Regionsvorschläge')
        route, result = held[0]
        route.fulfill(response=result)
        expect(page.locator('.pr-candidate-option:visible')).to_have_count(0)
        expect(page.locator('#pr-batch')).to_be_disabled()
        manual = card.get_by_role('button', name='Manuell korrigieren')
        manual.click()
        expect(card.locator('.pr-candidate-status')).to_contain_text('Im Original')
        expect(page.locator('#pr-viewport')).to_be_focused()
        self.assertEqual(web._events(self.run, P41), [])
        self.assertEqual(self.errors, [])

    def test_fresh_response_cannot_enable_regions_from_an_older_review_revision(self):
        page = self.browser_page()
        with followup.patch('test_h3_q2f.PAGE', P42):
            self.edit('d0008','map',bbox=[20,20,200,200],reason='Concurrent change in temporary fixture')
        card = page.locator('.pr-card[data-id="d0008"]')
        card.locator('button').first.click()
        expect(page.locator('#pr-status')).to_contain_text('Reviewstand geändert')
        expect(card.get_by_role('button', name='Region übernehmen')).to_be_disabled()
        expect(page.locator('#pr-batch')).to_be_disabled()
        expect(card.locator('.pr-candidate-option')).to_have_count(0)
        card.get_by_role('button',name='Gliederung').click()
        card.get_by_role('button',name='Speichern (keine Freigabe)').click()
        expect(card.locator('.pr-feedback')).to_contain_text('Nicht gespeichert: Seite zuerst neu laden')
        self.assertEqual(len(web._events(self.run, P42)), 1)
        self.assertEqual(self.errors, [])

    def test_ranked_candidates_in_card_and_explicit_map_only(self):
        page = self.browser_page()
        posts = []
        page.on('request', lambda r: posts.append(r.url) if r.method == 'POST' else None)
        compare = self.get('/api/compare', P42, 'd0008')['candidates']
        self.assertGreater(len(compare), 1)
        card = page.locator('.pr-card[data-id="d0008"]')
        card.locator('button').first.click()
        options = card.get_by_role('button', name='Kandidat', exact=False)
        expect(options.first).to_have_attribute('aria-pressed', 'true')
        expect(options.first).to_contain_text('1,000')
        expect(card.locator('.pr-crop')).to_be_visible()
        expect(card.locator('.pr-candidate-content')).to_contain_text(compare[0]['source_text'].splitlines()[0])
        self.assertEqual(posts, [])
        self.assertEqual(web._events(self.run, P42), [])

        def rectangle():
            return page.locator('#pr-svg rect').evaluate('(r)=>{const b=r.getBBox();return [b.x,b.y,b.x+b.width,b.y+b.height]}')

        def pixels(candidate):
            x,y,r,b = candidate['bbox']
            return [math.floor(x),math.floor(y),math.ceil(r),math.ceil(b)]

        self.assertEqual(rectangle(), pixels(compare[0]))
        alternate = next(i for i, c in enumerate(compare) if len(c['ids']) > 1)
        options.nth(alternate).click()
        expect(options.nth(alternate)).to_have_attribute('aria-pressed', 'true')
        expect(options.nth(alternate)).to_contain_text('Mehrblock')
        self.assertEqual(rectangle(), pixels(compare[alternate]))
        self.assertEqual(posts, [])
        expect(card.locator('.pr-checked')).to_be_disabled()
        page.locator('#pr-actor').fill('Test Regionsübernahme')
        card.get_by_role('button', name='Region übernehmen').click()
        expect(card.locator('.pr-feedback')).to_contain_text('Region gespeichert – keine Freigabe')
        event, = web._events(self.run, P42)
        self.assertEqual((event['operation'], event['bbox']), ('map', pixels(compare[alternate])))
        self.assertEqual(len(posts), 1)
        self.assertTrue(posts[0].endswith('/api/page-edit'))
        expect(page.locator('#pr-source')).to_contain_text('Gespeicherte Region')
        expect(card.locator('.pr-checked')).not_to_be_checked()
        expect(page.locator('#pr-batch')).to_be_disabled()
        expect(card.get_by_role('button', name='Gliederung')).to_be_visible()
        self.assertEqual(self.errors, [])
