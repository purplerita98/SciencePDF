"""Replay of the bounded local agent retrieval protocol, not an LLM benchmark."""
import json,re
from pathlib import Path
from statistics import mean,median
from . import ROOT,read,sha,terms
from .retrieval51 import Session,reader

def run():
 k=reader();out=[]
 try:
  for ident,question,q,checks,refine,pages in read(Path(__file__).with_name('qa51.json')):
   row=dict(id=ident,question=question,expected_pages=pages,checks=checks,arms={})
   for arm in 'ABC':
    s=Session(k);hits=s.search(q,'alpha' if arm=='A' else 'ranked')['hits'];candidates=list(hits);contexts=[]
    if arm=='C':
     # Agent-authored reformulations; schedule is fixed for reproducible execution.
     for query in refine:candidates.extend(s.search(query)['hits'])
     visited=set()
     for h in candidates[len(hits):]+hits:
      tag=(h['page'],h['node'])
      if tag in visited:continue
      visited.add(tag)
      contexts.extend(s.context(h,budget=600)['items'])
      if s.contexts==4:break
    snippets=[(h['page'],h['excerpt']) for h in candidates]+[(c['citation']['page'],c['text']) for c in contexts]
    def norm(x):return ' '.join(terms(x))
    matched=[any(n in pages and re.search(r'(?<!\w)'+re.escape(norm(ch))+r'(?!\w)',norm(txt)) for n,txt in snippets) for ch in checks]
    row['arms'][arm]=dict(found=[(h['page'],h['node']) for h in candidates],matched=matched,sufficient=all(matched) if checks else not candidates,search_calls=s.searches,context_calls=s.contexts,text_chars=sum(len(h['excerpt']) for e in s.trace if e['action']=='search' for h in e['result']['hits'])+s.characters,context_chars=s.characters,ms=sum(e['ms'] for e in s.trace),trace=s.trace)
   out.append(row)
 finally:k.close()
 return dict(questions_sha256=sha(Path(__file__).with_name('qa51.json').read_bytes()),scoring='Lexical evidence proxy on preselected pages; not an independent semantic grade',rows=out)

if __name__=='__main__':print(json.dumps(run(),ensure_ascii=True))
