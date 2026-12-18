# Q2J – Robuste Dokumentimporte

**Aktiv installiert.** Der normale SciencePDF-Einstieg zeigt den Auftrag `6bd42156694d431c9f6f72567b5bac55` (*Basic Mathematics*, physische PDF-Seiten 1–50) als vollständig importiert. Die Buchbibliothek zählt **50** verschiedene Seiten, nicht 56 durch die bereits vorhandenen Teilimporte. „Importiert“ ist keine Freigabe.

## Ursache und tatsächliche Wiederherstellung

Q2I publizierte erst den gesamten Importlauf nach Exit 0. Die Langantwort auf Seite 14 verhinderte so die Veröffentlichung von 49 bereits vollständigen Seiten. Die Standardantwort demonstriert den Abbruch durch `finish_reason: length`; die Diagnose verknüpft ihn mit der Wiederholung von Füllpunkten. Ein Tokenlimit ist kein Nachweis eines Transportfehlers.

| Seite 14 | Temperatur / Ausgabelimit | Ergebnis | Ausgabetoken | Dauer der HTTP-Anfrage |
|---|---|---|---:|---:|
| Neuer Standardversuch | 0,0 / 4096 | `length`, nicht publiziert | 4096 | 48,66 s |
| Neuer experimenteller Fallback | 0,8 / 8192 | `stop`, als ungeprüfter Draft publiziert | 435 | 6,20 s |

**Nur eine Seite wurde erneut per OCR verarbeitet, in zwei Anfragen.** Die 49 übrigen Seiten wurden aus Revision `372c01f16cf05aa6d44d81bcd361bcfdc9e0169cbe13dd048590fa238d6ad0b3` anhand der Manifeste und Quell-/Draft-/Kontrollbindungen übernommen. Die Seite 14 stammt aus der **neu ausgeführten** Revision `b9f939780a1e6ca04123a96b5281bf2ba904e081a04ad583e588933be1d71490`, nicht aus dem älteren Versuch `306043b…`. Der aktive Auftrag übernahm danach alle 50 geprüften Artefakte ohne weitere Modellanfrage. Die Knowledge-Prüfung der Arbeitskopie ergab 50 Seiten, 964 `unverified`- und 12 `blocked`-Einheiten, keine verifizierte Einheit und keine Bindungsfehler. Die neue OCR-Ausgabe wurde nicht visuell abgenommen.

## Verhalten und Bedienung

In der Bibliothek **Aufträge und Arbeitskopien** öffnen. Je Auftrag werden importierte, fehlgeschlagene, wartende und gerade verarbeitete Seiten sowie Fehlergründe angezeigt. Fertige Seiten werden unmittelbar per atomarer Publikation im vorhandenen Editor verfügbar. Status `partial` bezeichnet einen beendeten Auftrag mit mindestens einer publizierten, aber nicht allen angeforderten Seiten. Ein Wiederholungsversuch kann einzelne Fehler, alle Fehler oder offene Seiten betreffen. Temperatur und Ausgabetokenlimit können für den manuellen Versuch zusammen gesetzt werden; er ersetzt dann das automatische Standard-/Fallback-Paar. Für neue Aufträge kann der lokale Import-Endpunkt optional ein `fallback`-Objekt mit `temperature` und `max_tokens` annehmen.

Quell-, Draft- und Kontrollartefakte werden zusammen mit `import-provenance.json` pro Seite gebunden und publiziert. Wiederaufnahme prüft vorhandene Seiten und ersetzt sie nicht; Review-Journale bleiben außen vor. Fehlermeldungen und Antworten neuer Versuche bleiben unter `v4-work/sciencepdf-app/<Auftrags-ID>/a` je Versuch getrennt. `record.json` und `transport.json` enthalten Parameter, Bildbindung, Tokenangaben soweit vom Server geliefert, Dauer, Ergebnis und Abbruchgrund. `response.raw` enthält die erhaltenen Bytes bis zur Sicherheitsgrenze von 8 MB. Der ursprüngliche Job ist bytegleich als `legacy-job.json` erhalten; nur der laufende Jobstatus und das Importprotokoll wurden aktualisiert.

Bei Timeout oder Transport-/Serverfehler stoppt der Worker die automatische Weiterverarbeitung; es folgen keine automatischen Timeout-Retries. Eine rechnerübergreifende Sperre ist nicht vorgesehen: Die lokale Prozesssperre koordiniert Q2J-Worker auf demselben Host. Belegbare Slot-Zustände helfen bei der Unterscheidung; ein nach dem Timeout freier Slot beweist keine konkrete Ursache. Ein von `/slots` beobachteter aktiver Slot beweist nicht die Identität der laufenden Generierung. Füllzeichen ab einer extremen Länge werden nur als Diagnose markiert; weder OCR-Ausgabe noch mathematische Auslassungspunkte werden entfernt oder umgeschrieben. Der Fallback bleibt experimentell und garantiert keine Vollständigkeit. Ein HTTP-Timeout begrenzt Wartephasen der Verbindung; er ist keine serverseitige Abbruchgarantie.

## Abnahme

- 5 Q2J-Tests: echte 49 Seitenbindungen, abgeschnittene Altantwort, zweimal `length`, Wiederaufnahme mit Erhalt der veröffentlichten Seite und Review-Dateien, manueller Versuch, Timeout-/Transportklassifizierung, belegter Server, Sperre und Wiederholungsdiagnose.
- 2 Pipeline-, 3 Q2I-, 28 Q2H- und 7 Knowledge-Regressionstests bestanden.
- Chrome: isolierter 49/50-Stand mit konkretem Seitenfehler, Auswahl und Parametern für Retry; intakte Seite im Editor, fehlende Seite nicht auswählbar. Aktive Instanz: 50/50, Seite 14 im Editor ohne Freigabe. Der echte Modell-Fallback wurde separat nur für Seite 14 ausgeführt.
- Installation: sechs allowlistete Code-Dateien gegen das Manifest geprüft; 683 Bestandsdateien und zwei PDFs nach der reinen Installation bytegleich. Nach der bewussten Wiederherstellung waren unter den Bestandsdateien ausschließlich Jobstatus und Protokoll des Zielauftrags geändert. Kein historisches Journal, keine Freigabe und kein vorhandener Knowledge-Snapshot wurde überschrieben.
- Rollback im Wegwerf-Spiegel bestanden, einschließlich Ablehnung bei abweichendem Code. Kein aktiver Rückbau durchgeführt.

Browserbelege: [Teilimport](../ui-work/quality-q2j/browser-partial/01-partial.png) · [Aktiver vollständiger Import](../ui-work/quality-q2j/browser-active/01-ready.png) · [Seite 14 im Editor](../ui-work/quality-q2j/browser-active/02-editor-ready.png).

## Start und Rückbau

Die laufende Anwendung: [127.0.0.1:18768](http://127.0.0.1:18768/). Falls sie beendet wurde:

```powershell
Set-Location 'D:\Open-Webui\scientific-pdf-pipeline'
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Start-SciencePDF.ps1
```

Für neue OCR-Versuche muss der vorhandene autorisierte PepperOCR-Dienst auf Port 8085 verfügbar sein; SciencePDF startet ihn nicht. Bereits belegte Artefakte können ohne neue OCR-Anfrage wiederhergestellt werden.

Zum Rückbau laufende Importe abschließen und die SciencePDF-Hauptanwendung beenden:

```powershell
Set-Location 'D:\Open-Webui\scientific-pdf-pipeline'
py -3.13 -X utf8 -B .\ui-work\quality-q2j\project\deploy_import.py rollback --backup .\ui-work\quality-q2j\rollback-q2i
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Start-SciencePDF.ps1
```

Manifest: `ui-work/quality-q2j/rollback-q2i/manifest.json`. Der Rückbau ändert nur Code. Publizierte Seiten bleiben erhalten; für die Q2J-spezifische Fortsetzung partieller Aufträge ist Q2J erforderlich. Kein Journal, keine Arbeitskopie und keinen Versuchsspeicher löschen, um auf Q2I zurückzugehen.
