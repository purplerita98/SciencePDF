# SciencePDF – technische Entscheidungen

**2026-11-22 · Gruppenreview ist der Standard-Reviewweg.** Der neue PowerShell-Starter ruft `sciencepdf_v4.review_ui` mit expliziter Run-Kopie auf. Die reparierte Workbench und die älteren CMD-Einstiege bleiben unverändert, werden aber nicht mehr als Einstieg für die aktive Gruppenoberfläche empfohlen. Einige ältere Module und `sciencepdf_v4/web.html` werden weiterhin benötigt; Archivierung ist nicht Teil von P0. [Startanleitung](../README.md#gruppenreview-starten-windows-powershell) · [Nachweis und Grenzen](../archive/docs/GROUP-REVIEW-P0.md).

**2026-11-29 · Eine Korrektur bestätigt den Text, sie erteilt keine Freigabe.** `correct`/`correct_units` setzen den Gruppenzustand auf `confirmed` (nicht `pending`): der Mensch hat den Text geschrieben und bestätigt (`human_confirmed` bleibt `true`, Ereignisname bleibt `corrected`), die Freigabe `approved` fällt und muss getrennt erteilt werden. Vorschlag (`proposed`), Bestätigung (`confirmed`), Freigabe (`approved`) und Widerruf (`revoked`) bleiben vier unterscheidbare Schritte; `pending` heißt weiterhin „noch nicht menschlich bestätigt“. Altjournale ohne Zustandsfelder werden abgeleitet statt gegen eine Kette geprüft. [Bericht](../archive/docs/ROUND4-REGRESSIONEN-BERICHT.md).

**2026-11-22 · P1 trennt historische Startwege von benötigten Bibliotheken.** Alte CMDs, Workbench und benötigte Legacy-Importpfade bleiben unverändert. Die [Migrationsmatrix](../archive/docs/LEGACY-MIGRATION-P1.md) ist keine Umzugsfreigabe. Review-Historien sind pro Run gebunden und werden nicht durch die Bereinigung übertragen oder neu freigegeben.

**2026-11-22 · P2A kopiert den vollständigen gepinnten Review-Run, nicht einzelne Journale.** `ui-work/manual-review-check` und die Originaldatenbank bleiben der Knowledge-Pilot-Stand. Eine neue Arbeitskopie wird erst nach Prüfung der Dateihashes, Bindungen und Freigaben ohne Überschreiben veröffentlicht. [Workflow und Nachweis](../archive/docs/REVIEW-WORKCOPY-P2A.md).

**2026-11-22 · P2B archiviert nur den historischen Layout-Replay-Einstieg.** Aktive Geometrie, importierte Bibliotheken, Kompatibilitätsanwendungen und alle Daten bleiben am bisherigen Ort. [Archivbericht](../archive/docs/LEGACY-ARCHIVE-P2B.md) · [Manifest und Wiederherstellung](../LEGACY-ARCHIVE-P2B-MANIFEST.json).

**RUML Phase 0/1:** Internes, gepinntes S1-Modell vor nativem Adapter: definierte Anwendungsgrenzen, exakte rationale Arithmetik und transparente Fehlerzustände sind testbar, ohne native Semantik zu behaupten. Keine produktive Freigabe, kein JSONata im Spike. Phase 2 vorerst nicht starten; Gründe und Wiederaufnahmekriterien im [Spezifikationsaudit](../archive/docs/RUML-SPEC-AUDIT.md).

**Nachtrag 2A:** Zwei gepinnte native Phrasen statt allgemeiner Ausdrucksausführung; beschränkter Kindprozess statt behaupteter Sandbox; kein Hauptbenchmark nach gescheitertem Smoke-Gate. [Nachweise](../archive/docs/SCIENCEPDF-HERMES-PROJEKTMAP.md).

| Entscheidung | Grund und Grenze |
|---|---|
| PepperOCR-VL auf 8085 für Ganzseitenentwürfe; unabhängige Extraktion und Geometrie behalten | Seitenkontext hilft bei Inline-Formeln, erkennt aber eigene Auslassungen nicht zuverlässig. [Benchmark](../archive/docs/PEPPEROCR-BENCHMARK.md) |
| Kooperative OCR-Korrekturen bleiben separate Vorschläge | Original prüfen; Vollständigkeit der Nummer und richtige Formelbindung getrennt bewerten. Widersprechende Modellbefunde offenhalten und menschliche Vormerkung von Einarbeitung und Freigabe trennen. [Evidenzworkflow v4.7](../archive/docs/SCIENCEPDF-V4.7.md) |
| Rasterregion getrennt vom Gitter verwenden | Auslassungsverdacht auch ohne belastbare Dimension. Nicht eindeutige Raster-/Entwurfspaarung offenlassen. [v4.1](../archive/docs/SCIENCEPDF-V4.1.md) |
| Kein pauschaler DPI-Anstieg; Varianten separat | Auf F16 nichtmonotone Qualität. Andere Auflösung ist weder Korrektur noch Evidenz für Freigabe. |
| Kein Austausch ganzer Textblöcke durch ein allgemeines Modell | Kontext und mathematische Beziehungen gingen verloren; Qwen auf 8081 allenfalls optionale Zweitmeinung. |
| Layoutprototyp nicht unverändert als Klassifikator übernehmen | Gitterdimensionen und Gruppenhierarchie versagen auch bei sichtbarer Region. Einzelne belegte Geometriekomponenten wiederverwenden. [Layoutbericht](../archive/docs/LAYOUT-PROTOTYP.md) |
| Axiom ausgeschlossen; SymPy nur im unterstützten Teilbereich | Falsche Aussagen im isolierten Axiom-Test; symbolische Gültigkeit beweist ohnehin keine visuelle Treue. |
| Keine automatische menschliche Freigabe, keine rückwirkende Migration | Original, Modelltext, Maschinenkontrolle, Agentenbeobachtung und menschliche Entscheidung sind unterschiedliche Belege. |
| Budgetierte Recherche vor zusätzlichen Embeddings | v5.1 nutzt lesende Terminal-Sitzungen mit Quellenbindung und Enthaltung; keine produktive Registrierung. [Pilot](../archive/docs/SCIENCEPDF-KNOWLEDGE-V5.1.md) |
| Kein produktives Retrieval vor belastbarem Buchimport | Separater SQLite-/FTS5-Pilot erlaubt; bei veralteter Quellen- oder Reviewbindung keine Treffer ausliefern, kein stilles erweitertes Korpus. [Knowledge Alpha](../archive/docs/SCIENCEPDF-KNOWLEDGE-ALPHA.md) |

Betrieb: ein fester Port je Modellvariante, verbindlich in [`../MODEL-PORTS.md`](../../MODEL-PORTS.md) (belegt: 8081–8086, 8089, 8090, 8092–8097; frei: 8087, 8088, 8091). Keine Neuvergabe ohne Eintrag im Register, keine neuen Pakete/Modelle/Plugins ohne Zustimmung. Größere Artefakte nach D:.