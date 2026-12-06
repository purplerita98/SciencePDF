"""Explicit bounded local OCR observations. No background loop and no draft writes."""
import os
from sciencepdf.extraction.core.extract import resolve_tool
import io, subprocess
from pathlib import Path
from PIL import Image
import psutil
from . import pipeline as pl
from .evidence47 import digest


def crop(page,box,dpi=360):
    src=pl.read(page/'source/page.json');doc=pl.read(page.parent/'document.json');rend=src['page']['render'];png=(page/'source/page.png').read_bytes();pdf=Path(doc['pdf']).read_bytes()
    if digest(pdf)!=doc['document_id'] or digest(png)!=rend['sha256'] or rend['dpi']!=180 or src['page']['rotation']!=0 or dpi not in (180,360,540):raise ValueError('Unbound source')
    with Image.open(io.BytesIO(png)) as im:w,h=im.size
    x,y,r,b=box
    if not (all(type(i) is int for i in box) and 0<=x<r<=w and 0<=y<b<=h):raise ValueError('Region')
    scale=dpi//180;n=int(page.name[1:]);px=[x*scale,y*scale,(r-x)*scale,(b-y)*scale]
    if px[2]*px[3]>4_000_000:raise ValueError('Crop budget')
    png=subprocess.run([str(resolve_tool('pdftoppm')),'-cropbox','-singlefile','-f',str(n),'-l',str(n),'-r',str(dpi),'-x',str(px[0]),'-y',str(px[1]),'-W',str(px[2]),'-H',str(px[3]),'-png','-'],input=pdf,capture_output=True,timeout=25,check=True).stdout
    with Image.open(io.BytesIO(png)) as im:
        if im.size!=tuple(px[2:]):raise ValueError('Unexpected crop dimensions')
    return png,dict(document_id=doc['document_id'],version=doc['version'],physical=n,parent_render_sha256=rend['sha256'],box_at_180=box,dpi=dpi,image_sha256=digest(png))


def observe(page,out,boxes,*,infer=False):
    """One explicit call per page-specific, fresh evidence slot; at most two explicit additional attempts per page/version."""
    if not 1<=len(boxes)<=3:raise ValueError('Use 1–3 candidate regions')
    if infer:
        doc=pl.read(page.parent/'document.json');ledger=pl.WORK/'evidence47'/'budget'/doc['document_id']/doc['version']/page.name
        ledger.mkdir(parents=True,exist_ok=True)
        for i in range(2):
            try:
                with (ledger/f'{i}.json').open('x',encoding='utf8') as f: f.write(str(out.resolve()))
                break
            except FileExistsError: continue
        else: raise ValueError('Two OCR evidence slots already consumed on this page/version')
    out.mkdir(parents=True)
    images=[];refs=[];positions=[]
    for i,box in enumerate(boxes):
        png,ref=crop(page,box);(out/f'region-{i+1}.png').write_bytes(png);images.append(Image.open(io.BytesIO(png)).convert('RGB'));refs.append(ref)
    sheet=Image.new('RGB',(max(im.width for im in images),sum(im.height+36 for im in images)), 'white')
    from PIL import ImageDraw
    pen=ImageDraw.Draw(sheet);y=0
    for i,im in enumerate(images):
        pen.text((2,y+7),f'REGION {i+1}',fill='black');sheet.paste(im,(0,y+28));positions.append([0,y+28,im.width,y+28+im.height]);y+=im.height+36
    f=out/'input.png';sheet.save(f);source=dict(regions=refs,contact_positions=positions,image_sha256=digest(f.read_bytes()));pl.atomic_json(out/'source.json',source)
    if infer:
        conf=pl.safe_config(180,None,0,768,False);server=pl.identity(conf);pid=next(p.pid for p in psutil.process_iter(['name']) if p.info['name']=='llama-server.exe' and any(z.status=='LISTEN' and z.laddr.port==int(os.environ.get('SCIENCEPDF_PEPPER_PORT', '8085')) for z in p.net_connections()));pl.record(out,f,conf,server,pid,source)
    return source
