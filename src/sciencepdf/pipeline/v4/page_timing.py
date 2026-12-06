"""Q2F page-review telemetry, separate from immutable review and Q2E evidence."""
import os
import re
import tempfile
from pathlib import Path

from . import web

SCHEMA = 'q2f-page-action-timing-1'
MAX_MS = 30 * 60 * 1000  # display receipts are also valid for 30 minutes
ACTIONS = {'approve_units', 'correct', 'map', 'insert_table_row', 'add_unit',
           'remove_unit', 'classify_unit', 'revoke'}


def validate(sample):
    if (type(sample) is not dict or set(sample) != {'active_ms', 'wall_ms'}
            or any(type(v) is not int for v in sample.values())
            or not 0 <= sample['active_ms'] <= sample['wall_ms'] <= MAX_MS):
        raise ValueError('Ungültige Prüfzeit (max. 30 Minuten je Aktion)')
    return sample.copy()


def path_for(root, run_id, page, revision):
    if not re.fullmatch('[0-9a-f]{32}', run_id) or not re.fullmatch('p[0-9]{6}', page):
        raise ValueError('Invalid timing scope')
    if type(revision) is not int or revision < 1:
        raise ValueError('Invalid timing revision')
    return Path(root) / run_id / page / f'{revision:012}.json'


def record(root, run_id, page, result, sample):
    """Call after CAS publication only. A failed sidecar must not undo a decision."""
    revision = result['revision']
    path = path_for(root, run_id, page, revision)
    for directory in [Path(root), path.parent.parent, path.parent]:
        directory.mkdir(exist_ok=True)
        if not web._plain(directory, folder=True):
            raise ValueError('Unsafe timing directory')
    row = dict(schema=SCHEMA, run=run_id, page=page, revision=revision,
               event_sha256=web._sha(web._json(result['event'])), **validate(sample))
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        try:
            stream.write(web._json(row))
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            stream.close()
            temp.unlink()
            raise
    try:
        os.link(temp, path)
    finally:
        temp.unlink()


def read(root, run_id, page, revision, event):
    """A sidecar is eligible only for the exact committed Q2F operation."""
    if not re.fullmatch('[0-9a-f]{32}', run_id) or event.get('operation') not in ACTIONS:
        return None
    path = path_for(root, run_id, page, revision)
    try:
        raw = web._read(Path(root), run_id, page, path.name, limit=4096) if web._plain(Path(root), folder=True) else None
        if raw is None:
            return None
        row = web._decode(raw)
        if (row.get('schema') == SCHEMA and row.get('run') == run_id
                and row.get('page') == page and row.get('revision') == revision
                and row.get('event_sha256') == web._sha(web._json(event))):
            return validate({k: row.get(k) for k in ('active_ms', 'wall_ms')})
    except (OSError, ValueError, AttributeError):
        pass
    return None


def confirmed_by_batch(history, timed_revisions, units, nodes):
    """Count each current verified unit once, only if all live decisions came
    from its last mapped batch. The latest batch may itself be untimed."""
    latest = {}
    for revision, event in enumerate(history, 1):
        if event.get('operation') == 'approve_units':
            for item in event['items']:
                latest[item['group_id']] = (revision, item)
    by_node = {n['id']: n for n in nodes}
    current = []
    for unit in units:
        match = latest.get(unit['group_id'])
        if unit['verification_class'] != 'verified_region' or not match:
            continue
        revision, item = match
        if revision not in timed_revisions or unit['source_at'] != item['at']:
            continue
        decisions = item['decisions']
        if (len(decisions) == unit['member_count'] and decisions
                and all(by_node.get(d['node_id'], {}).get('approval') == d for d in decisions)):
            current.append(unit['unit_id'])
    return current
