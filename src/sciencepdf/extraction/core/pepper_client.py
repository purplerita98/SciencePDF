"""Isolated Pepper OCR smoke test and whole-page pilot, Python 3.13."""
import os
import argparse
import base64
import gzip
import hashlib
import io
import json
import subprocess
import time
from pathlib import Path
from urllib.request import Request, ProxyHandler, build_opener, HTTPRedirectHandler

import psutil
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[4]
HERE = ROOT / 'pepper_pilot'
BASE = (os.environ.get('SCIENCEPDF_PEPPER_URL') or f"http://127.0.0.1:{os.environ.get('SCIENCEPDF_PEPPER_PORT', '8085')}").rstrip('/')
MODEL = 'PepperOCR-VL'
PROMPT = 'You are an advanced hybrid OCR engine capable of processing multilingual text mixed with mathematical notation. Your goal is to transcribe the content with high fidelity.Strict Rules: 1. Multilingual Precision: Transcribe text exactly as it appears in the original language. Do not translate, summarize, or correct original spelling errors. 2. Math Formatting: Identify all mathematical expressions and convert them into LaTeX. 3. Use single dollar signs ($x$) for inline math (formulas within a sentence). 4. Use double dollar signs ($$x$$) for display math (standalone formulas on their own lines). 5. Layout & Structure: Use Markdown to preserve the visual structure (headers, paragraphs, lists). 6. Output Only: Output the transcribed text directly without any conversational filler.'
SETTINGS = dict(temperature=0.0, top_p=1.0, top_k=-1, min_p=0.0, repeat_penalty=1.05,
                presence_penalty=0.0, seed=42, stream=False, chat_template_kwargs={'enable_thinking': False})

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs): return None

OPENER = build_opener(ProxyHandler({}), NoRedirect())

def api(path, body=None, timeout=12):
    request = Request(BASE + path, None if body is None else json.dumps(body).encode(), {'Content-Type':'application/json'})
    with OPENER.open(request, timeout=timeout) as stream:
        return json.loads(stream.read(2_000_000))

def sha(data): return hashlib.sha256(data).hexdigest()

def save(path, value):
    with path.open('x', encoding='utf8') as f: json.dump(value, f, ensure_ascii=False, indent=2)

def memory(pid):
    data={'rss_bytes':psutil.Process(pid).memory_info().rss,'available_ram_bytes':psutil.virtual_memory().available}
    try:
        data['gpu_used_mib']=int(subprocess.check_output(['nvidia-smi','--query-gpu=memory.used','--format=csv,noheader,nounits'],text=True,timeout=5).splitlines()[0])
    except (ValueError,OSError,subprocess.SubprocessError): data['gpu_used_mib']=None
    return data

def messages(image):
    return [{'role':'user','content':([{'type':'image_url','image_url':{'url':'data:image/png;base64,'+base64.b64encode(image).decode()}}] if image else [])+[{'type':'text','text':PROMPT}]}]

def measure(out, name, image, pid, limit, source):
    body=dict(SETTINGS,model=MODEL,messages=messages(image),max_tokens=limit)
    dim=None
    if image:
        with Image.open(io.BytesIO(image)) as im: dim=im.size
    before=memory(pid); start=time.perf_counter(); error=None; reply=None
    try: reply=api('/v1/chat/completions',body,timeout=150)
    except (OSError, ValueError) as exc: error=str(exc)
    seconds=time.perf_counter()-start; after=memory(pid)
    first=((reply or {}).get('choices') or [{}])[0]; msg=first.get('message',{}); text=msg.get('content') or ''
    info=dict(source=source,image_sha256=sha(image) if image else None,dimensions=dim,limit=limit,seconds=seconds,before=before,after=after,
              finish=first.get('finish_reason'),reasoning_chars=len(msg.get('reasoning_content') or ''),usage=(reply or {}).get('usage'),timings=(reply or {}).get('timings'),
              chars=len(text),gzip_ratio=len(gzip.compress(text.encode()))/len(text.encode()) if text else None,error=error,reply=reply)
    save(out/(name+'.json'),info)
    if text:
        with (out/(name+'.md')).open('x',encoding='utf8') as f: f.write(text)
    print(name,info['finish'],info['chars'],info['usage'],round(seconds,2),error,flush=True)
    return text

def main():
    parser=argparse.ArgumentParser(); parser.add_argument('name'); parser.add_argument('--probe-only',action='store_true'); a=parser.parse_args()
    if not a.name.isascii() or not a.name.replace('-','').isalnum(): parser.error('simple run name required')
    models=api('/v1/models')['data']; model=next(x for x in models if x['id']==MODEL)
    assert 'image' in model['architecture']['input_modalities']
    props=api('/props'); assert props['model_alias']==MODEL and props['modalities']['vision']
    pid,=[p.pid for p in psutil.process_iter(['name']) if (p.info['name'] or '').lower()=='llama-server.exe' and any(c.status=='LISTEN' and c.laddr.port==8085 for c in p.net_connections())]
    cmd=psutil.Process(pid).cmdline(); assert '--mmproj' in cmd
    out=HERE/a.name; out.mkdir(exist_ok=False)
    msg=messages(None); templates={}
    for key,enabled in [('off',False),('on',True)]:
        templates[key]=api('/apply-template',dict(messages=msg,chat_template_kwargs={'enable_thinking':enabled}))['prompt']
    assert templates['off'].endswith('<think>\n\n</think>\n\n') and templates['on'].endswith('<think>\n'),templates
    save(out/'setup.json',dict(model=model,base_url=BASE+'/v1',process_cmdline=cmd,pid=pid,build=props['build_info'],memory=memory(pid),settings=SETTINGS,prompt=PROMPT,templates=templates))
    for i,code in enumerate(('TRIAL K7MT42','TRIAL P8WX61'),1):
        im=Image.new('RGB',(640,240),'white'); ImageDraw.Draw(im).text((34,54),code,fill='black',font=ImageFont.truetype(os.path.join(os.environ.get('WINDIR','C:/Windows'),'Fonts','arial.ttf'),72)); buf=io.BytesIO(); im.save(buf,format='PNG'); raw=buf.getvalue()
        (out/f'control-{i}.png').write_bytes(raw)
        result=measure(out,f'control-{i}',raw,pid,128,{'expected':code})
        print('control match:', code in result, flush=True)
    measure(out,'no-image',None,pid,128,{'control':'no image'})
    if a.probe_only: return
    for page in ('W12','W18','F16'):
        manifest=json.loads((ROOT/'benchmark_v32/run1'/page/'page.json').read_text(encoding='utf8'))
        path=ROOT/manifest['bundle']/'page.png'; raw=path.read_bytes(); assert sha(raw)==manifest['binding']['render_sha256']
        measure(out,page,raw,pid,4096,{'image':str(path.relative_to(ROOT)), 'binding':manifest['binding'],'dpi':180,'scope':'entire existing page rendering; no regions, text or layout heuristics in prompt'})
    save(out/'done.json',dict(controls=3,pages=3,final_memory=memory(pid)))

if __name__=='__main__':main()
