# SciencePDF

Lokale Pipeline für wissenschaftliche PDFs: Extraktion, Seitenreview, Knowledge-Pilot und begleitende Renderer. Einstieg für Agenten – diese Datei routet nur, Inhalt liegt im `docs/`-Shelf.

> **Lokal-only:** `docs/` und `archive/` sind gitignoriert und nicht im Repository. Alle Verweise auf `docs/...` und `archive/...` gelten nur in der lokalen Arbeitskopie; ein frischer Clone enthält nur `README.md`, `AGENTS.md` und den Code.

## Aktueller Stand

Dokumentierter Stand: 2026-12-08 → `docs/PROJECT-STATE.md`. Historische Berichte und Übergaben liegen in `archive/docs/` (Katalog `archive/README.md`).

## Architektur (Kurzfassung)

- `src/sciencepdf/extraction/core/` – PDF-Extraktion, Pepper-OCR-Client, Export
- `src/sciencepdf/review/core/` – Review-Server, Review-Gate, Provenienz
- `src/sciencepdf/pipeline/v4/` – V4-Pipeline (`replay41/47`, `q2f`, Referenzen)
- `src/sciencepdf/knowledge/core/` – Wissensspeicher (SQLite), Agent-/Pilot-Module
- `src/sciencepdf/logic/core/` – Logic-/Renderer-Pilot; `webui/` – lokale Review-WebUI; `legacy/` – V3.3-Kompatibilität

Details: `docs/ARCHITECTURE.md`, `docs/FUNCTIONS-OVERVIEW.md` (beide lokal).

## Route nach Aufgabe

| Aufgabe | Gehe zu |
|---|---|
| Installation, Start, Tests | [README.md](README.md); Start über `Start-SciencePDF.ps1` |
| Aktueller Stand, offene Punkte | `docs/PROJECT-STATE.md`, `docs/ROADMAP.md` |
| Architektur- oder Vertragsfrage | `docs/ARCHITECTURE.md`, `docs/DECISIONS.md` |
| Modellstart/Guard-Regeln | `docs/SERVER-START-GUARD.md` |
| Pepper-Adapter und Werkzeuge | `docs/PEPPER-AGENT-TOOLS.md` |
| Bibliothek, Import, Seitenreview (Q2) | `docs/Q2I-BOOK-LIBRARY-FINAL.md`, `docs/Q2J-ROBUST-IMPORT-FINAL.md`, `docs/Q2K-PAGE-REVIEW-FINAL.md` |
| Knowledge-Renderer-Pilot | `docs/KNOWLEDGE-RENDERER.md` |
| Doku-Index | `docs/README.md` |
| Historie (Berichte, Benchmarks) | `archive/README.md`, `archive/docs/` |

`docs/...` und `archive/...` sind lokal-only (siehe oben); von den Markdown-Zielen dieser Tabelle ist nur `README.md` versioniert.

## Arbeitsdaten (LIVE – nicht verschieben oder löschen)

`ui-work/`, `v4-work/`, `knowledge-work/` (aktive SQLite-DBs), `artifacts/`, `analysis/`, `benchmark_v32/`, `benchmark_v33/`, `layout_spike/`, `pepper_pilot/`, `logic-pilot/`, `webui/`, `legacy/`, `tools/`.
`archive/` und `docs/` sind lokal-only (gitignoriert); `benchmark triage/` bleibt unberührt.

## Test

`PYTHONPATH=src py -3.13 -m pytest` (Details in [README.md](README.md)).

## Guards

- Orientation / status questions: read `AGENTS.md` and `docs/PROJECT-STATE.md` (lokal) only. Do NOT run `pytest` or terminal commands unless explicitly requested.
- Modelle nur über die Guard-/Startskripte starten, nie `llama-server` direkt; Dienste bleiben auf Loopback.
- Keine Abkürzungen bei Provenienz und Review-Gate; Regeln in `docs/ARCHITECTURE.md` und `docs/DECISIONS.md` (lokal).
- Links relativ halten; eine Tatsache hat einen Ort, der Rest verlinkt (Doku-Shelf `docs/`, Historie `archive/`; beide lokal-only).
