"""Human review attestations stored separately from immutable extraction bundles.

A review decision records a human assertion; this module does not independently
verify its mathematical or visual correctness.
"""
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from sciencepdf.extraction.core import export, store

REVIEW_SCHEMA = 1
STATUSES = {'approved', 'corrected', 'rejected', 'pending'}
MAX_CONTENT = 100_000
MAX_NOTE = 8_000


def now_utc():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def open_bundle(bundle):
    bundle = Path(bundle).resolve(strict=True)
    page_data = store.cache(bundle)
    if not isinstance(page_data, dict) or not isinstance(page_data.get('blocks'), list):
        raise ValueError('Ungültiger page.json-Datensatz')
    if store.digest(bundle / 'page.png') != page_data['page']['render']['sha256']:
        raise ValueError('Render-Hash stimmt nicht mit page.json überein')
    block_ids = [b['id'] for b in page_data['blocks']]
    if len(block_ids) != len(set(block_ids)):
        raise ValueError('Doppelte Block-IDs in page.json')
    return bundle, page_data


def binding(bundle, data):
    return {
        'bundle_id': data['bundle_id'],
        'document_sha256': data['document']['sha256'],
        'physical': data['page']['physical'],
        'render_sha256': data['page']['render']['sha256'],
        'page_json_sha256': store.digest(bundle / 'page.json'),
    }


def ensure_review_root_outside_bundle(bundle, review_root):
    root = Path(review_root).resolve()
    if root == bundle or root.is_relative_to(bundle):
        raise ValueError('Review-Verzeichnis darf nicht im Extraktions-Bundle liegen')
    return root


def review_path(review_root, source):
    sha = source['document_sha256']
    bundle_id = source['bundle_id']
    if any(len(v) != 64 or any(c not in '0123456789abcdef' for c in v)
           for v in (sha, bundle_id)):
        raise ValueError('Ungültiger Quellbezeichner')
    physical = source['physical']
    if type(physical) is not int or physical < 1:
        raise ValueError('Ungültige physische Seite')
    return Path(review_root).resolve() / sha / f'p{physical:06d}' / f'{bundle_id}.review.json'


def fresh_state(source):
    return dict(schema=REVIEW_SCHEMA, binding=source, revision=0,
                decisions={}, history=[], updated_utc=None)


def load_state(review_root, source, data):
    path = review_path(review_root, source)
    if not path.is_file():
        return fresh_state(source)
    obj = json.loads(path.read_text(encoding='utf-8'))
    if (not isinstance(obj, dict) or obj.get('schema') != REVIEW_SCHEMA
            or obj.get('binding') != source or type(obj.get('revision')) is not int
            or obj['revision'] < 0 or not isinstance(obj.get('decisions'), dict)
            or not isinstance(obj.get('history'), list)):
        raise ValueError('Review-Datei passt nicht zur unveränderlichen PDF-Quelle')
    by_id = {b['id']: b for b in data['blocks']}
    for block_id, row in obj['decisions'].items():
        if (block_id not in by_id or not isinstance(row, dict)
                or row.get('block_sha256') != store.key(by_id[block_id])
                or row.get('status') not in STATUSES):
            raise ValueError(f'Review-Eintrag nicht mehr gültig: {block_id}')
    return obj


def _valid_string(value, label, maximum, *, empty=False):
    if not isinstance(value, str) or len(value) > maximum or (not empty and not value.strip()):
        raise ValueError(f'Ungültiges Feld: {label}')
    if '\x00' in value:
        raise ValueError(f'NUL-Zeichen in {label}')
    return value


def atomic_json(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = None
    try:
        with tempfile.NamedTemporaryFile('w', encoding='utf-8', newline='\n',
                                         dir=path.parent, prefix='.review-', suffix='.tmp',
                                         delete=False) as output:
            handle = Path(output.name)
            output.write(store.encode(obj))
            output.flush()
            os.fsync(output.fileno())
        os.replace(handle, path)
    finally:
        if handle is not None:
            handle.unlink(missing_ok=True)


def save_decision(bundle, data, review_root, *, block_id, status, reviewer,
                  visual_confirmed, note='', corrected_content='', expected_revision):
    """Save an explicit reviewer decision; caller serializes concurrent writes."""
    ensure_review_root_outside_bundle(bundle, review_root)
    source = binding(bundle, data)
    state = load_state(review_root, source, data)
    if type(expected_revision) is not int or expected_revision != state['revision']:
        raise RuntimeError('Review wurde zwischenzeitlich geändert; bitte neu laden')
    blocks = {b['id']: b for b in data['blocks']}
    if block_id not in blocks:
        raise ValueError('Unbekannte Block-ID')
    if status not in STATUSES:
        raise ValueError('Unbekannter Review-Status')
    reviewer = _valid_string(reviewer, 'reviewer', 120).strip()
    note = _valid_string(note, 'note', MAX_NOTE, empty=True)
    corrected_content = _valid_string(corrected_content, 'corrected_content', MAX_CONTENT, empty=True)
    if type(visual_confirmed) is not bool or (status in ('approved', 'corrected') and not visual_confirmed):
        raise ValueError('Freigabe erfordert eine ausdrückliche visuelle Bestätigung')
    original = export.content(blocks[block_id])
    if status == 'corrected' and (not corrected_content.strip() or corrected_content == original):
        raise ValueError('Korrektur muss einen neuen, nichtleeren Inhalt enthalten')
    if status != 'corrected' and corrected_content:
        raise ValueError('Korrekturtext ist nur bei Status corrected zulässig')
    # Empty image-region placeholders cannot be approved as knowledge.
    if status == 'approved' and blocks[block_id]['kind'] == 'image_region':
        raise ValueError('Bildregion benötigt eine geprüfte Beschreibung (corrected)')
    timestamp = now_utc()
    record = dict(block_sha256=store.key(blocks[block_id]), status=status,
                  reviewer=reviewer, reviewed_at=timestamp,
                  visual_confirmed=visual_confirmed,
                  note=note, corrected_content=corrected_content)
    state['decisions'][block_id] = record
    state['revision'] += 1
    state['updated_utc'] = timestamp
    state['history'].append(dict(revision=state['revision'], block_id=block_id, **record))
    atomic_json(review_path(review_root, source), state)
    return state


def verified_rows(bundle, data, review_root):
    """Return only human-approved knowledge with original source and review provenance."""
    state = load_state(review_root, binding(bundle, data), data)
    for block in data['blocks']:
        decision = state['decisions'].get(block['id'])
        if not decision or decision['status'] not in ('approved', 'corrected'):
            continue
        if decision.get('visual_confirmed') is not True:
            continue
        if block['kind'] == 'image_region' and decision['status'] != 'corrected':
            continue
        original = export.content(block)
        text = decision['corrected_content'] if decision['status'] == 'corrected' else original
        page = data['page']
        source = dict(document_sha256=data['document']['sha256'], physical=page['physical'],
                      printed=page['printed'], uri=page['uri'], bbox=block['bbox'],
                      coordinate_space=block['coordinate_space'],
                      render_sha256=page['render']['sha256'])
        yield dict(id=f"{data['bundle_id']}:{block['id']}", text=text, source=source,
                   kind=block['kind'], method=block['method'], origin=block['origin'],
                   warnings=block['warnings'],
                   verification=dict(machine=block['verification']['machine'], visual=True,
                                     review_status=decision['status'], reviewed_at=decision['reviewed_at'],
                                     reviewer=decision['reviewer'],
                                     attestation='human_visual_comparison',
                                     original_block_sha256=decision['block_sha256'],
                                     review_revision=state['revision']))


def verified_jsonl(bundle, data, review_root):
    return ''.join(json.dumps(row, ensure_ascii=False, allow_nan=False) + '\n'
                   for row in verified_rows(bundle, data, review_root))


def export_file(bundle, data, review_root, target):
    """Explicit export outside the immutable source bundle."""
    target = Path(target).resolve()
    if target == bundle or target.is_relative_to(bundle):
        raise ValueError('Export darf das Extraktions-Bundle nicht verändern')
    if target == review_path(review_root, binding(bundle, data)):
        raise ValueError('Export darf nicht die Review-Datei überschreiben')
    parent = target.parent
    parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with tempfile.NamedTemporaryFile('w', encoding='utf-8', newline='\n',
                                         dir=parent, prefix='.verified-', delete=False) as out:
            temp = Path(out.name)
            out.write(verified_jsonl(bundle, data, review_root))
            out.flush()
            os.fsync(out.fileno())
        os.replace(temp, target)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
    return target


def normalized_box(block, page):
    """Approximate overlays; do not use overlays as proof of correct extraction."""
    box = block['bbox']
    if len(box) != 4:
        return None
    space = block['coordinate_space']
    if space == 'render_normalized':
        values = [float(v) for v in box]
    elif space == 'render_px':
        w, h = page['render']['size_px']
        if w <= 0 or h <= 0:
            return None
        values = [float(box[0]) / w, float(box[1]) / h,
                  float(box[2]) / w, float(box[3]) / h]
    elif space == 'pdfplumber_pt':
        # pdfplumber top-origin rectangles use point coordinates, the PNG is CropBox.
        # Rotated pages need a separate verified transform and are left unmarked.
        if page.get('rotation') not in (0, None, 360):
            return None
        x0, y0, x1, y1 = page['cropbox']
        if x1 <= x0 or y1 <= y0:
            return None
        values = [(float(box[0])-x0)/(x1-x0), (float(box[1])-y0)/(y1-y0),
                  (float(box[2])-x0)/(x1-x0), (float(box[3])-y0)/(y1-y0)]
    else:
        return None
    if values[0] >= values[2] or values[1] >= values[3]:
        return None
    clipped = [max(0., min(1., v)) for v in values]
    if clipped[0] >= clipped[2] or clipped[1] >= clipped[3]:
        return None
    return clipped


def ui_state(bundle, data, review_root):
    current = load_state(review_root, binding(bundle, data), data)
    blocks = []
    for block in data['blocks']:
        blocks.append(dict(id=block['id'], kind=block['kind'], method=block['method'],
                           origin=block['origin'], bbox=block['bbox'],
                           coordinate_space=block['coordinate_space'],
                           overlay=normalized_box(block, data['page']),
                           text=export.content(block), warnings=block['warnings'],
                           decision=current['decisions'].get(block['id'])))
    return dict(page=dict(physical=data['page']['physical'], uri=data['page']['uri'],
                          render=data['page']['render'], rotation=data['page'].get('rotation'),
                          warnings=data['page']['warnings'], bundle_id=data['bundle_id'],
                          document_sha256=data['document']['sha256']),
                blocks=blocks, revision=current['revision'], updated_utc=current['updated_utc'])
