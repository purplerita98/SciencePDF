"""Dogfood/TDD: Review-Layout zentriert, mit Aussenabstand und kleineren Karten.

Der Review-Shell darf auf breiten Fenstern nicht links kleben oder 95 % der Flaeche
fuellen. Die Originalseite ist eine flache Karte wie die Einheitskarten; die fruehere
Meldungszeile unter dem Original ist entfernt (Meldungen leben in den Karten).
"""
import json
import unittest

from test_h3_q2f import PAGE, RUN, Q2FFixture
from test_h3_semantics_ui import Headless, chrome_binary


class ReviewLayout(Q2FFixture):
    def open(self, width, height=900):
        binary = chrome_binary()
        if not binary:
            self.skipTest('Chrome nicht installiert')
        try:
            browser = Headless(binary)
        except (OSError, RuntimeError) as exc:
            self.skipTest('Chrome nicht startbar: %s' % exc)
        self.addCleanup(browser.close)
        browser.cdp.call('Emulation.setDeviceMetricsOverride', width=width, height=height,
                         deviceScaleFactor=1, mobile=False)
        browser.goto('%s/?review=%s&page=%d' % (self.url, RUN, int(PAGE[1:])))
        browser.wait("typeof prReady!=='undefined'&&prReady===true && "
                     "document.querySelectorAll('.pr-card').length>0", label='Seitenreview geladen')
        return browser

    def rects(self, browser):
        return json.loads(browser.cdp.js("""(() => {
          const box = s => { const e = document.querySelector(s); if (!e) return null;
            const r = e.getBoundingClientRect();
            return {x: r.x, y: r.y, w: r.width, h: r.height}; };
          return JSON.stringify({vw: innerWidth, vh: innerHeight,
            review: box('#page-review'), split: box('.pr-split'),
            original: box('#pr-original'), side: box('#pr-side'), card: box('.pr-card'),
            messages: !!document.querySelector('#pr-messages'),
            status: !!document.querySelector('#pr-status'),
            originalBg: getComputedStyle(document.querySelector('#pr-original')).backgroundColor,
            cardBg: getComputedStyle(document.querySelector('.pr-card')).backgroundColor,
            originalRadius: getComputedStyle(document.querySelector('#pr-original')).borderRadius,
            originalBorderRight: getComputedStyle(document.querySelector('#pr-original')).borderRightWidth});
        })()"""))

    def test_wide_viewport_uses_gutter_instead_of_scaling_shell_down(self):
        # Kein starkes Herunterskalieren der UI: die Arbeit flaechig bleibt gross,
        # aber ein grosszuegiger Aussenabstand zu den Fensterraendern schafft Luft.
        browser = self.open(2200)
        data = self.rects(browser)
        review = data['review']
        self.assertGreaterEqual(review['w'], 1850, data)
        self.assertGreaterEqual(review['x'], 100, data)
        right = data['vw'] - review['x'] - review['w']
        self.assertGreaterEqual(right, 100, data)
        self.assertLessEqual(abs(review['x'] - right), 2, 'Review-Shell muss zentriert sein: %r' % data)
        self.assertGreaterEqual(data['card']['w'], 700, 'Karten bleiben in normaler Groesse: %r' % data)

    def test_1440_viewport_keeps_outer_gutter_and_card_scale(self):
        browser = self.open(1440)
        data = self.rects(browser)
        review = data['review']
        self.assertGreaterEqual(review['w'], 1200, data)
        self.assertGreaterEqual(review['x'], 80, data)
        self.assertGreaterEqual(data['vw'] - review['x'] - review['w'], 80, data)
        self.assertLessEqual(data['card']['w'], 560, data)
        self.assertLess(data['card']['w'], data['side']['w'])

    def test_header_is_an_inset_card_with_navigation_cards(self):
        browser = self.open(1440)
        data = json.loads(browser.cdp.js("""(() => {
          const cs = s => { const e = document.querySelector(s); return e ? getComputedStyle(e) : null; };
          const box = s => { const e = document.querySelector(s); if (!e) return null;
            const r = e.getBoundingClientRect(); return {x: r.x, y: r.y, w: r.width, h: r.height}; };
          const head = document.querySelector('.app-top');
          const tabs = [...document.querySelectorAll('.app-tabs [role=tab]')].map(e => {
            const r = e.getBoundingClientRect(), s = getComputedStyle(e);
            return {text: e.innerText.trim().slice(0, 20), x: r.x, w: r.width, h: r.height,
                    bg: s.backgroundColor, radius: s.borderTopLeftRadius, selected: e.getAttribute('aria-selected')}; });
          const hs = getComputedStyle(head);
          const toolbar = cs('.pr-toolbar'), status = cs('.pr-statusline');
          return JSON.stringify({vw: innerWidth, head: box('.app-top'),
            headBg: hs.backgroundColor, headRadius: hs.borderTopLeftRadius,
            headBorderBottom: hs.borderBottomWidth, headBorderTop: hs.borderTopWidth,
            tabs, toolbarRadius: toolbar.borderTopLeftRadius,
            toolbarBorderBottom: toolbar.borderBottomWidth, toolbarBg: toolbar.backgroundColor,
            statusBorderBottom: status.borderBottomWidth, statusBg: status.backgroundColor,
            cardBg: getComputedStyle(document.querySelector('.pr-card')).backgroundColor,
            canvasBg: getComputedStyle(document.body).backgroundColor});
        })()"""))
        head = data['head']
        self.assertGreaterEqual(head['x'], 70, data)
        self.assertLessEqual(head['x'] + head['w'], data['vw'] - 70, data)
        self.assertGreaterEqual(float(data['headRadius'].replace('px', '')), 10, data)
        self.assertEqual(data['headBorderBottom'], '0px', data)
        self.assertEqual(data['headBorderTop'], '0px', data)
        self.assertEqual(data['headBg'], data['cardBg'], data)
        self.assertGreaterEqual(len(data['tabs']), 4, data)
        for tab in data['tabs']:
            self.assertGreaterEqual(float(tab['radius'].replace('px', '')), 8, data)
            self.assertGreaterEqual(tab['h'], 40, data)
            self.assertNotEqual(tab['bg'], data['headBg'], 'Navigationseintraege sind eigene Karten: %r' % data)
        gaps = [data['tabs'][i + 1]['x'] - (data['tabs'][i]['x'] + data['tabs'][i]['w'])
                for i in range(len(data['tabs']) - 1)]
        self.assertTrue(all(g >= 6 for g in gaps), 'Navigationskarten brauchen Abstand: %r' % data)
        selected = [t for t in data['tabs'] if t['selected'] == 'true']
        self.assertTrue(selected, data)
        self.assertNotEqual(selected[0]['bg'], data['headBg'], data)
        self.assertGreaterEqual(float(data['toolbarRadius'].replace('px', '')), 10, data)
        self.assertEqual(data['toolbarBorderBottom'], '0px', data)
        self.assertEqual(data['toolbarBg'], data['cardBg'], data)
        self.assertEqual(data['statusBorderBottom'], '0px', data)
        self.assertIn(data['statusBg'], ('rgba(0, 0, 0, 0)', data['canvasBg']), data)

    def test_original_render_is_a_flat_card_without_messages_block(self):
        browser = self.open(1440)
        data = self.rects(browser)
        self.assertFalse(data['messages'], 'Meldungsblock unter dem Seitenrender muss weg sein')
        self.assertTrue(data['status'], 'sr-only Live-Status fuer globale Rueckmeldungen bleibt')
        self.assertEqual(data['originalBg'], data['cardBg'], data)
        self.assertGreaterEqual(float(data['originalRadius'].replace('px', '')), 10, data)
        self.assertEqual(data['originalBorderRight'], '0px', data)


if __name__ == '__main__':
    unittest.main()
