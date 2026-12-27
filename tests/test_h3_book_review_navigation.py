"""Dogfood/TDD: Der Einstieg 'Seitenreview öffnen' muss alle Laeufe eines Buchs umfassen.

Regression: Das Buchkarten-Quick-Review öffnete nur die neueste Arbeitskopie
(z. B. Seite 51-70); Seiten aus frueheren Laeufen (1-50) waren nur ueber die
Importierten-Seiten-Auswahl erreichbar. Der Seitenwaehler muss alle reviewbaren
Seiten des Buchs zeigen und beim Seitenwechsel automatisch die passende
Arbeitskopie laden.
"""
import json
import shutil
import unittest

from test_h3_q2f import FIXTURE, RUN, Q2FFixture
from test_h3_semantics_ui import Headless, chrome_binary

RUN2 = 'f' * 32
PAGE_FIRST = 'p000014'
PAGE_LATER = 'p000015'


class BookReviewNavigation(Q2FFixture):
    def setUp(self):
        super().setUp()
        # Zweiter, neuerer Lauf desselben Buchs mit einer anderen Seite.
        run2 = self.run.parent / RUN2
        run2.mkdir()
        shutil.copy2(FIXTURE / 'document.json', run2)
        shutil.copytree(FIXTURE / PAGE_LATER, run2 / PAGE_LATER)
        jobdir = self.root / 'jobs' / 'job-f'
        jobdir.mkdir(parents=True)
        doc = json.loads((FIXTURE / 'document.json').read_text(encoding='utf-8'))
        jobdir.joinpath('job.json').write_text(json.dumps({
            'id': 'job-f', 'run_id': RUN2, 'pdf': doc.get('pdf') or 'C:/Buch.pdf',
            'status': 'ready', 'started_ns': 10 ** 19, 'finished_ns': 10 ** 19,
            'requested': '15', 'pages': '15', 'page_states': {'15': {'status': 'imported'}},
        }), encoding='utf-8')
        binary = chrome_binary()
        if not binary:
            self.skipTest('Chrome nicht installiert')
        try:
            self.browser = Headless(binary)
        except (OSError, RuntimeError) as exc:
            self.skipTest('Chrome nicht startbar: %s' % exc)
        self.addCleanup(self.browser.close)
        self.browser.cdp.call('Emulation.setDeviceMetricsOverride', width=1440, height=900,
                              deviceScaleFactor=1, mobile=False)
        self.browser.goto('%s/' % self.url)
        self.browser.wait("document.querySelectorAll('#books .book-card').length>0", label='Bibliothek geladen')
        self.browser.cdp.js("document.getElementById('tab-library').click(); true")

    def state(self):
        return json.loads(self.browser.cdp.js("""(() => JSON.stringify({
          page: typeof pr !== 'undefined' && pr ? pr.page : null,
          run: typeof pr !== 'undefined' && pr && pr.entry ? pr.entry.run_id : null,
          pages: typeof pr !== 'undefined' && pr && pr.pages ? pr.pages : [],
          options: [...document.querySelectorAll('#pr-page option')].map(o => o.value),
          entry: typeof activeEntry !== 'undefined' && activeEntry ? activeEntry.run_id : null,
        }))()"""))

    def test_quick_review_opens_first_page_and_switches_across_runs(self):
        clicked = self.browser.cdp.js("""(() => {
          const quick = document.querySelector('#books .book-card .book-quick');
          const btn = [...quick.querySelectorAll('button')].find(b => b.textContent === 'Seitenreview öffnen');
          if (!btn) return false;
          btn.click(); return true;
        })()""")
        self.assertTrue(clicked)
        self.browser.wait("typeof prReady!=='undefined'&&prReady===true&&pr&&pr.page==='%s'&&!prBusy"
                          % PAGE_FIRST, label='Erstes Buch-Review geoeffnet')
        first = self.state()
        self.assertEqual(first['page'], PAGE_FIRST, first)
        self.assertEqual(first['run'], RUN, first)
        self.assertEqual(first['entry'], RUN, first)
        self.assertEqual(first['options'], [PAGE_FIRST, PAGE_LATER], first)
        self.assertEqual(first['pages'], [PAGE_FIRST, PAGE_LATER], first)

        # Naechste Seite liegt in einer anderen Arbeitskopie und wird automatisch geladen.
        self.browser.cdp.js("document.getElementById('pr-next').click(); true")
        self.browser.wait("typeof prReady!=='undefined'&&prReady===true&&pr&&pr.page==='%s'&&!prBusy"
                          % PAGE_LATER, label='Seite aus zweitem Lauf geladen')
        later = self.state()
        self.assertEqual(later['page'], PAGE_LATER, later)
        self.assertEqual(later['run'], RUN2, later)
        self.assertEqual(later['entry'], RUN2, later)
        self.assertEqual(later['options'], [PAGE_FIRST, PAGE_LATER], later)

        # Zurueck ueber den Waehler in den ersten Lauf.
        self.browser.cdp.js("""(() => { const s=document.getElementById('pr-page');
          s.value='%s'; s.dispatchEvent(new Event('change',{bubbles:true})); return true; })()""" % PAGE_FIRST)
        self.browser.wait("typeof prReady!=='undefined'&&prReady===true&&pr&&pr.page==='%s'&&!prBusy"
                          % PAGE_FIRST, label='Zurueck in ersten Lauf')
        back = self.state()
        self.assertEqual(back['run'], RUN, back)
        self.assertEqual(back['options'], [PAGE_FIRST, PAGE_LATER], back)


if __name__ == '__main__':
    unittest.main()
