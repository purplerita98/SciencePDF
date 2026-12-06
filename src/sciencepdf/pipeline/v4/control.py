"""Page-local checks of a Pepper Markdown draft against existing extraction evidence.

This adapter neither repairs the draft nor verifies its visual fidelity. Only source
geometry can locate a hint; a draft node always has a null bbox. Native read order
means the order emitted by the extractor, not an inferred visual reading order.
"""

import hashlib
import math
import re
import struct
import unicodedata
from collections import Counter
from html.parser import HTMLParser


_HEADING = re.compile(r'^\s{0,3}(#{1,6})\s+(.+)$')
_LIST = re.compile(r'^( {0,3})([-+*]|\d+[.)])\s+(.+)$')
_FENCE = re.compile(r'^\s{0,3}(`{3,}|~{3,})')
_CAPTION = re.compile(r'^(?:Figure|Fig\.|Table)\s+\d+(?:\.\d+)*\s*[.:]\s', re.I)
_HTML_TABLE = re.compile(r'^\s*<table\b', re.I)
_TEX_TABLE = re.compile(r'^\s*\\begin\{(tabular\*?|array)\}')
_DISPLAY_ENV = re.compile(r'^\\begin\{(equation\*?|align\*?|gather\*?|multline\*?)\}')
_MATH_TAG = re.compile(r'\\tag\*?\{([^{}\n]+)\}')
_LABEL = re.compile(r'\((\d+(?:[.\-]\d+)*[a-z]?)\)\s*[,.;]?\s*$', re.I)
_INLINE = re.compile(r'(`+)([^\n]*?)\1(?!`)|(?<!\$)\$(?![\s$])(?:\\.|[^$\\\n])+?(?<!\s)\$(?!\$)|\\\((?:\\(?!\)).|[^\\\n])+?\\\)')
_OPEN_INLINE = re.compile(r'\\\(([^\n]*)')


def _digest(content):
    return hashlib.sha256(content).hexdigest()


def _key(text):
    return tuple(re.findall(r'[^\W_]+', unicodedata.normalize('NFKC', text).casefold()))


def _escaped(text, pos):
    return (pos - len(text[:pos].rstrip('\\'))) % 2 != 0


def _box(box):
    if (isinstance(box, (list, tuple)) and len(box) == 4
            and all(type(x) in (int, float) and math.isfinite(x) for x in box)
            and box[0] < box[2] and box[1] < box[3]):
        return box
    return None


def _pixels(block, bbox, page, size):
    box = _box(bbox)
    if box is None or size is None:
        return None
    w, h = size
    space = block.get('coordinate_space')
    if space == 'pdfplumber_pt':
        crop = _box(page.get('cropbox'))
        if not crop or page.get('rotation') not in (0, 360):
            return None
        x, y, r, b = crop
        box = [(box[0]-x)/(r-x), (box[1]-y)/(b-y), (box[2]-x)/(r-x), (box[3]-y)/(b-y)]
        space = 'render_normalized'
    if space == 'render_normalized':
        box = [v * lim for v, lim in zip(box, (w, h, w, h))]
    elif space != 'render_px':
        return None
    clipped = [round(max(0, min(lim, v)), 6) for v, lim in zip(box, (w, h, w, h))]
    return clipped if _box(clipped) else None


def _png_size(png):
    # Read dimensions only; the upstream renderer has already decoded/verified its PNG.
    if len(png) < 33 or png[:16] != b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR':
        return None
    size = list(struct.unpack_from('>II', png, 16))
    return size if all(0 < n < 2**31 for n in size) else None


def _native(block, prefix):
    return (block.get('origin') == 'automatic_extraction'
            and block.get('method', '').startswith(prefix))


class _HTMLRows(HTMLParser):
    """Extract explicit rows/cells; complex markup is not a rectangular grid."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows = []
        self.depth = 0
        self.row = self.cell = None
        self.simple = True

    def handle_starttag(self, tag, attrs):
        if tag == 'table':
            self.depth += 1
            self.simple &= self.depth == 1
        elif self.depth == 1:
            if tag == 'tr':
                self.simple &= self.row is None
                self.row = []
                self.rows.append(self.row)
            elif tag in ('th', 'td') and self.row is not None:
                self.simple &= self.cell is None and all(
                    value == '1' for name, value in attrs if name in ('colspan', 'rowspan'))
                self.cell = [tag == 'th', '']
                self.row.append(self.cell)
            elif tag == 'br' and self.cell is not None:
                self.cell[1] += '\n'

    def handle_endtag(self, tag):
        if tag == 'table':
            self.simple &= self.row is None and self.cell is None
            self.depth -= 1
        elif self.depth == 1:
            if tag in ('th', 'td'):
                self.cell = None
            elif tag == 'tr':
                self.simple &= self.cell is None
                self.row = self.cell = None

    def handle_data(self, text):
        if self.depth == 1 and self.cell is not None:
            self.cell[1] += text


def _pipe_cells(line):
    cells = [s.strip() for s in re.split(r'(?<!\\)\|', line.strip())]
    if cells and not cells[0]:
        cells.pop(0)
    if cells and not cells[-1]:
        cells.pop()
    return cells


def _pipe_separator(line):
    cells = _pipe_cells(line)
    return '|' in line and bool(cells) and all(re.fullmatch(r':?-{3,}:?', s) for s in cells)


def _tex_rows(body):
    """Split simple tabular/array rows, retaining empty cells and escaped separators."""
    body = re.sub(r'\\(?:hline|toprule|midrule|bottomrule)\b', '', body).strip()
    rows, row = [], []
    depth = start = 0
    for token in re.finditer(r'\\\\(?:\[[^\]\n]*\])?|\\[{}&]|[{}&]', body):
        value = token[0]
        if value == '{':
            depth += 1
        elif value == '}':
            depth -= 1
        elif depth == 0 and (value == '&' or value.startswith('\\\\')):
            row.append([False, body[start:token.start()].strip()])
            start = token.end()
            if value != '&':
                rows.append(row)
                row = []
    if body[start:].strip() or row:
        rows.append(row + [[False, body[start:].strip()]])
    return rows


class _Draft:
    def __init__(self, page_ref, text, hint):
        self.page_ref = page_ref
        self.lines = text.splitlines()
        self.hint = hint
        self.nodes = []
        self.by_id = {}
        self.prose = []
        self.formulas = []
        self.tags = []
        self.tables = []
        self.sections = []
        self.root = self.add('page', '', None, 0, len(self.lines))

    def add(self, kind, text, parent, start, end, **details):
        node = dict(id=f'd{len(self.nodes) + 1:04d}', kind=kind, text=text, page_ref=self.page_ref,
                    parent_id=parent, children=[], bbox=None, visual_verified=False,
                    line_range=[start + 1, end] if end > start else None, **details)
        self.nodes.append(node)
        self.by_id[node['id']] = node
        if parent is not None:
            self.by_id[parent]['children'].append(node['id'])
        return node['id']

    def formula(self, body, raw, parent, start, end, *, display, closed=True, trailing=None):
        labels = [m.strip().strip('()') for m in _MATH_TAG.findall(body) if m.strip().strip('()')] if display else []
        if trailing and not labels:
            labels = [trailing]
        content = _MATH_TAG.sub('', body).strip()
        printed = _LABEL.search(content) if display and not labels else None
        if printed and re.search(r'\s$', content[:printed.start()]) and re.search(r'[=≈≃≤≥∫∑]', content[:printed.start()]):
            labels = [printed[1]]
            content = content[:printed.start()].rstrip()
        depth = 0
        balanced = True
        for brace in re.finditer(r'[{}]', content):
            if not _escaped(content, brace.start()):
                depth += 1 if brace[0] == '{' else -1
                balanced &= depth >= 0
        envs = []
        for env in re.finditer(r'\\(begin|end)\{([^{}]+)\}', content):
            if env[1] == 'begin':
                envs.append(env[2])
            elif not envs or envs.pop() != env[2]:
                balanced = False
        incomplete = (not closed or not content or not balanced or depth != 0 or bool(envs)
                      or bool(re.search(r'(?:\\(?:frac|sqrt|tag)\s*|(?<!\\)[=+]|\.\.\.|…)$', content)))
        node = self.add('display_math' if display else 'inline_math', raw, parent, start, end,
                        equation_tags=labels, label_source=('latex_tag' if _MATH_TAG.search(body) else 'following_number' if trailing else 'in_display' if labels else None), incomplete=incomplete)
        if trailing and _MATH_TAG.search(body) and trailing not in labels:
            self.hint('equation_tag_ambiguous','Display and following number disagree; inspect source.',node_id=node)
        if incomplete:
            self.hint('formula_incomplete', 'Formula has open delimiters or appears incomplete; review against the page.',
                      node_id=node)
        if display:
            self.tags.extend((s, node) for s in labels)
            fingerprint = re.sub(r'\s+', '', content)
            if fingerprint and not incomplete:
                self.formulas.append((fingerprint, node))
        return node

    def inline(self, text, parent, start, end):
        """Return prose with markup removed; retain inline math as draft children."""
        parts = []
        last = 0
        for match in _INLINE.finditer(text):
            raw = match[0]
            if _escaped(text, match.start()):
                continue
            parts.append(self.open_inline(text[last:match.start()], parent, start, end,
                                          text.count('\n', 0, last)))
            last = match.end()
            if raw.startswith('`'):
                parts.append(' ')
                continue
            if raw.startswith('$'):
                # A currency amount followed by a second dollar amount isn't inline math.
                if re.match(r'^\$\d', raw) and re.search(r'\b(?:and|or|to)\s*\$$', raw, re.I):
                    parts.append(raw)
                    continue
                body = raw[1:-1]
            else:
                body = raw[2:-2]
            self.formula(body, raw, parent, start, end, display=False)
            parts.append(' ')
        parts.append(self.open_inline(text[last:], parent, start, end, text.count('\n', 0, last)))
        return ''.join(parts)

    def open_inline(self, gap, parent, start, end, offset):
        pieces, last = [], 0
        for match in _OPEN_INLINE.finditer(gap):
            if _escaped(gap, match.start()):
                continue
            line = min(end - 1, start + offset + gap.count('\n', 0, match.start()))
            self.formula(match[1], match[0], parent, line, line + 1, display=False, closed=False)
            pieces.extend((gap[last:match.start()], ' '))
            last = match.end()
        pieces.append(gap[last:])
        return ''.join(pieces)

    def text_node(self, kind, raw, body, parent, start, end, **details):
        node = self.add(kind, raw, parent, start, end, **details)
        prose = self.inline(body, node, start, end)
        self.prose.append((node, kind, _key(prose)))
        return node

    def table(self, raw, rows, parent, start, end, syntax, simple=True):
        widths = [len(r) for r in rows]
        shape = dict(rows=len(rows), row_widths=widths,
                     columns=widths[0] if widths and len(set(widths)) == 1 else None)
        node = self.add('table', raw, parent, start, end, shape=shape, syntax=syntax,
                        shape_comparable=simple and bool(rows))
        cell_keys = set()
        for i, row in enumerate(rows, 1):
            rid = self.add('table_row', '', node, start, end, row=i)
            for j, (header, value) in enumerate(row, 1):
                value = value.strip()
                cid = self.add('table_cell', value, rid, start, end, column=j, header=header)
                self.inline(value, cid, start, end)
                if _key(value):
                    cell_keys.add(_key(value))
        self.tables.append((self.by_id[node], cell_keys))
        return node

    def tex_table(self, raw, parent, start, end):
        match = _TEX_TABLE.match(raw)
        if not match:
            return False
        env = match[1]
        spec = re.match(r'\s*\{([^{}]+)\}', raw[match.end():])
        close = raw.rfind(r'\end{' + env + '}')
        offset = match.end() + spec.end() if spec else match.end()
        body = raw[offset:close if close >= 0 else len(raw)]
        simple = (close >= 0 and spec is not None and bool(re.fullmatch(r'[lcr|\s]+', spec[1]))
                  and not re.search(r'\\(?:begin|multicolumn|multirow)\b', body))
        self.table(raw, _tex_rows(body), parent, start, end, env, simple)
        if close < 0:
            self.hint('table_alignment_uncertain', 'TeX table has no closing environment.')
        return True

    def _display(self, line):
        if line.startswith('$$'):
            return '$$', '$$'
        if line.startswith(r'\['):
            return r'\[', r'\]'
        env = _DISPLAY_ENV.match(line)
        return (env[0], r'\end{' + env[1] + '}') if env else None

    def _special(self, i):
        line = self.lines[i]
        return (_HEADING.match(line) or _LIST.match(line) or _FENCE.match(line) or _CAPTION.match(line.strip())
                or _HTML_TABLE.match(line) or _TEX_TABLE.match(line) or self._display(line.lstrip())
                or ('|' in line and i + 1 < len(self.lines) and _pipe_separator(self.lines[i + 1])))

    def parse(self):
        lines = self.lines
        i = 0
        while i < len(lines):
            start = i
            raw = lines[i]
            line = raw.strip()
            i += 1
            if not line:
                continue
            parent = self.sections[-1][1] if self.sections else self.root
            heading = _HEADING.match(raw)
            fence = _FENCE.match(raw)
            item = _LIST.match(raw)
            display = self._display(line)
            if heading:
                level = len(heading[1])
                while self.sections and self.sections[-1][0] >= level:
                    self.sections.pop()
                heading_parent = self.sections[-1][1] if self.sections else self.root
                hid = self.text_node('heading', raw, heading[2], heading_parent, start, i, level=level)
                self.sections.append((level, hid))
            elif fence:
                marker = fence[1]
                closer = re.compile(r'^ {0,3}' + re.escape(marker[0]) + '{' + str(len(marker)) + r',}\s*$')
                while i < len(lines):
                    i += 1
                    if closer.match(lines[i - 1]):
                        break
                self.add('code', '\n'.join(lines[start:i]), parent, start, i)
            elif display:
                opener, closer = display
                chunks = [line[len(opener):]]
                while True:
                    pos = next((m.start() for m in re.finditer(re.escape(closer), chunks[-1])
                                if not _escaped(chunks[-1], m.start())), -1)
                    if pos >= 0 or i == len(lines) or _FENCE.match(lines[i]) or _HEADING.match(lines[i]):
                        break
                    # Don't consume the next likely display opener or a separate paragraph.
                    if self._display(lines[i].lstrip()) and lines[i].strip() != closer:
                        if not (opener == '$$' and _LABEL.fullmatch(lines[i].strip()[2:].strip())):
                            break
                    if not lines[i].strip():
                        break
                    chunks.append(lines[i]); i += 1
                trailing = None
                tail = ''
                if pos >= 0:
                    tail = chunks[-1][pos + len(closer):].strip()
                    tag = _LABEL.fullmatch(tail)
                    j=i
                    while j<len(lines) and not lines[j].strip(): j+=1
                    if not tail and j<len(lines) and _LABEL.fullmatch(lines[j].strip()):
                        tag=_LABEL.fullmatch(lines[j].strip()); i=j+1
                    trailing = tag[1] if tag else None
                    if tag:
                        tail = ''
                    chunks[-1] = chunks[-1][:pos]
                body = '\n'.join(chunks).strip()
                source = '\n'.join(lines[start:i])
                if not (pos >= 0 and _TEX_TABLE.match(body)
                        and re.search(r'\\end\{(?:array|tabular\*?)\}\s*$', body)
                        and self.tex_table(body, parent, start, i)):
                    self.formula(body, source, parent, start, i, display=True, closed=pos >= 0, trailing=trailing)
                if tail:
                    self.text_node('paragraph', tail, tail, parent, i - 1, i)
            elif _HTML_TABLE.match(raw):
                parser = _HTMLRows()
                parser.feed(raw + '\n')
                while parser.depth > 0 and i < len(lines) and not (_FENCE.match(lines[i]) or _HEADING.match(lines[i])):
                    parser.feed(lines[i] + '\n'); i += 1
                parser.close()
                self.table('\n'.join(lines[start:i]), parser.rows, parent, start, i, 'html',
                           parser.simple and parser.depth == 0)
            elif tex := _TEX_TABLE.match(raw):
                close = r'\end{' + tex[1] + '}'
                while close not in lines[i - 1] and i < len(lines) and not (_FENCE.match(lines[i]) or _HEADING.match(lines[i])):
                    i += 1
                self.tex_table('\n'.join(lines[start:i]), parent, start, i)
            elif '|' in raw and i < len(lines) and _pipe_separator(lines[i]):
                simple = not re.search(r'`[^`]*\|[^`]*`', raw)
                rows = [[[True, cell] for cell in _pipe_cells(raw)]]
                sep_width = len(_pipe_cells(lines[i]))
                i += 1
                while i < len(lines) and '|' in lines[i] and not self._special(i):
                    simple &= not bool(re.search(r'`[^`]*\|[^`]*`', lines[i]))
                    rows.append([[False, cell] for cell in _pipe_cells(lines[i])]); i += 1
                self.table('\n'.join(lines[start:i]), rows, parent, start, i, 'markdown',
                           simple and len(rows[0]) == sep_width)
            elif item:
                ordered = item[2][0].isdigit()
                lid = self.add('list', '', parent, start, i, ordered=ordered)
                while item and item[2][0].isdigit() == ordered:
                    self.text_node('list_item', lines[i - 1], item[3], lid, i - 1, i)
                    item = _LIST.match(lines[i]) if i < len(lines) else None
                    if item and item[2][0].isdigit() == ordered:
                        i += 1
                self.by_id[lid]['line_range'][1] = i
            elif _CAPTION.match(line):
                self.text_node('caption', raw, line, parent, start, i)
            else:
                while i < len(lines) and lines[i].strip() and not self._special(i):
                    i += 1
                raw = '\n'.join(lines[start:i])
                self.text_node('paragraph', raw, raw, parent, start, i)


def _anchor_control(blocks, draft, boxes, hint):
    # Keep only substantial prose, not glyph errors, equations or likely fragments.
    candidates = []
    for block in blocks:
        text = block.get('text', '')
        words = _key(text)
        if (len(words) >= 4 and sum(map(len, words)) >= 22
                and not re.search(r'\(cid:\d+\)|[\ufffd=∑∫≥≤^]', text)
                and 'glyph_mapping' not in block.get('warnings', [])):
            candidates.append((block['id'], words))
    counts = Counter(words for _, words in candidates)
    positions = {}
    for order, (node, _, words) in enumerate(draft.prose):
        for offset, word in enumerate(words):
            positions.setdefault(word, []).append((order, offset, node, words))
    anchors, matched = [], []
    for bid, words in candidates:
        hits = [(order, offset, node) for order, offset, node, haystack in positions.get(words[0], [])
                if haystack[offset:offset + len(words)] == words]
        status = 'missing' if not hits else 'matched' if len(hits) == counts[words] == 1 else 'ambiguous'
        anchors.append(dict(block_id=bid, status=status, occurrences=len(hits),
                            node_id=hits[0][2] if status == 'matched' else None))
        if status == 'matched':
            matched.append((bid, *hits[0][:2]))
        elif status == 'missing':
            hint('native_anchor_missing', 'Native prose anchor not found verbatim in draft prose.', boxes.get(bid),
                 block_id=bid)
    inversions = sum((o, p) > (q, r) for i, (_, o, p) in enumerate(matched) for _, q, r in matched[i + 1:])
    pairs = len(matched) * (len(matched) - 1) // 2
    if inversions:
        hint('reading_order', 'Unique prose anchors differ from native extractor order; review visual reading order.',
             inversions=inversions, comparable_pairs=pairs)
    ambiguous = sum(a['status'] == 'ambiguous' for a in anchors)
    if pairs == 0 or ambiguous:
        hint('uncertainty', 'Native anchors are insufficient or ambiguous; order and visual fidelity remain unverified.',
             ambiguous_anchors=ambiguous)
    return anchors, dict(inversions=inversions, comparable_pairs=pairs, matched_anchors=len(matched))


def _tag_control(blocks, draft, boxes, hint):
    native = []
    for block in blocks:
        text = block.get('text', '').strip()
        if 'glyph_mapping' in block.get('warnings', []) or re.search(r'\(cid:\d+\)|\ufffd', text):
            continue
        m = _LABEL.search(text)
        if m and ((m.start() == 0 and re.search(r'[.\-]', m[1]))
                  or (re.search(r'[=≈≃≤≥∫∑]', text[:m.start()]) and not re.search(r'\b[A-Za-z]{4,}\s+[A-Za-z]{2,}\b', text[:m.start()]))
                  or (re.fullmatch(r'[A-Za-z]{0,10}\s*[,.;:()]+\s*',text[:m.start()]) and re.search(r'[.\-]',m[1]))):
            native.append((m[1], block['id']))
    draft_counts = Counter(tag for tag, _ in draft.tags)
    native_counts = Counter(tag for tag, _ in native)
    for tag, deficit in (native_counts - draft_counts).items():
        sources = [bid for label, bid in native if label == tag]
        hint('equation_tag_missing', f'Native equation-label candidate ({tag}) is missing from the draft.',
             boxes.get(sources[0]) if len(sources) == 1 else None, tag=tag, count=deficit, source_formula_line=(len(sources)==1 and any(b['id']==sources[0] and re.search(r'[=≈≃≤≥∫∑]', b.get('text','')) for b in blocks)))
    if native_counts:
        for tag in draft_counts:
            if tag not in native_counts:
                hint('equation_tag_unmatched', f'Draft equation label ({tag}) has no matching native label candidate.', tag=tag)
    for tag, count in draft_counts.items():
        if count > 1:
            hint('equation_tag_repeat', f'Draft equation label ({tag}) occurs more than once.', tag=tag, count=count)
    return dict(native=[tag for tag, _ in native], draft=[tag for tag, _ in draft.tags],
                evidence=[dict(tag=t,source_block_id=b,display_candidate_ids=[nid for tag,nid in draft.tags if tag==t],
                               prose_mentions=sum(n['text'].count('('+t+')') for n in draft.nodes if n['kind']=='paragraph'),
                               pairing='not_spatially_verified') for t,b in native])


def _table_control(tables, draft, boxes, hint):
    references = []
    for block in tables:
        cells = block.get('cells', [])
        values = block.get('rows', [])
        widths = [len(r) for r in cells]
        columns = widths[0] if widths and len(set(widths)) == 1 else None
        keys = {_key(c) for row in values for c in row if isinstance(c, str) and _key(c)}
        references.append((block['id'], widths, columns, keys))
    pairs = []
    if len(references) == len(draft.tables) == 1:
        pairs = [(0, 0, 'sole_candidates')]
    elif references and draft.tables:
        # Shared text alone is only a candidate linkage. Don't pair by position or shape.
        edges = [(i, j) for i, (_, _, _, keys) in enumerate(references)
                 for j, (_, draft_keys) in enumerate(draft.tables) if len(keys & draft_keys) >= 2]
        left = Counter(i for i, _ in edges)
        right = Counter(j for _, j in edges)
        pairs = [(i, j, 'unique_shared_cells') for i, j in edges if left[i] == right[j] == 1]
    if len(pairs) != max(len(references), len(draft.tables)):
        hint('table_alignment_uncertain', 'Not all native grids and draft tables can be paired unambiguously.',
             native_tables=len(references), draft_tables=len(draft.tables))
    comparisons = []
    for i, j, basis in pairs:
        bid, widths, columns, _ = references[i]
        node, _ = draft.tables[j]
        comparable = columns is not None and node['shape_comparable']
        result = dict(block_id=bid, node_id=node['id'], pairing=basis, native_row_widths=widths,
                      draft_row_widths=node['shape']['row_widths'], status='not_comparable')
        if not comparable:
            hint('table_alignment_uncertain', 'Table shape is not comparable to a simple native grid.', boxes.get(bid),
                 block_id=bid, node_id=node['id'])
        elif widths != node['shape']['row_widths']:
            result['status'] = 'mismatch'
            hint('table_shape_mismatch', 'Draft rows/columns differ from the candidate native grid; check spans and omissions.',
                 boxes.get(bid), **result)
        else:
            result['status'] = 'shape_agrees'
        comparisons.append(result)
    return comparisons


def analyze(data, png, text):
    """Return JSON-serializable draft nodes, checks and separate source geometry.

    ``page_ref`` binds both candidates to the physical input page and PNG hash;
    ``draft_sha256`` distinguishes primary/alternate drafts. IDs are report-local.
    Hints are review prompts, including when shape/anchors agree. No external
    files or services are accessed, and neither input nor existing evidence is edited.
    """
    page = data['page']
    render = page.get('render', {})
    size = _png_size(png)
    image_hash = _digest(png)
    page_ref = dict(physical=page['physical'], document_sha256=data.get('document', {}).get('sha256'),
                    bundle_id=data.get('bundle_id'), render_sha256=image_hash)
    hints = []

    def hint(kind, message, bbox=None, **evidence):
        hints.append(dict(type=kind, message=message, bbox=bbox, **evidence))

    bound = (size is not None and tuple(size) == tuple(render.get('size_px') or ())
             and image_hash == render.get('sha256'))
    if not bound:
        hint('render_binding', 'PNG dimensions or hash do not match the source render record; source overlays withheld.')
    geometry = []
    unavailable = []
    for block in data.get('blocks', []):
        bid = block['id']
        bbox = _pixels(block, block.get('bbox'), page, size if bound else None)
        record = dict(block_id=bid, kind=block['kind'], bbox=bbox, coordinate_space='render_px',
                      origin=block.get('origin'), method=block.get('method'), page_ref=page_ref)
        if bound and bbox is None and block.get('bbox') is not None:
            unavailable.append(bid)
        if 'cells' in block:
            record['cell_bboxes'] = [[_pixels(block, c, page, size if bound else None) for c in row]
                                     for row in block['cells']]
        geometry.append(record)
    if unavailable:
        hint('geometry_unavailable', 'Some source boxes have no supported render transform or usable bounds.',
             block_ids=unavailable)
    boxes = {g['block_id']: g['bbox'] for g in geometry}
    draft = _Draft(page_ref, text, hint)
    draft.parse()
    from .derivation import risk
    if risk(text):
        hint('derivation_layout', 'Derivation context contains a fraction command. Inspect the original rows and rule strokes before accepting a reconstruction.')
    if not text.strip():
        hint('uncertainty', 'The page draft is empty.')
    seen = {}
    for node, kind, words in draft.prose:
        if kind == 'paragraph' and len(words) >= 4 and sum(map(len, words)) >= 22:
            if words in seen:
                hint('draft_repeat', 'A substantial draft paragraph repeats on this page.', node_id=node, first_id=seen[words])
            else:
                seen[words] = node
    seen.clear()
    for key, node in draft.formulas:
        if key in seen:
            hint('formula_repeat', 'Display formula body repeats on this page; repetition may be intentional.',
                 node_id=node, first_id=seen[key])
        else:
            seen[key] = node
    native_text = [b for b in data.get('blocks', []) if b['kind'] == 'text' and _native(b, 'pdfplumber:')]
    tables = [b for b in data.get('blocks', []) if b['kind'] == 'table' and _native(b, 'pdfplumber:line-grid')]
    regions=[]
    for t in tables:
        cells=next(g for g in geometry if g['block_id']==t['id']).get('cell_bboxes',[])
        bxs=[b for row in cells for b in row if b]; widths=[len(row) for row in cells]
        regions.append(dict(id=t['id'],method=t['method'],bbox=boxes[t['id']],page_ref=page_ref,coordinate_space='render_px',row_boundaries=sorted({b[i] for b in bxs for i in (1,3)}),column_boundaries=sorted({b[i] for b in bxs for i in (0,2)}),dimensions=[len(widths),widths[0]] if widths and len(set(widths))==1 else None,status='geometry_unverified'))
    if bound and page.get('route')=='ocr' and not tables:
        from .scancontrol import raster,compare
        regions=raster(png,page_ref)
        comparisons=compare(regions,[n for n,_ in draft.tables],hint)
    else: comparisons=_table_control(tables,draft,boxes,hint)
    tags=_tag_control(native_text, draft, boxes, hint)
    evidence=tags.pop('evidence')
    anchors, order = _anchor_control(native_text, draft, boxes, hint)
    return dict(page_ref=page_ref, draft_sha256=_digest(text.encode('utf-8')), size_px=size, render_bound=bound,
                hints=hints, nodes=draft.nodes, geometry=geometry, anchors=anchors, reading_order=order,
                equation_tags=tags, equation_tag_evidence=evidence,
                table_regions=regions, table_comparisons=comparisons, visual_verified=False)
