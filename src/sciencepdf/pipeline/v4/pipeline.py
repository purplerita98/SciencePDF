"""Resumable v4 side-by-side importer. Legacy artifacts are only read."""
import json
import os
import re
import shutil
import time
from pathlib import Path
from uuid import uuid4
import pdfplumber
from PIL import Image
from sciencepdf.extraction.core import pepper_client as pepper
from sciencepdf.extraction.core.pipeline import process
from sciencepdf.extraction.core.store import digest,key,encode
from sciencepdf.review.core.review import atomic_json, normalized_box

ROOT=Path(__file__).resolve().parents[4]
WORK=ROOT/'v4-work'

def progress(*args):
    try: print(*args,flush=True)
    except (OSError,ValueError): pass  # stdout is not a transaction boundary

def read(path): return json.loads(path.read_text(encoding='utf8'))

# Eine Seite ohne jeden Inhalt ist kein OCR-Fall: das Vision-Modell erfindet darauf Text.
# Automatisch ausgeschlossen wird nur ein Rendering mit genau einer Farbe (RGB-einfarbig);
# hellgraue Schrift, duenne Linien und kleine Stempel zaehlen als Inhalt. Messwerte
# (180 dpi): leere Seite 0 Inhaltspixel, schwaechste echte Textseite 0,94 %, Scans 6,6-7,6 %.
INK_TOLERANCE=3                 # Helligkeitsabstand zum Hintergrund, ab dem ein Pixel Inhalt ist

def ink_stats(image_path):
    with Image.open(image_path) as im:
        hist=im.convert('L').histogram()
    total=sum(hist);background=max(range(256),key=lambda value:hist[value])
    content=sum(hist[value] for value in range(256) if abs(value-background)>=INK_TOLERANCE)
    return dict(background=background,content_pixels=content,dark_pixels=sum(hist[:200]),
                total_pixels=total,ratio=(content/total if total else 0.0))

def blank_render(image_path,data):
    """(ist_leer, ink). Automatisch ausgeschlossen wird eine Seite nur dann, wenn das
    RGB-Rendering eindeutig inhaltslos ist - genau eine Farbe im ganzen Bild - und kein
    nativer Textblock existiert. Ein einzelnes fremdes Pixel ist bereits Inhalt, damit
    hellgraue Schrift, duenne Linien und kleine Stempel nie verloren gehen."""
    ink=ink_stats(image_path)
    with Image.open(image_path) as im:
        colors=im.convert('RGB').getcolors(maxcolors=2)
    ink['unique_colors']=len(colors) if colors is not None else '>2'
    if any((block.get('text') or '').strip() for block in data.get('blocks',())):
        return False,ink
    return bool(colors) and len(colors)==1,ink

def blank_record(out,image,config,server,source,ink):
    """Ersatz fuer den OCR-Aufruf: dieselbe Artefaktform, aber ohne Modell und ohne Text."""
    raw=image.read_bytes()
    atomic_json(out/'record.json',dict(text='',success=True,image_sha256=pepper.sha(raw),reply=None,
        error=None,finish='blank_page',seconds=0.0,usage=None,timings=None,config=config,server=server,
        source=source,transport=dict(error=None,failure_kind=None,seconds=0.0),outcome='blank_page',
        leader_warning=False,request_sha256=None,ocr_skipped='blank_page',ink=ink))
    (out/'page.md').write_bytes(b'')
    (out/'math.tex').write_text('% Unverified; do not compile automatically.\n',encoding='utf8')

def page_class(data,blank):
    """Operational classes, not semantic image recognition. OCR routing is independent."""
    if blank: return 'leer'
    profile=page_profile(data)
    if profile['native_text_blocks']: return 'text'
    return 'scan' if profile['largest_raster_fraction']>=0.60 else 'abbildung'

def page_profile(data):
    """Use original text and clipped raster coverage, not Tesseract output as native text."""
    page=data.get('page') or {}
    blocks=data.get('blocks',())
    texts=[b for b in blocks if b.get('kind')=='text' and (b.get('text') or '').strip()]
    rasters=[b for b in blocks if b.get('kind')=='image_region']
    x,y,r,d=page.get('bbox') or (0,0,0,0)
    area=(r-x)*(d-y)
    coverage=0.0
    if r>x and d>y:
        for block in rasters:
            if block.get('bbox'):
                l,t,e,b=block['bbox']
                coverage=max(coverage,max(0,min(r,e)-max(x,l))*max(0,min(d,b)-max(y,t))/area)
    return dict(route=page.get('route'),text_blocks=len(texts),
                native_text_blocks=sum(b.get('method')=='pdfplumber:text-line' or
                                       (not b.get('method') and page.get('route')!='ocr') for b in texts),
                image_regions=len(rasters),largest_raster_fraction=coverage,
                tables=sum(1 for b in blocks if b.get('kind')=='table'))

def page_metrics(page,status,dpi,timings,hints=None,page_class=None,profile=None,prior_events=0):
    """Einheitlicher Metrikblock je Seite (import-metrics-2).

    Trennt drei Arten von Arbeit, die frueher in einer Summe verschwanden:
      * neue Verarbeitung (Schritt 'published' in diesem Lauf)
      * Cache-Zugriff (Schritt 'cached', Dauer der Wiederverwendung)
      * historische Versuche (frueher begonnene/fehlgeschlagene Laeufe der Seite)
    """
    new=[item for item in timings if item['status']=='published']
    cached=[item for item in timings if item['status']=='cached']
    failed=[item for item in timings if item['status']=='failed']
    metrics=dict(schema='import-metrics-2',status=status,dpi=dpi,
                 page_class=page_class or ('leer' if status=='blank_page' else 'text'),
                 profile=profile or {},
                 step_seconds={item['step']:item['seconds'] for item in timings},
                 steps_cached=[item['step'] for item in cached],
                 total_seconds=round(sum(item['seconds'] for item in timings),3),
                 work=dict(new_seconds=round(sum(i['seconds'] for i in new),3),new_steps=[i['step'] for i in new],
                           cached_seconds=round(sum(i['seconds'] for i in cached),3),cached_steps=[i['step'] for i in cached],
                           failed_seconds=round(sum(i['seconds'] for i in failed),3),failed_steps=[i['step'] for i in failed]),
                 prior_timing_events=prior_events,
                 hints=hints)
    draft=page/'draft/record.json'
    if draft.is_file():
        try:
            record=read(draft)
        except Exception:
            record={}
        metrics['ocr_skipped']=record.get('ocr_skipped')
        metrics['draft_seconds']=(record.get('transport') or {}).get('seconds')
        usage=record.get('usage') or {}
        metrics['draft_tokens']=usage.get('completion_tokens') or usage.get('output_tokens')
    return metrics

def draft_step(out,image,config,server,pid,ref,blank,ink):
    """Nur bei praktisch leerem Render wird der Modellaufruf ersetzt - sonst bleibt alles."""
    if blank: return blank_record(out,image,config,server,ref,ink)
    return record(out,image,config,server,pid,ref)

def selection(spec,total):
    if spec=='all': return list(range(1,total+1))
    pages=set()
    for part in spec.split(','):
        m=re.fullmatch(r'([1-9]\d*)(?:-([1-9]\d*))?',part.strip())
        if not m: raise ValueError('Ungültige Seitenauswahl')
        a,b=int(m[1]),int(m[2] or m[1]);
        if not 1<=a<=b<=total: raise ValueError('Seite außerhalb des Dokuments')
        pages.update(range(a,b+1))
    return sorted(pages)

def checks(path): return {p.relative_to(path).as_posix():digest(p) for p in path.rglob('*') if p.is_file() and p.name!='_manifest.json'}

def stage(dest,action):
    if dest.exists():
        if read(dest/'_manifest.json')!=checks(dest): raise ValueError(f'Beschädigter Schritt: {dest}')
        return True
    dest.parent.mkdir(parents=True,exist_ok=True)
    suffix=uuid4().hex; temp=dest.with_name(f'{dest.name}.pending-{suffix}'); temp.mkdir()
    try:
        action(temp)
        atomic_json(temp/'_manifest.json',checks(temp)); os.rename(temp,dest)
    except Exception as exc:
        atomic_json(temp/'error.json',{'error':str(exc),'time_ns':time.time_ns()})
        os.rename(temp,dest.with_name(f'{dest.name}.failed-{suffix}')); raise
    return False

def safe_config(dpi,alternate,temperature,max_tokens,crop):
    if not 72<=dpi<=300 or alternate is not None and (not 72<=alternate<=300 or alternate==dpi): raise ValueError('DPI 72–300, Alternative muss abweichen')
    if not 0<=temperature<=1 or not 128<=max_tokens<=8192: raise ValueError('Ungültige Modellparameter')
    return dict(schema='4.0',dpi=dpi,alternate=alternate,crop=crop,settings=dict(pepper.SETTINGS,temperature=temperature,max_tokens=max_tokens),prompt=pepper.PROMPT,endpoint=pepper.BASE+'/v1',model=pepper.MODEL)

def identity(config):
    props=pepper.api('/props'); models=pepper.api('/v1/models')['data'];
    model=next((m for m in models if m['id']==pepper.MODEL),None)
    if model is None or 'image' not in model['architecture']['input_modalities']: raise ValueError(f'PepperOCR-VL fehlt auf {pepper.BASE}')
    return dict(id=model['id'],meta=model.get('meta'),build=props.get('build_info'),model_path=props.get('model_path'),default_generation_settings=props.get('default_generation_settings'))

MATH_FRAGMENT=re.compile(r'(\$\$[\s\S]+?\$\$|\$(?!\$)(?:\\.|[^$\n])+\$)')

def math_fragments(text):
    """Mathe-Fragmente in Dokumentreihenfolge, ohne die äußeren Begrenzer.
    Ein Durchgang mit finditer statt Alternation mit Lookbehind/Lookahead auf dem Rohstring:
    so bleiben auch direkt benachbarte Spans ($a$$b$) und maskierte Dollarzeichen ($\\$5$)
    vollständig; leere Fragmente werden nicht geschrieben."""
    fragments=[]
    for match in MATH_FRAGMENT.finditer(text):
        token=match.group(1)
        inner=token[2:-2] if token.startswith('$$') else token[1:-1]
        inner=inner.strip()
        if inner: fragments.append(inner)
    return fragments

def math_tex(text):
    """math.tex-Inhalt: Kommentarkopf, danach jedes Fragment als eigener, durch Leerzeilen
    getrennter Block (der erste Block haengt nie an der Kommentarzeile)."""
    fragments=math_fragments(text)
    return '% Unverified; do not compile automatically.\n'+('\n'+'\n\n'.join(fragments) if fragments else '')

def record(out,image,config,server,pid,source):
    from .ocr_attempt import call, repetitive_leader
    raw=image.read_bytes(); body=dict(config['settings'],model=pepper.MODEL,messages=pepper.messages(raw))
    reply, transport = call(out, body, timeout=config.get('timeout_seconds', 150))
    choices = (reply or {}).get('choices')
    choice = choices[0] if isinstance(choices, list) and choices and isinstance(choices[0], dict) else {}
    msg = choice.get('message')
    msg = msg if isinstance(msg, dict) else {}
    text = msg.get('content') if isinstance(msg.get('content'), str) else ''
    finish = choice.get('finish_reason')
    success = bool(not transport['error'] and text.strip() and finish=='stop' and not msg.get('reasoning_content'))
    outcome = 'draft' if success else transport['failure_kind'] or ('length' if finish=='length' else 'incomplete_response')
    atomic_json(out/'record.json',dict(text=text,success=success,image_sha256=pepper.sha(raw),reply=reply,
                error=transport['error'],finish=finish,seconds=transport['seconds'],usage=(reply or {}).get('usage'),
                timings=(reply or {}).get('timings'),config=config,server=server,source=source,transport=transport,
                outcome=outcome,leader_warning=repetitive_leader(text),request_sha256=pepper.sha(encode(body).encode())))
    (out/'page.md').write_bytes(text.encode('utf8'))
    (out/'math.tex').write_text(math_tex(text),encoding='utf8')
    if not success: raise ValueError(f'{outcome}: {transport["error"] or "Unvollständige Antwort: " + str(finish)}')

def do_import(pdf,spec,dpi=180,alternate=None,temperature=0,max_tokens=4096,crop=False,workspace=WORK,primary_only=False, *, timeout_seconds=150, extraction_workspace=None):
    import psutil
    pdf=pdf.resolve(strict=True); workspace=workspace.resolve()
    if not workspace.is_relative_to(WORK.resolve()): raise ValueError('Nur v4-work ist als Ausgabe zulässig')
    config=safe_config(dpi,alternate,temperature,max_tokens,crop)
    server=identity(config)
    config['server']=server
    config['timeout_seconds']=timeout_seconds
    config['implementation']={p.name:digest(p) for p in Path(__file__).parent.glob('*.py') if p.name in ('pipeline.py','ocr_attempt.py','control.py','policy.py','scancontrol.py','figure43.py','derivation.py')}
    config['geometry_implementation']={s:digest(Path(__file__).resolve().parents[2]/'extraction/core'/s) for s in ('scan.py','layout_grid.py')}
    pid,=[p.pid for p in psutil.process_iter(['name']) if (p.info['name'] or '').lower()=='llama-server.exe' and any(x.status=='LISTEN' and x.laddr.port==int(os.environ.get('SCIENCEPDF_PEPPER_PORT', '8085')) for x in p.net_connections())]
    sha=digest(pdf)
    with pdfplumber.open(pdf) as doc: total=len(doc.pages)
    pages=selection(spec,total); rev=key(config); run=workspace/sha/rev
    run.mkdir(parents=True,exist_ok=True)
    meta=dict(schema='4.0',document_id=sha,version=rev,pdf=str(pdf),page_count=total,config=config,chapters=None)
    if not (run/'document.json').exists(): atomic_json(run/'document.json',meta)
    if read(run/'document.json')!=meta: raise ValueError('Dokumentidentität/Quellpfad weicht ab')
    progress(run)
    failed=0
    for n in pages:
        page=run/f'p{n:06}'; t=time.perf_counter(); changes=[]; timings=[]
        # Historische Versuche zaehlen, bevor dieser Lauf eigene Journaleintraege schreibt.
        prior_events=len(list((page/'timing').glob('*.json'))) if (page/'timing').is_dir() else 0
        try:
            def source(p,res):
                if digest(pdf)!=sha: raise ValueError('Original verändert')
                bundle,data,_=process(pdf,n,extraction_workspace or workspace/'extraction',dpi=res)
                if data['document']['sha256']!=sha: raise ValueError('Original verändert')
                for file in ('page.png','page.json','manifest.json'): shutil.copyfile(bundle/file,p/file)
            def state(name,fn):
                atomic_json(page/'status.json',dict(status=name,physical=n))
                journal=page/'timing';journal.mkdir(exist_ok=True); event=journal/(uuid4().hex+'.json');started=time.time_ns()
                atomic_json(event,dict(step=name,started_ns=started,status='started'))
                mark=time.perf_counter()
                try: cached=stage(page/name,fn)
                except Exception:
                    atomic_json(event,dict(step=name,started_ns=started,seconds=time.perf_counter()-mark,status='failed'));raise
                spent=time.perf_counter()-mark
                changes.append([name,cached]);timings.append(dict(step=name,seconds=round(spent,3),status='cached' if cached else 'published'))
                atomic_json(event,dict(step=name,started_ns=started,seconds=spent,status='cached' if cached else 'published'))
            page.mkdir(exist_ok=True)
            state('source',lambda p:source(p,dpi)); image=page/'source/page.png'; data=read(page/'source/page.json')
            ref=dict(document_id=sha,physical=n,version=rev,image_sha256=digest(image),scope='page')
            blank,ink=blank_render(image,data)
            klass=page_class(data,blank); profile=page_profile(data)
            state('draft',lambda p:draft_step(p,image,config,server,pid,ref,blank,ink))
            if primary_only:
                metrics=page_metrics(page,'blank_page' if blank else 'draft',dpi,timings,page_class=klass,profile=profile,prior_events=prior_events)
                metrics['wall_seconds']=round(time.perf_counter()-t,3)
                atomic_json(page/'status.json',dict(status=metrics['status'],physical=n,steps=changes,
                    seconds=metrics['wall_seconds'],metrics=metrics)); progress(n,'draft',changes);continue
            from .control import analyze
            def control(p,source_path,draft):
                value=analyze(read(source_path/'page.json'),(source_path/'page.png').read_bytes(),read(draft/'record.json')['text'])
                from .figure43 import preserve
                value['figure_assets']=preserve(p,read(source_path/'page.json'),source_path/'page.png',value,pdf)
                atomic_json(p/'result.json',value)
            state('control',lambda p:control(p,page/'source',page/'draft'))
            hints=read(page/'control/result.json')['hints']
            from .policy import escalation
            alt_reason,crop_hint=(None,None) if blank else escalation(hints)
            if alt_reason and alternate:
                state('alternate-source',lambda p:source(p,alternate))
                alt=page/'alternate-source/page.png'; altref=dict(ref,image_sha256=digest(alt),dpi=alternate,reason=alt_reason)
                state('alternative',lambda p:record(p,alt,config,server,pid,altref))
                state('alternate-control',lambda p:control(p,page/'alternate-source',page/'alternative'))
            if crop_hint and crop:
                box=crop_hint['bbox']
                if box:
                    def crop_step(p):
                        with Image.open(image) as im:
                            a,b,c,d=map(int,box)
                            if not 0<=a<c<=im.width or not 0<=b<d<=im.height: raise ValueError('Ungültige Quellbox')
                            im.crop((a,b,c,d)).save(p/'crop.png')
                        record(p,p/'crop.png',config,server,pid,dict(ref,reason=crop_hint['type'],scope='region',bbox=[a,b,c,d],coordinate_space='render_px'))
                    state('crop',crop_step)
            status='blank_page' if blank else ('review_required' if hints else 'no_automatic_conflict')
            metrics=page_metrics(page,status,dpi,timings,len(hints),page_class=klass,profile=profile,prior_events=prior_events)
            metrics['wall_seconds']=round(time.perf_counter()-t,3)
            atomic_json(page/'status.json',dict(status=status,physical=n,steps=changes,seconds=metrics['wall_seconds'],hints=len(hints),visual_verified=False,
                metrics=metrics,**({'blank_page':True,'ink':ink} if blank else {}))); progress(n,status,changes)
        except Exception as exc:
            failed+=1
            metrics=page_metrics(page,'failed',dpi,timings,prior_events=prior_events);metrics['wall_seconds']=round(time.perf_counter()-t,3)
            atomic_json(page/'status.json',dict(status='failed',physical=n,error=str(exc),steps=changes,seconds=metrics['wall_seconds'],metrics=metrics)); progress(n,'failed',exc)
    return failed,run
