"""Optional real Chrome regression: install playwright and use existing Chrome channel."""
import unittest

try:
    from playwright.sync_api import expect, sync_playwright
except ImportError:
    sync_playwright = None

from test_h3_q2f import PAGE, RUN, Q2FFixture
from sciencepdf.pipeline.v4 import page_timing, web


@unittest.skipIf(sync_playwright is None, 'Playwright optional; run with Chrome installed')
class Q2FBrowser(Q2FFixture):
    def test_original_zoom_drag_and_measured_save_without_approval(self):
        with sync_playwright() as pw, pw.chromium.launch(channel='chrome', headless=True) as browser:
            page = browser.new_page(viewport={'width':1440,'height':960})
            errors = []
            page.on('pageerror', lambda exc: errors.append(str(exc)))
            page.clock.install()
            page.goto(f'{self.url}/?review={RUN}&page={int(PAGE[1:])}')
            expect(page.locator('#pr-progress')).to_contain_text('PDF-Seite 14')
            page.wait_for_function('() => prReady')
            self.assertFalse(page.locator('.pr-checked:checked').count())
            card = page.locator('.pr-card[data-id="d0002"]')
            badge = card.locator('.pr-state')
            expect(badge).to_have_text('Ungeprüft')
            expect(badge).to_have_css('color','rgb(160, 32, 32)')
            card.locator('button').first.click()
            page.locator('#pr-zoom-in').click()
            expect(page.locator('#pr-zoom')).to_have_text('125 %')
            svg = page.locator('#pr-svg')
            page.locator('#pr-viewport').evaluate('(e) => {e.scrollLeft=0;e.scrollTop=0}')
            bounds = svg.bounding_box()
            page.mouse.move(bounds['x'] + 50,bounds['y'] + 60)
            page.mouse.down()
            page.mouse.move(bounds['x'] + 180,bounds['y'] + 135,steps=5)
            page.mouse.up()
            expect(page.locator('#pr-source')).to_contain_text('Manueller Entwurf')
            expect(badge).to_have_text('Ungeprüft')
            expect(card.locator('canvas')).to_be_visible()
            rect = svg.locator('rect')
            bbox = rect.evaluate('(r) => {const b=r.getBBox();return [b.x,b.y,b.x+b.width,b.y+b.height]}')
            page.locator('#pr-zoom-fit').click()
            self.assertEqual(rect.evaluate('(r) => {const b=r.getBBox();return [b.x,b.y,b.x+b.width,b.y+b.height]}'),bbox)
            page.locator('#pr-actor').fill('Isolated browser test')
            card.locator('.pr-checked').check()
            page.locator('#pr-batch').click()
            expect(page.locator('#pr-confirm-items canvas')).to_be_visible()
            self.assertTrue(page.evaluate('''() => {
                const rect=id=>document.getElementById(id).getBoundingClientRect();
                const box=rect('pr-dialog'), image=rect('pr-viewport'), msg=rect('pr-messages');
                return image.height>0 && box.top>=msg.bottom && msg.top>=image.bottom &&
                       Math.abs(box.left-image.left)<1 && box.bottom<=innerHeight;
            }'''))
            expect(page.locator('#pr-confirm-check')).not_to_be_checked()
            page.locator('#pr-confirm').click()
            expect(page.locator('#pr-dialog-status')).to_contain_text('ausdrücklich bestätigen')
            page.set_viewport_size({'width':440,'height':550})
            expect(page.locator('#pr-cancel')).to_be_in_viewport()
            page.keyboard.press('Escape')
            expect(page.locator('#pr-dialog')).not_to_be_visible()
            page.set_viewport_size({'width':1440,'height':960})
            self.assertEqual(web._events(self.run,PAGE),[])
            page.clock.fast_forward(75_000)
            card.get_by_role('button',name='Region speichern').click()
            expect(page.locator('#pr-status')).to_contain_text('keine Freigabe. Prüfzeit erfasst.')
            expect(badge).to_have_text('proposed · Vorschlag, NICHT freigegeben')
            expect(badge).to_have_css('color','rgb(118, 80, 0)')
            page.locator('.pr-card').last.evaluate('(e)=>e.scrollIntoView({block:"center"})')
            expect(page.locator('#pr-messages')).to_be_in_viewport(ratio=1)
            event, = web._events(self.run,PAGE)
            self.assertEqual((event['operation'],event['bbox']),('map',bbox))
            sample = page_timing.read(self.timing,RUN,PAGE,1,event)
            self.assertGreater(sample['active_ms'],0)
            self.assertGreaterEqual(sample['wall_ms']-sample['active_ms'],14_000)
            self.assertFalse(page.locator('.pr-checked:checked').count())
            page.wait_for_function('() => prReady')
            card.locator('.pr-checked').check()
            page.locator('#pr-batch').click()
            page.locator('#pr-confirm-actor').fill('Isolated browser test')
            page.locator('#pr-confirm-check').check()
            with page.expect_response('**/api/library') as refreshed, page.expect_response(
                    lambda r:r.url.endswith('/api/page-batch') and r.request.method=='POST') as saved:
                page.locator('#pr-confirm').click()
            refreshed.value.finished()
            self.assertEqual(saved.value.json()['timing'],'recorded')
            expect(page.locator('#pr-status')).to_contain_text('Persönliche Freigabe gespeichert. Prüfzeit erfasst.')
            expect(badge).to_have_text('Geprüft')
            expect(badge).to_have_css('color','rgb(23, 96, 58)')
            page.locator('#theme').select_option('dark')
            expect(badge).to_have_css('color','rgb(149, 227, 182)')
            mapping, approval = web._events(self.run,PAGE)
            self.assertEqual(approval['operation'],'approve_units')
            self.assertIsNotNone(page_timing.read(self.timing,RUN,PAGE,2,approval))
            self.assertEqual(errors,[])
