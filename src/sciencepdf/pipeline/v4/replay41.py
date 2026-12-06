"""Offline acceptance. Write a fresh artifact directory, never update historical inputs."""
from pathlib import Path
from hashlib import sha256
from collections import Counter
import json,sys
from .control import analyze
from .policy import escalation
from .scancontrol import raster
from .pipeline import WORK, ROOT, read

def main(name):
    if not name.isidentifier(): raise ValueError('Choose a fresh run identifier')
    dst=WORK/name;dst.mkdir()
    summary={}
    def save(key,d,png,text):
        r=analyze(d,png,text);assert r['render_bound'];alt,crop=escalation(r['hints']);r['route']=dict(alternate=alt,crop=crop,budget=int(bool(alt or crop)));(dst/(key+'.json')).write_text(json.dumps(r,ensure_ascii=False),encoding='utf8');summary[key]=dict(hints=dict(Counter(h['type'] for h in r['hints'])),regions=[x['dimensions'] for x in r['table_regions']],comparisons=[x['status'] for x in r['table_comparisons']],route=r['route'],labels=r['equation_tag_evidence']);return r
    fs=sorted(WORK.glob('*/dd58f54*/p*/source/page.json')); assert len(fs)==13
    for f in fs:
        d=read(f);raw=(f.parent/'page.png').read_bytes();record=read(f.parents[1]/'draft/record.json');assert record['image_sha256']==sha256(raw).hexdigest();save(('F' if d['page']['route']=='ocr' else 'W')+str(d['page']['physical']),d,raw,record['text'])
    for key in ('F16-dpi150','F20','W20'):
        rec=read(ROOT/'pepper_pilot/benchmark-a'/(key+'.json'));f=ROOT/rec['source']['image'];raw=f.read_bytes();assert sha256(raw).hexdigest()==rec['image_sha256']
        if 'binding' in rec['source']:d=read(f.with_name('page.json'))
        else:d=dict(document={'sha256':rec['source']['source_pdf_sha256']},page=dict(physical=rec['source']['physical'],route='ocr',render=dict(size_px=rec['dimensions'],sha256=rec['image_sha256'])),blocks=[])
        save(key,d,raw,rec['reply']['choices'][0]['message']['content'])
    for n in (25,26,27):
        f=ROOT/f'layout_spike/iteration-b/F{n}/page.png';raw=f.read_bytes();refs=raster(raw,dict(render_sha256=sha256(raw).hexdigest(),physical=n));summary['F'+str(n)]=dict(geometry_only=True,regions=[r['dimensions'] for r in refs]);
    (dst/'summary.json').write_text(json.dumps(summary,indent=2),encoding='utf8');return dst
if __name__=='__main__':print(main(sys.argv[1]))
