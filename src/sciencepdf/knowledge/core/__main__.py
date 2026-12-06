"""JSON command line. No network or model calls."""
import argparse,json,sqlite3,sys
from time import perf_counter
from . import Knowledge,DB,pilot,InvalidSource,StaleIndex,ROOT
from pathlib import Path

def database(value):
    p=Path(value).resolve()
    if not p.is_relative_to(ROOT/'knowledge-work') or p.suffix not in ('.sqlite','.db'):raise argparse.ArgumentTypeError('DB must be inside knowledge-work and end in .sqlite or .db')
    return p

def main():
    p=argparse.ArgumentParser();p.add_argument('--db',type=database,default=DB);s=p.add_subparsers(dest='cmd',required=True)
    build=s.add_parser('index');build.add_argument('--run',type=Path);build.add_argument('--rebuild',action='store_true');s.add_parser('list_documents')
    q=s.add_parser('search_knowledge');q.add_argument('query');q.add_argument('--k',type=int,default=5);q.add_argument('--trust',choices=('T0','T1','T2','T3'));q.add_argument('--document');q.add_argument('--version')
    for cmd in ('get_source','get_context','get_document_page','get_review_status'):
        a=s.add_parser(cmd);a.add_argument('document');a.add_argument('version');a.add_argument('page',type=int)
        if cmd!='get_document_page':a.add_argument('node')
        if cmd=='get_context':a.add_argument('--budget',type=int,default=1800)
    s.add_parser('benchmark');s.add_parser('experiment_inventory');a=p.parse_args();k=None
    try:
        if a.cmd=='experiment_inventory':
            from .benchmark import experiments
            out=experiments()
        else:
            if a.cmd!='index' and not a.db.is_file():raise ValueError('DB missing; run index')
            k=Knowledge(a.db);t=perf_counter()
            if a.cmd=='index':out=k.index(a.run or pilot(),force=a.rebuild)|dict(seconds=perf_counter()-t,sqlite=sqlite3.sqlite_version)
            elif a.cmd=='list_documents':out=k.list_documents()
            elif a.cmd=='search_knowledge':out=k.search_knowledge(a.query,k=a.k,trust=a.trust,document=a.document,version=a.version)
            elif a.cmd=='get_document_page':out=k.get_document_page(a.document,a.version,a.page)
            elif a.cmd=='benchmark':
                from .benchmark import evaluate
                out=evaluate(k)
            else:
                key=[a.document,a.version,a.page,a.node];out=getattr(k,a.cmd)(key,**({'budget':a.budget} if a.cmd=='get_context' else {}))
        print(json.dumps(out,ensure_ascii=True,indent=2))
        return 0
    except (OSError,ValueError,KeyError,sqlite3.Error) as e:
        status='stale_index' if isinstance(e,StaleIndex) else 'invalid_source' if isinstance(e,InvalidSource) else 'error'
        print(json.dumps(dict(status=status,message=str(e))));return 1
    finally:
        if k is not None:k.close()
if __name__=='__main__':sys.exit(main())
