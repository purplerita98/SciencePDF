"""Bounded JSON envelope and non-executing mathematical preview checks."""
import re
from legacy.v3.sciencepdf_v3 import preflight, mathregions

EXTRA={'binom','dbinom','tbinom','sim','approx','to','rightarrow','neg','land','lor','underbrace','overbrace','begin','end'}

def parse(raw):
    if not isinstance(raw,str) or len(raw)>preflight.LIMIT:
        raise ValueError('invalid response size')
    value=raw.strip()
    fenced=re.fullmatch(r'```(?:json)?\s*\n(.*?)\n```',value,re.S|re.I)
    obj=preflight.parse_json(fenced[1] if fenced else value)
    if (not isinstance(obj,dict) or set(obj)!={'latex'} or not isinstance(obj['latex'],str)
            or not obj['latex'].strip() or len(obj['latex'])>2000):
        raise ValueError('invalid transcription schema')
    return obj['latex']


def validate(latex):
    unknown=set(re.findall(r'\\([A-Za-z]+)',latex))-mathregions.COMMANDS-EXTRA
    if unknown: return 'unsupported',None
    if re.search(r'[\x00-\x1f\x7f-\x9f\ud800-\udfff$%<>#]',latex): return 'invalid',None
    env=re.fullmatch(r'\\begin\{(aligned|gathered)\}(.*?)\\end\{\1\}',latex.strip(),re.S)
    if env:
        rows=[x.replace('&','').strip() for x in env[2].split(r'\\')]
        if not 1<=len(rows)<=12 or any(not x for x in rows): return 'invalid',None
        checks=[validate(x) for x in rows] if not any(re.search(r'\\(?:begin|end)\b',x) for x in rows) else [('unsupported',None)]
        return ('invalid' if any(x[0]=='invalid' for x in checks) else 'inconclusive'),None
    if re.search(r'\\(?:begin|end)\b',latex) or '&' in latex: return 'unsupported',None
    group=re.sub(r'\\[{}]','',latex); depth=0
    for c in group:
        depth+=(c=='{')-(c=='}')
        if not 0<=depth<=24: return 'invalid',None
    if depth: return 'invalid',None
    bare=re.sub(r'\\text\{[^{}]*\}|\\(?:left|right)\.?','',latex)
    if bare.count('(')<bare.count(')') or bare.count('[')<bare.count(']'):
        # Stray closers are suspicious except for continuation rows and exercise labels.
        if not re.match(r'\s*(?:[=+−-]|[a-z]\))',bare): return 'invalid',None
    if re.search(r'\\(?:[dt]?frac|[dt]?binom)\s*\{[^{}]*\}\s*$',latex): return 'invalid',None
    candidate=re.sub(r'\\(?:d|t)binom\b',r'\\binom',latex)
    candidate=re.sub(r'\\(?:d|t)frac\b',r'\\frac',candidate)
    candidate=re.sub(r'\\tag\{([0-9.]+)\}$',r'\\qquad (\1)',candidate)
    if len(candidate)>900: return 'inconclusive',None
    import io
    try:
        import matplotlib
        from matplotlib.mathtext import math_to_image
        out=io.BytesIO()
        with mathregions.MATH_RENDER_LOCK, matplotlib.rc_context({'text.usetex':False,'text.parse_math':True}):
            math_to_image('$'+candidate+'$',out,dpi=155,format='png')
        return 'renderable',out.getvalue()
    except (ImportError,ValueError,RuntimeError,OverflowError,RecursionError): return 'inconclusive',None
