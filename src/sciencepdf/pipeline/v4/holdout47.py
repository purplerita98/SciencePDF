"""Controlled mutations of three visually preselected W83 positions."""
from pathlib import Path
from time import perf_counter
from .pipeline import read,atomic_json
from .evidence47 import proposal,digest
from .replay47 import excerpt

def main():
    start=perf_counter();root=Path('v4-work/evidence47');page=next(root.glob('live/*/*/p000083'));records=[page/'draft/record.json',root/'W83-counter/record.json'];ref=read(root/'holdout-reference.json');rows=[]
    for i,(old,new,needle,kind) in enumerate([(r'n \ge 1','n > 1',r'n \ge 1','operator'),(r'1\le m\le n','1<m'+r'\le n',r'1 \le m \le n','operator'),('x^m '+r'\qquad','x^n '+r'\qquad','x^m '+r'\qquad','script')]):
        actual=[excerpt(records[0],old),excerpt(records[1],needle)];actual[1]['reading']=old
        row=proposal(page,old,new,kind,ref['items'][i]['region'],dict(verdict='contradicts',note='Originalbild: '+ref['items'][i]['printed']),models=actual,wanted=new,evidence=[dict(role='original',file=str(page/'source/page.png'),sha256=digest((page/'source/page.png').read_bytes()))],uncertainty='Agent reference, not human checked; synthetic mutation.');rows.append(row)
    from .evidence47 import gate
    controls=[gate('operator','fits',[s,s],s)['status'] for s in ('≥','≤','x^m')]
    assert controls==['review_candidate']*3
    rec=read(records[1]);sections=rec['text'].split('REGION ');matches=[int(s.split()[0]) for s in sections[1:] if 'x^m' in s];assert matches==[2];assert all(r['status']=='blocked' for r in rows)
    for row in rows:
        dest=root/'proposals'/row['document_id']/row['version']/'p000083'/f"{row['id']}.json";dest.parent.mkdir(parents=True,exist_ok=True)
        if not dest.exists():atomic_json(dest,row)
        elif read(dest)!=row:raise ValueError('Proposal differs')
    atomic_json(root/'holdout.json',dict(test='controlled positive mutations',rows=rows,gate_controls=controls,correct_region=2,returned_regions=matches,decision_seconds=perf_counter()-start));print('3/3 blocked; contact region 2/3 selected by response segmentation, not a coordinate claim')
if __name__=='__main__':main()
