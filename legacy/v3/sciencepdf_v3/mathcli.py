"""Generate immutable mathematical-region sidecars."""
import argparse
from pathlib import Path
from sciencepdf_review import review
from . import mathregions as m, preflight


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('bundle',type=Path)
    cli.add_argument('--analysis',type=Path,default=Path('analysis'))
    cli.add_argument('--model',action='store_true')
    cli.add_argument('--region',type=int,action='append',help='1-based candidate number; repeat to select multiple')
    a=cli.parse_args()
    try:
        b,d=review.open_bundle(a.bundle)
        source=review.binding(b,d)
        rows=m.detect(d,source)
        if a.region and not set(a.region)<=set(range(1,len(rows)+1)):
            raise ValueError('Unbekannte Kandidatennummer')
        path=m.path_for(a.analysis,b,source)
        if path.exists(): raise FileExistsError(path)
        adapter=preflight.Adapter.from_env() if a.model else None
        if a.model and adapter is None: raise ValueError('Keine Modell-API konfiguriert')
        m.publish(path,m.build(b,d,source,adapter,indices=a.region))
        print(path)
        for i,row in enumerate(m.load(path,b,d,source,images=False),1):
            print(i,row['source_block_ids'],row['status'],row['syntax'],row['latex'],row['error'])
    except (ValueError,RuntimeError,OSError) as exc:
        cli.exit(1,str(exc)+'\n')

if __name__=='__main__': main()
