"""Read-only acceptance report for selected v4 run folders."""
import argparse
from collections import Counter
from statistics import median
from pathlib import Path
from .pipeline import read,checks,digest
from .web import _Run


def summarize(run):
    data=read(run/'document.json'); counts=Counter(); stages=Counter(); hints=Counter(); delta=Counter(); calls=[]; pages=[]; issues=[]
    reviewer=_Run(run)
    for page in sorted(run.glob('p[0-9]*')):
        if not page.is_dir(): continue
        state=read(page/'status.json'); counts[state['status']]+=1
        row={'page':state['physical'],'state':state['status'],'seconds':state.get('seconds')}
        for folder in page.iterdir():
            if not folder.is_dir(): continue
            if '.failed-' in folder.name: stages['failed_attempt']+=1
            if folder.name in ('draft','alternative','crop') or any(folder.name.startswith(s+'.failed-') for s in ('draft','alternative','crop')):
                if (folder/'record.json').exists():
                    record=read(folder/'record.json'); calls.append(record); stages[folder.name.split('.')[0]]+=1
            if (folder/'_manifest.json').is_file() and read(folder/'_manifest.json')!=checks(folder): issues.append(str(folder))
        base=page/'control/result.json'; alt=page/'alternate-control/result.json'
        if base.is_file():
            src=read(base); h=Counter(x['type'] for x in src['hints']); hints.update(h); row['hints']=sum(h.values())
            b,_=reviewer.snapshot(page.name); row['reviewable']=b['reviewable']; row['approvals']=sum(n['approved'] for n in b['nodes']); row['history']=len(b['history'])
            if alt.is_file():
                a=Counter(x['type'] for x in read(alt)['hints']); row['alternate_hints']=sum(a.values()); delta.update({'fewer' if sum(a.values())<sum(h.values()) else 'more' if sum(a.values())>sum(h.values()) else 'same':1})
        pages.append(row)
    return dict(document=data['pdf'],counts=dict(counts),stages=dict(stages),hints=dict(hints),alternative_delta=dict(delta),pages=pages,issues=issues,original_hash_ok=digest(Path(data['pdf']))==data['document_id'],http_seconds=sum(x['seconds'] for x in calls),rss_max=max((x['after']['rss_bytes'] for x in calls),default=None),gpu_max=max((x['after']['gpu_used_mib'] for x in calls if x['after']['gpu_used_mib'] is not None),default=None),stage_seconds=sum(x['seconds'] or 0 for x in pages))

if __name__=='__main__':
    import json
    p=argparse.ArgumentParser();p.add_argument('run',type=Path,nargs='+');a=p.parse_args()
    for r in a.run: print(json.dumps(summarize(r.resolve()),ensure_ascii=False))
