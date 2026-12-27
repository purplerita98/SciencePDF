"""Local SciencePDF app backend; no automatic review or model server startup."""
import difflib,hashlib,json,os,re,secrets,shutil,socket,subprocess,sys,threading,time,unicodedata,uuid,psutil
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit,parse_qs
from . import q2e,knowledge_store,web
from .book_library import Library
from .document_outline import (OUTLINE_SCHEMA, document_outline, outline_fingerprint,
                               outline_is_fresh, source_stats)
from .page_review import ROLE_GROUPS, present as present_page
from .triage import CONTAINER_KINDS, PROFILES, evaluate_unit, informational_notes, page_meta_from_disk, triage_run, unit_from_nodes
from . import derivation, page_timing
import traceback
from .import_job import options
from .pipeline import selection
from sciencepdf.review.core.review import atomic_json
from .review_gate import anchor_covers_node, check_route
from .review_engine import ReviewEngine, reset_checked
from .q2g import Controller as Q2GController, offered_regions
from sciencepdf import paths
ROOT=Path(__file__).resolve().parents[4]
APP=ROOT/'ui-work/quality-q2f';WORK=ROOT/'v4-work/sciencepdf-app'
RUNS=APP/'review-runs';JOBS=APP/'jobs';STORES=APP/'knowledge'
HTML=Path(__file__).with_name('q2f.html')
ASSETS=(paths.webui_dir()/'assets').resolve()
# Laufende Softwareversion: einmal beim Start aus den tatsaechlich geladenen Dateien.
VERSION='4.0-h3.2'
BUILD_FILES=('q2f.py','q2f.html','page-review.js','math-render.js', 'page-review.css')
def build_digest(base=HTML.parent):
 d=hashlib.sha256()
 for name in BUILD_FILES:d.update(name.encode('utf8')+b'\0'+(Path(base)/name).read_bytes()+b'\0')
 return d.hexdigest()
BUILD_SHA256=build_digest()
STARTED_NS=time.time_ns()

def asset_path(name):
 # Whitelist: genau ein freigegebenes Asset, aufgeloest und gegen Traversal geprueft.
 if name!='mathjax-3.2.1.js':raise ValueError('Asset nicht freigegeben')
 p=(ASSETS/name).resolve()
 if p.name!=name or p.parent!=ASSETS or not p.is_file():raise ValueError('Asset nicht verfügbar: %s (SCIENCEPDF_WEBUI setzen)'%(ASSETS/name))
 return p


def valid_job_id(value):
 if not re.fullmatch('[0-9a-f]{32}',str(value)):raise ValueError('Ungültige ID')
 return value

def h(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def load(p):return json.loads(Path(p).read_text(encoding='utf8'))
def source_artifact(path,page):
 # Ein Quellenartefakt ist Beweismittel: fehlt oder bricht es, ist die Antwort 500.
 raw=web._read(path,page,'source','page.json')
 if raw is None:raise web._Problem(500,'Quellenartefakt fehlt: page.json nicht lesbar')
 try:s=json.loads(raw)
 except ValueError:raise web._Problem(500,'Quellenartefakt unlesbar: page.json ist kein JSON') from None
 if not isinstance(s,dict) or not isinstance(s.get('page'),dict) or not isinstance(s.get('blocks'),list):
  raise web._Problem(500,'Quellenartefakt unvollständig: Seitenkopf oder Blöcke fehlen')
 return s
def write(p,x):
 p=Path(p);p.parent.mkdir(parents=True,exist_ok=True);t=p.with_name('.'+p.name+'.'+uuid.uuid4().hex);t.write_text(json.dumps(x,ensure_ascii=False,indent=2),encoding='utf8');os.replace(t,p)
def safe_run(run_id):
 r=RUNS/valid_job_id(run_id)
 if r.is_symlink() or not r.is_dir() or not r.resolve().is_relative_to(RUNS.resolve()):raise ValueError('Arbeitskopie nicht gefunden')
 return r

def triage_profile_param(query,key='triage_profile'):
 # Query-Wert der Triage: nur bekannte Profile. Alles andere ist ein Clientfehler (400),
 # kein Bestandsfehler - deshalb _BadRequest und nicht ValueError. Der Schluessel ist
 # Parameter: die Seitenroute liest `triage_profile`, die Queue-Uebersicht `profile`.
 value=(query.get(key) or ['native'])[0]
 if value not in PROFILES:raise web._BadRequest('Unbekanntes Triage-Profil %r (erlaubt: %s)'%(value,', '.join(PROFILES)))
 return value

def _outline_stats(root,pages):
    """Mtime/Groesse der Quelldateien: billiger Cache-Schluessel ohne Inhalte zu lesen."""
    root=Path(root);entries=[]
    for name in ('document.json',):
        path=root/name
        if path.exists():
            stat=path.stat();entries.append((name,stat.st_mtime_ns,stat.st_size))
    for page in pages:
        status=root/page/'status.json'
        if status.exists():
            stat=status.stat();entries.append((page+'/status.json',stat.st_mtime_ns,stat.st_size))
        control=root/page/'control'
        if control.is_dir():
            for item in sorted(control.glob('*')):
                if item.is_file():
                    stat=item.stat();entries.append((page+'/control/'+item.name,stat.st_mtime_ns,stat.st_size))
    return source_stats(entries)

OUTLINE_MODES=('auto','semantic','parity')
def outline_mode_param(query,key='mode'):
    # Gliederungsmodus: nur bekannte Modi, alles andere ist ein Clientfehler (400).
    value=(query.get(key) or ['auto'])[0]
    if value not in OUTLINE_MODES:
        raise web._BadRequest('Unbekannter Gliederungsmodus %r (erlaubt: %s)'%(value,', '.join(OUTLINE_MODES)))
    return value

def _journal_signature(root,page):
    """Revision und Signatur des Seitenjournals - nur Verzeichnis und Stat, kein Replay."""
    review=Path(root)/'review';directory=review/page;entries=[]
    if web._plain(review,folder=True) and web._plain(directory,folder=True):
        for item in sorted(directory.iterdir()):
            if re.fullmatch(r'[0-9]{12}\.json',item.name) and web._plain(item):
                stat=item.stat();entries.append([item.name,stat.st_size,stat.st_mtime_ns])
    digest=hashlib.sha256(json.dumps(entries,separators=(',',':')).encode('utf8')).hexdigest()
    return {'revision':len(entries),'journal':digest}

def _outline_fingerprint(root,pages,mode):
    """Zustands-Fingerabdruck ueber alle Seiten: Schema, Modus, Revision/Journal, Quellen."""
    root=Path(root)
    signatures=[dict(page=page,**_journal_signature(root,page)) for page in pages]
    return outline_fingerprint(signatures,mode=mode,sources=_outline_stats(root,pages))


def _attach_triage(run_dir,page_id,payload,profile='native'):
 """Ergaenzt die Seitenantwort um die Triage-Einstufung je Einheit (rein lesend).

 `auto_pass` ist eine Routingeinstufung und **keine** Freigabe: `state`, `approved`,
 Regionsbindung und Freigabehistorie einer Einheit bleiben unveraendert; die Triage
 schreibt nichts und oeffnet keinen Waechterpfad (review_gate/notebook unberuehrt)."""
 if profile not in PROFILES:raise ValueError('Unbekanntes Triage-Profil %r (erlaubt: %s)'%(profile,', '.join(PROFILES)))
 meta=page_meta_from_disk(Path(run_dir)/page_id)
 summary=dict(profile=profile,auto_pass=0,review_required=0,clean=False,
              informational=informational_notes(meta,profile=profile))
 auto_pass=review_required=0
 for unit in payload.get('units') or []:
  # Struktur-Container tragen keinen eigenen Inhalt; die Triage ueberspringt sie wie im CLI.
  if type(unit) is not dict or unit.get('kind') in CONTAINER_KINDS:continue
  decision,reasons=evaluate_unit(meta,unit_from_nodes(unit.get('id'),unit.get('kind'),
                                                      [dict(kind=unit.get('kind'),text=unit.get('text'))]),profile=profile)
  unit['triage_decision']=decision;unit['triage_reasons']=reasons
  if decision=='auto_pass':auto_pass+=1
  else:review_required+=1
 summary.update(auto_pass=auto_pass,review_required=review_required,clean=review_required==0)
 payload['triage']=summary
 return payload

# Aktionen, die Gruppen anlegen/entfernen: die UI bekommt die vollstaendige Unit-Liste,
# weil sich Reihenfolge und Anzahl aendern koennen.
STRUCTURAL_ACTIONS=('add_unit','remove_unit','insert_table_row')

def write_patch(engine,page,event,*,full=False):
 """Frischer Schreib-Patch nach einer Seitenaktion (rein lesend, kein Journal).

 Liefert die neue Seitenrevision, frische Schreib-Belege (snapshot/receipt) fuer alle
 Gruppen und die frisch projizierte Units der beruehrten Gruppen. So koennen einzelne
 Karten ohne Vollreload aktualisiert werden; `full=True` liefert alle Units (Struktur)."""
 view,snap,control=engine.knowledge_snapshot(page)
 pages=engine.pages()
 source=source_artifact(engine.path,page)
 status=web._object(web._read(engine.path,page,'status.json'))
 fresh=present_page(view,snap,control,pages,source,(status or {}).get('metrics'))
 touched=set()
 if isinstance(event,dict):
  gid=event.get('group_id')
  if isinstance(gid,str):touched.add(gid)
  for item in event.get('items') or []:
   if isinstance(item,dict) and isinstance(item.get('group_id'),str):touched.add(item['group_id'])
 units=[u for u in fresh.get('units') or [] if full or u.get('id') in touched]
 return dict(revision=view['revision'],full_units=bool(full),
             envelope=[dict(id=g['id'],revision=g['revision'],snapshot=g['snapshot'],receipt=g['receipt'])
                       for g in view['groups']],
             units=units)

def triage_overview(run,profile='native'):
 """Triage je Seite fuer die Queue-Navigation: ein Lauf, rein lesend, ohne Schreibpfad."""
 result=triage_run(Path(run),profile=profile);queued={}
 for item in result['queue']:queued.setdefault(item['page'],[]).append(item['unit_id'])
 rows=[]
 for page in sorted(d.name for d in Path(run).iterdir() if d.is_dir() and d.name.startswith('p')):
  open_units=queued.get(page,[])
  rows.append(dict(page=page,review_required=len(open_units),clean=not open_units))
 counts=result['counts']
 return dict(run=Path(run).name,profile=profile,
             counts=dict(pages=counts['pages'],units=counts['units'],auto_pass=counts['auto_pass'],
                         review_required=counts['review_required'],clean_pages=counts['pages_clean'],
                         pages_unreadable=counts['pages_unreadable']),
             informational=result['informational'],pages=rows)

def norm(s):
 s=unicodedata.normalize('NFC',str(s)).lower()
 for a,b in [(r'\wedge','∧'),(r'\land','∧'),(r'\vee','∨'),(r'\lor','∨'),(r'\neg','¬'),(r'\times','×')]:s=s.replace(a,b)
 return ''.join(c for c in s if c.isalnum() or c in '×∧∨¬+−—-=<>≤≥')
def grid(node,index):
 rows=[[index[c]['text'] for c in index[r]['children']] for r in node['children']]
 if len(rows)!=node['shape']['rows'] or any(len(r)!=node['shape']['columns'] for r in rows):raise ValueError('Ungültige Draftmatrix')
 return rows
ROLE_LABELS={ident:label for _, roles in ROLE_GROUPS for ident,label,_,_ in roles}
# Node types with an own text line the source comparison can address. List items and
# captions used to be excluded even though their text is a single original line.
COMPARE_KINDS={'heading','paragraph','table','display_math','list_item','caption'}
 # Der Randstreifen (18 %) steht einmal in source_candidates.MARGIN_SHARE; die zweite
 # Grenze hier hat dieselbe Frage anders beantwortet und ist entfallen.

def compare(run,page,node_id):
 from .source_candidates import CandidatePage
 if not re.fullmatch('p[0-9]{6}',page) or not re.fullmatch(r'(?:d[0-9]{4,}|s[0-9a-f]{32})',node_id):raise ValueError('Ungültige Seite oder Knoten')
 # Existing engine verifies bound inputs before any comparison.
 engine=ReviewEngine(run);view,_,ctl=engine.knowledge_snapshot(page)
 if not view['reviewable']:raise ValueError('Seitenbindung nicht gültig')
 p=Path(run)/page;source=source_artifact(engine.path,page);current={n['id']:n['text'] for n in view['nodes']}
 nodes={n['id']:dict(n,text=current[n['id']]) for n in ctl['nodes']};n=nodes.get(node_id)
 g=next((g for g in view['groups'] if g['id']==node_id),None)
 if not n or not g or n['kind'] not in COMPARE_KINDS:raise ValueError('Knoten für den Quellenvergleich nicht verfügbar')
 geom={x['block_id']:x['bbox'] for x in ctl['geometry'] if x.get('coordinate_space')=='render_px' and x.get('page_ref',{}).get('render_sha256')==view['image_sha256']};blocks=source['blocks']
 result={'page':page,'node':node_id,'revision':view['revision'],'snapshot':g['snapshot'],
         'size_px':view['size_px'],'image_sha256':view['image_sha256'],'role_label':ROLE_LABELS.get(n.get('role')),
         'kind':n['kind'],'draft_text':n.get('text'),'draft_rows':None,'candidates':[],'references':[],
         'source_candidates_open':None,'warning':'Unbestätigte Kandidaten; Ähnlichkeit belegt keine Instanzidentität.'}
 # Use historical visual references only when page image AND draft match exactly.
 refs=ROOT/'ui-work/quality-q1/reference';ref24=ROOT/'ui-work/quality-q2b/reference/p000024.json';diag=ROOT/'ui-work/quality-q2c-terra/p24-grid-diagnostic.json'
 if page=='p000023' and (refs/'p000023.json').is_file() and (refs/'alignment.json').is_file():
  reference=load(refs/'p000023.json');alignment=load(refs/'alignment.json')
  if h(p/'source/page.png')==reference['source']['image_sha256'] and h(p/'draft/page.md')==alignment['draft_sha256'] and source['document']['sha256']==reference['source']['pdf_sha256']:
   for rr in reference['regions']:
    lines=alignment['lines'].get(rr['id']); own=n['line_range']
    if lines and own and max(lines[0],own[0])<=min(lines[1],own[1]):result['references'].append(dict(rr,note='Historische Q1-Bildreferenz; keine neue Freigabe'))
 if page=='p000024' and ref24.is_file() and diag.is_file():
  reference=load(ref24);old=ROOT/'ui-work/manual-review-check/p000024/draft/page.md'
  if old.is_file() and (refs/'p000023.json').is_file() and source['document']['sha256']==load(refs/'p000023.json')['source']['pdf_sha256'] and h(p/'source/page.png')==reference['image_sha256'] and h(p/'draft/page.md')==h(old):
   diagnostic=load(diag)
   for mapping in diagnostic['comparisons']:
    if mapping['draft_id']==node_id:
     rr=dict(next(x for x in reference['regions'] if x['id']==mapping['region']))
     if rr['id']=='R24-T1':rr['box']=diagnostic['confirmed_visual_box_correction']['box']
     rr['note']='Historische Q2B-Bildreferenz; Zuordnung über dokumentierte Reihenfolge, keine neue Freigabe'
     result['references'].append(rr)
 if n['kind']=='table':
  rows=grid(n,nodes);result['draft_rows']=rows
  for b in blocks:
   if b['kind']=='table' and b['id'] in geom:
    a=json.dumps([[norm(c) for c in r] for r in rows]);z=json.dumps([[norm(c) for c in r] for r in b['rows']]);score=difflib.SequenceMatcher(None,a,z).ratio()
    result['candidates'].append({'ids':[b['id']],'bbox':geom[b['id']],'source_rows':b['rows'],'score':round(score,3),'confirmed':False,
                                 'basis':'table_cells','rank':1})
  result['candidates']=sorted(result['candidates'],key=lambda x:(x['rank'],-(x['score'] or 0),len(x['ids']),x['ids']))[:7]
 else:
  page_candidates=CandidatePage(view,ctl,source);result['candidates']=page_candidates.candidates(node_id)
  # Anzeige-Wahrheit getrennt von der Kandidaten-Geometrie: die Kandidatenliste bleibt
  # byte-gleich zum gespeicherten Stand (Provenienz-Guard der Sample-Tests). Deckt ein
  # gematchter Textanker den Einheitstext mit genau diesen Bloecken vollstaendig, ist der
  # Kandidat die Struktur der Einheit - keine Huelle.
  result['complete_native_anchor_ids']=[list(c['ids']) for c in result['candidates']
                                        if anchor_covers_node(ctl,blocks,node_id,c.get('ids'))]
  result['source_candidates_open']=page_candidates.open_reason(node_id)
 return result

def knowledge_source(run,store,unit):
 state=q2e.sync(run,store);return q2e.open_version(run,store,state['snapshot_sha256'],unit)
def knowledge_search(run,store,query):
 if not query.strip() or len(query)>200:raise ValueError('Suchtext 1–200 Zeichen')
 state=q2e.sync(run,store);p=knowledge_store.collect(run);units={x['unit_id']:x for x in p['units']}; hits=[];seen=set()
 for n in p['nodes']:
  uid=n['unit_id'];u=units[uid]
  if uid in seen or u['verification_class']!='verified_region' or query.casefold() not in (n.get('text') or '').casefold():continue
  hit=q2e.open_version(run,store,state['snapshot_sha256'],uid)
  seen.add(uid);hits.append(hit)
  if len(hits)>=20:break
 return {'results':hits,'snapshot_sha256':state['snapshot_sha256'],'notice':'Nur als verifiziert klassifizierte Quellen; Inhalt nicht automatisch wahr.'}

def process_alive(job):
 try:
  p=psutil.Process(job['child_pid'])
  return abs(p.create_time()-job['child_started'])<.01 and p.is_running()
 except (KeyError,ValueError,psutil.Error):return False

def create_copy(import_run,job_id):
 dest=RUNS/valid_job_id(job_id)
 if dest.exists():
  if dest.is_symlink() or not dest.is_dir():raise ValueError('Unsichere vorhandene Arbeitskopie')
  for f in import_run.rglob('*'):
   if f.is_file():
    copied=dest/f.relative_to(import_run)
    if copied.is_symlink() or not copied.is_file() or h(f)!=h(copied):raise ValueError('Vorhandene Arbeitskopie weicht ab; nicht überschrieben')
  return dest
 tmp=RUNS/('.pending-'+job_id)
 if tmp.exists():raise ValueError('Unvollständige Arbeitskopie vorhanden')
 RUNS.mkdir(parents=True,exist_ok=True);shutil.copytree(import_run,tmp)
 if (tmp/'review').exists():shutil.rmtree(tmp);raise ValueError('Import-Run hat unerwartete Reviews')
 # Every copied source file is byte-identical before publication.
 for f in import_run.rglob('*'):
  if f.is_file() and h(f)!=h(tmp/f.relative_to(import_run)):shutil.rmtree(tmp);raise ValueError('Arbeitskopie unvollständig')
 os.replace(tmp,dest);return dest

class App:
 def __init__(self,port):self.port=port;self.host=f'127.0.0.1:{port}';self.token=secrets.token_hex(32);self.lock=threading.Lock();self.running={};self.reviews={};self.q2g=Q2GController(safe_run,compare,norm);self.library=Library(APP,RUNS,safe_run,ReviewEngine)
 def candidate_preview(self,run,page,node,ids):return self.q2g.preview(run,page,node,ids=ids)
 def version_info(self):
  # Nur lesend, ohne Pfade oder Geheimnisse; PID und Startzeit des laufenden Prozesses.
  return {'version':VERSION,'build_sha256':BUILD_SHA256,'pid':os.getpid(),'started_ns':STARTED_NS,
          'python':sys.version.split()[0],'port':self.port}
 def job(self,jid):return load(JOBS/valid_job_id(jid)/'job.json')
 def save(self,j):write(JOBS/j['id']/'job.json',j)
 def forget(self,jid):
  # Importprotokoll (Auftrag + import.log) in den Papierkorb legen: der Eintrag verschwindet
  # aus der Bibliothek, die Review-Arbeitskopie unter RUNS/ bleibt unberuehrt.
  jid=valid_job_id(jid);folder=JOBS/jid
  if not (folder/'job.json').is_file():raise web._Problem(404,'Importprotokoll nicht gefunden')
  j=load(folder/'job.json')
  with self.lock:
   if jid in self.running or (j.get('status')=='running' and process_alive(j)):
    raise web._Problem(409,'Laufender Import kann nicht gelöscht werden')
   target=JOBS/'.trash'/(jid+'-'+time.strftime('%Y%m%dT%H%M%S'))
   target.parent.mkdir(parents=True,exist_ok=True)
   shutil.move(str(folder),str(target))
   # Eine Arbeitskopie ohne Seitenverzeichnis ist der Rest desselben abgebrochenen Imports;
   # sie wandert mit in den Papierkorb statt als leerer Eintrag stehen zu bleiben.
   copy=RUNS/jid;stub=False
   if copy.is_dir() and not any(p.is_dir() and re.fullmatch('p[0-9]{6}',p.name) for p in copy.iterdir()):
    shutil.move(str(copy),str(target/'review-copy'));stub=True
  return {'deleted':jid,'moved_to':str(target.relative_to(JOBS)),'empty_copy':stub}
 def start(self,pdf,pages,existing=None,*,retry=None,manual=None,recover_only=False,fallback=None):
  import pdfplumber
  with self.lock:
   if self.running or any(j.get('status')=='running' and process_alive(j) for j in self.list_jobs()):raise ValueError('Es läuft bereits ein Import')
   path=Path(pdf).resolve(strict=True)
   if not path.is_file() or path.suffix.lower()!='.pdf':raise ValueError('Bitte vorhandenes PDF auswählen')
   if type(pages) is not str or not re.fullmatch(r'[0-9,\- ]{1,100}',pages):raise ValueError('Seitenauswahl z.B. 23-24')
   sha=h(path)
   with pdfplumber.open(path) as document:count=len(document.pages)
   nums=selection(pages,count)
   if max(nums)>999999:raise ValueError('Seitenindex zu groß')
   jid=valid_job_id(existing) if existing else uuid.uuid4().hex
   default=options(fallback) if fallback is not None else dict(temperature=0.8,max_tokens=8192)
   manual=options(manual)
   if existing:
    old=self.job(jid)
    if old['pdf']!=str(path) or old['pages']!=pages or old['pdf_sha256']!=sha:raise ValueError('Wiederaufnahme: PDF oder Parameter geändert')
    if process_alive(old):raise ValueError('Vorheriger Importprozess läuft noch')
    if old.get('run_id') and old.get('import_schema')!='q2j-import-1':raise ValueError('Abgeschlossene Reviewkopie bleibt unverändert')
   else:old={}
   states={str(n):dict(status='waiting') for n in nums}
   if old.get('page_states'):
    if set(old['page_states'])!=set(states):raise ValueError('Seiteninventar widersprüchlich')
    states=old['page_states']
   if retry is not None and (type(retry) is not list or not retry or any(type(n) is not int or str(n) not in states or states[str(n)]['status'] not in ('failed','processing') for n in retry)):
    raise ValueError('Nur fehlgeschlagene Seiten können ausgewählt werden')
   jobfile=JOBS/jid/'job.json'
   if existing and not old.get('import_schema'):
    legacy=jobfile.with_name('legacy-job.json')
    if not legacy.exists():
     with legacy.open('xb') as out:out.write(jobfile.read_bytes())
   j=dict(old,id=jid,pdf=str(path),pdf_sha256=sha,pages=pages,status='running',run_id=old.get('run_id'),
          started_ns=old.get('started_ns',time.time_ns()),processing_started_ns=time.time_ns(),
          import_schema='q2j-import-1',page_states=states,page_count=count,manual=manual,
          fallback=old.get('fallback',default),recover_only=recover_only,
          retry_pages=sorted(set(retry if retry is not None else (n for n in nums if states[str(n)]['status']!='imported'))))
   for k in ('child_pid','child_started','finished_ns','error'):j.pop(k,None)
   atomic_json(jobfile,j);self.running[jid]=True
   threading.Thread(target=self.worker,args=(jid,jobfile),daemon=True).start();return j
 def worker(self,jid,jobfile):
  try:
   from sciencepdf.extraction.core.extract import LOCAL_POPPLER as _LP;env=os.environ.copy();env.pop('PYTHONPATH',None);env.pop('PYTHONHOME',None);_pop=os.environ.get('SCIENCEPDF_POPPLER_BIN') or (str(_LP.parent) if _LP and _LP.parent.is_dir() else '');env['PATH']=(_pop+os.pathsep+env['PATH']) if _pop else env['PATH']
   cmd=[sys.executable,'-X','utf8','-B','-m','sciencepdf.pipeline.v4.import_job',str(jobfile),str(WORK),str(RUNS),str(ROOT)]
   with jobfile.with_name('import.log').open('a',encoding='utf8') as out:
    out.write('\n--- Q2J: seitenweise Veröffentlichung ---\n');out.flush()
    subprocess.run(cmd,cwd=ROOT,env=env,stdout=out,stderr=subprocess.STDOUT,check=True)
  except Exception as exc:
   j=load(jobfile)
   if j['status']=='running':
    j.update(status='partial' if any(x['status']=='imported' for x in j['page_states'].values()) else 'failed',error=str(exc),finished_ns=time.time_ns())
    for state in j['page_states'].values():
     if state['status']=='processing':state.update(status='failed',error='Importprozess unterbrochen')
    atomic_json(jobfile,j)
  finally:
   with self.lock:self.running.pop(jid,None)
 def list_jobs(self):
  if not JOBS.exists():return []
  out=[]
  for p in JOBS.glob('*/job.json'):
   try:
    j=load(p)
    if j['status']=='running' and j['id'] not in self.running and not process_alive(j):
     j['status']='partial' if any(s['status']=='imported' for s in j.get('page_states',{}).values()) else 'interrupted'
     for state in j.get('page_states',{}).values():
      if state['status']=='processing':state.update(status='failed',error='Importprozess unterbrochen')
    out.append(j)
   except Exception:continue
  return sorted(out,key=lambda x:x.get('started_ns') if type(x.get('started_ns')) is int else 0,reverse=True)
 def adopt(self,source):
  src=Path(source).resolve(strict=True)
  if not src.is_relative_to((ROOT/'ui-work').resolve()) or src.is_relative_to(APP.resolve()):raise ValueError('Nur bestehende Projekt-Arbeitskopien außerhalb der App')
  if src.is_junction() or any(f.is_symlink() or f.is_junction() for f in src.rglob('*')):raise ValueError('Arbeitskopie enthält Links oder Junctions')
  pack=q2e.collect_checked(src)
  rid=uuid.uuid4().hex;RUNS.mkdir(parents=True,exist_ok=True);tmp=RUNS/('.adopt-'+rid);dest=RUNS/rid
  try:
   shutil.copytree(src,tmp)
   files=[f for f in src.rglob('*') if f.is_file()]
   if any(h(f)!=h(tmp/f.relative_to(src)) for f in files):raise ValueError('Quelle änderte sich während der Kopie')
   copied=q2e.collect_checked(tmp)
   if copied['content_sha256']!=pack['content_sha256']:raise ValueError('Reviewstand veränderte sich während der Kopie')
   os.replace(tmp,dest)
   doc=load(dest/'document.json');j={'id':rid,'pdf':doc['pdf'],'pdf_sha256':doc['document_id'],'pages':'bestehender Reviewstand','status':'ready','run_id':rid,'started_ns':time.time_ns(),'adopted_from':str(src),'adopted_snapshot':pack['content_sha256'],'notice':'Bestehende Reviewereignisse unverändert übernommen; keine neuen Freigaben.'};self.save(j);return j
  except Exception:
   if tmp.exists():shutil.rmtree(tmp)
   raise
 def review(self,run_id):
  run=safe_run(run_id)
  with self.lock:
   existing=self.reviews.get(run_id)
   if existing and existing[0].poll() is None:return {'url':existing[1]}
   sock=socket.socket();sock.bind(('127.0.0.1',0));port=sock.getsockname()[1];sock.close()
   proc=subprocess.Popen([sys.executable,'-X','utf8','-B','-m','sciencepdf.pipeline.v4.review_ui',str(run),'--port',str(port)],cwd=ROOT,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
   url=f'http://127.0.0.1:{port}/';self.reviews[run_id]=(proc,url)
   for _ in range(40):
    if proc.poll() is not None:raise ValueError('Gruppenübersicht (Altbestand) konnte nicht gestartet werden')
    s=socket.socket();s.settimeout(.1);rc=s.connect_ex(('127.0.0.1',port));s.close()
    if rc==0:return {'url':url}
    time.sleep(.05)
   proc.terminate();raise ValueError('Gruppenübersicht (Altbestand) antwortet nicht')
 def close(self):
  for p,_ in self.reviews.values():
   if p.poll() is None:p.terminate()

class Handler(BaseHTTPRequestHandler):
 def log_message(self,*args):pass
 def send(self,status,data,typ='application/json; charset=utf-8'):
  b=data if isinstance(data,bytes) else json.dumps(data,ensure_ascii=False).encode('utf8');self.send_response(status);self.send_header('Content-Type',typ);self.send_header('Content-Length',str(len(b)));self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff');self.send_header('Content-Security-Policy',"default-src 'none'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; img-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'");self.end_headers();self.wfile.write(b)
 def check(self,post=False):
  a=self.server.app
  if self.headers.get_all('Host')!=[a.host]:raise PermissionError('Host verweigert')
  origins=self.headers.get_all('Origin')
  if (post or origins is not None) and origins!=['http://'+a.host]:raise PermissionError('Origin verweigert')
  if post and (self.headers.get_all('X-App-Token')!=[a.token] or self.headers.get_content_type()!='application/json'):raise PermissionError('Token verweigert')
 def do_GET(self):
  try:
   self.check();reset_checked();u=urlsplit(self.path);q=parse_qs(u.query);a=self.server.app
   if u.path=='/':self.send(200,HTML.read_bytes(),'text/html; charset=utf-8')
   elif u.path=='/api/session':self.send(200,{'token':a.token,'jobs':a.list_jobs()})
   elif u.path=='/api/version':self.send(200,a.version_info())
   elif u.path=='/api/library':self.send(200,a.library.collect(a.list_jobs()))
   elif u.path=='/api/jobs':self.send(200,{'jobs':a.list_jobs()})
   elif u.path=='/api/job':
    j=a.job(q['id'][0]);log=JOBS/j['id']/'import.log';steps=[]
    for f in (WORK/j['id']).glob('*/*/p*/status.json'):
     try:steps.append(load(f))
     except (OSError,ValueError):pass
    self.send(200,{'job':j,'pages_completed':steps,'log':log.read_text(encoding='utf8',errors='replace')[-10000:] if log.exists() else ''})
   elif u.path=='/api/pages':
    run=safe_run(q['run'][0]);e=ReviewEngine(run);self.send(200,{'pages':[{'id':p,'groups':[{'id':g['id'],'kind':g['kind'],'state':g['state'],'role_label':ROLE_LABELS.get(g.get('role'))} for g in e.view(p)['groups']]} for p in e.pages()]})
   elif u.path=='/api/image':
    run=safe_run(q['run'][0]);page=q['page'][0]
    if not re.fullmatch('p[0-9]{6}',page):raise web._BadRequest('Ungültige Seite')
    image=run/page/'source/page.png'
    if not web._plain(run/page,folder=True) or not web._plain(image.parent,folder=True) or not web._plain(image):raise web._BadRequest('Originalbild nicht verfügbar')
    image_bytes=image.read_bytes()
    if 'sha' in q and (len(q['sha'])!=1 or not re.fullmatch('[0-9a-f]{64}',q['sha'][0]) or hashlib.sha256(image_bytes).hexdigest()!=q['sha'][0]):raise web._BadRequest('Bildhash seit Vorschau verändert')
    self.send(200,image_bytes,'image/png')
   elif u.path=='/api/compare':self.send(200,compare(safe_run(q['run'][0]),q['page'][0],q['node'][0]))
   elif u.path=='/api/outline':
    # Dokumentgliederung: outline.json ist der Cache. Neu abgeleitet wird nur, wenn
    # Fingerabdruck (Schema, Modus, Revision/Journal je Seite) oder Bestand abweicht.
    mode=outline_mode_param(q)
    e=a.q2g.engine(q['run'][0]);pages=e.pages()
    fingerprint=_outline_fingerprint(e.path,pages,mode)
    stored=web._object(web._read(e.path,'outline.json'))
    stored=stored if isinstance(stored,dict) else {}
    if outline_is_fresh(stored,fingerprint):
        self.send(200,dict(stored,cached=True))
    else:
        rows=[]
        for page in pages:
            view,snap,control=e.knowledge_snapshot(page)
            data=present_page(view,snap,control,pages,source_artifact(e.path,page),
                              (web._object(web._read(e.path,page,'status.json')) or {}).get('metrics'))
            rows.append((page,data.get('units') or []))
        derived=document_outline(rows,mode=mode)
        payload=dict(schema=OUTLINE_SCHEMA,run=Path(e.path).name,mode=mode,
                     pages=list(pages),generated_at=int(time.time()),
                     source={'stats':fingerprint.get('sources',[])},fingerprint=fingerprint,
                     nodes=derived['nodes'],report=derived['report'],cached=False)
        try:atomic_json(Path(e.path)/'outline.json',payload)
        except OSError:pass
        self.send(200,payload)
   elif u.path=='/api/page-review':
    e=a.q2g.engine(q['run'][0]);page=q['page'][0];pages=e.pages()
    if page not in pages:raise web._BadRequest('Seite nicht verfügbar')
    profile=triage_profile_param(q)
    view,snap,control=e.knowledge_snapshot(page)
    source=source_artifact(e.path,page)
    status=web._object(web._read(e.path,page,'status.json'))
    self.send(200,_attach_triage(e.path,page,present_page(view,snap,control,pages,source,(status or {}).get('metrics')),profile))
   elif u.path=='/api/triage':
    # Queue-Uebersicht je Seite (rein lesend): Sprungziele fuer die naechste Queue-Seite.
    run=safe_run(q['run'][0]);self.send(200,triage_overview(run,triage_profile_param(q,'profile')))
   elif u.path=='/page-review.js':self.send(200,HTML.with_name('page-review.js').read_bytes(),'application/javascript; charset=utf-8')
   elif u.path == '/page-review.css': self.send(200, HTML.with_name('page-review.css').read_bytes(), 'text/css; charset=utf-8')
   elif u.path=='/math-render.js':self.send(200,HTML.with_name('math-render.js').read_bytes(),'application/javascript; charset=utf-8')
   elif u.path=='/assets/mathjax-3.2.1.js':self.send(200,asset_path(u.path.rsplit('/',1)[1]).read_bytes(),'application/javascript; charset=utf-8')
   elif u.path=='/api/editor':self.send(200,a.q2g.editor_view(q['run'][0],q['page'][0],q['node'][0]))
   else:self.send(404,{'error':'Nicht gefunden'})
  except PermissionError as e:self.send(403,{'error':str(e)})
  except web._Problem as e:self.send(e.status,{'error':'Interner Fehler: die Anfrage wurde nicht ausgeführt.'} if e.status>=500 else str(e))
  except ValueError as e:
   status=getattr(e,'status',None)
   if isinstance(status,int) and 400<=status<500:self.send(status,{'error':str(e)})
   else:
    # Bestands-/Programmfehler, kein Eingabefehler: 500 ohne internen Text, mit Log.
    traceback.print_exc();self.send(500,{'error':'Interner Fehler: die Anfrage wurde nicht ausgeführt.'})
  except Exception:
   # Die Antwort bleibt fest; der Grund steht im Serverlog.
   traceback.print_exc();self.send(500,{'error':'Interner Fehler: die Anfrage wurde nicht ausgeführt.'})
 def do_POST(self):
  try:
   self.check(True);reset_checked();lens=self.headers.get_all('Content-Length',[])
   if len(lens)!=1 or not lens[0].isdigit() or int(lens[0])>16000 or self.headers.get('Transfer-Encoding'):raise web._BadRequest('Ungültige Anfragegröße')
   d=json.loads(self.rfile.read(int(lens[0])).decode('utf8'));a=self.server.app
   if self.path=='/api/browse':
    code="import tkinter as t;from tkinter import filedialog;r=t.Tk();r.withdraw();r.attributes('-topmost',True);print(filedialog.askopenfilename(title='PDF auswählen',filetypes=[('PDF-Dateien','*.pdf')]));r.destroy()"
    picked=subprocess.run([sys.executable,'-X','utf8','-B','-c',code],capture_output=True,text=True,encoding='utf8',timeout=300)
    if picked.returncode:raise web._BadRequest('Dateiauswahl fehlgeschlagen: '+picked.stderr[-500:])
    r={'pdf':picked.stdout.strip()}
   elif self.path=='/api/job-delete':
    if type(d) is not dict or set(d)!={'id'}:raise web._BadRequest('Ungültige Löschparameter')
    try:jid=valid_job_id(d['id'])
    except ValueError:raise web._BadRequest('Ungültige ID') from None
    r=a.forget(jid)
   elif self.path=='/api/book-labels':
    if type(d) is not dict or set(d)!={'sha256','title','author'}:raise web._BadRequest('Ungültige Buchmetadaten')
    r=a.library.update(a.list_jobs(),d['sha256'],d['title'],d['author'])
   elif self.path=='/api/adopt':r=a.adopt(d['source'])
   elif self.path=='/api/import':
    if not isinstance(d,dict) or not {'pdf','pages'}<=set(d)<= {'pdf','pages','fallback'}:raise web._BadRequest('Ungültige Importparameter')
    r=a.start(d['pdf'],d['pages'],fallback=d.get('fallback'))
   elif self.path=='/api/resume':
    if not isinstance(d,dict) or not {'id'}<=set(d)<= {'id','retry','manual','recover_only'} or type(d.get('recover_only',False)) is not bool:raise web._BadRequest('Ungültige Wiederaufnahmeparameter')
    j=a.job(d['id']);r=a.start(j['pdf'],j['pages'],j['id'],retry=d.get('retry'),manual=d.get('manual'),recover_only=d.get('recover_only',False))
   elif self.path in ('/api/editor/correct','/api/editor/insert-row','/api/editor/region'):
    if type(d) is not dict or set(d)!={'run','page','data'}:raise web._BadRequest('Ungültige Korrekturanfrage')
    change={'correct':a.q2g.editor_correct,'insert-row':a.q2g.editor_insert,'region':a.q2g.editor_region}[self.path.rsplit('/',1)[1]]
    r=change(d['run'],d['page'],d['data'])
    r['knowledge_sync']=sync_result(d['run'])
   elif self.path in ('/api/page-edit','/api/page-batch'):
    fields={'data'} if self.path=='/api/page-edit' else {'actor','confirmed','units'}
    required={'run','page'}|fields
    if type(d) is not dict or not required<=set(d)<=required|{'timing'}:raise web._BadRequest('Ungültige Seitenaktion')
    try:sample=page_timing.validate(d['timing']) if 'timing' in d else None
    except ValueError as exc:raise web._BadRequest(str(exc))
    e=a.q2g.engine(d['run']);page=d['page']
    if page not in e.pages():raise web._BadRequest('Seite nicht verfügbar')
    # Ein Quellenvergleich je Einheit und Anfrage: die angebotene Huelle ist
    # serverseitig kein Freigabebeleg - der Waechter sitzt im Engine-Pfad.
    if self.path=='/api/page-batch':
     check_route('/api/page-batch','map_approve')
     r=e.batch(page,d['actor'],d['confirmed'],d['units'],region_offers=offered_geometry(e.path,{}))
    else:
     if type(d['data']) is not dict:raise web._BadRequest('Ungültige Seitenkorrektur')
     # Kein Schreibpfad am Gate vorbei: check_route zuerst und mit der ECHTEN
     # Route. Die frueher hier stehende Inline-Liste war eine zweite Wahrheit.
     check_route('/api/page-edit', d['data'].get('action'))
     # Angebotene Geometrie serverseitig (fail-closed): die Huelle ist kein Beleg.
     e.region_offers=offered_geometry(e.path,{})
     action=d['data'].get('action')
     r=e.act(page,d['data'],route='/api/page-edit')
    # Der Schreibvorgang ist bereits journalisiert; ein Fehler beim Patch darf die
    # Antwort nicht zu einem Fehler machen (kein Doppelschreiben). Die UI faellt ohne
    # `patch` auf das vollstaendige Neuladen zurueck.
    if isinstance(r,dict):
     try:
      r['patch']=write_patch(e,page,r.get('event') or {},
                             full=self.path=='/api/page-edit' and action in STRUCTURAL_ACTIONS)
     except Exception:
      traceback.print_exc()
    if sample is not None:
     try:
      page_timing.record(APP/'review-timing',d['run'],page,r,sample)
      r['timing']='recorded'
     except (OSError,ValueError):
      r['timing']='failed'  # Review is already committed. Never suggest retrying it.
   elif self.path=='/api/derivation-layout':
    if type(d) is not dict or set(d)!={'run','page','node','revision','snapshot','image_sha256','bbox'}:raise web._BadRequest('Ungültige Layoutanfrage')
    page=d['page'];e=a.q2g.engine(d['run'])
    if page not in e.pages():raise web._BadRequest('Seite nicht verfügbar')
    view=e.view(page);group=next((g for g in view['groups'] if g['id']==d['node']),None)
    if (not view['reviewable'] or not group or type(d['revision']) is not int or d['revision']!=view['revision']
            or d['snapshot']!=group['snapshot'] or d['image_sha256']!=view['image_sha256']):
     raise web._Problem(409,'Reviewstand geändert; Seite neu laden.')
    source=source_artifact(e.path,page)
    if not source or source.get('page',{}).get('render',{}).get('size_px')!=view['size_px']:
     raise web._Problem(409,'Originalgeometrie nicht verfügbar; Seite neu laden.')
    r=derivation.extract(e.document,source,int(page[1:]),view['image_sha256'],d['bbox'])
   elif self.path=='/api/q2g/preview':
    if set(d)!={'run','page','node','ids','manual_box'}:raise web._BadRequest('Ungültige Vorschauparameter')
    r=a.q2g.preview(d['run'],d['page'],d['node'],ids=d['ids'],manual_box=d['manual_box'])
   elif self.path=='/api/q2g/confirm':
    if set(d)!={'token','actor','confirmed'}:raise web._BadRequest('Ungültige Bestätigung')
    r=a.q2g.confirm(d['token'],d['actor'],d['confirmed'])
    r['knowledge_sync']=sync_result(d['token']['claim']['run'])
   elif self.path=='/api/q2g/status':
    if set(d)!={'run','page','node'}:raise web._BadRequest('Ungültige Statusparameter')
    v=a.q2g.engine(d['run']).view(d['page']);g=[x for x in v['groups'] if x['id']==d['node']]
    if len(g)!=1:raise web._BadRequest('Gruppe nicht gefunden')
    r={'revision':v['revision'],'group':g[0]}
   elif self.path=='/api/review':r=a.review(d['run'])
   elif self.path=='/api/knowledge-sync':
    if type(d) is not dict or set(d)!={'run'}:raise web._BadRequest('Ungültige Synchronisierungsanfrage')
    r=sync_result(d['run'])
   elif self.path=='/api/search':
    run=safe_run(d['run']);r=knowledge_search(run,STORES/d['run'],d['query'])
   elif self.path=='/api/source':
    run=safe_run(d['run']);r=knowledge_source(run,STORES/d['run'],d['unit'])
   else:self.send(404,{'error':'Nicht gefunden'});return
   self.send(200,r)
  except PermissionError as e:self.send(403,{'error':str(e)})
  except web._Problem as e:self.send(e.status,{'error':'Interner Fehler: die Anfrage wurde nicht ausgeführt.'} if e.status>=500 else str(e))
  except ValueError as e:
   status=getattr(e,'status',None)
   if isinstance(status,int) and 400<=status<500:self.send(status,{'error':str(e)})
   else:
    # Bestands-/Programmfehler, kein Eingabefehler: 500 ohne internen Text, mit Log.
    traceback.print_exc();self.send(500,{'error':'Interner Fehler: die Anfrage wurde nicht ausgeführt.'})
  except Exception:
   # Die Antwort bleibt fest; der Grund steht im Serverlog.
   traceback.print_exc();self.send(500,{'error':'Interner Fehler: die Anfrage wurde nicht ausgeführt.'})

def offered_geometry(run, cache=None):
 """Angebotene Huellen/Teilboxen je Einheit; ein Vergleich pro Anfrage.

 Ein Vergleichsfehler propagiert (fail-closed) und wird von batch() zu 409."""
 cache = {} if cache is None else cache
 def offers(page, node):
  key = (str(run), page, node)
  if key not in cache:
   comparison = compare(run, page, node)
   cache[key] = offered_regions(comparison, comparison['size_px'])
  return cache[key]
 return offers

def run_offers(run):
 """Angebotene Huellen/Teilboxen fuer den ausgelieferten Gruppen-Server (web._server).

 Ein Vergleich je Run, gecacht; ein Vergleichsfehler propagiert und wird im
 Engine-Pfad zu 503 (fail-closed) - nie zu einem stillen "nichts angeboten"."""
 return offered_geometry(Path(run))

def sync_result(run_id):
 try:
  sync=q2e.sync(safe_run(run_id),STORES/run_id)
  return {'status':'ok','snapshot_sha256':sync['snapshot_sha256']}
 except Exception as exc:
  return {'status':'failed','error':str(exc)}

def editor_workspace(path):
 global APP,WORK,RUNS,JOBS,STORES
 worktree=(ROOT/'ui-work'/'quality-q2h-editor').resolve()
 path=Path(path).resolve()
 if path==worktree or not path.is_relative_to(worktree):
  raise ValueError('Q2H-Arbeitsordner muss ein neuer Unterordner von ui-work/quality-q2h-editor sein')
 APP=path;WORK=path/'import';RUNS=path/'review-runs';JOBS=path/'jobs';STORES=path/'knowledge'

class LocalServer(ThreadingHTTPServer):
 if os.name == 'nt':
  allow_reuse_address=False
  def server_bind(self):
   self.socket.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
   super().server_bind()

def main():
 import argparse,webbrowser
 p=argparse.ArgumentParser();p.add_argument('--port',type=int,default=18768);p.add_argument('--open',action='store_true');p.add_argument('--editor-workspace',type=Path);args=p.parse_args()
 if (ROOT/'.sciencepdf-deploy.lock').exists():p.error('SciencePDF deployment in progress')
 if args.editor_workspace:editor_workspace(args.editor_workspace)
 for d in [APP,WORK,RUNS,JOBS,STORES]:d.mkdir(parents=True,exist_ok=True)
 server=LocalServer(('127.0.0.1',args.port),Handler);server.app=App(server.server_port);url='http://'+server.app.host+'/'
 print('SciencePDF:',url,flush=True)
 if args.open:webbrowser.open(url)
 try:server.serve_forever()
 except KeyboardInterrupt:pass
 finally:server.app.close();server.server_close()
if __name__=='__main__':main()
