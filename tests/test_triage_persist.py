"""Hermetische Tests fuer die Persistenz der Triage-Klasse ``auto_consistent``.

Alle Datenbanken und Runs entstehen in temporaeren Verzeichnissen; es werden keine
Fixture-Runs gelesen. Der Review-Zustand wird ueber einen minimalen Ersatz fuer die
Review-Engine eingespeist, damit die Schreibpfade von ``collect``/``import_pack``
trotzdem echt durchlaufen werden.
"""
import json
import shutil
import sqlite3
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path
from unittest import mock

from sciencepdf.pipeline.v4 import knowledge_store as ks
from sciencepdf.pipeline.v4 import review_engine

NOW = '2026-01-01T00:00:00+00:00'
DOC_ID = 'd' * 64

LEGACY_UNITS = """CREATE TABLE units(
  unit_id TEXT PRIMARY KEY, page_id TEXT NOT NULL REFERENCES pages(page_id),
  group_id TEXT NOT NULL, kind TEXT, structural INTEGER, relationship TEXT, conflict INTEGER,
  state TEXT NOT NULL, verification_class TEXT NOT NULL CHECK(verification_class IN
    ('verified_region','verified_no_region','unverified','blocked')),
  member_count INTEGER, revision INTEGER, renderable INTEGER, snapshot_sha256 TEXT,
  receipt_json TEXT, source_status TEXT, bbox_json TEXT, source_actor TEXT, source_reason TEXT,
  source_at TEXT, source_image_sha256 TEXT, source_scope TEXT, source_evidence TEXT,
  open_hint_count INTEGER NOT NULL DEFAULT 0, UNIQUE(page_id, group_id))"""
LEGACY_SCHEMA = """
PRAGMA foreign_keys=ON;
CREATE TABLE documents(
  document_id TEXT PRIMARY KEY, version TEXT, title TEXT, page_count INTEGER,
  pdf_path TEXT, document_sha256 TEXT NOT NULL, run_dir TEXT NOT NULL, imported_at TEXT NOT NULL);
CREATE TABLE pages(
  page_id TEXT PRIMARY KEY, document_id TEXT NOT NULL REFERENCES documents(document_id),
  physical INTEGER NOT NULL, size_w INTEGER, size_h INTEGER, image_sha256 TEXT,
  draft_sha256 TEXT, control_sha256 TEXT, snapshot_sha256 TEXT, revision INTEGER,
  reviewable INTEGER NOT NULL, image_rel TEXT);
{units};
CREATE TABLE nodes(
  node_key TEXT PRIMARY KEY, page_id TEXT NOT NULL REFERENCES pages(page_id),
  unit_id TEXT NOT NULL REFERENCES units(unit_id), node_id TEXT NOT NULL, kind TEXT,
  seq INTEGER, is_parent INTEGER, approved INTEGER, text TEXT NOT NULL,
  original_text TEXT, text_sha256 TEXT NOT NULL, node_sha256 TEXT, revision INTEGER);
CREATE INDEX idx_units_class ON units(verification_class);
""".format(units=LEGACY_UNITS)

LEGACY_UNIT_SQL = """INSERT INTO units(unit_id,page_id,group_id,kind,structural,relationship,
  conflict,state,verification_class,member_count,revision,renderable,snapshot_sha256,
  receipt_json,source_status,bbox_json,source_actor,source_reason,source_at,source_image_sha256,
  source_scope,source_evidence,open_hint_count)
  VALUES(:unit_id,:page_id,:group_id,'paragraph',0,NULL,0,'pending',:klass,1,1,1,'snap','{}',
  NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,0)"""


UNIT_SQL = """INSERT INTO units(unit_id,page_id,group_id,kind,structural,relationship,conflict,
  state,verification_class,member_count,revision,renderable,snapshot_sha256,receipt_json,
  source_status,bbox_json,source_actor,source_reason,source_at,source_image_sha256,source_scope,
  source_evidence,region_origin,attestation,region_attested,open_hint_count)
  VALUES(:unit_id,:page_id,:group_id,'paragraph',0,NULL,0,'pending',:klass,1,1,1,'snap','{}',
  NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,0,0)"""


class TempDirTest(unittest.TestCase):

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='triage-persist-'))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def new_db(self):
        return ks.connect(self.tmp / 'knowledge.sqlite')

    def seed_document(self, conn, page_id='p000001'):
        conn.execute('INSERT INTO documents VALUES(?,?,?,?,?,?,?,?)',
                     (DOC_ID, 'v1', 'Titel', 1, 'x.pdf', DOC_ID, str(self.tmp), NOW))
        conn.execute('INSERT INTO pages VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                     (page_id, DOC_ID, 1, 100, 100, None, None, None, None, 1, 1,
                      page_id + '/source/page.png'))


class NewDatabaseTest(TempDirTest):

    def test_new_database_accepts_auto_consistent_and_is_searchable(self):
        conn = self.new_db()
        conn.executescript(ks.SCHEMA)
        self.assertTrue(ks.has_triage_class(conn))
        self.seed_document(conn)
        conn.execute(UNIT_SQL, dict(unit_id='p000001/d0001', page_id='p000001',
                                    group_id='d0001', klass='auto_consistent'))
        conn.execute('INSERT INTO nodes VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
                     ('p000001/d0001', 'p000001', 'p000001/d0001', 'd0001', 'paragraph', 0, 1, 0,
                      'Die Eigenwerte sind reell.', None, 'h1', None, 1))
        conn.execute('INSERT INTO node_fts(node_key,text) VALUES(?,?)',
                     ('p000001/d0001', 'Die Eigenwerte sind reell.'))
        conn.commit()

        self.assertEqual(1, ks.counts(conn)['auto_consistent'])
        rows = ks.search(conn, 'Eigenwerte')
        self.assertEqual(1, len(rows))
        self.assertEqual('auto_consistent', rows[0]['verification_class'])

    def test_new_database_still_rejects_unknown_classes(self):
        conn = self.new_db()
        conn.executescript(ks.SCHEMA)
        self.seed_document(conn)
        with self.assertRaises(sqlite3.IntegrityError):
            conn.execute(UNIT_SQL, dict(unit_id='p000001/d0002', page_id='p000001',
                                        group_id='d0002', klass='verified'))

    def test_counts_cover_every_class(self):
        conn = self.new_db()
        conn.executescript(ks.SCHEMA)
        self.seed_document(conn)
        counts = ks.counts(conn)
        self.assertLessEqual(set(ks.CLASSES), set(counts))
        self.assertEqual(0, counts['units'])


class LegacyMigrationTest(TempDirTest):

    def build_legacy(self):
        path = self.tmp / 'legacy.sqlite'
        conn = sqlite3.connect(str(path))
        conn.row_factory = sqlite3.Row
        conn.executescript(LEGACY_SCHEMA)
        conn.execute('INSERT INTO documents VALUES(?,?,?,?,?,?,?,?)',
                     (DOC_ID, 'v1', 'Titel', 1, 'x.pdf', DOC_ID, str(self.tmp), NOW))
        conn.execute('INSERT INTO pages VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                     ('p000001', DOC_ID, 1, 100, 100, None, None, None, None, 1, 1, None))
        for unit_id, klass in (('p000001/d0001', 'verified_no_region'),
                               ('p000001/d0002', 'unverified')):
            conn.execute(LEGACY_UNIT_SQL, dict(unit_id=unit_id, page_id='p000001',
                                               group_id=unit_id.split('/')[-1], klass=klass))
        conn.execute('INSERT INTO nodes VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
                     ('p000001/d0001', 'p000001', 'p000001/d0001', 'd0001', 'paragraph', 0, 1, 1,
                      'Altbestand bleibt erhalten.', None, 'h1', None, 1))
        conn.commit()
        return conn

    def test_legacy_check_is_replaced_without_losing_rows(self):
        conn = self.build_legacy()
        self.assertFalse(ks.has_triage_class(conn))
        with self.assertRaises(sqlite3.IntegrityError):
            conn.execute(LEGACY_UNIT_SQL, dict(unit_id='p000001/d0009', page_id='p000001',
                                               group_id='d0009', klass='auto_consistent'))
        conn.rollback()

        result = ks.migrate_schema(conn)

        self.assertTrue(result['units_rebuilt'])
        self.assertTrue(ks.has_triage_class(conn))
        rows = {r['unit_id']: r['verification_class']
                for r in conn.execute('SELECT unit_id,verification_class FROM units')}
        self.assertEqual({'p000001/d0001': 'verified_no_region',
                          'p000001/d0002': 'unverified'}, rows)
        self.assertEqual(1, conn.execute('SELECT COUNT(*) FROM nodes').fetchone()[0])

    def test_migration_keeps_foreign_keys_enforced(self):
        conn = self.build_legacy()
        ks.migrate_schema(conn)
        self.assertEqual(1, conn.execute('PRAGMA foreign_keys').fetchone()[0])
        with self.assertRaises(sqlite3.IntegrityError):
            conn.execute('INSERT INTO nodes VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
                         ('p000001/d9999', 'p000001', 'p000001/gibtsnicht', 'd9999', 'paragraph',
                          0, 1, 0, 'x', None, 'h9', None, 1))
        conn.rollback()

    def test_migration_is_idempotent_and_accepts_new_class(self):
        conn = self.build_legacy()
        ks.migrate_schema(conn)
        second = ks.migrate_schema(conn)
        self.assertFalse(second['units_rebuilt'])
        conn.execute(UNIT_SQL, dict(unit_id='p000001/d0003', page_id='p000001',
                                   group_id='d0003', klass='auto_consistent'))
        conn.commit()
        self.assertEqual(1, conn.execute(
            "SELECT COUNT(*) FROM units WHERE verification_class='auto_consistent'").fetchone()[0])

    def test_migration_preserves_index_on_class(self):
        conn = self.build_legacy()
        ks.migrate_schema(conn)
        names = {r['name'] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='units'")}
        self.assertIn('idx_units_class', names)


# --------------------------------------------------------------- collect/import

def _sha(text):
    return sha256(text.encode('utf-8')).hexdigest()


class FakeEngine:
    """Minimaler Ersatz der Review-Engine: liefert fertige Snapshots je Seite."""

    PAGES = ('p000001', 'p000002')

    def __init__(self, run):
        self.run = Path(run)

    def pages(self):
        return list(self.PAGES)

    def knowledge_snapshot(self, page):
        view = json.loads((self.run / 'fake' / (page + '.json')).read_text(encoding='utf-8'))
        record = json.loads((self.run / page / 'draft' / 'record.json').read_text(encoding='utf-8'))
        control = json.loads((self.run / page / 'control' / 'result.json').read_text(encoding='utf-8'))
        structure = dict(schema='control-transaction-1',
                         draft_sha256=record['draft_sha256'], control_sha256=record['control_sha256'],
                         revision=control['revision'], nodes=view['structure_nodes'])
        snap = dict(page=page, reviewable=True, revision=control['revision'], structure=structure)
        return view, snap, control


class CollectTriageTest(TempDirTest):

    def build_run(self):
        run = self.tmp / 'run'
        (run / 'fake').mkdir(parents=True)
        doc = dict(document_id=DOC_ID, version='v1', title='Titel', page_count=2,
                   pdf='x.pdf', schema='4.0')
        (run / 'document.json').write_text(json.dumps(doc), encoding='utf-8')
        pages = {
            'p000001': dict(text='Ein sauberer nativer Absatz ohne Formel, lang genug fuer die Triage.',
                            hints=[], broken=False),
            "p000002": dict(text='Kaputte Formel $$\\frac{a}{b$$ und weiterer Text ohne Ende.',
                            hints=[dict(id='h0001', type='uncertainty')], broken=True),
        }
        for page, spec in pages.items():
            base = run / page
            (base / 'draft').mkdir(parents=True)
            (base / 'control').mkdir(parents=True)
            (base / 'source').mkdir(parents=True)
            png = ('png-' + page).encode('utf-8')
            (base / 'source' / 'page.png').write_bytes(png)
            image_sha = sha256(png).hexdigest()
            draft_sha, control_sha = _sha('draft' + page), _sha('control' + page)
            (base / 'draft' / 'page.md').write_text(spec['text'], encoding='utf-8')
            (base / 'draft' / 'record.json').write_text(json.dumps(dict(
                success=True, finish='stop', image_sha256=image_sha,
                draft_sha256=draft_sha, control_sha256=control_sha)), encoding='utf-8')
            (base / 'control' / 'result.json').write_text(json.dumps(dict(
                revision=1, page_ref=dict(document_sha256=DOC_ID, render_sha256=image_sha),
                geometry=[dict(kind='text', method='pdfplumber:text-line', bbox=[1, 2, 3, 4])],
                hints=spec['hints'])), encoding='utf-8')
            unit_id = 'd0001'
            view = dict(
                page=page, size_px=[100, 100], image_sha256=image_sha, reviewable=True,
                revision=1,
                hints=[dict(id=h.get('id', 'h0001'),
                            hint=dict(type=h.get('type'), message='Hinweis')) for h in spec['hints']],
                warnings=[],
                nodes=[dict(id=unit_id, kind='paragraph', text=spec['text'], approved=False,
                            revision=1, generation_sha256=None, node_sha256=None)],
                groups=[dict(id=unit_id, kind='paragraph', members=[unit_id], state='pending',
                             conflict=False, structural=False, relationship=None, renderable=True,
                             revision=1, snapshot_sha256='snap', receipt={}, source={})],
                structure_nodes=[dict(id=unit_id, generation_sha256=None)],
            )
            (run / 'fake' / (page + '.json')).write_text(json.dumps(view), encoding='utf-8')
        return run

    def collect(self, run, **kw):
        with mock.patch.object(review_engine, 'ReviewEngine', FakeEngine):
            return ks.collect(run, **kw)

    def test_without_triage_units_stay_unverified(self):
        run = self.build_run()
        pack = self.collect(run, apply_triage=False)
        self.assertEqual([], pack['errors'])
        self.assertEqual(2, pack['stats']['classes']['unverified'])
        self.assertEqual(0, pack['stats']['classes']['auto_consistent'])

    def test_with_triage_clean_native_units_become_auto_consistent(self):
        run = self.build_run()
        pack = self.collect(run, apply_triage=True)
        self.assertEqual([], pack['errors'])
        classes = {u['unit_id']: u['verification_class'] for u in pack['units']}
        self.assertEqual('auto_consistent', classes['p000001/d0001'])
        self.assertEqual('unverified', classes['p000002/d0001'])
        self.assertEqual(1, pack['stats']['classes']['auto_consistent'])
        self.assertEqual(1, pack['stats']['classes']['unverified'])
        # Unsicherheit bleibt Unsicherheit: kein auto_consistent fuer die kaputte Seite.
        self.assertEqual(0, pack['stats']['classes']['verified_region'])

    def test_import_stores_auto_consistent_and_keeps_it_searchable(self):
        run = self.build_run()
        db = self.tmp / 'knowledge.sqlite'
        with mock.patch.object(review_engine, 'ReviewEngine', FakeEngine):
            res = ks.import_run(run, db, apply_triage=True)
        self.assertEqual(1, res['counts']['auto_consistent'])
        self.assertEqual(1, res['counts']['unverified'])
        conn = ks.connect(db)
        try:
            hits = ks.search(conn, 'sauberer')
            self.assertEqual(1, len(hits))
            self.assertEqual('auto_consistent', hits[0]['verification_class'])
        finally:
            conn.close()


if __name__ == '__main__':
    unittest.main()
