# Q2K – Seitenreview in SciencePDF

**Installiert auf der regulären SciencePDF-Instanz:** [127.0.0.1:18768](http://127.0.0.1:18768/). Kein neuer OCR-Lauf, keine Paralleloberfläche und keine durch Tests erzeugte menschliche Freigabe.

## Nutzung

1. Ein Buch aufklappen und bei **Importierte Seiten** die gewünschte Arbeitskopie und **Seitenreview** wählen. **Arbeitskopie öffnen** startet ebenfalls in der Seitenansicht. Links steht das vollständige, scrollbar dargestellte Original, rechts der projizierte Seiteninhalt. Die Seitenwahl verwendet physische PDF-Seitenzahlen. **Einzelansicht / Diagnose** hält den bisherigen detaillierten Workflow verfügbar.
2. Eine Einheit wählen. Eine passende Quellenregion wird, soweit verfügbar, als *Vorschlag* markiert; bestehende manuelle Regionen sind erkennbar. Durch Ziehen im Original eine Region korrigieren oder direkt zeichnen. Ein fehlerhafter nativer Kandidatentext blockiert diesen Weg nicht. Die Region kann separat gespeichert werden, ohne zu verifizieren; alternativ wird sie bei der persönlichen Freigabe gebunden.
3. **Bearbeiten** setzt eine Inhaltskorrektur, **Danach ergänzen** fügt eine neue eigenständige Einheit ein und **Entfernen** entfernt sie aus der Projektion, nicht aus dem OCR-Rohstand oder dem Journal. Mit **Gliederung** werden Typ, Ebene und gegebenenfalls die gedruckte Zielseite eines Verzeichniseintrags gespeichert. Für geeignete Tabellen steht die vorhandene Q2H-Zeileneinfügung zur Verfügung.
4. Nur geprüfte Einheiten auswählen. Der Freigabedialog zeigt den Ausschnitt und Inhalt jeder Einheit. **Name / Kennung** direkt im Dialog eingeben oder die bereits eingetragene Kennung übernehmen, die persönliche Prüfung bestätigen und **Verbindlich freigeben** klicken. Bis zu zwölf Einheiten derselben Seite werden in einer Transaktion freigegeben. Jede behält ihren Quellbereich und Reviewnachweis. Fehlende Angaben und Serverfehler erscheinen im geöffneten Dialog. Bei einem veralteten Beleg **Seite neu laden**, die Einheiten und Regionen erneut prüfen und wieder auswählen. Knowledge prüft den aktuellen Stand beim Quellenabruf.

**Region speichern:** Im Seitenreview zuerst **Name / Kennung** eintragen und einen passenden Vorschlag wählen oder im Original einen Rahmen ziehen. Erfolg und Fehler erscheinen direkt an der Einheit. **Region gespeichert – keine Freigabe** bedeutet, dass nur die Quellenzuordnung gespeichert wurde.

## Befund und Prüfaufwand

- *Basic Mathematics*, Auftrag `6bd42156694d431c9f6f72567b5bac55`: 50 bestehende Seiten. Auf physischer Seite 14 enthält der ursprüngliche Kontrollgraph 18 Absätze, 2 eingebettete Formeln und den Seitencontainer, aber keine typisierte Inhaltsverzeichnisstruktur. Q2K zeigt unverbindliche Vorschläge für Titel, Kapitel und Verzeichniseinträge und erlaubt ihre explizite Korrektur. Der aktive Journalstand für Seite 14 blieb auf Revision 1. Die existierende Freigabe wurde weder ersetzt noch erweitert.
- Formeln sind auf *Basic Mathematics* 25/26 belegt. Der 50-Seiten-Kontrollbestand enthält keine als `table` klassifizierte Einheit. Die Tabellenansicht wurde deshalb zusätzlich an *Logic and Structure*, Seite 24, in der vorhandenen Reviewkopie `7ffd6088daf34c618fa3934dd143bc7e` geprüft, ohne neu zu extrahieren.
- Der bisherige Workflow wechselte pro Einheit zwischen Knotenauswahl, Vergleich und Bestätigung. Q2K hält die Seite und den Editor geöffnet. Zwei Einheiten lassen sich mit zwei individuellen Regionsprüfungen, aber nur **einem** Freigabedialog bearbeiten; analog bleibt bei bis zu zwölf Einheiten die individuelle Prüfung Pflicht. Das ist ein Vergleich der Arbeitsschritte, keine gemessene Zeitersparnis.

## Tatsächliche Tests

- **3 Q2K-Tests:** Gliederung, Ergänzung und Entfernung mit Replay und unverändertem OCR-Draft; Erhalt unbeteiligter Freigaben; Stapelvalidierung gegen fehlende Bestätigung, doppelte Einheit, ungültige Region, widersprüchlichen Bildhash und veralteten Beleg. Die Stapeltransaktion wurde vor dem Journal-Append abgefangen und im Speicher erneut abgespielt; keine Testfreigabe wurde in ein Journal geschrieben.
- **43 Regressionstests:** 28 Q2H, 7 Knowledge, 5 Q2J, 3 Q2I. Der Q2I-Überlappungstest berücksichtigt jetzt den inzwischen tatsächlich wiederhergestellten Umfang 1–50 statt nur 25–30.
- **Chrome isoliert und aktiv:** Seitenwahl und Original, Mausrahmen, Auswahl zweier Einheiten mit individuellen Ausschnitten und Abbruch des Bestätigungsdialogs, nächste ungeprüfte Einheit, Navigation, gerenderte Formeln; in der isolierten Kopie gespeicherte Überschrift nach Reload. Im aktiven Lauf zusätzlich vorhandene Tabellen im Seitenreview. Eine persönliche Stapelfreigabe durch David wurde nicht nachgestellt; sie bleibt als menschliche Abnahme offen.
- **Installation:** Neun Dateien gegen das Manifest verifiziert. 1.296 geprüfte Bestandsdateien (Jobs, Review-Arbeitsstände und Knowledge) und die zwei Original-PDFs waren nach Installation und Browserprüfung bytegleich.
- **Rollback im Wegwerf-Spiegel bestanden:** Neun Dateien wiederhergestellt; Schutz vor lokal abweichendem Code und vor Rückbau mit Q2K-Journal getestet. Die aktive Instanz blieb auf Q2K.

Browserbelege: [Inhaltsverzeichnis](../ui-work/quality-q2k/browser-active/01-inhaltsverzeichnis.png) · [Freigabedialog](../ui-work/quality-q2k/browser-active/02-freigabedialog.png) · [Formeln](../ui-work/quality-q2k/browser-active/03-formeln.png) · [Tabellen](../ui-work/quality-q2k/browser-active/04-tabellen.png).

### Korrektur: Rückmeldungen bei Freigabe und Regionsspeicherung

Auf *Basic Mathematics*, physische PDF-Seite 33, wurde der gemeldete Fall nachgestellt. Ohne Kennung brach die Freigabe ohne sichtbare Erklärung ab; beim Regionsspeichern erschien der Fehler oben in der Bibliothek statt im Seitenreview. Das Namensfeld steht jetzt zusätzlich im Dialog. Pflichtfeld- und Serverfehler bleiben dort sichtbar. Beim Speichern einer Region erscheint die Rückmeldung direkt an der Einheit; eine Region allein erteilt keine Freigabe.

**Nachtest bestanden:** Chrome auf der aktiven Instanz (ohne Schreibzugriff) und auf einer isolierten Kopie. In der Kopie wurde die Region gespeichert und erneut gelesen; ein absichtlich veralteter Freigabebeleg wurde im offenen Dialog abgewiesen und die Seite neu geladen. Im Testjournal stehen ausschließlich zwei Regionszuordnungen, keine Freigabe. Die drei Q2K-Tests und der aktive Browser-Regressionslauf bestanden. Nach Installation waren alle 1.296 geprüften Bestandsdateien und beide Original-PDFs bytegleich.

Belege: [Region gespeichert](../ui-work/quality-q2k/browser-hotfix-isolated/01-region-gespeichert.png) · [Namensfeld und Pflichtfeldhinweis](../ui-work/quality-q2k/browser-hotfix-active/02-freigabe-name-fehlt.png) · [Veralteter Beleg](../ui-work/quality-q2k/browser-hotfix-isolated/03-veralteter-beleg.png).

### Erweiterung: Strukturtypen und Ebenen

Unter **Gliederung → Strukturtyp** ist die Auswahl in **Gliederung**, **Verzeichnis**, **Seitenelemente** und **Inhalt** gruppiert. Neue Typen sind Unterabschnitt, Kopfzeile, Fußzeile, gedruckte Seitenzahl, Definition, Regel, Satz, Lemma, Folgerung, Beweis, Beispiel, Aufgabe und Bemerkung. Die Software zeigt die Ebene nur für Überschriften und Verzeichniseinträge. Kapitel, Abschnitt und Unterabschnitt starten auf 1, 2 bzw. 3; die Ebene steuert die visuelle Abstufung. Die gedruckte Zielseite ist nur beim Verzeichniseintrag editierbar. Seitenelemente und Inhaltsrollen erzeugen keine Zwischenüberschrift. Beispiel von PDF-Seite 33: `[1, §3]` kann als **Kopfzeile**, `RULES FOR MULTIPLICATION` als **Abschnitt** und `Example.` als **Beispiel** ausgezeichnet werden. Nichts davon wird automatisch auf bestehende Einheiten angewendet.

Vier Q2K-Tests und 28 Q2H-Regressionstests bestanden. Chrome prüfte die erweiterte Auswahl und sichtbaren Felder auf der aktiven Instanz. In einer isolierten Kopie wurde die Kopfzeile gespeichert: Die bisherige Freigabe der umklassifizierten Einheit fiel weg, die unbeteiligte Freigabe blieb erhalten. Der Rückbau wurde in einem Wegwerf-Spiegel einschließlich Sperre bei einem neuen Strukturtyp geprüft.

## Grenzen und Versionsschutz

Die Anzeige rekonstruiert den erfassten Inhalt in projizierter Lesereihenfolge; sie setzt nicht das PDF-Layout neu. Nicht unterstütztes LaTeX bleibt als Rohcode sichtbar. Der vorhandene OCR-Entwurf ist separat einsehbar. Die Gliederung ist **seitenlokal**, keine automatische Vollbuch-Hierarchie; die gedruckte Zielseite ist ein Label, keine automatisch aufgelöste physische Seite. Der angezeigte Buchfortschritt bezieht sich auf die gewählte Arbeitskopie: alternative Importe werden nicht zu einer gemeinsamen Freigabe verrechnet.

Einfügen und Entfernen sind auf unterstützte eigenständige Einheiten begrenzt. Kein Seiten- oder Abschnittsverschieben über Seitengrenzen, kein gesammeltes Löschen eines Abschnitts mit Untereinheiten, keine Spaltenbearbeitung oder Zellverschmelzung. Strukturelle Änderungen sind neue Journalereignisse; keine Umschreibung oder Migration des OCR-Rohstands. Die gebundene Ansicht, nicht OCR-Ähnlichkeit, entscheidet darüber, ob eine Region manuell geprüft werden kann.

## Start und Rückbau

```powershell
Set-Location 'D:\Open-Webui\scientific-pdf-pipeline'
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Start-SciencePDF.ps1
```

Wenn die Anwendung bereits läuft: Browser neu laden, nicht eine zweite Instanz auf demselben Port starten. Ein erneuter aktiver, schreibgeschützter Browsertest:

```powershell
node .\ui-work\quality-q2k\project\page-browser.mjs .\ui-work\quality-q2k\browser-repeat http://127.0.0.1:18768/
```

**Nur die Strukturtyp-Erweiterung zurücknehmen:** Hauptanwendung beenden (laufende Importe vorher abschließen), dann im Projektstamm:

```powershell
py -3.13 -X utf8 -B .\ui-work\quality-q2k\project\deploy_roles.py rollback --backup .\ui-work\quality-q2k\rollback-roles
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Start-SciencePDF.ps1
```

Der Rückbau verweigert die Ausführung, wenn ein neuer Strukturtyp bereits in einem Review-Journal der geprüften aktiven oder isolierten Arbeitsbereiche gespeichert ist: Die alte Version kann diese Ereignisse nicht lesen. In diesem Fall keine Journaldateien ändern.

**Nur den Rückmeldungs-Patch zurücknehmen:** Falls die Strukturtyp-Erweiterung installiert ist, diese zuerst wie oben zurücknehmen (ohne Neustart dazwischen). Hauptanwendung beenden (laufende Importe vorher abschließen). Dieser Rückbau betrifft ausschließlich die zwei Frontend-Dateien; Q2K-Journale bleiben weiterhin lesbar. Im Wegwerf-Spiegel mit einem Q2K-Journal getestet.

```powershell
py -3.13 -X utf8 -B .\ui-work\quality-q2k\project\deploy_feedback.py rollback --backup .\ui-work\quality-q2k\rollback-feedback
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Start-SciencePDF.ps1
```

**Q2K vollständig auf Q2J zurückbauen:** Wenn der Rückmeldungs-Patch installiert ist, zuerst die zwei Frontend-Dateien wie oben zurücksetzen (ohne Neustart dazwischen), damit das ursprüngliche Q2K-Manifest wieder passt. Den vollständigen Rückbau nur ausführen, wenn kein Q2K-Journal in den geprüften aktiven oder isolierten Reviewpfaden existiert.

```powershell
py -3.13 -X utf8 -B .\ui-work\quality-q2k\project\deploy_page.py rollback --backup .\ui-work\quality-q2k\rollback-q2j
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Start-SciencePDF.ps1
```

Der Schutz verweigert einen unsicheren Rückbau, weil Q2J die neuen Ereignisse nicht auswerten kann. Bei einer Sperre keine Ereignisse löschen oder umschreiben; betroffene Arbeitskopien mit einem Q2K-fähigen Stand weiter lesen. Das Sicherungsmanifest liegt unter `ui-work/quality-q2k/rollback-q2j/manifest.json`.
