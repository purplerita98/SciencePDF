"""Offline glyph sidecars. Match source, never infer a bounding box from transcript alone."""
import hashlib,io,json,re,sys,time,unicodedata
from pathlib import Path
import pdfplumber
try:from . import spatial as sp
except ImportError:import spatial as sp
from sciencepdf import paths

def norm(s):return ''.join(unicodedata.normalize('NFKC',s).translate(str.maketrans({'−':'-','’':"'",'′':"'"})).split())
def pattern(body):
    s=body.strip('$ ')
    for k,v in [('geq','≥'),('leq','≤'),('ge','≥'),('le','≤'),('infty','∞'),('cdot','·'),('neq','≠'),('ne','≠')]:s=re.sub(r'\\'+k+r'(?![a-zA-Z])',v,s)
    if not re.fullmatch(r"[\w\s=+/*()|<>,.'≥≤≠∞·^_{}-]+",s):return
    s=norm(s); parts=[];i=0
    while i<len(s):
        c=s[i];i+=1
        if c in '^_':
            m=re.match(r'(?:\{([a-zA-Z0-9+-]+)\}|([a-zA-Z0-9]))',s[i:]);
            if not m or not parts:return
            parts.extend((v,c) for v in (m[1] or m[2]));i+=len(m[0]);continue
        if c in '{}':return
        parts.append((c,''))
    return parts or None

def anchored(stream,s,left,right):
    out=[]
    for m in re.finditer('(?='+re.escape(s)+')',stream):
        a=m.start();b=a+len(s);l=r=0
        while l<min(28,len(left),a) and stream[a-1-l]==left[-1-l]:l+=1
        while r<min(28,len(right),len(stream)-b) and stream[b+r]==right[r]:r+=1
        if l>=3 and r>=3 and l+r>=10:out.append((a,left[-l:],right[:r]))
    return out

def align(data,c,pg,regions):
    chars=pg.chars;items=[];text=[];crop=data['page']['cropbox'];sz=c['size_px'];sx=sz[0]/(crop[2]-crop[0]);sy=sz[1]/(crop[3]-crop[1]);glyphs=[]
    for i,g in enumerate(chars):
        val=g['text'];s='\ufffd' if '(cid:' in val else norm(val);text.append(s);items.extend([i]*len(s));box=[round((g[k]-crop[j])*scale,3) for k,j,scale in [('x0',0,sx),('top',1,sy),('x1',0,sx),('bottom',1,sy)]];glyphs.append(dict(i=i,text=val,box=box,font=g['fontname'],baseline=g['matrix'][5],size=g['size']))
    stream=''.join(text);ns={n['id']:n for n in c['nodes']};out={}
    for parent in ns.values():
        children=[ns[k] for k in parent['children'] if k in ns and ns[k]['kind']=='inline_math'];spans=list(re.finditer(r'(?<![\\$])\$(?!\$)(?:\\.|[^$])+?(?<!\\)\$(?!\$)',parent['text']))
        if not children or [m[0] for m in spans]!=[n['text'] for n in children]:continue
        for rank,(n,m) in enumerate(zip(children,spans)):
            key=n['id'];pat=pattern(m[0]);old=regions[key];context=regions[parent['id']].get('box');r=dict(kind='parent' if context else 'none',parent=parent['id'],context=context,sources=old['sources'],span=list(m.span()),ordinal=rank,expression=m[0],candidates=[]);out[key]=r
            if context:r['box']=context
            if not pat:continue
            left=norm(parent['text'][:m.start()].split('$')[-1]);right=norm(parent['text'][m.end():].split('$')[0]);value=''.join(v for v,_ in pat);strong=[];plaus=[]
            def candidate(a):
                gs=[glyphs[i] for i in items[a:a+len(pat)]]
                if len(gs)!=len(pat) or len({g['i'] for g in gs})!=len(gs):return
                main=gs[0];bs=[g['box'] for g in gs];box=[min(v[0] for v in bs),min(v[1] for v in bs),max(v[2] for v in bs),max(v[3] for v in bs)]
                if not all(0<=box[k]<=sz[k%2] for k in range(4)) or box[2]<=box[0] or box[3]<=box[1] or box[3]-box[1]>main['size']*4:return
                for (ch,level),g in zip(pat,gs):
                    dy=g['baseline']-main['baseline'];rel=g['size']/main['size'];
                    if not level and abs(dy)>1.5 or level and (rel>=.94 or (dy if level=='^' else -dy)<.7):return
                    if ch.isalpha() and not ('CMMI' in g['font'] or 'CMB' in g['font']):return
                return dict(box=box,glyphs=gs)
            for a,l,h in anchored(stream,value,left,right):
                v=candidate(a)
                if v:strong.append(dict(**v,left=l,right=h))
            if len(strong)==1:r.update(kind='glyph',box=strong[0]['box'],candidates=strong);continue
            if context and not strong:
                for hit in re.finditer(re.escape(value),stream):
                    v=candidate(hit.start());
                    if v and context[0]-1<=v['box'][0] and v['box'][2]<=context[2]+1 and context[1]-1<=v['box'][1] and v['box'][3]<=context[3]+1:plaus.append(v)
            cand=strong or plaus
            if len(cand)>1:r.update(kind='multiple',candidates=cand)
    # Never let duplicate or reordered children claim the same original glyphs.
    bad=set()
    for parent in ns.values():
        exact=[(k,out[k]['candidates'][0]['glyphs']) for k in parent['children'] if k in out and out[k]['kind']=='glyph']
        for i,(k,g) in enumerate(exact):
            for j,h in exact[i+1:]:
                if g[-1]['i']>=h[0]['i']:bad.update((k,j))
    for k in bad:
        r=out[k];r['kind']='parent' if r['context'] else 'none';r.pop('box',None);r['reason']='ordinal_conflict'
        if r['context']:r['box']=r['context']
    return out

def key(c,doc):return sp.sha(json.dumps([doc['version'],c['page_ref'],sp.sha(json.dumps(c['nodes'],sort_keys=True).encode()),sp.sha(Path(__file__).read_bytes())],sort_keys=True).encode())
DIRECTORY=paths.webui_dir()/'bindings'
def overlay(data,c,doc):
    regions=sp.mappings(data,c);f=sp.safe(DIRECTORY/(key(c,doc)+'.json'))
    if f.exists():
        v=json.loads(f.read_bytes());
        if v['page_ref']==c['page_ref'] and v['digest']==sp.sha(json.dumps(v['nodes'],sort_keys=True).encode()):regions.update(v['nodes'])
    return regions

def build(run):
    doc=json.loads((run/'document.json').read_bytes());raw=sp.safe(Path(doc['pdf'])).read_bytes();assert sp.sha(raw)==doc['document_id'];DIRECTORY.mkdir(exist_ok=True);start=time.perf_counter()
    with pdfplumber.open(io.BytesIO(raw)) as pdf:
        for folder in sorted(run.glob('p[0-9]*')):
            data,c,meta=sp.bound(run,folder.name);ref=c['page_ref'];dest=DIRECTORY/(key(c,meta)+'.json');
            if dest.exists():continue
            out=align(data,c,pdf.pages[ref['physical']-1],sp.mappings(data,c));payload=dict(method='bilateral-native-glyph-v1',page_ref=ref,version=doc['version'],nodes=out,digest=sp.sha(json.dumps(out,sort_keys=True).encode()));dest.with_suffix('.tmp').write_text(json.dumps(payload,ensure_ascii=False),encoding='utf8');dest.with_suffix('.tmp').replace(dest)
    print('seconds',time.perf_counter()-start)
if __name__=='__main__':build(Path(sys.argv[1]).resolve())
