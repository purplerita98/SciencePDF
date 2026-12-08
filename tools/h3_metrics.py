#!/usr/bin/env python3
"""H3-Messbasis: Import- und Review-Aufwand je Run, read-only.

Zwei Fragen, die H3 vor jedem Korpus-Block beantworten muss:
  * Was kostet der Import einer Seite? Getrennt nach neuer Verarbeitung,
    Cache-Zugriff und historischen Versuchen (status.json `metrics`, Schema 2;
    fuer aeltere Laeufe ersatzweise aus dem timing-Journal).
  * Was kostet das gemessene Q2F-Review? Zeitproben je publizierter Revision
    (`review-timing/<run>/<seite>/<revision>.json`) und nur aktuell bestätigte
    Regions-Units aus gemessenen Batches. Legacy-Zeiten und gepinnte Units
    sind additive Information, kein Ersatz für fehlende Messproben.

Aufruf:
  python tools/h3_metrics.py                  # Menschenlesbare Tabelle
  python tools/h3_metrics.py --json           # Maschinenlesbar
  python tools/h3_metrics.py --runs DIR --knowledge DIR --timing DIR

Keine Schreibzugriffe, keine Modellaufrufe.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import statistics
import sys
from datetime import datetime
from pathlib import Path

PIPELINE = Path(__file__).resolve().parents[1]  # Repo-Wurzel; tools/ liegt direkt darunter
sys.path.insert(0, str(PIPELINE))
ROOT = PIPELINE / 'ui-work/quality-q2f'
DEFAULT_RUNS = ROOT / "review-runs"
DEFAULT_KNOWLEDGE = ROOT / "knowledge"
DEFAULT_TIMING = ROOT / "review-timing"
PAUSE_SECONDS = 120.0  # nur fuer die Rekonstruktion aus Ereignisabstaenden

CORRECTIONS = {"correct", "remove_unit", "add_unit", "classify_unit", "insert_table_row"}
APPROVALS = {"approve", "map_approve", "approve_units"}
MAPPING = {"map"}


def read(path: Path):
    return json.loads(path.read_text(encoding="utf8"))


def import_metrics(run: Path) -> dict:
    """Seiten mit Metrikblock; Schrittzeiten, Klassen, Status, Tokens."""
    pages = sorted(p for p in run.glob("p0*") if p.is_dir())
    rows, legacy = [], 0
    for page in pages:
        status = page / "status.json"
        if not status.is_file():
            continue
        value = read(status)
        block = value.get("metrics")
        if not block:
            # aeltere Laeufe: Schrittzeiten aus dem timing-Journal rekonstruieren
            events = [read(f) for f in sorted((page / "timing").glob("*.json"))] if (page / "timing").is_dir() else []
            done = [e for e in events if e.get("status") in ("published", "cached") and "seconds" in e]
            if not done:
                continue
            legacy += 1
            block = dict(schema="rekonstruiert", status=value.get("status"),
                         page_class="leer" if value.get("status") == "blank_page" else "text",
                         step_seconds={e["step"]: round(e["seconds"], 3) for e in done},
                         steps_cached=[e["step"] for e in done if e["status"] == "cached"],
                         total_seconds=round(sum(e["seconds"] for e in done), 3),
                         work=dict(new_seconds=round(sum(e["seconds"] for e in done if e["status"] == "published"), 3),
                                   cached_seconds=round(sum(e["seconds"] for e in done if e["status"] == "cached"), 3),
                                   failed_seconds=0.0),
                         hints=value.get("hints"))
        rows.append(dict(page=page.name, **block))
    seconds = [r["total_seconds"] for r in rows if isinstance(r.get("total_seconds"), (int, float))]
    statuses, classes = {}, {}
    for r in rows:
        statuses[r.get("status")] = statuses.get(r.get("status"), 0) + 1
        classes[r.get("page_class")] = classes.get(r.get("page_class"), 0) + 1
    tokens = [r.get("draft_tokens") for r in rows if isinstance(r.get("draft_tokens"), int)]
    cached_pages = sum(1 for r in rows if r.get("steps_cached"))
    work = {"new_seconds": 0.0, "cached_seconds": 0.0, "failed_seconds": 0.0}
    for row in rows:
        block = row.get("work") or {}
        for key in work:
            work[key] += float(block.get(key) or 0)
    return dict(
        pages=len(rows),
        pages_reconstructed=legacy,
        status=statuses,
        page_class=classes,
        total_seconds=round(sum(seconds), 1),
        new_seconds=round(work["new_seconds"], 1),
        cached_seconds=round(work["cached_seconds"], 1),
        failed_seconds=round(work["failed_seconds"], 1),
        prior_events=sum(int(r.get("prior_timing_events") or 0) for r in rows),
        median_seconds=round(statistics.median(seconds), 1) if seconds else None,
        mean_seconds=round(statistics.mean(seconds), 1) if seconds else None,
        cached_pages=cached_pages,
        hints_total=sum(r.get("hints") or 0 for r in rows),
        draft_tokens_total=sum(tokens) if tokens else None,
        step_medians=_step_medians(rows),
    )


def _step_medians(rows: list[dict]) -> dict:
    per_step: dict[str, list[float]] = {}
    for row in rows:
        for step, seconds in (row.get("step_seconds") or {}).items():
            per_step.setdefault(step, []).append(seconds)
    return {step: round(statistics.median(values), 2) for step, values in sorted(per_step.items())}


def approved_units(knowledge: Path, run_id: str) -> dict:
    """Verified Units je Seite aus dem gepinnten Snapshot (autoritativ, nicht aus Events)."""
    head = knowledge / run_id / "head.json"
    if not head.is_file():
        return {}
    value = read(head)
    db = knowledge / run_id / "snapshots" / f"{value['snapshot_sha256']}.sqlite"
    if not db.is_file():
        return {}
    conn = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    try:
        rows = conn.execute(
            """select n.page_id, count(distinct n.unit_id) from nodes n
               join units u on u.unit_id = n.unit_id
               join source_evidence e on e.unit_id = n.unit_id
               where u.state = 'approved' and e.status = 'manual_region'
               group by n.page_id"""
        ).fetchall()
    finally:
        conn.close()
    return dict(rows)


def measured_timing(timing_root: Path, run_id: str, page: str):
    """Echte Messung aus der Review-UI, falls vorhanden (Schema review-timing-1)."""
    path = timing_root / run_id / f"{page}.json"
    if not path.is_file():
        return None
    try:
        data = read(path)
    except (ValueError, OSError):
        return None
    if not isinstance(data, dict) or data.get("schema") != "review-timing-1":
        return None
    return dict(active_seconds=round(int(data.get("active_ms") or 0) / 1000, 1),
                pauses_seconds=round(int(data.get("pauses_ms") or 0) / 1000, 1),
                sessions=int(data.get("session_count") or 0))


def operation_kind(event):
    action = event.get('operation') or event.get('action')
    return ('corrections' if action in CORRECTIONS else 'approvals' if action in APPROVALS
            else 'mapping' if action in MAPPING else 'other')


def review_metrics(run: Path, units_by_page: dict, timing_root: Path = DEFAULT_TIMING,
                   pause: float = PAUSE_SECONDS) -> dict:
    from sciencepdf.pipeline.v4 import q2e, page_timing, web
    from sciencepdf.pipeline.v4.review_engine import ReviewEngine

    keys = sorted({p.name for root in (run, run / 'review') for p in root.glob('p0*') if p.is_dir()})
    rows = []
    pack = None
    engine = ReviewEngine(run)
    for page in keys:
        events = web._events(run, page)
        samples = {i: sample for i, e in enumerate(events, 1)
                   if (sample := page_timing.read(timing_root, run.name, page, i, e))}
        timed = [e for i, e in enumerate(events, 1) if i in samples]
        untimed = [e for i, e in enumerate(events, 1) if i not in samples]
        ordered = [datetime.fromisoformat(e['at']) if e.get('at') else None for e in events]
        gaps = [(b-a).total_seconds() for i, (a,b) in enumerate(zip(ordered,ordered[1:]),1)
                if a and b and i not in samples and i+1 not in samples]
        confirmed = []
        if samples:
            if pack is None:
                pack = q2e.collect_checked(run)
            _, snap, _ = engine.knowledge_snapshot(page)
            if (snap['history'] != events or snap['structure']['review_sha256'] !=
                    pack['structures'][page]['review_sha256']):
                raise ValueError(f'{run.name}/{page}: review changed during report; retry')
            confirmed = page_timing.confirmed_by_batch(events, samples,
                [u for u in pack['units'] if u['page_id']==page], snap['nodes'])
        active = sum(s['active_ms'] for s in samples.values())
        wall = sum(s['wall_ms'] for s in samples.values())
        def counts(seq):
            return {k: sum(operation_kind(e)==k for e in seq)
                    for k in ('corrections','approvals','mapping','other')}
        rows.append(dict(page=page, timed_operations=len(timed), untimed_operations=len(untimed),
                         operations=counts(timed), untimed_by_kind=counts(untimed),
                         active_ms=active, wall_ms=wall, pauses_ms=wall-active,
                         legacy_reconstructed_seconds=round(sum(g for g in gaps if 0<=g<=pause),3),
                         legacy_ui_unbound=measured_timing(timing_root,run.name,page),
                         timed_unit_ids=confirmed, pinned_region_units=units_by_page.get(page,0)))
    active = sum(r['active_ms'] for r in rows)/1000
    ops = sum(r['timed_operations'] for r in rows)
    units = sum(len(r['timed_unit_ids']) for r in rows)
    return dict(pages=len(rows), pages_measured=sum(bool(r['timed_operations']) for r in rows),
                timed_operations=ops, untimed_operations=sum(r['untimed_operations'] for r in rows),
                measured_active_seconds=round(active,3),
                pauses_seconds=round(sum(r['pauses_ms'] for r in rows)/1000,3),
                current_units_from_timed_batches=units,
                seconds_per_operation=round(active/ops, 2) if ops else None,
                seconds_per_unit=round(active/units, 2) if units else None,
                legacy_reconstructed_seconds=round(sum(r['legacy_reconstructed_seconds'] for r in rows),3),
                per_page=rows)


def collect(runs: Path, knowledge: Path, timing_root: Path = DEFAULT_TIMING, run_ids=None) -> list[dict]:
    out = []
    for run in sorted(p for p in runs.iterdir() if p.is_dir() and (run_ids is None or p.name in run_ids)):
        doc = run / "document.json"
        if not doc.is_file():
            continue
        meta = read(doc)
        book = Path(meta.get("pdf", "")).name
        units = approved_units(knowledge, run.name)
        out.append(dict(
            run_id=run.name,
            book=book,
            pages_in_run=len(list(run.glob("p0*"))),
            book_pages=meta.get("page_count"),
            import_=import_metrics(run),
            review=review_metrics(run, units, timing_root),
            units_verified=sum(units.values()),
        ))
    return out


def print_report(data: list[dict]) -> None:
    for row in data:
        imp, rev = row['import_'], row['review']
        print(f"{row['run_id']}  {row['book']}")
        print(f"  Import: {imp['pages']} Seiten | {imp['new_seconds']} s neu | {imp['cached_seconds']} s Cache | "
              f"{imp['prior_events']} ältere Schritte | {imp['page_class']} | {imp['status']} | {imp['hints_total']} Hinweise")
        print(f"  Q2F: {rev['pages_measured']}/{rev['pages']} Seiten mit Messung | "
              f"{rev['measured_active_seconds']} s aktiv, {rev['pauses_seconds']} s Pause | "
              f"{rev['timed_operations']} gemessene, {rev['untimed_operations']} ungemessene Aktionen | "
              f"{rev['current_units_from_timed_batches']} aktuell belegte Units aus gemessenen Batches | "
              f"s/Aktion: {rev['seconds_per_operation']} | s/Unit: {rev['seconds_per_unit']}")
        print(f"  Separater Altbestand: {row['units_verified']} Units im Store-Head; "
              f"{rev['legacy_reconstructed_seconds']} s aus Abständen ungemessener Nachbaraktionen (keine Messung).")


def print_block_summary(data: list[dict]) -> None:
    reviews = [row['review'] for row in data]
    measured = sum(r['pages_measured'] for r in reviews)
    pages = sum(r['pages'] for r in reviews)
    active = round(sum(r['measured_active_seconds'] for r in reviews),3)
    pause = round(sum(r['pauses_seconds'] for r in reviews),3)
    ops = sum(r['timed_operations'] for r in reviews)
    units = sum(r['current_units_from_timed_batches'] for r in reviews)
    counts = {k: sum(p['operations'][k] for r in reviews for p in r['per_page'])
              for k in ('corrections','approvals','mapping','other')}
    hints = sum(row['import_']['hints_total'] for row in data)
    print(f"Ausgewählter Block: {measured}/{pages} Seiten mit Messung | {hints} Importhinweise | "
          f"{active} s aktiv, {pause} s Pause | {ops} gemessene Aktionen {counts} | "
          f"{units} aktuell belegte Units aus gemessenen Batches | "
          f"s/Aktion: {round(active/ops,2) if ops else '–'} | s/Unit: {round(active/units,2) if units else '–'}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--runs", type=Path, default=DEFAULT_RUNS)
    ap.add_argument("--knowledge", type=Path, default=DEFAULT_KNOWLEDGE)
    ap.add_argument("--timing", type=Path, default=DEFAULT_TIMING)
    ap.add_argument("--run", action="append", help="Nur diese Run-ID; mehrfach möglich")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    data = collect(args.runs, args.knowledge, args.timing, args.run)
    if args.run and set(args.run) != {r['run_id'] for r in data}:
        ap.error('Nicht alle angeforderten Runs gefunden')
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        print_report(data)
        if args.run:
            print_block_summary(data)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
