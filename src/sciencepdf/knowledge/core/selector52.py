"""Deterministic, read-only selection of verbatim source packages (no OCR/model)."""
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import asdict, dataclass
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import unicodedata


# Bilingual retrieval features, not answers, page numbers, or case mappings.
# If recognized in a query, a specific concept must have local source support.
CONCEPTS = {
    'inverse': r'kompositionsinvers\w*|(?:series inverse|inverse series|compositional inverse|formal composition inverse)',
    'shift': r'vorgezogen\w*|verschieb\w*|shift\w*',
    'triple': r'\bdreier\b|\bthree series\b|\btriple product\b',
    'parentheses': r'klammerfolge\w*|klammerpaar\w*|parenthes[ei]s',
    'primitive': r'primitiv\w*',
    'radius': r'konvergenzradius|radius of convergence',
    'singularity': r'singularit\w*',
    'cauchy_bound': r"cauchy(?:'s)?[\s-]*(?:abschätzung|ungleichung|inequality|bound|estimate)",
    'lagrange': r"lagrange(?:'s)?[\s-]*invers\w*",
    'newton': r'newton[\s-]*polygon\w*',
    'puiseux': r'puiseux',
}
CONCEPTS = {key: re.compile(pattern) for key, pattern in CONCEPTS.items()}
WORDS = re.compile(r'[^\W\d_]{3,}', re.UNICODE)
STOP = set('the and that for are but this with from which will one was have its then not wie was wann die der das den dem des ein eine einer einem eines und oder ist sind sei für von um bei aus man gibt gib welche welchen welchem welcher besitzt deren heißt heißen bereitgestellten bereitgestellte ausschnitt nenne beleg wilf wilfs angegebenen beide beiden muss erfüllt erfüllen'.split())
ALIASES = {'koeffizient': 'coefficient', 'potenzreihe': 'series', 'produkt': 'product',
           'erzeugende': 'generating', 'identitäten': 'identities', 'folge': 'sequence',
           'stellen': 'places', 'paare': 'pairs', 'paaren': 'pairs', 'legalen': 'legal',
           'gewöhnliche': 'ordinary', 'konstanten': 'constant', 'singularität': 'singularity'}
GENERIC = {'series', 'coefficient', 'generating', 'sequence', 'formal', 'ordinary', 'formula', 'formel'}
LOCATOR = re.compile(r'\bquelle\s+([\w-]+),\s*physische\s+pdf-seite\s+(\d+)\s*;\s*ausschnitt\s*\[\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\]', re.I)
VISUAL_HINT = re.compile(r'physische\s+pdf-seite|ausschnitt\s*\[|\bquelle\s+[\w-]+,', re.I)
# Match compact math expressions supplied verbatim by the question, independently of prose.
MATH = re.compile(r'\b[a-z0-9]+/\([^()\s]+\)|\b[a-z]_\{?[a-z]\+\d+\}?|\b[a-z]\([a-z]\)', re.I)
BLOCK_KINDS = {'paragraph', 'display_math', 'heading', 'list_item', 'caption'}
FIELDS = ('document', 'version', 'page', 'node', 'kind', 'trust', 'content_sha256', 'text')


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def features(text):
    s = unicodedata.normalize('NFKC', text).casefold().replace('−', '-').replace('’', "'")
    # Keep the literal apart from matched subscript braces and normalized Unicode minus.
    literals = {'math:' + m.replace('{', '').replace('}', '') for m in MATH.findall(s)}
    concepts = {'concept:' + key for key, pattern in CONCEPTS.items() if pattern.search(s)}
    words = set()
    for word in WORDS.findall(re.sub(r'\\[a-z]+', ' ', s)):
        if word in STOP:
            continue
        word = ALIASES.get(word, ALIASES.get(word.removesuffix('en'), word))
        if word.endswith('s') and word[:-1] in {'coefficient', 'sequence', 'pair', 'shift'}:
            word = word[:-1]
        words.add(word)
    return words | literals | concepts


@dataclass(frozen=True)
class Crop:
    source: str
    document: str
    page: int
    region: tuple[int, int, int, int]
    render_size: tuple[int, int]
    path: str
    sha256: str


class Selector:
    """Pass rows in reading order; the SQLite factory enforces that ordering."""

    def __init__(self, rows, *, crops=(), asset_root=None):
        self.asset_root = Path(asset_root).resolve() if asset_root is not None else None
        self.crops = {}
        for crop in crops:
            x0, y0, x1, y1 = crop.region
            width, height = crop.render_size
            key = (crop.source.casefold(), crop.page, crop.region)
            if crop.page < 1 or not (0 <= x0 < x1 <= width and 0 <= y0 < y1 <= height):
                raise ValueError(f'Invalid registered crop: {key}')
            if key in self.crops:
                raise ValueError(f'Ambiguous registered crop: {key}')
            self.crops[key] = crop
        self.pages = defaultdict(list)
        self.df = Counter()
        for row in rows:
            if row['kind'] not in BLOCK_KINDS or row['trust'] != 'T1':
                continue
            text = row['text']
            if not text.strip() or re.fullmatch(r'[\d\s().]+', text):
                continue
            if sha256(text.encode('utf-8')) != row['content_sha256']:
                raise ValueError(f"Index text hash mismatch: {row['page']}:{row['node']}")
            item = {k: row[k] for k in FIELDS}
            tokens = features(text)
            self.pages[(row['document'], row['version'], row['page'])].append((item, tokens))
            self.df.update(tokens)

    @classmethod
    def from_sqlite(cls, path, *, document, version, **kwargs):
        uri = Path(path).resolve().as_uri() + '?mode=ro&immutable=1'
        with closing(sqlite3.connect(uri, uri=True)) as db:
            rows = []
            for page, node, kind, trust, raw in db.execute(
                    'SELECT page,node,kind,trust,payload FROM nodes WHERE doc=? AND version=? '
                    'ORDER BY page,ord,node', (document, version)):
                payload = json.loads(raw)
                rows.append(dict(document=document, version=version, page=page, node=node,
                                 kind=kind, trust=trust, text=payload['text'],
                                 content_sha256=payload['content_sha256']))
        if not rows:
            raise ValueError('Document/version not found in frozen index')
        return cls(rows, **kwargs)

    @staticmethod
    def _result(route, reason, items=(), **details):
        return dict(status='selected' if items else 'insufficient_sources', route=route,
                    reason=reason, items=list(items), **details)

    def _crop(self, prompt):
        matches = list(LOCATOR.finditer(prompt))
        if len(matches) != 1 or any(VISUAL_HINT.search(fragment) for fragment in
                                    (prompt[:matches[0].start()], prompt[matches[0].end():])):
            return self._result('visual', 'invalid_crop_locator')
        source, page, *region = matches[0].groups()
        crop = self.crops.get((source.casefold(), int(page), tuple(map(int, region))))
        if crop is None:
            return self._result('visual', 'crop_not_registered')
        try:
            path = (self.asset_root / crop.path).resolve() if self.asset_root else None
            if path is None or not path.is_relative_to(self.asset_root) or not path.is_file():
                return self._result('visual', 'crop_unavailable')
            if sha256(path.read_bytes()) != crop.sha256:
                return self._result('visual', 'crop_integrity')
        except OSError:
            return self._result('visual', 'crop_unavailable')
        item = asdict(crop)
        item.update(type='original_crop', region=list(crop.region), render_size=list(crop.render_size))
        return self._result('visual', 'exact_registered_crop', [item], text_chars=0)

    def select(self, prompt, *, max_nodes=5, max_chars=1600):
        """Return candidate evidence or abstain; selected does not mean sufficient."""
        if min(max_nodes, max_chars) < 1:
            raise ValueError('Text budgets must be positive')
        if VISUAL_HINT.search(prompt):
            return self._crop(prompt)
        query = features(prompt)
        required = {f for f in query if f.startswith(('concept:', 'math:'))}
        if required - self.df.keys():
            return self._result('text', 'unmatched_specific_features',
                                unmatched=sorted(required - self.df.keys()))
        usable = (query & self.df.keys()) - GENERIC
        if not usable or (not required and len(usable) < 2 and 'cauchy' not in usable):
            return self._result('text', 'low_lexical_support')

        def weight(token):
            if token in required:
                return 800
            return 1 if token in GENERIC else 100 // (1 + self.df[token]) + 1

        best = None
        # One contiguous bounded window in the filtered, same-page reading order.
        for page, blocks in sorted(self.pages.items()):
            for start in range(len(blocks)):
                covered = set()
                strongest = length = 0
                for end in range(start, min(start + max_nodes, len(blocks))):
                    item, tokens = blocks[end]
                    length += len(item['text'])
                    if length > max_chars:
                        break
                    matched = tokens & query
                    strongest = max(strongest, sum(map(weight, matched)))
                    covered.update(matched)
                    if not required <= covered or not (covered & usable):
                        continue
                    if not required and len(covered & usable) < 2 and 'cauchy' not in covered:
                        continue
                    # Reward coverage and local anchors; allow a bounded amount of adjacent
                    # prose/formula context even when formula tokens do not match the query.
                    span = end - start + 1
                    bonus = 12 * sum(b[0]['kind'] == 'display_math' for b in blocks[start:end+1])
                    bonus += 30 * sum(
                        blocks[j][0]['kind'] == 'paragraph'
                        and any(f.startswith('concept:') for f in blocks[j][1] & required)
                        and blocks[j+1][0]['kind'] == 'display_math'
                        for j in range(start, end))
                    bonus += 12 * sum(
                        blocks[j][0]['kind'] == 'display_math'
                        and blocks[j+1][0]['kind'] == 'paragraph'
                        and blocks[j+1][0]['text'].lstrip().startswith(('and ', 'where ', 'for '))
                        and blocks[j+2][0]['kind'] == 'display_math'
                        for j in range(start, end - 1))
                    rank = (2 * sum(map(weight, covered)) + strongest + bonus - 4 * span,
                            -span, -length)
                    if best is None or rank > best[0]:
                        best = (rank, page, start, end, sorted(covered), length)
        if best is None:
            return self._result('text', 'no_supported_window_within_budget')
        _, page, start, end, matched, chars = best
        return self._result('text', 'lexical_window',
                            [dict(item, type='indexed_node') for item, _ in self.pages[page][start:end+1]],
                            matched=matched, text_chars=chars)
