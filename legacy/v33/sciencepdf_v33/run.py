"""Read-only source pipeline; outputs go to a new benchmark/analysis folder."""
import argparse
import hashlib
import io
import json
from pathlib import Path
from time import perf_counter
import os
from PIL import Image, ImageDraw
from sciencepdf.extraction.core.store import digest
from sciencepdf.review.core.review import open_bundle, binding
from sciencepdf_v3 import preflight
from . import native, response

ROOT=Path(__file__).resolve().parents[1]

def run(bundle, out, adapter=None, select=None):
    t=perf_counter(); b,d=open_bundle(bundle); ref=binding(b,d)
    png=(b/'page.png').read_bytes()
    if hashlib.sha256(png).hexdigest()!=ref['render_sha256'] or digest(b/'page.json')!=ref['page_json_sha256']:
        raise ValueError('source mismatch')
    im=Image.open(io.BytesIO(png)).convert('RGB')
    if d['page']['route']=='ocr':
        from .scan import detect_scan
        rows=[native.region(r['kind'],r['bbox'],[],ref,im.size,method='raster-layout',warnings=r['warnings']) for r in detect_scan(png)]
    else:
        rows=native.detect(d,ref)
    detect_s=perf_counter()-t
    out.mkdir(parents=True,exist_ok=False)
    calls=[]; over=im.copy(); draw=ImageDraw.Draw(over)
    for i,row in enumerate(rows,1):
        bbox=row['crop_bbox']; draw.rectangle(bbox,outline='red',width=2); draw.text((max(0,bbox[0]-27),bbox[1]),str(i),fill='blue')
        buf=io.BytesIO(); im.crop(bbox).save(buf,format='PNG'); crop=buf.getvalue(); row['crop_sha256']=hashlib.sha256(crop).hexdigest()
        (out/f'{i:02}.png').write_bytes(crop)
        if not adapter or row['kind']=='table' or (select is not None and i not in select): continue
        raw=None; latex=None; error=None; status='transport_error'; start=perf_counter()
        try:
            raw=adapter.complete('Transcribe only the mathematics visibly present in this crop, including indices, limits, parentheses, conditions and equation tag. Do not infer clipped symbols. Keep rows distinct (aligned if necessary). Return strictly one JSON object with only key latex containing a JSON string with properly escaped backslashes. No prose.',crop)
            status='json_error'; latex=response.parse(raw)
            status='preview_error'; status,render=response.validate(latex)
            if render: (out/f'{i:02}-preview.png').write_bytes(render)
        except (ValueError, RuntimeError) as exc: error=str(exc)
        calls.append(dict(index=i,region_id=row['id'],raw=raw,latex=latex,status=status,error=error,seconds=perf_counter()-start))
    over.save(out/'overlay.png'); im.save(out/'original.png')
    doc=dict(source=ref,bundle=str(b.relative_to(ROOT)),route=d['page']['route'],model=adapter.model if adapter else None,detect_s=detect_s,seconds=perf_counter()-t,regions=rows,calls=calls)
    with (out/'results.json').open('x',encoding='utf8') as f: json.dump(doc,f,indent=2,ensure_ascii=False)
    return doc

def main():
    ap=argparse.ArgumentParser(); ap.add_argument('mode',choices=['frozen','holdout','bundle']); ap.add_argument('output',type=Path); ap.add_argument('--model',action='store_true'); ap.add_argument('--bundle',type=Path); ap.add_argument('--pages',nargs='+'); ap.add_argument('--select',type=int,nargs='+'); ap.add_argument('--selection',type=Path)
    a=ap.parse_args(); root=a.output.resolve()
    if not root.is_relative_to(ROOT/'benchmark_v33') or root.exists(): ap.error('use a fresh benchmark_v33 subdirectory')
    adapter=None
    if a.model:
        os.environ['NO_PROXY']='127.0.0.1'; adapter=preflight.Adapter.from_env()
        if adapter is None: ap.error('explicit model configuration required')
    if a.mode=='frozen':
        pairs=[]
        for p in sorted((ROOT/'benchmark_v32/run1').glob('*/page.json')):
            if not a.pages or p.parent.name in a.pages:
                pairs.append((p.parent.name,ROOT/json.loads(p.read_text(encoding='utf8'))['bundle']))
    elif a.mode=='bundle':
        pairs=[('page',a.bundle)]
    else:
        from sciencepdf.pipeline import process
        from benchmark_v32.run import CORPUS
        pairs=[]
        for group,pages in [('W',[23,24,25]),('F',[22,23,24])]:
            for n in pages:
                name=f'{group}{n}'
                if not a.pages or name in a.pages:
                    b,_,_=process(CORPUS[group][0],n,root/'bundles'); pairs.append((name,b))
    selection=json.loads(a.selection.read_text(encoding='utf8')) if a.selection else None
    for name,b in pairs:
        d=run(b,root/name,adapter,selection.get(name,[]) if selection is not None else a.select)
        print(name,len(d['regions']),len(d['calls']),round(d['seconds'],2),flush=True)

if __name__=='__main__': main()
