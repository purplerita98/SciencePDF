"""Fixed queries; reference relevance is judged at physical page level."""
from pathlib import Path
from statistics import median
from time import perf_counter
from . import ROOT,read,sha,js

def evaluate(k):
    source=Path(__file__).with_name('queries.json');rows=[]
    for name,q,pages in read(source):
        t=perf_counter();r=k.search_knowledge(q,k=5);lat=(perf_counter()-t)*1000;hits=r['hits'];got={h['page'] for h in hits};rank=next((i for i,h in enumerate(hits,1) if h['page'] in pages),None);refs=0;context=0
        for h in hits:
            key=[h[x] for x in ('document','version','page','node')];rec=k.get_source(key);refs+=int(rec['source']['physical']==h['page'] and rec['source']['document_sha256']==h['document'] and sha(rec['text'].encode())==h['content_sha256'])
        if hits:
            a=hits[0];context=k.get_context([a[x] for x in ('document','version','page','node')],budget=1800)['characters']
        rows.append(dict(name=name,query=q,relevant_pages=pages,pages=[h['page'] for h in hits],rank=rank,recall_at_5=len(got&set(pages))/len(pages) if pages else None,refs_correct=refs,hits=len(hits),outside_reference=sum(h['page'] not in pages for h in hits),duplicate_node_keys=len(hits)-len({(h['page'],h['node']) for h in hits}),milliseconds=lat,context_text_characters=context,status=r['status']))
    pos=[r for r in rows if r['relevant_pages']];neg=[r for r in rows if not r['relevant_pages']]
    return dict(rows=rows,queries_sha256=sha(source.read_bytes()),positive=len(pos),negative=len(neg),hit_at_5=sum(r['rank'] is not None for r in pos),macro_page_recall_at_5=sum(r['recall_at_5'] for r in pos)/len(pos),mrr_at_5=sum(1/r['rank'] if r['rank'] else 0 for r in pos)/len(pos),negative_hits=sum(bool(r['hits']) for r in neg),refs_correct=sum(r['refs_correct'] for r in rows),hits=sum(r['hits'] for r in rows),duplicate_node_keys=sum(r['duplicate_node_keys'] for r in rows),outside_reference=sum(r['outside_reference'] for r in rows),median_ms=median(r['milliseconds'] for r in rows),max_context_text=max(r['context_text_characters'] for r in rows),bytes=k.path.stat().st_size)

def experiments():
    coop=ROOT/'v4-work/coop46';ev=ROOT/'v4-work/evidence47';changes=read(coop/'changes.json');audit=read(coop/'closing-audit.json');props=list((ev/'proposals').rglob('*.json'));valid=0
    for f in props:
        o=read(f);ident=o.pop('id');valid+=int(ident==f.stem and ident==sha(js(o).encode()))
    return dict(scope='experimental_inventory_only',indexed_as_knowledge=False,coop46=dict(pages=len(read(coop/'reference.json')),changes=len(changes),audit_entries=len(audit['correction_verdicts'])),evidence47=dict(proposals=len(props),valid_content_ids=valid,decision_events=len(list((ev/'decisions').rglob('*.json')))),note='Separate future namespace; approval and current-text indexes never consume these artifacts.')
