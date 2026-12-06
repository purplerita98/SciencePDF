"""Local Pepper OCR: Pepper(sources, cache_dir, *, pinned_identity, offline, reserve_inference).

Call status() for a JSON-serializable identity, and read(source, page=None,
region=None, mode='read', *, dpi=180, max_tokens=2048, reference=None) for a
result dict. PDF pages are physical (1-based); region is [left, top, right,
bottom] in full raster pixels. The trusted caller configures sources and the
cache. reserve_inference() is called only immediately before a completion POST;
return False or raise to deny. No retries, model lifecycle, or source writes.
"""

import hashlib
import io
import json
import os
import tempfile
import time
from collections.abc import Mapping
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

import pdfplumber
import PIL
from PIL import Image

from . import pepper_client as pilot
from sciencepdf.extraction.core import extract

_SCHEMA = 'sciencepdf-pepper-5.2.1'
_IMAGE_TYPES = {'.png': 'PNG', '.jpg': 'JPEG', '.jpeg': 'JPEG',
                '.tif': 'TIFF', '.tiff': 'TIFF', '.bmp': 'BMP', '.webp': 'WEBP'}
_MAX_SOURCE_BYTES = 256 * 1024 * 1024
_MAX_PIXELS = 24_000_000
_MAX_PNG_BYTES = 24 * 1024 * 1024
_TABLE_PROMPT = (
    'Transcribe only visible table content. Preserve row and column order, headers, '
    'units, signs, decimals, and footnote markers. Output a Markdown table. '
    'Mark unreadable cells [illegible]; do not infer missing values, merge unrelated '
    'tables, or emit coordinates.'
)


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'),
                      allow_nan=False)


def _digest(value):
    return pilot.sha(_json(value).encode('utf-8'))


def _utc_now():
    return datetime.now(timezone.utc).isoformat()


@lru_cache(maxsize=16)
def _file_hash(path, stat_key):
    # Stat key invalidates the memo on replacement/edit; verify it after hashing.
    with open(path, 'rb') as file:
        return hashlib.file_digest(file, 'sha256').hexdigest()


def _stat_key(path):
    st = path.stat()
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


def _artifact(path):
    path = Path(path).resolve(strict=True)
    key = _stat_key(path)
    digest = _file_hash(path, key)
    if _stat_key(path) != key:
        raise RuntimeError('Pepper runtime artifact changed during hashing')
    return {'name': path.name, 'size': key[2], 'sha256': digest}


def _runtime(model_path):
    # Use the process actually listening, not any other llama-server process.
    psutil = pilot.psutil
    for proc in psutil.process_iter(['name', 'cmdline'], ad_value=None):
        cmd = proc.info['cmdline'] or []
        if (proc.info['name'] or '').lower() not in {'llama-server.exe', 'llama-server'}:
            continue
        if '--mmproj' not in cmd:
            continue
        try:
            listening = any(c.status == psutil.CONN_LISTEN and c.laddr.port == 8085
                            for c in proc.net_connections(kind='tcp'))
            if not listening:
                continue
            projector = Path(cmd[cmd.index('--mmproj') + 1])
            weights = Path(model_path)
            if not projector.is_absolute() or not weights.is_absolute():
                cwd = Path(proc.cwd())
                projector, weights = cwd / projector, cwd / weights
            start = proc.create_time()
            # Refuse to attest a file replaced after this server loaded it.
            for path in (weights, projector):
                if path.stat().st_mtime > start:
                    raise RuntimeError('Pepper artifact modified after server startup')
            return {'weights': _artifact(weights), 'projector': _artifact(projector),
                    'launch_sha256': _digest(cmd[1:])}
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    raise RuntimeError('cannot identify local Pepper listener and its projector')


def _live_identity():
    props = pilot.api('/props')
    models = pilot.api('/v1/models')
    if props['model_alias'] != pilot.MODEL or props['modalities']['vision'] is not True:
        raise RuntimeError('port 8085 is not serving the configured vision model')
    model = next((model for model in models['data'] if model['id'] == pilot.MODEL), None)
    if not model or 'image' not in model['architecture']['input_modalities']:
        raise RuntimeError('Pepper image support was not advertised')
    return {'schema': _SCHEMA, 'endpoint': pilot.BASE, 'model': pilot.MODEL,
            'build': props['build_info'], 'metadata': model['meta'],
            'template_sha256': _digest(props['chat_template']),
            'defaults_sha256': _digest(props['default_generation_settings']),
            'runtime': _runtime(props['model_path'])}


def _integer(name, value, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f'{name} must be an integer in [{low}, {high}]')
    return value


def _region(value):
    if value is None:
        return None
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        raise ValueError('region must be [left, top, right, bottom] in raster pixels')
    left, top, right, bottom = [_integer('region coordinate', x, 0, _MAX_PIXELS) for x in value]
    if left >= right or top >= bottom:
        raise ValueError('region must have positive width and height')
    return [left, top, right, bottom]


def _check_pixels(width, height):
    if width < 1 or height < 1 or width * height > _MAX_PIXELS:
        raise ValueError('raster dimensions exceed the pixel limit')


def _prepare(path, data, page, region, dpi, poppler, scratch_dir):
    if page is not None:
        # Count physical pages, then render the same bytes we hash, not a second
        # read of a mutable source path. Poppler writes only into this temp dir.
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            if page > len(pdf.pages):
                raise ValueError(f'physical page {page} is outside the PDF')
            box = pdf.pages[page - 1].mediabox
            _check_pixels(int(abs(box[2] - box[0]) * dpi / 72) + 1,
                          int(abs(box[3] - box[1]) * dpi / 72) + 1)
        tool = extract.resolve_tool('pdftoppm', poppler)
        renderer = {'name': 'pdftoppm', 'binary': _artifact(tool), 'page_box': 'cropbox', 'dpi': dpi}
        with tempfile.TemporaryDirectory(prefix='pepper-render-', dir=scratch_dir) as tmp:
            folder = Path(tmp)
            snapshot = folder / 'source.pdf'
            snapshot.write_bytes(data)
            extract.render(tool, snapshot, page, dpi, folder)
            raw = (folder / 'page.png').read_bytes()
        expected_format = 'PNG'
    else:
        raw = data
        expected_format = _IMAGE_TYPES[path.suffix.lower()]
        renderer = {'name': 'Pillow image decode', 'frame': 0, 'exif_transpose': False}
    renderer['pillow_version'] = PIL.__version__
    renderer['normalization'] = 'RGB PNG, transparency composited on white'
    with Image.open(io.BytesIO(raw), formats=[expected_format]) as image:
        width, height = image.size
        _check_pixels(width, height)
        if region is not None and (region[2] > width or region[3] > height):
            raise ValueError(f'region is outside the {width}x{height} raster')
        image = image if region is None else image.crop(tuple(region))
        rgba = image.convert('RGBA')
        rgb = Image.new('RGB', rgba.size, 'white')
        rgb.paste(rgba, mask=rgba.getchannel('A'))
        buf = io.BytesIO()
        rgb.save(buf, format='PNG')
    png = buf.getvalue()
    if len(png) > _MAX_PNG_BYTES:
        raise ValueError('encoded raster exceeds the PNG byte limit')
    return png, renderer, [width, height], list(rgb.size)


def _reply(raw):
    try:
        choice = raw['choices'][0]
        text, finish = choice['message']['content'], choice['finish_reason']
        if not isinstance(text, str) or not isinstance(finish, str):
            raise TypeError
    except (KeyError, IndexError, TypeError):
        return '', None, 'malformed_response'
    if raw.get('model') != pilot.MODEL:
        return text, finish, 'unexpected_response_model'
    if finish != 'stop' or not text.strip():
        return text, finish, 'incomplete_response' if finish != 'stop' else 'empty_response'
    return text, finish, None


class Pepper:
    def __init__(self, sources, cache_dir, *, pinned_identity=None, offline=False,
                 reserve_inference=None, poppler=None, scratch_dir=None, timeout=150):
        if not isinstance(sources, Mapping):
            raise TypeError('sources must be a trusted alias-to-path mapping')
        self._sources = {}
        for alias, value in sources.items():
            if not isinstance(alias, str) or not alias.strip() or '\x00' in alias:
                raise ValueError('source aliases must be non-empty strings without NUL')
            path = Path(value).resolve(strict=True)
            if not path.is_file() or path.suffix.lower() not in {'.pdf', *_IMAGE_TYPES}:
                raise ValueError('allowlist entries must be supported local files')
            self._sources[alias] = path
        cache_root = Path(cache_dir).resolve()
        self._cache = cache_root / _SCHEMA
        if any(path.is_relative_to(cache_root) for path in self._sources.values()):
            raise ValueError('cache directory must be separate from sources')
        if self._cache.resolve() != self._cache:
            raise ValueError('cache namespace must not redirect')
        self._pin = None
        if pinned_identity is not None:
            if not isinstance(pinned_identity, dict):
                raise TypeError('pinned_identity must be the identity dict returned by status()')
            self._pin = json.loads(_json(pinned_identity))
            if any(self._pin.get(k) != v for k, v in
                   {'schema': _SCHEMA, 'endpoint': pilot.BASE, 'model': pilot.MODEL}.items()):
                raise ValueError('identity pin has the wrong schema, endpoint, or model')
            if not {'build', 'metadata', 'template_sha256', 'defaults_sha256', 'runtime'} <= self._pin.keys():
                raise ValueError('incomplete identity pin')
        if type(offline) is not bool or (offline and self._pin is None):
            raise ValueError('offline must be a bool and requires a pinned identity when true')
        if reserve_inference is not None and not callable(reserve_inference):
            raise TypeError('reserve_inference must be callable')
        self._offline, self._reserve = offline, reserve_inference
        self._poppler, self._scratch = poppler, scratch_dir or os.environ.get('TMPDIR')
        self._timeout = _integer('timeout', timeout, 1, 300)

    def status(self):
        """Return live identity/availability (metadata only), or the offline pin."""
        base = {'endpoint': pilot.BASE, 'offline': self._offline}
        if self._offline:
            return dict(base, available=None, identity=json.loads(_json(self._pin)), error=None)
        try:
            identity = _live_identity()
            if self._pin is not None and self._pin != identity:
                return dict(base, available=False, identity=identity, error='pinned_identity_mismatch')
            return dict(base, available=True, identity=identity, error=None)
        except (OSError, ValueError, RuntimeError, TypeError, KeyError) as exc:
            return dict(base, available=False, identity=None, error=str(exc))

    def _source(self, source):
        if isinstance(source, str) and source in self._sources:
            path = self._sources[source]
        elif isinstance(source, (str, Path)):
            requested = Path(source)
            # Match paths lexically before touching the filesystem. Relative
            # paths are interpreted against the process working directory.
            path = Path(os.path.abspath(requested))
            if path not in self._sources.values():
                raise ValueError('source is not allowlisted')
        else:
            raise ValueError('source must be an allowlisted alias or local path')
        if path.resolve(strict=True) != path or not path.is_file():
            raise ValueError('allowlisted source no longer resolves to the registered file path')
        return path

    def read(self, source, page=None, region=None, mode='read', *, dpi=180,
             max_tokens=2048, reference=None):
        """OCR one allowlisted raster/PDF page/crop, optionally checking exact text."""
        if not isinstance(mode, str) or mode not in ('read', 'compare', 'verify', 'table'):
            raise ValueError('mode must be read, compare, verify, or table')
        if mode in ('compare', 'verify'):
            if not isinstance(reference, str) or not reference.strip() or len(reference) > 100_000:
                raise ValueError('compare/verify require nonblank reference text of at most 100000 characters')
        elif reference is not None:
            raise ValueError('reference is only used in compare/verify mode')
        region = _region(region)
        _integer('dpi', dpi, 36, 300)
        _integer('max_tokens', max_tokens, 1, 4096)
        path = self._source(source)
        if path.suffix.lower() == '.pdf':
            _integer('physical PDF page', page, 1, 1_000_000)
        elif page is not None or dpi != 180:
            raise ValueError('page and non-default dpi are only valid for PDFs')
        with path.open('rb') as file:
            data = file.read(_MAX_SOURCE_BYTES + 1)
        if not data or len(data) > _MAX_SOURCE_BYTES:
            raise ValueError('source is empty or exceeds the byte limit')
        png, renderer, dimensions, input_dimensions = _prepare(path, data, page, region, dpi,
                                                                self._poppler, self._scratch)
        prompt = pilot.PROMPT if mode != 'table' else _TABLE_PROMPT
        params = dict(pilot.SETTINGS, max_tokens=max_tokens)
        state = self.status()
        identity = state['identity']
        if state['available'] is False:
            return self._result(mode, reference, None, None, None, 'pepper_unavailable',
                                detail=state['error'])
        binding = {'schema': _SCHEMA, 'source_sha256': pilot.sha(data), 'physical_page': page,
                   'region': region, 'coordinate_space': 'raster_px', 'renderer': renderer,
                   'raster_dimensions': dimensions, 'input_dimensions': input_dimensions,
                   'image_sha256': pilot.sha(png), 'model_identity': identity,
                   'prompt': prompt, 'parameters': params}
        key = _digest(binding)
        provenance = dict(binding, source=os.fspath(source), source_path=str(path),
                          model_coordinates_authoritative=False, visual_verified=False)
        entry = self._cache / (key + '.json')
        cached = self._load(entry, binding)
        if cached is not None:
            for field in ('inferred_at_utc', 'elapsed_seconds'):
                provenance[field] = cached['inference'][field]
            return self._result(mode, reference, key, provenance, cached['raw_response'], None, hit=True)
        if self._offline:
            return self._result(mode, reference, key, provenance, None, 'offline_cache_miss')
        messages = pilot.messages(png)
        messages[0]['content'][-1]['text'] = prompt
        body = dict(params, model=pilot.MODEL, messages=messages)
        started = time.perf_counter()
        inferred_at = _utc_now()
        if self._reserve is not None and self._reserve() is False:
            return self._result(mode, reference, key, provenance, None, 'inference_not_reserved')
        try:
            raw = pilot.api('/v1/chat/completions', body, timeout=self._timeout)
        except (OSError, ValueError) as exc:
            return self._result(mode, reference, key, provenance, None, 'inference_failed', detail=str(exc))
        inference = {'inferred_at_utc': inferred_at, 'elapsed_seconds': time.perf_counter() - started}
        provenance.update(inference)
        result = self._result(mode, reference, key, provenance, raw, _reply(raw)[2])
        if result['success']:
            try:
                self._store(entry, {'binding': binding, 'inference': inference, 'raw_response': raw,
                                    'raw_response_sha256': _digest(raw)})
            except (OSError, ValueError) as exc:
                result['cache_write_error'] = str(exc)
        return result

    def _load(self, entry, binding):
        if self._cache.resolve() != self._cache or entry.is_symlink():
            return None
        try:
            with entry.open(encoding='utf-8') as file:
                value = json.loads(file.read(8_000_000))
            inference = value['inference']
            if (value['binding'] == binding and _reply(value['raw_response'])[2] is None
                    and _digest(value['raw_response']) == value['raw_response_sha256']
                    and isinstance(inference['inferred_at_utc'], str)
                    and type(inference['elapsed_seconds']) in (float, int)):
                return value
        except (OSError, ValueError, TypeError, KeyError):
            pass
        return None

    def _store(self, entry, value):
        if self._cache.resolve() != self._cache:
            raise ValueError('cache namespace must not redirect')
        self._cache.mkdir(parents=True, exist_ok=True)
        tmp = None
        try:
            with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=self._cache,
                                             prefix='.pepper-', delete=False) as file:
                tmp = Path(file.name)
                file.write(_json(value))
            os.replace(tmp, entry)
        finally:
            if tmp is not None:
                tmp.unlink(missing_ok=True)

    @staticmethod
    def _result(mode, reference, key, provenance, raw, error, *, hit=False, detail=None):
        text, finish, _ = _reply(raw)
        result = {'mode': mode, 'success': error is None, 'text': text,
                  'finish_reason': finish, 'error': error, 'cache_key': key, 'cache_hit': hit,
                  'raw_response': raw, 'provenance': provenance}
        if detail is not None:
            result['detail'] = detail
        if mode in ('compare', 'verify'):
            result['comparison'] = {'method': 'exact_text', 'reference_sha256': _digest(reference),
                                    'match': text == reference if error is None else None,
                                    'visual_verified': False}
        return result
