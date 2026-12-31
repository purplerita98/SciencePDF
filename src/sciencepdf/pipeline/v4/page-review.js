'use strict';
let pr=null, prSeq=0, prTarget=null, prActive=null, prDrag=null, prReady=false, prBusy=false, prEdit=null, prConfirmUnit=null;
let prBookContext=null;
function prBookSet(ctx){prBookContext=ctx||null}
function prBookPages(){return prBookContext&&Array.isArray(prBookContext.pages)&&prBookContext.pages.length?prBookContext.pages:null}
function prBookEntry(page){return prBookContext&&prBookContext.entries?prBookContext.entries[page]||null:null}
// Region-Spezifikation (ids oder Box), fuer die die Vorschau bereits einen Beleg ausgestellt hat.
const prAttested=new Map();
const prBoxes=new Map(), prCards=new Map();
let prCandidates=null, prStale=false;
// Herkunft einer Region: ausschliesslich Serverangabe, nie eine Behauptung der Anzeige.
const PR_ORIGIN_TEXT={drawn_attested:'drawn_attested · belegte eigene Zeichnung',drawn:'drawn · eigene Zeichnung, unbelegt',
  reference:'reference · aus Referenz übernommen',candidate:'candidate · über gebundene Anker belegt',offered:'offered · angebotene Geometrie, kein Beleg'};
function prOriginText(origin){return PR_ORIGIN_TEXT[origin]||('Herkunft '+origin);}
const prSimilarity=new Intl.NumberFormat('de-DE',{minimumFractionDigits:3,maximumFractionDigits:3});
// One interval per saved action on the exact loaded page/revision. No upload on navigation.
const prIdleMs=60000, prMaxMs=1800000;
let prClock=null, prVisible=false, prZoom=100;
function prTick(touch=false){
 const c=prClock;if(!c)return;
 const now=performance.now();
 if(c.running)c.active+=Math.max(0,Math.min(now,c.touch+prIdleMs)-c.last);
 if(touch)c.touch=now;
 c.last=now;c.running=prVisible&&prReady&&!prBusy&&!document.hidden&&document.hasFocus()&&!$('page-review').hidden;
}
function prStart(){const now=performance.now();prClock={start:now,last:now,touch:now,active:0,running:false};prTick(true)}
function prSample(){
 prTick(true);
 if(!prClock)return {};
 const wall_ms=Math.round(performance.now()-prClock.start);
 return wall_ms<=prMaxMs?{timing:{wall_ms,active_ms:Math.min(wall_ms,Math.round(prClock.active))}}:{};
}
new IntersectionObserver(([entry])=>{prVisible=entry.isIntersecting;prTick()}).observe($('page-review'));
for(const type of ['pointerdown','keydown','wheel','input'])document.addEventListener(type,e=>{
 if(e.isTrusted&&(e.target.closest?.('#page-review')))prTick(true);
},true);
document.addEventListener('visibilitychange',()=>prTick());
window.addEventListener('focus',()=>prTick());window.addEventListener('blur',()=>prTick());
function prTimingMessage(r){return r.timing==='recorded'?' Prüfzeit erfasst.':' Prüfzeit nicht erfasst.'}
const prLabel=k=>(pr?.role_groups?.flatMap(g=>g.roles).find(r=>r.id===k)?.label||({paragraph:'Text',heading:'Überschrift',chapter:'Kapitel',section:'Abschnitt',contents:'Inhaltsverzeichnis',toc_entry:'Verzeichniseintrag',display_math:'Formel',table:'Tabelle',list_item:'Listeneintrag',caption:'Beschriftung'})[k]||k);
// Backend-Vertrag (Etappe B1): nur diese Arten duerfen umklassifiziert werden.
const prClassifiable=new Set(['heading','paragraph','list_item','caption','table','display_math']);
// Familien, deren Einheiten als uebergeordnete Einheit waehlbar sind.
const prHierarchy=new Set(['outline','task','list']);
const prExcerpt=(text,max=40)=>{const plain=String(text??'').replace(/^#{1,6}\s+/,'').replace(/^(?:[-*+•]|\d+[.)])\s+/,'').replace(/\s+/g,' ').trim();return plain.length>max?plain.slice(0,max-1)+'…':plain};
function prParentLabel(id){
 const parent=pr?.units?.find(x=>x.id===id);
 return parent?prLabel(parent.role||parent.proposed||parent.kind)+' · '+prExcerpt(parent.text)+' · '+parent.id:id;
}
function prBox(u){return prBoxes.get(u.id)||u.source.bbox||u.suggestion||null}
// Gespeicherte oder gezeichnete Region vorhanden? (Vorschlag allein zaehlt nicht)
const prRegionOnly=u=>!!u.source?.bbox||prBoxes.has(u.id);
// Ampel der Region-Provenienz: ohne Region (rot) > ohne Beleg (amber) > mit Beleg (gruen).
// Sie steuert Kartenkante, Pille und die Farbe der Primaeraktion.
function prProof(u){
 const src=u.source||{};
 if(src.region_attested===true)return {level:'attested',label:'mit Beleg'};
 if(src.bbox||prBoxes.has(u.id))return {level:'unproven',label:'ohne Beleg'};
 return {level:'none',label:'ohne Region'};
}
async function returnToPageReview(entry,page){
 if(pr&&entry&&pr.run===entry.run_id&&pr.page===page&&prTarget===page){$('page-review').scrollIntoView({block:'start'});return}
 if(!entry)throw Error('Keine Arbeitskopie für den Rückweg geladen.');
 prBookSet(null);
 await openPageReview(entry,page);
}
async function openPageReview(entry,page,focus,{afterWrite=false}={}){
 if(prBusy&&!afterWrite||prConfirmUnit)return;
 if(prEdit&&!confirm('Ungespeicherte Bearbeitung verwerfen?')){$('pr-page').value=prTarget||pr.page;return;}
 // B1: Ein Seitenwechsel beendet die Diagnose vollstaendig (Flag, Banner, Schnappschuss, aria).
 if(typeof closeDiagnostics==='function'&&typeof diagnosticsReadOnly==='function'&&diagnosticsReadOnly())closeDiagnostics(false);
 const my=++prSeq, runId=entry.run_id, same=pr?.run===runId&&pr.page===page;
 prCandidates=null;prStale=false;
 prTarget=page;prTick();prClock=null;prReady=false;prDrag=null;prEdit=null;prConfirmUnit=null;
 $('pr-page').value=page;$('pr-progress').textContent='PDF-Seite '+Number(page.slice(1))+' wird geladen';
 $('pr-risk').textContent='';$('pr-raw').textContent='';$('pr-units').replaceChildren();
 $('pr-image').hidden=true;$('pr-image').removeAttribute('src');
 note('pr-status','Seitenreview lädt. Freigabe bis zur aktuellen Anzeige gesperrt.');paintRegion();
 let pageData;
 try{pageData=await api('/api/page-review?'+new URLSearchParams({run:runId,page,triage_profile:prTriageProfile}));}
 catch(e){if(my!==prSeq||runId!==run)return;throw e;}
 if(my!==prSeq||runId!==run)return;
 if(pageData.page!==page)throw Error('Falsche Seite geliefert. Freigabe gesperrt.');
 prClock=null;pr={...pageData,entry,run:runId};prEdit=null;prBoxes.clear();prPrefetch.clear();prActive=null;prReady=false;prDrag=null;
 const joint=$('pr-joint-dialog');if(joint?.open)joint.close();prJoint=null;
 if(!same)prSetZoom(100);
 $('page-review').hidden=false;$('comparison-panel').hidden=true;$('integrated-editor').hidden=true;
 note('pr-status','');$('pr-raw').textContent=pr.raw_draft||'';
 pr.pages=prBookPages()||pr.pages;
 $('pr-page').replaceChildren(...pr.pages.map(p=>{const o=el('option',Number(p.slice(1)));o.value=p;return o}));$('pr-page').value=page;
 $('pr-prev').disabled=page===pr.pages[0];$('pr-next').disabled=page===pr.pages.at(-1);
 const img=new Image();img.id='pr-image';img.alt='Originalseite';
 if(pr.size_px)$('pr-svg').setAttribute('viewBox','0 0 '+pr.size_px.join(' '));
 if(pr.image_sha256){
  img.src='/api/image?'+new URLSearchParams({run:pr.run,page,sha:pr.image_sha256});
  img.decode().then(()=>{
   if(my!==prSeq||prStale||prTarget!==page||$('pr-page').value!==page)return;
   prReady=pr.reviewable&&img.naturalWidth===pr.size_px?.[0]&&img.naturalHeight===pr.size_px?.[1];
   if(prReady){$('pr-image').replaceWith(img);prStart();prCenter();void prPrefetchCandidates()}
   else note('pr-status','Originalbild nicht eindeutig gebunden. Freigabe gesperrt.',true);
   paintRegion();
  }).catch(()=>{if(my===prSeq){note('pr-status','Originalbild konnte nicht geprüft werden. Freigabe gesperrt.',true);paintRegion();}});
 }
 if($('page').querySelector(`option[value="${page}"]`)){$('page').value=page;fillNodes()}
 buildPage();void prPrefetchCandidates();if(focus&&pr.units.some(u=>u.id===focus))activate(focus);else $('page-review').scrollIntoView({block:'start'});
 // Queue-Uebersicht je Seite (Sprungziele) nachladen; ein Fehler blockiert das Review nicht.
 void prLoadTriageOverview();
}
function activate(id){
 if(prConfirmUnit&&prConfirmUnit!==id)prCloseConfirm(prCards.get(prConfirmUnit));
 if(prActive!==id)prClearLayout();
 prActive=id;prDrag=null;
 for(const c of $('pr-units').children){
  const active=c.dataset.id===id;c.classList.toggle('active',active);
  if(active)c.id='pr-active-unit';else if(c.id==='pr-active-unit')c.removeAttribute('id');
  if(!active)c.querySelector('.pr-panel-row')?.close?.()
  c.querySelector('.pr-title')?.setAttribute('aria-expanded',String(active));
 }
 const u=pr.units.find(x=>x.id===id);
 if(!u)prCandidates=null;
 else if(prCandidates?.unit!==u)void prLoadCandidates(u);
 paintRegion();prCenter();
}
// Karte zuklappen: Auswahl, Kandidatenstand und offene Panels zurueck auf Anfang.
function prDeactivate(){
 const id=prActive;if(!id)return;
 prActive=null;prDrag=null;prCandidates=null;prClearLayout();
 for(const c of $('pr-units').children){
  c.classList.remove('active');
  if(c.id==='pr-active-unit')c.removeAttribute('id');
  c.querySelector('.pr-panel-row')?.close?.();
  c.querySelector('.pr-title')?.setAttribute('aria-expanded','false');
 }
 paintRegion();
}
// Dokumentgliederung (A): read-only Ableitung aus den Kopfzeilen; Panel im Seitenreview.
async function prOutlineShow(){
 const panel=$('pr-outline-panel');if(!panel)return;
 if(!panel.hidden){panel.hidden=true;return}
 if(!pr||!pr.run){note('pr-status','Zuerst eine Seite öffnen; dann Gliederung abrufen.',true);return}
 panel.hidden=false;panel.replaceChildren(el('p','Gliederung wird geladen …','small'));
 try{
  const data=await api('/api/outline?'+new URLSearchParams({run:pr.run}));
  panel.replaceChildren(prOutlineRender(data));
 }catch(e){
  panel.replaceChildren(el('p','Gliederung nicht abrufbar: '+e.message,'small warn'));
 }
}
function prOutlineRender(data){
 const box=el('div',undefined,'pr-outline-doc'),nodes=data.nodes||[];
 const head=el('div',undefined,'pr-outline-head');
 head.append(el('strong','Gliederung (Dokument)'),
  el('span',nodes.length+(nodes.length===1?' Knoten':' Knoten'),'small'));
 box.append(head);
 const list=el('div',undefined,'pr-outline-tree');
 for(const node of nodes){
  const row=el('button',node.title,'pr-outline-row lvl'+node.level);
  row.type='button';row.dataset.page=node.page;
  row.title=node.pages&&node.pages.length?'Seiten '+node.pages.join(', '):node.page;
  row.onclick=()=>prOutlineJump(node.page);
  list.append(row);
 }
 box.append(list);
 const report=(data.report||{}),lines=[];
 for(const page of report.pages_without_header||[])
  lines.push(page.page+' ohne '+(page.expected==='chapter'?'Kapitel':'Abschnitt')+'-Kopfzeile');
 for(const orphan of report.orphans||[])lines.push(orphan.title+' ohne Kapitel');
 for(const dup of report.duplicates||[])
  lines.push(dup.title+' mit Kapitelnummern '+dup.numbers.map(n=>n===null?'ohne':n).join(' / '));
 box.append(lines.length?el('p','Bericht: '+lines.join(' · '),'small warn')
  :el('p','Bericht: keine Lücken.','small'));
 return box;
}
function prOutlineJump(page){
 if(!page||!pr)return;
 $('pr-outline-panel').hidden=true;
 void openPageReview(pr.entry,page);
}
$('pr-outline-open').onclick=()=>prOutlineShow();
function prCandidate(u){return prCandidates?.unit===u?prCandidates.selected:null;}
function prPreviewBox(u){return prCandidate(u)?.box||prBox(u);}
function prAdvisory(c){
 // Die Struktur der Einheit entscheidet, nicht die Extraktionsmethode: deckt ein gematchter
 // Textanker den Einheitstext vollstaendig, ist der Kandidat die Einheit selbst (Serverflag).
 if(c?.complete_native_anchor)return false;
 return !!(c&&(c.bbox_navigation_only||c.ids.length>1||(c.basis&&!['text_exact','text_similarity'].includes(c.basis))||
  c.segments?.length>1||c.segments?.some(s=>/^(pdfplumber|render):/.test(s.method))));
}
// Mirrors q2f.norm: only a proposal that reproduces the unit text can be a region.
function prNormText(value){
 let text=String(value??'').normalize('NFC').toLowerCase();
 for(const [pattern,replacement] of [[/\\wedge|\\land/g,'∧'],[/\\vee|\\lor/g,'∨'],[/\\neg/g,'¬'],[/\\times/g,'×']])text=text.replace(pattern,replacement);
 let out='';
 for(const char of text)if(/[\p{L}\p{N}]/u.test(char)||'×∧∨¬+−—-=<>≤≥'.includes(char))out+=char;
 return out;
}
function prSharedAnchor(c,u){
 const anchor=c?.context?.anchor_node;
 return typeof anchor==='string'&&u&&anchor!==u.id?anchor:null;
}
// Basisnamen der Quelle: ohne Messwert ist die Basis die einzige Aussage ueber den Vorschlag.
const PR_BASIS_NAMES={native_layout:'Layout-Ausschnitt',isolated_scan_mark:'Rastermarke',local_context:'Text (Kontextfenster)',text_exact:'Text',text_similarity:'Text'};
function prBasis(c){return c&&c.basis?PR_BASIS_NAMES[c.basis]||'ohne Textbeleg':''}
function prScoreLabel(c){
 if(Number.isFinite(c?.score))return 'Ähnlichkeit '+prSimilarity.format(c.score);
 return 'ohne Ähnlichkeitswert · Basis: '+(prBasis(c)||'unbekannt');
}
// Serverbefund vor JS-Nachbildung: was die Quelle als multi/shared/andere Basis meldet, gilt.
function prServerLayout(c){return !!(c&&(c.bbox_navigation_only===true||(typeof c.basis==='string'&&!['text_exact','text_similarity'].includes(c.basis))))}
function prTier(c,u){
 if(c?.complete_native_anchor)return {kind:'complete',short:'',label:''};
 if(!c)return {kind:'none',short:'',label:''};
 const shared=typeof c.shared_anchor==='string'&&(!u||c.shared_anchor!==u.id)?c.shared_anchor:(u?prSharedAnchor(c,u):null);
 if(shared)return {kind:'shared',short:'gemeinsame Fundstelle '+shared,
  label:'Gemeinsame Fundstelle mit '+shared+': dieser Ausschnitt ist der Layoutanker einer anderen Einheit, unabhängig nicht belegt. Ankerblöcke von '+shared+', keine eigene Region dieser Einheit.'};
 // Der Server sagt bereits, dass kein Textausschnitt belegt ist: diese Aussage hat Vorrang vor jeder
 // JS-Nachbildung (auch vor Teilanker/Abweichung).
 if(prServerLayout(c))return {kind:'layout',basis:prBasis(c),
  short:(prBasis(c)||'Hülle')+', nur Orientierung',
  label:'Serverbefund: '+(prBasis(c)==='Rastermarke'?'Rastermarke ohne Textbeleg':'kein belegter Textausschnitt')+(c.bbox_navigation_only?(c.ids.length>1?' · Hülle aus mehreren Teilen':' · abgeleitete Blockgeometrie ohne Textanker'):'')+' · nur Orientierung, keine Region dieser Einheit.'};
 // A single text block that does not reproduce the unit text is a fragment, not a region.
 const textBasis=c.basis==='text_exact'||c.basis==='text_similarity'||!c.basis;
 const text=prNormText(c.source_text),unit=u?prNormText(u.text):'';
 if(textBasis&&(c.segments?.length||1)===1&&c.ids.length===1&&text&&unit&&text!==unit){
  if(unit.includes(text))return {kind:'partial',short:'Teilanker',
   label:'Teilanker: der Ausschnitt deckt den Einheitstext nicht ab · nur Orientierung, keine Region.'};
  return {kind:'divergent',short:'Text weicht ab',
   label:'Text weicht vom Einheitstext ab · nur Orientierung, keine Region.'};
 }
 if(prAdvisory(c))return {kind:'layout',short:'Hülle, nur Navigation',
  label:'Hülle aus mehreren Teilen: nur Orientierung zur Navigation; die Teilboxen stehen in Lesereihenfolge, die Zwischenräume sind nicht belegt, eine Region ist das nicht.'};
 return {kind:'complete',short:'',label:''};
}
function prCandidateCurrent(state){
 return prCandidates===state&&prSeq===state.seq&&pr===state.page&&prActive===state.unit.id
        &&prTarget===state.page.page&&$('pr-page').value===state.page.page&&run===state.page.run&&!$('page-review').hidden;
}
async function prLoadCandidates(u){
 const activeCard=$('pr-active-unit'),pane=activeCard&&activeCard.querySelector('.pr-candidates');
 if(!pane){prCandidates=null;return}
 const status=pane.querySelector('.pr-candidate-status');
 const options=pane.querySelector('.pr-candidate-options'),content=pane.querySelector('.pr-candidate-content');
 const wrap=pane.querySelector('.pr-candidate-wrap'),summary=wrap.querySelector('summary');
 const state={unit:u,page:pr,seq:prSeq,selected:null,options,content,status,open:null,pane,rows:null};prCandidates=state;
 options.replaceChildren();content.replaceChildren();
 if(!compareKinds.has(u.kind)){
  wrap.hidden=true;status.textContent='Für diesen Knotentyp bietet die Kandidatensuche keine Regionsvorschläge. Region bei Bedarf manuell markieren.';
   prDrawerLine(state,'nicht verfügbar für diesen Typ · manuell markieren');return;
  }
  status.textContent='Regionsvorschläge werden gesucht …';prDrawerLine(state,'werden gesucht …');
 try{
  const x=await api('/api/compare?'+new URLSearchParams({run:pr.run,page:pr.page,node:u.id}));
  // Der Server nennt vollstaendig gedeckte Anker getrennt, damit die Kandidatenliste selbst
  // unveraendert bleibt; die Anzeige bekommt das Merkmal hier auf ihrer Kopie.
  const anchored=new Set((x.complete_native_anchor_ids||[]).map(ids=>ids.join()));
  for(const c of x.candidates||[])c.complete_native_anchor=anchored.has((c.ids||[]).join());
  if(!prCandidateCurrent(state))return;
  state.open=x.source_candidates_open||null;
  if(x.page!==pr.page||x.node!==u.id||x.revision!==pr.revision||x.snapshot!==u.snapshot||x.image_sha256!==pr.image_sha256||x.size_px?.join()!==pr.size_px?.join()){
   prStale=true;prReady=false;prClock=null;paintRegion();
   note('pr-status','Reviewstand geändert. Seite neu laden; Regionsübernahme und Freigabe gesperrt.',true);
   // Der Grund steht in der Kartenrueckmeldung; die Karte nennt nur den naechsten Schritt.
   status.textContent='Nicht aktuell.';prDrawerLine(state,'nicht aktuell · Seite neu laden');return;
  }
  const [width,height]=pr.size_px;
  const validBox=b=>Array.isArray(b)&&b.length===4&&b.every(Number.isFinite)&&b[0]>=0&&b[1]>=0&&b[2]<=width&&b[3]<=height&&b[0]<b[2]&&b[1]<b[3];
  const rows=x.candidates.flatMap((candidate,i)=>{
   const b=candidate.bbox;
   if(!validBox(b)||!Array.isArray(candidate.ids))return [];
   const segments=candidate.segments;
   if(segments!==undefined&&(!Array.isArray(segments)||segments.some(s=>!s||!validBox(s.bbox)||!Array.isArray(s.ids)||s.image_sha256!==x.image_sha256||s.physical!==Number(x.page.slice(1)))))return [];
   return [{...candidate,index:i+1,box:[Math.floor(b[0]),Math.floor(b[1]),Math.ceil(b[2]),Math.ceil(b[3])]}];
  });
  // Anzahl und Vorrang nennt bereits die Drawer-Zeile (prDrawerLine); hier steht nur der Befund.
  status.textContent=rows.length?(u.source.bbox?'Die gespeicherte Region hat Vorrang vor diesen Alternativen.':'Unbestätigte Vorschläge · Ähnlichkeit ist kein Beleg für die richtige Fundstelle.'):'Keine geeigneten Regionsvorschläge gefunden. Region bei Bedarf manuell markieren.';
  wrap.hidden=!rows.length;state.rows=rows;prDrawerLine(state);
  if(rows.length){wrap.open=!u.source.bbox;summary.textContent='Alternative Vorschläge ('+rows.length+')'+(u.source.bbox?' · eingeklappt, gespeicherte Region gilt':'')}
  for(const c of rows){
   const tier=prTier(c,u);
   const title='Kandidat '+c.index+' · '+(c.ids.length>1?'Mehrblock · '+c.ids.length+' Blöcke':'Einzelblock')+(tier.short?' · '+tier.short:'');
   const item=button(title,()=>{
    if(!prCandidateCurrent(state)||!prReady||prBusy)return;
    prShowCandidate(state,c);paintRegion();prCenter();
   });
   item.className='pr-candidate-option';item.setAttribute('aria-pressed','false');item.dataset.tier=tier.kind;
   item.append(el('span',prScoreLabel(c),'small'));options.append(item);c.button=item;
  }
  // A saved or explicitly drafted/selected region must never be silently replaced.
  if(rows.length&&!u.source.bbox&&!prBoxes.has(u.id)&&!prDrag)prShowCandidate(state,rows[0]);
  paintRegion();prCenter();
 }catch(e){if(prCandidateCurrent(state))status.textContent='Regionssuche nicht verfügbar: '+e.message;prDrawerLine(state,'nicht verfügbar')}
}
// Einzeilige Zusammenfassung des eingeklappten Drawers: Anzahl der Kandidaten und was als Naechstes noetig ist.
// Nur Anzeige; ein Vorschlag bleibt Orientierung und wird hier weder freigegeben noch als Region behauptet.
function prDrawerLine(state,text){
 const status=state.statusEl||state.pane?.querySelector('.pr-candidate-status');if(!status)return;
 if(text===undefined){
  const rows=state.rows||[],u=state.unit,usable=rows.filter(c=>prTier(c,u).kind==='complete'&&!prAdvisory(c)).length;
  const count=rows.length?rows.length+(rows.length===1?' Kandidat':' Kandidaten'):'keine Kandidaten';
  const next=u.source.bbox?'gespeicherte Region gilt':usable?'unbestätigt':'manuelle Zeichnung erforderlich';
  text=count+' · '+next+(state.selected?' · Kandidat '+state.selected.index+' angezeigt':'');
 }
 status.textContent=text;
 if(state.button)state.button.dataset.count=String((state.rows||[]).length);
 if(state.button)state.button.textContent='Regionsvorschläge'+((state.rows||[]).length?' ('+state.rows.length+')':'');
}
function prShowCandidate(state,c){
 prClearLayout();state.selected=c;if(state.rows)prDrawerLine(state);
 for(const option of state.options.children)option.setAttribute('aria-pressed',String(c?.button===option));
 state.content.replaceChildren();
 if(c){
  const tier=prTier(c,state.unit);
  // Eine Herkunftszeile statt drei gleichrangiger Absätze: Quellblöcke, Herkunft, Folge.
  const meta=el('div',undefined,'pr-candidate-meta');
  const row=(label,value)=>{const p=el('p',undefined,'pr-meta');
   p.append(el('span',label,'pr-meta-label'),el('span',value,'pr-meta-value'));meta.append(p);return p};
  row('Quellblöcke',c.ids.join(', ')+(prAdvisory(c)?'':' · Pixel '+c.box.join(', ')));
  // Herkunft: /api/compare liefert nur Angebote. Einen Prüfbeleg (Token) gibt es hier nie.
  const origin=row('Herkunft','angebotene Geometrie · kein Tokenweg aus dieser Anzeige');
  origin.dataset.origin='offered';
  if(tier.label)meta.append(el('p',tier.label,'pr-tier'));
  // Der offene Befund der Quellensuche ist selbst ein Ergebnis und bleibt sichtbar.
  if(state.open)meta.append(el('p','Offener Befund der Quellensuche: '+state.open,'pr-open warn'));
  // Huellen und Teilboxen sind Orientierung; pruefbar ist nur eine selbst aufgezogene Region.
  if(['layout','shared','partial','divergent'].includes(tier.kind))
   meta.append(el('p','Prüfbar ist ausschließlich eine selbst aufgezogene Region (manual_draw_required).','pr-constraint'));
  state.content.append(meta);
  if(c.segments?.length){
   const parts=el('ol',undefined,'pr-segments');
   if(prAdvisory(c)&&c.segments.length>1)parts.setAttribute('aria-label','Teilboxen in Lesereihenfolge');
   for(const s of c.segments){
    const part=el('li',s.ids.join(', ')+' · '+s.bbox.join(', ')+' · '+s.method+' · PDF-Seite '+s.physical+' · Render '+s.image_sha256.slice(0,12),'small');
    part.title='PDF SHA-256: '+s.document_sha256+'; Render SHA-256: '+s.image_sha256;parts.append(part);
   }
   state.content.append(parts);
  }else if(prAdvisory(c))state.content.append(el('p','Keine einzelnen bildgebundenen Teilboxen verfügbar.','warn'));
  if(c.source_rows)state.content.append(matrix(c.source_rows));
  else if(c.source_text)state.content.append(el('pre',c.source_text));
 }
}
// Signierter Vorschau-Beleg fuer eine Region: Kandidat ueber seine Block-IDs, eigene
// Zeichnung ueber die Pixelbox. Der Beleg ist die Herkunft (candidate/drawn_attested);
// ohne ihn bleibt ein Schritt unbelegter Vorschlag und eine Freigabe ist gesperrt.
async function prRegionClaim(u,spec){
 const x=await api('/api/q2g/preview',{run:pr.run,page:pr.page,node:u.id,
   ids:spec.ids||null,manual_box:spec.ids?null:spec.box});
 return {token:x.token||null,notice:x.notice||''};
}
// Region pruefen und in die ausdrueckliche Freigabe fuehren: die Vorschau stellt den Beleg aus
// (drawn_attested/candidate), danach oeffnet sich der Bestaetigungsdialog. Bewusst KEIN
// automatischer Schreibvorgang - das Bestaetigungsflag bleibt dem Dialog mit Haken.
async function prReviewRegion(u,spec){
 if(!prReady||prBusy||prActive!==u.id)return;
 // Freigeben nur nach gespeicherter Region UND bestaetigtem Knoten (Karten-Knopf bis dahin aus).
 if(u.state!=='confirmed'||!prRegionOnly(u))return;
 // Bereits bestaetigte, belegte Region: direkt in den Freigabedialog (Stored-Path der
 // Batch-Route). Ein Kandidat daneben - z. B. ein Mehrblock-Vorschlag - darf die
 // gespeicherte Region nicht verdraengen; sonst endet der Klick in einer Notice statt
 // in einem Beleg ("Unbestätigte Teilregionen in Lesereihenfolge").
 if(u.state==='confirmed'&&u.source?.bbox&&u.source.region_attested===true){
  prAttested.delete(u.id);paintRegion();prOpenConfirm(u);return;
 }
 const ids=spec&&spec.ids?spec.ids:null,box=ids?null:(spec&&spec.box)||prBox(u);
 let token=null,notice='';
 prBusy=true;prTick();
 try{
  let proof=await prRegionClaim(u,ids?{ids}:{box});token=proof.token;notice=proof.notice;
 }
 catch(e){notice='Vorschau nicht möglich: '+e.message}
 finally{prBusy=false;prTick();paintRegion()}
 if(!token){unitNote(u.id,'Keine Freigabe: '+(notice||'kein unabhängiger Beleg'),true);return}
 prAttested.set(u.id,ids?{ids}:{box});
 paintRegion();
 prOpenConfirm(u);
}
async function prSaveRegion(u,box,reason,ids=null){
 if(!prReady||prBusy||prActive!==u.id||!box)return;
 if(!actorFrom('pr-actor','pr-actor-error')){unitNote(u.id,'Region nicht gespeichert: Name / Kennung oben ergänzen.',true);return;}
 if(['approved','partial'].includes(u.state)&&!confirm('Die bestehende Freigabe dieser Einheit wird zurückgesetzt. Region trotzdem speichern?'))return;
 // Beleg zuerst, dann schreiben: die Vorschau prueft die Unabhaengigkeit der Zeichnung.
 const extra={bbox:box,reason};let tail='';
 try{
  const proof=await prRegionClaim(u,ids?{ids}:{box});
  if(proof.token)extra.bbox=proof.token.claim.bbox,extra.claim=proof.token;
  else tail=' Region ist nicht unabhängig belegt; Freigabe bleibt gesperrt.';
 }catch(e){tail=' Beleg nicht abrufbar ('+e.message+'); Freigabe bleibt gesperrt.'}
 await changeUnit(u,'map',extra,null,tail);
}
function prOutlineLabels(){
 const labels=new Map(),catalog=new Map();
 for(const group of pr.role_groups||[])for(const item of group.roles){labels.set(item.id,item.label);catalog.set(item.id,item)}
 return {labels,catalog};
}
function prOutlineName(id,labels){
 return id?(labels.get(id)||prParentLabel(id)):'ohne Rolle';
}
function prOutlineSummary(u){
 const {labels,catalog}=prOutlineLabels();
 const role=u.role||u.proposed||(u.kind==='heading'?'heading':'body');
 const level=u.level??(catalog.get(role)?.default_level??1);
 return 'Gliederung · '+prOutlineName(u.role||role,labels)+(level?' · Ebene '+level:'')
  +(u.parent?' · unter '+prOutlineName(u.parent,labels):'');
}
// Felder wie im frueheren Dialog: volle Funktionalitaet, aber ohne Inhaltstext.
function prClassifyForm(u,pane){
 const role=el('select'),level=el('input'),target=el('input'),parent=el('select');
 role.setAttribute('aria-label','Strukturtyp');level.setAttribute('aria-label','Ebene');
 target.setAttribute('aria-label','Gedruckte Zielseite');parent.setAttribute('aria-label','Übergeordnete Einheit');
 const catalog=new Map();
 for(const group of pr.role_groups||[]){const options=el('optgroup');options.label=group.label;
  for(const item of group.roles){catalog.set(item.id,item);const o=el('option',item.label);o.value=item.id;options.append(o)}role.append(options)}
 const initial=u.role||u.proposed||(u.kind==='heading'?'heading':'body');role.value=initial;
 level.type='number';level.min=1;level.max=6;level.step=1;
 level.value=u.level??catalog.get(initial).default_level??'';target.value=u.toc_target||'';target.maxLength=12;
 // Elternauswahl: nur Einheiten dieser Seite aus Gliederung/Aufgabe/Liste, nie der Knoten selbst.
 const none=el('option','— keine —');none.value='';parent.append(none);
 for(const other of pr.units){
  if(other.id===u.id||!prHierarchy.has(other.role_family))continue;
  const option=el('option',prParentLabel(other.id));option.value=other.id;parent.append(option);
 }
 parent.value=[...parent.options].some(o=>o.value===u.parent)?u.parent:'';
 // Ein gespeichertes Elternteil nie stillschweigend verlieren.
 if(u.parent&&!parent.value){const keep=el('option',u.parent+' (nicht in dieser Liste)');keep.value=u.parent;parent.append(keep);parent.value=u.parent}
 const field=(name,x)=>{const l=el('label',name+' ');l.append(x);pane.append(l);return l};
 field('Strukturtyp',role);
 const levelField=field('Ebene',level),required=el('span','(Pflicht)','pr-required'),targetField=field('Gedruckte Zielseite',target);
 levelField.append(required);field('Übergeordnete Einheit',parent);
 const levelNote=el('span','','pr-level-note small');levelField.append(levelNote);
 const status=el('p','','pr-edit-status small');status.setAttribute('role','status');
 // Nur die Struktur wird gesendet; der Text der Einheit bleibt unveraendert.
 const spec=()=>({text:u.text.replace(/^#{1,6}\s+/,''),role:role.value,
  level:level.disabled||level.value===''?null:Number(level.value),target:target.disabled?'':target.value,parent:parent.value});
 const levelOk=()=>level.disabled||(level.value===''?!level.required:level.checkValidity()&&Number.isInteger(Number(level.value))&&Number(level.value)>=1&&Number(level.value)<=6);
 const deriveLevel=(apply=true)=>{
  const p=pr.units.find(x=>x.id===parent.value);
  if(!p){levelNote.textContent='';return false}
  if(!Number.isInteger(p.level)||p.level<1||p.level>6){levelNote.textContent='Übergeordnete Einheit ohne eindeutige Ebene – Ebene manuell wählen.';return false}
  if(p.level>=6){levelNote.textContent='Übergeordnete Einheit hat bereits die maximale Ebene 6 – Ebene manuell prüfen.';return false}
  const next=p.level+1,current=level.value===''?null:Number(level.value);
  if(apply||current===null)level.value=String(next);
  levelNote.textContent=(apply||current===null||current===next)
    ?'Aus übergeordneter Einheit abgeleitet: '+p.level+' + 1 = '+next+' (manuell korrigierbar).'
    :'Gespeicherte Ebene '+current+'; aus Elternebene folgt '+next+'. Der Wert bleibt bis zu einer Eltern-/Rollenänderung erhalten.';
  return true;
 };
 const update=()=>{
  const item=catalog.get(role.value),fam=item?item.family:null,must=prHierarchy.has(fam)&&fam!=='list';
  levelField.hidden=level.disabled=item.default_level===null&&!prHierarchy.has(fam);
  level.required=must;if(must)level.setAttribute('aria-required','true');else level.removeAttribute('aria-required');
  required.hidden=!must;level.placeholder=fam==='list'?'leer = 1':'';
  targetField.hidden=target.disabled=role.value!=='toc_entry';
  if(!parent.value)levelNote.textContent='';
 };
 role.onchange=()=>{level.value=role.value===initial?(u.level??catalog.get(initial).default_level??''):(catalog.get(role.value).default_level??'');prEditStatus(pane,'');update();if(parent.value)deriveLevel()};
 parent.onchange=()=>{
  if(!parent.value){
   levelNote.textContent='';
   if(!level.disabled){const fallback=catalog.get(role.value).default_level??'';level.value=fallback===null?'':String(fallback)}
  }else deriveLevel();
  prEditStatus(pane,'')
 };update();
 if(parent.value)deriveLevel(false);
 const save=el('button','Gliederung speichern','pr-outline-save');save.type='button';
 save.onclick=()=>{
  if(!levelOk()){prEditStatus(pane,'Ebene muss eine ganze Zahl von 1 bis 6 sein. Keine Änderung gespeichert.',true);level.focus();return}
  prEditStatus(pane,'');
  return changeUnit(u,'classify_unit',spec(),pane);
 };
 const reset=el('button','Zurücksetzen','pr-outline-reset');reset.type='button';
 reset.onclick=()=>{
  role.value=initial;level.value=u.level??catalog.get(initial).default_level??'';
  target.value=u.toc_target||'';parent.value=[...parent.options].some(o=>o.value===u.parent)?u.parent:'';
  update();if(parent.value)deriveLevel(false);prEditStatus(pane,'');
 };
 pane.append(status);
 return {save,reset,status};
}
function prOutlineBody(u){
 // Koerper des Gliederungsfelds; die Sichtbarkeit steuert die Panel-Zeile der Karte.
 const body=el('div',undefined,'pr-outline-body pr-edit');
 const {save,reset}=prClassifyForm(u,body);
 const actions=el('div',undefined,'pr-outline-actions');actions.append(save,reset);
 body.append(actions);
 return body;
}
// Zwei Knoepfe oeffnen ihre Karte in der Einheit (statt Balken mit Dropdown). Nur eine
// Karte gleichzeitig offen; ein zweiter Klick schliesst sie wieder (Declutter).
function prPanelRow(u,pane,classifiable){
 const row=el('div',undefined,'pr-panel-row'),host=el('div',undefined,'pr-panel');
 host.id='pr-panel-'+u.id;host.hidden=true;
 // Der Kandidatenteil bleibt im DOM (Zustand und Belege haengen daran); das Gliederungs-
 // formular wird erst beim Oeffnen gebaut.
 const slotC=el('div',undefined,'pr-panel-slot');slotC.append(pane);slotC.hidden=true;
 const slotO=el('div',undefined,'pr-panel-slot');slotO.hidden=true;
 host.append(slotC,slotO);
 const entries={candidates:{slot:slotC},outline:{slot:slotO,build:()=>prOutlineBody(u)}};
 if(!classifiable)delete entries.outline;
 const make=(kind,label)=>{
  const b=button(label,()=>toggle(kind));b.type='button';b.className='pr-panel-btn';
  b.dataset.panel=kind;b.setAttribute('aria-expanded','false');b.setAttribute('aria-controls',host.id);
  entries[kind].btn=b;row.append(b);return b;
 };
 make('candidates','Regionsvorschläge');
 if(classifiable)make('outline','Gliederung');
 pane.statusEl=pane.querySelector('.pr-candidate-status');pane.button=entries.candidates.btn;
 let openKind=null;
 function toggle(kind){
  const same=openKind===kind;
  for(const k in entries)entries[k].btn?.classList.toggle('is-open',!same&&k===kind);
  for(const k in entries)entries[k].btn?.setAttribute('aria-expanded',String(!same&&k===kind));
  slotC.hidden=true;slotO.hidden=true;host.hidden=true;
  if(same){openKind=null;return}
  openKind=kind;
  const entry=entries[kind];
  if(entry.build&&!entry.slot.childElementCount)entry.slot.append(entry.build());
  entry.slot.hidden=false;host.hidden=false;
 }
 row.toggle=toggle;row.close=()=>{if(openKind)toggle(openKind)};row.host=host;row.entries=entries;
 // Knopfzeile und Panel-Karte bleiben zusammen, damit das Panel unter den Knoepfen steht.
 const block=el('div',undefined,'pr-panel-block');block.append(row,host);
 return block;
}
function prCandidatePanel(u){
 // Drawer (<details>): eingeklappt mit einer Zeile; Kandidaten, Herkunft und Hinweise erst nach dem Aufklappen.
 const pane=el('div',undefined,'pr-candidates pr-panel-card'),status=el('p','','pr-candidate-status small');
 pane.id='pr-candidates-'+u.id;status.setAttribute('role','status');
 const adopt=button('Region übernehmen',()=>{
  const state=prCandidates,c=prCandidate(u);
  if(!c||prAdvisory(c)||!prCandidateCurrent(state))return;
  return prSaveRegion(u,c.box,'Regionsvorschlag im Seitenreview übernommen; Quellblöcke: '+c.ids.join(', ')+'. Keine Freigabe.',c.ids);
 });
 adopt.className='pr-adopt';adopt.disabled=true;
 // Kandidat pruefen und freigeben: die Vorschau attestiert die Block-IDs (Herkunft candidate).
 // Das ist der frueher gewohnte Weg; ohne Beleg bleibt der Knopf wirkungslos und nennt den Grund.
 const adoptFreeze=button('Prüfen und freigeben',()=>{
  const state=prCandidates,c=prCandidate(u);
  if(!c||!prCandidateCurrent(state))return;
  return prReviewRegion(u,{ids:c.ids});
 });
 adoptFreeze.className='pr-adopt-freeze pr-primary';adoptFreeze.disabled=true;
 adoptFreeze.title='Diesen Vorschlag prüfen und persönlich freigeben';
 // Primaeraktion: buildPage setzt den Knopf in die Aktionsleiste der Karte.
 const manual=button('Manuell korrigieren',()=>prMarkRegion(u));
 manual.className='pr-manual';manual.title='Region im Original selbst aufziehen (m)';
 // Sekundaeraktion: buildPage setzt den Knopf in das Menue der Karte.
 const layout=button('Ableitungsstruktur prüfen',()=>prDerivation(u,pane));layout.className='pr-derive';layout.disabled=true;
 const actions=el('div',undefined,'pr-actions');actions.append(adopt,adoptFreeze);
 // A stored region is the authoritative fact; unconfirmed alternatives are secondary.
 const wrap=el('details',undefined,'pr-candidate-wrap'),summary=el('summary','Alternative Vorschläge');
 const options=el('div',undefined,'pr-candidate-options');wrap.append(summary,options);wrap.hidden=true;
 const body=el('div',undefined,'pr-drawer-body');
 body.append(status,el('p',u.source.bbox?'Gespeicherte Originalregion: '+u.source.bbox.join(', ')+' · bildgebunden, hat Vorrang.':'Keine gespeicherte Originalregion.','pr-saved-region small'),wrap,
             el('div',undefined,'pr-candidate-content'),actions);
 // Gespeicherte Herkunft nur anzeigen, wenn der Server sie fuehrt (Altbestand hat keine).
 if(u.source.status==='manual_region'&&u.source.region_origin){
  const so=el('p','Herkunft der gespeicherten Region: '+prOriginText(u.source.region_origin),'pr-origin small'+(u.source.region_origin==='drawn_attested'?'':' warn'));
  so.dataset.origin=u.source.region_origin;body.append(so);
 }
 if(u.derivation_risk)body.append(el('p','Bruchnotation im Ableitungskontext: Original prüfen. Für die Layoutprüfung die Ableitung möglichst eng markieren.','warn'));
 const view=el('div',undefined,'pr-layout');view.setAttribute('aria-live','polite');body.append(view);
 pane.append(body);
 pane.manualButton=manual;pane.deriveButton=layout;pane.statusEl=status;
 return pane;
}
// Region selbst markieren: Fokus auf das Original. Der Hinweis steht genau einmal - in der Karte
// (Drawer-Zeile und Kandidatenstatus) -, nicht zusaetzlich in einer globalen Meldung.
function prMarkRegion(u){
 if(!u||!prReady||prBusy)return;
 if(prActive!==u.id)activate(u.id);
 $('pr-viewport').focus();
 const text='Im Original die gewünschte Region neu aufziehen. Anschließend „Region speichern“ wählen.';
 const card=[...$('pr-units').children].find(c=>c.dataset.id===u.id);
 const status=card?.querySelector('.pr-candidate-status');
 if(status)status.textContent=text;
 if(card&&prCandidates?.unit===u)prDrawerLine(prCandidates,'Region im Original aufziehen · dann „Region speichern“');
}
async function prDerivation(u,pane){
 const state=prCandidates,box=prPreviewBox(u),out=pane.querySelector('.pr-layout');
 if(!prReady||prBusy||!state||!prCandidateCurrent(state)||!box||prAdvisory(prCandidate(u)))return;
 const keep=()=>prReady&&prCandidateCurrent(state)&&prPreviewBox(u)?.join()===box.join();
 const req=state.layoutRequest=(state.layoutRequest||0)+1;
 out.textContent='Originalgeometrie wird gelesen …';
 try{
  const x=await api('/api/derivation-layout',{run:pr.run,page:pr.page,node:u.id,revision:pr.revision,snapshot:u.snapshot,image_sha256:pr.image_sha256,bbox:box});
  if(!keep()||state.layoutRequest!==req)return;
  if(x.image_sha256!==pr.image_sha256||x.physical!==Number(pr.page.slice(1))||x.bbox.join()!==box.join())throw Error('Keine eindeutige Originalbindung.');
  out.replaceChildren(el('strong','Aus Originalgeometrie · nicht freigegeben'));
  if(x.latex){
   const mathOnly=u.kind==='display_math'||/^\s*\$\$?[^$]+\$\$?\s*$/.test(u.text);
   if(!mathOnly){
    out.append(renderForEditor({kind:'display_math',text:'$$'+x.latex+'$$'},{engine:'native'}),el('pre',x.latex),
      el('p','Übernahme nur für reine Formeleinheiten. Dieser Knoten enthält weiteren Text; bitte den Ausdruck über „Bearbeiten“ gezielt einsetzen.','small'));
   }else{
    const adopt=button('Als Korrektur übernehmen (keine Freigabe)',()=>prAdoptDerivation(u,box,x.latex,state));
    const bound=Array.isArray(u.source.bbox)&&box.join()===u.source.bbox.join();
    adopt.className='pr-adopt-structure';adopt.disabled=!bound;
    if(!bound)adopt.title='Nur möglich, wenn die gespeicherte Originalregion exakt dieser Prüfausschnitt ist.';
    out.append(renderForEditor({kind:'display_math',text:'$$'+x.latex+'$$'},{engine:'native'}),el('pre',x.latex),
      el('p',bound?'Vorschlag mit dem Original vergleichen. Die Übernahme speichert eine Korrektur, keine Freigabe, gebunden an Einheit, Region und Revision.':'Vorschlag mit dem Original vergleichen. Zuerst die Originalregion speichern; eine freie Vorschau kann nicht übernommen werden.','small'),adopt);
   }
  }else out.append(el('p','Keine eindeutige kompakte Formel. Positionierte Zeichen und erfasste Striche, kein automatisch abgeleiteter Beweisbaum. Originalausschnitt maßgeblich.','small'));
  const ns='http://www.w3.org/2000/svg',svg=document.createElementNS(ns,'svg');
  svg.setAttribute('viewBox',[box[0],box[1],box[2]-box[0],box[3]-box[1]].join(' '));
  svg.setAttribute('width',Math.min(700,2*(box[2]-box[0])));svg.setAttribute('role','img');svg.setAttribute('aria-label','Geometrie aus der Textschicht des Originals');
  for(const g of x.glyphs){
   const t=document.createElementNS(ns,'text');t.textContent=g.text;t.setAttribute('x',g.xy[0]);t.setAttribute('y',g.xy[3]-0.15*g.size);
   t.setAttribute('font-size',g.size);t.setAttribute('font-family','Cambria Math,serif');t.setAttribute('fill','currentColor');svg.append(t);
  }
  for(const [left,y,right] of x.bars){const line=document.createElementNS(ns,'line');for(const [key,v] of Object.entries({x1:left,x2:right,y1:y,y2:y,stroke:'currentColor'}))line.setAttribute(key,v);svg.append(line);}
  out.append(svg);
 }catch(e){if(keep()&&state.layoutRequest===req)out.textContent='Layoutprüfung nicht möglich: '+e.message+' Originalausschnitt manuell prüfen.';}
}
function prAdoptDerivation(u,box,latex,state){
 if(!prReady||prBusy||!prCandidateCurrent(state))return;
 const saved=u.source.bbox;
 if(!Array.isArray(saved)||box.join()!==saved.join()){note('pr-status','Übernahme abgelehnt: Die geprüfte Originalregion ist nicht gespeichert oder weicht vom Prüfausschnitt ab.',true);return}
 const text=(u.kind==='display_math'?'$$':'$')+latex+(u.kind==='display_math'?'$$':'$');
 if(!confirm('Ableitungsstruktur als Korrektur übernehmen?\n\nEinheit: '+u.id+'\nRegion: '+saved.join(', ')+'\nRevision: '+pr.revision+'\n\nEs wird eine Korrektur gespeichert, keine Freigabe. Eine bestehende Freigabe dieser Einheit wird zurückgesetzt.'))return;
 return changeUnit(u,'correct',{text,bbox:saved});
}
function prClearLayout(){
 if(prCandidates){prCandidates.layoutRequest=(prCandidates.layoutRequest||0)+1;$('pr-active-unit')?.querySelector('.pr-layout')?.replaceChildren();}
}
function note(id,text,error=false){const p=$(id);p.textContent=text;p.classList.toggle('error',error);}
// Eine Meldung, eine Stelle: die Karte traegt den Befund ihrer Einheit; #pr-status bekommt ihn nur,
// wenn keine Karte da ist (z. B. Seite noch nicht aufgebaut) - nie beides gleichzeitig.
function unitNote(id,text,error=false){
 const card=[...$('pr-units').children].find(c=>c.dataset.id===id),p=card?.querySelector('.pr-feedback');
 if(p){p.textContent=text;p.classList.toggle('error',error);return true}
 note('pr-status',text,error);return false;
}
function actorFrom(id,errorId){
 const input=$(id),name=input.value.trim();
 if(name&&name.length<=128){input.removeAttribute('aria-invalid');note(errorId,'');return name;}
 note(errorId,'Bitte Name / Kennung eingeben (maximal 128 Zeichen).',true);
 input.setAttribute('aria-invalid','true');input.focus();return null;
}
$('pr-actor').addEventListener('input',()=>{
 if($('pr-actor').hasAttribute('aria-invalid')){ $('pr-actor').removeAttribute('aria-invalid');note('pr-actor-error',''); }
});
function prCenter(){
 const u=pr?.units.find(x=>x.id===prActive),box=u&&prPreviewBox(u),image=$('pr-image'),viewport=$('pr-viewport');
 if(!prReady||!box)return;
 viewport.scrollTo((box[0]+box[2])*image.clientWidth/(2*pr.size_px[0])-viewport.clientWidth/2,
                   (box[1]+box[3])*image.clientHeight/(2*pr.size_px[1])-viewport.clientHeight/2);
}
function prSetZoom(value){
 prZoom=Math.max(100,Math.min(300,value));$('pr-zoom').textContent=prZoom+' %';
 $('pr-picture').style.width=prZoom+'%';$('pr-zoom-out').disabled=prZoom===100;$('pr-zoom-in').disabled=prZoom===300;
 prCenter();
}
$('pr-zoom-in').onclick=()=>prSetZoom(prZoom+25);
$('pr-zoom-out').onclick=()=>prSetZoom(prZoom-25);
$('pr-zoom-fit').onclick=()=>prSetZoom(100);
$('pr-center').onclick=prCenter;
// Sichtbarer Einstieg zum Aufziehen einer Region: der Zeigemodus ist immer aktiv, dieser Knopf
// nennt ihn, haelt den Hinweis sichtbar und sperrt nichts. Ohne aktive Einheit sagt er warum.
function prArmDraw(){
 if(!prReady){note('pr-status','Originalbild nicht gebunden. Region zeichnen gesperrt.',true);return;}
 if(!prActive){note('pr-status','Zuerst eine Einheit in der Liste wählen; dann im Original ziehen.',true);return;}
 $('pr-drawhint').hidden=false;
 $('pr-viewport').focus();
 prCenter();
}
$('pr-draw').onclick=()=>prArmDraw();
function prCrop(canvas,box,limit=700){
 const [x,y,r,b]=box,scale=Math.min(1,limit/Math.max(r-x,b-y));
 canvas.width=Math.max(1,Math.round((r-x)*scale));canvas.height=Math.max(1,Math.round((b-y)*scale));
 canvas.style.maxWidth='100%';canvas.style.display='block';canvas.setAttribute('aria-label','Originalregion der Einheit');
 canvas.getContext('2d').drawImage($('pr-image'),x,y,r-x,b-y,0,0,canvas.width,canvas.height);
}
function paintRegion(drag=null){
 const u=pr?.units.find(x=>x.id===prActive),candidate=u&&prCandidate(u),box=drag||(u&&prPreviewBox(u)),svg=$('pr-svg');svg.replaceChildren();
 const tier=u&&prTier(candidate,u),advisory=!drag&&prAdvisory(candidate);
 if(box&&prReady){
  const boxes=advisory?(candidate.segments||[]).map(s=>s.bbox):[box];
  for(const [left,top,right,bottom] of boxes){
   const rect=document.createElementNS('http://www.w3.org/2000/svg','rect');
   for(const [k,v] of Object.entries({x:left,y:top,width:right-left,height:bottom-top}))rect.setAttribute(k,v);
   if(tier?.kind==='shared')rect.setAttribute('stroke-dasharray','12 8');
   svg.append(rect);
  }
 }
 const label=!box?null:drag?'Manueller Entwurf':candidate?(tier?.kind==='shared'?'Gemeinsame Fundstelle mit '+tier.short.replace('gemeinsame Fundstelle ','')+' · unabhängig nicht belegt':tier?.kind==='partial'?'Teilanker (Orientierung, keine Region)':tier?.kind==='divergent'?'Text weicht ab (Orientierung, keine Region)':tier?.kind==='layout'?'Hülle (nur Navigation, keine Region)':'Unbestätigter Vorschlag'):prBoxes.has(u.id)?'Manueller Entwurf':u.source.bbox?'Gespeicherte Region':u.suggestion?'Importanker (Orientierung, keine Region)':'Unbestätigter Vorschlag';
 $('pr-source').textContent=!prReady?'Bildbindung nicht verfügbar.':!u?'Einheit rechts wählen und links Originalregion markieren.':box?label+' · '+box.join(', ')+(!candidate&&u.suggestion_basis&&!u.source.bbox&&!prBoxes.has(u.id)?' · '+u.suggestion_basis:''):'Keine Region. Links aufziehen.';
 $('pr-center').disabled=!box||!prReady;
 for(const crop of $('pr-units').querySelectorAll('.pr-crop')){
  const show=!!(box&&prReady&&!drag&&!advisory&&crop.closest('.pr-card')?.id==='pr-active-unit');crop.hidden=!show;
  if(show)prCrop(crop,box);
 }
 // A suggestion or import anchor is orientation only: approval needs a saved or personally drawn region.
 const regionOnly=unit=>!!unit.source.bbox||prBoxes.has(unit.id);
 for(const b of $('pr-units').querySelectorAll('.pr-map')){const unit=pr.units.find(x=>x.id===b.closest('.pr-card').dataset.id);b.disabled=prBusy||!prReady||!!prCandidate(unit)||!regionOnly(unit);b.hidden=!prBoxes.has(unit.id)&&unit.id!==prActive}
 for(const b of document.querySelectorAll('#pr-draw'))b.disabled=prBusy||!prReady
 // Ampel live nachziehen: eine gezeichnete Box hebt die Stufe sofort auf "ohne Beleg".
 for(const card of $('pr-units').children){const unit=pr.units.find(x=>x.id===card.dataset.id);if(!unit)continue;
  const proof=prProof(unit);card.dataset.proof=proof.level;
  const pill=card.querySelector('.pr-proof');if(pill){pill.textContent=proof.label;pill.dataset.proof=proof.level}
  const f=card.querySelector('.pr-freeze');if(f)f.dataset.proof=proof.level}
 for(const b of $('pr-units').querySelectorAll('.pr-freeze')){const unit=pr.units.find(x=>x.id===b.closest('.pr-card').dataset.id);
  // Freigeben erst nach Region UND bestaetigtem Knoten: bis dahin ausgegraut, dann gruen.
  const ready=!!unit&&prReady&&!prBusy&&prRegionOnly(unit)&&unit.state==='confirmed'&&!unit.conflict&&unit.renderable;
  b.hidden=false;b.disabled=!ready;b.dataset.ready=ready?'true':'false';
  b.title=ready?'Region im Original prüfen; Freigabe im Dialog ausdrücklich bestätigen'
   :unit&&!prRegionOnly(unit)?'Zuerst eine Region speichern oder am Original aufziehen.'
   :'Region bestätigen (Zustand confirmed), dann freigeben.'}
 const active=$('pr-active-unit');
 if(active){
  // Kandidatenknoepfe leben im Panel und sind erst gebaut, wenn es offen war.
  const adoptButton=active.querySelector('.pr-adopt');
  if(adoptButton){
   adoptButton.disabled=!candidate||advisory||!prReady||prBusy||!u.renderable||u.conflict||tier?.kind==='partial'||tier?.kind==='divergent'||tier?.kind==='shared';
   // Warum der Knopf sperrt, muss am Knopf stehen - nicht nur im Kleingedruckten.
   adoptButton.title=adoptButton.disabled
    ?'Nur ein Vorschlag mit eigenem Textbezug lässt sich übernehmen. Hülle und Teilbox sind keine Region: Region selbst am Original aufziehen (m).'
    :'Vorschlag als Regionsvorschlag übernehmen (keine Freigabe).';
  }
  const adoptFreeze=active.querySelector('.pr-adopt-freeze');
  if(adoptFreeze)adoptFreeze.disabled=!prReady||prBusy||!candidate;
  const manualBtn=active.querySelector('.pr-manual');if(manualBtn)manualBtn.disabled=!prReady||prBusy;
  const deriveBtn=active.querySelector('.pr-derive');if(deriveBtn)deriveBtn.disabled=!prReady||prBusy||!box||advisory||!!prDrag;
  for(const option of active.querySelectorAll('.pr-candidate-option'))option.disabled=!prReady||prBusy;
 }
}
// Triage: der Server stuft jede Einheit als auto_pass/review_required ein. Die Anzeige ordnet
// damit nur die Prüfreihenfolge; sie erteilt keine Freigabe und behauptet keinen Reviewzustand.
let prTriageProfile='native', prTriageQueueOnly=false, prTriageOverview=null, prTriageKey='';
function prTriageReasons(u){
 const out=[];
 for(const reason of u?.triage_reasons||[]){
  if(typeof reason!=='string'||!reason)continue;
  // `hint=a,b` wird zu je einem Badge; alle anderen Gründe stehen wie geliefert.
  if(reason.startsWith('hint=')){for(const name of reason.slice(5).split(','))if(name.trim())out.push(name.trim())}
  else out.push(reason.length>44?reason.slice(0,43)+'…':reason);
 }
 return out;
}
function prTriageBadges(u){
 const reasons=prTriageReasons(u),wrap=el('p',undefined,'pr-triage');
 wrap.setAttribute('aria-label','Triage-Gründe: '+(reasons.join(', ')||'keine'));
 wrap.title='Triage-Befund des Servers · keine Freigabe, keine Wertung des Inhalts.';
 for(const name of reasons.slice(0,5)){
  const badge=el('span',name,'pr-triage-badge');
  badge.dataset.defect=/^(?:seitentyp=|finish=|ocr_zeilen_fehlen|low_ocr_confidence)/.test(name)?'page':'unit';
  wrap.append(badge);
 }
 return wrap;
}
function prTriageCounts(){
 const units=pr?.units||[];
 return {auto_pass:units.filter(u=>u.triage_decision==='auto_pass').length,
         review_required:units.filter(u=>u.triage_decision==='review_required').length};
}
function prTriageStatus(){
 const counts=prTriageCounts(),informational=(pr?.triage?.informational||[]).join(', ');
 const detail=informational?' · informativ: '+informational:'';
 const scope=prTriageQueueOnly?' · Ansicht: nur Queue':'';
 $('pr-triage-status').textContent=counts.review_required
  ?'Triage ('+prTriageProfile+'): '+counts.review_required+' in der Queue, '+counts.auto_pass+' auto_pass'+detail+scope
  :'Triage ('+prTriageProfile+'): 0 Queue-Einträge · Seite unauffällig'+detail+scope;
}
async function prLoadTriageOverview(){
 if(!pr||!pr.run)return;
 const key=pr.run+'|'+prTriageProfile,runId=pr.run;
 if(prTriageKey===key&&prTriageOverview)return;
 try{
  const data=await api('/api/triage?'+new URLSearchParams({run:runId,profile:prTriageProfile}));
  if(!pr||pr.run!==runId||data.profile!==prTriageProfile)return;
  prTriageOverview=data;prTriageKey=key;
 }catch(e){
  // Kein Sprungziel ohne Übersicht: der Hinweis bleibt sichtbar, das Review läuft weiter.
  prTriageOverview=null;prTriageKey='';
  $('pr-triage-status').textContent='Triage-Übersicht für Sprungziele nicht verfügbar: '+(e.message||String(e));
 }
}
function prNextQueuePage(){
 const open=(prTriageOverview?.pages||[]).filter(row=>row.review_required>0);
 if(!open.length)return null;
 const index=open.findIndex(row=>row.page===pr?.page);
 return (index>=0?open[(index+1)%open.length]:open[0]).page;
}
function prApplyTriage(){
 // Der Queue-Modus blendet nur `auto_pass` aus; Zustand und Freigabe bleiben Sache des Servers.
 const rows=[...$('pr-units').children].map(card=>[card,pr.units.find(u=>u.id===card.dataset.id)]);
 for(const [card,unit] of rows)card.hidden=prTriageQueueOnly&&unit?.triage_decision==='auto_pass';
 if(rows.some(([card])=>card.dataset.id===prActive&&card.hidden))prActive=rows.find(([card])=>!card.hidden)?.[0].dataset.id||null;
 prTriageStatus();
}
$('pr-triage-queue').onchange=()=>{
 prTriageQueueOnly=$('pr-triage-queue').checked;
 if(pr)prApplyTriage();
};
$('pr-triage-profile').onchange=()=>{
 const value=$('pr-triage-profile').value;
 if(value===prTriageProfile){$('pr-triage-profile').value=prTriageProfile;return}
 const keep=()=>{$('pr-triage-profile').value=prTriageProfile};
 if(prEdit&&!confirm('Ungespeicherte Bearbeitung verwerfen?')){keep();return}
 if(prBoxes.size&&!confirm('Manuelle Bereichsentwürfe werden verworfen. Triage-Profil wechseln?')){keep();return}
 prTriageProfile=value;prTriageOverview=null;prTriageKey='';
 if(pr&&pr.entry&&!prBusy&&!entryLoading)void openPageReview(pr.entry,pr.page,prActive||undefined,{afterWrite:true})
   .catch(e=>note('pr-status','Triage-Profil nicht geladen: '+(e.message||String(e)),true));
 else if(pr){buildPage();void prPrefetchCandidates()}
};
$('pr-triage-next').onclick=()=>{
 const target=prNextQueuePage();
 if(!target){$('pr-triage-status').textContent='Keine Seite mit offenen Triage-Einträgen in dieser Arbeitskopie.';return}
 if(!pr||target===pr.page){note('pr-status','Keine weitere Seite mit offenen Triage-Einträgen.');return}
 prGo(target);
};
// Vorladen: erster Kandidat je Einheit, damit "Freigeben" auch auf nicht aktivierten Karten
// traegt. Sequenziell (kein Burst), gecacht bis zum naechsten Seitenaufbau.
const prPrefetch=new Map();
let prPrefetchRunning=false;
async function prPrefetchCandidates(){
 if(prPrefetchRunning||!prReady)return;
 prPrefetchRunning=true;
 try{
  const queue=pr.units.filter(u=>compareKinds.has(u.kind)&&(u.source_candidates||[]).length
    &&!u.source.bbox&&!prPrefetch.has(u.id));
  for(const unit of queue){
   if(!prReady)break;
   try{
    const x=await api('/api/compare?'+new URLSearchParams({run:pr.run,page:pr.page,node:unit.id}));
    const anchors=new Set((x.complete_native_anchor_ids||[]).map(ids=>ids.join()));
    for(const c of x.candidates||[])c.complete_native_anchor=anchors.has((c.ids||[]).join());
    const first=(x.candidates||[])[0]||null;
    prPrefetch.set(unit.id,first&&Array.isArray(first.ids)&&Array.isArray(first.bbox)?first:null);
   }catch(e){prPrefetch.set(unit.id,null)}
  }
 }finally{prPrefetchRunning=false;paintRegion()}
}
function prProgress(){
 const ok=pr.units.filter(u=>u.state==='approved').length;
 const book=currentLibrary?.books.find(b=>b.entries.some(e=>e.run_id===pr.run)), latest=book?.entries.find(e=>e.run_id===pr.run);
 $('pr-progress').textContent='PDF-Seite '+Number(pr.page.slice(1))+' · '+ok+'/'+pr.units.length+' freigegeben · '+(book?book.title+' · ':'')+'Arbeitskopie: '+(latest?.review?latest.review.approved+'/'+latest.review.total+' Einheiten freigegeben':'Fortschritt nicht verfügbar');
 $('pr-risk').textContent='Seitenklasse: '+pr.page_class+' · '+pr.hint_count+' Kontrollhinweis(e)'+(pr.hint_types.length?' · '+pr.hint_types.join(', '):'');
}
// Eine Karte ist ein eigenes Objekt: root einmal erzeugt, bei Aenderungen (Patch) nur
// diese Karte neu aufgebaut - nicht die ganze Seitenliste.
function prBuildCard(u,i){
  const card=el('article',undefined,'pr-card');card.dataset.id=u.id;
  const main=el('div',undefined,'pr-card-main panel-active');
  if(u.role_family)card.dataset.family=u.role_family;
  const depth=(u.kind==='heading'||u.role_family==='entry')?Math.max(1,Math.min(6,u.level||1)):null;
  if(depth)card.style.setProperty('--pr-level',depth);
  // Zweiter Klick auf die aktive Karte schliesst sie wieder (Declutter).
  const title=button((i+1)+'. '+prLabel(u.role||u.proposed||u.kind)+(u.proposed&&!u.role?' (Vorschlag)':''),
    ()=>prActive===u.id?prDeactivate():activate(u.id));
  title.className='pr-title';title.setAttribute('aria-controls','pr-candidates-'+u.id);title.setAttribute('aria-expanded','false');
  // Der Zustand kommt vom Server (pending/proposed/confirmed/approved/partial/deferred/conflict/revoked);
  // die Karte behauptet keinen eigenen Zustand. "mapped" gibt es nicht mehr: eine gespeicherte
  // Region ist `proposed`, nicht "offen".
  const REVIEW_TEXT={pending:'Ungeprüft',proposed:'proposed · Vorschlag, NICHT freigegeben',
    confirmed:'confirmed · bestätigt, NICHT freigegeben',approved:'Geprüft',
    partial:'partial · teilweise freigegeben',deferred:'deferred · zurückgestellt',
    revoked:'revoked · widerrufen',conflict:'conflict · Konflikt'};
  const state=el('span',REVIEW_TEXT[u.state]||u.state,'pr-state');
  state.dataset.review=u.state;state.title=REVIEW_TEXT[u.state]?REVIEW_TEXT[u.state]+' (Serverzustand '+u.state+')':'Serverzustand '+u.state;
  // Schicht 1 (Kopf, eine Zeile): Nummer + Rolle links; Status-Pill und Triage-Badges rechts.
  // Grund-Badges nur für Einheiten, die die Triage zur Prüfung stellt.
  const head=el('div',undefined,'pr-card-head'),meta=el('div',undefined,'pr-head-meta');
  const proof=prProof(u),proofPill=el('span',proof.label,'pr-proof');proofPill.dataset.proof=proof.level;
  proofPill.title=proof.level==='attested'?'Region durch signierten Vorschau-Beleg gedeckt'
   :proof.level==='unproven'?'Region vorhanden, aber nicht belegt – Freigabe braucht eine Prüfung'
   :'Noch keine Region: Kandidat prüfen oder Region am Original zeichnen';
  card.dataset.proof=proof.level;
  meta.append(proofPill,state);if(u.triage_decision==='review_required')meta.append(prTriageBadges(u));
  head.append(title,meta);main.append(head);
  // Schicht 2 (Inhalt): gerenderter Text bzw. MathJax, ohne Metadaten dazwischen.
  const body=el('div',undefined,'pr-content');body.onclick=()=>activate(u.id);
  const heading=u.kind==='heading'?el('h'+Math.min(6,(depth||1)+2),'','pr-heading'):body;
  heading.append(renderForEditor(u.kind==='heading'?{...u,text:u.text.replace(/^#{1,6}\s+/,'')}:u)||el('pre',u.text));
  if(heading!==body)body.append(heading);main.append(body);
  // Der Originalausschnitt gehoert zur Karte, nicht in den Drawer.
  const evidence=el('div',undefined,'pr-evidence'),crop=el('canvas',undefined,'pr-crop');crop.hidden=true;evidence.append(crop);main.append(evidence);
  // Schicht 3 (Aktionsleiste): hoechstens drei Primaeraktionen; Rest im Menue.
  // Zwei Knoepfe oeffnen ihre Karte in der Einheit: Kandidaten und Gliederung.
  // Sie stehen unter der Aktionsleiste, damit die Aktionen an ihrem Platz bleiben.
  const pane=prCandidatePanel(u);
  const row=el('div',undefined,'pr-actions pr-card-actions');
  // „Region speichern“ erscheint nur, solange ein eigener Entwurf im Original gezeichnet ist (paintRegion).
  const map=el('button','Region speichern','pr-map');map.type='button';map.hidden=true;map.onclick=()=>{
   if(prBusy)return;
   activate(u.id);
   if(!prReady||!prBox(u)){unitNote(u.id,'Zuerst eine Originalregion im gebundenen Bild markieren.',true);return;}
   if(!u.source.bbox&&!prBoxes.has(u.id)){unitNote(u.id,'Vorschlag oder Importanker sind nur Orientierung. Zuerst eine eigene Region im Original aufziehen.',true);return;}
   if(!actorFrom('pr-actor','pr-actor-error')){unitNote(u.id,'Region nicht gespeichert: Name / Kennung oben ergänzen.',true);return;}
   if(prCandidate(u))return;
   void prSaveRegion(u,prBox(u),'Originalregion im Seitenreview bearbeitet.');
  };
  // Bestaetigen: Zustandsmaschine proposed -> confirmed (keine Freigabe).
  const confirmUnit=el('button','Bestätigen','pr-confirm-unit');confirmUnit.type='button';
  confirmUnit.title='Region bestätigen (Zustand confirmed, keine Freigabe)';
  confirmUnit.onclick=()=>{if(prBusy)return;activate(u.id);return changeUnit(u,'confirm',{});};
  confirmUnit.hidden=u.state!=='proposed';
  // Primaer: Region pruefen und freigeben (der frueher gewohnte Weg). Speichern ohne Freigabe
  // bleibt als Nebenweg im Menue - es belegt nichts und braucht einen zweiten Schritt.
  const freeze=el('button','Freigeben','pr-freeze');freeze.type='button';
  freeze.hidden=false;freeze.disabled=true;freeze.dataset.ready='false';
  freeze.title='Zuerst eine Region speichern und den Knoten bestätigen.';
  // Bevorzugt den angezeigten Kandidaten (Block-IDs), sonst die gezeichnete/gebuchte Box.
  freeze.onclick=()=>{if(prBusy||freeze.disabled)return;
   const current=pr.units.find(x=>x.id===u.id);
   if(!current||current.state!=='confirmed'||!prRegionOnly(current))return;
   activate(current.id);
   const shown=prCandidate(current)||prPrefetch.get(current.id);
   return prReviewRegion(current,shown?{ids:shown.ids}:{box:prBox(current)});};
  // Altbestand ohne Beleg: Region ueber das Menue („Vorschlag zurücknehmen (offen)“)
  // zuruecknehmen und neu pruefen; Freigeben bleibt bis confirmed ausgegraut.
  const edit=button('Bearbeiten',()=>editorPanel(card,u,'correct'));edit.title='Einheit bearbeiten (e)';
  const more=el('details',undefined,'pr-more'),toggle=el('summary','⋯'),menu=el('div',undefined,'pr-more-menu');
  toggle.setAttribute('aria-label','Weitere Aktionen');toggle.title='Weitere Aktionen';
  toggle.setAttribute('aria-expanded','false');
  more.append(toggle);
  // Aufgeklappt verteilt die Karte die Optionen in Gruppen ueber ihre ganze Breite;
  // ein zweiter Klick auf ⋯ zeigt wieder die normale Karte. Die Sichtbarkeit haengt an
  // details[open] (CSS), damit Klick, Tastatur und Escape denselben Zustand teilen.
  more.addEventListener('toggle',()=>{
   toggle.setAttribute('aria-expanded',String(more.open));
   if(more.open)prCloseMenus(more);
  });
  // Das Menue ist nach Zweck gruppiert (Freigabe / Bearbeiten / Einheit); jede Gruppe
  // steht als eigene Spalte in der aufgeklappten Karte.
  let group=menu;
  const section=label=>{
   group=el('section',undefined,'pr-menu-group');
   group.append(el('p',label,'pr-menu-head'));
   menu.append(group);return group;
  };
  const remove=button('Entfernen',()=>{if(confirm('Einheit aus der Projektion entfernen? Historische Daten bleiben erhalten.'))return changeUnit(u,'remove_unit',{})});remove.className='pr-danger';
  section('Freigabe');
  if(['confirmed','approved','partial'].includes(u.state))group.append(button('Freigabe zurücknehmen',()=>{
   const reason=window.prompt('Widerruf begründen (Pflicht):','');
   if(!reason||!reason.trim()){unitNote(u.id,'Widerruf nicht gesendet: Begründung fehlt (der Server verlangt sie).',true);return;}
   return changeUnit(u,'revoke',{reason:reason.trim()});
  }));
  // Zustandsmaschine: ein gespeicherter Regionsvorschlag (`proposed`) wird bestaetigt
  // (`confirmed`) und ist erst dann freigebbar. Ohne diesen Schritt bleibt er stehen.
  if(u.state==='proposed')group.append(button('Bestätigen (keine Freigabe)',()=>changeUnit(u,'confirm',{})));
  // Zurueck auf "offen": hebt einen Vorschlag auf, damit die Region neu geprueft werden kann.
  // `unmap` verlangt serverseitig eine Begruendung (TRANSITIONS.unmap.reason).
  if(['proposed','confirmed'].includes(u.state))group.append(button('Vorschlag zurücknehmen (offen)',
   ()=>changeUnit(u,'unmap',{reason:'Vorschlag zurückgenommen; Region wird erneut geprüft.'})));
  // Ohne Region freigeben: der einzige ehrliche Schritt fuer Einheiten, deren Quelle fehlt
  // (Huelle/Teilbox ist kein Beleg). Das Journal nennt Grund und Quittung selbst.
  if(u.state==='pending'&&u.source?.status==='missing')
   group.append(button('Ohne Region freigeben (Quelle fehlt, quittiert)',()=>changeUnit(u,'approve',{ack_missing_source:true})));
  group.append(map);
  section('Bearbeiten');
  group.append(pane.manualButton,edit);
  if(prClassifiable.has(u.kind))group.append(button('Gemeinsam korrigieren',()=>jointEditor(u)));
  group.append(button('Danach ergänzen',()=>editorPanel(card,u,'add_unit')),pane.deriveButton);
  for(const part of u.editable_formulas||[])group.append(button('Formel '+part.id+' korrigieren',()=>editorPanel(card,u,'correct_member',part)));
  if(u.kind==='table')group.append(button('Tabellenzeile einfügen',()=>editorPanel(card,u,'insert_table_row')));
  section('Einheit');
  group.append(remove);
  // Reihenfolge nach Nutzung: Freigabe-Weg zuerst (276/315 Einheiten haben einen Kandidaten),
  // dann eigene Region, dann Textkorrektur; der Rest bleibt im Menue.
  // Leiste nach tatsaechlichem Bedarf: speichern -> bestaetigen -> freigeben.
  // Zeichnen und Textkorrektur liegen im Menue (seltener, aber jederzeit erreichbar).
  row.append(map,confirmUnit,freeze,more);
  // Leere Gruppen (nur Kopfzeile) nehmen im Spaltenraster keinen Platz ein.
  for(const g of [...menu.querySelectorAll('.pr-menu-group')])if(!g.querySelector('button'))g.remove();
  main.append(row,menu,prPanelRow(u,pane,prClassifiable.has(u.kind)));
  // Metadaten bleiben lesbar, aber unterhalb von Inhalt und Aktionen.
  const notes=el('div',undefined,'pr-notes');
  if(u.section)notes.append(el('p','Abschnitt: '+u.section,'small'));
  if(u.toc_target)notes.append(el('p','Gedruckte Zielseite: '+u.toc_target,'small'));
  // Hierarchie nur als Text, nicht als Farbe: Aufgabe/Teilaufgabe/Listeneintrag bleiben so erkennbar.
  if(u.parent){card.dataset.parent=u.parent;notes.append(el('p','↳ unter '+prParentLabel(u.parent),'pr-parent small'))}
  // Der offene Befund der Quellensuche muss in der Karte sichtbar sein, nicht nur im Dialog.
  if(u.source_candidates_open)notes.append(el('p','Offener Befund der Quellensuche: '+u.source_candidates_open+' · Es wird kein Regionsvorschlag angeboten; eine Region entsteht nur durch eigene Zeichnung am Original.','pr-open warn small'));
  // A parent proposal is not hierarchy: show it separated and never prefill the parent select with it.
  if(u.proposed_parent)notes.append(el('p','Elternvorschlag (unbestätigt): '+prParentLabel(u.proposed_parent)+' · '+(u.parent_context?.basis==='bracketed_subtask'?'Teilaufgabe aus Klammer erkannt':u.parent_context?.basis||'nur Vorschlag')+' · keine Hierarchieänderung.','pr-proposed-parent small'));
  // Zustandsabhaengiger Hinweis statt pauschalem "gesperrt": der Serverzustand bestimmt,
  // welcher Schritt als Naechstes traegt.
  if(u.conflict||!u.renderable)notes.append(el('p','Freigabe gesperrt. Inhalt und Gruppe prüfen.','warn'));
  else if(u.state==='proposed'){
   const belegt=(u.source||{}).region_attested===true;
   notes.append(el('p',belegt
    ?'Vorschlag mit belegter Region – noch keine Freigabe. Nächster Schritt: bestätigen, dann freigeben.'
    :'Vorschlag ohne Beleg (Altbestand) – eine Freigabe braucht eine geprüfte Region. '
     +'Nächster Schritt: Vorschlag zurücknehmen (⋯) und Region erneut prüfen.','warn'));
  }else if(u.state==='pending'&&!u.actionable)notes.append(el('p','Freigabe gesperrt. Inhalt und Gruppe prüfen.','warn'));
  else if(u.state==='pending'&&!prRegionOnly(u))notes.append(el('p','Noch keine Region: Kandidat prüfen oder Region am Original zeichnen.','small'));
  main.append(notes);
  const feedback=el('p','','pr-feedback small');feedback.setAttribute('role','status');
  main.append(feedback);
  const confirmView=prConfirmView(),successView=prSuccessView();
  card.append(main,confirmView,successView);
  prWireConfirm(card,u.id);
  return card;
}
function prSyncUnits(changed=new Set()){
 const host=$('pr-units'),ids=new Set(pr.units.map(u=>u.id));
 for(const [id,node] of [...prCards])if(!ids.has(id)){node.remove();prCards.delete(id);prBoxes.delete(id);prAttested.delete(id);prPrefetch.delete(id);if(prActive===id){prActive=null;prCandidates=null}}
 let prev=null;
 for(let i=0;i<pr.units.length;i++){
  const u=pr.units[i];let node=prCards.get(u.id);
  if(!node||changed.has(u.id)){
   const fresh=prBuildCard(u,i);
   if(node)node.replaceWith(fresh);else if(prev)prev.after(fresh);else host.prepend(fresh);
   prCards.set(u.id,fresh);node=fresh;
  }else if((prev?prev.nextSibling:host.firstChild)!==node)host.insertBefore(node,prev?prev.nextSibling:host.firstChild);
  prev=node;
 }
 if(prActive&&changed.has(prActive))prCandidates=null;
 prProgress();prApplyTriage();
 if(prActive&&prCards.has(prActive))activate(prActive);else paintRegion();
}
// Schreib-Patch anwenden: neue Revision + frische Belege fuer alle Karten + frische Units
// der beruehrten Gruppen. Kein GET /api/page-review, kein Bild-Decode, keine Kartenschlacht.
function applyPagePatch(result){
 const patch=result&&result.patch;
 if(!patch||typeof patch!=='object'||typeof patch.revision!=='number')return false;
 pr.revision=patch.revision;
 const byId=new Map(pr.units.map(u=>[u.id,u]));
 for(const e of patch.envelope||[]){
  const u=byId.get(e.id);if(!u)continue;
  if(typeof e.revision==='number')u.revision=e.revision;
  if(typeof e.snapshot==='string')u.snapshot=e.snapshot;
  if(e.receipt)u.receipt=e.receipt;
 }
 const changed=new Set();
 if(Array.isArray(patch.units)){
  if(patch.full_units===true){
   const next=[],freshIds=new Set();
   for(const fresh of patch.units){
    freshIds.add(fresh.id);const old=byId.get(fresh.id);
    if(old){Object.assign(old,fresh);next.push(old)}else next.push(fresh);
    changed.add(fresh.id);
   }
   for(const u of pr.units)if(!freshIds.has(u.id)){changed.add(u.id);prBoxes.delete(u.id);prAttested.delete(u.id)}
   pr.units=next;
  }else{
   for(const fresh of patch.units){
    const old=byId.get(fresh.id);
    if(old)Object.assign(old,fresh);else pr.units.push(fresh);
    changed.add(fresh.id);
   }
  }
 }
 // Eine gespeicherte Region verdraengt den Vorab-Kandidaten: der alte Prefetch-Eintrag
 // wuerde sonst beim naechsten "Freigeben" wieder auf unbetaetigte Kandidaten-IDs zeigen.
 for(const u of pr.units)if(u.source?.bbox)prPrefetch.delete(u.id);
 prSyncUnits(changed);
 void prPrefetchCandidates();
 return true;
}
function buildPage(){
 prProgress();
 const host=$('pr-units');prCards.clear();
 host.replaceChildren(...pr.units.map((u,i)=>{const card=prBuildCard(u,i);prCards.set(u.id,card);return card}));
 prApplyTriage();
 if(prActive)activate(prActive);else paintRegion();
}
function prEditStatus(pane,text,error=false){const p=pane?.querySelector('.pr-edit-status');if(!p)return;p.textContent=text||'';p.classList.toggle('error',!!text&&error)}
function editorPanel(card,u,operation,part=null){
 if(prBusy)return;if(prEdit&&!confirm('Ungespeicherte Bearbeitung verwerfen?'))return;
 document.querySelector('.pr-edit')?.remove();activate(u.id);prEdit=operation;
 const pane=el('fieldset',undefined,'pr-edit'),input=el('textarea');input.setAttribute('aria-label','Inhalt der Einheit');input.value=part?part.text:operation==='correct'?u.text:'';
 if(part){pane.append(el('legend','Formel '+part.id+' in '+u.id));input.setAttribute('aria-label','Formel '+part.id);pane.append(el('p','Nur diese Formel wird im Kontext der Einheit ersetzt. Keine Freigabe.','small'))}
 const role=el('select'),level=el('input'),target=el('input'),pos=el('input'),parent=el('select');let save=null,status=null;
 if(operation==='insert_table_row'){pos.type='number';pos.min=0;pos.value=0;input.placeholder='Eine Zelle pro Zeile';const l=el('label','Einfügeposition (0 = vor der ersten Zeile) ');l.append(pos);pane.append(l)}
 pane.append(input,save||button('Speichern (keine Freigabe)',()=>part?changeUnit(u,'correct_units',{member_id:part.id,text:input.value},pane):changeUnit(u,operation,operation==='insert_table_row'?{position:Number(pos.value),cells:input.value.split('\n')}:{text:input.value})),button('Abbrechen',()=>{prEdit=null;pane.remove()}));
 if(status)pane.append(status);
 (card.querySelector?.('.pr-card-main')||card).append(pane);input.focus();
}
function fields(u){return {group_id:u.id,revision:pr.revision,snapshot:u.snapshot,receipt:u.receipt,displayed:u.members}}
async function changeUnit(u,action,extra,pane=null,tail=''){
 if(prBusy)return;
 if(prStale){unitNote(u.id,'Nicht gespeichert: Seite zuerst neu laden.',true);prEditStatus(pane,'Nicht gespeichert: Seite zuerst neu laden.',true);return;}
 const actor=actorFrom('pr-actor','pr-actor-error');if(!actor){unitNote(u.id,'Nicht gespeichert: Name / Kennung oben ergänzen.',true);prEditStatus(pane,'Nicht gespeichert: Name / Kennung oben ergänzen.',true);return;}
 const timing=action==='correct_units'?{}:prSample();prBusy=true;prTick();let committed=false;const context=pr;
 if(action==='map')unitNote(u.id,'Region wird gespeichert …');
 paintRegion();
 try{
  const data=action==='correct_units'?{action,actor,human_confirmed:true,items:[{...fields(u),...extra}]}
                                    :{...fields(u),action,actor,human_confirmed:true,...extra};
  const result=await api('/api/page-edit',{run:context.run,page:context.page,...timing,data});
  committed=true;prEdit=null;
  const applied=pr===context&&applyPagePatch(result);
  if(!applied) await openPageReview(context.entry,context.page,u.id,{afterWrite:true});
  else {prClock=null;prStart();}
  const message=(action==='map'?'Region gespeichert – keine Freigabe (Zustand proposed, Vorschlag).'
    :action==='confirm'?'Bestätigt – Zustand confirmed (keine Freigabe).'
    :action==='approve'?'Freigegeben ohne Region (Quelle fehlt, ausdrücklich quittiert).'
    :action==='correct'||action==='correct_units'?'Gespeichert – Zustand confirmed (bestätigt, NICHT freigegeben).'
    :'Gespeichert. Betroffene Einheit ist nicht mehr freigegeben.')+prTimingMessage(result)+tail;
  note('pr-status',message);unitNote(u.id,message);
 }catch(e){
  const message=(committed?'Gespeichert; Anzeige neu laden: ':e.status?'Nicht gespeichert: ':'Speicherstatus unklar. Vor erneutem Speichern die Seite neu laden: ')+e.message;
  // Eine Meldung, eine Stelle: die Karte traegt den Befund, #pr-status nur ohne Karte.
  if(!unitNote(u.id,message,true))note('pr-status',message,true);
  // Der Dialog bleibt offen und zeigt den Backend-Befund (z. B. 422 Zyklische Rollenzuordnung) selbst an.
  prEditStatus(pane,message,true);
 }finally{prBusy=false;prTick();paintRegion()}

}
function prPoint(e){const r=$('pr-svg').getBoundingClientRect(),[w,h]=pr.size_px;return [Math.max(0,Math.min(w,Math.round((e.clientX-r.left)*w/r.width))),Math.max(0,Math.min(h,Math.round((e.clientY-r.top)*h/r.height)))]}
function prRect(a,b){return [Math.min(a[0],b[0]),Math.min(a[1],b[1]),Math.max(a[0],b[0]),Math.max(a[1],b[1])]}
let prJoint=null;
function prJointPreview(){
 if(!prJoint)return;
 const changed=prJoint.items.filter(i=>i.text!==i.orig),empty=changed.filter(i=>!i.text.trim()),actor=$('pr-joint-actor').value.trim();
 const address=i=>i.id+(i.member?'/'+i.member:'');
 $('pr-joint-preview').textContent='Ergebnis: '+prJoint.items.length+' Einheit(en) beteiligt · '+changed.length+' Änderung(en) · 0 Löschungen. '+(empty.length?'Leere Texte sind nicht zulässig. ':changed.length?'Reihenfolge: '+changed.map(address).join(' → ')+'. ':'Keine Änderung. ')+'Adressen: '+prJoint.items.map(address).join(', ')+'. Regionen bleiben je Einheit erhalten; Freigaben der geänderten Einheiten werden zurückgesetzt. Fragmentzusammenführung bleibt offen: Einheiten und IDs bleiben getrennt.';
 $('pr-joint-save').disabled=prBusy||!actor||!changed.length||empty.length>0;
}
function prMemberText(u,member){
 if(!member)return u.text;
 const index=(u.members||[]).indexOf(member);
 return index>=0&&Array.isArray(u.member_texts)&&u.member_texts[index]!=null?u.member_texts[index]:u.text;
}
function prJointRender(){
 if(!prJoint)return;
 const box=$('pr-joint-units');box.replaceChildren();
 for(const item of prJoint.items){
  const u=pr.units.find(x=>x.id===item.id);if(!u)continue;
  const fs=el('fieldset');fs.style.margin='.6rem 0';
  fs.append(el('legend',u.id+' · '+prLabel(u.role||u.proposed||u.kind)+' · technischer Typ '+u.kind+' · Mitglieder: '+item.claim.displayed.join(', ')+' · Region '+(u.source.bbox?u.source.bbox.join(', '):'keine (bleibt ohne Region)')));
  // One transaction may address one named part per item; the address stays visible.
  const members=(u.members||[]).filter(member=>member!==u.id);
  if(members.length){
   const select=el('select',undefined,'pr-joint-member');
   select.setAttribute('aria-label','Adressierter Teil von '+u.id);
   const whole=el('option','Ganze Einheit '+u.id);whole.value='';select.append(whole);
   for(const member of members){
    const index=u.members.indexOf(member),text=(u.member_texts||[])[index]??'';
    const option=el('option','Teil '+member+(text?' · '+prExcerpt(text):''));option.value=member;select.append(option);
   }
   select.value=item.member||'';
   select.onchange=()=>{item.member=select.value||null;const text=prMemberText(u,item.member);item.text=item.orig=text;prJointRender()};
   fs.append(select);
  }
  const ta=el('textarea');ta.value=item.text;ta.rows=4;ta.style.width='100%';ta.style.font='inherit';ta.style.background='var(--q-control)';ta.style.color='var(--q-fg)';
  ta.oninput=()=>{item.text=ta.value;prJointPreview()};fs.append(ta);
  if(item.id!==prJoint.initiator)fs.append(button('Aus gemeinsamer Korrektur entfernen',()=>{prJoint.items=prJoint.items.filter(x=>x.id!==item.id);prJointRender()}));
  box.append(fs);
 }
 const sel=$('pr-joint-other'),chosen=new Set(prJoint.items.map(i=>i.id));
 sel.replaceChildren(...pr.units.filter(x=>!chosen.has(x.id)&&prClassifiable.has(x.kind)).map(x=>{const o=el('option',x.id+' · '+prLabel(x.role||x.proposed||x.kind)+' · '+x.kind+' · Region '+(x.source.bbox?'ja':'nein'));o.value=x.id;return o}));
 $('pr-joint-add').disabled=!sel.options.length||prJoint.items.length>=6;
 prJointPreview();
}
function jointEditor(u){
 if(!prReady||prBusy||prStale)return note('pr-status','Gemeinsame Korrektur derzeit nicht möglich.',true);
 const others=pr.units.filter(x=>x.id!==u.id&&prClassifiable.has(x.kind));
 if(!others.length)return note('pr-status','Keine weitere korrigierbare Einheit auf dieser Seite.',true);
 prJoint={items:[{id:u.id,text:u.text,orig:u.text,claim:fields(u)}],initiator:u.id,context:pr};
 const at=pr.units.findIndex(x=>x.id===u.id),near=pr.units.slice(at+1).find(x=>prClassifiable.has(x.kind)&&x.id!==u.id)||pr.units.slice(0,at).reverse().find(x=>prClassifiable.has(x.kind));
 $('pr-joint-actor').value=$('pr-actor').value.trim();
 $('pr-joint-status').textContent='';
 $('pr-joint-dialog').showModal();prJointRender();
 if(near){const sel=$('pr-joint-other');sel.value=near.id}
}
function prJointAdd(){
 if(!prJoint)return;const u=pr.units.find(x=>x.id===$('pr-joint-other').value);
 if(!u||prJoint.items.some(i=>i.id===u.id))return;
 if(prJoint.context!==pr)return;
 prJoint.items.push({id:u.id,text:u.text,orig:u.text,claim:fields(u)});prJointRender();
}
async function prJointSave(){
 if(!prJoint||prBusy)return;
 const status=$('pr-joint-status'),actor=$('pr-joint-actor').value.trim(),changed=prJoint.items.filter(i=>i.text!==i.orig);
 if(prJoint.context!==pr||!prReady||prStale){status.textContent='Nicht gespeichert: Seite neu laden und erneut prüfen.';return}
 if(!actor){status.textContent='Name / Kennung fehlt.';return}
 if(!changed.length){status.textContent='Keine Änderung.';return}
 if(changed.some(i=>!i.text.trim())){status.textContent='Leere Texte sind nicht zulässig.';return}
 if(!confirm(changed.length+' Korrektur(en) in einer Transaktion speichern?\n\n'+changed.map(i=>i.id+(i.member?' → '+i.member:'')).join(', ')+'\n\nKeine Einheit wird gelöscht. Keine Freigabe.'))return;
 const {initiator,context}=prJoint;
 prBusy=true;prTick();$('pr-joint-save').disabled=true;$('pr-joint-cancel').disabled=true;let committed=false;
 try{
  const result=await api('/api/page-edit',{run:context.run,page:context.page,data:{action:'correct_units',actor,human_confirmed:true,
   items:changed.map(item=>({...item.claim,...(item.member?{member_id:item.member}:{}),text:item.text}))}});
  committed=true;$('pr-joint-dialog').close();prJoint=null;
  const applied=pr===context&&applyPagePatch(result);
  if(!applied) await openPageReview(context.entry,context.page,initiator,{afterWrite:true});
  else {prClock=null;prStart();}
  note('pr-status',changed.length+' Einheit(en) atomar korrigiert · keine Freigabe erteilt.');
 }catch(e){
  const message=(committed?'Gespeichert; Anzeige neu laden: ':e.status?'Nicht gespeichert: ':'Speicherstatus unklar. Vor erneutem Speichern neu laden: ')+e.message;
  if(prJoint)status.textContent=message;else note('pr-status',message,true);
 }finally{prBusy=false;prTick();$('pr-joint-cancel').disabled=false;if(prJoint)prJointPreview()}
}
$('pr-joint-add').onclick=prJointAdd;$('pr-joint-cancel').onclick=()=>{$('pr-joint-dialog').close();prJoint=null};
$('pr-joint-dialog').oncancel=e=>{if(prBusy)e.preventDefault()};
$('pr-joint-actor').oninput=prJointPreview;$('pr-joint-save').onclick=prJointSave;
$('pr-svg').onpointerdown=e=>{if(!prReady||!prActive||prBusy||e.button!==0)return;prDrag=prPoint(e);$('pr-svg').setPointerCapture(e.pointerId)};
$('pr-svg').onpointermove=e=>{if(prDrag)paintRegion(prRect(prDrag,prPoint(e)))};
$('pr-svg').onpointercancel=()=>{prDrag=null;paintRegion()};
$('pr-svg').onpointerup=e=>{if(!prDrag)return;const box=prRect(prDrag,prPoint(e));prDrag=null;if(box[2]-box[0]>=3&&box[3]-box[1]>=3){prBoxes.set(prActive,box);$('pr-drawhint').hidden=true;if(prCandidates?.unit.id===prActive)prShowCandidate(prCandidates,null)}paintRegion()};
function prGo(p){
 if(p&&!prBusy&&!prConfirmUnit&&!entryLoading){
  const entry=prBookEntry(p)||pr.entry;
  const go=entry!==pr.entry&&typeof openEntry==='function'
   ?openEntry(entry,Number(p.slice(1)),'page',undefined,{keepBook:true})
   :openPageReview(entry,p);
  go.catch(e=>note('pr-status','Seitenreview nicht verfügbar. Freigabe gesperrt. '+e.message,true));
 } else if(pr)$('pr-page').value=prTarget||pr.page;
}
$('pr-page').onchange=()=>prGo($('pr-page').value);$('pr-prev').onclick=()=>prGo(pr.pages[pr.pages.indexOf(pr.page)-1]);$('pr-next').onclick=()=>prGo(pr.pages[pr.pages.indexOf(pr.page)+1]);
$('pr-unchecked').onclick=()=>{const start=pr.units.findIndex(u=>u.id===prActive),next=[...pr.units.slice(start+1),...pr.units.slice(0,start+1)].find(u=>u.state!=='approved');if(next){activate(next.id);[...$('pr-units').children].find(c=>c.dataset.id===next.id)?.scrollIntoView({block:'center'})}else note('pr-status','Keine ungeprüfte Inhaltseinheit auf dieser Seite.')};
$('pr-add').onclick=()=>{const row=el('div');$('pr-units').append(row);editorPanel(row,pr.root_review,'add_unit');row.scrollIntoView({block:'center'})};
$('pr-legacy').onclick=async()=>{
 if(diagnosticsReadOnly()||prBusy||prEdit||entryLoading||!pr||prTarget!==pr.page)return;
 prClock=null;prCandidates=null;
 // Die Einzelansicht ist nur noch lesende Diagnose; der Seitenreview bleibt der Arbeitsweg.
 openDiagnostics();
 $('page').value=pr.page;fillNodes(prActive||'');
 $('comparison-panel').scrollIntoView({block:'start'});await selectionChanged();
};
// In-Place-Bestaetigung in der jeweiligen Karte (Vorlage:
// open-webui/ideas/ui_card_zu_best_tigungsdialog.html): Karte -> Bestaetigung -> Erfolg.
const PR_SVG_NS='http://www.w3.org/2000/svg';
function prSvg(viewBox,parts){
 const svg=document.createElementNS(PR_SVG_NS,'svg');svg.setAttribute('viewBox',viewBox);svg.setAttribute('aria-hidden','true');
 for(const [tag,attrs] of parts){const node=document.createElementNS(PR_SVG_NS,tag);for(const [k,v] of Object.entries(attrs))node.setAttribute(k,v);svg.append(node)}
 return svg;
}
function prAfterFrame(ms){
 return new Promise(resolve=>{
  if(document.hidden){resolve();return}
  const end=performance.now()+ms,done=()=>{document.removeEventListener('visibilitychange',onHide);resolve()},onHide=()=>{if(document.hidden)done()};
  document.addEventListener('visibilitychange',onHide);
  const tick=()=>{if(performance.now()>=end)done();else requestAnimationFrame(tick)};
  requestAnimationFrame(tick);
 });
}
function prSetPanel(el,state){if(!el)return;el.classList.remove('panel-active','panel-exit-up','panel-enter-down');el.classList.add(state);el.inert=state!=='panel-active';}
function prCardPanels(card){return {main:card.querySelector('.pr-card-main'),confirm:card.querySelector('.pr-confirm-view'),success:card.querySelector('.pr-success-view')};}
function prShowConfirm(card){
 const p=prCardPanels(card);if(!p.main||!p.confirm)return;
 prSetPanel(p.main,'panel-exit-up');prSetPanel(p.confirm,'panel-active');prSetPanel(p.success,'panel-enter-down');
}
function prShowConfirmSuccess(card){
 const p=prCardPanels(card);if(!p.main||!p.confirm||!p.success)return;
 prSetPanel(p.main,'panel-exit-up');prSetPanel(p.confirm,'panel-exit-up');prSetPanel(p.success,'panel-active');
}
function prCloseConfirm(card=null,focus=false){
 const id=card?.dataset.id||prConfirmUnit;if(!id)return;
 const target=card||prCards.get(id),p=target&&prCardPanels(target);
 if(p){prSetPanel(p.main,'panel-active');prSetPanel(p.confirm,'panel-enter-down');prSetPanel(p.success,'panel-enter-down');}
 if(target){target.classList.remove('pr-height-locked');target.style.removeProperty('--pr-lock-h');}
 if(prConfirmUnit===id)prConfirmUnit=null;
 if(focus){const btn=target?.querySelector('.pr-freeze');if(btn&&!btn.hidden&&!btn.disabled)btn.focus({preventScroll:true});}
}
function prConfirmView(){
 const view=el('section',undefined,'pr-confirm-view panel-enter-down');
 view.setAttribute('role','alertdialog');view.setAttribute('aria-modal','false');view.setAttribute('aria-label','Persönliche Freigabe');view.inert=true;
 const head=el('div',undefined,'pr-confirm-head'),icon=el('div',undefined,'pr-confirm-icon');icon.setAttribute('aria-hidden','true');
 icon.append(prSvg('0 0 24 24',[['path',{d:'M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z','fill':'none','stroke':'currentColor','stroke-width':'2','stroke-linecap':'round','stroke-linejoin':'round'}]]));
 head.append(icon,el('h3','Diesen Knoten freigeben?','pr-confirm-title'),el('p',undefined,'pr-confirm-desc'));
 const preview=el('div',undefined,'pr-confirm-preview'),crop=el('canvas',undefined,'pr-confirm-crop'),text=el('div',undefined,'pr-confirm-text');
 preview.append(crop,text);
 const controls=el('div',undefined,'pr-confirm-controls');
 const field=el('label',undefined,'pr-confirm-field');field.append(document.createTextNode('Name / Kennung '));
 const actor=el('input',undefined,'pr-confirm-actor');actor.maxLength=128;actor.autocomplete='name';field.append(actor);
 const agree=el('label',undefined,'pr-confirm-agree'),check=el('input');check.type='checkbox';check.className='pr-confirm-check';
 agree.append(check,document.createTextNode(' Ich habe die Einheit und ihre markierte Originalregion persönlich geprüft.'));
 const status=el('p',undefined,'pr-confirm-status');status.setAttribute('role','alert');
 const actions=el('div',undefined,'pr-actions pr-confirm-actions');
 const cancel=el('button','Abbrechen','pr-confirm-cancel');cancel.type='button';
 const submit=el('button','Verbindlich freigeben','pr-confirm-submit pr-primary');submit.type='button';
 const reload=el('button','Seite neu laden','pr-confirm-reload');reload.type='button';reload.hidden=true;
 actions.append(cancel,submit,reload);
 controls.append(field,agree,status,actions);
 view.append(head,preview,controls);
 return view;
}
function prSuccessView(){
 const view=el('section',undefined,'pr-success-view panel-enter-down');
 view.setAttribute('role','status');view.setAttribute('aria-live','polite');view.inert=true;
 const icon=el('div',undefined,'pr-success-icon');icon.setAttribute('aria-hidden','true');
 icon.append(prSvg('0 0 52 52',[['circle',{class:'pr-checkmark-circle',cx:'26',cy:'26',r:'24'}],['path',{class:'pr-checkmark-check',d:'M15 27l7.5 7.5L37 18'}]]));
 view.append(icon,el('h3','Bestätigt!','pr-success-title'),el('p','Freigabe gespeichert.','pr-success-desc'));
 return view;
}
function prConfirmStatus(view,text='',error=false){const p=view.querySelector('.pr-confirm-status');if(!p)return;p.textContent=text;p.classList.toggle('error',!!text&&error)}
function prConfirmActor(view){
 const input=view.querySelector('.pr-confirm-actor'),status=view.querySelector('.pr-confirm-status'),name=input.value.trim();
 if(name&&name.length<=128){input.removeAttribute('aria-invalid');if(status&&!status.classList.contains('error'))status.textContent='';return name}
 prConfirmStatus(view,'Bitte Name / Kennung eingeben (maximal 128 Zeichen).',true);
 input.setAttribute('aria-invalid','true');input.focus();return null;
}
function prWireConfirm(card,id){
 const view=card.querySelector('.pr-confirm-view');if(!view)return;
 const check=view.querySelector('.pr-confirm-check'),actor=view.querySelector('.pr-confirm-actor');
 check.onchange=()=>{if(check.hasAttribute('aria-invalid')){check.removeAttribute('aria-invalid');prConfirmStatus(view,'')}};
 actor.oninput=()=>{if(actor.hasAttribute('aria-invalid')){actor.removeAttribute('aria-invalid');prConfirmStatus(view,'')}};
 view.querySelector('.pr-confirm-cancel').onclick=()=>{if(!prBusy)prCloseConfirm(card,true)};
 view.querySelector('.pr-confirm-reload').onclick=()=>void prReloadAfterConfirm(card);
 view.querySelector('.pr-confirm-submit').onclick=()=>void prConfirmSubmit(card);
}
// Ausschnitt im Bestaetigungsdialog dynamisch an die Kartenhoehe anpassen:
// nie groesser als der sichtbare Vorschaubereich, Buchzeilen ~20 px (Scale <= 0.7).
const PR_CROP_MAX_SCALE=0.7;
function prFitConfirmCrop(view,box){
 const canvas=view.querySelector('.pr-confirm-crop'),preview=view.querySelector('.pr-confirm-preview');
 if(!canvas||!preview||!box)return;
 const cs=getComputedStyle(preview);
 const padX=(parseFloat(cs.paddingLeft)||0)+(parseFloat(cs.paddingRight)||0);
 const padY=(parseFloat(cs.paddingTop)||0)+(parseFloat(cs.paddingBottom)||0);
 const availW=Math.max(60,preview.clientWidth-padX-12);
 const availH=Math.max(28,preview.clientHeight-padY-8);
 const w=Math.max(1,box[2]-box[0]),h=Math.max(1,box[3]-box[1]);
 const scale=Math.min(PR_CROP_MAX_SCALE,1,availW/w,availH/h);
 const cssW=Math.max(1,Math.round(w*scale)),cssH=Math.max(1,Math.round(h*scale));
 const dpr=Math.min(2,window.devicePixelRatio||1);
 canvas.width=Math.max(1,Math.round(cssW*dpr));canvas.height=Math.max(1,Math.round(cssH*dpr));
 canvas.style.width=cssW+'px';canvas.style.height=cssH+'px';canvas.style.maxWidth='100%';
 canvas.getContext('2d').drawImage($('pr-image'),box[0],box[1],w,h,0,0,canvas.width,canvas.height);
}
function prOpenConfirm(u){
 if(!prReady||prBusy||prEdit||!u)return;
 const card=prCards.get(u.id);if(!card)return;
 if(prConfirmUnit&&prConfirmUnit!==u.id)prCloseConfirm(prCards.get(prConfirmUnit));
 const view=card.querySelector('.pr-confirm-view');if(!view)return;
 prConfirmUnit=u.id;
 const lockH=Math.round(card.getBoundingClientRect().height);
 if(lockH>0){card.style.setProperty('--pr-lock-h',lockH+'px');card.classList.add('pr-height-locked')}
 const actor=view.querySelector('.pr-confirm-actor'),check=view.querySelector('.pr-confirm-check'),
       submit=view.querySelector('.pr-confirm-submit'),cancel=view.querySelector('.pr-confirm-cancel'),reload=view.querySelector('.pr-confirm-reload');
 check.checked=false;check.removeAttribute('aria-invalid');
 actor.value=$('pr-actor').value;actor.removeAttribute('aria-invalid');
 reload.hidden=true;submit.disabled=false;submit.textContent='Verbindlich freigeben';cancel.disabled=false;prConfirmStatus(view,'');
 const box=prBox(u);
 view.querySelector('.pr-confirm-desc').textContent=prLabel(u.role||u.proposed||u.kind)+' · '+u.id+' · Region '+(box?box.join(', '):'—');
 const crop=view.querySelector('.pr-confirm-crop');
 crop.hidden=!box;
 const text=view.querySelector('.pr-confirm-text');
 text.replaceChildren(renderForEditor(u)||el('pre',u.text));
 if(u.members.length>1){const detail=el('details');detail.append(el('summary','Gruppenmitglieder ('+u.members.length+')'));for(const t of u.member_texts.slice(1))detail.append(el('pre',t));text.append(detail)}
 prShowConfirm(card);
 if(box)prFitConfirmCrop(view,box);
 card.scrollIntoView({block:'nearest',behavior:matchMedia('(prefers-reduced-motion: reduce)').matches?'auto':'smooth'});
 (actor.value.trim()?check:actor).focus({preventScroll:true});
}
async function prReloadAfterConfirm(card){
 if(prBusy)return;const context=pr,id=card?.dataset.id;
 if(prConfirmUnit)prCloseConfirm(card);
 try{await openPageReview(context.entry,context.page,id);note('pr-status','Seite neu geladen. Einheiten und Regionen erneut prüfen.');}
 catch(e){note('pr-status','Seite konnte nicht neu geladen werden: '+e.message,true)}
}
async function prConfirmSubmit(card){
 if(prBusy)return;
 const id=card?.dataset.id,view=card?.querySelector('.pr-confirm-view');
 if(!view||prConfirmUnit!==id)return;
 const check=view.querySelector('.pr-confirm-check'),submit=view.querySelector('.pr-confirm-submit'),
       cancel=view.querySelector('.pr-confirm-cancel'),reload=view.querySelector('.pr-confirm-reload');
 if(!prReady||prTarget!==pr.page||$('pr-page').value!==pr.page||run!==pr.run){prConfirmStatus(view,staleReview,true);submit.disabled=true;reload.hidden=false;return}
 const actor=prConfirmActor(view);if(!actor)return;
 if(!check.checked){prConfirmStatus(view,'Bitte die persönliche Prüfung ausdrücklich bestätigen.',true);check.setAttribute('aria-invalid','true');check.focus();return}
 const selected=pr.units.filter(u=>u.id===id);
 if(!selected.length){prConfirmStatus(view,'Diese Einheit ist nicht mehr verfügbar. Bitte Seite neu laden.',true);submit.disabled=true;reload.hidden=false;return}
 const context=pr;
 $('pr-actor').value=actor;$('pr-actor').removeAttribute('aria-invalid');note('pr-actor-error','');
 const timing=prSample();prBusy=true;prTick();let committed=false;
 submit.disabled=true;cancel.disabled=true;
 try{
  // Je Einheit zuerst der signierte Vorschau-Beleg: ohne ihn ist die Freigabe gesperrt.
  // Eine bereits bestätigte Einheit mit gebuchter Region bleibt der gespeicherte Zustand.
  const units=[],unbelegt=[],bestatigen=[];
  for(const u of selected){
   if(u.state==='confirmed'&&u.source?.bbox&&u.source.region_attested===true){
    units.push({...fields(u),bbox:u.source.bbox});continue}
   if(u.state==='proposed'&&u.source?.region_attested===true){bestatigen.push(u.id);continue}
   let proof=null;
   try{proof=await prRegionClaim(u,prAttested.get(u.id)||{box:prBox(u)})}catch(e){proof=null}
   if(!proof||!proof.token){unbelegt.push(u.id);continue}
   units.push({...fields(u),bbox:proof.token.claim.bbox,claim:proof.token});
  }
  if(bestatigen.length||unbelegt.length){
   const parts=[];
   if(unbelegt.length)parts.push('kein unabhängiger Beleg für '+unbelegt.join(', ')+' (Region selbst aufziehen oder ⋯ → Ohne Region freigeben)');
   if(bestatigen.length)parts.push('zuerst bestätigen: '+bestatigen.join(', '));
   prConfirmStatus(view,'Keine Freigabe gespeichert: '+parts.join('; ')+'.',true);
   return;
  }
  prConfirmStatus(view,'Freigabe wird gespeichert …');paintRegion();
  const result=await api('/api/page-batch',{run:context.run,page:context.page,actor,confirmed:true,units,...timing});committed=true;prClock=null;
  prShowConfirmSuccess(card);
  await prAfterFrame(650);
  if(prConfirmUnit===id)prConfirmUnit=null;
  for(const u of selected)prAttested.delete(u.id);
  const lockH=card.style.getPropertyValue('--pr-lock-h');
  const applied=pr===context&&applyPagePatch(result);
  if(!applied)await openPageReview(context.entry,context.page,selected[0].id,{afterWrite:true});
  else{
   if(lockH){const fresh=prCards.get(id);if(fresh){fresh.style.setProperty('--pr-lock-h',lockH);fresh.classList.add('pr-height-locked')}}
   prClock=null;prStart()}
  const message='Persönliche Freigabe gespeichert.'+prTimingMessage(result);
  note('pr-status',message);for(const u of selected)unitNote(u.id,message);
  loadLibrary().catch(()=>{});
 }catch(e){
  if(committed){note('pr-status','Freigabe gespeichert; Anzeige neu laden: '+e.message,true);unitNote(selected[0].id,'Freigabe gespeichert; Anzeige neu laden.',true);}
  else{
   prConfirmStatus(view,(e.status?'Keine Freigabe gespeichert: ':'Speicherstatus unklar. Vor einem neuen Versuch Seite neu laden: ')+e.message,true);
   reload.hidden=false;
  }
 }finally{
  prBusy=false;prTick();
  if(view.isConnected){cancel.disabled=false;submit.disabled=!reload.hidden}
  paintRegion();
 }
}
document.addEventListener('keydown',e=>{
 if(e.key!=='Escape'||!prConfirmUnit||prBusy)return;
 const card=prCards.get(prConfirmUnit);if(!card)return;
 e.preventDefault();prCloseConfirm(card,true);
});

// Tastatur im Seitenreview (Redesign): j/k Einheit wechseln, e bearbeiten, m Region markieren, n naechste Queue-Seite.
// Aktiv nur bei sichtbarem Seitenreview, ohne Texteingabe, Dialog, offenen Editor oder Modifikator.
function prKeysActive(e){
 if(e.defaultPrevented||e.ctrlKey||e.metaKey||e.altKey||prConfirmUnit)return false;
 if($('tabpanel-review').hidden||$('page-review').hidden||!pr||prEdit)return false;
 return !shortcutsBlocked();
}
function prVisibleCards(){return [...$('pr-units').querySelectorAll(':scope > .pr-card')].filter(c=>!c.hidden)}
function prStep(delta){
 const cards=prVisibleCards();if(!cards.length)return;
 const at=cards.findIndex(c=>c.dataset.id===prActive);
 const card=cards[at<0?(delta>0?0:cards.length-1):Math.max(0,Math.min(cards.length-1,at+delta))];
 activate(card.dataset.id);
 card.scrollIntoView({block:'center',behavior:matchMedia('(prefers-reduced-motion: reduce)').matches?'auto':'smooth'});
}
document.addEventListener('keydown',e=>{
 if(!prKeysActive(e))return;
 const key=e.key.length===1?e.key.toLowerCase():'';
 if(!'jkemn'.includes(key)||!key)return;
 const u=pr.units.find(x=>x.id===prActive),card=u&&prVisibleCards().find(c=>c.dataset.id===u.id);
 if(key==='j'||key==='k'){e.preventDefault();prStep(key==='j'?1:-1);return}
 if(key==='n'){e.preventDefault();$('pr-triage-next').click();return}
 if(!u||!card){e.preventDefault();note('pr-status','Zuerst eine Einheit wählen (j / k).');return}
 e.preventDefault();
 if(key==='e')editorPanel(card,u,'correct');else prMarkRegion(u);
});
// Menues (⋯) schliessen bei Klick daneben, nach einer Menueaktion, bei Escape und beim Verlassen per Tab.
function prCloseMenus(except=null){for(const d of document.querySelectorAll('details.pr-menu[open],details.pr-more[open]'))if(d!==except)d.open=false}
document.addEventListener('click',e=>{
 const cardMenu=e.target.closest?.('.pr-more-menu');
 if(cardMenu){if(e.target.closest('button'))prCloseMenus();return}
 const inside=e.target.closest?.('details.pr-menu,details.pr-more');
 prCloseMenus(inside);
 if(inside&&e.target.closest('button'))inside.open=false;
});
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&document.querySelector('details.pr-menu[open],details.pr-more[open]')){prCloseMenus();$('pr-menu')?.querySelector('summary')?.focus({preventScroll:true})}});
$('pr-menu').addEventListener('focusout',e=>{if(e.relatedTarget&&!$('pr-menu').contains(e.relatedTarget))$('pr-menu').open=false});
