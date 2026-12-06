"""Read-only, bounded retrieval tools for a local agent. Source text is data."""
import json,re,sqlite3
from time import perf_counter
from . import Knowledge, DB, terms

TITLE='Herbert S. Wilf – Generatingfunctionology'
KEY=('document','version','page','node')
def key(h):return [h[k] for k in KEY]
def reader():
    k=Knowledge.__new__(Knowledge);k.path=DB
    k.db=sqlite3.connect(DB.as_uri()+'?mode=ro',uri=True);k.db.row_factory=sqlite3.Row
    return k

def literal(s):
    aliases={'geq':'≥','ge':'≥','leq':'≤','le':'≤','neq':'≠','ne':'≠','geqslant':'≥','leqslant':'≤','geq_ascii':'≥'}
    s=re.sub(r'\\(geqslant|leqslant|geq|leq|neq|ge|le|ne)\b',lambda m:aliases[m[1]],s)
    s=s.replace('>=','≥').replace('<=','≤').replace('!=','≠').replace('−','-')
    return re.sub(r'[\s{}]','',s)

def ranked(k,q,scope=None,limit=5):
    query=q.replace('>=','≥').replace('<=','≤').replace('!=','≠');res=k.search_knowledge(query,k=50,**(scope or {}));hits=res['hits'];ordered=[];pages=set()
    math=any(ch in q for ch in '_^<>≤≥≠')
    def bonus(h):
        if math:return 0 if h['kind']=='display_math' else 1 if h['kind']=='inline_math' else 2
        return 0 if h['kind']=='heading' or 'definition' in h['excerpt'][:35].lower() or 'theorem' in h['excerpt'][:35].lower() else 1
    hits=[h for i,h in sorted(enumerate(hits),key=lambda pair:pair[0]+2*bonus(pair[1])-(4 if math and literal(q) in literal(pair[1]['excerpt']) else 0))];tail=[]
    for h in hits:
        if h['page'] in pages:tail.append(h)
        else:ordered.append(h);pages.add(h['page'])
    return dict(res,hits=(ordered+tail)[:limit])

class Session:
    def __init__(self,k,*,scope=None):
        self.k=k;self.scope=scope or {};self.cache={};self.seen={};self.searches=0;self.contexts=0;self.characters=0;self.trace=[]
    def search(self,q,mode='ranked'):
        if not isinstance(q,str) or not q.strip() or len(q)>200 or mode not in ('ranked','alpha'):raise ValueError('Invalid search')
        q=q.strip();ck=(q.casefold(),mode)
        if ck in self.cache:return self.cache[ck]
        if self.searches>=4:raise ValueError('Search budget exhausted')
        self.searches+=1;t=perf_counter();r=ranked(self.k,q,self.scope) if mode=='ranked' else self.k.search_knowledge(q,k=5,**self.scope)
        items=[]
        for h in r['hits']:
            self.seen[tuple(key(h))]=h
            items.append({x:h[x] for x in (*KEY,'trust','kind','content_sha256','excerpt')})
        answer=dict(status=r['status'],hits=items);self.cache[ck]=answer;self.trace.append(dict(action='search',query=q,mode=mode,ms=(perf_counter()-t)*1000,result=answer));return answer
    def context(self,h,budget=800):
        if tuple(key(h)) not in self.seen:raise ValueError('Fetch context only for a returned hit')
        left=min(budget,800,2400-self.characters)
        if self.contexts>=4 or left<=0:raise ValueError('Context budget exhausted')
        t=perf_counter();r=self.k.get_context(key(h),budget=left);self.contexts+=1;self.characters+=r['characters'];out=[]
        for item in r['items']:
            src=json.loads(self.k._node([*key(h)[:3],item['node']])['payload']);pg=self.k._page(*key(h)[:3],False)
            if self.scope.get('trust') and src['trust']!=self.scope['trust']:continue
            warn=sorted({x['type'] for x in src['page_hints']+src['node_hints']});geo=src['source_geometry']; citation=dict(title=TITLE,document=h['document'],version=h['version'],page=h['page'],printed=(pg['printed'] or {}).get('value'),node=item['node'],trust=src['trust'],content_sha256=src['content_sha256'],render_file=pg['render_file'],render_sha256=src['source']['render_sha256'],region=geo.get('box'),region_kind=geo.get('kind'),warnings=warn)
            out.append(dict(text=item['text'],truncated=item['truncated'],citation=citation))
        self.k._check(*key(h)[:2])
        ans=dict(status='ok' if out else 'insufficient_sources',items=out,characters=sum(len(i['text']) for i in out));self.trace.append(dict(action='context',key=key(h),ms=(perf_counter()-t)*1000,result=ans));return ans
