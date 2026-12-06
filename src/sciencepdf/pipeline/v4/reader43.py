"""Local read-only records; no indexing, export, decisions or text execution."""
from hashlib import sha256
from .web import _Run

def records(run,page):
    obj=_Run(run); snap,_=obj.snapshot(page);from .pipeline import read
    if not snap['reviewable']:raise ValueError('unbound page')
    ctrl=read(obj.path/page/'control/result.json');version=obj.document['version'];doc=obj.document['document_id']
    for n in snap['nodes']:
        text=n['text'];h=sha256(text.encode()).hexdigest();yield dict(identity=(doc,version,ctrl['page_ref']['physical'],n['id'],h,n['revision']),text=text,kind=n['kind'],parent=next(i['parent_id'] for i in ctrl['nodes'] if i['id']==n['id']),page_ref=ctrl['page_ref'],approved=n['approved'],draft_hash=snap['draft_sha256'],page_hints=ctrl['hints'],node_hints=[x for x in ctrl['hints'] if x.get('node_id')==n['id']])
