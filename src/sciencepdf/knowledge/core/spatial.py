"""Read-only spatial overlay. No changes to draft nodes or review identities."""
from sciencepdf.extraction.core.extract import LOCAL_POPPLER
import os, shutil
import hashlib,json,math,re,stat,subprocess,tempfile,threading,time,unicodedata,struct
from pathlib import Path
from functools import lru_cache
EXE=Path(os.environ.get('SCIENCEPDF_PDFTOPPM') or shutil.which('pdftoppm') or LOCAL_POPPLER)
CACHE=Path(__file__).resolve().parents[4]/'webui'/'crop-cache';LOCK=threading.Lock();DPIS=(180,300,450,600)
def sha(b):return hashlib.sha256(b).hexdigest()
def window(b,base,dpi,size):
 if dpi not in DPIS or base!=180 or len(b)!=4 or not all(math.isfinite(v) for v in b) or not (0<=b[0]<b[2]<=size[0] and 0<=b[1]<b[3]<=size[1]):raise ValueError('Region/DPI ungültig')
 x,y=[math.floor(v*dpi/base) for v in b[:2]];r,t=[math.ceil(v*dpi/base) for v in b[2:]]
 if (r-x)*(t-y)>18_000_000:raise ValueError('Region zu groß')
 return x,y,r-x,t-y

def tokens(t):return re.findall(r'[^\W\d_]+',unicodedata.normalize('NFKC',t).casefold())
def mappings(data,c):
 page=data['page'];geom={g['block_id']:g['bbox'] for g in c['geometry'] if g.get('bbox')};ref=c['page_ref']
 if not c['render_bound'] or ref['physical']!=page['physical'] or ref['document_sha256']!=data['document']['sha256'] or ref['render_sha256']!=page['render']['sha256']:raise ValueError('Seitenbindung')
 blocks=[b for b in data['blocks'] if b['method']=='pdfplumber:text-line' and b['id'] in geom];nodes=c['nodes'];out={}
 # An exact unique multiword sequence identifies source lines, not a glyph box for math.
 stream=[];ids=[]
 for b in blocks:
  ts=tokens(b['text']);stream.extend(ts);ids.extend([b['id']]*len(ts))
 for n in nodes:
  ident=n['id'];rec={'kind':'none','sources':[]};out[ident]=rec
  if n.get('bbox'):
   window(n['bbox'],180,180,c['size_px']);rec.update(kind='direct',box=n['bbox']);continue
  if n['kind'] in ('page','inline_math','display_math'):continue
  chunks=re.split(r'\$[^$]*\$',n['text']); matches=set()
  for chunk in chunks:
   words=tokens(chunk);k=min(6,len(words))
   if k<3:continue
   for j in range(len(words)-k+1):
    pat=words[j:j+k];hits=[i for i,t in enumerate(stream) if t==pat[0] and stream[i:i+k]==pat]
    if len(hits)==1:matches.update(ids[hits[0]:hits[0]+k])
  if not matches:continue
  bs=[geom[i] for i in matches];box=[min(v[0] for v in bs),min(v[1] for v in bs),max(v[2] for v in bs),max(v[3] for v in bs)]
  if box[3]-box[1]>c['size_px'][1]*.45:continue
  rec.update(kind='indirect',sources=sorted(matches),box=box)
 for n in nodes:
  r=out[n['id']];pr=out.get(n.get('parent_id'),{});
  if r['kind']=='none' and 'box' in pr:r.update(kind='parent',sources=pr['sources'],box=pr['box'],parent=n['parent_id'])
 return out

def safe(p):
 if any(x.is_symlink() or (x.exists() and getattr(x.lstat(),'st_file_attributes',0)&stat.FILE_ATTRIBUTE_REPARSE_POINT) for x in (p,*p.parents)):raise ValueError('Unzulässige Pfadumleitung')
 return p

def bound(run,page):
 if not re.fullmatch('p[0-9]{6,12}',page):raise ValueError('Seite')
 def checked(stage,name):
  path=safe(run/page/stage/name);raw=path.read_bytes();m=json.loads(safe(path.parent/'_manifest.json').read_bytes());
  if sha(raw)!=m[name]:raise ValueError('Manifestabweichung')
  return raw
 data=json.loads(checked('source','page.json'));c=json.loads(checked('control','result.json'));render=data['page']['render'];doc=json.loads(safe(run/'document.json').read_bytes())
 if int(page[1:])!=data['page']['physical'] or doc['document_id']!=data['document']['sha256'] or sha(checked('source','page.png'))!=render['sha256'] or render['method']!='poppler:pdftoppm:cropbox' or data['page']['rotation']!=0 or render['dpi']!=180:raise ValueError('Quellbindung')
 return data,c,doc

def enriched(data,c,doc):
 try:from .mathbind import overlay
 except ImportError:from mathbind import overlay
 return overlay(data,c,doc)

def render(run,page,node,dpi):
 if not re.fullmatch('d[0-9]{4,8}',node) or dpi not in DPIS:raise ValueError('Unbekannte Auswahl')
 data,c,doc=bound(run,page);rec=enriched(data,c,doc).get(node,{});box=rec.get('box');
 if not box:raise ValueError('Keine Region')
 x,y,w,h=window(box,180,dpi,c['size_px']);pdf=Path(doc['pdf']);
 if not pdf.is_absolute() or str(pdf).startswith(('\\\\','//')) or pdf.suffix.lower()!='.pdf' or pdf!=Path(data['document']['path']) or safe(pdf).stat().st_size>300_000_000:raise ValueError('PDF-Pfad')
 raw=pdf.read_bytes();digest=sha(raw)
 if digest!=doc['document_id']:raise ValueError('PDF-Identität geändert')
 spec=dict(document=digest,page=int(page[1:]),version=doc['version'],node=node,region=rec,render_sha=c['page_ref']['render_sha256'],size=c['size_px'],base_dpi=180,cropbox=data['page']['cropbox'],pixel_window=[x,y,w,h],dpi=dpi,renderer=sha(EXE.read_bytes()),flags='cropbox/png/singlefile')
 key=sha(json.dumps(spec,sort_keys=True).encode());safe(CACHE).mkdir(exist_ok=True);entry=safe(CACHE/key)
 with LOCK:
  if entry.exists():
   blob=safe(entry/'crop.png').read_bytes();meta=json.loads(safe(entry/'record.json').read_bytes());
   if meta['spec']!=spec or meta['sha256']!=sha(blob):raise ValueError('Cropcache beschädigt')
   return blob,meta,True
  start=time.perf_counter();args=['-cropbox','-singlefile','-f',str(spec['page']),'-l',str(spec['page']),'-r',str(dpi),'-x',str(x),'-y',str(y),'-W',str(w),'-H',str(h),'-png','-'];cp=subprocess.run([str(EXE),*args],input=raw,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=25,check=True);blob=cp.stdout
  if blob[:8]!=b'\x89PNG\r\n\x1a\n' or struct.unpack('>II',blob[16:24])!=(w,h):raise ValueError('Unerwartete Rendergröße')
  meta=dict(spec=spec,dimensions=[w,h],seconds=time.perf_counter()-start,bytes=len(blob),sha256=sha(blob));tmp=Path(tempfile.mkdtemp(dir=CACHE));(tmp/'crop.png').write_bytes(blob);(tmp/'record.json').write_text(json.dumps(meta,indent=2),encoding='utf8');tmp.rename(entry);return blob,meta,False
