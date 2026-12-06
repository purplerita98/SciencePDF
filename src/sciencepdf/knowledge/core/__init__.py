"""Local derived knowledge index; never writes to import or review artifacts."""
import hashlib,json,re,sqlite3,unicodedata,stat
from pathlib import Path
from sciencepdf.pipeline.v4.reader43 import records
from sciencepdf.pipeline.v4.web import _Run

ROOT=Path(__file__).resolve().parents[4]
DB=ROOT/'knowledge-work/wilf-alpha.sqlite'

class InvalidSource(ValueError): pass
class StaleIndex(ValueError): pass

def pilot():
    items=list((ROOT/'v4-work/pilot42/live').glob('*/*/document.json'))
    if len(items)!=1:raise InvalidSource('Expected exactly one Wilf pilot')
    return items[0].parent

def sha(data):return hashlib.sha256(data).hexdigest()
def js(data):return json.dumps(data,sort_keys=True,ensure_ascii=False,separators=(',',':'))
def read(p):return json.loads(p.read_bytes())

def fingerprint(run):
    files=[run/'document.json']
    for pg in sorted(run.glob('p[0-9]*')):
        for stage in ('source','draft','control'):
            files.extend(sorted((pg/stage).glob('*')))
    files.extend(sorted((run/'review').rglob('*.json')))
    out={}
    for f in files:
        if f.is_symlink() or not f.is_file(): raise InvalidSource(f'Not a regular file: {f}')
        out[f.relative_to(run).as_posix()]=sha(f.read_bytes())
    return out

def validate(fp,stage):
    manifest=stage/'_manifest.json';pre='/'.join(stage.parts[-2:])+'/'
    if pre+'_manifest.json' not in fp:raise InvalidSource(f'Missing manifest: {stage}')
    actual={k[len(pre):]:v for k,v in fp.items() if k.startswith(pre) and k!=pre+'_manifest.json'}
    if read(manifest)!=actual:raise InvalidSource(f'Manifest mismatch: {stage}')

def mathtext(s):
    s=unicodedata.normalize('NFKC',s)
    return re.sub(r'\\(geq?|leq?|ne?q?)\b|[≥≤≠<>]',lambda m:' '+{'ge':'mge','geq':'mge','le':'mle','leq':'mle','ne':'mne','neq':'mne','≥':'mge','≤':'mle','≠':'mne','<':'mlt','>':'mgt'}.get(m[1] or m[0],'mn')+' ',s)

def terms(s):return re.findall(r'[^\W_]+',mathtext(s).casefold())

SCHEMA='''
CREATE TABLE IF NOT EXISTS versions(doc TEXT, version TEXT, run TEXT NOT NULL, pdf TEXT NOT NULL, inventory TEXT NOT NULL, PRIMARY KEY(doc,version));
CREATE TABLE IF NOT EXISTS pages(doc TEXT, version TEXT, page INTEGER, source TEXT NOT NULL, PRIMARY KEY(doc,version,page));
CREATE TABLE IF NOT EXISTS nodes(id INTEGER PRIMARY KEY, doc TEXT,version TEXT,page INTEGER,node TEXT,parent TEXT,ord INTEGER,kind TEXT,trust TEXT, payload TEXT NOT NULL, UNIQUE(doc,version,page,node));
CREATE VIRTUAL TABLE IF NOT EXISTS search USING fts5(body, math);
PRAGMA user_version=1;
'''

class Knowledge:
    def __init__(self,path=DB):
        self.path=Path(path);self.path.parent.mkdir(parents=True,exist_ok=True)
        self.db=sqlite3.connect(self.path);self.db.row_factory=sqlite3.Row;self.db.executescript(SCHEMA)
    def close(self):self.db.close()
    def index(self,run=None,*,force=False):
        run=Path(run or pilot()).resolve()
        try:
            fp=fingerprint(run);doc=read(run/'document.json');d,v=doc['document_id'],doc['version'];pdf=Path(doc['pdf'])
            if sha(pdf.read_bytes())!=d:raise InvalidSource('PDF identity changed')
            old=self.db.execute('select * from versions where doc=? and version=?',(d,v)).fetchone()
            if not force and old and old['run']==str(run) and old['inventory']==js(fp):return dict(changed=False,document=d,version=v)
            pages=[];nodes=[]
            for pg in sorted(run.glob('p[0-9]*')):
                for name in ('draft','source','control'):validate(fp,pg/name)
                source=read(pg/'source/page.json');ctrl=read(pg/'control/result.json');record=read(pg/'draft/record.json');p=int(pg.name[1:]);ref=ctrl['page_ref']
                if (source['document']['sha256']!=d or source['page']['physical']!=p
                    or ref['physical']!=p or ref['document_sha256']!=d
                    or record['source']['version']!=v or record['source']['physical']!=p
                    or ref['render_sha256']!=fp[f'{pg.name}/source/page.png']
                    or not ctrl['render_bound']):raise InvalidSource('Page binding differs')
                metadata=dict(page=p,printed=source['page'].get('printed'),pdf_label=source['page'].get('pdf_label'),pdf_uri=source['page']['uri'],render=source['page']['render'],render_file=str(pg/'source/page.png'),page_ref=ref,hints=ctrl['hints'],geometry=ctrl.get('geometry',[]),figures=ctrl.get('figure_assets',[]),table_regions=ctrl.get('table_regions',[]),chapter=None)
                pages.append((d,v,p,js(metadata)));cn={n['id']:n for n in ctrl['nodes']}
                from .mathbind import overlay
                regions=overlay(source,ctrl,doc)
                snapshot,_=_Run(run).snapshot(pg.name)
                if not snapshot['reviewable']:raise InvalidSource(f'Invalid review binding: {pg.name}')
                reviewed={n['id']:n for n in snapshot['nodes']}
                latest={e['node_id']:e for e in snapshot['history']}
                i=-1
                for i,x in enumerate(records(run,pg.name)):
                    k=x['identity'][3];n=cn[k];text=x['text'];trust='T3' if x['approved'] else 'T1' if text==n['text'] else 'T0';region=regions.get(k,{})
                    payload=dict(document=d,version=v,page=p,node=k,kind=x['kind'],parent=x['parent'],children=n['children'],original_text=n['text'],text=text,content_sha256=sha(text.encode()),draft_sha256=x['draft_hash'],revision=x['identity'][-1],trust=trust,origin='model_draft' if text==n['text'] else 'review_correction',source_geometry=region,source=ref,review_approved=x['approved'],control_applied=True,node_hints=x['node_hints'],page_hints=x['page_hints'],equation_tags=n.get('equation_tags',[]),latex=text if x['kind'] in ('inline_math','display_math') else None)
                    event=latest.get(k); node_sha=reviewed[k]['node_sha256']
                    active=event if event and (event.get('draft_sha256'),event.get('node_sha256'),event.get('image_sha256'))==(x['draft_hash'],node_sha,ref['render_sha256']) else None
                    payload.update(node_sha256=node_sha,active_review_event=active,approval=reviewed[k]['approval'],review_revision_scope='page',control_scope='draft_original_only',geometry_scope='original_node_only',ai_proposals=[],ai_review=None)
                    nodes.append(((d,v,p,k,x['parent'],i,x['kind'],trust,js(payload)),text))
                if i+1!=len(cn) or len(cn)!=len(ctrl['nodes']):raise InvalidSource('Node inventory mismatch')
            if not pages or fp!=fingerprint(run):raise InvalidSource('Source changed during import or empty')
        except (OSError,KeyError,StopIteration,ValueError,RuntimeError) as exc:raise InvalidSource(str(exc)) from exc
        with self.db:
            self.db.execute('delete from search where rowid in (select id from nodes where doc=? and version=?)',(d,v));self.db.execute('delete from nodes where doc=? and version=?',(d,v));self.db.execute('delete from pages where doc=? and version=?',(d,v))
            self.db.execute('replace into versions values(?,?,?,?,?)',(d,v,str(run),str(pdf),js(fp)));self.db.executemany('insert into pages values(?,?,?,?)',pages)
            for vals,text in nodes:
                i=self.db.execute('insert into nodes(doc,version,page,node,parent,ord,kind,trust,payload) values(?,?,?,?,?,?,?,?,?)',vals).lastrowid
                if vals[6]!='page' and text.strip():self.db.execute('insert into search(rowid,body,math) values(?,?,?)',(i,text,mathtext(text)))
        return dict(changed=True,document=d,version=v,pages=len(pages),nodes=len(nodes))
    def _check(self,d,v):
        row=self.db.execute('select * from versions where doc=? and version=?',(d,v)).fetchone()
        if not row:raise KeyError('Unknown document/version')
        try:
            if fingerprint(Path(row['run']))==json.loads(row['inventory']) and sha(Path(row['pdf']).read_bytes())==d:return
        except (OSError,InvalidSource):pass
        raise StaleIndex('Source or review changed; run index before trusting cached results')
    def list_documents(self):
        return [dict(x) for x in self.db.execute('select doc as document,version,pdf,(select count(*) from pages p where p.doc=v.doc and p.version=v.version) as pages from versions v order by doc,version')]
    def _node(self,key):
        row=self.db.execute('select * from nodes where doc=? and version=? and page=? and node=?',key).fetchone()
        if not row:raise KeyError('Unknown node')
        return row
    def get_source(self,key):
        self._check(*key[:2]);r=json.loads(self._node(key)['payload']);r['page_source']=self._page(*key[:3],False);return r
    def get_review_status(self,key):
        r=self.get_source(key);return {k:r[k] for k in ('document','version','page','node','content_sha256','revision','trust','review_approved','active_review_event','approval','node_hints','page_hints')}
    def _page(self,d,v,p,include_nodes=True):
        row=self.db.execute('select source from pages where doc=? and version=? and page=?',(d,v,p)).fetchone()
        if not row:raise KeyError('Unknown page')
        out=json.loads(row[0]);out.update(document=d,version=v)
        if include_nodes:out['nodes']=[json.loads(x[0]) for x in self.db.execute('select payload from nodes where doc=? and version=? and page=? order by ord',(d,v,p))]
        return out
    def get_document_page(self,d,v,p):self._check(d,v);return self._page(d,v,p)
    def get_context(self,key,*,budget=1800):
        self._check(*key[:2]);n=self._node(key);base=tuple(key[:3]);
        nearby=list(self.db.execute('select * from nodes where doc=? and version=? and page=? and abs(ord-?)<=10 and kind!=\'page\' order by abs(ord-?),ord',(*base,n['ord'],n['ord'])))
        candidates=[n]+([self._node((*base,n['parent']))] if n['parent'] else [])+nearby
        left=max(0,min(int(budget),12000));out=[];seen=set()
        for a in candidates:
            if a['id'] in seen or a['kind']=='page' or left==0:continue
            seen.add(a['id']);r=json.loads(a['payload']);text=r['text'];excerpt=text[:left];left-=len(excerpt);out.append({k:r[k] for k in ('node','kind','trust','content_sha256','source','parent')}|dict(text=excerpt,truncated=len(excerpt)<len(text)))
        return dict(status='ok' if out else 'insufficient_sources',items=out,characters=sum(len(x['text']) for x in out))
    def search_knowledge(self,query,*,document=None,version=None,k=5,trust=None):
        scope=[x for x in self.list_documents() if (not document or x['document']==document) and (not version or x['version']==version)]
        if len(scope)!=1:return dict(status='version_required' if scope else 'insufficient_sources',hits=[])
        d,v=scope[0]['document'],scope[0]['version'];self._check(d,v);k=max(1,min(int(k),50)); hits=[];seen=set()
        pg=re.fullmatch(r'page:(\d{1,8})',query.strip());label=re.fullmatch(r'\(?(\d+\.\d+)\)?',query.strip());ts=terms(query)[:32]
        if pg:
            rows=self.db.execute("select * from nodes where doc=? and version=? and page=? and kind!='page' order by ord",(d,v,int(pg[1])))
        elif ts:
            # Phrase search preserves order, with a dedicated math normalization column.
            phrase='"'+' '.join(ts)+'"';rows=self.db.execute('select n.* from search join nodes n on n.id=search.rowid where search match ? and n.doc=? and n.version=? order by bm25(search),n.page,n.ord',(f'math:{phrase}',d,v))
        else:rows=[]
        def quality(a):
            if label:
                z=json.loads(a['payload']);return (label[1] not in z['equation_tags'],a['kind']!='display_math')
            return (False,False)
        rows=sorted((a for a in rows if not trust or a['trust']==trust),key=quality)
        for a in rows:
            r=json.loads(a['payload']);txt=r['text'];group=(a['page'],a['parent'] if a['kind']=='inline_math' else a['node']);dup=(a['page'],txt.strip());
            if group in seen or dup in seen:continue
            seen.update((group,dup));hits.append({x:r[x] for x in ('document','version','page','node','kind','trust','revision','content_sha256','source','source_geometry','node_hints','page_hints')}|dict(excerpt=txt[:420]));
            if len(hits)>=k:break
        return dict(status='ok' if hits else 'insufficient_sources',hits=hits)
