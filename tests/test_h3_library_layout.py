"""Dogfood/TDD: Bibliothek als zweispaltiges Kartenraster, Refresh in der Navbar."""
import json
import time
import unittest

from test_h3_q2f import PAGE, RUN, Q2FFixture
from test_h3_semantics_ui import Headless, chrome_binary


class LibraryLayout(Q2FFixture):
    def open_library(self, width=1440, height=900):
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
        browser.goto('%s/' % self.url)
        browser.wait("document.querySelectorAll('#books .book-card').length>0", label='Bibliothek geladen')
        browser.cdp.js("document.getElementById('tab-library').click(); true")
        time.sleep(0.3)
        return browser

    def library_metrics(self, browser):
        return json.loads(browser.cdp.js("""(() => {
          const box = e => { if (!e) return null; const r = e.getBoundingClientRect();
            return {x: r.x, y: r.y, w: r.width, h: r.height}; };
          const cs = s => { const e = document.querySelector(s); return e ? getComputedStyle(e) : null; };
          const panel = document.querySelector('#library-panel');
          const books = document.querySelector('#books');
          const tab = document.querySelector('#tab-library');
          const refresh = document.querySelector('.app-top #refresh');
          const libRefresh = document.querySelector('#library-panel #refresh');
          const head = document.querySelector('#library-panel .library-head');
          const ps = getComputedStyle(panel), bs = getComputedStyle(books), rs = refresh ? getComputedStyle(refresh) : null;
          return JSON.stringify({vw: innerWidth,
            panel: box(panel), panelBg: ps.backgroundColor, panelBorder: ps.borderTopWidth,
            panelRadius: ps.borderTopLeftRadius, panelX: box(panel).x,
            tab: box(tab), books: box(books), cols: bs.gridTemplateColumns, display: bs.display,
            gap: bs.columnGap, rowGap: bs.rowGap, head: box(document.querySelector('.app-top')),
            headDisplay: head ? getComputedStyle(head).display : null,
            cards: [...document.querySelectorAll('#books .book-card')].map(e => {
              const r = e.getBoundingClientRect(), s = getComputedStyle(e);
              return {x: r.x, y: r.y, w: r.width, h: r.height, radius: s.borderTopLeftRadius,
                      bg: s.backgroundColor, border: s.borderTopWidth}; }),
            refresh: refresh ? {inNav: !!refresh.closest('.app-top'), box: box(refresh),
              aria: refresh.getAttribute('aria-label') || '', title: refresh.getAttribute('title') || '',
              radius: rs.borderTopLeftRadius, bg: rs.backgroundColor, h: box(refresh).h, w: box(refresh).w} : null,
            refreshInLibrary: !!libRefresh});
        })()"""))

    def test_library_cards_grid_scales_and_refresh_in_navbar(self):
        browser = self.open_library(1440)
        data = self.library_metrics(browser)
        self.assertIsNotNone(data['refresh'], 'Reload-Knopf fehlt in der Navbar: %r' % data)
        self.assertTrue(data['refresh']['inNav'], data)
        self.assertFalse(data['refreshInLibrary'], 'Aktualisieren-Knopf darf nicht mehr im Bibliothekspanel stehen: %r' % data)
        self.assertIn('Bibliothek aktualisieren', data['refresh']['aria'] + ' ' + data['refresh']['title'])
        self.assertGreaterEqual(data['refresh']['h'], 40, data)
        self.assertGreaterEqual(data['refresh']['w'], 40, data)
        panel, cards = data['panel'], data['cards']
        self.assertTrue(cards, data)
        self.assertGreaterEqual(panel['w'], 1100, 'Bibliothek nutzt die Shell-Breite: %r' % data)
        self.assertGreaterEqual(panel['x'], 70, data)
        self.assertLessEqual(panel['x'] + panel['w'], data['vw'] - 70, data)
        center = panel['x'] + panel['w'] / 2
        self.assertLessEqual(abs(center - data['vw'] / 2), 2, 'Bibliothek muss zentriert sein: %r' % data)
        self.assertIn(data['panelBorder'], ('0px',), data)
        self.assertIn(data['panelBg'], ('rgba(0, 0, 0, 0)', 'rgb(245, 245, 247)', 'rgb(10, 10, 11)'), data)
        self.assertEqual(data['headDisplay'], 'none', 'Doppelter Bibliothek-Kopf ueber den Karten muss weg: %r' % data)
        self.assertEqual(data['display'], 'grid', data)
        tracks = data['cols'].split()
        self.assertEqual(len(tracks), 3, 'Auf 1440 px stehen drei groessere Buecher nebeneinander: %r' % data)
        self.assertTrue(all(float(t.replace('px', '')) >= 380 for t in tracks), data)
        self.assertLessEqual(cards[0]['w'], min(float(t.replace('px', '')) for t in tracks) + 1,
                             'Karte darf nur eine Spalte fuellen: %r' % data)
        self.assertGreaterEqual(float(data['gap'].replace('px', '')), 24, data)
        self.assertGreaterEqual(float(data['rowGap'].replace('px', '')), 24, data)
        self.assertGreaterEqual(float(cards[0]['radius'].replace('px', '')), 10, data)
        self.assertEqual(cards[0]['border'], '0px', data)

    def test_library_column_count_scales_with_viewport(self):
        narrow = self.library_metrics(self.open_library(760, 900))
        self.assertEqual(narrow['display'], 'grid', narrow)
        self.assertEqual(len(narrow['cols'].split()), 2, 'Bei 760 px zwei Spalten: %r' % narrow)
        wide = self.library_metrics(self.open_library(2200, 900))
        self.assertEqual(wide['display'], 'grid', wide)
        tracks_wide = wide['cols'].split()
        self.assertEqual(len(tracks_wide), 4, 'Auch breit maximal vier Spalten (keine 6+ Karten): %r' % wide)
        self.assertTrue(all(float(t.replace('px', '')) >= 350 for t in tracks_wide), wide)
        self.assertLessEqual(wide['panel']['w'], 1522, 'Karten-Maximalbreite begrenzt das Raster: %r' % wide)
        center = wide['panel']['x'] + wide['panel']['w'] / 2
        self.assertLessEqual(abs(center - wide['vw'] / 2), 2, wide)

    def test_gap_below_header_and_between_cards_is_uniform(self):
        browser = self.open_library(1440)
        lib = json.loads(browser.cdp.js("""(() => {
          const h = document.querySelector('.app-top').getBoundingClientRect();
          const p = document.getElementById('library-panel').getBoundingClientRect();
          return JSON.stringify({gap: p.top - h.bottom, headBottom: h.bottom, panelTop: p.top});
        })()"""))
        self.assertGreaterEqual(lib['gap'], 23, 'Abstand Kopfkarte -> Inhalt zu klein: %r' % lib)
        self.assertLessEqual(lib['gap'], 33, 'Abstand Kopfkarte -> Inhalt zu gross: %r' % lib)
        browser.goto('%s/?review=%s&page=%d' % (self.url, RUN, int(PAGE[1:])))
        browser.wait("typeof prReady!=='undefined'&&prReady===true && !!document.querySelector('.pr-toolbar')",
                     label='Seitenreview geladen')
        rev = json.loads(browser.cdp.js("""(() => {
          const h = document.querySelector('.app-top').getBoundingClientRect();
          const t = document.querySelector('.pr-toolbar').getBoundingClientRect();
          return JSON.stringify({gap: t.top - h.bottom});
        })()"""))
        self.assertLessEqual(abs(rev['gap'] - lib['gap']), 1,
                             'Abstand unter der Kopfkarte muss in allen Tabs gleich sein: %r vs %r' % (lib, rev))



    def test_book_cards_get_equal_dynamic_height(self):
        browser = self.open_library(1440)
        initial = json.loads(browser.cdp.js("""(() => {
          const c = document.querySelector('#books .book-card');
          return JSON.stringify({h: c.getBoundingClientRect().height, fn: typeof equalizeBookCards});
        })()"""))
        self.assertEqual(initial['fn'], 'function', 'equalizeBookCards fehlt')
        before = json.loads(browser.cdp.js("""(() => {
          const holder = document.getElementById('books');
          const first = holder.querySelector('.book-card');
          const second = first.cloneNode(true);
          second.dataset.book = 'clone-tall';
          second.querySelector('.book-title h3').textContent = 'Ein sehr langes Buch mit vielen Zusatzzeilen';
          for (let i = 0; i < 10; i++) {
            const p = document.createElement('p');
            p.className = 'small';
            p.textContent = 'Zusaetzlicher Inhalt ' + (i + 1) + ' fuer den dynamischen Hoehenausgleich.';
            second.append(p);
          }
          holder.append(second);
          const natural = second.getBoundingClientRect().height;
          equalizeBookCards();
          return JSON.stringify({natural});
        })()"""))
        measured = json.loads(browser.cdp.js("""(() => {
          const cards = [...document.querySelectorAll('#books .book-card')];
          return JSON.stringify({
            heights: cards.map(c => Math.round(c.getBoundingClientRect().height)),
            xs: cards.map(c => Math.round(c.getBoundingClientRect().x)),
            ys: cards.map(c => Math.round(c.getBoundingClientRect().y))});
        })()"""))
        self.assertGreaterEqual(len(measured['heights']), 2, measured)
        self.assertLessEqual(max(measured['heights']) - min(measured['heights']), 2,
                             'Alle Buchkarten muessen gleich hoch sein: %r' % measured)
        self.assertGreater(measured['heights'][0], initial['h'], (initial, measured))
        self.assertGreaterEqual(measured['heights'][0], before['natural'] - 1, (before, measured))
        self.assertEqual(len(set(measured['xs'])), 2, 'Zwei Karten nebeneinander: %r' % measured)
        # Dynamisch nach Anzeige: schmaler Viewport -> eine Spalte, gleiche Hoehen.
        browser.cdp.call('Emulation.setDeviceMetricsOverride', width=760, height=900,
                         deviceScaleFactor=1, mobile=False)
        browser.cdp.js("window.dispatchEvent(new Event('resize')); true")
        browser.wait("""(() => {
          const cards = [...document.querySelectorAll('#books .book-card')];
          if (cards.length < 2) return false;
          const hs = cards.map(c => Math.round(c.getBoundingClientRect().height));
          const cols = getComputedStyle(document.getElementById('books')).gridTemplateColumns.split(' ').length;
          return Math.max(...hs) - Math.min(...hs) <= 2 && cols === 2;
        })()""", label='Buchkarten bei 760 px zweispaltig gleich hoch')

    def test_refresh_button_runs_loading_and_success_animation(self):
        browser = self.open_library(1440)
        data = json.loads(browser.cdp.js("""(() => {
          const b = document.getElementById('refresh');
          const label = b.querySelector('.refresh-label'), spin = b.querySelector('.refresh-spinner'),
                done = b.querySelector('.refresh-done');
          const initial = {text: label ? label.textContent.trim() : '', label: !!label,
            spinner: !!spin, done: !!done, loading: b.classList.contains('is-loading'),
            doneOn: b.classList.contains('is-done')};
          b.click();
          const after = {loading: b.classList.contains('is-loading'), busy: b.getAttribute('aria-busy'),
            labelDisplay: label ? getComputedStyle(label).display : null,
            spinnerDisplay: spin ? getComputedStyle(spin).display : null};
          return JSON.stringify({initial, after});
        })()"""))
        initial, after = data['initial'], data['after']
        self.assertIn('Aktualisieren', initial['text'], data)
        self.assertTrue(initial['label'] and initial['spinner'] and initial['done'], data)
        self.assertFalse(initial['loading'] or initial['doneOn'], data)
        self.assertTrue(after['loading'], data)
        self.assertEqual(after['busy'], 'true', data)
        self.assertEqual(after['labelDisplay'], 'none', data)
        self.assertNotEqual(after['spinnerDisplay'], 'none', data)
        browser.wait("document.getElementById('refresh').classList.contains('is-done')",
                     label='Abschlussanimation am Reload-Knopf')
        done = json.loads(browser.cdp.js("""(() => {
          const b = document.getElementById('refresh');
          const spin = b.querySelector('.refresh-spinner'), box = b.querySelector('.refresh-done');
          const circle = box ? box.querySelector('.pr-checkmark-circle') : null;
          return JSON.stringify({loading: b.classList.contains('is-loading'),
            done: b.classList.contains('is-done'),
            spinnerDisplay: spin ? getComputedStyle(spin).display : null,
            doneDisplay: box ? getComputedStyle(box).display : null,
            hasCheck: !!(box && box.querySelector('.pr-checkmark-check') && circle),
            animation: circle ? getComputedStyle(circle).animationName : ''});
        })()"""))
        self.assertFalse(done['loading'], done)
        self.assertTrue(done['done'], done)
        self.assertEqual(done['spinnerDisplay'], 'none', done)
        self.assertNotEqual(done['doneDisplay'], 'none', done)
        self.assertTrue(done['hasCheck'], done)
        self.assertIn('pr-draw-stroke', done['animation'], done)
        browser.wait("""(() => { const b = document.getElementById('refresh');
          return !b.classList.contains('is-loading') && !b.classList.contains('is-done'); })()""",
          label='Text kehrt zum Reload-Knopf zurueck')
        final = json.loads(browser.cdp.js("""(() => {
          const b = document.getElementById('refresh'), label = b.querySelector('.refresh-label');
          return JSON.stringify({text: label ? label.textContent.trim() : '',
            display: label ? getComputedStyle(label).display : null, busy: b.getAttribute('aria-busy')});
        })()"""))
        self.assertIn('Aktualisieren', final['text'], final)
        self.assertNotEqual(final['display'], 'none', final)
        self.assertIn(final['busy'], (None, 'false'), final)

if __name__ == '__main__':
    unittest.main()
