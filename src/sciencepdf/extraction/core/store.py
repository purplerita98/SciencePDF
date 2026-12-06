"""Content-addressed page bundles with same-volume atomic publication."""
import hashlib
import json
from pathlib import Path


def digest(path: Path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + '\n'


def key(value):
    return hashlib.sha256(encode(value).encode('utf-8')).hexdigest()


def write(path, text):
    path.write_text(text, encoding='utf-8', newline='\n')


def cache(bundle):
    manifest = json.loads((bundle / 'manifest.json').read_text(encoding='utf-8'))
    required = {'page.png', 'page.json', 'page.md', 'chunks.jsonl', 'formulas.tex'}
    if not isinstance(manifest, dict) or set(manifest) != required:
        raise RuntimeError(f'Integritätsfehler im Manifest: {bundle}')
    for name, expected in manifest.items():
        if not (bundle / name).is_file() or digest(bundle / name) != expected:
            raise RuntimeError(f'Integritätsfehler im Bundle: {bundle / name}')
    return json.loads((bundle / 'page.json').read_text(encoding='utf-8'))
