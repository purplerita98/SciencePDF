"""Local subprocess adapter: one bounded, read-only JSONL session on stdin/stdout."""
import json,sys
from .retrieval51 import Session,reader

def dispatch(session,msg):
    if msg['action']=='search':return session.search(msg['query'])
    if msg['action']=='context':return session.context(msg['hit'],budget=max(1,min(800,int(msg.get('budget',800)))))
    raise ValueError('Allowed actions: search, context')

def main():
    k=reader();s=Session(k)
    try:
        for _ in range(12):
            line=sys.stdin.buffer.readline(8193)
            if not line:break
            if len(line)>8192:raise ValueError('Request too large')
            try:out=dispatch(s,json.loads(line))
            except (ValueError,KeyError,TypeError) as e:out=dict(status='error',message=str(e))
            print(json.dumps(out,ensure_ascii=True),flush=True)
    finally:k.close()
if __name__=='__main__':main()
