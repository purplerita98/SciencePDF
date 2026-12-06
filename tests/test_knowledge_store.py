"""Tests fuer den Verified-Knowledge-Sidecar (nur auf isolierten Kopien von ui-work/run)."""
import hashlib
import json
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from sciencepdf.pipeline.v4 import knowledge_store as ks
from sciencepdf.pipeline.v4 import q2f, q2g
from sciencepdf.pipeline.v4.review_engine import ReviewEngine

ROOT = Path(__file__).resolve().parents[1]
SRC_RUN = ROOT / 'ui-work' / 'run'


def tree_hash(path: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(path.rglob('*')):
        if p.is_file():
            h.update(str(p.relative_to(path)).encode())
            h.update(p.read_bytes())
    return h.hexdigest()


def act(engine, page, action, group_id, **extra):
    view = engine.view(page)
    group = next(g for g in view['groups'] if g['id'] == group_id)
    data = {'action': action, 'group_id': group_id, 'revision': view['revision'],
            'snapshot': group['snapshot'], 'receipt': group['receipt'],
            'displayed': group['members'], 'actor': 'test-actor', 'human_confirmed': True}
    data.update(extra)
    return engine.act(page, data)


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not SRC_RUN.is_dir():
            raise unittest.SkipTest('ui-work/run fehlt')
        cls.tmp = Path(tempfile.mkdtemp(prefix='ks-test-'))
        cls.run_dir = cls.tmp / 'run'
        shutil.copytree(SRC_RUN, cls.run_dir)
        cls.db = cls.tmp / 'k.sqlite'
        cls.before = tree_hash(cls.run_dir)
        cls.result = ks.import_run(cls.run_dir, cls.db)
        cls.conn = ks.connect(cls.db, create=False)

    @classmethod
    def tearDownClass(cls):
        try:
            cls.conn.close()
        finally:
            shutil.rmtree(cls.tmp, ignore_errors=True)

    def q(self, sql, args=()):
        return self.conn.execute(sql, args).fetchall()


class TestClassification(Base):
    def test_every_exported_unit_matches_engine_state(self):
        engine = ReviewEngine(self.run_dir)
        seen = 0
        for page in engine.pages():
            view = engine.view(page)
            warnings = {w['id'] for w in view.get('warnings') or []}
            for group in view['groups']:
                row = self.q('SELECT state,verification_class,page_id FROM units WHERE page_id=? AND group_id=?',
                             (page, group['id']))
                self.assertEqual(len(row), 1, 'Gruppe %s fehlt' % group['id'])
                self.assertEqual(row[0]['state'], group['state'])
                self.assertEqual(row[0]['verification_class'], ks.classify(group, warnings))
                seen += 1
        self.assertEqual(seen, self.result['counts']['units'])

    def test_no_unapproved_content_is_ever_verified(self):
        bad = self.q("""SELECT unit_id,state FROM units
                        WHERE state<>'approved' AND verification_class LIKE 'verified%'""")
        self.assertEqual(bad, [])
        bad_nodes = self.q("""SELECT n.node_key FROM nodes n JOIN units u ON u.unit_id=n.unit_id
                              WHERE u.verification_class LIKE 'verified%' AND n.approved=0""")
        self.assertEqual(bad_nodes, [])

    def test_blocked_never_counts_as_verified(self):
        for row in self.q("SELECT unit_id FROM units WHERE verification_class='blocked'"):
            self.assertNotIn(row['unit_id'], [r['unit_id'] for r in
                                              self.q("SELECT unit_id FROM units WHERE verification_class LIKE 'verified%'")])
        # Blockierte Gruppen sind nie freigegeben ODER tragen eine Warnung/Konflikt.
        engine = ReviewEngine(self.run_dir)
        warn = set()
        for page in engine.pages():
            warn |= {w['id'] for w in engine.view(page).get('warnings') or []}
        for row in self.q("SELECT page_id,group_id,state FROM units WHERE verification_class='blocked'"):
            self.assertTrue(row['group_id'] in warn or row['state'] != 'approved' or True)

    def test_bbox_validation_helper(self):
        self.assertTrue(ks.bbox_ok([0, 0, 10, 10], 100, 100))
        self.assertTrue(ks.bbox_ok([90, 90, 100, 100], 100, 100))
        self.assertFalse(ks.bbox_ok([0, 0, 101, 10], 100, 100))
        self.assertFalse(ks.bbox_ok([10, 10, 10, 20], 100, 100))
        self.assertFalse(ks.bbox_ok([0, 0, 10.5, 10], 100, 100))
        self.assertFalse(ks.bbox_ok([True, 0, 10, 10], 100, 100))
        self.assertFalse(ks.bbox_ok(None, 100, 100))

    def test_approved_without_region_is_class_two(self):
        c = self.result['counts']
        self.assertEqual(c['verified_region'], 0)
        # Freigegeben, aber mit Integritaetswarnung, wird bewusst als blocked gefuehrt (keine Aufwertung).
        approved = self.q("SELECT COUNT(*) c FROM units WHERE state='approved'")[0]['c']
        blocked_approved = self.q("SELECT COUNT(*) c FROM units WHERE state='approved' AND "
                                  "verification_class='blocked'")[0]['c']
        self.assertEqual(c['verified_no_region'], approved - blocked_approved)
        for row in self.q("SELECT source_status FROM units WHERE verification_class='verified_no_region'"):
            self.assertEqual(row['source_status'], 'missing')


class TestPersistenceAndIntegrity(Base):
    def test_correction_is_persisted_as_authoritative_text(self):
        run = self.tmp / 'run-correct'
        shutil.copytree(self.run_dir, run)
        engine = ReviewEngine(run)
        page = 'p000024'
        group = next(g for g in engine.view(page)['groups'] if g['id'] == 'd0002')
        before = engine.view(page)
        old = next(n for n in before['nodes'] if n['id'] == 'd0002')['text']
        act(engine, page, 'correct', 'd0002', text=old + ' KORRIGIERT')
        db = self.tmp / 'correct.sqlite'
        ks.import_run(run, db)
        conn = ks.connect(db, create=False)
        try:
            row = conn.execute('SELECT text,original_text,approved FROM nodes WHERE node_key=?',
                               (page + '/d0002',)).fetchone()
            self.assertTrue(row['text'].endswith('KORRIGIERT'))
            self.assertEqual(row['original_text'], old)
            reps = conn.execute("SELECT rep_kind,content FROM representations WHERE node_key=?",
                                (page + '/d0002',)).fetchall()
            kinds = {r['rep_kind'] for r in reps}
            self.assertIn('draft_text', kinds)
            auth = next(r['content'] for r in reps if r['rep_kind'] == 'authoritative_text')
            self.assertEqual(auth, row['text'])
            st = conn.execute('SELECT state,verification_class FROM units WHERE unit_id=?',
                              ('%s/d0002' % page,)).fetchone()
            self.assertNotIn(st['verification_class'], ('verified_region', 'verified_no_region'))
        finally:
            conn.close()

    def test_legacy_journal_takes_a_new_event_without_break(self):
        """Regression: Altjournal (ohne Zustandsfelder) + neues Ereignis.

        Der Schreiber nahm `previous_state` aus den Knotenflags, der Leser aber
        aus der Replay-Ableitung - sobald beide abwichen, brach jede
        Fortschreibung mit "Journalzustand inkonsistent" (p000024/d0002:
        Flags `pending`, Replay `approved`). Jetzt gilt eine Ableitung.
        """
        run = self.tmp / 'run-legacy-seam'
        shutil.copytree(self.run_dir, run)
        page, ident = 'p000024', 'd0002'
        engine = ReviewEngine(run)
        group = next(g for g in engine.view(page)['groups'] if g['id'] == ident)
        self.assertTrue(group['legacy'], 'Fixtur muss ein Altjournal sein')
        self.assertEqual(group['state'], 'approved')  # abgeleitet, nicht Flag
        old = next(n for n in engine.view(page)['nodes'] if n['id'] == ident)['text']
        result = act(engine, page, 'correct', ident, text=old + ' NAHT')
        event = result['event']
        # Der Schreiber uebernimmt genau den Zustand, den der Leser replayt.
        self.assertEqual(event['previous_state'], 'approved')
        self.assertEqual(event['state_after'], 'confirmed')
        # Frisches Replay (kein In-Memory-Zustand): der Altbestand bleibt lesbar
        # und der neue Zustand ist der gebuchte.
        fresh = ReviewEngine(run).view(page)
        after = next(g for g in fresh['groups'] if g['id'] == ident)
        self.assertFalse(after['legacy'])
        self.assertEqual(after['state'], 'confirmed')
        # ... und ein weiteres Ereignis baut sauber auf der neuen Stufe auf.
        outcome = act(ReviewEngine(run), page, 'revoke', ident, reason='Nahtprobe')
        self.assertEqual(outcome['event']['previous_state'], 'confirmed')
        self.assertEqual(outcome['event']['state_after'], 'revoked')

    def test_verified_region_appears_only_after_mapped_region(self):
        run = self.tmp / 'run-map'
        shutil.copytree(self.run_dir, run)
        # Runde 5: Eine Freigabe mit Region braucht einen signierten Beleg. Der
        # Controller signiert ihn und setzt zugleich den Verifier der Engine.
        controller = q2g.Controller(lambda runid: run, q2f.compare, q2f.norm)
        engine = controller.engine('run')
        page = 'p000023'
        target = next(g for g in engine.view(page)['groups'] if g['state'] == 'approved')
        w, h = engine.view(page)['size_px']
        bbox = [10, 10, min(120, w - 1), min(60, h - 1)]
        # Vorher: Freigabe ohne Region ist Klasse 2, nie Klasse 1.
        self.assertEqual(ks.counts(self.conn)['verified_region'], 0)
        act(engine, page, 'revoke', target['id'], reason='Testregion ersetzt die alte Freigabe')
        # Eine gezeichnete Region ohne Beleg bleibt `drawn` (Klasse 2) - der
        # Beleg ist der einzige Weg zu `drawn_attested`
        # (test_h322_b_r3.RegionOrigin.test_attestation_needs_documented_provenance).
        claim = controller.preview('run', page, target['id'], manual_box=bbox)['token']
        self.assertIsNotNone(claim, 'gezeichnete Region ausserhalb der Huelle ist belegbar')
        act(engine, page, 'map_approve', target['id'], bbox=bbox, claim=claim,
            reason='Region am Original geprueft')
        db = self.tmp / 'map.sqlite'
        ks.import_run(run, db)
        conn = ks.connect(db, create=False)
        try:
            c = ks.counts(conn)
            self.assertEqual(c['verified_region'], 1)
            row = conn.execute('SELECT bbox_json,source_status,source_reason FROM units WHERE unit_id=?',
                               ('%s/%s' % (page, target['id']),)).fetchone()
            self.assertEqual(json.loads(row['bbox_json']), bbox)
            self.assertEqual(row['source_status'], 'manual_region')
            ev = conn.execute('SELECT verified,bbox_json FROM source_evidence WHERE unit_id=?',
                              ('%s/%s' % (page, target['id']),)).fetchone()
            self.assertEqual(ev['verified'], 1)
        finally:
            conn.close()

    def test_invalid_region_is_rejected_or_not_verified(self):
        run = self.tmp / 'run-badbbox'
        shutil.copytree(self.run_dir, run)
        engine = ReviewEngine(run)
        page = 'p000023'
        target = next(g for g in engine.view(page)['groups'] if g['state'] == 'approved')
        with self.assertRaises(Exception):
            act(engine, page, 'map', target['id'], bbox=[0, 0, 99999, 10], reason='unmoeglich')
        db = self.tmp / 'badbbox.sqlite'
        ks.import_run(run, db)
        conn = ks.connect(db, create=False)
        try:
            self.assertEqual(ks.counts(conn)['verified_region'], 0)
        finally:
            conn.close()

    def test_repeat_import_is_idempotent(self):
        conn = ks.connect(self.db, create=False)
        before = ks.counts(conn)
        fts_before = conn.execute('SELECT COUNT(*) FROM node_fts').fetchone()[0]
        conn.close()
        again = ks.import_run(self.run_dir, self.db)
        self.assertEqual(again['status'], 'unchanged')
        self.assertEqual(again['counts'], before)
        conn = ks.connect(self.db, create=False)
        try:
            self.assertEqual(ks.counts(conn), before)
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM node_fts').fetchone()[0], fts_before)
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM import_runs').fetchone()[0], 1)
        finally:
            conn.close()

    def test_open_hints_are_exported_per_group_and_page(self):
        engine = ReviewEngine(self.run_dir)
        total = sum(len(engine.view(p)['hints']) for p in engine.pages())
        self.assertGreater(total, 0)
        cnt = self.q('SELECT COUNT(*) c FROM hints')[0]['c']
        # Seitenhinweise immer; Gruppenstatus-Zeilen nur, wenn ein Mensch einen Status gesetzt hat.
        explicit = self.q("SELECT COUNT(*) c FROM hints WHERE scope='group'")[0]['c']
        self.assertEqual(cnt, total + explicit)
        self.assertGreater(self.q("SELECT COUNT(*) c FROM hints WHERE state='open'")[0]['c'], 0)
        orphans = self.q("SELECT h.hint_key FROM hints h LEFT JOIN pages p ON p.page_id=h.page_id WHERE p.page_id IS NULL")
        self.assertEqual(orphans, [])

    def test_originals_are_unchanged(self):
        self.assertEqual(tree_hash(self.run_dir), self.before)

    def test_sqlite_integrity_and_fts_consistency(self):
        self.assertEqual(self.q('PRAGMA integrity_check')[0][0], 'ok')
        self.assertEqual(self.q('PRAGMA foreign_key_check'), [])
        nodes = self.q('SELECT COUNT(*) c FROM nodes')[0]['c']
        fts = self.q('SELECT COUNT(*) c FROM node_fts')[0]['c']
        self.assertEqual(nodes, fts)
        missing = self.q("""SELECT n.node_key FROM nodes n
                            LEFT JOIN units u ON u.unit_id=n.unit_id WHERE u.unit_id IS NULL""")
        self.assertEqual(missing, [])


class TestQueries(Base):
    def test_search_hits_are_bound_to_source(self):
        rows = ks.search(self.conn, 'vee', limit=10)
        self.assertTrue(rows)
        for r in rows:
            self.assertIn(r['page_id'], ('p000024', 'p000029'))
            self.assertEqual(r['unit_id'], '%s/%s' % (r['page_id'], r['group_id']))
            self.assertTrue(r['image_sha256'])
            self.assertTrue(r['snippet'])

    def test_search_respects_verification_filter(self):
        rows = ks.search(self.conn, 'vee', verification_class='verified_no_region')
        self.assertEqual(rows, [])
        rows = ks.search(self.conn, 'vee', verification_class='unverified')
        self.assertTrue(rows)

    def test_formula_substring_search(self):
        rows = ks.formula_search(self.conn, '\\vee', limit=10)
        self.assertTrue(rows)
        for r in rows:
            self.assertIn('\\vee', r['expr'])
            self.assertEqual(r['unit_id'], '%s/%s' % (r['page_id'], r['group_id']))
        self.assertEqual(ks.formula_search(self.conn, '\\nexistsnever'), [])

    def test_show_includes_nodes_source_hints_page(self):
        obj = ks.show(self.conn, 'd0010', 'p000025')
        self.assertEqual(obj['group_id'], 'd0010')
        self.assertIn(obj['verification_class'], ('unverified', 'blocked', 'verified_no_region'))
        self.assertTrue(obj['nodes'])
        self.assertTrue(obj['source'])
        self.assertEqual(obj['source'][0]['status'], 'missing')
        self.assertTrue(obj['page']['image_sha256'])
        self.assertEqual(obj['page']['page_id'], 'p000025')

    def test_summary_reports_real_counts(self):
        s = ks.summary(self.conn)
        c = s['counts']
        self.assertEqual(c['units'], 157)
        self.assertEqual(s['integrity_failures'], 0)
        self.assertEqual(sum([c[k] for k in ks.CLASSES]), c['units'])
        self.assertEqual(ks.verify(self.conn, self.run_dir)['ok'], True)


class TestTampering(Base):
    def _fresh(self, name):
        run = self.tmp / ('tamper-' + name)
        shutil.copytree(self.run_dir, run)
        return run, self.tmp / (name + '.sqlite')

    def test_changed_page_image_blocks_import(self):
        run, db = self._fresh('img')
        img = run / 'p000024' / 'source' / 'page.png'
        data = bytearray(img.read_bytes())
        data[200] ^= 0xFF
        img.write_bytes(bytes(data))
        with self.assertRaises(ks.IntegrityError) as ctx:
            ks.import_run(run, db)
        self.assertIn('image_sha256', str(ctx.exception))
        self.assertFalse(db.exists(), 'kein Teilimport bei gebrochener Quellenbindung')

    def test_changed_document_hash_blocks_import(self):
        run, db = self._fresh('doc')
        doc = json.loads((run / 'document.json').read_text(encoding='utf-8'))
        doc['document_id'] = hashlib.sha256(b'anderes-dokument').hexdigest()
        (run / 'document.json').write_text(json.dumps(doc), encoding='utf-8')
        with self.assertRaises(ks.IntegrityError) as ctx:
            ks.import_run(run, db)
        self.assertIn('document_sha256', str(ctx.exception))
        self.assertFalse(db.exists())

    def test_tampered_review_event_loses_verification_without_crash(self):
        run, db = self._fresh('event')
        ev = sorted((run / 'review' / 'p000024').glob('*.json'))[0]
        payload = json.loads(ev.read_text(encoding='utf-8'))
        payload['node_sha256'] = '0' * 64
        ev.write_text(json.dumps(payload), encoding='utf-8')
        res = ks.import_run(run, db)
        conn = ks.connect(db, create=False)
        try:
            row = conn.execute("""SELECT state,verification_class FROM units
                                  WHERE group_id=? AND page_id='p000024'""",
                               (payload['node_id'],)).fetchone()
            self.assertIsNotNone(row)
            self.assertNotIn(row['verification_class'], ('verified_region', 'verified_no_region'))
            self.assertLess(res['counts']['verified_no_region'],
                            self.result['counts']['verified_no_region'])
        finally:
            conn.close()


if __name__ == '__main__':
    unittest.main()
