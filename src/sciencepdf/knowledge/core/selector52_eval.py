"""Offline V5.2 harness: emit packages first; score a saved package file separately."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import sys

from .selector52 import Crop, Selector, sha256

ROOT = Path(__file__).resolve().parents[4]
DEFAULT_DATASET = ROOT / 'knowledge-work/v52/dataset.json'


def read_json(path):
    return json.loads(path.read_bytes())


def select_batch(dataset, dataset_path, dataset_hash):
    corpus = dataset['corpus']
    path = ROOT / corpus['path']
    if sha256(path.read_bytes()) != corpus['sha256']:
        raise ValueError('Frozen corpus SHA-256 mismatch')
    # Extract only asset metadata, not citation IDs, case links, OCR, or answers.
    crop_fields = ('source', 'document', 'page', 'path', 'sha256')
    crops = [Crop(**{k: row[k] for k in crop_fields}, region=tuple(row['region']),
                  render_size=tuple(row['render_size']))
             for row in dataset['citations'].values() if row['type'] == 'original_crop']
    selector = Selector.from_sqlite(path, document=corpus['document'], version=corpus['version'],
                                   crops=crops, asset_root=dataset_path.parent)
    return dict(dataset_sha256=dataset_hash, corpus_sha256=corpus['sha256'],
                packages={c['id']: selector.select(c['prompt']) for c in dataset['cases']})


def identity(item):
    if item.get('type', 'indexed_node') == 'original_crop':
        return ('crop', item['source'], item['document'], item['page'], *item['region'],
                *item['render_size'], item['sha256'])
    return ('node', item['document'], item['version'], item['page'], item['node'], item['content_sha256'])


def evaluate(dataset, packages):
    cases = {c['id']: c for c in dataset['cases']}
    if packages.keys() != cases.keys():
        raise ValueError('Package/case IDs differ')
    rows, totals = {}, defaultdict(Counter)
    for case_id, case in cases.items():
        ref = case['reference']
        gold = {identity(dataset['citations'][key]): key for key in ref['citation_ids']}
        negative = ref['outcome'] == 'insufficient_evidence'
        if bool(gold) == negative:
            raise ValueError(f'Inconsistent reference citations: {case_id}')
        items = packages[case_id]['items']
        if packages[case_id]['status'] != ('selected' if items else 'insufficient_sources'):
            raise ValueError(f'Inconsistent package status: {case_id}')
        keys = set(map(identity, items))
        if len(keys) != len(items):
            raise ValueError(f'Duplicate package items: {case_id}')
        for item in items:
            if item.get('type', 'indexed_node') == 'indexed_node' and (
                item.get('trust') != 'T1' or sha256(item['text'].encode('utf-8')) != item['content_sha256']
            ):
                raise ValueError(f'Invalid text provenance: {case_id}')
        matched = keys & gold.keys()
        rows[case_id] = dict(expected=len(gold), selected=len(keys),
                             matched=sorted(gold[k] for k in matched),
                             missing=sorted(gold[k] for k in gold.keys() - keys),
                             complete=not negative and gold.keys() <= keys,
                             correct_abstention=negative and not keys)
        group = 'unsupported' if negative else case['kind']
        totals[group].update(cases=1, selected=len(keys), gold=len(gold), matched=len(matched),
                             complete=int(rows[case_id]['complete']),
                             correct_abstention=int(rows[case_id]['correct_abstention']))
    for total in totals.values():
        # Citation-ID overlap is a proxy, not a semantic precision or answer-quality claim.
        total['reference_recall'] = total['matched'] / total['gold'] if total['gold'] else None
        total['reference_overlap_fraction'] = total['matched'] / total['selected'] if total['selected'] else None
    return dict(cases=rows, totals=totals)


def historical(dataset, runs, dataset_hash):
    """Descriptive replay of saved events, never a new model execution."""
    gold_by_case = {c['id']: {identity(dataset['citations'][key])
                            for key in c['reference']['citation_ids']} for c in dataset['cases']}
    out = []
    for path in sorted(runs.glob('*/trace.jsonl')):
        req_path = path.with_name('request.json')
        if not req_path.is_file():
            continue
        req = read_json(req_path)
        if (req.get('arm') != 'C' or req.get('case') not in gold_by_case
                or req.get('dataset_sha256') != dataset_hash):
            continue
        counts, hits, contexts = Counter(), set(), set()
        for line in path.read_bytes().splitlines():
            if not line.strip():
                continue
            event = json.loads(line)
            if event.get('event') != 'tool' or event.get('name') != 'science_knowledge':
                continue
            action = event['args'].get('action')
            result = event.get('result')
            if not isinstance(result, dict):
                continue
            counts[f'{action}:{result.get("status", "unknown")}'] += 1
            hits.update(identity(item) for item in result.get('hits', []) or [])
            for item in result.get('items', []) or []:
                if 'citation' in item and not item.get('truncated', True):
                    contexts.add(identity(item['citation']))
        gold = gold_by_case[req['case']]
        out.append(dict(run=path.parent.name, case=req['case'], events=counts,
                        hits=len(hits), reference_hits=len(hits & gold),
                        full_context_nodes=len(contexts), reference_full_context_nodes=len(contexts & gold)))
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dataset', type=Path, default=DEFAULT_DATASET)
    modes = parser.add_subparsers(dest='mode', required=True)
    modes.add_parser('select')
    score = modes.add_parser('score')
    score.add_argument('packages', type=Path)
    history = modes.add_parser('history')
    history.add_argument('--runs', type=Path, default=DEFAULT_DATASET.parent / 'runs')
    args = parser.parse_args()
    raw = args.dataset.read_bytes()
    dataset, digest = json.loads(raw), sha256(raw)
    if args.mode == 'select':
        output = select_batch(dataset, args.dataset, digest)
    elif args.mode == 'score':
        batch = read_json(args.packages)
        if batch['dataset_sha256'] != digest or batch['corpus_sha256'] != dataset['corpus']['sha256']:
            raise ValueError('Package batch is from a different dataset or corpus')
        output = evaluate(dataset, batch['packages'])
    else:
        output = historical(dataset, args.runs, digest)
    # Fixed encoding/newlines so redirects can be compared byte-for-byte.
    sys.stdout.buffer.write((json.dumps(output, ensure_ascii=False, sort_keys=True, indent=2) + '\n').encode('utf-8'))


if __name__ == '__main__':
    main()
