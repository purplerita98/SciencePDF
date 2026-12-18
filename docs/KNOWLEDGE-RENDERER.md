# KNOWLEDGE-RENDERER (Phase 3A.5, Pilotstand 0.1)

Modul: `sciencepdf_logic/renderer.py` · Tests: `sciencepdf_logic/test_renderer.py` · Ausgaben: `logic-pilot/renderer-out/`

## Zweck
Wandelt quellengebundene Wissensobjekte (`sciencepdf_logic/pilot_objects.py`) und deterministische Logikergebnisse
(`sciencepdf_logic/formula.py`, klassischer Referenzevaluator) in Markdown+LaTeX für ein nachgelagertes LLM um.
Kein Modellaufruf, kein RUML, keine PDF-Extraktion. Maschinenlesbares Audit liegt getrennt daneben (`*.audit.json`).

## Aufbau
- **Content Renderer** `render_object`: Zitatblock mit Original, Seiten (gedruckt/PDF), Objekt-ID, Annahmen, Geltungsbereich, Abhängigkeiten, offene Punkte.
- **Calculation Renderer** `rec_consequence/rec_classify/rec_equivalence/verify_object`: Wahrheitstafeln, Gegenbelegungen, Vergleich Buchtafel ↔ unabhängige Berechnung.
- **Rule Renderer**: NICHT implementiert (nur `rule_evaluation: not_used` im Audit). Der Phase-2B-Projektor wurde nicht angebunden.
- **Assembler** `assemble`: Ziel → direkte Voraussetzungen → Prüfergebnisse → Beispiele → transitive Grundlagen → Erläuterungen → offene Referenzen → Grenzen → Quellenübersicht.

## Garantien (durch Tests belegt, 15 Tests, Selbsttest)
- Gleiche Eingabe ⇒ identische Bytes (zwei Läufe diff-identisch, keine Zeitstempel).
- Ziel, direkte Voraussetzungen, Annahmen, Geltungsbereich, Prüfergebnisse und offene Punkte werden **nie** gekürzt. Reicht das Budget nicht, wird `budget_exceeded_essential=true` gesetzt statt zu kürzen. Gekürzt werden nur Erläuterungen und transitive Grundlagen (als Verweis), mit sichtbarem Kürzungshinweis.
- Manipulierte Buchtafel ⇒ `mismatch`, wird angezeigt, nicht korrigiert. Manipulierter/fehlender Snippet ⇒ im Audit `missing`/`not_checked`. Nicht auflösbare Referenz ⇒ `complete=false` und im Text genannt.
- Nicht ausgewertete Formalkategorien (z. B. Kardinalität in Übung 4) erscheinen als `unsupported`, nie als bestanden.

## Grenzen
- `verified` heißt nur: Buchaussage == unabhängige klassische Berechnung. Es heißt NICHT korrekt extrahiert und NICHT menschlich freigegeben.
- Tokenzahl ist eine Näherung (Zeichen/3); kein Tokenizer.
- Die Objekte wurden von einem Sprachmodell strukturiert, nur teilweise visuell geprüft. Die Snippet-Prüfung (32/32 Objekte bestanden) belegt nur, dass die Ausschnitte auf der angegebenen PDF-Seite stehen, nicht dass die Übersetzung/Normalisierung stimmt.
- Keine Lesbarkeitsbewertung durch ein LLM oder einen Menschen erfolgt. Gate D ist **nicht** bestanden.
- Tests sind Entwicklungstests; kein Holdout.

## Demo (3 vorhandene Objekte; Ausgaben persistent)
| Datei | Ziel | Prüfungen | Tokens (≈) |
|---|---|---|---|
| q1-semantische-folgerung | `vd.def.2.2.4.iii` (+ Gegenprobe φ→ψ, ψ ⊨ φ: gilt nicht, φ=0, ψ=1) | 6 verified, 1 computed | 2964 |
| q2-wahrheitstafel-implikation | `vd.tt.imp` | 1 verified | 1460 |
| q3-kontraposition | `vd.tt.contraposition` (+ Äquivalenzprüfung) | 1 verified, 1 computed | 2397 |

Reproduktion:
```powershell
cd D:\Open-Webui\scientific-pdf-pipeline
py -3.13 -X utf8 -B -m unittest sciencepdf_logic.test_renderer -v
py -3.13 -X utf8 -B -m sciencepdf_logic.renderer
py -3.13 -X utf8 logic-pilot\integrity.py check logic-pilot\integrity-before.json
```
Neue Dateien: `sciencepdf_logic/{__init__,formula,pilot_objects,renderer,test_renderer}.py`, `logic-pilot/{integrity.py,compare_extraction.py,render.ps1,crop.ps1,crop2.ps1}`, `logic-pilot/renderer-out/*`, `logic-pilot/review/extraction-comparison.json`, diese Datei, `NEXT-STEP.md`. Bestehender Code und `wilf-alpha.sqlite` unverändert (Manifest: 50 Dateien, kein Diff).
