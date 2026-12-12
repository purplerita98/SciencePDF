"""Verified-Knowledge-Sidecar fuer SciencePDF-Run-Kopien (nur lesend, deterministisch).

Exportiert ausschliesslich den tatsaechlich vom Review-Backend gemeldeten Zustand
(ReviewEngine.view) in eine isolierte SQLite-Datenbank mit FTS5. Es werden keine
Freigaben erzeugt, keine PDFs neu extrahiert und keine Quellen geraten.

Verifikationsklassen (nie stillschweigend aufgewertet):
  verified_region     menschlich freigegeben UND signierter, gepruefter Regionsbeleg
                      (map_approve aus einem preview_claim; `region_attested`)
  verified_no_region  menschlich freigegeben, aber ohne belegte Quellenregion (auch:
                      eine unbelegte Clientbox ist kein Nachweis)
  unverified          nicht/teilweise freigegeben, zurueckgezogen oder zurueckgestellt
  auto_consistent     deterministisch unauffaellig (Triage), **nicht** menschlich geprueft;
                      entsteht nur mit ``collect(..., apply_triage=True)`` und niemals aus
                      einem Freigabeereignis
  blocked             Konflikt, Integritaetsproblem oder nicht darstellbare Gruppe
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
import sys
from pathlib import Path
from .regions import bbox_ok
from .triage import PROFILES, evaluate_unit, page_meta_from_disk, unit_from_nodes

LEGACY_SCHEMA = 'verified-knowledge-1'
# v3 bleibt: die zusaetzliche Klasse ist additiv, und knowledge_pilot akzeptiert nur
# current/legacy - ein Versionssprung wuerde bestehende Datenbanken unlesbar machen.
SCHEMA_VERSION = 'verified-knowledge-3'
CLASSES = ('verified_region', 'verified_no_region', 'auto_consistent', 'unverified', 'blocked')
DEFAULT_DB = 'knowledge-work/verified-knowledge.sqlite'


class IntegrityError(RuntimeError):
    """Quellenbindung ist gebrochen; es wird nichts importiert."""


def sha_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha_file(path: Path) -> str:
    return sha_bytes(path.read_bytes())


def sha_json(value) -> str:
    return sha_bytes(json.dumps(value, sort_keys=True, separators=(',', ':'),
                                ensure_ascii=False).encode('utf-8'))


def norm_formula(text: str) -> str:
    return re.sub(r'\s+', ' ', text).strip()


# Herkuenfte, die als belegt gelten (signierter Vorschau-Beleg oder daraus geerbt).
ATTESTED_ORIGINS = ('drawn_attested', 'candidate')
ATTESTATIONS = ('preview_claim', 'inherited_claim')


def region_attested(src: dict) -> bool:
    """Nur ein signierter, gepruefter Beleg belegt eine Region.

    Eine gezeichnete Box ohne Beleg (`drawn`, attestation `unattested_*`) ist ein
    Vorschlag; sie darf nie als `verified_region` exportiert werden.
    """
    return (src.get('status') == 'manual_region' and bool(src.get('bbox'))
            and src.get('attestation') in ATTESTATIONS
            and src.get('region_origin') in ATTESTED_ORIGINS
            and src.get('region_attested') is True)


def classify(group: dict, warnings: set, *, triage_decision: str | None = None) -> str:
    """Verifikationsklasse einer Gruppe - menschlicher Zustand hat immer Vorrang.

    ``triage_decision='auto_pass'`` fuehrt zu ``auto_consistent``: die Einheit
    wurde deterministisch als unauffaellig eingestuft, aber **nicht** geprueft.
    Die Klasse loest deshalb nie ``verified_region``/``verified_no_region`` ab,
    ueberschreibt kein ``approved`` und umgeht keinen Konflikt.

    ``auto_consistent`` wird von :func:`collect` (noch) nicht persistiert: die
    Spalte ``units.verification_class`` hat einen CHECK auf die vier
    Bestandsklassen. Eine Persistenz braucht eine Schema-Migration, nicht nur
    eine neue Konstante - bis dahin bleibt ``classify(..., triage_decision=None)``
    exakt das bisherige Verhalten.
    """
    if group.get('conflict') or group['id'] in warnings:
        return 'blocked'
    if group.get('state') == 'approved':
        src = group.get('source') or {}
        if region_attested(src):
            return 'verified_region'
        return 'verified_no_region'
    if triage_decision == 'auto_pass':
        return 'auto_consistent'
    return 'unverified'


def extract_formulas(text: str) -> list:
    """Nur tatsaechlich vorhandene mathematische Fragmente, unveraendert (nur Whitespace normalisiert)."""
    out = []
    for m in re.finditer(r'\$\$(.+?)\$\$', text, re.S):
        out.append(m.group(1))
    stripped = re.sub(r'\$\$.+?\$\$', ' ', text, flags=re.S)
    for m in re.finditer(r'\$([^$]+?)\$', stripped):
        out.append(m.group(1))
    return [f for f in (norm_formula(x) for x in out) if f]


def collect(run_dir, *, apply_triage: bool = False, triage_profile: str = 'native') -> dict:
    """Liest den Run read-only und liefert ein vollstaendiges Pack samt Integritaetspruefungen.

    ``apply_triage=True`` ist ein Opt-in: zusaetzlich zur menschlichen Freigabe wird je
    Einheit die deterministische Triage befragt (``pipeline.v4.triage``). Sie kann nur
    ``unverified`` zu ``auto_consistent`` machen - ``blocked`` und jede Freigabe behalten
    Vorrang, und ``verified_region`` braucht weiterhin einen attestierten Regionsbeleg.

    ``triage_profile`` waehlt die Triage-Regeln (``native`` = Bestand, ``scan`` = reine
    Scan-PDFs). Es aendert nur das Routing der Triage und keine der Grenzen oben; ohne
    ``apply_triage=True`` ist es wirkungslos.
    """
    from .review_engine import ReviewEngine  # lokaler Import: Backend bleibt unveraendert

    run = Path(run_dir).resolve(strict=True)
    if not (run / 'document.json').is_file():
        raise IntegrityError('Kein v4-Run: document.json fehlt in %s' % run)
    document = json.loads((run / 'document.json').read_text(encoding='utf-8'))
    document_id = document.get('document_id')
    if not isinstance(document_id, str) or len(document_id) < 16:
        raise IntegrityError('document.json ohne gueltige document_id')

    engine = ReviewEngine(run)
    checks, errors = [], []
    from . import web  # lokaler Import: nur fuer die Fehlerklasse

    def check(scope, target, name, expected, actual):
        ok = expected == actual
        checks.append(dict(scope=scope, target=target, check=name,
                           expected=str(expected), actual=str(actual), ok=ok,
                           detail='OK' if ok else 'MISMATCH'))
        if not ok:
            errors.append('%s/%s: %s (%r != %r)' % (scope, target, name, actual, expected))
        return ok

    doc_sha = sha_file(run / 'document.json')
    pages_out, units_out, nodes_out, hints_out, formulas_out = [], [], [], [], []
    warnings_all, structures, legacy_page_hashes = [], {}, {}

    for page in engine.pages():
        try:
            view, snap, control = engine.knowledge_snapshot(page)
        except web._Integrity as exc:
            pre, pdir = [], run / page
            try:
                img_p = pdir / 'source' / 'page.png'
                img_s = sha_file(img_p) if img_p.is_file() else None
                rec_p = pdir / 'draft' / 'record.json'
                if img_s and rec_p.is_file():
                    rec_d = json.loads(rec_p.read_text(encoding='utf-8'))
                    if rec_d.get('image_sha256') and rec_d.get('image_sha256') != img_s:
                        pre.append('%s: record.image_sha256 mismatch' % page)
                ctrl_p = pdir / 'control' / 'result.json'
                if ctrl_p.is_file():
                    ctrl_d = json.loads(ctrl_p.read_text(encoding='utf-8'))
                    pref = ctrl_d.get('page_ref') if isinstance(ctrl_d, dict) and isinstance(ctrl_d.get('page_ref'), dict) else {}
                    if pref.get('document_sha256') and pref.get('document_sha256') != document_id:
                        pre.append('%s: page_ref.document_sha256 mismatch' % page)
                    if img_s and pref.get('render_sha256') and pref.get('render_sha256') != img_s:
                        pre.append('%s: page_ref.render_sha256 / image_sha256 mismatch' % page)
            except Exception:
                pass
            if pre:
                raise IntegrityError('; '.join(pre)) from exc
            # Korrupte control/result.json, doppelte Knoten-Ids usw. sind
            # Bestandsschaeden: der Export bricht mit IntegrityError ab, statt
            # eine leere Seite als "nicht reviewbar" zu importieren.
            raise IntegrityError('%s: %s' % (page, exc)) from exc
        structure = structures[page] = snap['structure']
        if not snap['reviewable']:
            errors.append(f'{page}: projection is not bound to current review evidence')
        pdir = run / page
        triage_meta = page_meta_from_disk(pdir) if apply_triage else None
        size_px = view.get('size_px') or []
        image_path = pdir / 'source' / 'page.png'
        record = json.loads((pdir / 'draft' / 'record.json').read_text(encoding='utf-8'))
        manifest = {}
        mpath = pdir / 'source' / 'manifest.json'
        if mpath.is_file():
            manifest = json.loads(mpath.read_text(encoding='utf-8'))

        # 1) Bilddatei und Bindung an den Extraktions-Datensatz
        if not image_path.is_file():
            errors.append('%s: source/page.png fehlt' % page)
            img_sha = None
        else:
            img_sha = sha_file(image_path)
            if manifest.get('page.png'):
                check('page', page, 'manifest.image_sha256', manifest['page.png'], img_sha)
            check('page', page, 'record.image_sha256', record.get('image_sha256'), img_sha)
            check('page', page, 'view.image_sha256', view.get('image_sha256'), img_sha)

        # 2) Dokumenthash-Bindung (Seite -> Dokument)
        ref = control.get('page_ref') if isinstance(control.get('page_ref'), dict) else {}
        if ref.get('document_sha256'):
            check('page', page, 'page_ref.document_sha256', document_id, ref.get('document_sha256'))
        if ref.get('render_sha256'):
            check('page', page, 'page_ref.render_sha256', img_sha, ref.get('render_sha256'))
        if 'page_ref' not in control:
            checks.append(dict(scope='page', target=page, check='page_ref.present',
                               expected='True', actual='False', ok=False,
                               detail='Seite ohne Renderbindung im control-Ergebnis'))
            errors.append('%s: control/result.json ohne page_ref (Renderbindung fehlt)' % page)

        # 3) Geometrie
        if not (isinstance(size_px, list) and len(size_px) == 2 and all(isinstance(v, int) and v > 0 for v in size_px)):
            errors.append('%s: ungueltige size_px %r' % (page, size_px))
            size_px = [0, 0]

        warnings = {w['id'] for w in view.get('warnings') or []}
        warnings_all.extend([dict(page=page, id=w.get('id'), reason=w.get('reason')) for w in view.get('warnings') or []])
        by_id = {n['id']: n for n in view['nodes']}
        by_structure = {n['id']: n for n in structure['nodes']}
        owners = {mid: g['id'] for g in view['groups'] for mid in g['members']}
        if set(owners) != set(by_structure) or sum(len(g['members']) for g in view['groups']) != len(owners):
            raise ValueError(f'Hierarchy: review partition differs from projection on {page}')
        for node in by_structure.values():
            if node['generation_sha256']:
                ident = node['id']
                owner = by_structure[owners[ident]]
                if owner['generation_sha256'] != node['generation_sha256']:
                    raise ValueError(f'Hierarchy: changed node outside its projected unit on {page}/{ident}')

        legacy_page_hashes[page] = sha_json({k: v for k, v in snap.items() if k != 'structure'})
        pages_out.append(dict(
            page_id=page, document_id=document_id, physical=int(page[1:]),
            size_w=size_px[0], size_h=size_px[1], image_sha256=img_sha,
            draft_sha256=structure['draft_sha256'], control_sha256=structure['control_sha256'],
            revision=structure['revision'],
            reviewable=bool(view.get('reviewable')), image_rel='%s/source/page.png' % page,
            snapshot_sha256=sha_json(snap)))

        approved_pages = 0
        for group in view['groups']:
            triage_decision = None
            if triage_meta is not None:
                members_for_triage = [by_id[m] for m in group['members'] if m in by_id]
                triage_decision, _reasons = evaluate_unit(triage_meta, unit_from_nodes(
                    group['id'], group['kind'], members_for_triage,
                    warning=group['id'] in warnings), profile=triage_profile)
            klass = classify(group, warnings, triage_decision=triage_decision)
            bbox = None
            src = group.get('source') or {}
            verified_region = False
            if src.get('status') == 'manual_region':
                b = src.get('bbox')
                ok_box = bbox_ok(b, size_px[0], size_px[1])
                checks.append(dict(scope='unit', target=group['id'], check='source.bbox_in_page',
                                   expected='True', actual=str(ok_box), ok=ok_box,
                                   detail='bbox %r' % (b,)))
                if not ok_box:
                    errors.append('%s: Quellenregion ausserhalb der Seite oder ungueltig: %r' % (group['id'], b))
                bbox = b
                verified_region = ok_box and klass == 'verified_region'
            if klass == 'verified_region' and not verified_region:
                # Belegt, aber die Box liegt ausserhalb der gebundenen Seite:
                # das ist ein Bestandsfehler, keine Freigabe.
                klass = 'blocked'

            members = [by_id.get(mid) for mid in group['members']]
            if any(m is None for m in members):
                errors.append('%s: Gruppenmitglied fehlt in der Knotenliste' % group['id'])
            missing_text = [m['id'] for m in members if m is not None and not isinstance(m.get('text'), str)]
            if missing_text:
                errors.append('%s: Knoten ohne Text: %s' % (group['id'], ','.join(missing_text)))

            hint_states = group.get('hint_states') or {}
            if group.get('state') == 'approved':
                approved_pages += 1
            units_out.append(dict(
                unit_id='%s/%s' % (page, group['id']), page_id=page, group_id=group['id'],
                kind=group['kind'], structural=bool(group.get('structural')),
                relationship=group.get('relationship'), conflict=bool(group.get('conflict')),
                state=group['state'], verification_class=klass,
                member_count=len(group['members']), revision=group.get('revision', 0),
                renderable=bool(group.get('renderable')),
                snapshot_sha256=group.get('snapshot'),
                receipt_json=json.dumps(group.get('receipt'), sort_keys=True),
                source_status=src.get('status'), bbox_json=json.dumps(bbox) if bbox else None,
                source_actor=src.get('actor'), source_reason=src.get('reason'),
                source_at=src.get('at'), source_image_sha256=src.get('image_sha256'),
                source_scope=src.get('scope'), source_evidence=src.get('evidence'),
                region_origin=src.get('region_origin'), attestation=src.get('attestation'),
                region_attested=bool(src.get('region_attested')),
                open_hint_count=sum(1 for h in view['hints']
                                    if ((hint_states.get(h['id']) or {}).get('state') or 'open') == 'open')))

            for seq, member in enumerate(members):
                if member is None:
                    continue
                text = member.get('text') or ''
                nodes_out.append(dict(
                    node_key='%s/%s' % (page, member['id']), page_id=page,
                    unit_id='%s/%s' % (page, group['id']), node_id=member['id'],
                    kind=member.get('kind'), seq=seq, is_parent=(member['id'] == group['id']),
                    approved=bool(member.get('approved')), text=text,
                    original_text=member.get('original') or '',
                    text_sha256=sha_bytes(text.encode('utf-8')),
                    node_sha256=member.get('node_sha256'),
                    revision=member.get('revision', 0)))
                for expr in extract_formulas(text):
                    formulas_out.append(dict(node_key='%s/%s' % (page, member['id']),
                                             page_id=page, unit_id='%s/%s' % (page, group['id']),
                                             expr=expr, expr_sha256=sha_bytes(expr.encode('utf-8'))))

            for hid, state in hint_states.items():
                hint = next((h['hint'] for h in view['hints'] if h['id'] == hid), None)
                hints_out.append(dict(
                    hint_key='%s/%s/%s' % (page, group['id'], hid), page_id=page,
                    unit_id='%s/%s' % (page, group['id']), hint_id=hid,
                    type=(hint or {}).get('type'), message=(hint or {}).get('message'),
                    payload_json=json.dumps(hint, sort_keys=True) if hint else None,
                    state=(state or {}).get('state') or 'open',
                    reason=(state or {}).get('reason'), actor=(state or {}).get('actor'),
                    at=(state or {}).get('at'), scope='group'))

        for hint in view['hints']:
            hints_out.append(dict(
                hint_key='%s//%s' % (page, hint['id']), page_id=page, unit_id=None,
                hint_id=hint['id'], type=hint['hint'].get('type'),
                message=hint['hint'].get('message'),
                payload_json=json.dumps(hint['hint'], sort_keys=True),
                state='open', reason=None, actor=None, at=None, scope='page'))

    stats = dict(
        pages=len(pages_out), units=len(units_out), nodes=len(nodes_out),
        formulas=len(formulas_out), hints=len(hints_out),
        classes={c: sum(1 for u in units_out if u['verification_class'] == c) for c in CLASSES},
        states={},
    )
    for u in units_out:
        stats['states'][u['state']] = stats['states'].get(u['state'], 0) + 1

    pack = dict(
        schema=SCHEMA_VERSION, document=dict(
            document_id=document_id, version=document.get('version'),
            title=document.get('title'), page_count=document.get('page_count'),
            pdf_path=(document.get('config') or {}).get('document', {}).get('path')
            if isinstance(document.get('config'), dict) else document.get('pdf_path'),
            document_sha256=doc_sha, run_dir=str(run)),
        pages=pages_out, units=units_out, nodes=nodes_out, structures=structures,
        formulas=formulas_out, hints=hints_out,
        integrity=checks, warnings=warnings_all, errors=errors, stats=stats)
    legacy_pin = sha_json(dict(
        document=pack['document']['document_id'], pages=[(p['page_id'], p['image_sha256'], p['revision']) for p in pages_out],
        units=[(u['unit_id'], u['state'], u['verification_class'], u['snapshot_sha256'],
                u['open_hint_count']) for u in units_out],
        nodes=[(n['node_key'], n['text_sha256']) for n in nodes_out],
        hints=[(h['hint_key'], h['state'], h['reason']) for h in hints_out]))
    # Legacy verification is only possible for runs without structure transactions.
    if all(s['schema'] == 'control-baseline-1' for s in structures.values()):
        pack['legacy_content_sha256'] = legacy_pin
        pack['legacy_page_hashes'] = legacy_page_hashes
    pack['content_sha256'] = sha_json(dict(
        schema=SCHEMA_VERSION, document={k: v for k, v in pack['document'].items() if k != 'run_dir'},
        structures=structures, pages=pages_out, nodes=nodes_out,
        units=[{k: v for k, v in u.items() if k != 'receipt_json'} for u in units_out],
        hints=hints_out, formulas=formulas_out))
    return pack


def structure_rows(pack):
    return [dict(page_id=page, projection_json=json.dumps(data, sort_keys=True, ensure_ascii=True))
            for page, data in pack['structures'].items()]


_SCHEMA_HEAD = """
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS documents(
  document_id TEXT PRIMARY KEY, version TEXT, title TEXT, page_count INTEGER,
  pdf_path TEXT, document_sha256 TEXT NOT NULL, run_dir TEXT NOT NULL, imported_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS pages(
  page_id TEXT PRIMARY KEY, document_id TEXT NOT NULL REFERENCES documents(document_id),
  physical INTEGER NOT NULL, size_w INTEGER, size_h INTEGER, image_sha256 TEXT,
  draft_sha256 TEXT, control_sha256 TEXT, snapshot_sha256 TEXT, revision INTEGER,
  reviewable INTEGER NOT NULL, image_rel TEXT);
CREATE TABLE IF NOT EXISTS page_structures(
  page_id TEXT PRIMARY KEY REFERENCES pages(page_id), projection_json TEXT NOT NULL);
"""

# Eine Vorlage fuer Neuanlage UND Migration: die migrierte Tabelle muss exakt der
# kanonischen Definition entsprechen, sonst driften Altbestand und Neubau auseinander.
_UNITS_TABLE = """CREATE TABLE IF NOT EXISTS {name}(
  unit_id TEXT PRIMARY KEY, page_id TEXT NOT NULL REFERENCES pages(page_id),
  group_id TEXT NOT NULL, kind TEXT, structural INTEGER, relationship TEXT, conflict INTEGER,
  state TEXT NOT NULL, verification_class TEXT NOT NULL CHECK(verification_class IN {check}),
  member_count INTEGER, revision INTEGER, renderable INTEGER, snapshot_sha256 TEXT,
  receipt_json TEXT, source_status TEXT, bbox_json TEXT, source_actor TEXT, source_reason TEXT,
  source_at TEXT, source_image_sha256 TEXT, source_scope TEXT, source_evidence TEXT,
  region_origin TEXT, attestation TEXT, region_attested INTEGER NOT NULL DEFAULT 0,
  open_hint_count INTEGER NOT NULL DEFAULT 0, UNIQUE(page_id, group_id))"""

_SCHEMA_TAIL = """
CREATE TABLE IF NOT EXISTS nodes(
  node_key TEXT PRIMARY KEY, page_id TEXT NOT NULL REFERENCES pages(page_id),
  unit_id TEXT NOT NULL REFERENCES units(unit_id), node_id TEXT NOT NULL, kind TEXT,
  seq INTEGER, is_parent INTEGER, approved INTEGER, text TEXT NOT NULL,
  original_text TEXT, text_sha256 TEXT NOT NULL, node_sha256 TEXT, revision INTEGER);
CREATE TABLE IF NOT EXISTS representations(
  rep_id TEXT PRIMARY KEY, node_key TEXT NOT NULL REFERENCES nodes(node_key),
  rep_kind TEXT NOT NULL CHECK(rep_kind IN ('authoritative_text','draft_text')),
  content TEXT NOT NULL, sha256 TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS source_evidence(
  evidence_id TEXT PRIMARY KEY, unit_id TEXT NOT NULL REFERENCES units(unit_id),
  status TEXT NOT NULL, bbox_json TEXT, page_w INTEGER, page_h INTEGER, actor TEXT, reason TEXT,
  at TEXT, image_sha256 TEXT, scope TEXT, verified INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS hints(
  hint_key TEXT PRIMARY KEY, page_id TEXT NOT NULL REFERENCES pages(page_id),
  unit_id TEXT REFERENCES units(unit_id), hint_id TEXT NOT NULL, type TEXT, message TEXT,
  payload_json TEXT, state TEXT NOT NULL, reason TEXT, actor TEXT, at TEXT, scope TEXT);
CREATE TABLE IF NOT EXISTS review_events(
  event_key TEXT PRIMARY KEY, page_id TEXT, unit_id TEXT, revision INTEGER, seq INTEGER,
  operation TEXT, actor TEXT, at TEXT, payload_json TEXT, sha256 TEXT);
CREATE TABLE IF NOT EXISTS integrity_checks(
  check_id TEXT PRIMARY KEY, scope TEXT, target TEXT, check_name TEXT,
  expected TEXT, actual TEXT, ok INTEGER NOT NULL, detail TEXT);
CREATE TABLE IF NOT EXISTS import_runs(
  import_id TEXT PRIMARY KEY, imported_at TEXT NOT NULL, run_dir TEXT, content_sha256 TEXT,
  counts_json TEXT NOT NULL, status TEXT NOT NULL, note TEXT);
CREATE VIRTUAL TABLE IF NOT EXISTS node_fts USING fts5(
  node_key UNINDEXED, text, tokenize='unicode61 remove_diacritics 2');
CREATE INDEX IF NOT EXISTS idx_units_class ON units(verification_class);
CREATE INDEX IF NOT EXISTS idx_units_page ON units(page_id);
CREATE INDEX IF NOT EXISTS idx_nodes_unit ON nodes(unit_id);
CREATE INDEX IF NOT EXISTS idx_hints_state ON hints(state);
CREATE TABLE IF NOT EXISTS formulas(
  formula_id TEXT PRIMARY KEY, node_key TEXT NOT NULL REFERENCES nodes(node_key),
  page_id TEXT, unit_id TEXT, expr TEXT NOT NULL, expr_sha256 TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS idx_formulas_expr ON formulas(expr);
"""

_CLASS_CHECK = '(%s)' % ','.join("'%s'" % name for name in CLASSES)
SCHEMA = (_SCHEMA_HEAD + _UNITS_TABLE.format(name='units', check=_CLASS_CHECK) + ';\n'
          + _SCHEMA_TAIL)


# Belegspalten der Runde 5; Altbestand (verified-knowledge-2) wird erweitert,
# damit ein bestehendes Dokument-Set weiter importierbar bleibt.
_UNIT_COLUMNS = {'region_origin': 'TEXT', 'attestation': 'TEXT',
                 'region_attested': 'INTEGER NOT NULL DEFAULT 0'}


def ensure_schema_columns(conn) -> None:
    have = {row['name'] for row in conn.execute('PRAGMA table_info(units)')}
    for name, declaration in _UNIT_COLUMNS.items():
        if name not in have:
            conn.execute('ALTER TABLE units ADD COLUMN %s %s' % (name, declaration))


def units_ddl(name: str = 'units') -> str:
    """Kanonische ``units``-Definition - identisch fuer Neuanlage und Migration."""
    return _UNITS_TABLE.format(name=name, check=_CLASS_CHECK)


def _units_create_sql(conn) -> str:
    row = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='units'").fetchone()
    if row is None:
        return ''
    return (row['sql'] if isinstance(row, sqlite3.Row) else row[0]) or ''


def has_triage_class(conn) -> bool:
    """True, wenn ``units.verification_class`` bereits ``auto_consistent`` erlaubt."""
    return 'auto_consistent' in _units_create_sql(conn)


def migrate_units_classes(conn) -> bool:
    """Erweitert den CHECK auf ``units.verification_class`` um ``auto_consistent``.

    SQLite kann CHECK-Constraints nicht aendern, deshalb wird die Tabelle in einer
    Transaktion neu aufgebaut: Fremdschluessel waehrend des Umbaus aus, Zeilen
    unveraendert uebernehmen, Indizes neu anlegen, danach Fremdschluessel wieder an
    und ``foreign_key_check`` gegen ``units``. Liefert True nur bei echtem Umbau.
    """
    if not _units_create_sql(conn):
        return False
    if has_triage_class(conn):
        return False

    conn.commit()
    conn.execute('PRAGMA foreign_keys=OFF')
    try:
        with conn:
            conn.execute('DROP TABLE IF EXISTS units_rebuild')
            conn.execute(units_ddl('units_rebuild'))
            new_cols = [row['name'] for row in conn.execute('PRAGMA table_info(units_rebuild)')]
            old_cols = [row['name'] for row in conn.execute('PRAGMA table_info(units)')]
            unknown = [name for name in old_cols if name not in new_cols]
            if unknown:
                raise IntegrityError('units hat Spalten ausserhalb des Schemas: %s'
                                     % ', '.join(unknown))
            shared = [name for name in new_cols if name in old_cols]
            conn.execute('INSERT INTO units_rebuild(%s) SELECT %s FROM units'
                         % (', '.join(shared), ', '.join(shared)))
            conn.execute('DROP TABLE units')
            conn.execute('ALTER TABLE units_rebuild RENAME TO units')
            conn.execute('CREATE INDEX IF NOT EXISTS idx_units_class ON units(verification_class)')
            conn.execute('CREATE INDEX IF NOT EXISTS idx_units_page ON units(page_id)')
        broken = [row for row in conn.execute('PRAGMA foreign_key_check')
                  if (row['parent'] if isinstance(row, sqlite3.Row) else row[2]) == 'units']
        if broken:
            raise IntegrityError('units-Migration hinterlaesst Fremdschluesselverletzungen: %r'
                                 % [tuple(row) for row in broken[:5]])
    finally:
        if conn.in_transaction:
            conn.rollback()
        conn.execute('PRAGMA foreign_keys=ON')
    return True


def migrate_schema(conn) -> dict:
    """Bringt eine bestehende Datenbank auf das aktuelle Schema (idempotent)."""
    ensure_schema_columns(conn)
    rebuilt = migrate_units_classes(conn)
    return dict(schema=SCHEMA_VERSION, classes=list(CLASSES), units_rebuilt=rebuilt)


def connect(db_path, create=True) -> sqlite3.Connection:
    path = Path(db_path)
    if create:
        path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA foreign_keys=ON')
    conn.execute('PRAGMA journal_mode=WAL')
    return conn


def counts(conn) -> dict:
    q = lambda sql: conn.execute(sql).fetchone()[0]
    return dict(pages=q('SELECT COUNT(*) FROM pages'), units=q('SELECT COUNT(*) FROM units'),
                nodes=q('SELECT COUNT(*) FROM nodes'), hints=q('SELECT COUNT(*) FROM hints'),
                formulas=q('SELECT COUNT(*) FROM formulas'),
                verified_region=q("SELECT COUNT(*) FROM units WHERE verification_class='verified_region'"),
                verified_no_region=q("SELECT COUNT(*) FROM units WHERE verification_class='verified_no_region'"),
                unverified=q("SELECT COUNT(*) FROM units WHERE verification_class='unverified'"),
                auto_consistent=q("SELECT COUNT(*) FROM units WHERE verification_class='auto_consistent'"),
                blocked=q("SELECT COUNT(*) FROM units WHERE verification_class='blocked'"))


def import_pack(pack, db_path, force=False) -> dict:
    if pack['errors']:
        raise IntegrityError('Quellenbindung gebrochen, kein Import:\n- ' + '\n- '.join(pack['errors'][:20]))
    conn = connect(db_path)
    try:
        conn.executescript(SCHEMA)
        migrate_schema(conn)
        prev = counts(conn)
        prev_verified = prev['verified_region'] + prev['verified_no_region']
        new_verified = pack['stats']['classes']['verified_region'] + pack['stats']['classes']['verified_no_region']
        if prev['units'] and new_verified < prev_verified and not force:
            raise IntegrityError(
                'Import wuerde bestaetigte Freigaben reduzieren (%d -> %d). Mit --force wiederholen, '
                'wenn die Quelle bewusst geaendert wurde.' % (prev_verified, new_verified))
        meta = {r['key']: r['value'] for r in conn.execute('SELECT key,value FROM meta')}
        if meta.get('content_sha256') == pack['content_sha256'] and prev['units'] == pack['stats']['units']:
            return dict(status='unchanged', counts=prev, content_sha256=pack['content_sha256'])

        now = __import__('datetime').datetime.now(__import__('datetime').timezone.utc).isoformat(timespec='seconds')
        with conn:
            for table in ('node_fts', 'representations', 'formulas', 'source_evidence',
                          'review_events', 'integrity_checks', 'hints', 'nodes', 'units', 'page_structures', 'pages', 'documents'):
                conn.execute('DELETE FROM %s' % table)
            d = pack['document']
            conn.execute('INSERT INTO documents VALUES(?,?,?,?,?,?,?,?)',
                         (d['document_id'], d['version'], d['title'], d['page_count'],
                          d['pdf_path'], d['document_sha256'], d['run_dir'], now))
            for p in pack['pages']:
                conn.execute('INSERT INTO pages VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                             (p['page_id'], p['document_id'], p['physical'], p['size_w'], p['size_h'],
                              p['image_sha256'], p['draft_sha256'], p['control_sha256'],
                              p['snapshot_sha256'], p['revision'], int(p['reviewable']), p['image_rel']))
            conn.executemany('INSERT INTO page_structures(page_id,projection_json) VALUES(:page_id,:projection_json)',
                             structure_rows(pack))
            for u in pack['units']:
                conn.execute("""INSERT INTO units(unit_id,page_id,group_id,kind,structural,relationship,
                             conflict,state,verification_class,member_count,revision,renderable,
                             snapshot_sha256,receipt_json,source_status,bbox_json,source_actor,
                             source_reason,source_at,source_image_sha256,source_scope,source_evidence,
                             region_origin,attestation,region_attested,open_hint_count)
                             VALUES(:unit_id,:page_id,:group_id,:kind,:structural,:relationship,
                             :conflict,:state,:verification_class,:member_count,:revision,:renderable,
                             :snapshot_sha256,:receipt_json,:source_status,:bbox_json,:source_actor,
                             :source_reason,:source_at,:source_image_sha256,:source_scope,:source_evidence,
                             :region_origin,:attestation,:region_attested,:open_hint_count)""",
                             dict(u, structural=int(u['structural']), conflict=int(u['conflict']),
                                  renderable=int(u['renderable']),
                                  region_attested=int(bool(u.get('region_attested')))))
                verified = 1 if u['verification_class'] == 'verified_region' else 0
                conn.execute('INSERT INTO source_evidence VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                             ('%s/evidence' % u['unit_id'], u['unit_id'], u['source_status'] or 'missing',
                              u['bbox_json'], next(x['size_w'] for x in pack['pages'] if x['page_id'] == u['page_id']),
                              next(x['size_h'] for x in pack['pages'] if x['page_id'] == u['page_id']),
                              u['source_actor'], u['source_reason'], u['source_at'],
                              u['source_image_sha256'], u['source_scope'], verified))
            for n in pack['nodes']:
                conn.execute("""INSERT INTO nodes VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                             (n['node_key'], n['page_id'], n['unit_id'], n['node_id'], n['kind'], n['seq'],
                              int(n['is_parent']), int(n['approved']), n['text'], n['original_text'],
                              n['text_sha256'], n['node_sha256'], n['revision']))
                conn.execute('INSERT INTO node_fts(node_key,text) VALUES(?,?)', (n['node_key'], n['text']))
                conn.execute('INSERT INTO representations VALUES(?,?,?,?,?)',
                             (n['node_key'] + '/auth', n['node_key'], 'authoritative_text', n['text'], n['text_sha256']))
                if n['original_text'] and n['original_text'] != n['text']:
                    conn.execute('INSERT INTO representations VALUES(?,?,?,?,?)',
                                 (n['node_key'] + '/draft', n['node_key'], 'draft_text',
                                  n['original_text'], sha_bytes(n['original_text'].encode('utf-8'))))
            for f in pack['formulas']:
                conn.execute('INSERT OR IGNORE INTO formulas VALUES(?,?,?,?,?,?)',
                             ('%s/%s' % (f['node_key'], f['expr_sha256'][:16]), f['node_key'], f['page_id'],
                              f['unit_id'], f['expr'], f['expr_sha256']))
            for h in pack['hints']:
                conn.execute('INSERT INTO hints VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                             (h['hint_key'], h['page_id'], h['unit_id'], h['hint_id'], h['type'],
                              h['message'], h['payload_json'], h['state'], h['reason'], h['actor'],
                              h['at'], h['scope']))
            for check_index, c in enumerate(pack['integrity']):
                conn.execute('INSERT INTO integrity_checks VALUES(?,?,?,?,?,?,?,?)',
                             ('%s|%s|%s|%06d' % (c['scope'], c['target'], c['check'], check_index), c['scope'], c['target'],
                              c['check'], c['expected'], c['actual'], int(c['ok']), c['detail']))
            conn.execute('INSERT INTO meta VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',
                         ('content_sha256', pack['content_sha256']))
            conn.execute('INSERT INTO meta VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',
                         ('schema', SCHEMA_VERSION))
            conn.execute('INSERT INTO meta VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',
                         ('imported_at', now))
            conn.execute('INSERT INTO import_runs VALUES(?,?,?,?,?,?,?)',
                         ('%s-%s' % (now, pack['content_sha256'][:12]), now, pack['document']['run_dir'],
                          pack['content_sha256'], json.dumps(pack['stats'], sort_keys=True),
                          'imported', 'vollstaendiger Austausch des Dokument-Sets'))
        return dict(status='imported', counts=counts(conn), content_sha256=pack['content_sha256'])
    finally:
        conn.close()


def import_run(run_dir, db_path=DEFAULT_DB, force=False, *, apply_triage=False,
               triage_profile='native') -> dict:
    return import_pack(collect(run_dir, apply_triage=apply_triage,
                               triage_profile=triage_profile), db_path, force=force)


# ---------------------------------------------------------------- Abfragen

def _rows(rows):
    return [dict(r) for r in rows]


def search(conn, query, verification_class=None, page_id=None, limit=20) -> list:
    phrase = '"%s"' % query.replace('"', '""')
    sql = """SELECT n.node_id, n.page_id, n.unit_id, n.kind, n.is_parent, n.text,
                    u.group_id, u.state, u.verification_class, u.bbox_json, u.source_status,
                    p.physical, p.image_sha256, snippet(node_fts, 1, '[', ']', '…', 12) AS snippet
             FROM node_fts JOIN nodes n ON n.node_key = node_fts.node_key
             JOIN units u ON u.unit_id = n.unit_id JOIN pages p ON p.page_id = n.page_id
             WHERE node_fts MATCH ?"""
    args = [phrase]
    if verification_class:
        sql += ' AND u.verification_class = ?'
        args.append(verification_class)
    if page_id:
        sql += ' AND n.page_id = ?'
        args.append(page_id)
    sql += ' ORDER BY rank LIMIT ?'
    args.append(int(limit))
    try:
        return _rows(conn.execute(sql, args))
    except sqlite3.OperationalError:
        like = '%%%s%%' % query
        sql = sql.replace('node_fts MATCH ?', 'n.text LIKE ?').replace(
            'snippet(node_fts, 1, \'[\', \']\', \'…\', 12)', 'substr(n.text,1,160)')
        sql = sql.replace(' ORDER BY rank', '')
        return _rows(conn.execute(sql, [like] + args[1:]))


def formula_search(conn, expr, verification_class=None, limit=20) -> list:
    """Teilstringsuche ueber gespeicherte Formeltexte (keine semantische Suche)."""
    sql = """SELECT f.expr, f.node_key, f.page_id, f.unit_id, n.node_id, n.text,
                    u.group_id, u.state, u.verification_class, u.bbox_json, p.physical
             FROM formulas f JOIN nodes n ON n.node_key = f.node_key
             JOIN units u ON u.unit_id = f.unit_id JOIN pages p ON p.page_id = f.page_id
             WHERE f.expr LIKE ?"""
    args = ['%%%s%%' % expr]
    if verification_class:
        sql += ' AND u.verification_class = ?'
        args.append(verification_class)
    sql += ' ORDER BY f.page_id, f.unit_id LIMIT ?'
    args.append(int(limit))
    return _rows(conn.execute(sql, args))


def show(conn, group_id, page_id=None) -> dict:
    sql = 'SELECT * FROM units WHERE group_id = ?'
    args = [group_id]
    if page_id:
        sql += ' AND page_id = ?'
        args.append(page_id)
    units = _rows(conn.execute(sql, args))
    if not units:
        raise LookupError('Pruefeinheit nicht gefunden: %s' % group_id)
    for u in units:
        u['bbox'] = json.loads(u['bbox_json']) if u['bbox_json'] else None
        u['receipt'] = json.loads(u['receipt_json']) if u['receipt_json'] else None
        u['nodes'] = _rows(conn.execute('SELECT node_id,kind,seq,is_parent,approved,text,original_text,'
                                        'text_sha256,node_sha256 FROM nodes WHERE unit_id=? ORDER BY seq',
                                        (u['unit_id'],)))
        u['hints'] = _rows(conn.execute('SELECT hint_id,type,message,state,reason,actor,at FROM hints '
                                        'WHERE unit_id=? ORDER BY hint_id', (u['unit_id'],)))
        u['source'] = _rows(conn.execute('SELECT * FROM source_evidence WHERE unit_id=?', (u['unit_id'],)))
        u['page'] = _rows(conn.execute('SELECT page_id,physical,size_w,size_h,image_sha256,revision,'
                                      'reviewable,image_rel FROM pages WHERE page_id=?', (u['page_id'],)))[0]
    return units[0] if len(units) == 1 else {'matches': units}


def summary(conn) -> dict:
    meta = {r['key']: r['value'] for r in conn.execute('SELECT key,value FROM meta')}
    c = counts(conn)
    integ = _rows(conn.execute('SELECT scope,target,check_name,expected,actual,ok FROM integrity_checks '
                              'WHERE ok=0'))
    hints_open = conn.execute("SELECT COUNT(*) FROM hints WHERE state='open'").fetchone()[0]
    return dict(schema=meta.get('schema'), imported_at=meta.get('imported_at'),
                content_sha256=meta.get('content_sha256'), counts=c,
                integrity_failures=len(integ), failed_checks=integ[:20],
                open_hints=hints_open,
                disclaimer='Nur der vom Review-Backend gemeldete Zustand. verified_no_region ist '
                           'menschlich freigegeben, aber ohne bestaetigte Quellenregion. '
                           'auto_consistent ist deterministisch unauffaellig, aber ungeprueft.')


def verify(conn, run_dir, *, apply_triage: bool = False,
           triage_profile: str = 'native') -> dict:
    """Prueft die DB gegen den aktuellen Run, ohne zu schreiben."""
    pack = collect(run_dir, apply_triage=apply_triage, triage_profile=triage_profile)
    stored = {r['key']: r['value'] for r in conn.execute('SELECT key,value FROM meta')}
    problems = []
    if pack['errors']:
        problems.extend(pack['errors'])
    if stored.get('content_sha256') != pack['content_sha256']:
        problems.append('Inhalt weicht vom importierten Stand ab (content_sha256)')
    return dict(ok=not problems, content_sha256=pack['content_sha256'], problems=problems[:20])


# ---------------------------------------------------------------- CLI

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog='python -m sciencepdf.pipeline.v4.knowledge_store',
                                 description='Verified-Knowledge-Sidecar (read-only Export + FTS5)')
    ap.add_argument('--db', default=DEFAULT_DB)
    sub = ap.add_subparsers(dest='cmd', required=True)

    def sp(name, **kw):
        # --db auch NACH dem Unterbefehl erlauben (SUPPRESS laesst den globalen Wert stehen)
        parser = sub.add_parser(name, **kw)
        parser.add_argument('--db', default=argparse.SUPPRESS)
        return parser

    i = sp('import', help='Run-Kopie exportieren und importieren')
    i.add_argument('--run', required=True)
    i.add_argument('--force', action='store_true')
    i.add_argument('--triage', action='store_true',
                   help='deterministische Triage anwenden (auto_consistent statt unverified)')
    i.add_argument('--triage-profile', choices=PROFILES, default='native',
                   help='Triage-Regeln: native (Bestand) oder scan (reine Scan-PDFs)')

    s = sp('search', help='Volltextsuche (FTS5, Phrasensuche)')
    s.add_argument('query')
    s.add_argument('--class', dest='klass', choices=CLASSES)
    s.add_argument('--page')
    s.add_argument('--limit', type=int, default=10)
    s.add_argument('--json', action='store_true')

    f = sp('formula', help='Teilstringsuche in gespeicherten Formeltexten')
    f.add_argument('expr')
    f.add_argument('--class', dest='klass', choices=CLASSES)
    f.add_argument('--limit', type=int, default=10)
    f.add_argument('--json', action='store_true')

    w = sp('show', help='Wissensobjekt samt Quelle und Hinweisen')
    w.add_argument('group_id')
    w.add_argument('--page')
    w.add_argument('--json', action='store_true')

    sp('report', help='Bestand, Klassen, offene Hinweise, Integritaet')
    sp('hints', help='Offene Pruefhinweise')
    v = sp('verify', help='DB gegen Run pruefen (ohne Schreiben)')
    v.add_argument('--run', required=True)
    v.add_argument('--triage', action='store_true',
                   help='Triage wie beim Import beruecksichtigen (auto_consistent)')
    v.add_argument('--triage-profile', choices=PROFILES, default='native',
                   help='Triage-Regeln wie beim Import: native (Bestand) oder scan')

    a = ap.parse_args(argv)
    if a.cmd == 'import':
        res = import_run(a.run, a.db, force=a.force, apply_triage=a.triage,
                         triage_profile=a.triage_profile)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0
    conn = connect(a.db, create=False)
    try:
        if a.cmd == 'search':
            rows = search(conn, a.query, a.klass, a.page, a.limit)
            if a.json:
                print(json.dumps(rows, indent=2, ensure_ascii=False))
            else:
                for r in rows:
                    print('%s %s [%s] %s' % (r['page_id'], r['node_id'], r['verification_class'],
                                             (r['snippet'] or r['text']).replace('\n', ' ')[:160]))
                print('-- %d Treffer' % len(rows))
        elif a.cmd == 'formula':
            rows = formula_search(conn, a.expr, a.klass, a.limit)
            if a.json:
                print(json.dumps(rows, indent=2, ensure_ascii=False))
            else:
                for r in rows:
                    print('%s %s [%s] %s' % (r['page_id'], r['group_id'], r['verification_class'], r['expr']))
                print('-- %d Treffer' % len(rows))
        elif a.cmd == 'show':
            print(json.dumps(show(conn, a.group_id, a.page), indent=2, ensure_ascii=False))
        elif a.cmd == 'report':
            print(json.dumps(summary(conn), indent=2, ensure_ascii=False))
            print('-- offene Hinweise: %d' % conn.execute(
                "SELECT COUNT(*) FROM hints WHERE state='open'").fetchone()[0])
        elif a.cmd == 'hints':
            for r in conn.execute("SELECT page_id,unit_id,type,message FROM hints WHERE state='open' "
                                  "ORDER BY page_id,type"):
                print('%s %-14s %s' % (r['page_id'], (r['unit_id'] or 'Seite').split('/')[-1], r['message']))
        elif a.cmd == 'verify':
            res = verify(conn, a.run, apply_triage=a.triage,
                         triage_profile=a.triage_profile)
            print(json.dumps(res, indent=2, ensure_ascii=False))
            return 0 if res['ok'] else 2
    finally:
        conn.close()
    return 0


if __name__ == '__main__':
    sys.exit(main())
