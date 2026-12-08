"""Lese-Verbindungen des Knowledge-Sidecars schreiben nicht (kein WAL-Pragma, kein INSERT).

Hintergrund: ``connect(create=False)`` setzte frueher unbedingt ``journal_mode=WAL`` und
oeffnete eine normale, schreibbare Verbindung - obwohl ``verify()`` "ohne zu schreiben"
zusagt. Diese Tests halten die Zusage fest und brauchen weder ``ui-work/`` noch ein Modell.
"""
import sqlite3
import tempfile
import unittest
from pathlib import Path

from sciencepdf.pipeline.v4 import knowledge_store as ks


class ReadonlyConnection(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / 'k.sqlite'
        conn = sqlite3.connect(str(self.db))
        conn.execute('CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)')
        conn.execute("INSERT INTO meta VALUES ('content_sha256', 'abc')")
        conn.commit()
        conn.execute('PRAGMA journal_mode=WAL')
        conn.execute('PRAGMA wal_checkpoint(TRUNCATE)')
        conn.close()
        self.before = self.db.read_bytes()

    def test_read_connection_cannot_write_and_leaves_the_file_untouched(self):
        conn = ks.connect(self.db, create=False)
        try:
            self.assertEqual(conn.execute("SELECT value FROM meta WHERE key='content_sha256'")
                             .fetchone()[0], 'abc')
            with self.assertRaises(sqlite3.OperationalError):
                conn.execute("INSERT INTO meta VALUES ('x', 'y')")
        finally:
            conn.close()
        self.assertEqual(self.db.read_bytes(), self.before)
        # SQLite legt beim Lesen einer WAL-Datenbank eigene -shm/-wal-Geschwister an
        # (Shared-Memory-Index). Die Datenbankdatei selbst bleibt byte-gleich - und nur
        # das sagt der Vertrag von verify() zu.

    def test_write_connection_stays_available(self):
        conn = ks.connect(self.db)
        try:
            conn.execute("INSERT INTO meta VALUES ('x', 'y')")
            conn.commit()
        finally:
            conn.close()
        ro = ks.connect(self.db, create=False)
        try:
            self.assertEqual(ro.execute('SELECT COUNT(*) FROM meta').fetchone()[0], 2)
        finally:
            ro.close()

    def test_missing_database_is_not_created_by_a_read(self):
        missing = self.db.parent / 'absent.sqlite'
        with self.assertRaises(sqlite3.OperationalError):
            ks.connect(missing, create=False)
        self.assertFalse(missing.exists())


if __name__ == '__main__':
    unittest.main()
