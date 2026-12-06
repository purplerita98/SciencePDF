"""Klassischer Referenzevaluator fuer Aussagenlogik (Phase 3A.4).

Unabhaengig vom RUML-Adapter: eigener typisierter Syntaxbaum, eigener Parser, eigene
Semantik. Kein eval/exec, keine Strings als Code. Alle Grenzen sind hart.

Klassische Semantik: zweiwertig, totale Belegungen (0/1).
Partielle Belegungen (fehlende Variable) werden NICHT als falsch behandelt: die
Referenzsemantik liefert dann Kleene-stark (K3) mit None = 'unbekannt' bzw. verweigert die
Auswertung ('missing').  Beides ist getrennt von klassisch wahr/falsch.
"""
from __future__ import annotations
import itertools, re
from dataclasses import dataclass
from typing import Union

SCHEMA = 'sciencepdf.logic.formula/1'
MAX_CHARS = 400
MAX_NODES = 200
MAX_DEPTH = 40
MAX_VARS = 10          # 2^10 = 1024 Belegungen
MAX_ROWS = 1024
MAX_PREMISES = 8


class FormulaError(ValueError):
    """Eingabe ausserhalb des Datenvertrags (Syntax, Limits, unbekannte Zeichen)."""


@dataclass(frozen=True)
class Var: name: str
@dataclass(frozen=True)
class Const: value: int          # 0 = falsum, 1 = verum
@dataclass(frozen=True)
class Not: arg: 'F'
@dataclass(frozen=True)
class Bin: op: str; left: 'F'; right: 'F'    # op in {'and','or','imp','iff','xor'}
F = Union[Var, Const, Not, Bin]

SYMS = {'and': '∧', 'or': '∨', 'imp': '→', 'iff': '↔', 'xor': '⊕'}
TOK = re.compile(r'\s*(?:(?P<id>[A-Za-z][A-Za-z0-9_]*)|(?P<sym>[¬∧∨→↔⊕⊥⊤()]))')
ASCII = {'~': '¬', '!': '¬', '&': '∧', '/\\': '∧', '|': '∨', '\\/': '∨', '->': '→', '<->': '↔', '^': '⊕',
         'ϕ': 'φ'}
PREC_NOTE = ('Praezedenz: ¬ vor {∧,∨} vor → vor ↔; ∧/∨ nicht ohne Klammern mischen; '
             '→ und ↔ nicht ohne Klammern verketten.')


def _norm(s: str) -> str:
    if len(s) > MAX_CHARS: raise FormulaError('Formel zu lang')
    for a in sorted(ASCII, key=len, reverse=True): s = s.replace(a, ASCII[a])
    return s


def _tokens(s: str):
    s = _norm(s); i = 0; out = []
    while i < len(s):
        m = TOK.match(s, i)
        if not m:
            if s[i:].strip() == '': break
            raise FormulaError(f'Unerlaubtes Zeichen {s[i:].lstrip()[:1]!r}')
        out.append(m['id'] or m['sym']); i = m.end()
    return out


def parse(s: str) -> F:
    """Parst eine Formel. Nur die Zeichenklasse [A-Za-z0-9_¬∧∨→↔⊕⊥⊤()] ist zulaessig."""
    toks = _tokens(s); pos = [0]
    if not toks: raise FormulaError('leere Formel')
    def peek(): return toks[pos[0]] if pos[0] < len(toks) else None
    def take(): t = peek(); pos[0] += 1; return t
    def expect(t):
        if take() != t: raise FormulaError(f'{t!r} erwartet')
    def level_iff(d):
        a = level_imp(d)
        if peek() == '↔':
            take(); b = level_imp(d); a = Bin('iff', a, b)
            if peek() in ('↔', '→'): raise FormulaError('↔/→ ohne Klammern verkettet')
        return a
    def level_imp(d):
        a = level_conn(d)
        if peek() == '→':
            take(); b = level_conn(d); a = Bin('imp', a, b)
            if peek() in ('→', '↔'): raise FormulaError('→/↔ ohne Klammern verkettet')
        return a
    def level_conn(d):
        a = level_not(d); ops = set()
        while peek() in ('∧', '∨', '⊕'):
            op = {'∧': 'and', '∨': 'or', '⊕': 'xor'}[take()]; ops.add(op)
            if len(ops) > 1: raise FormulaError('∧/∨/⊕ ohne Klammern gemischt')
            a = Bin(op, a, level_not(d))
        return a
    def level_not(d):
        if d > MAX_DEPTH: raise FormulaError('Verschachtelung zu tief')
        t = peek()
        if t == '¬': take(); return Not(level_not(d + 1))
        if t == '(':
            take(); a = level_iff(d + 1); expect(')'); return a
        if t == '⊥': take(); return Const(0)
        if t == '⊤': take(); return Const(1)
        if t and re.fullmatch(r'[A-Za-z][A-Za-z0-9_]*', t): take(); return Var(t)
        raise FormulaError(f'Unerwartetes Token {t!r}')
    f = level_iff(0)
    if peek() is not None: raise FormulaError(f'Ueberzaehliges Token {peek()!r}')
    if size(f) > MAX_NODES: raise FormulaError('Formel zu gross')
    return f


def size(f: F) -> int:
    if isinstance(f, (Var, Const)): return 1
    if isinstance(f, Not): return 1 + size(f.arg)
    return 1 + size(f.left) + size(f.right)


def variables(f: F) -> list[str]:
    seen: list[str] = []
    def go(g):
        if isinstance(g, Var):
            if g.name not in seen: seen.append(g.name)
        elif isinstance(g, Not): go(g.arg)
        elif isinstance(g, Bin): go(g.left); go(g.right)
    go(f); return sorted(seen)


def show(f: F, top=True) -> str:
    """Kanonische, voll geklammerte Darstellung (eindeutig umkehrbar durch parse)."""
    if isinstance(f, Var): return f.name
    if isinstance(f, Const): return '⊤' if f.value else '⊥'
    if isinstance(f, Not): return '¬' + show(f.arg, False)
    s = f'{show(f.left, False)} {SYMS[f.op]} {show(f.right, False)}'
    return s if top else f'({s})'


def latex(f: F, top=True) -> str:
    L = {'and': r'\land', 'or': r'\lor', 'imp': r'\to', 'iff': r'\leftrightarrow', 'xor': r'\oplus'}
    greek = {'phi': r'\varphi', 'psi': r'\psi', 'sigma': r'\sigma', 'chi': r'\chi'}
    if isinstance(f, Var):
        m = re.fullmatch(r'p(\d+)', f.name)
        return f'p_{{{m[1]}}}' if m else greek.get(f.name, f.name)
    if isinstance(f, Const): return r'\top' if f.value else r'\bot'
    if isinstance(f, Not): return r'\neg ' + latex(f.arg, False)
    s = f'{latex(f.left, False)} {L[f.op]} {latex(f.right, False)}'
    return s if top else f'({s})'


# ---------------------------------------------------------------- klassische Semantik
def evaluate(f: F, v: dict) -> int:
    """Total-klassisch: jede vorkommende Variable MUSS in v mit 0/1 belegt sein, sonst
    FormulaError('missing')  (kein stilles Falsch)."""
    if isinstance(f, Var):
        if f.name not in v: raise FormulaError(f'missing:{f.name}')
        x = v[f.name]
        if x not in (0, 1) or isinstance(x, bool): raise FormulaError(f'bad-value:{f.name}')
        return x
    if isinstance(f, Const): return f.value
    if isinstance(f, Not): return 1 - evaluate(f.arg, v)
    a, b = evaluate(f.left, v), evaluate(f.right, v)
    return {'and': min(a, b), 'or': max(a, b), 'imp': 0 if (a == 1 and b == 0) else 1,
            'iff': 1 if a == b else 0, 'xor': 1 if a != b else 0}[f.op]


def evaluate_k3(f: F, v: dict):
    """Kleene-stark (None = unbekannt). Unabhaengige Referenz fuer partielle Belegungen."""
    if isinstance(f, Var): return v.get(f.name)
    if isinstance(f, Const): return f.value
    if isinstance(f, Not):
        x = evaluate_k3(f.arg, v); return None if x is None else 1 - x
    a, b = evaluate_k3(f.left, v), evaluate_k3(f.right, v)
    op = f.op
    if op == 'and':
        if a == 0 or b == 0: return 0
        return None if (a is None or b is None) else 1
    if op == 'or':
        if a == 1 or b == 1: return 1
        return None if (a is None or b is None) else 0
    if op == 'imp':   # a -> b  ==  (not a) or b
        if a == 0 or b == 1: return 1
        return None if (a is None or b is None) else 0
    if a is None or b is None: return None
    return (1 if a == b else 0) if op == 'iff' else (1 if a != b else 0)


def assignments(names: list[str]):
    if len(names) > MAX_VARS: raise FormulaError(f'mehr als {MAX_VARS} Variablen')
    for bits in itertools.product((0, 1), repeat=len(names)):
        yield dict(zip(names, bits))


def truth_table(fs: list[F], names: list[str] | None = None) -> dict:
    """Wahrheitstabelle ueber der Variablenvereinigung. Zeilenreihenfolge: 0..0 bis 1..1."""
    if len(fs) > MAX_PREMISES + 1: raise FormulaError('zu viele Formeln')
    names = names if names is not None else sorted({n for f in fs for n in variables(f)})
    if len(names) > MAX_VARS: raise FormulaError(f'mehr als {MAX_VARS} Variablen')
    rows = []
    for v in assignments(names):
        rows.append(dict(v=v, values=[evaluate(f, v) for f in fs]))
    return dict(schema=SCHEMA, variables=names, formulas=[show(f) for f in fs], rows=rows)


def classify(f: F) -> dict:
    t = truth_table([f]); vals = [r['values'][0] for r in t['rows']]
    taut, unsat = all(x == 1 for x in vals), all(x == 0 for x in vals)
    kind = 'tautology' if taut else 'contradiction' if unsat else 'contingent'
    sat_row = next((r['v'] for r in t['rows'] if r['values'][0] == 1), None)
    cex_row = next((r['v'] for r in t['rows'] if r['values'][0] == 0), None)
    return dict(kind=kind, tautology=taut, contradiction=unsat, satisfiable=not unsat,
                model=sat_row, countermodel=cex_row, true_rows=sum(vals), rows=len(vals), table=t)


def equivalent(f: F, g: F) -> dict:
    t = truth_table([f, g]); diff = [r['v'] for r in t['rows'] if r['values'][0] != r['values'][1]]
    return dict(equivalent=not diff, countermodel=diff[0] if diff else None, table=t)


def consequence(premises: list[F], concl: F) -> dict:
    """Gamma ⊨ concl (klassisch, semantisch). Gegenbelegung: macht alle Praemissen wahr, concl falsch."""
    if len(premises) > MAX_PREMISES: raise FormulaError('zu viele Praemissen')
    t = truth_table(list(premises) + [concl]); n = len(premises)
    cex = [r['v'] for r in t['rows'] if all(x == 1 for x in r['values'][:n]) and r['values'][n] == 0]
    return dict(consequence=not cex, countermodel=cex[0] if cex else None, table=t,
                premise_models=sum(1 for r in t['rows'] if all(x == 1 for x in r['values'][:n])))


def substitute(f: F, name: str, g: F) -> F:
    """Definition 2.2.5: f[g/name] (rein syntaktisch, strukturell rekursiv)."""
    if isinstance(f, Var): return g if f.name == name else f
    if isinstance(f, Const): return f
    if isinstance(f, Not): return Not(substitute(f.arg, name, g))
    return Bin(f.op, substitute(f.left, name, g), substitute(f.right, name, g))
