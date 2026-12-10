"""Read-only reconstruction and conservative ink geometry for OCR imports."""
from collections import OrderedDict
import csv
import hashlib
from io import BytesIO, StringIO
import logging
from pathlib import Path
import re
import subprocess
import threading

from PIL import Image
from sciencepdf.extraction.core.extract import LOCAL_POPPLER, resolve_tool

LOG = logging.getLogger(__name__)
# Content-addressed, small, process-wide: six parallel page calls must start Poppler
# once per cached key, and one page must run the import's OCR binary once per key.
RENDERS, WORDS = OrderedDict(), OrderedDict()
RENDER_LIMIT, WORD_LIMIT = 4, 8
_CACHE_LOCK = threading.Lock()
_FLIGHTS = {}


class _ForeignTool(Exception):
    """The binary that produced the import is not the binary available here."""


def clear_caches():
    """Drop every process-wide render and OCR result (tests, or a changed import)."""
    with _CACHE_LOCK:
        RENDERS.clear()
        WORDS.clear()
        _FLIGHTS.clear()


def _single_flight(key, compute, store, limit):
    """Compute once per key across threads; a small LRU keeps the memory bounded.

    The entry is pruned in ``finally``: a failed flight (Poppler missing, a hash
    mismatch, an unreadable stream) must not leave a lock behind that later requests
    would wait on forever.
    """
    with _CACHE_LOCK:
        if key in store:
            store.move_to_end(key)
            return store[key]
        flight = _FLIGHTS.setdefault(key, threading.Lock())
    try:
        with flight:
            with _CACHE_LOCK:
                if key in store:
                    store.move_to_end(key)
                    return store[key]
            value = compute()
            if value is not None:
                with _CACHE_LOCK:
                    store[key] = value
                    while len(store) > limit:
                        store.popitem(last=False)
            return value
    finally:
        with _CACHE_LOCK:
            if not flight.locked():
                _FLIGHTS.pop(key, None)
            if len(_FLIGHTS) > 256:
                for stale in [k for k, v in _FLIGHTS.items()
                              if not v.locked() and k not in store and k != key]:
                    del _FLIGHTS[stale]


def bound_render(original, physical, size, document_sha, image_hash, render, tool_hash):
    """Erzeugt die importierten PNG-Bytes mit der Binary, die den Import erzeugt hat.

    Poppler bekommt den Pfad des bereits geöffneten, hash-geprüften PDF-Stroms: die
    Binary kann keine Pipe lesen. Der Schutz gegen eine ausgetauschte Datei ist der
    Output-Hash — Bytes, die das importierte PNG nicht reproduzieren, werden
    verworfen; der Render wird nie in den Import zurückgeschrieben. Der Cache-Schlüssel
    trägt die Dokumentidentität: ein PNG gilt nur für das Dokument, dessen page.json es
    beansprucht, nicht für eine fremde Seite mit gleichem Bild-Hash. Reproduziert wird
    einmal je gecachtem Schlüssel (LRU-Kappe 4, Single-Flight je Schlüssel).
    Gibt ``(png, None)`` oder ``(None, Grund)`` zurück.
    """
    try:
        dpi = render.get('dpi')
        if (render.get('method') != 'poppler:pdftoppm:cropbox' or type(dpi) is not int
                or not 72 <= dpi <= 600 or size[0] <= 0 or size[1] <= 0
                or size[0] * size[1] > 16_000_000 or not tool_hash
                or not isinstance(document_sha, str)
                or not re.fullmatch('[0-9a-f]{64}', document_sha)):
            raise ValueError('render_unavailable')
        key = (document_sha, str(image_hash), str(tool_hash), int(physical))
    except (TypeError, ValueError, IndexError, KeyError, AttributeError):
        return None, 'render_unavailable'
    try:
        data = _single_flight(key, lambda: _reproduce(original, physical, dpi, image_hash, tool_hash),
                              RENDERS, RENDER_LIMIT)
    except _ForeignTool:
        return None, 'tool_hash_mismatch'
    except (OSError, RuntimeError, TypeError, ValueError, KeyError, subprocess.SubprocessError):
        return None, 'render_unavailable'
    return (data, None) if data else (None, 'render_unavailable')


def _reproduce(original, physical, dpi, image_hash, tool_hash):
    tool = Path(LOCAL_POPPLER) if LOCAL_POPPLER else resolve_tool('pdftoppm')
    with tool.open('rb') as stream:
        if hashlib.file_digest(stream, 'sha256').hexdigest() != tool_hash:
            raise _ForeignTool('andere Poppler-Version')
    with original() as stream:
        call = subprocess.run([str(tool), '-f', str(physical), '-l', str(physical), '-r', str(dpi),
                               '-cropbox', '-singlefile', '-png', str(stream.name)],
                              capture_output=True, check=True, timeout=15)
    if hashlib.sha256(call.stdout).hexdigest() != image_hash:
        raise ValueError('render_unavailable')
    return call.stdout


def gray_image(data, size):
    """The checked render as a grayscale page image.

    Returns ``(image, None)`` or ``(None, 'render_unavailable')``: a render whose
    bytes do not open or do not have the imported size is a named failure, not a None
    that a caller can mistake for "nothing to see here".
    """
    if not data:
        return None, 'render_unavailable'
    try:
        with Image.open(BytesIO(data)) as im:
            if im.size == tuple(size):
                return im.convert('L'), None
    except (OSError, ValueError):
        return None, 'render_unavailable'
    return None, 'render_unavailable'


def ocr_word_lines(image, tool_hash, lang, dpi):
    """Word boxes of one checked render, with the binary that produced the import.

    The image bytes go through stdin: no temporary file, no second rendering path.
    The result depends only on the checked bytes and the checked binary, so one page
    costs the OCR run once per cached key (LRU cap 8, single-flight per key), not once
    per process and not once per request. Returns ``(lines, None)`` or ``(None, reason)``;
    an empty TSV is a failed reading, not evidence.
    """
    if (not image or type(dpi) is not int or not 72 <= dpi <= 600
            or not isinstance(lang, str) or not lang.strip()
            or not isinstance(tool_hash, str) or not re.fullmatch('[0-9a-f]{64}', tool_hash)):
        return None, 'ocr_failed'
    data = bytes(image)
    key = (hashlib.sha256(data).hexdigest(), tool_hash, lang, dpi)
    try:
        lines = _single_flight(key, lambda: _ocr_tsv(data, tool_hash, lang, dpi), WORDS, WORD_LIMIT)
    except _ForeignTool:
        return None, 'tool_hash_mismatch'
    except (OSError, RuntimeError, TypeError, ValueError, KeyError, subprocess.SubprocessError,
            csv.Error, UnicodeError):
        return None, 'ocr_failed'
    return (lines, None) if lines else (None, 'ocr_failed')


def _ocr_tsv(image, tool_hash, lang, dpi):
    tool = resolve_tool('tesseract')
    with tool.open('rb') as stream:
        if hashlib.file_digest(stream, 'sha256').hexdigest() != tool_hash:
            raise _ForeignTool('andere Tesseract-Version')
    call = subprocess.run([str(tool), 'stdin', 'stdout', '--dpi', str(dpi), '-l', lang, 'tsv'],
                          input=image, capture_output=True, check=True, timeout=60)
    lines = {}
    for row in csv.DictReader(StringIO(call.stdout.decode('utf-8-sig')), delimiter='\t',
                              quoting=csv.QUOTE_NONE):
        if row.get('level') != '5' or not (row.get('text') or '').strip():
            continue
        key = tuple(row[k] for k in ('block_num', 'par_num', 'line_num'))
        x, y, w, h = (int(row[k]) for k in ('left', 'top', 'width', 'height'))
        lines.setdefault(key, []).append((row['text'], (x, y, x+w, y+h)))
    return tuple(tuple(line) for line in lines.values())


def scan_square(image, line):
    """Require a detached, hollow near-square with horizontal and vertical ink.

    This is the ink test behind ``CandidatePage.scan_marks``, the only place where a
    raster mark becomes geometry. Measured on the checked corpus (95 pages, 4500
    offered candidates): it fires 3 times, all on Fletcher p000042 — the three QED
    marks. Every other branch of the rule is exercised by synthetic fixtures only (N-4).
    """
    _, t, r, b = line
    height = b-t
    x, y = max(0, r-height), max(0, t-height//5)
    crop = image.crop((x, y, min(image.width, r+height//5), min(image.height, b+height//5)))
    box = crop.point(lambda v: 255 if v < 155 else 0).getbbox()
    if not box:
        return None
    a, c, d, e = box
    w, h = d-a, e-c
    if not (a >= 3 and c >= 2 and d <= crop.width-2 and e <= crop.height-2
            and 6 <= w <= height and .8*w <= h <= 1.2*w and abs(d+x-r) <= height/4):
        return None
    mark = crop.crop(box)
    pixels = mark.load()
    top, bottom = (sum(pixels[i,j] < 155 for i in range(w)) for j in (0,h-1))
    left, right = (sum(min(pixels[i,j] for i in side) < 230 for j in range(1,h-1))
                   for side in ((0,1), (w-2,w-1)))
    fill = sum(pixels[i,j] < 155 for i in range(2,w-2) for j in range(2,h-2))
    if min(top,bottom) < .7*w or min(left,right) < .7*(h-2) or fill > .15*(w-4)*(h-4):
        return None
    return (x+a, y+c, x+d, y+e)
