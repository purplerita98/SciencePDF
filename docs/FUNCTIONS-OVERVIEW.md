# SciencePDF-Pipeline — Funktionsübersicht

Verarbeitet wissenschaftliche PDFs (vor allem Mathe-Lehrbücher) in strikt getrennten Schichten:
**Extraktion → Review → abgeleitetes Wissen → Logik/Regeln**.

## Projektstruktur

```
scientific-pdf-pipeline/
├── sciencepdf/            # v1: Kern-Extraktion
├── sciencepdf_v3/         # Analyse & mathematische Regionen
├── sciencepdf_v33/        # Region-Vorschläge & Response-Envelope
├── sciencepdf_v4/         # aktuelle Hauptpipeline (Import, Review, Web-UI, Q2E/Q2F/Q2G)
├── sciencepdf_review/     # Review-Kern & UI
├── sciencepdf_knowledge/  # abgeleiteter Wissensindex + Retrieval/Tutor/Agent
├── sciencepdf_logic/      # Logik-Evaluator & Renderer
├── sciencepdf_rules/      # Regel-Spike (RUML)
├── ARCHITECTURE.md
├── README.md
└── PROJECT-STATE.md
```

## Die fünf Kernschichten

| Schicht | Pakete | Aufgabe |
|---|---|---|
| 1. Extraktion | `sciencepdf` | Text/OCR/Geometry aus PDF, Speicher, Export |
| 2. Review | `sciencepdf_review`, `sciencepdf_v3`, `sciencepdf_v33` | Seiten/Blöcke/Regionen prüfen, annotieren, journalisieren |
| 3. Hauptpipeline | `sciencepdf_v4` | resumable Import, Review-Gate, Web-UI, Q2E/Q2F/Q2G, Knowledge-Store |
| 4. Wissen | `sciencepdf_knowledge` | abgeleiteter SQLite-FTS5-Index + Retrieval/Tutor/Agent |
| 5. Logik/Regeln | `sciencepdf_logic`, `sciencepdf_rules` | klassischer Logik-Evaluator, Renderer, RUML-Regel-Spike |

---

## 1. `sciencepdf` (v1) — Kern-Extraktion

| Modul | Funktion |
|---|---|
| `__main__.py` | CLI-Eintragspunkt |
| `pipeline.py` | `process()` — Haupt-Extraktionspipeline pro Seite |
| `extract.py` | Text-/OCR-Extraktion (Poppler, pdfplumber); `LOCAL_POPPLER`, `resolve_tool` |
| `store.py` | `digest`, `key`, `encode`, `content` — inhalts-addressiertes Hashing und Speicherkhilfen |
| `export.py` | `content()` — Export von Seiteninhalten |
| `annotations.py` | Annotationen |

---

## 2. `sciencepdf_review` — Review-Kern & UI

| Modul | Funktion |
|---|---|
| `review.py` | Review-Kern: `atomic_json`, `normalized_box`, `open_bundle`, `binding` |
| `server.py` | Review-Web-Server (nutzt `sciencepdf_v3`) |
| `__main__.py` | CLI |

---

## 3. `sciencepdf_v3` — Analyse & mathematische Regionen

| Modul | Funktion |
|---|---|
| `__main__.py` | Analyse bestehender Page-Bundles (offline, außer Modell wird aufgerufen) |
| `mathregions.py` | Unabhängige mathematische Regionen — **nie** Review-Attestationen |
| `mathcli.py` | Erzeugt immutable mathematische Region-Sidecars |
| `preflight.py` | Validiert untrusted Model-Observations; schreibt nie Review-Attestation |
| `semantics.py` | Deterministische, konservative Layout-Rekonstruktion von Seitenblöcken |
| `spancheck.py` | Source-bound Span-Previews, read-only Layout-Beobachtungen (v3.1) |

---

## 4. `sciencepdf_v33` — Region-Vorschläge & Response-Envelope

| Modul | Funktion |
|---|---|
| `scan.py` | Konservative, OCR-freie Region-Vorschläge für aufrechte Scans |
| `native.py` | Konservative additive Region-Vorschläge (Legacy-Provenienz wird nie editiert) |
| `response.py` | Bounded JSON-Envelope + non-executing math-Preview-Checks |
| `run.py` | Read-only Source-Pipeline; Outputs in neuen Benchmark/Analysis-Ordner |

---

## 5. `sciencepdf_v4` — aktuelle Hauptpipeline

| Modul | Funktion |
|---|---|
| `__main__.py` | CLI: `import` / `serve` / `export` |
| `pipeline.py` | Resumable v4 side-by-side Importer (pdfplumber, PIL, Pepper, `sciencepdf.pipeline.process`) |
| `import_job.py` | Publiziert verifizierte Artifact-Bindings pro Seite, ohne Review-Geschichte zu re-schreiben |
| `web.py` | Lokales App-Backend (HTTP-Server, Review/Engine, Q2E/Q2G, CAS-Publish) — 1179 Zeilen |
| `review_engine.py` | Additive, immutable single-event Review-Transactions über das v4-Review-Log (670 Zeilen) |
| `review_gate.py` | Serverseitiges Gate für **alle** schreibenden Pfade; Zustandsautorität = Journal, nicht Anzeige; Freigaben nur mit attestierter Herkunft (`drawn_attested`, `candidate`) |
| `knowledge_store.py` | Verified-Knowledge-Sidecar (SQLite FTS5), nur lesend, deterministisch (699 Zeilen) |
| `q2e.py` | Q2E versioned source access (Sidecar, schreibt nie Review-Event) |
| `q2f.py` | Q2F page-review telemetry (getrennt von immutable review & Q2E) |
| `q2g.py` | Q2G candidate previews + single-event ReviewEngine-Transaction (Preview = keine Schreibroute) |
| `structure_projection.py` | Deterministische Graph-Operationen (Row-Insert, Korrekturen), geteilt durch Review-Writes & Replay |
| `page_review.py` | Versionierte Unit-Edits + Seiten-Präsentation (559 Zeilen) |
| `regions.py` | Strikter image-pixel Region-Contract (`bbox_ok`, `enclosing_box`) |
| `source_candidates.py` | Advisory Source-Correspondence (Evidence; liefert keine Approval-Region, 743 Zeilen) |
| `control.py` | Page-local Checks eines Pepper-Markdown-Drafts gegen Extraktions-Evidence (614 Zeilen) |
| `derivation.py` | Bound, read-only Transkription 2D-Math aus nativer PDF-Geometry |
| `page_timing.py` | Q2F page-review telemetry (Timing) |
| `reader43.py` | Local read-only records (kein Indexing/Export/Decision) |
| `pilot42.py` | Timing-Wrapper (unveränderte v4.1-Datenpfade) |
| `scancontrol.py` | Read-only geometrische Vorschläge (Tabelle-Grid) |
| `figure43.py` | Grounded Assets (Figuren), nie inferred Beschreibung |
| `ocr_attempt.py` | Bounded lokale OCR-Calls mit Wire-Evidence & Fehlerklassifikation |
| `metrics.py` | Read-only Acceptance-Report für v4-Run-Ordner |
| `policy.py` | Bounded deterministische Routing-Eskalation (Review-Hint ≠ Inferenz-Anfrage) |
| `replay41.py` | Offline Acceptance (schreibt frischen Artifact-Ordner, nie historische Inputs) |
| `resume41.py` | Isoliertes Zwei-Prozess-Crash/Restart-Harness (nur aufgezeichnete Evidence) |
| `evidence47.py` | Konservatives Vorschlags-Screening (publiziert keine Korrekturen/Freigaben) |
| `holdout47.py` | Kontrollierte Mutationen dreier W83-Positionen |
| `workflow47.py` | Re-Bewertung historischer Vorschläge |
| `replay47.py` | Explicit bounded lokale OCR-Beobachtungen (kein Hintergrund-Loop, keine Draft-Writes) |
| `review_ui.py` | Starter für die Gruppen-Review-WebUI (nutzt `web._server`, ersetzt nur HTML/CSP) |

### Q2E / Q2F / Q2G — die drei Kanäle

| Kanal | Bedeutung |
|---|---|
| **Q2E** (query-to-evidence) | Versionierter, read-only Zugriff auf Quellen aus einem Run; schreibt nie Review-Events. Verbindet eine Frage an einen Run und prüft PDF-Hash. |
| **Q2F** (query-to-feedback) | Telemetrie der Page-Review-Aktionen (Timing), getrennt von immutable review und Q2E-Evidence. |
| **Q2G** (query-to-graph) | Kandidaten-Previews und eine single-event ReviewEngine-Transaction. Preview ist bewusst **keine** Schreibroute (nur signierte Belege/Token); geschrieben wird erst mit explizitem `/api/q2g/confirm`. |

---

## 6. `sciencepdf_knowledge` — abgeleiteter Wissensindex

| Modul | Funktion |
|---|---|
| `__init__.py` | Local derived knowledge index (SQLite FTS5); schreibt nie in Import/Review-Artefakte; `fingerprint`/`validate` (Manifest-Prüfung) |
| `__main__.py` | CLI |
| `retrieval51.py` | Read-only, bounded Retrieval-Tools für lokalen Agent (Wilf „Generatingfunctionology") |
| `selector52.py` | Deterministische, read-only Auswahl verbatim Source-Packages (kein OCR/Modell) |
| `pilot52.py` | Task-scoped Tools für den isolierten SciencePDF-Hermes-Pilot (u. a. Polynomial-Identitäten); SymPy-Helfer auf eigenem Interpreter (`SCIENCEPDF_SYMPY_PYTHON`, sonst `py -3.13`) |
| `agent52.py` | Führt einen einzelnen frischen Turn über installierten Hermes AIAgent (loopback); Worker erbt `src` über `PYTHONPATH` |
| `tutor52.py` | Stateless API-Client; Socratic Mathematik-Tutor (Port 8086) |
| `visual52.py` | Bindet benchmark-approved Page-Crops an das Pepper-Tool |
| `benchmark.py` | Fixed Queries; Relevanz auf physikalischer Seiten-Ebene (recall@5, MRR, refs_correct) |

---

## 7. `sciencepdf_logic` — Logik-Evaluator & Renderer

| Modul | Funktion |
|---|---|
| `formula.py` | Klassischer Referenz-Evaluator (keine RUMl) — deterministische Wahrheitsbewertung |
| `pilot_objects.py` | Semantische Extraktion (Pilot): van Dalen, *Logic and Structure*, §2.2 — reproduzierbar gespeicherte Modellanalyse |
| `knowledge_pilot.py` | Read-only, explizit scope-grenzer Knowledge-Pilot (bindet an geprüfte Units) |
| `renderer.py` | Wissenschaftlicher Wissens-Renderer (Phase 3A.5): Markdown/LaTeX-Kontext für LLM + maschinenlesbares Audit; Buchaussage / berechnet / Interpretation getrennt |
| `test_renderer.py` | Tests für Renderer |

---

## 8. `sciencepdf_rules` — Regel-Spike (RUML)

| Modul | Funktion |
|---|---|
| `__init__.py` | Explicitly offline, draft-only Rule-Spike — **kein** RUML-Runtime |
| `ruml_adapter.py` | Offline RUML 1.0.0-Profile (kein allgemeiner Parser/JSONata-VM) |
| `tool_contracts.py` | Geschlossene Request-Schemas + strikter bounded JSON-Transport (jsonschema) |
| `agent_tools.py` | Experimenteller lokaler Dispatcher (Agent-Bytes = Daten, nie Prozess-Argumente) |
| `transfer.py` | Deterministische Context-Projektion für vertraute S1-Outputs (Regeln M01/M02) |

---

## Wichtige Designprinzipien (über alle Pakete hinweg)

- **Determinismus:** keine Zeitstempel, keine Zufallswerte, sortierte Strukturen → gleiche Eingabe = gleiche Bytes.
- **Inhalts-addressiertes Hashing:** `sha256` durchgehend (Dokumente, Seiten, Nodes, Drafts).
- **Read-only / non-destructive:** viele Module schreiben explizit nicht (keine Review-Events, keine Historie, keine PDF-Neuextraktion).
- **Trennung von Ebenen:** OCR-Rohentwurf ≠ Originaltreue; *verified* = Buchaussage == unabhängige klassische Berechnung (kein Beweis der mathematischen Richtigkeit, keine menschliche Freigabe).
- **Bounded Inputs:** Größen-Limits, strikte Region-/Page-Validierung, `additionalProperties=False` in Schemas.
- **Provenance:** `document_sha256`, `source_candidates`, signierte Belege (Tokens), Journal als Zustandsautorität.

## Hinweise

- `sciencepdf_v4/selection.py` existiert **nicht** (wird in `web.py` als `from .pipeline import selection` importiert — es ist eine Funktion/Variable in `pipeline.py`, kein separates Modul).
- Sehr große Dateien (`web.py` 1179 Zeilen, `review_engine.py` 670, `knowledge_store.py` 699, `page_review.py` 559, `source_candidates.py` 743, `control.py` 614, `review_gate.py` 503) wurden im Header/Docstring gelesen, nicht Zeile für Zeile.
