"""Isolations-Helfer fuer Tests gegen die produktive Wissensdatenbank.

``knowledge-work/wilf-alpha.sqlite`` ist Bestandsdatum und darf von Tests nie
geschrieben werden. ``Knowledge()`` ohne Pfad oeffnet genau diese Datei und fuehrt
``executescript(SCHEMA)`` aus - ein echter Schreibzugriff. Deshalb:

* gelesen wird ausschliesslich ueber eine read-only URI (``mode=ro``) mit
  ``PRAGMA query_only=ON``;
* die Testkopie entsteht ueber die sqlite-Backup-API (nicht per Dateikopie), damit
  ein evtl. vorhandener WAL-Inhalt mitkommt.

Oeffentlich: ``PRODUCTION``, ``copy_to_temp``, ``file_state``, ``content_digest``,
``legacy_digest``, ``unchanged``.
"""
import base64
import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
from pathlib import Path

PRODUCTION = Path(__file__).resolve().parents[1] / 'knowledge-work' / 'wilf-alpha.sqlite'
SIDECARS = ('', '-wal', '-shm')


def _ro_uri(path):
    """URI fuer eine strikt lesende Verbindung (Windows-tauglich, Query-Zeichen escaped)."""
    posix = Path(path).resolve().as_posix()
    safe = posix.replace('%', '%25').replace('?', '%3f').replace('#', '%23')
    return f'file:{safe}?mode=ro'


def _connect_readonly(path):
    conn = sqlite3.connect(_ro_uri(path), uri=True)
    conn.execute('PRAGMA query_only=ON')
    return conn


def _temp_root():
    return Path(tempfile.gettempdir()).resolve()


def copy_to_temp(dest_dir=None):
    """Konsistente Kopie der Produktionsdatenbank in ein temporaeres Verzeichnis.

    Die Quelle wird nur lesend geoeffnet; kopiert wird ueber die sqlite-Backup-API,
    damit auch noch nicht eingecheckte WAL-Seiten enthalten sind. ``dest_dir`` muss
    unterhalb von ``tempfile.gettempdir()`` liegen, sonst ``ValueError`` - Kopien
    gehoeren nicht in Arbeits- oder Bestandsverzeichnisse. Rueckgabe: Pfad der Kopie
    (eine gewoehnliche, schreibbare Datenbank).
    """
    source_path = PRODUCTION
    if not source_path.is_file():
        raise FileNotFoundError(f'Produktionsdatenbank fehlt: {source_path}')
    base = None
    if dest_dir is not None:
        base = Path(dest_dir).resolve()
        root = _temp_root()
        try:
            inside = Path(os.path.commonpath([str(base), str(root)])) == root
        except ValueError:  # verschiedene Laufwerke
            inside = False
        if not inside:
            raise ValueError(f'dest_dir muss unter {root} liegen, nicht {base}')
        base.mkdir(parents=True, exist_ok=True)
    workdir = Path(tempfile.mkdtemp(prefix='knowledge-db-', dir=str(base) if base else None))
    target = workdir / source_path.name
    source = _connect_readonly(source_path)
    target_conn = None
    try:
        # backup() liest die Quelle ueber die bestehende Verbindung (inkl. WAL) und
        # schreibt ausschliesslich in das Ziel.
        target_conn = sqlite3.connect(str(target))
        source.backup(target_conn)
    except BaseException:
        # kein halbfertiges Ziel zuruecklassen
        if target_conn is not None:
            target_conn.close()
            target_conn = None
        for suffix in SIDECARS:
            try:
                target.with_name(target.name + suffix).unlink()
            except FileNotFoundError:
                pass
        source.close()
        shutil.rmtree(workdir, ignore_errors=True)
        raise
    if target_conn is not None:
        target_conn.close()
    source.close()
    return target


def _sha256_file(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b''):
            digest.update(chunk)
    return digest.hexdigest()


def file_state(path):
    """Dateizustand von ``path`` samt -wal/-shm: sha256, Groesse, mtime_ns je Datei."""
    base = Path(path)
    state = {}
    for suffix in SIDECARS:
        candidate = base.with_name(base.name + suffix)
        if candidate.is_file():
            stat = candidate.stat()
            state[candidate.name] = {'sha256': _sha256_file(candidate),
                                     'size': stat.st_size,
                                     'mtime_ns': stat.st_mtime_ns}
        else:
            state[candidate.name] = None
    return state


def _quote(name):
    return '"' + str(name).replace('"', '""') + '"'


def _json_default(value):
    if isinstance(value, (bytes, bytearray, memoryview)):
        return {'__bytes_b64__': base64.b64encode(bytes(value)).decode('ascii')}
    return {'__repr__': repr(value)}


def _table_rows(conn, table):
    """Zeilen in stabiler Reihenfolge: rowid wo vorhanden, sonst ueber alle Spalten sortiert."""
    try:
        conn.execute(f'SELECT rowid FROM {_quote(table)} LIMIT 0')
        return conn.execute(f'SELECT * FROM {_quote(table)} ORDER BY rowid').fetchall(), True
    except sqlite3.OperationalError:  # WITHOUT ROWID (z. B. fts5-Shadow-Tabelle search_idx)
        rows = conn.execute(f'SELECT * FROM {_quote(table)}').fetchall()
        rows.sort(key=lambda row: ['' if value is None else str(value) for value in row])
        return rows, False


def content_digest(path):
    """sha256 ueber alle Tabellen: Tabellenname + Zeilen in stabiler Reihenfolge."""
    conn = _connect_readonly(path)
    try:
        conn.execute('PRAGMA query_only=ON')
        names = [row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
        digest = hashlib.sha256()
        for name in names:
            rows, by_rowid = _table_rows(conn, name)
            digest.update(b'table:' + str(name).encode('utf-8') + b'\n')
            for row in rows:
                encoded = json.dumps(list(row), ensure_ascii=False, separators=(',', ':'),
                                     default=_json_default)
                digest.update(encoded.encode('utf-8') + b'\n')
            digest.update(f'end:{len(rows)}:{"rowid" if by_rowid else "sorted"}\n'.encode('utf-8'))
        return digest.hexdigest()
    finally:
        conn.close()


def legacy_digest(path):
    """Inhalts-Digest des archivierten Baseline-Skripts ``.hermes/plans/digest-h3-baseline.py``.

    Nur fuer den Abgleich mit ``baseline-knowledge-db-20261127-023318.txt`` (879be51c...):
    je Tabelle Tabellenname + ``repr(row)`` in rowid-Folge; Tabellen ohne rowid (fts5-Shadow
    ``search_idx``) tragen wie im Original die Fehlermeldung als Marker bei.
    """
    conn = _connect_readonly(path)
    try:
        digest = hashlib.sha256()
        for (table,) in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"):
            digest.update(str(table).encode('utf-8'))
            try:
                for row in conn.execute(f'SELECT * FROM {_quote(table)} ORDER BY rowid'):
                    digest.update(repr(row).encode('utf-8'))
            except Exception as exc:  # bewusst wie im Baseline-Skript gehalten
                digest.update(f'ERR{exc}'.encode('utf-8'))
        return digest.hexdigest()
    finally:
        conn.close()


def unchanged(before, after):
    """Vergleich zweier ``file_state``-Ergebnisse. Rueckgabe: (gleich?, Klartext-Differenzen)."""
    differences = []
    for name in sorted(set(before) | set(after)):
        old, new = before.get(name), after.get(name)
        if old == new:
            continue
        if old is None:
            differences.append(f'{name}: neu angelegt ({new.get("sha256")})')
        elif new is None:
            differences.append(f'{name}: entfernt (war {old.get("sha256")})')
        else:
            for field in ('sha256', 'size', 'mtime_ns'):
                if old.get(field) != new.get(field):
                    differences.append(f'{name}: {field} {old.get(field)} -> {new.get(field)}')
    return (not differences), differences
