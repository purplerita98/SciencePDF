"""Q2G candidate previews and a single-event ReviewEngine transaction.
No journal or knowledge writes except ReviewEngine.act following explicit confirmation.
"""
import hashlib,hmac,json,math,re,secrets,threading,time
from pathlib import Path
from .review_engine import (ReviewEngine, checked, check_attestation, editable, matching_offered,
                            ORIGIN_BY_PROPOSAL, problem)
from .review_gate import anchor_covers_node, independent_box, origin_of_claim
from .knowledge_store import classify
from .structure_projection import INSERT, CORRECTION_ENGINE
from .regions import bbox_ok,enclosing_box
from PIL import Image

def canon(x):return json.dumps(x,sort_keys=True,ensure_ascii=True,separators=(',',':'),allow_nan=False).encode('ascii')
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def reject_floats(value):
 if type(value) is float:raise ValueError('Vorschau-Beleg darf keine JSON-Fließkommazahlen enthalten')
 if type(value) is dict:
  for x in value.values():reject_floats(x)
 elif type(value) is list:
  for x in value:reject_floats(x)

def check_target(page,node):
 if (type(page) is not str or not re.fullmatch('p[0-9]{6}',page)
        or type(node) is not str or not re.fullmatch(r'(?:d[0-9]{4,}|s[0-9a-f]{32})',node)):
  problem(400,'Ungültige Seite oder Knoten-ID')

def offered_regions(comparison,size):
 """Hüllen und gebundene Teilboxen, die der Quellenvergleich anbietet (Bildpixel).

 Reine Funktion des Vergleichs; der Aufrufer entscheidet über Fehlerpfade."""
 boxes=[]
 for candidate in (comparison.get('candidates') if type(comparison) is dict else None) or []:
  if type(candidate) is not dict:continue
  rows=[candidate.get('bbox')]+[part.get('bbox') for part in candidate.get('segments') or [] if type(part) is dict]
  for raw in rows:
   if type(raw) is not list or len(raw)!=4:continue
   try:boxes.append(list(enclosing_box(raw,*size)))
   except (TypeError,ValueError):continue
 return boxes

class Controller:
 def __init__(self,resolve,compare,norm):
  self.resolve=resolve;self.compare=compare;self.norm=norm;self.secret=secrets.token_bytes(32);self.engines={}
  # Zwei Engines fuer denselben Run bedeuten zwei HMAC-Secrets: Quittungen des
  # einen Geraets scheitern am anderen (sporadische 409). Genau eine Engine je Run.
  self.lock=threading.Lock()
 def engine(self,runid):
  with self.lock:
   if runid not in self.engines:
    self.engines[runid]=ReviewEngine(self.resolve(runid),offers=self.offers_for(runid),
                                     claim_verifier=self.verify_claim)
   return self.engines[runid]
 def offers_for(self,runid):
  """Angebotene Geometrie je Gruppe - der Vergleich, fail-closed."""
  def provider(page,group):
   run=self.resolve(runid)
   size=self.engine(runid).view(page)['size_px']
   return self.offered_boxes(run,page,group,size)
  return provider
 def verify_claim(self,token):
  """Vorschau-Beleg pruefen (Signatur, Alter, Quellenbindung)."""
  if type(token)!=dict or set(token)!={'claim','signature'}:problem(422,'Ungültiger Vorschau-Beleg')
  claim=token['claim'];sig=token['signature']
  if type(claim) is not dict or type(sig) is not str:problem(422,'Ungültiger Vorschau-Beleg')
  if not hmac.compare_digest(sig,hmac.new(self.secret,canon(claim),hashlib.sha256).hexdigest()):problem(422,'Ungültiger Vorschau-Beleg')
  if not 0<=time.time()-claim.get('issued',0)<=900:problem(422,'Vorschau abgelaufen')
  if type(claim.get('run')) is not str or type(claim.get('page')) is not str:problem(422,'Ungültiger Vorschau-Beleg')
  run=self.resolve(claim['run'])
  if self.fingerprint(run,claim['page'])!=claim.get('hashes'):problem(422,'Quelle, Draft oder Kontrolle geändert')
  return claim
 def editor_view(self,runid,page,node):
  check_target(page,node)
  engine=self.engine(runid);v,snap,control=engine.knowledge_snapshot(page)
  g=next((z for z in v['groups'] if z['id']==node),None)
  if g is None:problem(400,'Gruppe nicht gefunden')
  nodes={n['id']:n for n in v['nodes']};graph={n['id']:n for n in control['nodes']};root=graph[node]
  history=[];reference=None
  for i,e in enumerate(snap['history'],1):
   if e.get('engine')==CORRECTION_ENGINE:
    item=next((x for x in e['items'] if x['group_id']==node),None)
    if item is not None:
     history.append(dict(revision=i,operation=e['operation'],actor=e['actor'],at=e['at'],
                         changes=[dict(node_id=item.get('member_id',node),text=item['text'])]))
    continue
   if e.get('group_id')!=node:continue
   op=e.get('operation');entry={'revision':i,'operation':op,'actor':e.get('actor'),'at':e.get('at'),
       'bbox':e.get('bbox'),'reason':e.get('reason'),'changes':[{'node_id':d.get('node_id'),'text':d.get('text'),'previous_text':d.get('previous_text')} for d in e.get('decisions',[])]}
   if op==INSERT:entry.update(position=e['position'],cells=e['cells'],row_id=e['row_id'],cell_ids=e['cell_ids'])
   history.append(entry)
   if v['reviewable'] and e.get('image_sha256')==v['image_sha256'] and e.get('draft_sha256')==snap['draft_sha256']:
    if op=='unmap':reference=None
    if op in ('map','map_approve') and v['size_px']:
     try:reference={'bbox':enclosing_box(e['bbox'],*v['size_px']),'revision':i}
     except (ValueError,TypeError):reference=None
  table=None
  if root['kind']=='table':
   shape=root.get('shape',{});columns=shape.get('columns');rows=root['children']
   eligible=(v['reviewable'] and g['structural'] and not g['conflict'] and g['renderable']
             and root.get('syntax')=='html' and root.get('shape_comparable') is True
             and type(columns) is int and 1<=columns<=100)
   table={'rows':len(rows),'columns':columns,'can_insert':eligible}
  return {'group':g,'nodes':[nodes[k] for k in g['members']],'revision':v['revision'],'history':history,
          'size_px':v['size_px'],'image_sha256':v['image_sha256'] if v['reviewable'] else None,
          'table':table,'historical_region':reference,'verification_class':classify(g, {w['id'] for w in v.get('warnings',[])}) if v['reviewable'] else 'blocked'}
 def editor_correct(self,runid,page,data):
  return self.editor_change(runid,page,data,'correct',{'text'})
 def editor_region(self,runid,page,data):
  return self.editor_change(runid,page,data,'map',{'bbox','reason'})
 def editor_insert(self,runid,page,data):
  return self.editor_change(runid,page,data,INSERT,{'position','cells'})
 def editor_change(self,runid,page,data,action,fields):
  if type(data) is not dict or set(data)!={'group_id','revision','snapshot','receipt','displayed','actor','human_confirmed'}|fields:
   problem(400,'Ungültige Korrekturdaten')
  check_target(page,data['group_id'])
  # Die echte Route wird uebergeben: die Editor-Routen stehen in ROUTE_ACTIONS
  # und geben nur ihre eigene Aktion ans Gate (Default Deny bleibt wirksam).
  route='/api/editor/region' if action=='map' else '/api/editor/insert-row' if action==INSERT else '/api/editor/correct'
  return self.engine(runid).act(page,{'action':action,**data},route=route)
 def fingerprint(self,run,page):
  p=run/page
  return {x:sha(p/x) for x in ('draft/page.md','draft/record.json','control/result.json','source/page.png','source/page.json')}
 def ordered_segments(self, candidate, control, page, image_sha, size):
  ids=candidate['ids']; ref=control['page_ref']; physical=int(page[1:]); doc=ref['document_sha256']
  geometry={g['block_id']:g for g in control.get('geometry',[]) if g.get('block_id') in ids
            and g.get('coordinate_space')=='render_px' and g.get('page_ref')==ref}
  if set(geometry)!=set(ids):problem(422,'Teilregion ohne Originalbindung')
  parts=candidate.get('segments')
  if parts is None:
   parts=[dict(ids=[key],bbox=geometry[key]['bbox'],method='control:source-block',
               image_sha256=image_sha,physical=physical,document_sha256=doc) for key in ids]
  if type(parts) is not list or not parts:problem(422,'Keine Teilregionen verfügbar')
  seen=[]
  for part in parts:
   if (type(part) is not dict or type(part.get('ids')) is not list or not part['ids']
       or any(type(key) is not str or key not in geometry for key in part['ids'])
       or part.get('image_sha256')!=image_sha or part.get('physical')!=physical
       or part.get('document_sha256')!=doc or type(part.get('method')) is not str or not part['method']):
    problem(422,'Teilregion ohne Originalbindung')
   enclosing_box(part['bbox'],*size)
   for key in part['ids']:
    if key not in seen:seen.append(key)
  if seen!=ids:problem(422,'Reihenfolge der Teilregionen stimmt nicht')
  return parts, geometry
 def offered_boxes(self,run,page,node,size,comparison=None):
  """Every rectangle the comparison offers for this node: hulls and bound parts.

  Fail-closed: ein Vergleichsfehler propagiert. Ein stilles [] wuerde jede Box
  als unabhaengig ausgeben - genau das ist der Freigabebeleg-Fehler."""
  return offered_regions(self.compare(run,page,node) if comparison is None else comparison,size)
 def preview(self,runid,page,node,ids=None,manual_box=None):
  check_target(page,node)
  run=self.resolve(runid);checked(run);engine=self.engine(runid);v,_,control=engine.knowledge_snapshot(page)
  if not v['reviewable']:problem(409,'Seitenbindung ungültig; Seite neu laden.')
  groups=[g for g in v['groups'] if g['id']==node]
  if len(groups)!=1:problem(400,'Gruppe nicht eindeutig')
  g=groups[0];by={n['id']:n for n in v['nodes']};members=[{'id':k,'kind':by[k]['kind'],'text':by[k]['text'],'approved':by[k]['approved']} for k in g['members']]
  if g['conflict'] or not g['renderable']:problem(422,'Gruppe widersprüchlich oder nicht darstellbar')
  projected={z['id']:z for z in control['nodes']};n=projected[node]
  multi=False;segments=[];shared=None;coincide=False;size=v['size_px']
  if type(size) is not list or len(size)!=2:problem(409,'Bildgröße nicht gebunden')
  if manual_box is None:
   if type(ids) is not list or not 1<=len(ids)<=7 or any(type(i) is not str for i in ids) or len(set(ids))!=len(ids):problem(400,'Ungültige Blockauswahl')
   comparison=self.compare(run,page,node)
   if (comparison['revision'],comparison['snapshot'])!=(v['revision'],g['snapshot']):problem(409,'Reviewstand geändert – Vergleich neu laden.')
   options=[c for c in comparison['candidates'] if c['ids']==ids]
   if len(options)!=1:problem(422,'Kandidat nicht verfügbar oder mehrdeutig')
   c=options[0]
   segments,geometry=self.ordered_segments(c,control,page,v['image_sha256'],size)
   box=c['bbox'];provenance={'kind':'candidate','ids':ids}
   # The layout anchor of another unit is a shared finding, never independent evidence.
   context=c.get('context') if type(c.get('context')) is dict else {}
   anchor=context.get('anchor_node')
   if type(anchor) is str and anchor!=node:shared=anchor;provenance['shared_anchor']=anchor
   # Struktur der Gruppenreview: deckt ein *gematchter* Textanker den Einheitstext mit genau
   # diesen Bloecken vollstaendig, ist die Blockbox die belegte Struktur der Einheit. Die
   # Liniengeometrie der Extraktion (pdfplumber:*) beschreibt dann dieselbe Zeile und ist kein
   # Ausschlussgrund. Gemeinsame Anker, Teilanker und mehrteilige Huellen bleiben gesperrt.
   source_view=json.loads((run/page/'source/page.json').read_text(encoding='utf8'))
   complete_anchor=bool(not shared and c.get('basis') in (None,'text_exact')
                        and anchor_covers_node(control,source_view['blocks'],node,ids))
   # Die Geometrie traegt Float-Pixel (z. B. 164.5/161.339), der Kandidatenkasten ist die
   # eingeschlossene Ganzzahlbox. Ohne `enclosing_box` war der Vergleich "ist das die Blockbox?"
   # immer wahr - jeder Kandidat galt dadurch als Huelle.
   try:
    block_box=list(enclosing_box(list(geometry[ids[0]]['bbox']),*size))
   except (KeyError,TypeError,ValueError):block_box=None
   # Derived crops cannot extend the old directly confirmable full-block path.
   multi=(len(ids)>1 or len(segments)>1 or c.get('bbox_navigation_only') is True
          or c.get('basis') not in (None,'text_exact','text_similarity')
          or block_box is None or list(box)!=block_box or list(segments[0]['bbox'])!=block_box
          or (any(s['method'].startswith(('pdfplumber:','render:')) for s in segments)
              and not complete_anchor))
   if complete_anchor:provenance['complete_native_anchor']=True
  if manual_box is None and not multi:
   source=source_view;blocks=source['blocks'];block=next((b for b in blocks if b['id']==ids[0]),None)
   if not block:problem(422,'Quellblock nicht gefunden')
   if n['kind']=='table':
    current={z['id']:z['text'] for z in v['nodes']}
    draft=[[current[z] for z in projected[r]['children']] for r in n['children']]
    key=lambda rows:[[self.norm(z) for z in row] for row in rows]
    if block['kind']!='table' or key(block['rows'])!=key(draft):problem(422,'Tabelleninhalt abweichend oder unvollständig; manuelle Korrektur nötig')
    matches=[z for z in blocks if z['kind']=='table' and key(z['rows'])==key(draft)]
   else:
    want=self.norm(members[0]['text'])
    if not want or block['kind']!='text' or self.norm(block.get('text',''))!=want:problem(422,'Kandidateninhalt nicht eindeutig passend')
    def compatible(text):
     key=self.norm(text)
     # Running heads can append page numbers to an otherwise identical title.
     return key==want or (key.startswith(want) and key[len(want):].isdigit() and len(key[len(want):])<=4)
    matches=[z for z in blocks if z['kind']=='text' and compatible(z.get('text',''))]
   if len(matches)!=1:problem(422,'Mehrdeutiger Inhalt; Region manuell wählen')
  elif manual_box is not None:
   if ids is not None:problem(400,'Kandidat und manuelle Box nicht mischen')
   box=manual_box;provenance={'kind':'manual','ids':[]}
   # Eine angebotene Huelle oder Teilbox ist keine persönlich aufgezogene Region.
   # Koinzidenz gilt mit 2 px Kantentoleranz bzw. IoU >= 0.97 (Nudge, Float-Rundung).
   probe=list(enclosing_box(manual_box,*size))
   try:offered=self.offered_boxes(run,page,node,size)
   except Exception as exc:problem(503,'Angebotene Regionen nicht prüfbar: '+str(exc))
   # Unbelegte Boxen werden streng gefiltert: Koinzidenz, wenige Pixel
   # Verschiebung und Containment sind alle Ablehnung. Ein nicht rechenbarer
   # Vergleich ist 503 (wiederholbar), kein Konflikt.
   independent,reason=independent_box(probe,offered)
   coincide=not independent
   match=matching_offered(probe,offered)
   provenance['independent']=not coincide
   if coincide:
    provenance['coincides_with_offered_region']=True;provenance['rejection']=reason
    if match is not None:provenance['offered_bbox']=list(match)
  with Image.open(run/page/'source/page.png') as image:
   if list(image.size)!=size:problem(409,'Tatsächliche Bildgröße widerspricht Seitenbindung')
  raw_box=box
  box=enclosing_box(raw_box,*size)
  provenance['original_bbox']=[str(value) for value in raw_box]
  provenance['pixel_conversion']='floor-left-top ceil-right-bottom'
  eligible=editable(g,'map_approve') and not any(x['approved'] for x in members)
  actionable=eligible and not multi and not shared and not coincide
  claim={'run':runid,'page':page,'group':node,'revision':v['revision'],'snapshot':g['snapshot'],'receipt':g['receipt'],'displayed':g['members'],'bbox':box,'provenance':provenance,'hashes':self.fingerprint(run,page),'issued':int(time.time())}
  reject_floats(claim)
  token={'claim':claim,'signature':hmac.new(self.secret,canon(claim),hashlib.sha256).hexdigest()} if actionable else None
  if coincide:notice=('Diese Region ist keine unabhängige Zeichnung: %s. Eine Bestätigung ist nur für '
                        'eine unabhängig am Original aufgezogene Region möglich.' % (reason or 'angebotene Geometrie'))
  elif shared:notice=f'Gemeinsame Fundstelle mit {shared}: der Ausschnitt ist der Layoutanker dieser Einheit, unabhängig nicht belegt.'
  elif multi:notice='Unbestätigte Teilregionen in Lesereihenfolge. Die Hülle dient nur zur Navigation, nicht als Beleg für Zwischenräume.'
  else:notice='Region visuell prüfen; Gruppenfreigabe ist keine Zellverifikation.'
  return {'status':'preview_only','actionable':actionable,'manual_draw_required':(multi or bool(shared)) and eligible,'manual_box_independent':(not coincide) if manual_box is not None else None,'revision':v['revision'],'group':{'id':node,'state':g['state'],'snapshot':g['snapshot'],'source':g['source'],'members':g['members'],'content':members},'candidate':{'ids':ids or [],'bbox':box,'original_bbox':raw_box,'pixel_conversion':provenance['pixel_conversion'],'confirmed':False,'kind':provenance['kind'],'segments':segments,'bbox_navigation_only':multi,'shared_anchor':shared,'manual_box_independent':(not coincide) if manual_box is not None else None},'size_px':size,'image_sha256':v['image_sha256'],'token':token,'notice':notice}
 def confirm(self,token,actor,confirmed):
  if type(confirmed)!=bool or not confirmed or type(actor)!=str or not actor.strip():problem(400,'Ausdrückliche persönliche Bestätigung erforderlich')
  if type(token)!=dict or set(token)!={'claim','signature'}:problem(400,'Ungültiger Vorschau-Beleg')
  claim=token['claim'];sig=token['signature']
  if type(sig)!=str or not hmac.compare_digest(sig,hmac.new(self.secret,canon(claim),hashlib.sha256).hexdigest()):problem(400,'Ungültiger Vorschau-Beleg')
  if not 0<=time.time()-claim['issued']<=900:problem(409,'Vorschau abgelaufen; Vorschau neu laden.')
  run=self.resolve(claim['run']);
  if self.fingerprint(run,claim['page'])!=claim['hashes']:problem(409,'Quelle, Draft oder Kontrolle geändert; Seite neu laden.')
  checked(run)
  if not bbox_ok(claim['bbox'],*self.engine(claim['run']).view(claim['page'])['size_px']):problem(422,'Region erfüllt Knowledge-Vertrag nicht')
  # Unabhängigkeit folgt aus Provenienz, nicht aus Pixeln: der Beleg muss eine
  # gezeichnete Region (oder eine gebundene Referenz) nennen, an Receipt, Revision,
  # Snapshot und Hashes gebunden sein. Eine angebotene Hülle trägt keinen Beleg.
  origin=origin_of_claim(claim)
  if origin is None:problem(422,'Unbekannte Provenienz im Vorschau-Beleg')
  check_attestation(claim,origin)
  provenance=claim.get('provenance') or {}
  # Nur eine gezeichnete Region muss unabhaengig sein; eine gebundene Referenz
  # traegt ihre Unabhaengigkeit ueber IDs/Hashes, keine gezeichneten Pixel.
  if provenance.get('kind')=='manual' and provenance.get('independent') is not True:
   problem(422,'Beleg belegt keine unabhängige Zeichnung')
  if provenance.get('kind')=='candidate' and provenance.get('shared_anchor'):
   problem(409,'Beleg ist Layoutanker einer anderen Einheit; Seite neu laden.')
  args={'action':'map_approve','group_id':claim['group'],'revision':claim['revision'],'snapshot':claim['snapshot'],'receipt':claim['receipt'],'displayed':claim['displayed'],'actor':actor.strip(),'human_confirmed':True,'bbox':claim['bbox'],'claim':token,'reason':'Persönlich am Original geprüfte Region; '+json.dumps(claim['provenance'],sort_keys=True,separators=(',',':'))}
  # Die Route ist /api/q2g/confirm: check_route prueft sie zuerst, die Herkunft
  # kommt aus dem gerade geprueften Beleg (nicht aus dem Body).
  result=self.engine(claim['run']).act(claim['page'],args,route='/api/q2g/confirm')
  # The journal write is durable here. A failed read-back must not turn the
  # recorded decision into an error response; it is reported as unverified.
  try:
   v=self.engine(claim['run']).view(claim['page']);g=next(x for x in v['groups'] if x['id']==claim['group'])
   if g['state']!='approved' or g['source'].get('bbox')!=claim['bbox']:raise ValueError('Zustand nach Bestätigung nicht verifiziert; Journal prüfen')
  except Exception as exc:
   return {'status':'recorded','recorded':True,'verified':False,'revision':result['revision'],'group':claim['group'],'state':None,'source':None,
           'notice':'Journal wurde geschrieben, der Zustand ist aber nicht verifiziert: '+str(exc)}
  return {'status':'recorded','recorded':True,'verified':True,'revision':v['revision'],'group':g['id'],'state':g['state'],'source':g['source'],'notice':'Gruppenfreigabe, keine zusätzliche Zell- oder Formelverifikation.'}
