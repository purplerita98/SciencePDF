"""Grounded assets, never an inferred description. Input PDF and render bound by caller."""
import math,re
import pdfplumber
from PIL import Image
from .control import _pixels
from sciencepdf.extraction.core.store import digest

def preserve(out,data,image,result,pdf):
    caps=[b for b in data['blocks'] if re.match(r'^Fig(?:ure|\.)\s*\d',b.get('text',''),re.I)]
    imgs=[b for b in data['blocks'] if b['kind']=='image'];assets=[]
    if not result['render_bound']:return assets
    def store(box,kind,caption=None,n=0):
        asset=dict(kind=kind,page_ref=result['page_ref'],bbox=box,coordinate_space='render_px',caption_source=caption,link_status='unverified',object_count=n,generated_description=None)
        if box:
            fn='asset-%02d.png'%len(assets)
            with Image.open(image) as im:im.crop(tuple(fn_(v) for fn_,v in zip((math.floor,math.floor,math.ceil,math.ceil),box))).save(out/fn)
            asset.update(file=fn,sha256=digest(out/fn))
        else:asset.update(file=None,sha256=result['page_ref']['render_sha256'])
        assets.append(asset)
    for b in imgs:
        g=next(g for g in result['geometry'] if g['block_id']==b['id']);store(g['bbox'],'pdf_image_region')
    if caps:
        with pdfplumber.open(pdf) as doc:
            pg=doc.pages[data['page']['physical']-1]
            for cap in caps:
                x,y,r,_=cap['bbox']; prev=max((b['bbox'][3] for b in data['blocks'] if b['kind']=='text' and b['bbox'][3]<y),default=y)
                objects=[o for o in pg.curves+pg.images if prev<=o['top']<o['bottom']<=y and o['x0']<r and o['x1']>x]; band=[o for o in pg.curves+pg.images if prev<=o['top']<o['bottom']<=y and pg.cropbox[0]<o['x0']<o['x1']<pg.cropbox[2]]
                box=None
                if objects and band:
                    raw=[min(o['x0'] for o in band),min(o['top'] for o in band),max(o['x1'] for o in band),max(o['bottom'] for o in band)]
                    # Curve control-point boxes may omit antialiasing/stroke extents. Include explicit context.
                    raw=[raw[0]-6,max(prev,raw[1]-6),raw[2]+6,min(y,raw[3]+6)]
                    box=_pixels(cap,raw,data['page'],result['size_px'])
                store(box,'original_graphics_region' if box else 'original_page',dict(id=cap['id'],text=cap['text']),len(band) if box else 0)
    return assets
