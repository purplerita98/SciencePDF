"""Conservative additive region proposals; legacy provenance is never edited."""
import math
import re
from statistics import median
import pdfplumber
from sciencepdf.extraction.core.store import digest, key
from sciencepdf.review.core.review import normalized_box
from legacy.v3.sciencepdf_v3 import mathregions as old

TAG=re.compile(r'\(\d+\.\d+\)\s*[,.;]?\s*$')
PROSE=re.compile(r'[a-zA-Z]{4,}')
MATHFONT=re.compile(r'CMMI|CMSY|CMEX|Math|Symbol|STIX',re.I)

def union(boxes):
    return [min(b[0] for b in boxes),min(b[1] for b in boxes),max(b[2] for b in boxes),max(b[3] for b in boxes)]

def intersection(a,b):
    return max(0,min(a[2],b[2])-max(a[0],b[0]))*max(0,min(a[3],b[3])-max(a[1],b[1]))

def region(kind,box,blocks,binding,size,pad=3,**extra):
    box=[math.floor(box[0]),math.floor(box[1]),math.ceil(box[2]),math.ceil(box[3])]
    crop=[max(0,box[0]-pad),max(0,box[1]-pad),min(size[0],box[2]+pad),min(size[1],box[3]+pad)]
    ids=[b['id'] for b in blocks]
    payload=dict(kind=kind,bbox=box,crop_bbox=crop,coordinate_space='render_px',source_block_ids=ids,
                 source_sha256=key(blocks),page_ref=binding,**extra)
    return dict(payload,id='v33-'+key(payload),visual_verified=False)

def detects_inline(data,binding,boxes):
    page=data['page']; w,h=page['render']['size_px']; a,t,c,z=page['cropbox']; dx=w/(c-a); dy=h/(z-t)
    if page['rotation']!=0: return []
    source=data['document']['path']
    if digest(__import__('pathlib').Path(source))!=binding['document_sha256']:
        raise ValueError('original PDF altered')
    with pdfplumber.open(source) as pdf:
        chars=pdf.pages[page['physical']-1].chars
    glyphs=[]
    for ch in chars:
        if not ch['upright'] or not (a<=ch['x0']<c and t<=ch['top']<z): continue
        x=[(ch['x0']-a)*dx,(ch['top']-t)*dy,(ch['x1']-a)*dx,(ch['bottom']-t)*dy]
        glyphs.append((x,MATHFONT.search(ch['fontname']) is not None,ch['text']))
    results=[]
    for block,bb in boxes:
        if not PROSE.search(block['text']): continue
        band=[g for g in glyphs if g[0][2]>bb[0] and g[0][0]<bb[2]+42*dx and g[0][1]>=bb[1]-12*dy and g[0][3]<=bb[3]+6*dy]
        seeds=sorted((g for g in band if g[1] and g[2].strip() and intersection(g[0],[bb[0]-2*dx,bb[1]-7*dy,bb[2]+42*dx,bb[3]+2*dy])),key=lambda g:g[0][0])
        clusters=[]
        for g in seeds:
            if not clusters or g[0][0]-max(x[0][2] for x in clusters[-1])>10*dx: clusters.append([])
            clusters[-1].append(g)
        for cluster in clusters:
            if len(cluster)<2: continue
            crop=union([g[0] for g in cluster]);
            # Attach punctuation, equality and numerics between math glyphs, plus nearby limits.
            mathish=[g for g in band if g[0][0]>=crop[0]-3*dx and g[0][2]<=crop[2]+5*dx and
                     (g[1] or re.fullmatch(r'[\d=+().,\-]+',g[2]))]
            if mathish: crop=union([crop]+[g[0] for g in mathish])
            related=[b for b,bx in boxes if b is block or intersection(bx,crop)>min(18*dx*dy, .12*(bx[2]-bx[0])*(bx[3]-bx[1])) and not PROSE.search(b['text'])]
            results.append(region('inline',crop,related,binding,(w,h),pad=2,method='pdf-math-font',warnings=['inline_boundary_uncertain']))
    return results

def detect(data,binding,inline=True):
    page=data['page']; w,h=page['render']['size_px']; scale=page['render']['dpi']/72
    blocks={b['id']:b for b in data['blocks']}
    boxes=[]
    for b in blocks.values():
        box=normalized_box(b,page) if b['kind']=='text' else None
        if box: boxes.append((b,[box[0]*w,box[1]*h,box[2]*w,box[3]*h]))
    bybox={b['id']:box for b,box in boxes}
    base=old.detect(data,binding); displays=[]
    claimed={i for r in base for i in r['source_block_ids']}
    for b,box in boxes:
        if b['id'] in claimed or PROSE.search(b['text']): continue
        if not (re.search(r'[∼≈≠]',b['text']) and TAG.search(b['text'])): continue
        ids=[x['id'] for x,v in boxes if x['id'] not in claimed and not PROSE.search(x['text']) and
             min(v[2],box[2])>max(v[0],box[0]) and max(v[1]-box[3],box[1]-v[3],0)<=8*scale]
        if ids:
            base.append(dict(source_block_ids=ids,bbox=union([bybox[i] for i in ids]),added=True)); claimed.update(ids)
    for r in base:
        ids=r['source_block_ids']; box=r['bbox']; members=[blocks[i] for i in ids]
        same=[]
        for b,v in boxes:
            if b['id'] not in claimed and TAG.fullmatch(b['text'].strip()) and abs((v[1]+v[3]-box[1]-box[3])/2)<5*scale and v[0]>=box[2]:
                same.append((b,v))
        if len(same)==1:
            b,v=same[0]; members.append(b); claimed.add(b['id']); box=union([box,v])
        displays.append(region('display',box,members,binding,(w,h),pad=round(2*scale),method='native-geometry',warnings=[]))
    displays.sort(key=lambda r:(r['bbox'][1],r['bbox'][0]))
    for i,row in enumerate(displays):
        for b,v in boxes:
            if b['id'] in row['source_block_ids']: continue
            a=row['crop_bbox']; overlap=intersection(a,v)
            if overlap>10*scale**2:
                row['warnings'].append('foreign_block_intersects_crop'); break
        if any(intersection(row['crop_bbox'],other['crop_bbox'])>15*scale**2 for j,other in enumerate(displays) if i!=j):
            row['warnings'].append('overlapping_display_crops')
        if any(x in (0,w,h) for x in row['crop_bbox']): row['warnings'].append('crop_touches_page_edge')
    derivations=[]; run=[]
    for i,row in enumerate(displays):
        if i:
            prev=displays[i-1]; a=prev['bbox']; b=row['bbox']
            first=blocks[row['source_block_ids'][0]]['text'].lstrip()
            continuation=first.startswith(('=','+','−')) or any(blocks[k]['text'].lstrip().startswith('=') for k in row['source_block_ids'])
            if continuation and -3*scale<=b[1]-a[3]<=10*scale and min(a[2],b[2])-max(a[0],b[0])>30*scale:
                if not run: run.append(prev)
                run.append(row); continue
        if run: derivations.append(run); run=[]
    if run: derivations.append(run)
    extra=[region('derivation',union([s['bbox'] for s in rs]),[blocks[k] for k in dict.fromkeys(i for s in rs for i in s['source_block_ids'])],binding,(w,h),
                  method='aligned-continuation',warnings=['check_row_boundaries_and_equation_tag'],children=[s['id'] for s in rs]) for rs in derivations]
    if inline: extra.extend(detects_inline(data,binding,boxes))
    return displays+extra
