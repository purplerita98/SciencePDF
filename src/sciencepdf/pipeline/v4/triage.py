"""Deterministische, einheitenlokale Triage fuer v4-Extraktionslaeufe.

Ziel: die visuelle Pruefung durch den Menschen nur dort anfordern, wo es einen
belegbaren Grund gibt. Die Entscheidung faellt ausschliesslich auf Daten, die
beim Extrahieren entstanden sind (kein Modell, kein Netz, keine Zufaelligkeit):

  * Seitentyp aus den Geometrie-Methoden und der Laenge des Draft-Textes,
  * Prozesszustand aus ``draft/record.json`` (``success``, ``finish``),
  * Seiten-Hints aus ``control/result.json``,
  * LaTeX-/Extraktionsdefekte der Einheit selbst.

``auto_pass`` ist eine Routing-Entscheidung, **kein** Nachweis: es setzt nie
``verified_region``, ``approved`` oder einen menschlichen Beleg. Der Review-Gate
und die P1c-Sperre bleiben unberuehrt. Aus demselben Grund nimmt der
Notebook-Gate ``knowledge.core.notebook.ALLOWED_SOURCE_TRUST`` die Klasse
``auto_consistent`` bewusst **nicht** auf: eine unbelegte Einheit darf keinen
``source_backed``-Beleg tragen (dort gilt T1/T2/T3 oder eine gepruefte Region).

Bewusste Grenze: ``native_anchor_missing`` blockiert nicht. Der Hinweis
vergleicht nativen Prosatext woertlich mit dem Draft; im Bestand sind 94 % der
Treffer reine Format-Differenzen (``10°`` vs. ``$10^\\circ$``, Zeilenumbruch).
Er wird als informatives Metadatum mitgefuehrt (:func:`informational_notes`),
nicht als Unsicherheit gezaehlt.

Profile
-------
``profile='native'`` ist der Bestand: nur native Seiten koennen ``auto_pass``
erreichen. ``profile='scan'`` ist ein **Opt-in fuer reine Scan-PDFs**: dort ist
eine Seite zulaessig, die ausschliesslich aus Tesseract-Zeilen besteht, wenn sie
OCR-Text geliefert hat und keine Geometrie-Warnung (``low_ocr_confidence``) traegt.
Das pauschale Seiten-Banner ``uncertainty`` blockiert im Scan-Profil nicht - es
steht auf jeder Scan-Seite und traegt keinen Befund; blockiert wird nur ein
spezifischer Defekt-Hinweis (:data:`SCAN_BLOCKING_HINT_TYPES`). Beide Profile
bleiben reine Routing-Entscheidungen: sie erzeugen keine Freigabe.

Einheitenvertrag
----------------
``page_meta`` (Seitenebene)::

    {
      'page': 'p000023',            # optional, nur fuer Ausgabe
      'ptype': 'nativ' | 'scan' | 'leer',
      'hints': ['native_anchor_missing', ...],   # Typen der Seiten-Hints
      'unit_warnings': 0,           # grobe Seitenstrafe, optional
      'record_ok': True,            # record.json success is not False
      'finish': 'stop' | 'length' | None,
      'ocr_lines': 7,               # geometry-Eintraege kind='text' mit tesseract
      'geo_warnings': ['low_ocr_confidence'],    # eindeutige Warnungen, sortiert
    }

``unit`` (Einheitenebene)::

    {
      'unit': 'd0002', 'kind': 'paragraph',
      'kinds': ['paragraph', 'inline_math'],     # Mitgliedstypen, optional
      'text': '...', 'warning': False,
      'warnings': [],               # optional, einheitenlokale Warnungen
    }
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

BLOCKING_HINT_TYPES = ('uncertainty', 'equation_tag_missing')
PROFILES = ('native', 'scan')
# Scan-Profil: nur ein spezifischer Defekt blockiert. ``uncertainty`` ist dort das
# pauschale Seiten-Banner ("Draft ist knapp/unvollstaendig"), das praktisch jede
# Scan-Seite traegt - es wird informativ ausgewiesen, nicht als Befund gezaehlt.
SCAN_BLOCKING_HINT_TYPES = ('equation_tag_missing', 'formula_incomplete',
                            'scan_table_missing', 'draft_repeat', 'derivation_layout')
INFORMATIONAL_HINT_TYPES = ('native_anchor_missing',)
# Zusaetzlich im Scan-Profil informativ (blockiert dort nicht).
SCAN_INFORMATIONAL_HINT_TYPES = ('uncertainty',)
TEXT_KINDS = ('paragraph', 'heading', 'list_item')
MATH_KINDS = ('display_math',)
TABLE_KINDS = ('table', 'table_row', 'table_cell')
# Struktur-Container: sie tragen keinen eigenen Inhalt und gehoeren nicht in die
# Pruef-Queue (ihre Kinder werden einzeln bewertet).
CONTAINER_KINDS = ('page', 'list')
REVIEWABLE_KINDS = TEXT_KINDS + MATH_KINDS

# Befehle, die ohne Argument stehen duerfen - ein Text, der damit endet, ist
# nicht abgeschnitten. Alles andere am Ende gilt als abgeschnittener Befehl.
TERMINAL_COMMANDS = frozenset({
    'ldots', 'cdots', 'dots', 'vdots', 'ddots', 'quad', 'qquad', 'infty',
    'circ', 'pm', 'mp', 'times', 'cdot', 'ast', 'star', 'div',
    'le', 'leq', 'ge', 'geq', 'ne', 'neq', 'lt', 'gt', 'equiv', 'sim',
    'approx', 'propto', 'll', 'gg',
    'in', 'notin', 'ni', 'subset', 'subseteq', 'supset', 'supseteq', 'cup', 'cap',
    'setminus', 'emptyset', 'varnothing', 'forall', 'exists', 'neg', 'lnot',
    'land', 'lor', 'wedge', 'vee', 'to', 'gets', 'rightarrow', 'leftarrow',
    'Rightarrow', 'Leftarrow', 'leftrightarrow', 'Leftrightarrow', 'implies',
    'iff', 'mapsto', 'mid', 'parallel', 'perp', 'angle',
    'alpha', 'beta', 'gamma', 'delta', 'epsilon', 'varepsilon', 'zeta', 'eta',
    'theta', 'vartheta', 'iota', 'kappa', 'lambda', 'mu', 'nu', 'xi', 'pi',
    'rho', 'sigma', 'tau', 'upsilon', 'phi', 'varphi', 'chi', 'psi', 'omega',
    'Gamma', 'Delta', 'Theta', 'Lambda', 'Xi', 'Pi', 'Sigma', 'Phi', 'Psi', 'Omega',
    'sum', 'prod', 'int', 'iint', 'oint', 'lim', 'limsup', 'liminf',
    'log', 'ln', 'exp', 'sin', 'cos', 'tan', 'cot', 'sec', 'csc', 'arcsin',
    'arccos', 'arctan', 'sinh', 'cosh', 'tanh', 'det', 'dim', 'ker', 'deg',
    'max', 'min', 'sup', 'inf', 'gcd', 'bmod', 'mod',
    'partial', 'nabla', 'hbar', 'ell', 'Re', 'Im', 'aleph', 'prime',
    'langle', 'rangle', 'lfloor', 'rfloor', 'lceil', 'rceil', 'backslash',
    'therefore', 'because', 'checkmark', 'square', 'Box', 'blacksquare',
    'hline', 'top', 'bot', 'perp', 'S', 'P', 'dag', 'ddag',
})

# Befehle, die zwingend ein Argument in geschweiften Klammern brauchen.
_ARGUMENT_COMMANDS = ('frac', 'sqrt', 'text', 'mathbb', 'mathcal', 'overline',
                      'underline', 'mathrm', 'mathbf', 'mathit', 'textbf', 'textit',
                      'operatorname', 'binom')


def _visible(text: str) -> str:
    """Entfernt escapte Klammern/Dollarzeichen, damit die Zaehlung stimmt."""
    t = text.replace('\\{', '').replace('\\}', '')
    return t.replace('\\$', '')


def latex_defects(text: str) -> list[str]:
    """Eindeutige LaTeX-/Extraktionsdefekte einer Einheit (leer = unauffaellig).

    Geprueft wird nur, was ohne Deutung entscheidbar ist: ungerade Dollar-Zahl,
    unpaarige Umgebungen/Klammern, Argumentbefehle ohne ``{``, leere
    Display-Mathe, Platzhalter, Ersatzzeichen und ein abgeschnittener Befehl.
    """
    t = text or ''
    visible = _visible(t)
    defects = []

    if visible.count('$') % 2:
        defects.append('ungerade $-Anzahl')
    if len(re.findall(r'\\begin\s*\{', t)) != len(re.findall(r'\\end\s*\{', t)):
        defects.append('begin/end unpaarig')
    if len(re.findall(r'\\left(?![a-zA-Z])', t)) != len(re.findall(r'\\right(?![a-zA-Z])', t)):
        defects.append('left/right unpaarig')
    if visible.count('{') != visible.count('}'):
        defects.append('Klammern unpaarig')
    for command in _ARGUMENT_COMMANDS:
        # Optionsargumente wie \sqrt[3]{x} sind zulaessig; erst ein fehlendes
        # ``{``/``[`` nach dem Befehl ist ein Defekt.
        if re.search(r'\\%s(?![a-zA-Z])\s*(?![\s]*[\[{])' % command, t):
            defects.append('\\%s ohne {' % command)
    if re.search(r'\$\$\s*\$\$', t):
        defects.append('leere Display-Mathe')
    if '<<' in t or '>>' in t:
        defects.append('Platzhalter <<</>>>')
    if '\ufffd' in t:
        defects.append('Ersatzzeichen U+FFFD')
    tail = re.search(r'\\([a-zA-Z]+)\s*$', t.rstrip())
    if tail and tail.group(1) not in TERMINAL_COMMANDS:
        defects.append('abgeschnittener Befehl am Ende')
    return defects


def _check_profile(profile: str) -> str:
    """Validiert den Profilnamen frueh (ein Tippfehler darf nicht still durchlaufen)."""
    if profile not in PROFILES:
        raise ValueError('unbekanntes Triage-Profil: %r (erlaubt: %s)'
                         % (profile, ', '.join(PROFILES)))
    return profile


def evaluate_unit(page_meta: dict, unit: dict, *,
                  profile: str = 'native') -> tuple[str, list[str]]:
    """Bewertet eine Einheit: ``('auto_pass', [])`` oder ``('review_required', gruende)``.

    Alle Regeln sind Ausschlussregeln; der erste zutreffende Grund wird nicht
    abgekuerzt, damit die Queue den vollstaendigen Befund zeigt.

    ``profile='native'`` ist das bisherige Verhalten (nur native Seiten passieren).
    ``profile='scan'`` laesst zusaetzlich reine Tesseract-Seiten zu, verlangt dort
    aber OCR-Zeilen und eine Geometrie ohne ``low_ocr_confidence``; blockiert wird
    nur ein spezifischer Defekt-Hinweis, nicht das pauschale ``uncertainty``.
    """
    _check_profile(profile)
    scan = profile == 'scan'
    reasons = []

    ptype = str(page_meta.get('ptype') or '').strip().lower()
    if scan:
        if ptype not in ('nativ', 'scan'):
            reasons.append('seitentyp=%s' % (ptype or 'unbekannt'))
        elif ptype == 'scan':
            # Scan-Seite ohne OCR-Zeilen: es gibt keinen Text, der geprueft werden
            # koennte - und eine niedrige Tesseract-Konfidenz ist ein Befund.
            if (page_meta.get('ocr_lines') or 0) <= 0:
                reasons.append('ocr_zeilen_fehlen')
            if 'low_ocr_confidence' in tuple(page_meta.get('geo_warnings') or ()):
                reasons.append('low_ocr_confidence')
    elif ptype != 'nativ':
        reasons.append('seitentyp=%s' % (ptype or 'unbekannt'))

    if page_meta.get('record_ok') is False:
        reasons.append('draft_fehlgeschlagen')
    finish = page_meta.get('finish')
    if finish is not None and finish != 'stop':
        reasons.append('finish=%s' % finish)

    hint_types = SCAN_BLOCKING_HINT_TYPES if scan else BLOCKING_HINT_TYPES
    hints = page_meta.get('hints') or ()
    blocking = [t for t in dict.fromkeys(hints) if t in hint_types]
    if blocking:
        reasons.append('hint=' + ','.join(blocking))

    if unit.get('warning') or unit.get('warnings') or (page_meta.get('unit_warnings') or 0) > 0:
        reasons.append('unit_warnung')

    kinds = list(unit.get('kinds') or [unit.get('kind')])
    kind = unit.get('kind')
    if any(k in TABLE_KINDS for k in kinds):
        reasons.append('tabelle')
    text = unit.get('text') or ''
    if not text.strip():
        reasons.append('leerer_text')
    if kind not in REVIEWABLE_KINDS:
        reasons.append('kind=%s' % (kind or 'unbekannt'))

    defects = latex_defects(text)
    if defects:
        reasons.append('latex: ' + '; '.join(defects))

    return ('review_required', reasons) if reasons else ('auto_pass', [])


def informational_notes(page_meta: dict, *, profile: str = 'native') -> list[str]:
    """Nicht blockierende Hint-Typen der Seite (nur zur Anzeige/Protokollierung).

    Im Scan-Profil ist zusaetzlich ``uncertainty`` informativ: das Seiten-Banner
    steht auf jeder Scan-Seite und belegt keinen Defekt.
    """
    allowed = INFORMATIONAL_HINT_TYPES + (SCAN_INFORMATIONAL_HINT_TYPES if profile == 'scan' else ())
    hints = page_meta.get('hints') or ()
    return [t for t in dict.fromkeys(hints) if t in allowed]


# --------------------------------------------------------------------- Run lesen

def _read_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return default


def page_meta_from_disk(page_dir: Path) -> dict:
    """Leitet die Seitenmerkmale aus ``control``/``draft`` ab (nicht aus status.json)."""
    control = _read_json(page_dir / 'control/result.json', {}) or {}
    record = _read_json(page_dir / 'draft/record.json', {}) or {}
    md_path = page_dir / 'draft/page.md'
    md = md_path.read_text(encoding='utf-8', errors='replace') if md_path.is_file() else ''

    # Nur echte Textzeilen zaehlen: `pdfplumber:image-object` ist eine Bildregion
    # und belegt keinen nativen Text.
    geometry = control.get('geometry') or []
    text_lines = [g for g in geometry if g.get('kind') == 'text']
    native_lines = sum(1 for g in text_lines if 'pdfplumber' in (g.get('method') or ''))
    ocr_lines = sum(1 for g in text_lines if 'tesseract' in (g.get('method') or ''))

    # Geometrie-Warnungen (z. B. `low_ocr_confidence` aus der Tesseract-Zeile)
    # sammeln: nur eindeutige, nichtleere Strings, sortiert.
    geo_warnings = set()
    for g in geometry:
        warnings = g.get('warnings')
        if isinstance(warnings, str):
            warnings = [warnings]
        for w in warnings or ():
            if isinstance(w, str) and w:
                geo_warnings.add(w)

    text_len = len(re.sub(r'\s+', '', md))
    if text_len < 40:
        ptype = 'leer'
    elif native_lines == 0 or ocr_lines > native_lines:
        ptype = 'scan'
    else:
        ptype = 'nativ'

    hints = [h.get('type') for h in control.get('hints') or [] if h.get('type')]
    return dict(page=page_dir.name, ptype=ptype, hints=hints,
                unit_warnings=0, record_ok=record.get('success'),
                finish=record.get('finish'), text_len=text_len,
                ocr_lines=ocr_lines, geo_warnings=sorted(geo_warnings))


def _unit_text(members: list) -> str:
    """Mitgliedstexte verbinden, ohne Formeln zu verdoppeln.

    Der Elternknoten traegt seine Inline-Formeln im Bestand bereits im eigenen
    Text; ein blindes Join zeigt sie sonst zweimal.
    """
    parts = []
    for member in members:
        text = (member.get('text') or '').strip()
        if not text:
            continue
        if parts and text in '\n\n'.join(parts):
            continue
        parts.append(text)
    return '\n\n'.join(parts)


def unit_from_nodes(group_id: str, kind: str, member_nodes: list, *,
                    warning: bool = False) -> dict:
    """Einheiten-Dict aus bereits aufgeloesten Knoten (gleiche Textregel wie im CLI)."""
    return dict(unit=group_id, kind=kind, kinds=[m.get('kind') for m in member_nodes],
                text=_unit_text(member_nodes), warning=bool(warning))


def units_from_control(control: dict, page_id: str) -> list[dict]:
    """Bildet die Einheiten wie ``review_engine._view``/``page_review.unit_members``."""
    from .page_review import unit_members

    nodes = control.get('nodes') or []
    by = {n['id']: n for n in nodes}
    units, visited = [], set()
    for node in nodes:
        if node['id'] in visited:
            continue
        try:
            members, structural, warning = unit_members(node, by, generated=False)
        except (KeyError, ValueError):
            continue
        ids = [m['id'] for m in members]
        visited.update(ids)
        member_nodes = [by[i] for i in ids if i in by]
        kinds = [m.get('kind') for m in member_nodes]
        units.append(dict(page=page_id, unit=node['id'], kind=node.get('kind'),
                          structural=bool(structural), warning=bool(warning),
                          kinds=kinds, text=_unit_text(member_nodes)))
    return units


def triage_run(run_dir: Path, *, profile: str = 'native') -> dict:
    """Bewertet einen Run rein lesend; liefert Zaehler und die Queue.

    ``profile='scan'`` wertet reine Tesseract-Runs aus; der Run wird nur gelesen.
    """
    _check_profile(profile)
    run_dir = Path(run_dir)
    pages = sorted(d for d in run_dir.iterdir() if d.is_dir() and d.name.startswith('p'))
    counts = dict(pages=len(pages), units=0, containers=0, auto_pass=0,
                  review_required=0, pages_clean=0, pages_unreadable=0)
    informational = {}
    queue = []
    for page_dir in pages:
        control = _read_json(page_dir / 'control/result.json', None)
        if control is None:
            counts['pages_unreadable'] += 1
            queue.append(dict(page=page_dir.name, unit_id=None, kind=None,
                              reasons=['control_fehlt'], text=''))
            continue
        meta = page_meta_from_disk(page_dir)
        for hint in informational_notes(meta, profile=profile):
            informational[hint] = informational.get(hint, 0) + 1
        flagged = 0
        for unit in units_from_control(control, page_dir.name):
            if unit['kind'] in CONTAINER_KINDS:
                counts['containers'] += 1
                continue
            counts['units'] += 1
            decision, reasons = evaluate_unit(meta, unit, profile=profile)
            counts[decision] += 1
            if decision != 'auto_pass':
                flagged += 1
                queue.append(dict(page=unit['page'], unit_id=unit['unit'], kind=unit['kind'],
                                  reasons=reasons,
                                  text=re.sub(r'\s+', ' ', unit['text']).strip()[:200]))
        counts['pages_clean'] += int(flagged == 0)
    counts['queue'] = len(queue)
    return dict(profile=profile, counts=counts, queue=queue, informational=informational)


def _pct(part: int, total: int) -> float:
    return round(100.0 * part / total, 1) if total else 0.0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description='Deterministische Einheiten-Triage fuer einen v4-Run (nur lesend).')
    parser.add_argument('run_dir', type=Path, help='Run-Verzeichnis mit p000001..pNNNNNN')
    parser.add_argument('--profile', choices=PROFILES, default='native',
                        help='native = Bestand (nur native Seiten), '
                             'scan = reine Scan-PDFs (Tesseract-Geometrie)')
    parser.add_argument('--json', dest='json_path', type=Path,
                        help='Unsicherheits-Queue als JSON schreiben (nur review_required)')
    args = parser.parse_args(argv)

    if not args.run_dir.is_dir():
        print('kein Run-Verzeichnis: %s' % args.run_dir, file=sys.stderr)
        return 2
    result = triage_run(args.run_dir, profile=args.profile)
    counts = result['counts']
    total = counts['units']

    print('Profil: %s' % result['profile'])
    print('Seiten: %d (ohne Queue-Eintrag: %d)' % (counts['pages'], counts['pages_clean']))
    if counts['pages_unreadable']:
        print('Seiten ohne control/result.json: %d' % counts['pages_unreadable'])
    print('Einheiten: %d reviewbar, %d Container uebersprungen'
          % (total, counts['containers']))
    print('auto_pass:        %5d (%5.1f%%)' % (counts['auto_pass'], _pct(counts['auto_pass'], total)))
    print('review_required:  %5d (%5.1f%%)'
          % (counts['review_required'], _pct(counts['review_required'], total)))
    if result['informational']:
        print('Seiten mit informativem Hint (blockiert nicht): '
              + ', '.join('%s=%d' % kv for kv in sorted(result['informational'].items())))

    if args.json_path:
        args.json_path.parent.mkdir(parents=True, exist_ok=True)
        args.json_path.write_text(json.dumps(dict(
            run=str(args.run_dir), profile=result['profile'], counts=counts,
            queue=result['queue']),
            ensure_ascii=False, indent=1), encoding='utf-8')
        print('Queue: %d Eintraege -> %s' % (len(result['queue']), args.json_path))
    else:
        print('Queue: %d Eintraege' % len(result['queue']))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
