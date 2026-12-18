# SciencePDF – Architektur und Datenverträge

## Isolierter Regel-Spike (kein Verarbeitungspfad)

[Entwurfsvertrag](../archive/docs/RULES-ARCHITECTURE.md): interne S1-Registry und Rechenreferenz, read-only, offline und draft-only. Kein Import in Pipeline, Knowledge, Review oder Vault.

[Natives Offline-Teilprofil](../archive/docs/RUML-SUBSET-ARCHITECTURE.md) und [Werkzeugvertrag](../archive/docs/RULES-AGENT-TOOLS.md) bleiben vom folgenden Pfad getrennt.

## Q2E- und Q2F-Ergänzung (Stand 24.11.2026)

- **Q2E:** `sciencepdf_v4.q2e` übernimmt vorhandene Reviewereignisse in einen separaten, versionierten Knowledge-Sidecar und prüft den aktuellen Run gegen den gewählten Snapshot. Die öffentliche Source-Antwort unterscheidet `pdf_sha256` von `document_metadata_sha256`; das frühere missverständliche Source-Feld `document_sha256` entfällt. Eltern-Kind-Kanten bleiben aus den gebundenen Controldaten zugänglich; eine Elternfreigabe bestätigt keine selbstständigen Kinder. [Nachweis und Grenzen](../ui-work/quality-q2e-terra/Q2E-FINAL.md).
- **Q2F:** `q2f.py`/`q2f.html` ergänzen den gemeinsamen lokalen Einstieg für Import, explizite Arbeitskopie, Vergleich, Gruppenreview-Link und Q2E-Suche. Kandidaten sind unbestätigt; nur vorhandene menschliche Reviewereignisse dürfen als menschliche Bestätigung gelten. Der begrenzte Workflow, Fehlerfälle und die Staging-Rücknahme wurden geprüft; dies ist keine allgemeine Produktivfreigabe. [Abschlussbericht und Grenzen](../ui-work/quality-q2f/Q2F-FINAL.md).

## Bestehender Verarbeitungspfad
PDF (nur lesen) → identifiziertes Seitenrendering und unabhängige Quellblöcke → Pepper-Ganzseitenentwurf → getrennte Kontrollsignale → ggf. begrenzte Varianten → lokales Review → getrennte Exporte. Schrittdaten mit Manifesten; keine Quelle durch eine Modellantwort ersetzen. Ordner und bestehende CLI: [v4.0](../archive/docs/SCIENCEPDF-V4.0.md). Physische Seite 1-basiert; Druckseite und Kapitel optional mit eigener Herkunft. Eine belegte Seitenbindung ist noch keine belegte Regionsbindung. Boxen benötigen Bildhash, Koordinatenraum und Transformation, sonst keine Überlagerung. Keine Ausführung von Modell-HTML/TeX.

## Evidenzprüfung (v4.7)
Vorschlagssidecars binden Originaldraft, Zeichenbereich und Rendering. Das separate Auswahljournal ändert weder Draft noch Freigabe; `review_candidate` ist keine Vertrauensstufe. Details: [v4.7](../archive/docs/SCIENCEPDF-V4.7.md).

## Prüfzustände (historischer Entwurf)
Die Knowledge-Alpha verwendet die [konkrete Alpha-Semantik](../archive/docs/SCIENCEPDF-KNOWLEDGE-ALPHA.md): T1 bedeutet ausgeführte Kontrolle, nicht Konfliktfreiheit. T2 wird noch nicht vergeben.
Die Stufe beschreibt Evidenz für **eine konkrete Knotenfassung**, keine Wahrscheinlichkeit. Konflikte, Kontrollabdeckung und Ablehnung sind eigene Felder. Es gibt keine automatische Stufenvererbung zwischen Seite, Knoten, benachbarten Zellen oder Varianten.

| Stufe | Voraussetzung | Grenze |
|---|---|---|
| T0 | Entwurf; keine abgeschlossene anwendbare Kontrolle oder ungelöster Konflikt ohne zusätzliche Sichtprüfung | Ungeprüft; fehlende Prüfdaten sind kein positives Signal |
| T1 | Deklarierte, anwendbare Pflichtprüfungen abgeschlossen, keine offenen Konflikte; Abdeckung und nicht unterstützte Prüfungen mitliefern | Nur innerhalb der geprüften Merkmale; ein leerer Hinweisvektor allein genügt nicht |
| T2 | Separates Agentenprotokoll mit Agent, Bildhash, Knoten-/Fassungshash, geprüftem Umfang, Zeitpunkt, Befund und verbleibenden Zweifeln | Auch ein festgestellter Fehler kann dokumentiert sein; nicht als Freigabe filtern |
| T3 | Aktuelle explizite menschliche Sichtfreigabe für genau diese Fassung am gebundenen Original | Keine API zur Agentenvergabe; Prüfer-Selbstangabe ist keine authentifizierte Identität |

Korrektur erzeugt eine neu zu prüfende Fassung. Widerruf entfernt die aktive Freigabe; alte Ereignisse und bereits erzeugte Momentaufnahmen bleiben erhalten. Für bestehende Entscheidungen nur lesende Ableitung bei gültiger Bindung, keine Umschreibung. Export „verified“ prüft die tatsächliche aktive Freigabe, nicht einen behaupteten Stufenwert.

## Wissensbasis: implementierter Pilot und weiterer Schnittstellenentwurf
Der projektlokale [v5.1-Adapter](../archive/docs/SCIENCEPDF-KNOWLEDGE-V5.1.md) ergänzt den Alpha-Index um lesende, budgetierte JSONL-Sitzungen. Keine produktive Hermes-Registrierung oder semantischer Index.
`sciencepdf.knowledge.core` (früher `sciencepdf_knowledge`) implementiert SQLite-/FTS5-Lesen, Seiten-/Knotenabruf, Kontext und revisionsgeprüften Status; Details im [Alpha-Bericht](../archive/docs/SCIENCEPDF-KNOWLEDGE-ALPHA.md). Die nachfolgende Skizze beschreibt die weitere Zielarchitektur.
`list_documents()` → Dokument-ID (PDF-SHA), Titel samt Herkunft, physische Seitenzahl, verfügbare Versionen. `list_chapters(doc, version)` → belegte Kapitel mit Seitenintervallen und Herkunft; fehlende Struktur bleibt unbekannt. `blocks(doc, version, page, chapter?)` → typisierte Knoten mit stabilem Schlüssel innerhalb der Version, Eltern-ID optional, Text, Inhalts-/Renderinghash, Herkunft, physischer und optional gedruckter Seite, optionaler Region, Kontrollabdeckung, aktiven Konflikten und Evidenzverweisen.

`search(text, scope, version_selection, trust_filter, limit)` → Treffer mit Textausschnitt und exakt auflösbarem Blockschlüssel; Entwürfe nur in ausdrücklich gewähltem Bereich. `resolve(block_key)` prüft Bindungen vor Anzeige. Später semantische Suche über dasselbe Trefferformat; Index ist abgeleitet, neu aufbaubar und ersetzt nie das Original. Bei Widerruf, Fassungswechsel oder beschädigter Quelle keine veraltete Freigabe aus dem Index ausliefern. Obsidian-Exporter und späterer Hermes-Leseadapter verwenden dieselben Quellenverweise und Freigabefilter. Keine Datenbank, Embeddings oder Hermes-Anbindung durch diesen Entwurf installiert.