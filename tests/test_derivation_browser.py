"""Run with Playwright + installed Chrome. All checks are read-only on fixture copies."""
import unittest

import test_h3_review_followup as followup
from test_h3_review_followup import FollowupFixture, P41, expect, sync_playwright
from sciencepdf.pipeline.v4 import web


@unittest.skipIf(sync_playwright is None, 'Optional: Playwright and Chrome')
class DerivationChrome(FollowupFixture):
    browser_page = followup.FollowupChrome.browser_page

    def test_reported_regions_in_real_review_and_renderer(self):
        page = self.browser_page()
        page.locator('#pr-page').select_option(P41)
        page.wait_for_function('() => prReady && pr.page === "p000041"')
        for node, box, bars in [('d0004',[548,131,575,202],0),('d0007',[127,194,172,291],1)]:
            card=page.locator(f'.pr-card[data-id="{node}"]')
            card.locator('.pr-title').click()
            expect(card.locator('.pr-candidate-status')).not_to_contain_text('werden gesucht')
            expect(card.locator('.warn')).to_contain_text('Bruchnotation im Ableitungskontext')
            svg=page.locator('#pr-svg')
            svg.evaluate('(e)=>e.scrollIntoView({block:"start"})')
            coords=svg.evaluate('''(e,b)=>{
                const m=e.getScreenCTM();return [[b[0],b[1]],[b[2],b[3]]].map(([x,y])=>{const p=new DOMPoint(x,y).matrixTransform(m);return [p.x+.1,p.y+.1]});
            }''',box)
            page.mouse.move(*coords[0]);page.mouse.down();page.mouse.move(*coords[1],steps=4);page.mouse.up()
            expect(page.locator('#pr-source')).to_contain_text('Manueller Entwurf')
            with page.expect_response('**/api/derivation-layout') as result:
                card.get_by_role('button',name='Ableitungsstruktur prüfen').click()
            self.assertEqual(result.value.status,200,result.value.text())
            panel=card.locator('.pr-layout')
            expect(panel).to_contain_text('nicht freigegeben')
            expect(panel.locator('.math-script')).to_have_text('𝒟')
            expect(panel.locator('.math-stack-row')).to_have_count(3)
            expect(panel.locator('.math-inference')).to_have_count(bars)
            expect(panel.locator('svg line')).to_have_count(bars)
            if bars:
                expect(panel.locator('.math-conclusion')).to_have_text('σ')
            self.assertEqual(web._events(self.run,P41),[])
        self.assertEqual(page.evaluate(r"""() => renderForEditor({kind:'paragraph',text:'Ratio $\\frac{1}{2}$'}).querySelectorAll('.frac').length"""),1)
        self.assertEqual(page.evaluate(r"""() => renderForEditor({kind:'paragraph',text:'Bad $\\infer{A}{B}$'}).querySelectorAll('.math.bad').length"""),1)
        self.assertEqual(self.errors,[])
