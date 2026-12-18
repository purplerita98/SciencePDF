# Q2I – Buchbibliothek in SciencePDF

Q2I ist in der bestehenden SciencePDF-Anwendung installiert. Der reguläre Einstieg `Start-SciencePDF.ps1` zeigt zuerst die Buchbibliothek auf `http://127.0.0.1:18768/`. Import und Übernahme vorhandener Reviewstände stehen separat in einem aufklappbaren Abschnitt. Die flache Auftragsauswahl ist aus dem normalen Workflow entfernt; Protokolle und Wiederaufnahme sind weiterhin bei den jeweiligen Aufträgen erreichbar.

## Bedienung

1. **Importierte Seiten** am Buch aufklappen. Dort stehen physische PDF-Seiten und zusammenhängende Bereiche. Für eine mehrfach importierte Seite die gewünschte Arbeitskopie auswählen und **Quellenvergleich** oder **Q2H-Editor** öffnen. Danach lässt sich wie bisher die gewünschte Review-Einheit wählen.
2. **Aufträge und Arbeitskopien** zeigt Status, Seitenbereich, freigegebene Reviewgruppen im Verhältnis zur Gesamtzahl, Zeitstempel und Auftragskennung. Aufträge und Reviewstände sind separat anwählbar, auch wenn sie zum selben Buch gehören. Fehlende Zeitstempel werden nicht geschätzt.
3. Unter **Metadaten und PDF-Version** werden der vollständige PDF-SHA-256 und die manuellen Titel-/Autorfelder angezeigt. Ein leeres Feld setzt den jeweiligen Wert auf PDF- bzw. Projektmetadaten zurück. Wenn beides fehlt, dient der Dateiname ausdrücklich als Ersatz für den Titel, der Autor bleibt „Autor unbekannt“.

## Technische Umsetzung und Integrität

`sciencepdf_v4/book_library.py` projiziert vorhandene Jobs und Review-Arbeitskopien. Die Zuordnung nutzt den gespeicherten PDF-SHA-256, nicht den Dateinamen. Metadaten aus einer PDF werden nur gelesen, wenn deren tatsächlicher Datei-Hash zum Buch passt. Der bekannte Projekt-Fallback für die zwei Bestandsbücher ist mit dem jeweiligen Byte-Hash verknüpft (Q1-Bericht zu *Logic and Structure*, Q2F-Bericht zu *Basic Mathematics*). Verschiedene PDF-Hashes bleiben getrennt; ein alter Auftrag ohne belastbare Hash-Bindung wird nicht aufgrund seines Pfads einem vermeintlichen Buch zugeordnet.

Die Seitenzahl ist die Vereinigung der physisch vorhandenen und dem Buch zugeordneten Seiten der publizierten Kopien. Noch nicht veröffentlichte Importseiten und bloß angefragte Bereiche werden nicht als importiert gezählt. Der Reviewfortschritt bezieht sich auf jede Kopie, nicht auf das gesamte Buch; für nicht auswertbare Seiten erscheint ein eigener Hinweis. Manuelle Beschriftungen liegen separat in `ui-work/quality-q2f/book-labels.json` (in isolierten Arbeitsbereichen im jeweiligen Arbeitsbereich). Der Metadaten-Endpunkt verwendet den bestehenden lokalen Host-/Origin-/Token-Schutz. Es gibt keine Migration von Jobs, Freigaben, Journalen oder Knowledge-Snapshots.

## Tatsächliche Abnahme

| Bestand | Autor | Importierte physische Seiten | Aufträge / Kopien |
|---|---|---:|---:|
| Basic Mathematics | Serge Lang | 6 (25–30) | 3 |
| Logic and Structure | Dirk van Dalen | 3 (23–25) | 5 |

- **3 Bibliothekstests bestanden:** echte überlappende Importe, vorhandene Reviewfreigaben, fehlende Metadaten, gleichnamige PDFs mit unterschiedlichen Hashes, am selben Pfad ersetzte PDF sowie manuelles Speichern und Zurücksetzen der Metadaten. Seite 24 von *Logic and Structure* bleibt aus fünf Arbeitskopien anwählbar und zählt einmal.
- **Chrome bestanden**, sowohl isoliert mit Schreibtests als auch schreibgeschützt in der aktiven Anwendung. Geprüft: Buchansicht zuerst, getrennte Importsektion, Aufklappen der Seiten/Aufträge, alte Reviewkopie auswählen, vorhandene Tabelle im Q2H-Editor und direkter Quellenvergleich. Isoliert: Metadatenänderung bleibt nach Neuladen erhalten, eingegebener Text wird nicht als HTML interpretiert, falsche Origin abgewiesen. Kein neuer OCR-Import oder neues menschliches Review erforderlich oder ausgeführt.
- **28 Q2H- und 7 Knowledge-Regressionstests bestanden.**
- **Aktive Installation verifiziert:** drei Code-Dateien stimmen mit dem Installationsmanifest überein. **573 Bestandsdateien** aus Jobs, Review und Knowledge sowie **beide Original-PDFs** waren vor und nach der Installation bytegleich. Der Windows-Server lehnt einen zweiten Listener auf demselben Port ab; der aktive Port hatte nach dem Neustart genau einen Listener.
- **Rollback im Wegwerf-Spiegel bestanden:** alle drei Dateien zurückgesetzt, Benutzerdaten-Sentinel unverändert, Rollback bei Codeabweichung abgelehnt. Aktiver Rückbau nicht nötig.

Browserbelege: [Bibliothek](../ui-work/quality-q2i/browser-active/01-bibliothek.png), [Seiten und Aufträge](../ui-work/quality-q2i/browser-active/02-seiten-und-auftraege.png), [bestehender Q2H-Editor](../ui-work/quality-q2i/browser-active/03-q2h-editor.png).

## Start und Reproduktion

```powershell
Set-Location 'D:\Open-Webui\scientific-pdf-pipeline'
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Start-SciencePDF.ps1
```

Wenn der Server bereits läuft, genügt `http://127.0.0.1:18768/` im Browser (bei altem Tab neu laden).

```powershell
Set-Location 'D:\Open-Webui\scientific-pdf-pipeline'
py -3.13 -X utf8 -B .\ui-work\quality-q2i\project\test_book_library.py -v
node .\ui-work\quality-q2i\project\book-browser.mjs .\ui-work\quality-q2i\browser-repeat http://127.0.0.1:18768/
py -3.13 -X utf8 -B .\ui-work\quality-q2i\project\verify_book_deploy.py rollback
py -3.13 -X utf8 -B .\ui-work\quality-q2i\project\verify_book_deploy.py compare .\ui-work\quality-q2i\active-baseline.json
```

Der letzte Vergleich ist nur vor weiteren regulären Änderungen an Jobs, Journals und Knowledge erwartungsgemäß identisch. Schreibende Browser-Metadatentests (`--sandbox`) nur auf einer isolierten Instanz auf Port 18780 ausführen.

### Rückbau auf Q2H

Q2I-Hauptanwendung zunächst beenden (laufende Importe vorher abschließen); dann aus dem Projektstamm:

```powershell
py -3.13 -X utf8 -B .\ui-work\quality-q2i\project\deploy_books.py rollback --backup .\ui-work\quality-q2i\rollback-q2h
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Start-SciencePDF.ps1
```

Das Manifest unter `ui-work/quality-q2i/rollback-q2h/manifest.json` prüft Bestand und Backup. Der Rückbau betrifft nur Code; eventuell gespeicherte Buchbeschriftungen bleiben bestehen und werden in Q2H ignoriert. Das vorhandene Q2H-Backup und die Q2H-Journalstruktur bleiben unangetastet. Für frischen OCR-Import gilt weiterhin die bestehende PepperOCR-Voraussetzung.
