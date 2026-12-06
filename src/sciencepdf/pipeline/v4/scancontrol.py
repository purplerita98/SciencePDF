"""Read-only geometric proposals; no mapping of draft text to image pixels."""
from io import BytesIO
from PIL import Image
import numpy as np
from sciencepdf.extraction.core.layout_grid import grid
from sciencepdf.extraction.core.scan import detect_scan


def raster(png,ref):
    with Image.open(BytesIO(png)) as im: ink=np.asarray(im.convert('L'))<135
    out=[]
    for proposal in detect_scan(png):
        if proposal['kind']!='table': continue
        box=proposal['bbox']; g=grid(ink,box); rows=g['row_boundaries']; cols=g['column_boundaries']
        # Tiny isolated bands often come from broken letters or ruling strokes.
        # Keep the observed boundaries but withhold a dimension claim.
        reliable=True
        for bands in (g['row_bands'],g['column_bands']):
            sizes=[b-a for a,b in bands]
            if not sizes or min(sizes)<.40*np.median(sizes): reliable=False
        out.append(dict(id=f'scan-table-{len(out)+1}',bbox=box,method='v33:rules/layout:projection',page_ref=ref,coordinate_space='render_px',row_boundaries=rows,column_boundaries=cols,dimensions=[len(rows)-1,len(cols)-1] if reliable and min(len(rows),len(cols))>=3 else None,status='geometry_unverified'))
    return out


def compare(regions,nodes,hint):
    out=[]
    for r in regions:
        dims=r['dimensions']; state='alignment_uncertain'
        if not nodes: state='missing_candidate'
        elif dims and all(n.get('shape_comparable') and n['shape']['row_widths']!=[dims[1]]*dims[0] for n in nodes): state='shape_conflict'
        elif dims and any(n['shape']['row_widths']==[dims[1]]*dims[0] for n in nodes): state='compatible_candidate'
        row=dict(region_id=r['id'],status=state,dimensions=dims,pairing='unassigned');out.append(row)
        if state=='missing_candidate': hint('scan_table_missing','Source region has no parsed table on this page; inspect possible omission.',r['bbox'],**row)
        elif state=='shape_conflict': hint('scan_table_shape_mismatch','No parsed table matches this projected grid. Grid and association are unverified.',r['bbox'],**row)
        elif state=='alignment_uncertain': hint('table_alignment_uncertain','Cannot compare projected grid and draft.',r['bbox'],**row)
    if nodes and len(nodes)!=len(regions): hint('table_alignment_uncertain','Draft/source table counts differ.',source_count=len(regions),draft_count=len(nodes))
    return out
