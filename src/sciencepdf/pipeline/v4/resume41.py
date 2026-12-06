"""Isolated two-process crash/restart harness; recorded evidence only, no network."""
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace as NS
import os,sys,subprocess,json
from . import pipeline as pl,web

def change(run,action):
    review=web._Run(run);snap,_=review.snapshot('p000009');node=next(n for n in snap['nodes'] if n['text'].strip());d=dict(action=action,node_id=node['id'],node_sha256=node['node_sha256'],draft_sha256=snap['draft_sha256'],revision=node['revision']);
    if action=='correct':d['text']='ISOLATED TEST FIXTURE - NOT KNOWLEDGE'
    review.decide('p000009',d)

def child(root,phase):
    old=next(pl.WORK.glob('b43*/dd58*/document.json')).parent; pdf=Path(pl.read(old/'document.json')['pdf']);proc=NS(info={'name':'llama-server.exe'},pid=os.getpid(),net_connections=lambda:[NS(status='LISTEN',laddr=NS(port=8085))]);orig=pl.record
    def source(pdf,n,folder,dpi):
        s=old/f'p{n:06}'/'source';return s,pl.read(s/'page.json'),None
    def record(out,image,config,server,pid,ref):
        n=ref['physical'];hist=pl.read(old/f'p{n:06}'/'draft/record.json');assert hist['image_sha256']==pl.digest(image)
        if phase=='interrupt' and n==10:
            change(out.parents[1],'correct');(out/'partial.txt').write_text('unpublished test step');os._exit(73)
        with patch.object(pl.pepper,'api',return_value=hist['reply']):orig(out,image,config,server,pid,ref)
    with patch.object(pl,'identity',return_value={'transport':'isolated fixture'}),patch('psutil.process_iter',return_value=[proc]),patch.object(pl,'record',record),patch.object(pl,'process',source),patch.object(pl.pepper,'memory',return_value=None):
        failed,_=pl.do_import(pdf,'9-10',workspace=root);assert failed==0

def main(name):
    if not name.isidentifier():raise ValueError('fresh run name required')
    root=pl.WORK/name;root.mkdir();cmd=[sys.executable,'-X','utf8','-B','-m','sciencepdf.pipeline.v4.resume41',name];assert subprocess.run(cmd+['interrupt']).returncode==73
    run=next(root.glob('*/*/document.json')).parent;p=run/'p000009';q=run/'p000010';assert pl.read(p/'status.json')['status']!='failed' and not (q/'draft').exists() and list(q.glob('draft.pending-*'));hashes=lambda:{k:pl.checks(v) for k,v in [('source',p/'source'),('draft',p/'draft'),('control',p/'control'),('review',run/'review'),('source10',q/'source')]};before=hashes();subprocess.run(cmd+['resume'],check=True);assert hashes()==before
    a=pl.read(p/'status.json')['steps'];b=pl.read(q/'status.json')['steps'];assert all(x[1] for x in a) and b==[['source',True],['draft',False],['control',False]]
    def export(label):
        path=web.export(run,root/label);manifest=pl.read(path/'manifest.json');assert len(manifest['pages'])==2 and all((path/x['draft']).is_file() for x in manifest['pages']);return sum(x['approved_items'] for x in manifest['pages'])
    assert export('pending')==0;change(run,'approve');assert export('test_approved')==1;frozen=pl.checks(root/'test_approved');change(run,'revoke');assert export('revoked')==0 and pl.checks(root/'test_approved')==frozen
    result=dict(interrupt_exit=73,steps9=a,steps10=b,unchanged=before,approved_items=[0,1,0],live_inferences=0);pl.atomic_json(root/'result.json',result);print(root/'result.json')
if __name__=='__main__':
    if len(sys.argv)==2:main(sys.argv[1])
    else:child(pl.WORK/sys.argv[1],sys.argv[2])
