"""Regression: math.tex enthält jedes Mathe-Fragment vollständig und sauber getrennt.

Befund aus dem Conway-Pepper-Lauf (S. 15-17): `math.tex` begann mit
"% Unverified; do not compile automatically." und direkt dahinter ohne Leerzeile dem ersten
Fragment, sodass dieses beim Trennen an Leerzeilen an der Kommentarzeile hing und fehlte.
Zudem ließ die frühere Alternation mit Lookbehind/Lookahead auf dem Rohstring direkt
benachbarte Inline-Spans (z. B. "$a$$b$") komplett aus.
"""
import re

from sciencepdf.pipeline.v4 import ocr_attempt
from sciencepdf.pipeline.v4 import pipeline as pl

HEADER = '% Unverified; do not compile automatically.'

SAMPLE = (
    '# Chapter I\n\n'
    'We denote the set of all real numbers by $\\mathbb{R}$. '
    'Adjacent $a$$b$ and masked $\\$5$ stay intact.\n\n'
    '$$\\begin{aligned}\nx &= 1\\\\\ny &= 2\n\\end{aligned}$$\n\n'
    'Then $z$ and $\\bar{z}$ finish the line.\n'
)

FRAGMENTS = [
    '\\mathbb{R}',
    'a', 'b',
    '\\$5',
    '\\begin{aligned}\nx &= 1\\\\\ny &= 2\n\\end{aligned}',
    'z',
    '\\bar{z}',
]


def test_math_fragments_keeps_leading_inline_adjacent_spans_and_display_block():
    assert pl.math_fragments(SAMPLE) == FRAGMENTS


def test_math_tex_separates_header_and_first_fragment():
    tex = pl.math_tex(SAMPLE)
    assert tex == HEADER + '\n\n' + '\n\n'.join(FRAGMENTS)
    assert tex.split('\n\n') == [HEADER] + FRAGMENTS
    assert math_delimiters(tex) == 0


def test_empty_fragments_are_dropped_and_blank_text_keeps_header_only():
    assert pl.math_fragments('leer $ $ und $$  $$ und $$x$$ und $$$$') == ['x']
    assert pl.math_tex('kein Mathe') == HEADER + '\n'
    assert pl.math_tex('') == HEADER + '\n'


def math_delimiters(text):
    """Anzahl übrig gebliebener unmaskierter Dollarzeichen (Begrenzer müssen gestrippt sein)."""
    return len(re.findall(r'(?<!\\)\$', text))


def test_record_writes_complete_math_tex(tmp_path, monkeypatch):
    text = (
        'The Complex Number System\n\n'
        'By letting $z$ and $w$ be real numbers we use $\\mathbb{R}$; adjacent $a$$b$.\n\n'
        '$$\\frac{1}{a+ib} = \\frac{a-ib}{a^2+b^2}$$\n'
    )
    reply = {'choices': [{'message': {'content': text}, 'finish_reason': 'stop'}],
             'usage': {'completion_tokens': 12}, 'timings': {}}
    transport = {'error': None, 'failure_kind': None, 'seconds': 0.01}

    def fake_call(out, body, timeout=150):
        (out / 'response.raw').write_bytes(b'{}')
        return reply, transport

    monkeypatch.setattr(ocr_attempt, 'call', fake_call)
    image = tmp_path / 'page.png'
    image.write_bytes(b'\x89PNG\r\n\x1a\n')
    out = tmp_path / 'p000015' / 'draft'
    out.mkdir(parents=True)

    pl.record(out, image, {'settings': {}}, {'build': 1}, 0, {})

    assert (out / 'page.md').read_text(encoding='utf8') == text
    tex = (out / 'math.tex').read_text(encoding='utf8')
    assert tex.split('\n\n') == [
        HEADER,
        'z',
        'w',
        '\\mathbb{R}',
        'a',
        'b',
        '\\frac{1}{a+ib} = \\frac{a-ib}{a^2+b^2}',
    ]
    assert math_delimiters(tex) == 0
    record = pl.read(out / 'record.json')
    assert record['success'] is True and record['outcome'] == 'draft'
