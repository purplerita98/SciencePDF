"""Re-evaluate historic proposals; audit labels are used only at scoring time."""
from pathlib import Path
from collections import Counter
import json,re,time,sys
from .evidence47 import proposal,digest
from .pipeline import read,atomic_json,checks

COOP=Path('v4-work/coop46')
BASE=Path('v4-work/evidence47')

def page(k):
    return next(COOP.glob('live/'+('b43*' if k[0]=='W' else 'ce9*')+'/*/p%06d'%int(k[1:])))

def excerpt(path,needle):
    r=read(path)
    if not r['success'] or r['text'].count(needle)!=1:raise ValueError('Counter-reading not uniquely supported')
    return dict(record=str(path),record_sha256=digest(path.read_bytes()),image_sha256=r['image_sha256'],reading=needle,text_excerpt=needle)

def replay():
    start=time.perf_counter();proposals=[]
    # W81 visual reading of oblique divisor strokes, not mathematical normalization.
    for i,e in enumerate(read(COOP/'changes.json')):
        k=e['page'];pg=page(k);old=e['before'];new=e['after'];mods=[];wanted=None;normal=k=='W81' and r'\setminus' in old and r'\mid' in new
        region=e['region'];layout=False
        if e['type']=='table':
            text=(pg/'draft/page.md').read_text(encoding='utf8');suffix=text.split(old,1)[1]
            layout=bool(re.match(r'\s*\((?:implies|if and only if)\)',suffix,re.I) and '|' in new)
        if e['type']=='arrow':
            mods=[excerpt(pg/'draft/record.json',old),excerpt(COOP/k/'Ccrop/record.json',old)];wanted=new
        ev=[dict(role='original',file=str(pg/'source/page.png'),sha256=digest((pg/'source/page.png').read_bytes()))]
        for model in mods:
            ev.append(dict(role='pepper',file=model['record'],sha256=model['record_sha256']))
        v=proposal(pg,old,new,e['type'],region,dict(verdict=None if mods else 'fits',note='Originale agentengestützt nachgelesen; Modellwiderspruch nicht aufgelöst.' if mods else e['evidence']),models=mods,wanted=wanted,evidence=ev,uncertainty='Agent evidence; not an independent or human attestation.',normalizes=normal,layout_crossed=layout)
        proposals.append(v)
    truth=read(COOP/'closing-audit.json')['correction_verdicts'];rows=[]
    for i,(v,t) in enumerate(zip(proposals,truth,strict=True)):
        adverse=t['verdict'] in {'introduced_error','not_source_exact','qualified_improvement'}
        rows.append(dict(index=i,expected=t['verdict'],status=v['status'],flags=v['flags'],problem=adverse,stopped=v['status']!='review_candidate',id=v['id']))
        directory=BASE/'proposals'/v['document_id']/v['version']/f"p{v['physical']:06}";directory.mkdir(parents=True,exist_ok=True)
        f=directory/(v['id']+'.json');
        if not f.exists():atomic_json(f,v)
        elif read(f)!=v:raise ValueError('Existing proposal differs')
    counts=Counter((r['problem'],r['stopped']) for r in rows)
    result=dict(seconds=time.perf_counter()-start,rows=rows,tp=counts[True,True],fn=counts[True,False],fp=counts[False,True],tn=counts[False,False]);atomic_json(BASE/'regression.json',result);print({k:v for k,v in result.items() if k!='rows'});print([(i,p['status'],p['flags']) for i,p in enumerate(proposals) if p['status']!='review_candidate'])
if __name__=='__main__':replay()
