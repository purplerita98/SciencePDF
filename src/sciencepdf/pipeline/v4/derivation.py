"""Bound, read-only transcription of two-dimensional math from native PDF geometry.

Layout evidence is not a proof check, and does not replace the OCR or a review event.
"""
from collections import OrderedDict
import hashlib
from itertools import islice
import logging
from pathlib import Path
import re
import statistics
import threading

import pdfplumber
from pdfminer.pdfpage import PDFPage as MinerPage
from pdfplumber.page import Page as PlumberPage

from .regions import bbox_ok

LOG = logging.getLogger(__name__)

# The one region limit: 18 % of the page may be read as a formula, no reader may differ.
MAX_REGION_SHARE = .18

# Content-addressed and process-wide: one page is parsed once per (document, page,
# reader), so a review request reads the same evidence as the request before it.
NATIVE_PAGES, NATIVE_LIMIT = OrderedDict(), 8
_NATIVE_LOCK = threading.Lock()
_FLIGHTS = {}
# Bump when the snapshot below reads more or fewer fields from the parsed page.
READER_TAG = ('native-page-1', pdfplumber.__version__)


class NativePage:
    """The plain data of one bound page, detached from the PDF stream.

    pdfplumber reads lazily from an open stream; a cached page object would keep that
    stream alive and could answer from a closed handle. The snapshot carries exactly the
    fields the layout reader consumes, in page coordinates (cropbox, rotation 0).
    """
    __slots__ = ('physical', 'rotation', 'cropbox', 'chars', 'lines', 'rects', 'curves', 'words')

    def __init__(self, physical, rotation, cropbox, chars, lines, rects, curves, words):
        self.physical, self.rotation, self.cropbox = physical, rotation, cropbox
        self.chars, self.lines, self.rects, self.curves = chars, lines, rects, curves
        self.words = words

    def extract_words(self):
        return list(self.words)


_FIELDS = ('text', 'x0', 'top', 'x1', 'bottom', 'fontname', 'upright', 'fill')


def _flat(obj):
    return {k: obj[k] for k in _FIELDS if k in obj}


def clear_native_cache():
    """Drop every parsed page (tests, or a changed reader tag)."""
    with _NATIVE_LOCK:
        NATIVE_PAGES.clear()
        _FLIGHTS.clear()


def _cached(key, compute):
    """One parse per key across threads; same flight discipline as `scan_geometry`."""
    with _NATIVE_LOCK:
        if key in NATIVE_PAGES:
            NATIVE_PAGES.move_to_end(key)
            return NATIVE_PAGES[key]
        flight = _FLIGHTS.setdefault(key, threading.Lock())
    try:
        with flight:
            with _NATIVE_LOCK:
                if key in NATIVE_PAGES:
                    NATIVE_PAGES.move_to_end(key)
                    return NATIVE_PAGES[key]
            page = compute()
            with _NATIVE_LOCK:
                NATIVE_PAGES[key] = page
                while len(NATIVE_PAGES) > NATIVE_LIMIT:
                    NATIVE_PAGES.popitem(last=False)
            return page
    finally:
        with _NATIVE_LOCK:
            if not flight.locked():
                _FLIGHTS.pop(key, None)


def _open_native(path, document_sha, physical):
    """Verify the file against the imported document, then read exactly one page."""
    with Path(path).open('rb') as stream:
        if hashlib.file_digest(stream, 'sha256').hexdigest() != document_sha:
            raise ValueError('Original-PDF stimmt nicht mit dem importierten Dokument überein.')
        stream.seek(0)
        # Not a `with pdfplumber.open(...)`: its close() walks pdf.pages (all pages).
        # The stream is owned by the `with Path(...)` above and closed there.
        book = pdfplumber.open(stream)
        try:
            bound = next(islice(MinerPage.create_pages(book.doc), physical - 1, physical))
        except StopIteration:
            raise ValueError('Seite nicht im Original.') from None
        # Same page construction as pdfplumber.PDF.pages[i], without building the
        # preceding pages of the book first.
        page = PlumberPage(book, bound, page_number=physical, initial_doctop=0)
        return NativePage(physical, page.rotation, tuple(page.cropbox),
                          tuple(_flat(o) for o in page.chars),
                          tuple(_flat(o) for o in page.lines),
                          tuple(_flat(o) for o in page.rects),
                          tuple(_flat(o) for o in page.curves),
                          tuple(_flat(o) for o in page.extract_words()))


def native_page(path, document_sha, physical):
    """The bound page of the bound document, parsed once per key and process.

    The key is content-addressed (document digest, physical page, reader tag), so a
    later request reuses evidence of the document its page.json claims even if the file
    on disk has been replaced in the meantime; a different digest never reuses it.
    """
    if (not isinstance(document_sha, str) or not re.fullmatch('[0-9a-f]{64}', document_sha)
            or type(physical) is not int or physical < 1):
        raise ValueError('Seite nicht im Original.')
    key = (document_sha, physical, READER_TAG)
    return _cached(key, lambda: _open_native(path, document_sha, physical))


_GREEK = dict(zip('αβγδεζηθικλμνξοπρστυφχψωϕ',
                  'alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu nu xi omicron pi rho sigma tau upsilon phi chi psi omega varphi'.split()))
_SYMBOL = {'¬':'neg', '→':'to', '⊃':'supset', '∧':'land', '∨':'lor', '⊥':'bot', '↔':'leftrightarrow',
           '·':'cdot', '⋮':'vdots', '∀':'forall', '∃':'exists', '∈':'in', '⊢':'vdash'}


def fraction(text):
    return bool(re.search(r'\\[dt]?frac\b', text or ''))


def risk(text):
    return fraction(text) and bool(re.search(
        r'\b(?:derivations?|deductions?|inference|hypothes[ei]s|ableitungen?|schlussregel[n]?)\b', text or '', re.I))


def _tex(text):
    out = []
    for c in text:
        if c in _GREEK or c in _SYMBOL:
            out.append('\\' + (_GREEK.get(c) or _SYMBOL[c]) + ' ')
        elif c.isascii() and (c.isalnum() or c in " [](),.+-='|"):
            out.append(c)
        elif '\U0001d49c' <= c <= '\U0001d4b5' or c in 'ℬℰℱℋℐℒℳℛ':
            for letter in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ':
                if c == _script(letter):
                    out.append(r'\mathcal{' + letter + '}'); break
            else:
                return None
        else:
            return None
    return re.sub(r'(\\[A-Za-z]+) (?=[^A-Za-z])', r'\1', ''.join(out)).strip()


def _script(c):
    return dict(B='ℬ', E='ℰ', F='ℱ', H='ℋ', I='ℐ', L='ℒ', M='ℳ', R='ℛ').get(c, chr(0x1d49c + ord(c)-65))


def simple_latex(rows, breaks, label):
    """Only serialize unambiguous single-column layouts. Do not turn a fraction into a rule."""
    if len(rows)<(2 if label and breaks else 3) or len(breaks)>1 or not all(rows):
        return None
    tex = [_tex(row) for row in rows]
    rule = _tex(label)
    if any(t is None for t in tex) or rule is None:
        return None
    def stack(items):
        return items[0] if len(items)==1 else r'\substack{' + r' \\ '.join(items) + '}'
    if not breaks:
        return stack(tex)
    n, = breaks
    if n!=len(tex)-1:
        return None
    return r'\infer{' + stack(tex[:n]) + '}{' + tex[n] + '}{' + rule + '}'


def _bbox(obj):
    x,y,r,b = (obj[k] for k in ('x0','top','x1','bottom'))
    return min(x,r),min(y,b),max(x,r),max(y,b)


def _glyph(obj):
    c = obj['text']
    font=obj.get('fontname','').rsplit('+',1)[-1]
    # OT1 Computer Modern Symbol maps the uppercase script alphabet to A–Z in some PDFs.
    return _script(c) if re.fullmatch(r'CMSY\d*',font) and re.fullmatch('[A-Z]',c) else c


def _verify(document, source, physical, image_sha, box):
    """The one binding check for layout evidence: page, render, document, pixel frame.

    Every reader of a region passes this first, so a second, weaker copy of the check
    elsewhere is a hole. What the `document` argument proves depends on the caller:
    `extract` passes the page's own document record, and `source_candidates.layout`
    passes this page's digest, so for that caller the document comparison is a
    restatement of its own identity — the binding it actually establishes is page,
    render and pixel frame (the PDF binding lives in `CandidatePage.bound` and in the
    digest of the opened stream).
    """
    p = source['page']
    render = p['render']
    sha = document['document_id']
    width, height = render['size_px']
    if (p['physical'] != physical or render['sha256'] != image_sha
            or source['document']['sha256'] != sha or not bbox_ok(box, width, height)
            or (box[2]-box[0])*(box[3]-box[1]) > MAX_REGION_SHARE*width*height):
        raise ValueError('Kleine, gültige Originalregion der aktuellen Seite erforderlich.')
    return p, render


def extract(document, source, physical, image_sha, box):
    """Extract only from the exact document/page and pixel frame; never adjust the crop."""
    p, render = _verify(document, source, physical, image_sha, box)
    sha = document['document_id']
    width, height = render['size_px']
    if p.get('route')!='native' or p.get('rotation') not in (0,360):
        raise ValueError('Keine nutzbare native Geometrie; Originalausschnitt zur manuellen Prüfung verwenden.')
    path=Path(document['pdf'])
    if not path.is_absolute() or path.suffix.lower()!='.pdf':
        raise ValueError('Original-PDF nicht verfügbar.')
    # One page, once per (document, page, reader) — never the whole book, and never
    # again for a second look at the same region in the same process.
    a = native_page(path, sha, physical)
    if a.rotation!=0 or any(abs(x-y)>0.001 for x,y in zip(a.cropbox,p['cropbox'])):
        raise ValueError('Originalkoordinaten nicht eindeutig.')
    # Coordinate contract is the same cropbox -> render mapping used in control.py.
    x,y,r,b=p['cropbox']; sx,sy=width/(r-x),height/(b-y)
    def project(obj):
        l,t,h,d=_bbox(obj)
        return ((l-x)*sx,(t-y)*sy,(h-x)*sx,(d-y)*sy)
    return _layout(a, project, box, physical, image_sha, sha)


def _layout(page, project, box, physical, image_sha, sha):
    l,t,r,b=box
    def boxed(objects):
        for obj in objects:
            x,y,h,d=project(obj)
            if h<=l or x>=r or d<t or y>b: continue
            if x<l-1 or y<t-1 or h>r+1 or d>b+1:
                raise ValueError('Region schneidet Zeichen oder Linien ab; Box mit etwas Rand neu markieren.')
            yield obj,(x,y,h,d)
    glyphs=[]
    for obj, coords in boxed(o for o in page.chars if o['text'].strip()):
        val=_glyph(obj)
        if not obj.get('upright',True) or not val.isprintable() or '(cid:' in val or '\ufffd' in val:
            raise ValueError('Nicht eindeutig extrahierbare Glyphen; Originalausschnitt prüfen.')
        glyphs.append(dict(text=val, xy=[round(v,2) for v in coords], size=round(coords[3]-coords[1],2)))
    if not 1<=len(glyphs)<=420:
        raise ValueError('Region muss eine überschaubare Formel mit nativen Zeichen enthalten.')
    fh=max(4,statistics.median(g['size'] for g in glyphs if g['size']>0))
    bars=[]
    shapes=list(page.lines)+list(page.rects)+[c for c in page.curves if c.get('fill')]
    rules=[obj for obj in shapes if (lambda p:p[2]-p[0]>=0.45*fh and p[3]-p[1]<=0.14*fh)(project(obj))]
    for _,(x,y,h,d) in boxed(rules):
        rule=[round(x,2),round((y+d)/2,2),round(h,2)]
        if rule not in bars:
            bars.append(rule)
    bars.sort(key=lambda k:(k[1],k[0]))
    rows=[]
    glyphs.sort(key=lambda g:((g['xy'][1]+g['xy'][3])/2,g['xy'][0]))
    for g in glyphs:
        mid=(g['xy'][1]+g['xy'][3])/2
        if not rows or mid-rows[-1][0] > 0.30*fh:
            rows.append((mid,[]))
        rows[-1][1].append(g)
    label=[]
    if len(bars)==1:
        _, by, bx=bars[0]
        label=[g for g in glyphs if g['xy'][0]>bx and abs((g['xy'][1]+g['xy'][3])/2-by)<0.45*fh]
    body=[(mid,sorted([g for g in row if g not in label], key=lambda g:g['xy'][0])) for mid,row in rows]
    body=[(mid,row) for mid,row in body if row]
    def row_text(row):
        out, end = '', None
        for g in sorted(row,key=lambda i:i['xy'][0]):
            if end is not None and g['xy'][0]-end>0.28*fh: out+=' '
            out+=g['text'];end=g['xy'][2]
        return out
    texts=[row_text(row) for _,row in body]
    pivots=[sum(mid<rule[1] for mid,_ in body) for rule in bars]
    # Distinct columns, overlapping baselines and superscripts need the geometric view.
    centers=[(row[0]['xy'][0]+row[-1]['xy'][2])/2 for _,row in body]
    separated=any(q['xy'][0]-g['xy'][2]>0.85*fh for _,row in body for g,q in zip(row,row[1:]))
    irregular=any(d-c<0.53*fh for (c,_),(d,_) in zip(body,body[1:]))
    printable=(not separated and not irregular and max(centers,default=0)-min(centers,default=0)<0.65*fh)
    tex=simple_latex(texts,pivots,row_text(label)) if printable else None
    return dict(schema='derivation-layout-1', verified=False, image_sha256=image_sha, document_sha256=sha,
                physical=physical, bbox=box, glyphs=glyphs, rows=texts, bars=bars, latex=tex)
