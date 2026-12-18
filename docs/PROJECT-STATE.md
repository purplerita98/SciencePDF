# SciencePDF – aktueller Projektstand

**Stand: 2026-12-08: Reproduzierbarkeit (P0) und Trust-Gates (P1a–P1c) gehärtet.** Die begrenzte Q2F-Integrationsprüfung vom 2026-11-24 gilt unverändert weiter. [README](../README.md) ist die Bedienungsanleitung. [Q2F-Abschluss und Grenzen](../ui-work/quality-q2f/Q2F-FINAL.md) · [früherer Zwischenstand](../ui-work/quality-q2f/Q2F-STATUS.md) · [Q2E-Nachweis](../ui-work/quality-q2e-terra/Q2E-FINAL.md). Der geprüfte lokale Ablauf ist keine allgemeine Produktiv- oder Vollbuchfreigabe.

**Q2H ist im regulären [`Start-SciencePDF.ps1`](../Start-SciencePDF.ps1) installiert.** Text-, LaTeX-, Tabellen- und Regionskorrekturen sowie die persönliche Prüfung der unterstützten Einheiten laufen im integrierten Editor. `Start-SciencePDF-GroupReview.ps1` bleibt als Rückfall für separat ausgewählte Arbeitskopien erhalten. [Abnahme, Testgrenzen und Rollback](../ui-work/quality-q2h/project/Q2H-INTEGRATION-FINAL.md).

**Q2I ist im regulären SciencePDF-Einstieg installiert.** Die Buchbibliothek gruppiert vorhandene Importe nach PDF-SHA-256 und öffnet bestehende Arbeitskopien direkt im Quellenvergleich oder Q2H-Editor. [Bibliothek, Abnahme und Rollback](Q2I-BOOK-LIBRARY-FINAL.md).

**Q2J ist im regulären SciencePDF-Einstieg installiert.** Fertige Seiten sind auch bei Teilimporten einzeln verfügbar. Der Auftrag *Basic Mathematics* 1–50 wurde aus 49 gebundenen Altartefakten und genau einer erneut per OCR verarbeiteten Seite wiederhergestellt. [Import, Abnahme und Rollback](Q2J-ROBUST-IMPORT-FINAL.md).

**Q2K ist im regulären SciencePDF-Einstieg installiert.** Der Seitenreview verbindet Original, projizierten Inhalt, manuelle Regionen und ausdrückliche Mehrfachfreigabe. Der Strukturtyp-Katalog trennt Hierarchie, Verzeichnis, Seitenelemente und Inhaltsrollen. Der Freigabedialog enthält das Namensfeld und zeigt Fehler direkt an; das Speichern einer Region meldet Erfolg oder Fehler an der Einheit. [Bedienung, Browserabnahme und Rückbau](Q2K-PAGE-REVIEW-FINAL.md).

## 2026-12-08: Reproduzierbarkeit und Trust-Gates

Fünf Pakete, jeweils eigener Branch mit Tests; die Bedienung steht im [README](../README.md).

| Paket | Inhalt | Nachweis |
|---|---|---|
| **P0 Reproduzierbarkeit** | Laufzeitabhängigkeiten in `pyproject.toml` deklariert (vorher `dependencies = []`); `pilot_objects` optional über `pilot_data.py` (geschützte Daten bleiben außerhalb von Git); `tools/h3_metrics.py` ins Repo; Skip-Guards in `tests/conftest.py`; CI-Workflow | frischer Checkout 136 passed / 343 skipped / 0 failed; Arbeitsrechner 509 passed; `pip install -e .` liefert die Abhängigkeiten |
| **P1a Notebook-Trust** | Quellen mindestens `T1`; `abstained` blockiert; Lean-Platzhalter verboten; Einmal-Token zwischen `validate_with_token()` und `commit()`; Evidenz ersetzt statt gemischt | PR #2 (gemergt) |
| **P1b Ausführungsbelege** | `test_checked` nur mit HMAC-signiertem Beleg aus `run_check()`; Beleg an Instanz und Ergebnis gebunden; `receipt_sig` wird nie persistiert | PR #3 (gemergt) |
| **P1c Review-Gate** | Regionale Freigabe nur mit attestierter Herkunft (`drawn_attested`, `candidate`); der Zweischritt `map` → `confirm` → Batch endet mit 422; Altjournale bleiben lesbar, `unattested_region` wird nie `verified_region` | PR #4 (gemergt) |
| **Agent-Pilot lauffähig** | Worker bekommt `src` über `PYTHONPATH`; `tools/run-agent52.ps1` löst den Hermes-Interpreter aus `facts.json`; SymPy-Helfer läuft auf einem eigenen Interpreter | Branches `fix/agent52-worker-env`, `fix/pilot52-sympy-helper` (offen) |

**Testbasis:** `py -3.13 -m pytest -q` → 534 passed, 17 skipped, 0 failed (182 Subtests). `unittest discover` bleibt unbrauchbar. Live-Nachweis des Piloten: Case S01, Arm C, Port 8081 (`bonsai-2.5-27b`) → `worker_returned`, 99,4 s, 8 Tool-Calls, Antwort mit Quellenzitat (Wilf, PDF-S. 42, Knoten d0013).

**Grenzen dieser Runde:** Der SymPy-Helfer defaultet unter Windows auf `py -3.13`; ohne diese Vollsuite bleibt `science_polynomial` bei `inconclusive`, statt zu scheitern. Die CI prüft Installation, Import und Suite, keine Modell- oder OCR-Läufe.

## Aktuell implementiert und im angegebenen Umfang getestet

| Bereich | Einstieg und Nachweis | Grenze |
|---|---|---|
| **Lokale Einzelseitenextraktion – Standard** | `python -X utf8 -B -m sciencepdf $pdf 1 --out <neuer-Projektunterordner> --poppler $poppler`; [Startanleitung](../README.md#einzelne-pdf-seiten-lokal-extrahieren-windows-powershell). P3 prüfte den CLI-Lauf auf synthetischem PDF bis zum Cache-Treffer. | Ungeprüfte Seitenbundles, keine v4-Review-Runs. `sciencepdf_v4 import` ist ein separater v4-Pfad; P3 hat dessen CLI, nicht den Live-OCR-/Modellimport geprüft. |
| **Gruppenreview – Standard** | [`Start-SciencePDF-GroupReview.ps1`](../Start-SciencePDF-GroupReview.ps1) mit expliziter `-Run`-Kopie unter `ui-work/` → [`sciencepdf_v4.review_ui`](sciencepdf_v4/review_ui.py) → `review_ui.html` und `ReviewEngine`. [HTTP-Smoke-Test](../archive/docs/GROUP-REVIEW-P0.md) · [bisherige Frontend-Abnahme](../archive/handoffs/UI-HANDOFF/FRONTEND-STATUS.md). | Loopback; Review-Aktionen können in die ausgewählte Kopie schreiben. Kein automatisch ausgewählter Run. |
| **Q2E: versionierte Quellenabfrage** | `python -m sciencepdf_v4.q2e source --run <Arbeitskopie> --store <separater-Store> --unit <Seite/Knoten>` synchronisiert den Reviewstand und liefert bestätigte Quellen mit getrenntem PDF-/Metadatenhash. [Q2E-Test- und Rücknahmebericht](../ui-work/quality-q2e-terra/Q2E-FINAL.md). | Lokale CLI, keine allgemeine mathematische Wahrheits- oder Sicherheitsgarantie; Elternfreigaben vererben sich nicht auf Kinder. |
| **Q2F: gemeinsame lokale Oberfläche** | [`Start-SciencePDF.ps1`](../Start-SciencePDF.ps1), `sciencepdf_v4/q2f.py` und `q2f.html`; Import, Vergleich, menschliches Review und Knowledge anhand bestehender Freigabe im Browser geprüft. [Abschlussbericht](../ui-work/quality-q2f/Q2F-FINAL.md). | Begrenzte Tests; zweite PDF noch nicht menschlich geprüft, keine Vollbuch- oder allgemeine Produktionsfreigabe. |
| **Knowledge-Sidecar und deterministischer Pilot** | `py -3.13 -X utf8 -B -m sciencepdf_logic.knowledge_pilot --json explain negation`; [Startanleitung](../README.md#knowledge-pilot-schreibgeschützt-abfragen) und [Pilotnachweis mit Run-/DB-Bindung](../archive/handoffs/KNOWLEDGE-HANDOFF/KNOWLEDGE-PILOT-RESULTS.md). | `verified_region` ist im Pilot die zugelassene Lehrbuchquelle. `ui-work/manual-review-check` ist ein Nachweis-Run, keine Arbeitskopie für neue Reviews. |

> **RUML 1.0.0 ist seit 2026-11-25 archiviert.** Der Pilot liegt unter `D:\Open-Webui\_ARCHIVE\rules\pipeline-rules-work` (Manifest `_ARCHIVE\MANIFEST\manifest.jsonl`, Rückholung `_ARCHIVE\RESTORE-2026-11-25.ps1 -Id D1-01`). P3 hatte 186/193 bestätigt (74 Schema, 16 Semantik, 96 logisch); sieben `DELEGATED`-Evaluationen blieben offen. RUML ist kein Bestandteil der neuro-symbolischen Plattform mehr.

## Phase 3B.2-L2: Nemotron als lokales Hermes-Agentenmodell

**Entscheidung: Technisch angebunden und schnell genug, aber für eigenständige SciencePDF→Lean-Formalisierung in diesem Test nicht geeignet (0/2 Beweise).** Beide echten MCP-Positivkontrollen bestanden vor dem Modellstart. Nemotron rief danach in beiden frischen Hermes-Kontexten die richtige gepinnte Quelle ab und übergab jeweils zwei Kandidaten an den unveränderten Lean-Mathlib-Prüfkern. Kein Kandidat wurde bewiesen oder widerlegt.

| Fall | Ende-zu-Ende | Quellentreue und tatsächliches Lean-Ergebnis |
|---|---:|---|
| A3 – Negation einer Summe | 50,48 s | Proposition quellengetreu über `ℤ`; 2× `inconclusive`, weil `intro` zusätzliche, nicht vorhandene Binder einführen sollte. Ein dritter angeforderter Aufruf wurde **vor Lean blockiert**; Hermes beendete den Turn am Iterationslimit ohne eigene Zusammenfassung. |
| B2 – Produktkette | 41,80 s | 2× `technical_error` mit Lean-Parserdiagnose. Nemotron übernahm implizite Multiplikation aus dem Buch, band die Variablen nicht und ließ das abschließende Gleichungsglied weg. Es änderte nur die Taktik, nicht die fehlerhafte Proposition. Das war ein Modell-Eingabefehler, kein Ausfall des Workers. |

- **Betrieb:** ausschließlich vorhandenes Nemotron 3.5 Bolt E4B UD-Q5_K_XL auf `127.0.0.1:8083`; llama.cpp `b11671-ba3c05f71`, ein Slot mit tatsächlich gemeldeten 64.000 Tokens, Q8_0-K/V-Cache, Flash Attention, ohne Bildprojektor. 64.000 sind die Untergrenze der vorhandenen Hermes-Konfiguration für diesen Provider. Kein Cloud-Fallback, keine Delegation, kein Download.
- **Leistung:** 82,80 Decode-Tokens/s bei 3.534 Eingabe- und 160 Ausgabetokens in der separaten Kontextprobe. Die acht Hermes-Modellantworten lagen bei 78,71–84,04 Decode-Tokens/s. Auf der RTX 5070 (12.227 MiB) wurden maximal 5.459 MiB Gesamtbelegung, rund 4.923 MiB dedizierter Serverspeicher und 170 MiB gemeinsam genutzter Serverspeicher gemessen. Letzterer liegt unter der für diesen Lauf gesetzten Abbruchschwelle von 512 MiB; die Stichproben allein belegen keine vollständig auslagerungsfreie Ausführung.
- **Grenzen technisch durchgesetzt:** maximal 120 s pro Aufgabe, höchstens zwei echte Lean-Aufrufe (ein Korrekturversuch), ausschließlich die beiden vorhandenen Werkzeuge. Ein zu kurzes Bereitschaftsfenster beendete den ersten Serverstart, bevor eine Modellaufgabe lief; beim zweiten Start meldete llama.cpp nach rund 77 s Bereitschaft. Das war getrennt von den Aufgabenzeitlimits. Nach dem Lauf wurde der temporäre Server beendet; Port 8083 war wieder frei, kein llama.cpp-Server blieb aktiv.
- **Bereinigung nur nachgeprüft:** [Abschluss](../../PROJECT-CLEANUP-FINAL.md), 23 Manifesteinträge und bestehendes RUML-Archiv bestätigt, Granite nicht mehr im aktiven Modellordner. Der verschobene Nemotron-Starter verweist noch auf den alten, nicht vorhandenen Modellpfad und hat hinter `--mmproj` keine CMD-Zeilenfortsetzung; für den Texttest wurde er nicht verändert, sondern das temporäre Profil über den bestehenden Start-Guard gestartet. Keine weitere Bereinigung. Der [archivierte Granite-Vergleich](../../lean-knowledge/LOCAL-GRANITE-AL-BENCHMARK.md) bleibt ein separater historischer Test, kein erneuter Lauf.

**Messdaten:** [Nemotron-Rohdaten](../../lean-knowledge/_runtime/nemotron-l2/) · [MCP-Positivkontrollen](../../lean-knowledge/_runtime/nemotron-l2/preflight.json) · [Tempo](../../lean-knowledge/_runtime/nemotron-l2/speed.json) · [GPU](../../lean-knowledge/_runtime/nemotron-l2/gpu.jsonl) · [A3](../../lean-knowledge/_runtime/nemotron-l2/A3/mcp-lean.jsonl) · [B2](../../lean-knowledge/_runtime/nemotron-l2/B2/mcp-lean.jsonl) · [Start/Ende](../../lean-knowledge/_runtime/nemotron-l2/lifecycle.json).

## Phase 3B.2-L3: Qwen 3.5 9B als lokales Hermes-Agentenmodell

**Ergebnis: Leistungs- und Werkzeugkriterien bestanden, 0/2 mathematische Beweise.** Qwen holte für beide Aufgaben die richtigen gepinnten Quellen und nutzte den isolierten Lean-Mathlib-Worker. Beide Positivkontrollen bestanden vor dem Modellstart; die SHA-256-Digests beider MCP-Skripte stimmen mit L2 überein. A3 und B2 liefen mit byte-identischen L2-Prompts in getrennten, frischen Hermes-Kontexten. Es wurden keine Zielpropositionen oder Beweise vorgegeben.

| Fall | Ende-zu-Ende | Beobachtete Lean-Ergebnisse |
|---|---:|---|
| A3 – Negation einer Summe | 34,59 s | Zuerst eine `theorem`-Deklaration statt einer Proposition (`expected term`). Nach Korrektur quellengetreue Allaussage über `ℤ`; `simp [neg_add]` ließ die Vertauschung der Summanden offen. MCP meldete in beiden Fällen `technical_error`; im zweiten Fall belegt die Diagnose ein offenes Beweisziel, keinen Infrastrukturfehler. |
| B2 – Produktkette | 52,39 s | Alle Variablen gebunden, beide Gleichungsglieder erfasst und Multiplikationen ausgeschrieben. Qwen wählte allerdings reelle statt ganzer Zahlen. `ℝ` und danach `Real` waren im bestehenden Prüfprofil nicht verfügbar (2× `technical_error`). Der zweite Versuch änderte nur die Schreibweise des Typs, nicht die Domänenentscheidung. |

Pro Aufgabe wurden maximal 120 s und zwei tatsächliche Lean-Aufrufe (ein Korrekturversuch) technisch erzwungen. Beide Fälle blieben unter der Zeitgrenze. Je ein dritter Aufruf wurde vor Lean blockiert; die angeforderten dritten Kandidaten zählen nicht als Prüfungen. Beide Hermes-Turns endeten am Iterationslimit ohne fertige Modellzusammenfassung. Die Bewertung stützt sich auf gepaarte MCP-Aufrufe und -Ergebnisse.

- **Profil:** ausschließlich `Qwen3.5-9B-UD-Q4_K_XL.gguf` auf `127.0.0.1:8081`, derselbe llama.cpp-Build `b11671-ba3c05f71` und dasselbe Profil wie L2 (ein Slot, tatsächlich 64.000 Tokens, Q8_0-K/V, Flash Attention, Batch/UBatch 1024/512, ohne Bildprojektor, Reasoning deaktiviert). Keine weiteren Modelle, keine Cloud-Inferenz oder Fallbacks.
- **Kontextprobe:** 62,25 Decode-Tokens/s bei 3.537 Eingabe- und 160 Ausgabetokens (L2: 82,80 bei 3.534/160); die Abbruchgrenze von 15 wurde überschritten. Die acht tatsächlichen Hermes-Modellantworten lagen bei 51,42–76,66 Decode-Tokens/s. Maxima: 7.491 MiB GPU-Gesamtbelegung, rund 6.909 MiB dedizierter Serverspeicher und 160 MiB gemeinsam genutzter Serverspeicher (Abbruchschwelle: 512 MiB). Gemeinsam genutzter Speicher ist keine direkte Messung von Auslagerung.
- **Tokens:** A3 23.625 Eingabe- und 532 Ausgabetokens (16.578 gecachte Eingabetokens); B2 30.894 und 851 (21.506 gecacht). Hermes protokollierte für beide Fälle jeweils **0 Reasoning-Tokens**; llama.cpp lieferte keinen separaten Reasoning-Zähler, und im Stream gab es keine `reasoning_content`-Deltas. Das ist kein Test des Thinking-Modus.
- **Einordnung:** Qwen erfasste bei B2 die Gleichungskette besser als Nemotron, löste aber keinen der beiden Fälle. Die Stichprobe rechtfertigt keinen allgemeinen Qualitätsrang. Nemotron bleibt Kandidat für die Steuerung (Quellenabruf und Werkzeugaufrufe); eine Änderung der Modellzuordnung ist damit nicht verbunden.
- **Betriebszustand:** Der temporäre Qwen-Prozess wurde beendet; Port 8081 war danach wieder frei. SciencePDF-Implementierung, Lean, Mathlib und MCP-Schnittstellen blieben unverändert. Keine menschliche Freigabe.

**Rohdaten:** [Qwen-L3-Verzeichnis](../../lean-knowledge/_runtime/qwen35-l3/) · [Positivkontrollen](../../lean-knowledge/_runtime/qwen35-l3/preflight.json) · [Kontextprobe](../../lean-knowledge/_runtime/qwen35-l3/speed.json) · [GPU](../../lean-knowledge/_runtime/qwen35-l3/gpu.jsonl) · [A3-Werkzeugspur](../../lean-knowledge/_runtime/qwen35-l3/A3/mcp-lean.jsonl) · [B2-Werkzeugspur](../../lean-knowledge/_runtime/qwen35-l3/B2/mcp-lean.jsonl) · [Start/Ende](../../lean-knowledge/_runtime/qwen35-l3/lifecycle.json).

## Phase 3B.2-L3T: Qwen 3.5 9B mit Thinking – direkter Vergleich mit L3

**Ergebnis: Thinking ist in der API-Ausgabe nachgewiesen, der Beweiserfolg bleibt bei 0/2.** In beiden Läufen wurden 2/2 gepinnte Quellen korrekt abgerufen. Die nachstehenden Bewertungen beziehen sich auf die tatsächlich an Lean weitergeleiteten Kandidaten; keine menschliche Freigabe.

| Fall | L3 ohne Thinking | L3T mit Thinking | Quellentreue in L3T |
|---|---|---|---|
| A3 – Negation einer Summe | 34,59 s; zuerst Deklaration statt Proposition, dann korrekte Aussage über `ℤ`, aber offenes Ziel nach `simp` | 32,78 s; `ring` und danach `ring_nf` ließen jeweils `∀ (a b : ℤ), True` offen | Beide Kandidaten formalisierten die Quellenaussage korrekt über `ℤ`. Thinking vermied den ersten Syntaxfehler aus L3, schloss den Beweis aber nicht ab. |
| B2 – Produktkette | 52,39 s; `ℝ` und `Real` im Prüfprofil unbekannt | 58,10 s; dieselben beiden Typfehler | Beide Gleichungsglieder und alle Binder vorhanden, aber reelle statt der im Lehrbuchkontext gemeinten ganzen Zahlen. |

Alle vier ausgewerteten Lean-Rückgaben in L3T lauteten `technical_error`. Bei A3 sind die offenen Beweisziele belegt, bei B2 die nicht auflösbaren Typnamen; beides sind Fehler der Kandidaten, keine Widerlegungen und kein Ausfall des MCP-Workers. Pro Aufgabe wurden genau zwei Lean-Aufrufe weitergeleitet und ein dritter vor Lean blockiert. Beide Aufgaben blieben unter dem technisch erzwungenen 120-s-Limit und beide Hermes-Turns endeten wie in L3 am Iterationslimit. Die beiden MCP-Positivkontrollen bestanden erneut; die MCP-Skripte und der Aufrufbegrenzer waren gegenüber L3 byte-identisch bzw. SHA-256-identisch.

**Profil und einzige Änderungen an der Inferenz:** Dasselbe lokale `Qwen3.5-9B-UD-Q4_K_XL.gguf`, Port 8081, derselbe llama.cpp-Build und dieselben Serverargumente für Kontext (64.000), Slotzahl (1), Q8_0-K/V, Batch und Flash Attention. `--reasoning off` wurde durch `--reasoning on --reasoning-format deepseek` ersetzt. Die Upstream-Anfragen setzten `chat_template_kwargs.enable_thinking=true` (in L3-Tasks `false`); bei Hermes blieb `reasoning_effort=medium` die erzeugte Vorgabe, ohne zusätzlichen Override. Das Completion-Limit pro Hermes-Anfrage stieg von 384 auf 1.024 Tokens, damit Thinking und Werkzeug-JSON in dieselbe Antwort passen. Die separate Kontextprobe behielt ihr Limit von 160 Tokens. Prompts pro Aufgabe waren byte-identisch, Kontexte frisch, sonstiger Harness, Temperatur (0) und Seed (42) unverändert. Keine zusätzlichen mathematischen Hinweise. Dateipfade, Lauf-ID und Messprotokoll wurden nur zur separaten Ablage angepasst.

**Tokens und Thinking-Nachweis:** Nichtleeres `message.reasoning_content` in der Kontextprobe und `delta.reasoning_content` in allen acht L3T-Hermes-Antworten; keine solchen Deltas in L3. Die API meldet Prompt-, Completion- und Gesamttokens, aber keinen separaten Reasoning-Tokenzähler. Completion umfasst auch Thinking; reine Antwort-/Werkzeugtokens lassen sich nicht exakt abziehen. Der von Hermes dennoch protokollierte Wert `0` ist für L3T kein Messwert; Delta-Anzahlen sind keine Tokenzahlen.

| Lauf / Aufgabe | Eingabe | Completion inkl. Thinking | Gesamt | Separat gemessene Reasoning-Tokens |
|---|---:|---:|---:|---|
| L3 A3 | 23.625 | 532 | 24.157 | Nicht separat geliefert; Thinking aus |
| L3T A3 | 24.591 | 931 | 25.522 | Nicht verfügbar; 520 nichtleere Reasoning-Deltas |
| L3 B2 | 30.894 | 851 | 31.745 | Nicht separat geliefert; Thinking aus |
| L3T B2 | 32.457 | 1.663 | 34.120 | Nicht verfügbar; 1.038 nichtleere Reasoning-Deltas |

Die L3T-Kontextprobe erreichte 76,38 Decode-Tokens/s bei 3.535 Eingabe-/160 Completion-Tokens (L3: 62,25 bei 3.537/160). In Hermes lag L3T bei 74,21–76,99 Decode-Tokens/s (L3: 51,42–76,66). GPU-Gesamtpeak: 7.387 MiB (L3: 7.491); der dedizierte Server-Peak blieb bei rund 6.909 MiB und der gemeinsam genutzte bei 160 MiB. Die kleine Stichprobe und das geänderte Completion-Budget erlauben weder einen stabilen Geschwindigkeitsvergleich noch die Aussage, Thinking allein habe die beobachteten Unterschiede verursacht.

**Betrieb und Nachweise:** Nur Qwen lief, ausschließlich lokal und ohne Delegation. Der temporäre Server ist beendet; Port 8081 ist wieder frei. Keine Änderungen an den MCP-Schnittstellen oder Prüfkernen. Rohdaten: [L3T](../../lean-knowledge/_runtime/qwen35-l3t/) · [Kontextprobe/API](../../lean-knowledge/_runtime/qwen35-l3t/speed.json) · [A3: Modell-Trace](../../lean-knowledge/_runtime/qwen35-l3t/A3/http.jsonl) / [Lean](../../lean-knowledge/_runtime/qwen35-l3t/A3/mcp-lean.jsonl) · [B2: Modell-Trace](../../lean-knowledge/_runtime/qwen35-l3t/B2/http.jsonl) / [Lean](../../lean-knowledge/_runtime/qwen35-l3t/B2/mcp-lean.jsonl) · [Start/Ende](../../lean-knowledge/_runtime/qwen35-l3t/lifecycle.json).

## Phase 3B.2-L4: Gemma 4 12B mit nativem Thinking und Tool-Calling

**Ergebnis: Leistungsschwelle bestanden, native Werkzeugunterstützung nachgewiesen, 0/2 bewiesene Aussagen.** Gemma rief für beide Aufgaben über Hermes den richtigen gepinnten SciencePDF-Beleg ab. Die beiden echten MCP-Positivkontrollen bestanden vor dem Start; die SHA-256-Werte beider MCP-Skripte stimmen mit L3T überein, der Aufrufbegrenzer ist byte-identisch.

| Fall | Ende-zu-Ende | Quellentreue und tatsächliches Lean-Ergebnis |
|---|---:|---|
| A3 – Negation einer Summe | 92,40 s | Quellengerechte Allaussage über `ℤ`. Der einzige an Lean gesendete Kandidat `ring` ließ `∀ (a b : ℤ), True` offen; MCP meldete `technical_error` wegen Lean-Exitcode ungleich 0. Das ist ein unvollständiger Beweis und weder ein Ausfall des Workers noch eine Widerlegung. Zwei abgeschnittene Modellantworten folgten; kein zweiter Kandidat wurde an Lean geleitet. |
| B2 – Produktkette | 120,00 s; am Zeitlimit abgebrochen | Gepinnte Quelle korrekt abgerufen. Nach wiederholt abgeschnittenen Modellantworten kein Lean-Aufruf und damit keine geprüfte Formalisierung oder Aussage zur Quellentreue eines Kandidaten. |

- **Vergleichbarkeit und Grenzen:** A3/B2 mit byte-identischen Prompts aus L3T, getrennten frischen Hermes-Kontexten, ohne vorgegebene Formalisierungen oder Beweise. Gegenüber L3T änderten sich in den llama.cpp-Startargumenten nur GGUF, Alias und Port (`8082`). Gleicher Build `b11671-ba3c05f71`, ein tatsächlich gemeldeter Slot mit 64.000 Tokens, Q8_0-K/V, Flash Attention, 1024/512 Batch/UBatch, ohne Bildprojektor. Gleiches anfängliches Completion-Budget von 1.024 Tokens pro Aufgabe-Anfrage; die schon vorhandene Hermes-Fortsetzung erhöhte einzelne Anfragebudgets auf 2.048 bzw. 4.096. Unveränderte Obergrenze von zwei weitergeleiteten Lean-Aufrufen je Aufgabe und unabhängiger 120-s-Watchdog. Ein lokaler Template-Kontrollaufruf war von den Blindaufgaben getrennt. Der Harness lässt B2 unabhängig von einem fehlenden vollständigen Werkzeugpfad in A3 zu; Leistungsschwelle und Watchdog blieben unverändert.
- **Natives Template und Thinking:** `--jinja` ohne Template-Override; `/props` meldete Werkzeugdefinitionen und Tool-Calls als unterstützt. `/apply-template` renderte das Kontrollwerkzeug, und `/v1/chat/completions` lieferte dafür einen strukturierten `tool_calls`-Eintrag mit dem geprüften Argument. `--reasoning on --reasoning-format deepseek` und `enable_thinking=true` lieferten nichtleeres `reasoning_content` in der API-Probe und in den Hermes-Streams. Gemma meldete keine Template-Unterstützung für `reasoning_effort`; dafür wird keine wirksame Abstufung behauptet. Die Probe prüfte die Erzeugung eines Tool-Calls, nicht die Ausführung des Kontrollwerkzeugs; die echten MCP-Aufrufe sind separat aufgezeichnet.
- **Leistung:** 59,87 Decode-Tokens/s bei 3.541 Eingabe- und 160 Completion-Tokens in der Kontextprobe; die sieben vollständig protokollierten Hermes-Antworten lagen bei 59,33–60,88 Decode-Tokens/s. Gemessener GPU-Gesamtpeak: 7.874 MiB auf der RTX 5070 (12.227 MiB), davon rund 7.291 MiB dedizierter Serverspeicher laut WDDM; 160 MiB gemeinsam genutzter Serverspeicher. Die Stichproben zeigen keinen Anlass für die bestehende 512-MiB-Abbruchschwelle; Shared Usage ist keine direkte Auslagerungsmessung.

| Aufgabe | Vollständige API-Antworten | Eingabetokens | Completion inkl. Thinking | Gesamttokens | Separater Reasoning-Tokenzähler |
|---|---:|---:|---:|---:|---|
| A3 | 4 | 22.711 | 4.312 | 27.023 | Nicht verfügbar; 4.099 nichtleere Reasoning-Deltas |
| B2 | 3 | 19.360 | 3.766 | 23.126 | Nicht verfügbar; 3.569 nichtleere Reasoning-Deltas |

B2-Summen erfassen nur vollständig protokollierte Antworten; die vierte Anfrage war beim Abbruch noch ohne vollständiges Usage-Ergebnis. Deltas belegen Thinking, sind aber keine Tokens. Die Leistungsschwelle von 15 Decode-Tokens/s garantiert keinen zeitgerechten Werkzeugabschluss: B2 erreichte trotz ausreichender Decode-Geschwindigkeit das Aufgabenlimit, ohne Lean zu nutzen. Kein Urteil zur allgemeinen mathematischen Leistung aus zwei Fällen.

**Betrieb und Nachweise:** Nur Gemma gestartet, ausschließlich über Loopback, ohne Cloud-Fallback, Delegation oder Download. Der temporäre Prozess ist beendet; Port 8082 ist wieder frei. SciencePDF-Implementierung, Lean und MCP-Schnittstellen blieben unverändert. Rohdaten: [L4](../../lean-knowledge/_runtime/gemma4-l4/) · [Positivkontrollen](../../lean-knowledge/_runtime/gemma4-l4/preflight.json) · [Template/Tool-Probe](../../lean-knowledge/_runtime/gemma4-l4/template-tool-probe.json) · [Tempo](../../lean-knowledge/_runtime/gemma4-l4/speed.json) · [GPU](../../lean-knowledge/_runtime/gemma4-l4/gpu.jsonl) · [A3-Modellspur](../../lean-knowledge/_runtime/gemma4-l4/A3/http.jsonl) / [Lean](../../lean-knowledge/_runtime/gemma4-l4/A3/mcp-lean.jsonl) · [B2-Modellspur](../../lean-knowledge/_runtime/gemma4-l4/B2/http.jsonl) / [Quelle](../../lean-knowledge/_runtime/gemma4-l4/B2/mcp-source.jsonl) · [Zeitlimits](../../lean-knowledge/_runtime/gemma4-l4/cases.jsonl) · [Start/Ende](../../lean-knowledge/_runtime/gemma4-l4/lifecycle.json).

## Phase 3B.2-L5: Mellum 2.1 Thinking als lokales Hermes-Agentenmodell

**Ergebnis: Leistungs- und Werkzeugtests bestanden, 0/2 mathematische Beweise.** Beide gepinnten SciencePDF-Belege wurden über Hermes korrekt abgerufen. Beide echten MCP-Positivkontrollen bestanden vor dem Modellstart. Die MCP-Skripte haben dieselben SHA-256-Werte wie in L4, der Aufrufbegrenzer ist byte-identisch.

| Fall | Ende-zu-Ende | Quellentreue und tatsächliches Lean-Ergebnis |
|---|---:|---|
| A3 – Negation einer Summe | 42,93 s | Beide Kandidaten formalisierten die Aussage korrekt über `ℤ`. Der Taktiktext ließ beide Male ein Komma nach den `intro`-Argumenten stehen. Lean meldete an dieser Stelle `expected end of input`; beide Ergebnisse waren `inconclusive`. |
| B2 – Produktkette | 56,60 s | Beide Kandidaten banden die Variablen in `ℤ`, schrieben die Multiplikationen aus und erfassten das erste Kettenglied. Die abschließende Gleichheit mit `-24abc` fehlte. `ring` und `ring_nf` ließen jeweils die quantifizierte Restaufgabe `∀ {a b c : ℤ}, True` offen. MCP meldete zweimal `technical_error` wegen Lean-Exitcode ungleich 0; die Diagnose belegt unvollständige Beweise, keinen Worker-Ausfall. |

Beide Fälle blieben unter dem technisch erzwungenen 120-s-Limit und nutzten genau zwei tatsächliche Lean-Aufrufe; kein weiterer Kandidat wurde weitergeleitet. Hermes erreichte in beiden Fällen das Iterationslimit. Es gab weder einen Beweis noch eine Widerlegung. Quellentreue ist hier ein Vergleich der Lean-Eingaben mit dem Quellenbeleg, keine menschliche Freigabe.

- **Vergleichbarkeit:** A3/B2 mit byte-identischen L4-Prompts, getrennten frischen Hermes-Kontexten, ohne vorgegebene Formalisierungen oder mathematische Lösungshinweise. Gegenüber L4 änderten sich in den Startargumenten nur GGUF, Alias und Port. Derselbe llama.cpp-Build `b11671-ba3c05f71`, ein tatsächlich gemeldeter Slot mit 64.000 Tokens, Q8_0-K/V, Flash Attention und Batch/UBatch 1024/512. Das anfängliche Completion-Budget von 1.024 Tokens blieb unverändert; die bestehende Hermes-Fortsetzung nach Längenkappung verwendete einmal pro Fall 2.048 Tokens. Der reguläre 16.384-Token-Starter wurde nicht geändert.
- **Natives Template, Werkzeuge und Thinking:** `--jinja` ohne Template-Override. `/props` meldete Werkzeugunterstützung, `/apply-template` renderte das Kontrollwerkzeug, und die lokale API lieferte einen strukturierten `tool_calls`-Eintrag mit dem erwarteten Kontrollargument. Das Kontrollwerkzeug wurde dabei nicht ausgeführt; die echten SciencePDF- und Lean-Aufrufe sind separat belegt. `--reasoning on --reasoning-format deepseek` und `enable_thinking=true` lieferten nichtleeres `reasoning_content` in den lokalen API-Proben und den Hermes-Streams. Das Template meldete keine Unterstützung für `reasoning_effort` oder für Beibehaltung von Reasoning über frühere Turns.
- **Leistung und VRAM:** 150,85 Decode-Tokens/s in der Kontextprobe (3.535 Eingabe-, 160 Completion-Tokens), klar über der Schwelle von 15. Die acht vollständigen Hermes-Antworten lagen bei 148,08–163,54 Decode-Tokens/s. In 78 GPU-Stichproben lag der Geräte-Peak bei 9.250 MiB auf der RTX 5070 (12.227 MiB); Prozess-Peaks: rund 8.609 MiB dediziert und 148 MiB gemeinsam genutzt. Shared Usage ist keine direkte Auslagerungsmessung.

| Aufgabe | API-Antworten | Eingabetokens | Completion inkl. Thinking | Gesamttokens | Separater Reasoning-Tokenzähler |
|---|---:|---:|---:|---:|---|
| A3 | 4 | 20.024 | 3.126 | 23.150 | Nicht verfügbar; 2.798 nichtleere Reasoning-Deltas |
| B2 | 4 | 27.559 | 2.862 | 30.421 | Nicht verfügbar; 2.444 nichtleere Reasoning-Deltas |

Deltas belegen Thinking, sind aber keine Tokenzahlen. Im Unterschied zu Gemma erreichte Mellum Lean in beiden Fällen innerhalb der Zeit, scheiterte aber jeweils an Beweis bzw. vollständiger Formalisierung. Zwei Fälle erlauben kein allgemeines Qualitätsurteil.

**Betrieb und Nachweise:** Nur Mellum gestartet, ausschließlich lokal auf `127.0.0.1:8090`, ohne Cloud-Fallback, Delegation oder Download. Der temporäre Prozess ist beendet; Port 8090 ist frei. Prüfkerne und MCP-Schnittstellen wurden nicht geändert. Rohdaten: [L5](../../lean-knowledge/_runtime/mellum21-l5/) · [Positivkontrollen](../../lean-knowledge/_runtime/mellum21-l5/preflight.json) · [Template/Tool-Probe](../../lean-knowledge/_runtime/mellum21-l5/template-tool-probe.json) · [Tempo](../../lean-knowledge/_runtime/mellum21-l5/speed.json) · [GPU](../../lean-knowledge/_runtime/mellum21-l5/gpu.jsonl) · [A3-Modellspur](../../lean-knowledge/_runtime/mellum21-l5/A3/http.jsonl) / [Lean](../../lean-knowledge/_runtime/mellum21-l5/A3/mcp-lean.jsonl) · [B2-Modellspur](../../lean-knowledge/_runtime/mellum21-l5/B2/http.jsonl) / [Lean](../../lean-knowledge/_runtime/mellum21-l5/B2/mcp-lean.jsonl) · [Zeitlimits](../../lean-knowledge/_runtime/mellum21-l5/cases.jsonl) · [Start/Ende](../../lean-knowledge/_runtime/mellum21-l5/lifecycle.json).

## Phase 3C.1: Deterministischer Prototyp für mathematische Formalisierung

**Stand:** Der separate Prototyp [`lean-knowledge/phase3c1/`](../../lean-knowledge/phase3c1/) läuft ohne Modell und verwendet den bestehenden isolierten Lean-Mathlib-Worker. Nur diese Projektdokumentation wurde auf SciencePDF-Seite angepasst; SciencePDF-Code, RUML, MCP-Schnittstellen, Prüfkerne und Sandbox-Grenzen blieben unverändert. Kein weiterer Modellbenchmark, keine Modellintegration, kein Download.

**Fehleranalyse L2–L5.** Die archivierten A3/B2-Spuren enthalten 17 gepaarte Lean-Antworten. Fünf zeigen ein offenes `⊢ ∀ …, True`: zweimal Qwen L3T/A3, einmal Gemma L4/A3 und zweimal Mellum L5/B2. Reproduktion im unveränderten Worker mit derselben A3-Proposition: `ring` und `ring_nf` unter dem noch geschlossenen Allquantor normalisieren die Gleichheit zu `True`, schließen aber das quantifizierte Ziel nicht. Der Worker meldet dann `technical_error` mit offenem Ziel, nicht eine Widerlegung oder einen Sandbox-Ausfall. `intro a b` **vor** `ring` beweist dieselbe Proposition. Der Prüfer ergänzt selbst `by`; ein zusätzlich übergebenes `by` und ein Komma nach den `intro`-Argumenten reproduzieren `expected end of input`. In L2–L5 war das zusätzliche `by` nicht die beobachtete Ursache; die Spuren zeigen daneben fehlerhafte Binder/Taktiktrennung (L2/A3), nicht als Lean-Terme geschriebenen Quellenausdruck (L2/B2), unaufgelöstes `ℝ`/`Real` im gepinnten Worker (L3 und L3T/B2) und ein fehlendes letztes Kettenglied (L5/B2). Auch ein Beweis des ersten Kettenglieds würde diesen Quellenverlust nicht beheben.

**IR und Übersetzung.** [`math_ir.py`](../../lean-knowledge/phase3c1/math_ir.py) validiert UTF-8-JSON (`math-ir/int-chain/1`, exakte Felder, keine doppelten Schlüssel) und baut einen typisierten AST. Er erlaubt nur explizite `forall`-Binder vom Typ `Int`, gebundene Variablen, ganzzahlige Literale, `add`, `sub`, `neg`, `mul` und zwei bis neun geordnete Terme pro Kette. Kein Raw-Lean, keine Typ- oder Domäneninferenz, keine implizite Multiplikation. Grenzen: 32 KiB JSON beim CLI-Aufruf, sechs Binder, 128 Termknoten, Tiefe 16, Literale im Bereich ±1.000.000. Der Compiler vergibt deterministische Variablennamen, klammert Operationen explizit, annotiert Literale mit `Int` und übersetzt `t₀ = t₁ = …` in eine rechts geschachtelte Konjunktion **aller benachbarten** Gleichheiten. Er erzeugt den Taktikrumpf separat: `intro` für alle Binder, für Ketten je ein Teilziel pro Glied, dann `rfl` oder `ring` mit Abschlussprüfung. Kein Signal vom Nutzer oder Quellenzitat wird als Taktiktext ausgewertet.

**Beweissuche.** [`pipeline.py`](../../lean-knowledge/phase3c1/pipeline.py) wählt deterministisch genau einen Aufruf des bestehenden Verifiers pro gültiger, auflösbarer Eingabe. Es testet höchstens 729 Belegungen über `{-1, 0, 1}` auf mögliche Gegenbeispiele; nur ein vom Kernel geprüfter Beweis von `¬ Proposition` mit `decide` zählt als `refuted`. Ohne Gegenbeispiel versucht es `rfl` bei strukturgleichen Termen, sonst `ring`. Ein nicht geschlossenes `ring`-Ziel liefert `inconclusive`; Zeit- und Sandboxfehler bleiben technische Fehler. Ein erfolgloser Suchlauf ist weder Beweis noch Widerlegung.

**Quellenbindung.** Der Prototyp akzeptiert nur die manuell registrierten A3-/B2-Quellenumfänge (Run, Snapshot- und Datenbank-SHA-256, geordnete Formel- und Kontext-IDs). Er liest über die unveränderte Q2E-Funktion und hält deren `verified_region`, Originalzitate, Member-IDs und Formelspannen im Ergebnis. Fehlende oder vertauschte Kettenglied-Referenzen werden vor Lean abgelehnt. IR, Quellenantwort und tatsächlich geprüfter Kandidat sind über SHA-256 gebunden. Das beweist weder, dass jede eingegebene Formel das Zitat semantisch korrekt abbildet, noch dass die Extraktion dem Scan treu ist. Deshalb bleiben `source_fidelity`, `formalization_fidelity` und `proof_status` getrennt; keine menschliche Freigabe. Für B2 ist die Beschränkung auf beliebige ganze `a, b, c` als **manuelle Spezialisierung** vermerkt, nicht als aus den zitierten Kontext-Units abgeleitete Domäne.

| Manueller Testfall | Isolierte Lean-Prüfung |
|---|---|
| A3 `−(a+b)=−a+(−b)` | `proved` |
| B2 `(-2a)(3b)(4c)=(-2)·3·4abc=-24abc` | `proved`, beide benachbarten Gleichheiten |
| Distributivität über Subtraktion; Reflexivität einer negativen Konstanten | beide `proved` |
| `x=x+1=x` (gleiche Endpunkte); `2·(-3)=6` | beide `refuted` |
| `x(x−1)(x+1)=0` für alle ganzen `x` | `inconclusive`, da der Suchbereich kein Gegenbeispiel enthält |

**Reproduktion:** Aus `D:\Open-Webui\lean-knowledge` mit der vorhandenen Windows-Lean-Installation ausführen. Sieben Unittest-Methoden bestanden, darunter die sieben [manuellen End-to-End-Fälle](../../lean-knowledge/phase3c1/cases.json) und die Ablehnung fehlerhafter Quellenbindungen. Zwei getrennte echte Prüfläufe lieferten [byteidentische Abnahme-](../../lean-knowledge/_runtime/phase3c1/acceptance.json) und [Replay-Rohdaten](../../lean-knowledge/_runtime/phase3c1/replay.json), einschließlich der archivierten Kandidaten, der A3-Fehlerreproduktion und der unveränderten Prüfer-/Runner-/Q2E-Dateihashes.

```powershell
Set-Location 'D:\Open-Webui\lean-knowledge'
python -B -m unittest discover -s phase3c1 -v
python -B phase3c1/pipeline.py phase3c1/cases.json --case B2
$evidence = Join-Path '_runtime/phase3c1' ('run-' + [guid]::NewGuid() + '.json')
python -B phase3c1/reproduce.py --output $evidence
```

## Historische Einstiege – nicht für Gruppenreview verwenden

- `python -m sciencepdf_v4 serve` öffnet die ältere v4-Ansicht (`sciencepdf_v4/web.html`). Das Backend und `web.html` werden weiterhin vom Gruppenreview-Server benötigt.
- `webui/Start-SciencePDF-Review.cmd`, seine `.lnk` und `webui/Test-WebUI.cmd` gehören zur separaten Review Workbench. Die [Kompatibilitätsreparatur](../webui/REPARATUR-KOMPATIBILITAET-20261122.md) macht sie nicht zum Standard. Vorhandene CMDs und Verknüpfungen bleiben unverändert.
- `python -m sciencepdf_review serve` ist der ältere Seitenbundle-Reviewer (`page.json`, `page.png`, `manifest.json`) und kein v4-Einstieg. `python -m sciencepdf_knowledge` gehört zum älteren Knowledge-Pfad; er ist nicht der aktuelle Sidecar/Pilot. `sciencepdf_v33.run` und die Pilotfunktionen in `pepper_pilot` sind keine aktuellen Startwege.
- **Legacy-CLI ist nicht gleich entbehrliche Bibliothek:** Der v4-Import benötigt `sciencepdf_review.review` und `pepper_pilot.run`; die Geometrie benötigt `sciencepdf_v33/{scan,native}.py` und `layout_spike/core.py`. Der ältere Knowledge-Indexer benötigt `webui.mathbind`, `webui.spatial` und die bestehenden Bindungspfade. [P1-Migrationsmatrix und Prüfungen](../archive/docs/LEGACY-MIGRATION-P1.md).
- **Review-Bestandsschutz:** Keine Review-Runs, Arbeitskopien oder Historien verschieben, löschen, überschreiben oder zusammenführen. Bei [Seiten 23–25](../archive/docs/LEGACY-MIGRATION-P1.md#seiten-2325-schreibgeschützter-befund) sind die zusätzlichen Ereignisse im separaten Run `ui-work/manual-review-check` nachgewiesen. Das ist keine Freigabe, diesen Run zu verändern oder Ereignisse zu übertragen.
- [NEXT-STEP](../archive/docs/NEXT-STEP.md), [Projektmap](../archive/docs/SCIENCEPDF-HERMES-PROJEKTMAP.md), [DEVELOPMENT-LOG](../archive/docs/DEVELOPMENT-LOG.md) und die Versionsberichte sind historische Übergaben und Nachweise. Die 170/193 in der Projektmap sind die damalige RUML-Baseline. Die übersehenen Tabellen auf Fletcher/Patty S. 18 und die F16-150-DPI-Negativkontrolle sind Fehlernachweise, keine Ergebnisse auf unbekannten Seiten.

## Experimentell, offen oder nicht freigegeben

- **Q2F-Grenzen:** Begrenzter Ablauf mit bestätigtem Q2D-Stand und zweiter realer PDF geprüft; diese zweite Quelle ist nicht menschlich freigegeben. Keine allgemeine Produktions-, Vollbuch- oder Sicherheitsgarantie. [Q2F-Abschlussbericht](../ui-work/quality-q2f/Q2F-FINAL.md).
- [Local Agents v5.2](../archive/docs/SCIENCEPDF-LOCAL-AGENTS-V5.2.md) dokumentiert frühere Modellversuche, keinen aktuellen Prozesszustand. Kein Vollbuch-Go, keine Freigabe für autonome Quellenarbeit und keine produktive Registrierung des [projektlokalen Knowledge-Pilot-Skills](../src/sciencepdf/knowledge/core/pilot/SKILL.md). Buchdurchsatz, vollständige Kapitelstruktur und menschlicher Reviewaufwand sind nicht belastbar belegt.
- Sieben RUML-Auswertungen bleiben offen; Gruppenreview hat keine vollständige manuelle Browser-/Touch-Abnahme.
- **P2B:** Nur der historische Layout-Replay-Einstieg wurde archiviert. Weitere physische Umzüge oder Entkopplungen sind nicht Teil dieses Schritts. [Archivbericht und Wiederherstellung](../archive/docs/LEGACY-ARCHIVE-P2B.md).
- Betriebsgrenzen: ein Importprozess pro Versionspfad, ein Modellrequest gleichzeitig; kein ungeprüftes Markdown als vertrauenswürdige Vault-Quelle. [Server-Start-Guard](SERVER-START-GUARD.md) beachten. Der Gruppenreview-Starter startet keine Modelle.