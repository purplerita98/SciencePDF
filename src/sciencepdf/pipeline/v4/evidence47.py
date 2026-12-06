"""Conservative proposal screening. This module cannot publish corrections or approvals."""
import hashlib,json,re,unicodedata
from pathlib import Path

DISPLAY=re.compile(r'\$\$(.*?)\$\$',re.S)
RISKS={'label':'label_binding','arrow':'operator','operator':'operator','operator_layout':'operator','symbol':'symbol','script':'exponent_index','table':'table_structure_cells','list_label':'layout_order','layout':'layout_order','figure':'missing_content','addition':'missing_content','typography':'typography'}

def digest(x):return hashlib.sha256(x).hexdigest()
def canonical(x):return json.dumps(x,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()

def bind_span(text,old,start=None):
    if not old:raise ValueError('Empty anchor')
    if start is None:
        start=text.find(old)
        if start<0 or text.find(old,start+1)>=0:raise ValueError('Span not unique')
    if not 0<=start or text[start:start+len(old)]!=old:raise ValueError('Span no longer matches')
    return [start,start+len(old)]

def signature(s):
    s=unicodedata.normalize('NFKC',s)
    return (bool(re.search(r'\\(?:pm|mp)\b|[±∓]',s)),s.count('='))

def label_fit(lines,source):
    if not lines or not source:return 'unknown'
    pm,n=signature(source)
    if n and len(lines)==1 and signature(lines[0])[1] and signature(lines[0])[0]!=pm:return 'conflict'
    return 'unknown'

def label_geometry(source,ctrl,before,after):
    m=re.search(r'\((\d+\.\d+)\)\s*$',after)
    if not m:return dict(status='unknown')
    matching=[e for e in ctrl['equation_tag_evidence'] if e['tag']==m[1]]
    if len(matching)!=1:return dict(status='unknown',label=m[1])
    ident=matching[0]['source_block_id']; line=next(b['text'] for b in source['blocks'] if b['id']==ident)
    box=next((g['bbox'] for g in ctrl['geometry'] if g['block_id']==ident),None)
    line=re.sub(r'\(\d+\.\d+\)\s*$','',line)
    return dict(status=label_fit(DISPLAY.findall(before),line) if box else 'unknown',label=m[1],source_block=ident,source_line=line,label_line_box=box,method='unique native label-line + mutually exclusive +/- signature; non-conflicts do not prove binding')

def gate(kind,visual,model_readings,wanted,*,geometry='unknown',normalizes=False,layout_crossed=False):
    flags=[]
    if geometry=='conflict':flags.append('native_label_line_conflict')
    if visual=='contradicts':flags.append('original_visual_conflict')
    if normalizes:flags.append('not_a_print_faithful_change')
    if layout_crossed:flags.append('caption_or_subtitle_crossed')
    hard=bool(flags)
    disagree=any(v!=wanted for v in model_readings)
    if disagree:flags.append('model_disagrees_same_source_not_independent')
    if visual!='fits':flags.append('missing_positive_visual_confirmation')
    if kind=='label' and geometry=='unknown':flags.append('automatic_label_binding_not_proven')
    return dict(status='blocked' if hard else 'open' if visual!='fits' or disagree else 'review_candidate',flags=flags)

def proposal(page_dir,old,new,kind,region,visual,*,models=(),wanted=None,evidence=(),uncertainty='',offset=None,normalizes=False,layout_crossed=False):
    def read(p):return json.loads(p.read_bytes())
    doc=read(page_dir.parent/'document.json');source=read(page_dir/'source/page.json');ctrl=read(page_dir/'control/result.json');raw=(page_dir/'draft/page.md').read_bytes();text=raw.decode();image=digest((page_dir/'source/page.png').read_bytes());ref=ctrl['page_ref'];mdsha=digest(raw)
    if not ctrl['render_bound'] or ref['document_sha256']!=doc['document_id'] or source['document']['sha256']!=doc['document_id'] or ref['render_sha256']!=image or ref['physical']!=int(page_dir.name[1:]) or ctrl['draft_sha256']!=mdsha:raise ValueError('Invalid original binding')
    span=bind_span(text,old,offset);geo=label_geometry(source,ctrl,old,new) if kind=='label' else {}
    v=dict(document_id=doc['document_id'],version=doc['version'],physical=ref['physical'],render_sha256=image,original_sha256=mdsha,span=span,before=old,after=new,kind=kind,risk=RISKS[kind],region=region,evidence=list(evidence),visual=visual,model_readings=list(models),proposed_reading=wanted,uncertainty=uncertainty,geometry=geo,**gate(kind,visual['verdict'],[x['reading'] for x in models],wanted,geometry=geo.get('status','unknown'),normalizes=normalizes,layout_crossed=layout_crossed))
    v['id']=digest(canonical(v));return v
