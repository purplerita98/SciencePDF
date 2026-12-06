"""Advisory source correspondence. Ordered segments are evidence; the hull is for navigation.

Nothing here supplies an approval region, changes the graph, or verifies a transcription.
"""
from collections import Counter, OrderedDict, defaultdict
from contextlib import contextmanager
from dataclasses import dataclass
import difflib
from functools import cached_property
import hashlib
import logging
from pathlib import Path
import re
import threading
import unicodedata

from .regions import enclosing_box
from . import derivation
from .scan_geometry import bound_render, gray_image, ocr_word_lines, scan_square

LOG = logging.getLogger(__name__)
MARGIN_ROLES = {'running_header', 'running_footer', 'page_number'}
TEXT_KINDS = {'heading', 'paragraph', 'display_math', 'list_item', 'caption'}
END_MARKS = {'□', '■', '∎'}
OCR_MARK = re.compile(r'\s+[oO0]{1,2}\s*$')
# A paragraph's first line may be set in; every following line must share one body edge.
PARAGRAPH_INDENT = 3.0
# A run of several lines has to explain most of the draft before it is offered at all.
MULTI_FLOOR = .60
# Shortest draft text that may be matched as a part of a longer line.
PART_MIN = 6
# One band for running headers and page numbers: the outer 18 % of the page height.
# The far edge stays a literal: 1 - .18 lands one ULP above .82 and would move a line
# whose centre sits exactly on the border out of the band (measured on one corpus page).
MARGIN_SHARE, MARGIN_FAR = .18, .82
# Segments that are evidence only where they reproduce the draft character for character.
EXACT_METHODS = ('pdfplumber:word-cluster', 'tesseract:tsv-word')
# How a candidate was produced, in the order the review offers them. Only
# `text_exact`, `text_similarity` and `local_context` carry a computed similarity;
# `native_layout` and `isolated_scan_mark` are geometries, they have no percentage.
RANKS = {'native_layout': 0, 'text_exact': 1, 'text_similarity': 2,
         'local_context': 3, 'isolated_scan_mark': 4}
# Scored windows are pure (window text, draft text); one page reload may reuse them.
MATCHES, MATCH_LIMIT = OrderedDict(), 256
_CACHE_LOCK = threading.Lock()


def normalized(text):
    text = unicodedata.normalize('NFC', text).casefold()
    for pattern, char in ((r'\\(?:wedge|land)\b', '∧'), (r'\\(?:vee|lor)\b', '∨'),
                          (r'\\neg\b', '¬'), (r'\\times\b', '×')):
        text = re.sub(pattern, char, text)
    return ''.join(c for c in text if c.isalnum() or c in '×∧∨¬+−—-=<>≤≥')


def hull(boxes):
    return [min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes)]


def near(box, anchor):
    slack = max(8, 0.35 * (anchor[3] - anchor[1]))
    return (box[3] >= anchor[1] - slack and box[1] <= anchor[3] + slack
            and min(box[2], anchor[2]) > max(box[0], anchor[0]))


def in_margin(box, height):
    center = (box[1] + box[3]) / (2 * height)
    return center <= MARGIN_SHARE or center >= MARGIN_FAR


def continues(a, b, first=False):
    """Close, overlapping lines in one column; only the run's first line may be set in."""
    h = min(a[3] - a[1], b[3] - b[1])
    overlap = min(a[2], b[2]) - max(a[0], b[0])
    if not (b[1] > a[1] and -.15 * h <= b[1] - a[3] <= .5 * h
            and overlap >= .55 * min(a[2] - a[0], b[2] - b[0])):
        return False
    if abs(b[0] - a[0]) <= .9 * h:
        return True
    # A paragraph indent shifts only the first line, toward the body edge. Every later
    # line is measured against that edge, so a column can never be skipped mid-run.
    return first and 0 < a[0] - b[0] <= PARAGRAPH_INDENT * h


def clear_caches():
    """Drop the scored-window cache and the parsed pages (tests, or a changed inventory)."""
    with _CACHE_LOCK:
        MATCHES.clear()
    derivation.clear_native_cache()


def ordered(rows):
    """Basis rank first, then the computed similarity: a missing score is not a low one."""
    return sorted(rows, key=lambda r: (RANKS.get(r.get('basis'), len(RANKS)),
                                       -(r['score'] if r.get('score') is not None else 0.0),
                                       len(r['ids']), r['bbox'][1], r['bbox'][0], r['ids']))


def best_extents(result):
    """One explanation per nested extent: the higher score wins, a tie keeps the tighter run.

    An extent whose similarity was never computed has no number to compare: it never
    displaces a scored run, and only a strictly greater computed score may widen it.
    """
    def score(row):
        return row['score'] if isinstance(row.get('score'), (int, float)) else None

    def better(other, own):
        left, right = set(other['ids']), set(own['ids'])
        if left == right:
            return False
        theirs, ours = score(other), score(own)
        if left < right:
            # A tighter extent explains it at least as well; unknown scores do not argue.
            return theirs is None or ours is None or theirs >= ours
        return left > right and theirs is not None and ours is not None and theirs > ours
    return [row for row in result if not any(o is not row and better(o, row) for o in result)]


@dataclass(frozen=True)
class Segment:
    ids: tuple
    box: tuple
    text: str
    method: str
    # Who produced this segment, for everything a second reader had to say.
    provenance: tuple = ()


def _digest(stream):
    return hashlib.file_digest(stream, 'sha256').hexdigest()


class CandidatePage:
    def __init__(self, view, control, source):
        self.view, self.control, self.source = view, control, source or {}
        # Why a second reader could not deliver evidence; reported, never swallowed.
        self.evidence_reason = None
        self.texts = {}
        self.counters = {}
        self.page = self.source.get('page', {})
        self.ref = control.get('page_ref') or {}
        self.sha = view.get('image_sha256')
        self.size = view.get('size_px')
        self.anchors = {g['id']: (g.get('source') or {}).get('bbox') for g in view.get('groups', [])}
        current = {n['id']: n['text'] for n in view.get('nodes', [])}
        self.nodes = {n['id']: dict(n, text=current.get(n['id'], n.get('text', '')))
                      for n in control.get('nodes', [])}
        self.lines = []
        self.plain = []
        render = self.page.get('render', {})
        expected = self.expected_ref
        self.bound = (view.get('reviewable') is True and control.get('render_bound') is True
                      and bool(self.size) and self.size == render.get('size_px') and self.sha == render.get('sha256')
                      and all(isinstance(expected[k], str) and re.fullmatch('[0-9a-f]{64}', expected[k])
                              for k in ('bundle_id', 'document_sha256', 'render_sha256'))
                      and type(expected['physical']) is int and expected['physical'] > 0
                      and view.get('page') == f"p{expected['physical']:06}"
                      and all(self.ref.get(k) == v for k, v in expected.items()))
        if not self.bound:
            return
        geometry = control.get('geometry', [])
        sources = self.source.get('blocks', [])
        unique_geom = Counter(row.get('block_id') for row in geometry)
        unique_source = Counter(row.get('id') for row in sources)
        blocks = {b['id']: b for b in sources if b.get('id') and unique_geom[b['id']] == unique_source[b['id']] == 1}
        for row in geometry:
            bid = row.get('block_id')
            b = blocks.get(bid)
            ref = row.get('page_ref', {})
            if (not b or b.get('kind') != 'text' or row.get('kind') != 'text'
                    or not isinstance(b.get('text'), str) or not b['text'].strip()
                    or 'glyph_mapping' in b.get('warnings', []) or row.get('coordinate_space') != 'render_px'
                    or ref.get('render_sha256') != self.sha or any(ref.get(k) != v for k, v in self.ref.items())):
                continue
            try:
                box = enclosing_box(row['bbox'], *self.size)
            except (KeyError, TypeError, ValueError):
                continue
            self.lines.append(Segment((bid,), tuple(box), b['text'], b.get('method') or 'imported_text_block'))
        self.lines.sort(key=lambda s: (s.box[1], s.box[0], s.ids))
        self.plain = [normalized(line.text) for line in self.lines]

    @property
    def expected_ref(self):
        return dict(physical=self.page.get('physical'), document_sha256=self.source.get('document', {}).get('sha256'),
                    bundle_id=self.source.get('bundle_id'), render_sha256=self.sha)


    @contextmanager
    def original(self):
        """Open the exact local document; extract from the same checked file handle."""
        path = Path(self.source.get('document', {}).get('path') or '')
        if not self.bound or not path.is_absolute() or path.suffix.lower() != '.pdf' or str(path).startswith(('\\\\', '//')):
            raise ValueError('Original nicht eindeutig gebunden')
        if not path.is_file():
            raise ValueError('Original nicht verfügbar')
        with path.open('rb') as stream:
            if _digest(stream) != self.ref['document_sha256']:
                raise ValueError('Original nicht eindeutig gebunden')
            stream.seek(0)
            yield stream

    @contextmanager
    def native(self):
        """The bound page of the bound document, parsed once per document page and process.

        The path, the file and the cropbox contract are checked on every request; the
        parse itself is content-addressed (document digest, physical page, reader tag)
        and shared process-wide, so a warm review request does not open the PDF at all.
        A changed file cannot smuggle in foreign geometry: the entry is keyed by the
        digest it was verified against, and a new digest is always parsed anew. Only
        the bound page is built — ``PDF.pages`` would walk and build every page, and
        ``PDF.close()`` would walk it again.
        """
        physical = self.ref['physical']
        path = Path(self.source.get('document', {}).get('path') or '')
        if (not self.bound or not path.is_absolute() or path.suffix.lower() != '.pdf'
                or str(path).startswith(('\\\\', '//'))):
            raise ValueError('Original nicht eindeutig gebunden')
        if not path.is_file():
            raise ValueError('Original nicht verfügbar')
        page = derivation.native_page(path, self.ref['document_sha256'], physical)
        x, y, r, b = self.page['cropbox']
        if (page.rotation != 0 or self.page.get('rotation') not in (0, 360) or r <= x or b <= y
                or any(abs(a-c) > .001 for a, c in zip(page.cropbox, (x, y, r, b)))):
            raise ValueError('Originalkoordinaten nicht eindeutig')
        sx, sy = self.size[0]/(r-x), self.size[1]/(b-y)

        def project(o):
            return tuple((val - base) * scale for val, base, scale in
                         zip((o['x0'], o['top'], o['x1'], o['bottom']), (x,y,x,y), (sx,sy,sx,sy)))

        yield page, project

    @cached_property
    def native_findings(self):
        """Header splits and layout candidates from one read of the bound page.

        Both consumers need the same parsed page, and that page is parsed once per
        (document, page, reader) for the whole process — see `native`.
        """
        headers, layouts = {}, {}
        if not self.lines or not self.bound or self.page.get('route') != 'native':
            return headers, layouts
        margins = [s for s in self.lines if s.method == 'pdfplumber:text-line'
                   and in_margin(s.box, self.size[1])]
        anchored = [n for n in self.reading_nodes if self.anchors.get(n['id'])
                    and (self.fraction_rows(n) or r'\infer{' in n['text'])]
        risky = bool(anchored) and derivation.risk('\n'.join(n['text'] for n in self.reading_nodes))
        if not margins and not risky:
            return headers, layouts
        try:
            with self.native() as (page, project):
                if margins:
                    headers = self.header_runs(page, project, margins)
                if risky:
                    layouts = self.layout_runs(page, project, anchored)
        except (OSError, ValueError, TypeError, KeyError, IndexError,
                derivation.pdfplumber.utils.exceptions.PdfminerException) as error:
            # An OSError's message names the absolute PDF path: the log carries the type.
            LOG.warning('Native Geometrie nicht lesbar: Seite %s (physikalisch %s): %s',
                        self.view.get('page'), self.ref.get('physical'), type(error).__name__)
            self._unavailable('native_unreadable')
            return {}, {}
        return headers, layouts

    @cached_property
    def header_parts(self):
        """A margin line split where the gap between words is wider than the line."""
        return self.native_findings[0]

    def header_runs(self, page, project, margins):
        found = {}
        words = [(word['text'], project(word)) for word in page.extract_words()]
        for line in margins:
            l, t, r, b = line.box
            selected = sorted(((word, box) for word, box in words
                               if l <= box[0] < box[2] <= r and t <= box[1] < box[3] <= b),
                              key=lambda pair: pair[1][0])
            if not selected or ''.join(w for w in line.text.split()) != ''.join(w for w, _ in selected):
                continue
            groups = [[]]
            for word, box in selected:
                if groups[-1] and box[0] - groups[-1][-1][1][2] > 1.5 * (b-t):
                    groups.append([])
                groups[-1].append((word, box))
            if len(groups) > 1:
                found[line.ids] = [Segment(line.ids, tuple(enclosing_box(hull([b for _, b in group]), *self.size)),
                                           ' '.join(w for w, _ in group), 'pdfplumber:word-cluster')
                                   for group in groups]
        return found

    def payload(self, segments, score, basis):
        """One offered candidate: ordered segments, their hull, their basis and its rank.

        `score` is the computed similarity or None — a geometry has no percentage.
        """
        ids = list(dict.fromkeys(bid for part in segments for bid in part.ids))
        boxes = [list(part.box) for part in segments]
        return dict(ids=ids, bbox=hull(boxes), source_text='\n'.join(part.text for part in segments),
                    score=None if score is None else round(score, 3), rank=RANKS[basis],
                    confirmed=False, basis=basis,
                    segments=[dict(ids=list(part.ids), bbox=box, text=part.text, method=part.method,
                                   **dict(part.provenance),
                                   image_sha256=self.sha, physical=self.ref.get('physical'),
                                   document_sha256=self.ref.get('document_sha256'))
                              for part, box in zip(segments, boxes)])

    def text_of(self, segment):
        """The normalized text of any segment, computed once per page."""
        if segment not in self.texts:
            self.texts[segment] = normalized(segment.text)
        return self.texts[segment]

    def _unavailable(self, reason):
        """Record and log why a second reader delivered nothing; never return silently.

        The first reason wins: a render that already failed is the root cause, and a
        later reader failing on the missing bytes must not overwrite it.
        """
        if self.evidence_reason is None:
            self.evidence_reason = reason
        LOG.warning('Quellenevidenz fehlt: Seite %s (physikalisch %s): %s',
                    self.view.get('page'), self.ref.get('physical'), reason)
        return reason

    @cached_property
    def fingerprint(self):
        """What a scored window depends on: page identity, line inventory, reader config.

        The line boxes are part of it although the text would often be enough: windows
        and margin admissibility are geometry, and the same text at another height is a
        different page.
        """
        config = self.source.get('config') or {}
        parts = (self.sha, tuple((s.ids, s.text, s.box) for s in self.lines),
                 config.get('tesseract_sha256'), config.get('lang'), config.get('dpi'))
        return hashlib.sha256(repr(parts).encode('utf8')).hexdigest()

    def admissible(self, node, box):
        if node.get('role') in MARGIN_ROLES and not in_margin(box, self.size[1]):
            return False
        anchor = self.anchors.get(node['id'])
        return not anchor or near(box, anchor)

    @cached_property
    def windows(self):
        """Every contiguous run of up to seven lines, with its hull and normalized text.

        Built once per page for all draft units. The text of a run is the plain
        concatenation of its normalized lines, which is exactly what ``normalized``
        of the joined block returns: it drops line breaks. Two concurrent first
        readers may build it twice and always get the same value.
        """
        runs, limit = [], 7
        for i, line in enumerate(self.lines):
            parts = [line]
            text = self.plain[i]
            runs.append((tuple(parts), hull([line.box]), text))
            for step, following in enumerate(self.lines[i+1:i+limit], 1):
                if not continues(parts[-1].box, following.box, first=len(parts) == 1):
                    break
                parts.append(following)
                text += self.plain[i + step]
                runs.append((tuple(parts), hull([p.box for p in parts]), text))
        return runs

    def _reach(self, want, got, floor, want_count=None):
        """Could this pair still reach `floor`? Two bounds, both cheap and both proofs.

        The length bound is O(1); the character-count bound is the same value difflib's
        `quick_ratio` computes, taken from cached counters instead of a fresh dict per
        window. Neither bound is ever above the true ratio, so nothing is lost.
        """
        left, right = len(want), len(got)
        if not left or not right or 2 * min(left, right) / (left + right) < floor:
            return False
        counts = want_count if want_count is not None else Counter(want)
        got_count = self.counters.get(got)
        if got_count is None:
            got_count = self.counters[got] = Counter(got)
        shared = sum(min(n, got_count[c]) for c, n in counts.items())
        return 2 * shared / (left + right) >= floor

    def _similarity(self, want, got, floor, want_count=None):
        """The similarity, but only for pairs whose cheap bounds can still reach `floor`."""
        if not self._reach(want, got, floor, want_count):
            return None
        score = difflib.SequenceMatcher(None, want, got, autojunk=False).ratio()
        return score if score >= floor else None

    def matches(self, node, want):
        """The admissible windows that explain the draft, scored once per page and text.

        The key carries everything `_score` reads besides the inventory: the node's kind
        (a display formula takes no multi-line window) and its role and anchor (both
        decide admissibility). A unit that has just been classified or given a region is
        a different question and must not be answered from the unclassified entry.
        """
        anchor = self.anchors.get(node['id'])
        key = (self.fingerprint, node['id'], want, node['kind'], node.get('role'),
               tuple(anchor) if anchor else None)
        with _CACHE_LOCK:
            found = MATCHES.get(key)
            if found is not None:
                MATCHES.move_to_end(key)
        if found is not None:
            return found
        rows = self._score(node, want)
        if self.evidence_reason is None:
            # A reading that failed is not persisted: the next request may still be served.
            with _CACHE_LOCK:
                MATCHES[key] = rows
                while len(MATCHES) > MATCH_LIMIT:
                    MATCHES.popitem(last=False)
        return rows

    def _score(self, node, want):
        """Geometry first, similarity second: no ratio for a window that cannot be offered."""
        part = None if want in self.plain else self.part_line(want)
        run = self.word_part(self.lines[part], want) if part is not None else None
        want_count = Counter(want)
        rows = []
        for parts, box, got in self.windows:
            if len(parts) > 1:
                if (node['kind'] == 'display_math' or any(p.ids in self.header_parts for p in parts)
                        or not self.admissible(node, box)):
                    continue
                hit = self._similarity(want, got, MULTI_FLOOR, want_count)
                if hit is not None:
                    rows.append((parts, hit))
                continue
            if run is not None and parts[0] is self.lines[part]:
                # The run reproduces the imported line exactly, no ratio needed.
                if self.admissible(node, run.box):
                    rows.append(((run,), 1.0))
                continue
            for piece in self.header_parts.get(parts[0].ids) or parts:
                if not self.admissible(node, piece.box):
                    continue
                text = self.text_of(piece)
                # A word-cluster is evidence only where it reproduces the draft.
                hit = (1.0 if text == want else None) if piece.method in EXACT_METHODS \
                    else self._similarity(want, text, .35, want_count)
                if hit is not None:
                    rows.append(((piece,), hit))
        return tuple(rows)

    @cached_property
    def reading_nodes(self):
        return sorted((n for n in self.nodes.values() if n['kind'] in TEXT_KINDS and n.get('line_range')),
                      key=lambda n: n['line_range'])

    def task_context(self, ident):
        """An interior letter in a task, bracketed in draft and observed on the page."""
        node = self.nodes.get(ident, {})
        if not self.bound or node.get('role') != 'subtask' or node.get('role_parent'):
            return None
        ordered = self.reading_nodes
        if node not in ordered or not 0 < (i := ordered.index(node)) < len(ordered)-1:
            return None
        left, right = ordered[i-1], ordered[i+1]
        parent = left.get('role_parent')
        task = self.nodes.get(parent, {})
        if (not parent or right.get('role_parent') != parent or task.get('role') not in {'task', 'exercise'}
                or any(n.get('role') != 'subtask' for n in (left, right))):
            return None
        letters = [re.match(r'^\s*([a-z])\)', n['text']) for n in (left, node, right)]
        if not all(letters) or [ord(m[1])-ord(letters[0][1]) for m in letters] != [0, 1, 2]:
            return None
        stem = [line for line in self.lines if normalized(line.text) == normalized(task['text'])]
        if len(stem) != 1 or task not in ordered[:i-1]:
            return None
        next_task = next((n for n in ordered[i+2:] if n.get('role') in {'task', 'exercise'}), None)
        end = [line for line in self.lines if next_task and normalized(line.text) == normalized(next_task['text'])]
        if len(end) != 1 or end[0].box[1] <= stem[0].box[3]:
            return None
        marker = re.compile(r'(?<!\w)' + letters[1][1] + r'\s*\)')
        observed = [line for line in self.lines if stem[0].box[3] <= line.box[1] < end[0].box[1]
                    and marker.search(line.text)]
        if len(observed) == 1:
            return dict(parent=parent, confirmed=False, basis='bracketed_subtask',
                        block_ids=[p.ids[0] for p in (stem[0], observed[0], end[0])], image_sha256=self.sha)
        return None

    @staticmethod
    def fraction_rows(node):
        match = re.fullmatch(r'\s*\$+\s*\\[dt]?frac\s*\{([^{}]+)\}\s*\{([^{}]+)\}\s*\$+\s*', node['text'])
        return tuple(re.sub(r'\s+', '', s) for s in match.groups()) if match else ()

    @cached_property
    def math_layouts(self):
        """Start from a human-localized region, not flattened text windows."""
        return self.native_findings[1]

    def layout_runs(self, page, project, anchored):
        found = {}
        for n in anchored:
            center = self.anchors[n['id']]
            try:
                evidence = self.layout(page, project, center)
                boxes = [g['xy'] for g in evidence['glyphs']]
                boxes.extend([x, y, r, y] for x, y, r in evidence['bars'])
                l, t, r, b = hull(boxes)
                box = enclosing_box([l-2, t-2, r+2, b+2], *self.size)
                evidence = self.layout(page, project, box)
            except ValueError:
                continue
            rows = tuple(derivation._tex(row) for row in evidence.get('rows', ()))
            pairs = self.fraction_rows(n)
            if len(evidence['bars']) != 1 or len(rows) < 3 or any(s is None for s in rows):
                continue
            rows = tuple(re.sub(r'\s+', '', s) for s in rows)
            latex = re.sub(r'\s+', '', evidence['latex'] or '')
            full_match = bool(latex) and latex == re.sub(r'[\s$]+', '', n['text'])
            if not full_match and (not pairs or rows[0] != pairs[0] or pairs[1] not in rows[1:]):
                continue
            # Layout independently carries the vector rule and the tested crop.
            parts = [s for s in self.lines if (box[0] <= s.box[0] < s.box[2] <= box[2]
                     and box[1] <= s.box[1] < s.box[3] <= box[3])]
            if not parts:
                continue
            candidate = self.payload(parts, None, 'native_layout')
            candidate.update(bbox=box, layout=evidence, context={'anchor_node': n['id']})
            found.setdefault(n['id'], []).append(candidate)
            i = self.reading_nodes.index(n)
            right = self.reading_nodes[i+1:i+2]
            if (right and not self.anchors.get(right[0]['id'])
                    and self.fraction_rows(right[0]) == rows[-2:] and (full_match or rows[-2] == pairs[1])):
                found.setdefault(right[0]['id'], []).append(candidate)
        return {ident: cs for ident, cs in found.items() if len(cs) == 1}

    def layout(self, page, project, box):
        """The pixel-frame check of the bound region, then the geometric read.

        The document binding is already established before this call: `bound` compares
        the control page_ref with page.json, and `native()` only serves a page parsed
        against that document digest. The `document_id` handed to `derivation._verify`
        here is this page's own digest, so the document comparison restates what is
        already true — this call re-checks page, render and pixel frame, it is not a
        second, independent proof that the open PDF is the right file.
        """
        derivation._verify({'document_id': self.ref.get('document_sha256')}, self.source,
                           self.ref.get('physical'), self.sha, box)
        return derivation._layout(page, project, box, self.ref['physical'], self.sha,
                                  self.ref['document_sha256'])

    @staticmethod
    def prose(text):
        return tuple(re.findall(r'[^\W\d_]+', re.sub(r'\$[^$]*\$', ' ', text).casefold()))

    @cached_property
    def prose_index(self):
        index = defaultdict(set)
        for i, line in enumerate(self.lines):
            words = self.prose(line.text)
            for j in range(len(words)-3):
                phrase = words[j:j+4]
                if sum(map(len, phrase)) >= 16:
                    index[phrase].add(i)
        return index

    def prose_edge(self, node, last):
        if node['kind'] not in {'paragraph', 'heading', 'list_item', 'caption'}:
            return None
        words = self.prose(node['text'])
        phrases = [self.prose_index.get(words[j:j+4], set()) for j in range(len(words)-3)]
        locations = [next(iter(p)) for p in phrases if len(p) == 1]
        if not locations or locations != sorted(locations):
            return None
        if len(set(locations)) == 1 and sum(p == {locations[0]} for p in phrases) < 2:
            return None  # one phrase alone is not an instance anchor
        return self.lines[locations[-1 if last else 0]]

    def local_formula(self, node, candidates):
        if (not self.bound or self.page.get('route') != 'ocr' or node['kind'] != 'display_math'
                or len(candidates) < 2 or node not in self.reading_nodes):
            return candidates
        # Only adjacent prose may establish locality. Neither the repeated text nor
        # the ordinal of the unit is an instance identifier.
        i = self.reading_nodes.index(node)
        before = self.prose_edge(self.reading_nodes[i-1], True) if i else None
        after = self.prose_edge(self.reading_nodes[i+1], False) if i+1 < len(self.reading_nodes) else None
        if not (before or after):
            return candidates

        def local(box, edge, preceding):
            a = edge.box
            gap = box[1]-a[3] if preceding else a[1]-box[3]
            overlap = min(a[2], box[2])-max(a[0], box[0])
            return 0 <= gap <= 3 * (a[3]-a[1]) and overlap >= .4 * min(a[2]-a[0], box[2]-box[0])

        found = [c for c in candidates if isinstance(c.get('score'), (int, float)) and c['score'] >= .50
                 and (not before or local(c['bbox'], before, True))
                 and (not after or local(c['bbox'], after, False))]
        if len(found) == 1:
            return [dict(found[0], basis='local_context', rank=RANKS['local_context'], context={
                side: list(edge.ids) for side, edge in (('before', before), ('after', after)) if edge})]
        return candidates

    @cached_property
    def render_evidence(self):
        """This page's checked render, or the reason it could not be reproduced."""
        if not self.bound or self.page.get('route') != 'ocr':
            return None, None
        return bound_render(self.original, self.ref['physical'], self.size,
                            self.ref['document_sha256'], self.sha,
                            self.page.get('render') or {},
                            (self.source.get('config') or {}).get('poppler_sha256'))

    @property
    def rendered(self):
        """One checked render per page; ink work and word boxes share it."""
        data, reason = self.render_evidence
        if reason:
            self._unavailable(reason)
        return data

    @cached_property
    def scan_image(self):
        """The render as a grayscale image, or None with a named reason."""
        image, reason = gray_image(self.rendered, self.size)
        if reason:
            self._unavailable(reason)
        return image

    @cached_property
    def scan_marks(self):
        if not self.bound or self.page.get('route') != 'ocr':
            return {}
        observed = {}
        for i, mark in enumerate(self.reading_nodes[1:], 1):
            if mark['text'].strip() != '□':
                continue
            before = self.reading_nodes[i-1]
            if (before['text'].strip() in END_MARKS or not before.get('parent_id')
                    or before['parent_id'] != mark.get('parent_id')):
                continue
            edge = self.prose_edge(before, True)
            if before['kind'] == 'display_math':
                rows = self.candidates(before['id'])
                if (len(rows) == 1 and len(rows[0]['ids']) == 1
                        and isinstance(rows[0].get('score'), (int, float)) and rows[0]['score'] >= .65):
                    edge = next((line for line in self.lines if list(line.ids) == rows[0]['ids']), None)
            if (not edge or edge.method != 'tesseract:tsv-line' or not OCR_MARK.search(edge.text)
                    or edge.box[2] < .65*self.size[0] or self.scan_image is None):
                continue
            box = scan_square(self.scan_image, edge.box)
            if box and self.admissible(mark, box):
                part = Segment(edge.ids, box, '', 'render:isolated-dark-ink', (('raster', True),))
                candidate = self.payload([part], None, 'isolated_scan_mark')
                candidate['context'] = dict(before=before['id'], ocr_suffix=OCR_MARK.search(edge.text)[0].strip())
                observed[mark['id']] = candidate
        counts = Counter(tuple(c['bbox']) for c in observed.values())
        return {k: [c] for k, c in observed.items() if counts[tuple(c['bbox'])] == 1}

    @cached_property
    def ocr_lines(self):
        """Word boxes per OCR line: only from the checked render and the import's own binary.

        A render at another resolution than the import's is not the imported image: its
        boxes would not lie on the imported lines, so the reading is refused with a
        reason instead of quietly returning no words.
        """
        config = self.source.get('config') or {}
        render = self.page.get('render') or {}
        if not self.bound or self.page.get('route') != 'ocr':
            return {}
        if render.get('dpi') != config.get('dpi'):
            self._unavailable('ocr_failed')
            return {}
        words, reason = ocr_word_lines(self.rendered, config.get('tesseract_sha256'),
                                       config.get('lang'), config.get('dpi'))
        if reason:
            self._unavailable(reason)
        found = {}
        for line in words or ():
            text = ' '.join(word for word, _ in line)
            found.setdefault(text, []).append((tuple(hull([box for _, box in line])), line))
        return {text: only[0] for text, only in found.items() if len(only) == 1}

    def part_line(self, want):
        """The one line that carries the draft text only as a part of itself, if it is unique."""
        if not self.bound or self.page.get('route') != 'ocr' or len(want) < PART_MIN:
            return None
        found = [i for i, text in enumerate(self.plain) if want in text and want != text]
        return found[0] if len(found) == 1 else None

    def word_part(self, line, want):
        """A word run inside one OCR line; the run must reproduce the imported line exactly."""
        entry = self.ocr_lines.get(line.text)
        if not entry or entry[0] != tuple(line.box) or len(entry[1]) < 2:
            return None
        words = entry[1]
        hits = [(i, j) for i in range(len(words)) for j in range(i+1, len(words)+1)
                if normalized(' '.join(word for word, _ in words[i:j])) == want]
        if len(hits) != 1 or hits[0] == (0, len(words)):
            return None
        i, j = hits[0]
        box = enclosing_box(hull([b for _, b in words[i:j]]), *self.size)
        config = self.source.get('config') or {}
        # A segment of a second reader names the binary, the language and the render
        # resolution the import used; it is text, not raster evidence.
        return Segment(line.ids, tuple(box), ' '.join(word for word, _ in words[i:j]),
                       'tesseract:tsv-word',
                       (('tool_sha256', config['tesseract_sha256']), ('lang', config['lang']),
                        ('dpi', config['dpi']), ('raster', False)))

    @staticmethod
    def layout_only(node):
        """Draft text a flattened text window cannot localize: only layout evidence may."""
        return bool(CandidatePage.fraction_rows(node) or r'\infer{' in node['text'])

    def open_reason(self, ident):
        """Why the evidence is incomplete: a failed reader first, then a missing layout hit."""
        node = self.nodes.get(ident)
        if (not node or node['kind'] not in TEXT_KINDS or not self.lines
                or node['text'].strip() in END_MARKS):
            return None
        if self.evidence_reason:
            return self.evidence_reason
        if self.layout_only(node) and not self.math_layouts.get(ident):
            return 'kein belegter Layoutausschnitt'
        return None

    def candidates(self, ident):
        node = self.nodes.get(ident)
        if not node or node['kind'] not in TEXT_KINDS or not self.lines:
            return []
        if node['text'].strip() in END_MARKS:
            return self.scan_marks.get(ident, [])
        if self.layout_only(node):
            # A schema the layout check cannot find is not replaced by an explaining line.
            return self.math_layouts.get(ident, [])
        want = normalized(node['text'])
        if not want:
            return []
        result = []
        for parts, score in self.matches(node, want):
            result.append(self.payload(parts, score, 'text_exact' if score == 1 else 'text_similarity'))
        return self.local_formula(node, ordered(best_extents(result)))[:7]
