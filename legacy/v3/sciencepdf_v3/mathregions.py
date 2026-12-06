"""Independent math regions, never review attestations."""
import ast
import base64
import hashlib
import io
import math
import os
import re
import tempfile
from pathlib import Path
from threading import Lock

from PIL import Image
from sciencepdf.extraction.core.store import key, digest, encode
from sciencepdf.review.core.review import normalized_box
from . import preflight

MARK = re.compile(r'[=∑∫√≥≤±−^_]|\(cid:\d+\)')
MATH_RENDER_LOCK = Lock()
WORDS = re.compile(r'[A-Za-z]{4,}')
COMMANDS = set('frac dfrac tfrac sqrt sum prod int lim infty ge geq le leq neq pm mp cdot times div ldots cdots dots left right big Big bigg Bigg lbrace rbrace langle rangle mid vert alpha beta gamma delta pi theta phi lambda sigma Omega mathrm mathbf mathit text quad qquad tag'.split())


def detect(data, binding):
    page=data['page']; width,height=page['render']['size_px']
    nodes=[]
    for b in data['blocks']:
        if b['kind']!='text': continue
        box=normalized_box(b,page)
        if not box: continue
        text=b['text'].strip()
        if WORDS.search(text): continue  # Do not absorb prose lines.
        nodes.append((b,[box[0]*width,box[1]*height,box[2]*width,box[3]*height],text))
    scale=page['render'].get('dpi',180)/72
    regions=[]; taken=set()
    anchors=[i for i,(_,_,t) in enumerate(nodes) if '=' in t or any(x in t for x in '∑∫')]
    for i in anchors:
        if i in taken: continue
        _,anchor,_=nodes[i]; group={i}
        for j,(_,b,t) in enumerate(nodes):
            if j==i or j in taken: continue
            if j in anchors and abs(b[1]-anchor[1])>3*scale: continue
            if not (MARK.search(t) or len(t)<=25): continue
            xgap=max(anchor[0]-b[2],b[0]-anchor[2],0)/scale
            ygap=max(anchor[1]-b[3],b[1]-anchor[3],0)/scale
            if xgap<=25 and ygap<=9 and abs((b[1]+b[3]-anchor[1]-anchor[3])/2)<=21*scale:
                group.add(j)
        taken.update(group)
        members=[nodes[j] for j in sorted(group)]
        boxes=[b for _,b,_ in members]
        union=[math.floor(min(b[0] for b in boxes)),math.floor(min(b[1] for b in boxes)),math.ceil(max(b[2] for b in boxes)),math.ceil(max(b[3] for b in boxes))]
        pad=math.ceil(2*scale)
        crop=[max(0,union[0]-pad),max(0,union[1]-pad),min(width,union[2]+pad),min(height,union[3]+pad)]
        payload=dict(source_block_ids=[b['id'] for b,_,_ in members],bbox=union,crop_bbox=crop,coordinate_space='render_px',
                     page_ref=dict(binding,uri=page['uri']),source_sha256=key([b for b,_,_ in members]))
        regions.append(dict(payload,id='m-'+key(payload),status='detected',visual_verified=False))
    return regions


def parse(raw, region_id):
    obj=preflight.parse_json(raw)
    if (not isinstance(obj,dict) or set(obj)!={'region_id','latex'} or obj['region_id']!=region_id or
            not isinstance(obj['latex'],str) or not 0<len(obj['latex'])<=600 or not obj['latex'].strip()):
        raise ValueError('Ungültige Modellantwort oder Regionsbindung')
    return obj['latex']


def syntax(latex):
    if (not latex or len(latex)>600 or any(ord(c)<32 or c in '$%&#<>\x7f' or 0xD800<=ord(c)<=0xDFFF for c in latex)
            or re.search(r'\\(?:[^a-zA-Z,;! :{}|]|$)',latex)):
        return 'invalid',None
    depth=0
    stripped=re.sub(r'\\[{}]','',latex)
    for c in stripped:
        depth+=(c=='{')-(c=='}')
        if not 0<=depth<=24: return 'invalid',None
    if depth: return 'invalid',None
    if set(re.findall(r'\\([A-Za-z]+)',latex))-COMMANDS: return 'invalid',None
    if re.search(r'\\(?:dfrac|tfrac|frac)\b(?!\s*\{)',latex): return 'invalid',None
    # MathText only, never a TeX engine or shell. Equation tags are preview suffixes.
    candidate=re.sub(r'\\(?:dfrac|tfrac)\b',r'\\frac',latex)
    candidate=re.sub(r'\\tag\{([0-9.]+)\}$',r'\\qquad (\1)',candidate)
    try:
        import matplotlib
        from matplotlib.mathtext import math_to_image
        out=io.BytesIO()
        with MATH_RENDER_LOCK, matplotlib.rc_context({'text.usetex':False,'text.parse_math':True}):
            math_to_image('$'+candidate+'$',out,dpi=160,format='png')
        return 'renderable',out.getvalue()
    except (ImportError,ValueError,RuntimeError,OverflowError,RecursionError):
        return 'inconclusive',None


def symbolic(latex):
    """Only small, explicit polynomial identities over Q, with no eval."""
    try:
        if len(latex)>140 or not re.fullmatch(r'[0-9xyz+*^()= -]+',latex): raise ValueError()
        import sympy as s
        def term(n):
            if isinstance(n,ast.Name) and n.id in 'xyz' and len(n.id)==1: return s.Symbol(n.id)
            if isinstance(n,ast.Constant) and type(n.value) is int and abs(n.value)<=1000: return s.Integer(n.value)
            if isinstance(n,ast.UnaryOp) and isinstance(n.op,(ast.UAdd,ast.USub)):
                return (-1 if isinstance(n.op,ast.USub) else 1)*term(n.operand)
            if isinstance(n,ast.BinOp):
                if isinstance(n.op,ast.Pow):
                    if not isinstance(n.right,ast.Constant) or type(n.right.value) is not int or not 0<=n.right.value<=6: raise ValueError()
                    base=term(n.left)
                    if base.is_number or s.Poly(base).total_degree()*n.right.value>12: raise ValueError()
                    return base**n.right.value
                a,b=term(n.left),term(n.right)
                if isinstance(n.op,ast.Add): return a+b
                if isinstance(n.op,ast.Sub): return a-b
                if isinstance(n.op,ast.Mult): return a*b
            raise ValueError()
        left,right=latex.split('=')
        diff=term(ast.parse(left.strip().replace('^','**'),mode='eval').body)-term(ast.parse(right.strip().replace('^','**'),mode='eval').body)
        gens=sorted(diff.free_symbols,key=str)
        zero=s.Poly(diff,*gens).is_zero if gens else diff==0
        return {'status':'equivalent' if zero else 'not_identity','scope':'polynomial identity over Q'}
    except (ImportError,ValueError,SyntaxError,TypeError):
        return {'status':'inconclusive','scope':'unsupported by bounded polynomial checker or SymPy unavailable'}


def crop(png, region):
    with Image.open(io.BytesIO(png)) as im:
        out=io.BytesIO(); im.crop(region['crop_bbox']).save(out,format='PNG'); return out.getvalue()


def path_for(root,bundle,binding):
    return preflight.analysis_path(root,bundle,binding).with_suffix('').with_suffix('.v32.json')


def build(bundle,data,binding,adapter=None, limit=25, indices=None):
    png=(bundle/'page.png').read_bytes()
    if hashlib.sha256(png).hexdigest()!=binding['render_sha256'] or digest(bundle/'page.json')!=binding['page_json_sha256']:
        raise ValueError('Quelle verändert')
    rows=[]
    for i,r in enumerate(detect(data,binding),1):
        raw=None; img=crop(png,r)
        if adapter and (indices is None and i<=limit or indices is not None and i in indices):
            try:
                prompt=('Transcribe only the visible mathematical expression(s) in this crop. Keep all limits, powers, indices, fraction bars, conditions and equation numbers. Do not finish cut-off material or simplify. One JSON object only, fields region_id and latex (LaTeX math body, JSON-escape backslashes). Exact region_id: '+r['id'])
                raw=adapter.complete(prompt,img)
                parse(raw,r['id'])
            except (RuntimeError,ValueError) as exc:
                rows.append(dict(id=r['id'],crop_sha256=hashlib.sha256(img).hexdigest(),raw=raw,error=str(exc)))
                continue
        rows.append(dict(id=r['id'],crop_sha256=hashlib.sha256(img).hexdigest(),raw=raw,error=None))
    return dict(schema='3.2',binding=binding,model=adapter.model if adapter else None,regions=rows)


def publish(path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        staged=Path(tmp)/'result.json'; staged.write_text(encode(value),encoding='utf8',newline='\n'); os.link(staged,path)


def load(path,bundle,data,binding,images=True):
    with path.open('rb') as f: doc=preflight.parse_json(f.read(preflight.LIMIT+1))
    regions=detect(data,binding)
    if (not isinstance(doc,dict) or set(doc)!={'schema','binding','model','regions'} or doc['schema']!='3.2' or key(doc['binding'])!=key(binding)
            or not isinstance(doc['regions'],list) or len(doc['regions'])!=len(regions)):
        raise ValueError('Ungültiges v3.2-Sidecar')
    png=(bundle/'page.png').read_bytes()
    if hashlib.sha256(png).hexdigest()!=binding['render_sha256']: raise ValueError('Rendering verändert')
    for r,row in zip(regions,doc['regions']):
        img=crop(png,r)
        if (not isinstance(row,dict) or set(row)!={'id','crop_sha256','raw','error'} or row['id']!=r['id']
                or row['crop_sha256']!=hashlib.sha256(img).hexdigest() or not isinstance(row['error'],(str,type(None)))):
            raise ValueError('Ungültige Crop-Bindung')
        r.update(latex=None,syntax=None,symbolic={'status':'inconclusive'},error=row['error'],model=doc['model'])
        if row['error'] is not None: r['status']='model_error'
        elif row['raw'] is not None:
            r['latex']=parse(row['raw'],r['id']); r['syntax'],render=syntax(r['latex']); r['symbolic']=symbolic(r['latex'])
            r['status']='model_draft' if r['syntax']!='invalid' else 'invalid_latex'
            if render and images: r['formula_png']=base64.b64encode(render).decode('ascii')
        if images: r['crop_png']=base64.b64encode(img).decode('ascii')
    return regions
