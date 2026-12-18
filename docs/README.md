# SciencePDF – Dokumentations-Shelf (`docs/`)

Gültige Architektur-, Contract- und Betriebsdokumente. Historie und alte Versionsberichte liegen in [../archive/docs/](../archive/docs/) (Katalog: [../archive/README.md](../archive/README.md)). Einstieg: [../AGENTS.md](../AGENTS.md).

## Inhalt

| Datei | Rolle | Zweck |
|---|---|---|
| [ARCHITECTURE.md](ARCHITECTURE.md) | contract | Architektur, Datenverträge, Provenienz- und Vertrauensstufen |
| [DECISIONS.md](DECISIONS.md) | contract | getroffene Entscheidungen und ihre Begründungen |
| [ROADMAP.md](ROADMAP.md) | contract | Phasen, Meilensteine und Abnahmetore |
| [PROJECT-STATE.md](PROJECT-STATE.md) | contract | aktueller Projektstand, Nachweise, offene Punkte |
| [FUNCTIONS-OVERVIEW.md](FUNCTIONS-OVERVIEW.md) | contract | Funktions- und Modulübersicht |
| [PEPPER-AGENT-TOOLS.md](PEPPER-AGENT-TOOLS.md) | factory | stabiler Nachschlagevertrag für Pepper-Adapter/Werkzeuge |
| [KNOWLEDGE-RENDERER.md](KNOWLEDGE-RENDERER.md) | contract | Vertrag des Knowledge-/Logic-Renderer-Piloten (0.1) |
| [Q2I-BOOK-LIBRARY-FINAL.md](Q2I-BOOK-LIBRARY-FINAL.md) | contract | Bibliothek und integrierte Seitenreview: Bedienung, Abnahme, Rollback |
| [Q2J-ROBUST-IMPORT-FINAL.md](Q2J-ROBUST-IMPORT-FINAL.md) | contract | robuster Import: Bedienung, Abnahme, Rollback |
| [Q2K-PAGE-REVIEW-FINAL.md](Q2K-PAGE-REVIEW-FINAL.md) | contract | Seitenreview: Bedienung, Abnahme, Rollback |
| [SERVER-START-GUARD.md](SERVER-START-GUARD.md) | contract | Guard-Regeln für Modellstarts und Startrouten |

Konvention: relative Links; Root-Dateien mit `../`, Archivdokumente mit `../archive/docs/<datei>`.

## Bekannte Altfehler (vorbestehend, nicht im Rahmen der Restrukturierung behoben)

- Totes Linkziel in [PROJECT-STATE.md](PROJECT-STATE.md): `sciencepdf_v4/review_ui.py` (Datei existiert nicht mehr an diesem Pfad).
- Tote README-Anker nach der README-Übersetzung: in [DECISIONS.md](DECISIONS.md) `../README.md#gruppenreview-starten-windows-powershell`; in [PROJECT-STATE.md](PROJECT-STATE.md) `../README.md#einzelne-pdf-seiten-lokal-extrahieren-windows-powershell` und `../README.md#knowledge-pilot-schreibgeschützt-abfragen`.
- Die 23 vorbestehenden toten Linkziele der Archivdokumente sind in [../archive/README.md](../archive/README.md) gelistet.
