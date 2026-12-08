"""Wissenschaftlicher Wissensrenderer (Phase 3A.5, Pilotstand).

Eingabe : quellengebundene Wissensobjekte (pilot_objects.OBJECTS) + Nutzerfrage + optionale Zusatzpruefungen.
Ausgabe : Markdown/LaTeX-Kontext fuer ein LLM  +  separates, maschinenlesbares Audit-Objekt.

Grundsaetze
 * Deterministisch: keine Zeitstempel, keine Zufallswerte, sortierte Strukturen -> gleiche Eingabe = gleiche Bytes.
 * Kein Modellaufruf. Alle Rechenergebnisse stammen aus formula.py (klassischer Referenzevaluator, KEIN RUML).
 * Buchaussage (Quelle) / deterministisch berechnet / Interpretation werden getrennt ausgewiesen.
 * Kuerzung entfernt nie Zielobjekt, direkte Voraussetzungen, Annahmen, Geltungsbereich, offene Punkte,
   Pruefergebnisse. Reicht das Budget dafuer nicht, wird NICHT gekuerzt, sondern budget_exceeded_essential gesetzt.
 * Eine 'verified'-Markierung bedeutet nur: Buchaussage == unabhaengige klassische Berechnung. Sie bedeutet
   weder korrekte Extraktion noch menschliche Freigabe.
"""
from __future__ import annotations
import copy, hashlib, json, sys
from collections import Counter
from pathlib import Path
from . import formula as fm
from .pilot_data import DATA_AVAILABLE, DATA_ERROR, OBJECTS

RENDERER_VERSION = 'sciencepdf.renderer/0.1'
ROOT = Path(__file__).resolve().parents[4]
NATIVE_PATH = ROOT / 'logic-pilot/src/pypdf-fulltext.json'
PDF_SHA256 = '1478d1f63a15a69d84a25f1d91ddfa3c37299904eeeda543186f0a09372ab5a6'
TYPE_DE = {'definition': 'Definition', 'theorem': 'Theorem', 'lemma': 'Lemma', 'proof': 'Beweis',
           'example': 'Beispiel', 'notation': 'Notation', 'table': 'Tabelle', 'explanatory_text': 'Erläuternder Text',
           'remark': 'Bemerkung', 'exercise': 'Übungsaufgabe'}
LOP = {'and': r'\land', 'or': r'\lor', 'imp': r'\to', 'iff': r'\leftrightarrow', 'xor': r'\oplus'}
STATUS_TXT = {'verified': '✔ Buchaussage durch unabhängige klassische Berechnung bestätigt',
              'computed': 'Berechnet (zur Fragestellung; keine Buchaussage)',
              'mismatch': '⚠ ABWEICHUNG zwischen Buchaussage und unabhängiger Berechnung',
              'unsupported': '– nicht ausgewertet (außerhalb dieses Renderer-Laufs)'}


# ------------------------------------------------------------------ Hilfen
def _h(x) -> str: return hashlib.sha256(json.dumps(x, sort_keys=True, ensure_ascii=False).encode('utf8')).hexdigest()
def _vname(n: str) -> str: return fm.latex(fm.Var(n))
def _fx(s: str) -> str: return '$' + fm.latex(fm.parse(s)) + '$'
def _assign(v: dict) -> str: return ', '.join('$%s=%d$' % (_vname(k), x) for k, x in v.items()) or '(keine Variablen)'
def _pages(o) -> str: return ', '.join('S. %d (PDF-Seite %d)' % (p['printed'], p['phys']) for p in o['pages'])
def _quote(s: str) -> str: return '\n'.join(('> ' + l) if l.strip() else '>' for l in s.splitlines())
def _tok(s: str) -> int: return -(-len(s) // 3)   # grobe Naeherung (LaTeX-lastig); kein Tokenizer verfuegbar


def load_native():
    try: return json.loads(NATIVE_PATH.read_text(encoding='utf8'))
    except OSError: return None


def check_snippets(o, native) -> dict:
    """Quellenbindung: steht jeder native_snippet (whitespace-unabhaengig) auf der angegebenen PDF-Seite?"""
    flat = lambda s: ''.join(s.split())
    if native is None: return dict(status='not_checked', found=0, total=len(o['native_snippets']), missing=[])
    miss = []
    for s in o['native_snippets']:
        ok = 0 < s['phys'] <= len(native) and flat(s['text']) in flat(native[s['phys'] - 1])
        if not ok: miss.append(dict(phys=s['phys'], text=s['text']))
    n = len(o['native_snippets'])
    return dict(status='ok' if not miss else 'missing', found=n - len(miss), total=n, missing=miss)


# ------------------------------------------------------------------ Tabellen (Calculation Renderer)
def _table_md(t: dict, n_prem: int | None = None) -> str:
    names = t['variables']
    keep = [i for i, s in enumerate(t['formulas']) if s not in names]   # reine Variablenspalten stehen schon links
    head = ['$%s$' % _vname(x) for x in names] + [_fx(t['formulas'][i]) for i in keep]
    if n_prem is not None: head.append('alle Prämissen = 1')
    L = ['| ' + ' | '.join(head) + ' |', '|' + '---|' * len(head)]
    for r in t['rows']:
        cells = [str(r['v'][x]) for x in names] + [str(r['values'][i]) for i in keep]
        if n_prem is not None: cells.append('✔' if all(x == 1 for x in r['values'][:n_prem]) else '–')
        L.append('| ' + ' | '.join(cells) + ' |')
    return '\n'.join(L)


def _rec(object_id, kind, status, title, summary, md, data=None):
    return dict(object=object_id, kind=kind, status=status, title=title, summary=summary, md=md, data=data or {})


def rec_consequence(premises, conclusion, claimed=None, object_id=None, title=None) -> dict:
    P = [fm.parse(p) for p in premises]; C = fm.parse(conclusion); r = fm.consequence(P, C)
    prem = ', '.join('$%s$' % fm.latex(p) for p in P)
    goal = '$%s \\vDash %s$' % (', '.join(fm.latex(p) for p in P), fm.latex(C))
    if r['consequence']:
        k = r['premise_models']
        s = ('Folgerung gilt: In allen %d Zeilen, in denen alle Prämissen den Wert 1 haben, hat auch die Konklusion den Wert 1.' % k
             if k else 'Folgerung gilt trivial: Es gibt keine Belegung, die alle Prämissen wahr macht.')
    else:
        s = 'Folgerung gilt NICHT. Gegenbelegung (alle Prämissen 1, Konklusion 0): ' + _assign(r['countermodel'])
    status = 'computed' if claimed is None else ('verified' if claimed == r['consequence'] else 'mismatch')
    md = 'Prüfung von %s (Prämissen: %s)\n\n%s\n\n%s' % (goal, prem, _table_md(r['table'], len(P)), s)
    return _rec(object_id, 'consequence', status, title or ('Semantische Folgerung ' + goal), s, md,
                dict(premises=premises, conclusion=conclusion, holds=r['consequence'], countermodel=r['countermodel'],
                     table=r['table']))


def rec_classify(formula, claimed=None, object_id=None, title=None) -> dict:
    f = fm.parse(formula); c = fm.classify(f)
    kind_de = {'tautology': 'Tautologie (in allen %d Zeilen wahr)' % c['rows'],
               'contradiction': 'Widerspruch (in allen %d Zeilen falsch)' % c['rows'],
               'contingent': 'erfüllbar, aber keine Tautologie (%d von %d Zeilen wahr)' % (c['true_rows'], c['rows'])}[c['kind']]
    s = 'Ergebnis: %s.' % kind_de
    if c['countermodel'] is not None: s += ' Gegenbelegung (Formel falsch): ' + _assign(c['countermodel'])
    status = 'computed' if claimed is None else ('verified' if claimed == c['kind'] else 'mismatch')
    md = 'Formel $%s$\n\n%s\n\n%s' % (fm.latex(f), _table_md(c['table']), s)
    return _rec(object_id, 'classify', status, title or ('Klassifikation von $%s$' % fm.latex(f)), s, md,
                dict(formula=formula, kind=c['kind'], countermodel=c['countermodel'], table=c['table']))


def rec_equivalence(f_src, g_src, object_id=None, title=None) -> dict:
    f, g = fm.parse(f_src), fm.parse(g_src); r = fm.equivalent(f, g)
    s = ('Äquivalent: In allen %d Zeilen stimmen beide Formeln überein.' % len(r['table']['rows']) if r['equivalent']
         else 'NICHT äquivalent. Gegenbelegung: ' + _assign(r['countermodel']))
    md = 'Vergleich $%s$ und $%s$\n\n%s\n\n%s' % (fm.latex(f), fm.latex(g), _table_md(r['table']), s)
    return _rec(object_id, 'equivalence', 'computed', title or 'Logische Äquivalenz', s, md,
                dict(left=f_src, right=g_src, equivalent=r['equivalent'], countermodel=r['countermodel'], table=r['table']))


# ------------------------------------------------------------------ Verifikation der formalen Bloecke
def verify_object(o) -> list:
    f = o.get('formal')
    if not f: return []
    k, oid = f['kind'], o['id']
    if k == 'truth_table':
        op = f['connective']; pr = f['printed_rows']
        comp = [[fm.evaluate(fm.Bin(op, fm.Var('a'), fm.Var('b')), {'a': i, 'b': j}) for j in (0, 1)] for i in (0, 1)]
        ok = comp == pr
        L = ['| $\\varphi %s \\psi$ (1. Argument ↓, 2. Argument →) | 0 | 1 |' % LOP[op], '|---|---|---|']
        for i in (0, 1):
            cells = [str(comp[i][j]) if comp[i][j] == pr[i][j] else '**gedruckt %d ≠ berechnet %d**' % (pr[i][j], comp[i][j]) for j in (0, 1)]
            L.append('| $%s=%d$ | %s | %s |' % (_vname('phi'), i, cells[0], cells[1]))
        s = ('Gedruckte Tafel stimmt mit der unabhängigen klassischen Berechnung überein.' if ok
             else 'ABWEICHUNG: gedruckte Tafel entspricht nicht der klassischen Berechnung.')
        return [_rec(oid, k, 'verified' if ok else 'mismatch', 'Tafel von $%s$' % LOP[op], s, '\n'.join(L) + '\n\n' + s,
                     dict(printed=pr, computed=comp))]
    if k == 'truth_table_unary':
        pr = f['printed_rows']; comp = [fm.evaluate(fm.Not(fm.Var('a')), {'a': i}) for i in (0, 1)]
        ok = comp == pr
        s = 'Gedruckte Tafel stimmt überein.' if ok else 'ABWEICHUNG: gedruckt %s, berechnet %s.' % (pr, comp)
        md = '| $\\varphi$ | $\\neg\\varphi$ |\n|---|---|\n| 0 | %d |\n| 1 | %d |\n\n%s' % (comp[0], comp[1], s)
        return [_rec(oid, k, 'verified' if ok else 'mismatch', 'Tafel von $\\neg$', s, md, dict(printed=pr, computed=comp))]
    if k == 'truth_table_full':
        names = f['variables']
        full = fm.truth_table([fm.parse(c) for c in f['printed_full_columns']], names)
        comp_full = [r['values'] for r in full['rows']]
        comp_cmp = [r['values'] for r in fm.truth_table([fm.parse(c) for c in f['compressed_symbols']], names)['rows']]
        ok1, ok2 = comp_full == f['printed_full'], comp_cmp == f['printed_compressed']
        cls = fm.classify(fm.parse(f['formula']))
        s = ('Ausführliche Tafel (S. 27) %s; komprimierte Tafel (S. 28) %s. Unabhängig berechnet: %s.'
             % ('stimmt überein' if ok1 else 'WEICHT AB', 'stimmt überein' if ok2 else 'WEICHT AB',
                'Tautologie – letzte Spalte in allen 4 Zeilen 1' if cls['tautology'] else 'keine Tautologie'))
        md = '%s\n\nKomprimierte Tafel (Wert je Position, Spaltenfolge $%s$):\n\n%s\n\n%s' % (
            _table_md(full),
            ',\\ '.join(fm.latex(fm.parse(x)) for x in f['compressed_symbols']),
            '| ' + ' | '.join(_fx(x) for x in f['compressed_symbols']) + ' |\n|' + '---|' * len(f['compressed_symbols']) + '\n' +
            '\n'.join('| ' + ' | '.join(str(x) for x in row) + ' |' for row in comp_cmp), s)
        return [_rec(oid, k, 'verified' if (ok1 and ok2 and cls['tautology']) else 'mismatch', 'Wahrheitstafel $%s$' % fm.latex(fm.parse(f['formula'])), s, md,
                     dict(full_ok=ok1, compressed_ok=ok2, tautology=cls['tautology'], computed_full=comp_full, computed_compressed=comp_cmp))]
    if k == 'tautology_claims':
        return [rec_classify(x, 'tautology', oid, 'Behauptete Tautologie $%s$' % fm.latex(fm.parse(x))) for x in f['formulas']]
    if k == 'consequence_claims':
        return [rec_consequence(c['premises'], c['conclusion'], True, oid) for c in f['claims']]
    if k == 'tautology_questions':
        return [rec_classify(x, None, oid, 'Aufgabe (%s): $%s$' % (key, fm.latex(fm.parse(x)))) for key, x in sorted(f['formulas'].items())]
    s = 'Formale Kategorie „%s“ wird in diesem Lauf nicht ausgewertet.' % k
    return [_rec(oid, k, 'unsupported', 'Formaler Block (%s)' % k, s, s)]


# ------------------------------------------------------------------ Content Renderer
def render_object(o, level='###', status_line=None) -> str:
    L = ['%s %s – %s [%s]' % (level, o['label'], o['title'], TYPE_DE.get(o['type'], o['type'])),
         '*Quelle:* van Dalen, *Logic and Structure*, §%s, %s · Objekt `%s`' % (o['section'], _pages(o), o['id']), '',
         _quote(o['original']), '']
    if o['assumptions']: L.append('- **Voraussetzungen/Annahmen:** ' + '; '.join(o['assumptions']))
    if o['scope']: L.append('- **Geltungsbereich:** ' + o['scope'])
    r = o['relations']
    if r['requires']: L.append('- **Benötigt:** ' + ', '.join('`%s`' % x for x in r['requires']))
    if r['proof']: L.append('- **Beweis:** ' + ', '.join('`%s`' % x for x in r['proof']) + ' (nicht Teil dieses Kontexts)')
    for u in o['unresolved']: L.append('- **Offener Punkt:** ' + u)
    if status_line: L.append('- *Prüfstatus:* ' + status_line)
    return '\n'.join(L) + '\n'


def _oneline(o) -> str: return '- **%s** – %s (%s) · `%s`' % (o['label'], o['title'], _pages(o), o['id'])


def render_check(r) -> str:
    return '### %s\n*Status:* %s%s\n\n%s\n' % (r['title'], STATUS_TXT[r['status']],
                                                (' · Objekt `%s`' % r['object']) if r['object'] else '', r['md'])


# ------------------------------------------------------------------ Kontext-Assembler
def assemble(question, target_ids, objects=None, extra_checks=(), token_budget=3000, native='auto') -> dict:
    objs = OBJECTS if objects is None else objects
    idx = {o['id']: o for o in objs}
    miss = [t for t in target_ids if t not in idx]
    if miss and not DATA_AVAILABLE:
        raise KeyError('%s; Ziel-Objekte nicht aufloesbar: %s' % (DATA_ERROR, miss))
    if miss: raise KeyError('Unbekannte Ziel-Objekte: %s' % miss)
    native = load_native() if native == 'auto' else native
    unresolved = set()

    def dep(o, key):
        out = []
        for r in o['relations'][key]:
            if r in idx: out.append(idx[r])
            else: unresolved.add((o['id'], key, r))
        return out

    targets = [idx[t] for t in target_ids]; seen = set(target_ids)
    direct = []
    for t in targets:
        for d in dep(t, 'requires'):
            if d['id'] not in seen: seen.add(d['id']); direct.append(d)
    trans, front = [], list(direct)
    while front:
        nxt = []
        for o in front:
            for d in dep(o, 'requires'):
                if d['id'] not in seen: seen.add(d['id']); trans.append(d); nxt.append(d)
        front = nxt
    examples = []
    for t in targets:
        for d in dep(t, 'examples'):
            if d['id'] not in seen: seen.add(d['id']); examples.append(d)
    refs = []
    for t in targets:
        for d in dep(t, 'refs'):
            if d['id'] not in seen: seen.add(d['id']); refs.append(d)

    # deterministische Pruefungen: Ziele, Beispiele, direkte Voraussetzungen; dann Zusatzpruefungen
    recs, by_obj = [], {}
    for o in targets + examples + direct:
        rr = verify_object(o); by_obj[o['id']] = rr
        if o in targets or o in examples: recs += rr
    for c in extra_checks:
        if c['kind'] == 'consequence': recs.append(rec_consequence(c['premises'], c['conclusion'], None, None, c.get('title')))
        elif c['kind'] == 'classify': recs.append(rec_classify(c['formula'], None, None, c.get('title')))
        elif c['kind'] == 'equivalence': recs.append(rec_equivalence(c['left'], c['right'], None, c.get('title')))
        else: raise ValueError('Unbekannte Zusatzpruefung: %s' % c['kind'])
    counts = Counter(r['status'] for r in recs)

    def ostat(o):
        sn = check_snippets(o, native)
        c = Counter(r['status'] for r in by_obj.get(o['id'], []))
        v = ('; '.join('%d %s' % (n, s) for s, n in sorted(c.items())) or 'keine formale Prüfung')
        return 'Textebene-Beleg %d/%d Ausschnitten; deterministische Prüfung: %s' % (sn['found'], sn['total'], v)

    head = ['# Wissenschaftlicher Kontext', '',
            '**Fragestellung:** ' + question, '',
            '**Quelle:** van Dalen, *Logic and Structure* (PDF-SHA-256 `%s`), Pilotabschnitt §2.2 „Semantics“, PDF-Seiten 23–28.' % PDF_SHA256, '',
            '**Vertrauensstatus:** Objekte sind maschinell extrahiert (Pepper-OCR-Entwurf, native Textebene) und durch ein Sprachmodell semantisch '
            'strukturiert; nur teilweise visuell (VLM-gestützt) gegen die Originalseiten geprüft. **Keine menschliche Freigabe.** '
            'Prüfstatus „bestätigt“ bedeutet ausschließlich: Aussage stimmt mit einer unabhängigen klassischen Berechnung überein.', '',
            '## Hinweise zur Verwendung', '',
            '- Definitionen, Sätze und Voraussetzungen nur aus dem Wortlaut dieses Kontexts verwenden; keine Buchaussagen hinzuerfinden.',
            '- Wahrheitstafeln und Rechenergebnisse unverändert übernehmen, nicht neu berechnen oder „korrigieren“.',
            '- Trenne in der Antwort: *Buchaussage* (mit Seitenangabe) / *berechnetes Ergebnis* / *eigene Erklärung*.',
            '- Was hier fehlt oder als offen markiert ist, ausdrücklich als nicht belegt benennen.', '']
    sec_t = ['## Zielobjekt%s' % ('e' if len(targets) > 1 else ''), ''] + [render_object(o, '###', ostat(o)) for o in targets]
    sec_d = ['## Benötigte Grundlagen (direkte Voraussetzungen)', ''] + (
        [render_object(o, '###', ostat(o)) for o in direct] if direct else ['*Keine direkten Voraussetzungen im Pilotbestand.*', ''])
    sec_c = ['## Deterministisch geprüfte Ergebnisse', '',
             'Berechnet mit dem klassischen zweiwertigen Referenzevaluator (`sciencepdf_logic.formula`); **keine** RUML-Auswertung, '
             'kein Sprachmodell.', ''] + ([render_check(r) for r in recs] if recs else ['*Keine formalen Prüfungen für diese Objekte.*', ''])
    ex_md = ['## Zugehörige Buchbeispiele', ''] + [render_object(o, '###', ostat(o)) for o in examples] if examples else []
    sec_u = []
    if unresolved:
        sec_u = ['## Nicht auflösbare Referenzen', ''] + ['- `%s` verweist (%s) auf `%s`, das im Wissensbestand fehlt.' % u for u in sorted(unresolved)] + ['']
    lim = ['## Anwendungsgrenzen', '',
           '- Klassische zweiwertige Aussagenlogik; Wahrheitswerte 0/1, totale Belegungen. Fehlende Belegungen würden nicht als „falsch“ behandelt.',
           '- Regelauswertung (interne Regel-IR / RUML): in diesem Kontext **nicht** verwendet.',
           '- Pilotbestand umfasst nur §2.2; Definitionen davor (z. B. PROP, Atome) liegen außerhalb und sind als offen markiert.', '']
    allo = targets + direct + trans + examples + refs
    src = ['## Quellen und Prüfstatus', '', '| Objekt | Seiten (gedruckt / PDF) | Textebene-Beleg | Formale Prüfung |', '|---|---|---|---|']
    for o in allo:
        sn = check_snippets(o, native); c = Counter(r['status'] for r in by_obj.get(o['id'], []))
        src.append('| `%s` | %s / %s | %d/%d | %s |' % (o['id'], ','.join(str(p['printed']) for p in o['pages']), ','.join(str(p['phys']) for p in o['pages']),
                                                          sn['found'], sn['total'], ', '.join('%d %s' % (n, s) for s, n in sorted(c.items())) or '–'))
    src.append('')
    sec_tr_full = ['## Weitere Grundlagen (transitiv)', ''] + [render_object(o, '###') for o in trans] if trans else []
    sec_tr_one = ['## Weitere Grundlagen (nur Verweis, gekürzt)', ''] + [_oneline(o) for o in trans] + [''] if trans else []
    sec_ref_full = ['## Erläuternde Texte', ''] + [render_object(o, '###') for o in refs] if refs else []

    def build(tr, rf, note):
        parts = head + sec_t + sec_d + sec_c + ex_md + tr + rf + sec_u + lim + src
        if note: parts += ['## Kürzungshinweis', ''] + note + ['']
        return '\n'.join(parts).rstrip() + '\n'

    dropped = []
    tr_cur, rf_cur = sec_tr_full, sec_ref_full
    md = build(tr_cur, rf_cur, [])
    if _tok(md) > token_budget and rf_cur:
        rf_cur = []; dropped += ['Erläuternde Texte (%s)' % ', '.join('`%s`' % o['id'] for o in refs)]; md = build(tr_cur, rf_cur, [])
    if _tok(md) > token_budget and trans:
        tr_cur = sec_tr_one; dropped += ['Transitive Grundlagen nur als Verweis (%s)' % ', '.join('`%s`' % o['id'] for o in trans)]; md = build(tr_cur, rf_cur, [])
    if dropped:
        note = ['Aus Platzgründen weggelassen bzw. verkürzt (nicht Zielobjekt, nicht direkte Voraussetzung, kein Prüfergebnis): ' + '; '.join(dropped) + '.']
        md = build(tr_cur, rf_cur, note)
    exceeded = _tok(md) > token_budget      # auf dem FINALEN Text, nach Kuerzungshinweis
    audit = dict(
        renderer=RENDERER_VERSION, question=question, targets=list(target_ids), pdf_sha256=PDF_SHA256,
        included=[dict(id=o['id'], tier=t, content_hash=_h(o), snippets=check_snippets(o, native))
                  for t, group in (('target', targets), ('direct', direct), ('transitive', trans), ('example', examples), ('explanatory', refs)) for o in group],
        checks=[{k: v for k, v in r.items() if k != 'md'} for r in recs],
        check_counts=dict(sorted(counts.items())), consistent=counts.get('mismatch', 0) == 0,
        unresolved=[dict(object=a, relation=b, ref=c) for a, b, c in sorted(unresolved)], complete=not unresolved,
        dropped=dropped, token_budget=token_budget, token_estimate=_tok(md), token_estimate_method='len(chars)/3, Näherung',
        budget_exceeded_essential=exceeded, rule_evaluation='not_used', ruml='not_used',
        review_state='machine_extracted_unreviewed_by_human')
    audit['output_sha256'] = hashlib.sha256(md.encode('utf8')).hexdigest()
    return dict(markdown=md, audit=audit)


# ------------------------------------------------------------------ Demo (3 vorhandene Objekte)
DEMO = [
    ('q1-semantische-folgerung', 'Was bedeutet Γ ⊨ φ, und folgt φ aus φ → ψ und ψ?', ['vd.def.2.2.4.iii'],
     [dict(kind='consequence', premises=['phi → psi', 'psi'], conclusion='phi', title='Gegenprobe: Folgt $\\varphi$ aus $\\varphi\\to\\psi$ und $\\psi$?')]),
    ('q2-wahrheitstafel-implikation', 'Wie lautet die Wahrheitstafel der Implikation, und wann ist φ → ψ falsch?', ['vd.tt.imp'], []),
    ('q3-kontraposition', 'Ist (φ → ψ) ↔ (¬ψ → ¬φ) eine Tautologie? Zeige die Wahrheitstafel.', ['vd.tt.contraposition'],
     [dict(kind='equivalence', left='phi → psi', right='¬psi → ¬phi', title='Kontraposition: $\\varphi\\to\\psi$ vs. $\\neg\\psi\\to\\neg\\varphi$')]),
]


def main(out_dir=None):
    out = Path(out_dir) if out_dir else ROOT / 'logic-pilot/renderer-out'
    if not out.resolve().is_relative_to((ROOT / 'logic-pilot').resolve()): raise ValueError('Ausgabe nur unter logic-pilot/')
    out.mkdir(parents=True, exist_ok=True); man = {}
    for name, q, tids, extra in DEMO:
        p = assemble(q, tids, extra_checks=extra)
        (out / (name + '.context.md')).write_text(p['markdown'], encoding='utf8', newline='\n')
        (out / (name + '.audit.json')).write_text(json.dumps(p['audit'], indent=1, sort_keys=True, ensure_ascii=False), encoding='utf8', newline='\n')
        a = p['audit']
        print(name, 'tok~%d' % a['token_estimate'], a['check_counts'], 'consistent=%s' % a['consistent'], 'complete=%s' % a['complete'],
              'snip=%s' % [(i['id'], '%d/%d' % (i['snippets']['found'], i['snippets']['total'])) for i in a['included']])
    for f in sorted(out.glob('*')):
        if f.name != 'manifest.sha256.json': man[f.name] = hashlib.sha256(f.read_bytes()).hexdigest()
    (out / 'manifest.sha256.json').write_text(json.dumps(man, indent=1, sort_keys=True), encoding='utf8')
    print('manifest', len(man))


if __name__ == '__main__':
    main(sys.argv[1] if len(sys.argv) > 1 else None)
