"""Timing wrapper; unmodified v4.1 data path. Never reuse an output root."""
import os
from time import perf_counter as clock
from contextlib import ExitStack
from unittest.mock import patch
from collections import defaultdict
from pathlib import Path
import sys
from sciencepdf import extract
from . import pipeline as p, control,web

def main(name):
 root=p.WORK/name; workspace=root/'live';workspace.mkdir(exist_ok=(len(sys.argv)>2 and sys.argv[2]=='resume'));timings=defaultdict(list)
 def meter(obj,attr,group):
    orig=getattr(obj,attr)
    def traced(*a,**kw):
        t=clock()
        try:return orig(*a,**kw)
        finally:timings[group(a) if callable(group) else group].append(clock()-t)
    return patch.object(obj,attr,traced)
 pdf=next(Path(os.environ.get('SCIENCEPDF_BOOKS_DIR') or (p.ROOT / 'books')).glob('Wilf*Generating*.pdf'));start=clock()
 with ExitStack() as st:
    for x in [meter(extract,'native','extract_native'),meter(extract,'render','render'),meter(control,'analyze','control'),meter(p,'record',lambda a:a[0].name.split('.pending')[0]),meter(p,'process','source_total'),meter(p.pepper,'api',lambda a:'http_inference' if a[0]=='/v1/chat/completions' else 'server_identity')]:st.enter_context(x)
    failed,run=p.do_import(pdf,'40-69',alternate=150,crop=True,workspace=workspace)
 t=clock();web.export(run,root/'export');timings['export']=[clock()-t];timings['end_to_end']=[clock()-start];p.atomic_json(root/'timings.json',dict(failed=failed,run=str(run),seconds=timings))
if __name__=='__main__':main(sys.argv[1])
