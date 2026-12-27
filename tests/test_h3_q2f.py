import importlib.util
import json
from pathlib import Path
import shutil
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from unittest.mock import patch

from sciencepdf.pipeline.v4 import page_timing, q2e, q2f, web
from sciencepdf.pipeline.v4.page_review import region_candidates

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / 'ui-work/quality-q2f/review-runs/6bd42156694d431c9f6f72567b5bac55'
if not FIXTURE.is_dir():
    raise unittest.SkipTest('Fixture fehlt: %s (ui-work/ ist nicht versioniert)' % FIXTURE)
RUN, PAGE = 'e' * 32, 'p000014'
SAMPLE = dict(active_ms=1200, wall_ms=2000)
SPEC = importlib.util.spec_from_file_location('h3_metrics', ROOT / 'tools/h3_metrics.py')
METRICS = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(METRICS)


class Q2FFixture(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.run = self.root / 'review-runs' / RUN
        self.run.mkdir(parents=True)
        self.timing = self.root / 'review-timing'
        shutil.copy2(FIXTURE / 'document.json', self.run)
        shutil.copytree(FIXTURE / PAGE, self.run / PAGE)
        for key, value in dict(APP=self.root, RUNS=self.run.parent, JOBS=self.root/'jobs', STORES=self.root/'knowledge').items():
            self.enterContext(patch.object(q2f, key, value))
        server = q2f.LocalServer(('127.0.0.1', 0), q2f.Handler)
        server.app = q2f.App(server.server_port)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.url = 'http://' + server.app.host
        self.token = server.app.token

    def call(self, suffix, data=None):
        hdr = {'X-App-Token':self.token,'Origin':self.url,'Content-Type':'application/json'}
        with urlopen(Request(self.url+suffix, headers=hdr,
                             data=None if data is None else json.dumps(dict(run=RUN,page=PAGE,**data)).encode()), timeout=30) as resp:
            return json.load(resp)

    def fields(self, ident):
        v = self.call(f'/api/page-review?run={RUN}&page={PAGE}')
        g = next(u for u in v['units'] if u['id']==ident)
        return dict(group_id=ident, revision=v['revision'], snapshot=g['snapshot'],receipt=g['receipt'],displayed=g['members'])

    def claim(self, ident, bbox):
        """Signierter Vorschau-Beleg (Runde 5: Batch ohne Beleg ist keine Freigabe)."""
        preview = self.call('/api/q2g/preview', dict(node=ident, ids=None, manual_box=bbox))
        self.assertIsNotNone(preview['token'], preview['notice'])
        return preview['token']

    def batch(self, items, *, confirmed=True, timing=None):
        return self.call('/api/page-batch',dict(actor='Isolated test fixture',confirmed=confirmed,units=items,
                          **({'timing':timing} if timing is not None else {})))

    def edit(self, node, action, timing=None, **extra):
        return self.call('/api/page-edit',dict(data=dict(self.fields(node), action=action, actor='Isolated test fixture',
            human_confirmed=True,**extra), **({'timing':timing} if timing is not None else {})))


class Q2FTiming(Q2FFixture):
    def test_history_cohort_cas_and_revocation(self):
        # All simulated transactions land only in a temporary fixture copy.
        first = self.fields('d0002') | {'bbox':[20,20,100,60],
                                         'claim': self.claim('d0002', [20,20,100,60])}
        self.batch([first])  # Untimed approvals must not share a denominator with later timing.
        protected = self.run / 'review' / PAGE / '000000000001.json'
        before = protected.read_bytes()
        b = [self.fields('d0003') | {'bbox':[20,70,100,90], 'claim': self.claim('d0003',[20,70,100,90])},
             self.fields('d0004') | {'bbox':[20,95,100,125], 'claim': self.claim('d0004',[20,95,100,125])}]
        for attempt, status in [(lambda: self.batch(b,confirmed=False,timing=SAMPLE),400),
                                (lambda: self.batch(b,timing=dict(active_ms=True,wall_ms=2000)),400),
                                (lambda: self.batch([first],timing=SAMPLE),409)]:
            with self.assertRaises(HTTPError) as fail:
                attempt()
            self.assertEqual(fail.exception.code, status)
        self.assertFalse(self.timing.exists())
        self.assertEqual(self.batch(b,timing=SAMPLE)['timing'], 'recorded')
        with self.assertRaises(HTTPError):
            self.batch(b,timing=SAMPLE)
        self.assertEqual(len(list(self.timing.rglob('*.json'))),1)
        self.assertEqual(protected.read_bytes(), before)
        rev = METRICS.review_metrics(self.run,{PAGE:30},self.timing)
        self.assertEqual(rev['timed_operations'],1)
        self.assertEqual(rev['seconds_per_operation'],1.2)
        self.assertEqual(rev['seconds_per_unit'],0.6)
        self.assertEqual(rev['per_page'][0]['operations']['approvals'],1)
        self.assertEqual(rev['per_page'][0]['timed_unit_ids'],[PAGE+'/d0003',PAGE+'/d0004'])
        # Runde 4: jeder Widerruf nennt seinen Grund.
        self.edit('d0003','revoke',timing=SAMPLE,reason='Fixture: Freigabe widerrufen')
        pin = q2e.collect_checked(self.run)['content_sha256']
        rev = METRICS.review_metrics(self.run,{},self.timing)
        self.assertEqual(rev['per_page'][0]['timed_unit_ids'],[PAGE+'/d0004'])
        self.assertEqual(rev['seconds_per_unit'],2.4)
        path = page_timing.path_for(self.timing,RUN,PAGE,2)
        path.write_text(json.dumps(dict(json.loads(path.read_bytes()),event_sha256='0'*64)),encoding='utf8')
        self.assertIsNone(METRICS.review_metrics(self.run,{},self.timing)['seconds_per_unit'])
        self.assertEqual(q2e.collect_checked(self.run)['content_sha256'],pin)

    def test_untimed_reapproval_does_not_inherit_timed_credit(self):
        def group():
            bbox = [20,20,100,60]
            return self.fields('d0002') | {'bbox':bbox, 'claim': self.claim('d0002', bbox)}
        self.batch([group()],timing=SAMPLE)
        self.edit('d0002','revoke',reason='Fixture: erneut pruefen')
        self.batch([group()])
        report = METRICS.review_metrics(self.run,{PAGE:1},self.timing)
        self.assertEqual(report['timed_operations'],1)
        self.assertEqual(report['current_units_from_timed_batches'],0)
        self.assertIsNone(report['seconds_per_unit'])

    def test_sidecar_failure_reports_saved_mapping_only(self):
        with patch.object(q2f.page_timing,'record',side_effect=OSError('fixture disk failure')):
            r = self.edit('d0002','map',SAMPLE,bbox=[20,20,100,60],reason='Test mapping')
        self.assertEqual((r['revision'],r['timing']),(1,'failed'))
        self.assertEqual(web._events(self.run,PAGE)[0]['operation'],'map')
        self.assertFalse(self.timing.exists())
        self.assertFalse(any(u['verification_class']=='verified_region' for u in q2e.collect_checked(self.run)['units']))


class Q2FWritePatch(Q2FFixture):
    """Schreibantworten liefern einen Patch: Revision, frische Belege fuer alle Karten, frische Units."""

    def page(self):
        return self.call(f'/api/page-review?run={RUN}&page={PAGE}')

    def unit(self, view, ident):
        return next(u for u in view['units'] if u['id'] == ident)

    def test_batch_returns_patch_with_envelope_and_touched_unit(self):
        before = self.page()
        box = [20, 20, 100, 60]
        first = self.fields('d0002') | {'bbox': box, 'claim': self.claim('d0002', box)}
        result = self.batch([first])
        patch = result['patch']
        self.assertEqual(patch['revision'], result['revision'])
        self.assertFalse(patch['full_units'])
        self.assertEqual([u['id'] for u in patch['units']], ['d0002'])
        self.assertEqual(patch['units'][0]['state'], 'approved')
        env = {e['id']: e for e in patch['envelope']}
        old = self.unit(before, 'd0003')
        self.assertEqual(env['d0003']['revision'], patch['revision'])
        self.assertNotEqual(env['d0003']['snapshot'], old['snapshot'])
        self.assertNotEqual(env['d0003']['receipt'], old['receipt'])

    def test_envelope_token_allows_next_card_without_page_reload(self):
        before = self.page()
        box2, box3 = [20, 20, 100, 60], [20, 70, 100, 90]
        first = self.fields('d0002') | {'bbox': box2, 'claim': self.claim('d0002', box2)}
        r1 = self.batch([first])
        env3 = next(e for e in r1['patch']['envelope'] if e['id'] == 'd0003')
        u3 = self.unit(before, 'd0003')
        nxt = dict(group_id='d0003', revision=r1['patch']['revision'], snapshot=env3['snapshot'],
                   receipt=env3['receipt'], displayed=u3['members'], bbox=box3,
                   claim=self.claim('d0003', box3))
        r2 = self.batch([nxt])
        self.assertEqual(r2['revision'], r1['patch']['revision'] + 1)
        self.assertEqual(self.unit({'units': r2['patch']['units']}, 'd0003')['state'], 'approved')

    def test_stale_snapshot_without_envelope_is_rejected(self):
        before = self.page()
        box2, box3 = [20, 20, 100, 60], [20, 70, 100, 90]
        first = self.fields('d0002') | {'bbox': box2, 'claim': self.claim('d0002', box2)}
        self.batch([first])
        u3 = self.unit(before, 'd0003')
        stale = dict(group_id='d0003', revision=u3['revision'], snapshot=u3['snapshot'],
                     receipt=u3['receipt'], displayed=u3['members'], bbox=box3,
                     claim=self.claim('d0003', box3))
        with self.assertRaises(HTTPError) as fail:
            self.batch([stale])
        self.assertEqual(fail.exception.code, 409)

    def test_page_edit_returns_patch(self):
        box = [20, 20, 100, 60]
        r = self.edit('d0002', 'map', bbox=box, reason='Fixture: Patch nach map')
        patch = r['patch']
        self.assertEqual(patch['revision'], r['revision'])
        self.assertEqual([u['id'] for u in patch['units']], ['d0002'])
        self.assertEqual(patch['units'][0]['state'], 'proposed')
        self.assertIn('d0003', {e['id'] for e in patch['envelope']})

    def test_structural_edit_returns_complete_unit_list(self):
        before = self.page()
        known = {u['id'] for u in before['units']}
        r = self.edit('d0003', 'add_unit', text='Neue Einheit für den Patch-Test.')
        patch = r['patch']
        self.assertTrue(patch['full_units'])
        ids = [u['id'] for u in patch['units']]
        self.assertTrue(known <= set(ids))
        self.assertGreater(len(ids), len(known))


class ImportProtocolDeletion(Q2FFixture):
    """Importprotokoll loeschen: Auftrag + leere Arbeitskopie in den Papierkorb, echte Kopie bleibt."""

    def post(self, suffix, data):
        hdr = {'X-App-Token': self.token, 'Origin': self.url, 'Content-Type': 'application/json'}
        with urlopen(Request(self.url + suffix, headers=hdr, data=json.dumps(data).encode()), timeout=30) as resp:
            return json.load(resp)

    def library(self):
        with urlopen(Request(self.url + '/api/library', headers={'X-App-Token': self.token}), timeout=60) as resp:
            return json.load(resp)

    def protocol(self, ident, *, pages=False):
        folder = self.root / 'jobs' / ident
        folder.mkdir(parents=True, exist_ok=True)
        doc = json.loads((FIXTURE / 'document.json').read_text(encoding='utf-8'))
        job = dict(id=ident, run_id=ident, status='failed', pdf=doc.get('pdf'),
                   sha256=doc.get('document_id'), started_ns=1, pages='1',
                   page_states={'1': dict(status='failed', error='pepperOCR offline')})
        (folder / 'job.json').write_text(json.dumps(job), encoding='utf-8')
        (folder / 'import.log').write_text('Seite 1: offline\n', encoding='utf-8')
        copy = self.root / 'review-runs' / ident
        copy.mkdir()
        shutil.copy2(FIXTURE / 'document.json', copy / 'document.json')
        if pages:
            shutil.copytree(FIXTURE / PAGE, copy / PAGE)
        return folder, copy

    def test_page_less_copy_is_not_listed(self):
        stub = self.root / 'review-runs' / ('b' * 32)
        stub.mkdir()
        shutil.copy2(FIXTURE / 'document.json', stub / 'document.json')
        listed = {e['id'] for b in self.library()['books'] for e in b['entries']} | \
                 {e['id'] for e in self.library()['unassigned']}
        self.assertIn(RUN, listed, 'Die echte Arbeitskopie muss gelistet bleiben')
        self.assertNotIn(stub.name, listed, 'Seitenlose Arbeitskopie ist kein Bibliothekseintrag')

    def test_delete_moves_protocol_and_empty_copy_to_trash(self):
        ident = 'c' * 32
        self.protocol(ident)
        result = self.post('/api/job-delete', {'id': ident})
        self.assertTrue(result['empty_copy'])
        trash = next((self.root / 'jobs' / '.trash').iterdir())
        self.assertEqual(sorted(p.name for p in trash.iterdir()), ['import.log', 'job.json', 'review-copy'])
        self.assertFalse((self.root / 'jobs' / ident).exists())
        self.assertFalse((self.root / 'review-runs' / ident).exists())
        self.assertNotIn(ident, {e['id'] for b in self.library()['books'] for e in b['entries']})

    def test_copy_with_pages_survives_deletion(self):
        ident = 'd' * 32
        _, copy = self.protocol(ident, pages=True)
        result = self.post('/api/job-delete', {'id': ident})
        self.assertFalse(result['empty_copy'])
        self.assertTrue(copy.exists() and (copy / PAGE).is_dir(), 'Importierte Seiten bleiben erhalten')
        self.assertIn(ident, {e['id'] for b in self.library()['books'] for e in b['entries']})


class RegionProposals(unittest.TestCase):
    def test_multiline_unique_only_and_render_binding(self):
        sha='1'*64
        def row(i,b):
            return dict(block_id=i,bbox=b,page_ref=dict(render_sha256=sha),coordinate_space='render_px')
        view = dict(size_px=[100,100],image_sha256=sha,reviewable=True)
        control = dict(render_bound=True,geometry=[row('a',[5.2,10,80,25]),row('b',[6,30,70,41.1])],
            nodes=[dict(id='d',text='**Here is** a theorem. A proof follows.',kind='paragraph')])
        blocks = [dict(id='a',kind='text',text='Here is a theorem.'),dict(id='b',kind='text',text='A proof follows.')]
        source = dict(page=dict(render=dict(sha256=sha)),blocks=blocks)
        self.assertEqual(region_candidates(view,control,source),{'d':([5,10,80,42],'Eindeutige Originalzeilen')})
        self.assertEqual(region_candidates(view,control,dict(source,blocks=blocks*2)),{})
        self.assertEqual(region_candidates(dict(view,image_sha256='2'*64),control,source),{})
        self.assertEqual(region_candidates(dict(view,reviewable=False),control,source),{})
        self.assertEqual(region_candidates(view,dict(control,geometry=[row('a',[5,10,80,25]),
            dict(row('b',[6,30,70,41]),coordinate_space='pdfplumber_pt')]),source),{})
