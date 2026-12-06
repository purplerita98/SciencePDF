/* SciencePDF – mathematischer Renderer fuer das Seitenreview.
   Herkunft: Extraktion des ehemals in sciencepdf_v4/q2f.html eingebetteten
   Renderers (SYM/OPS/FUNCS/parseMath/arrayTable/richNodes), damit Node-Tests
   und Seite dieselbe Implementierung nutzen.
   Oeffentliche Schnittstelle: window.SPDFMath = {render, needsMathJax, engineOf}
   (render(node, {engine:'native'}) erzwingt den nativen Pfad).
   Bewusst gegenueber der Vorlage geaendert:
   - Brace-Fix: readRaw(src,i) statt i-1 plus Progressions-Guard (Endlosschleife).
   - Extraktionsmarkierung: data-math-source=ok|unrenderable, Roh-OCR bleibt sichtbar.
   - Lazy MathJax nur fuer Befehle, die der native Renderer nicht kennt; jeder
     Lade-/Typeset-Fehler faellt still auf das native Markup zurueck.
   - data-math-engine=native|mathjax|fallback zur Nachvollziehbarkeit im DOM.
   - catch-all: ein Renderfehler markiert die eine Unit, nicht die ganze Seite.
   Keine externen Abhaengigkeiten; ausser dem lokalen Bundle
   /assets/mathjax-3.2.1.js keine Netzwerkzugaenge. */
(function(global){
'use strict';
const SPDFMath=(()=>{function el(tag,cls,text){const e=document.createElement(tag);if(cls)e.className=cls;if(text!==undefined&&text!==null)e.textContent=String(text);return e;}
const SYM={'{':'{','}':'}',llbracket:'?',rrbracket:'?',vee:'∨',wedge:'∧',land:'∧',lor:'∨',neg:'¬',lnot:'¬',to:'→',rightarrow:'→',leftarrow:'←',
 leftrightarrow:'↔',iff:'⇔',Leftrightarrow:'⇔',Rightarrow:'⇒',implies:'⇒',gets:'←',
 bot:'⊥',top:'⊤',times:'×',cdot:'·',ldots:'…',cdots:'⋯',dots:'…',
 neq:'≠',ne:'≠',leq:'≤',leqq:'≤',geq:'≥',geqq:'≥',equiv:'≡',approx:'≈',sim:'∼',propto:'∝',
 varphi:'φ',phi:'φ',psi:'ψ',chi:'χ',alpha:'α',beta:'β',gamma:'γ',delta:'δ',epsilon:'ε',varepsilon:'ε',
 theta:'θ',lambda:'λ',mu:'μ',nu:'ν',pi:'π',rho:'ρ',sigma:'σ',tau:'τ',omega:'ω',xi:'ξ',zeta:'ζ',eta:'η',
 Gamma:'Γ',Delta:'Δ',Theta:'Θ',Lambda:'Λ',Xi:'Ξ',Pi:'Π',Sigma:'Σ',Phi:'Φ',Psi:'Ψ',Omega:'Ω',
 forall:'∀',exists:'∃',nexists:'∄',in:'∈',notin:'∉',ni:'∋',emptyset:'∅',varnothing:'∅',
 subset:'⊂',subseteq:'⊆',supset:'⊃',supseteq:'⊇',cup:'∪',cap:'∩',setminus:'∖',oplus:'⊕',otimes:'⊗',
 sum:'∑',prod:'∏',int:'∫',partial:'∂',nabla:'∇',infty:'∞',ell:'ℓ',hbar:'ℏ', square: '□',
 quad:'\u2003',qquad:'\u2003\u2003',',':' ',';':' ','!':'',':':' ','~':' ',
 vdots:'⋮',vdash:'⊢',omicron:'ο',upsilon:'υ',hline:'',left:'',right:'',langle:'⟨',rangle:'⟩',circ:'∘',div:'÷',pm:'±',mp:'∓'};
const OPS={max:1,min:1,log:1,ln:1,sin:1,cos:1,tan:1,exp:1,lim:1,det:1,sup:1,inf:1,gcd:1};
const FUNCS={frac:2,sqrt:1,text:1,mathrm:1,mathit:1,mathbf:1,operatorname:1,textbf:1,mathcal:1,substack:1,infer:3};
const SCRIPT='𝒜ℬ𝒞𝒟ℰℱ𝒢ℋℐ𝒥𝒦ℒℳ𝒩𝒪𝒫𝒬ℛ𝒮𝒯𝒰𝒱𝒲𝒳𝒴𝒵';
function strictArg(src,i,name,empty=false){
 while(/\s/.test(src[i]||''))i++;
 if(src[i]!=='{')throw mathErr(name);
 let depth=1;
 for(let j=i+1;j<src.length;j++){
  if(src[j]==='\\'){j++;continue;}
  if(src[j]==='{')depth++;
  if(src[j]==='}'&&!--depth){const inner=src.slice(i+1,j);if(!empty&&!inner.trim())throw mathErr(name);return{inner,pos:j+1};}
 }
 throw mathErr(name);
}
function stackedRows(src){
 const rows=[];let depth=0,start=0;
 for(let i=0;i<src.length;i++){
  if(src[i]==='\\'){if(!depth&&src[i+1]==='\\'){rows.push(src.slice(start,i));start=i+2;}i++;}
  else if(src[i]==='{')depth++;
  else if(src[i]==='}')depth--;
 }
 rows.push(src.slice(start));return rows;
}
function mathErr(cmd){const e=new Error('nicht unterstützt: \\'+cmd);e.unsupported=cmd;return e;}
function readRaw(src,i){
  while(i<src.length&&/\s/.test(src[i]))i++;
  if(src[i]!=='{'){const ch=src[i]||'';return{inner:ch,pos:i+1};}
  let depth=0,j=i;
  for(;j<src.length;j++){if(src[j]==='{')depth++;else if(src[j]==='}'){depth--;if(depth===0)return{inner:src.slice(i+1,j),pos:j+1};}}
  return{inner:src.slice(i+1),pos:src.length};
}
function parseMath(src){
  let i=0;
  const frag=document.createDocumentFragment();
  let buf='';
  function flush(){if(buf){frag.appendChild(document.createTextNode(buf));buf='';}}
  while(i<src.length){
    const c=src[i];
    if(c==='{'){flush();const g=readRaw(src,i);if(g.pos<=i){frag.appendChild(document.createTextNode('{'));i++;continue;}frag.appendChild(parseMath(g.inner));i=g.pos;continue;}
    if(c==='}'){i++;continue;}
    if(c==='\\'){
      const m=/^\\([A-Za-z]+|[\s\S])/.exec(src.slice(i));
      const name=m[1];i+=m[0].length;
      if(name==='\\'||name==='newline'){flush();frag.appendChild(document.createElement('br'));continue;}
      if(Object.prototype.hasOwnProperty.call(FUNCS,name)){
        flush();const structural=['substack','infer','mathcal'].includes(name);
        const a=structural?strictArg(src,i,name):readRaw(src,i);i=a.pos;
        if(name==='mathcal'){
          if(!/^[A-Z]+$/.test(a.inner))throw mathErr(name);
          frag.append(el('span','math-script',[...a.inner].map(c=>Array.from(SCRIPT)[c.charCodeAt(0)-65]).join('')));
        }else if(name==='substack'){
          const stack=el('span','math-stack');
          for(const row of stackedRows(a.inner)){if(!row.trim())throw mathErr(name);const r=el('span','math-stack-row');r.append(parseMath(row.trim()));stack.append(r);}
          frag.append(stack);
        }else if(name==='infer'){
          const b=strictArg(src,i,name),label=strictArg(src,b.pos,name,true);i=label.pos;
          const rule=el('span','math-inference'),up=el('span','math-premises'),down=el('span','math-conclusion');
          up.append(parseMath(a.inner));down.append(parseMath(b.inner));rule.append(up,down);
          if(label.inner){const side=el('span','math-rule-label');side.append(parseMath(label.inner));rule.append(side);}frag.append(rule);
        }else if(name==='frac'){const b=readRaw(src,i);i=b.pos;const f=el('span','frac');
          const n=el('span');n.appendChild(parseMath(a.inner));const d=el('span');d.appendChild(parseMath(b.inner));
          f.appendChild(n);f.appendChild(d);frag.appendChild(f);}
        else if(name==='sqrt'){const r=el('span','sqrt');r.appendChild(parseMath(a.inner));frag.appendChild(r);}
        else frag.appendChild(el('span',name==='text'||name==='textbf'?'':'mop',a.inner));
        continue;
      }
      if(Object.prototype.hasOwnProperty.call(OPS,name)){flush();frag.appendChild(el('span','mop',name));continue;}
      if(Object.prototype.hasOwnProperty.call(SYM,name)){flush();const v=SYM[name];if(v)frag.appendChild(el('span','mop',v));continue;}
      throw mathErr(name);
    }
    if(c==='_'||c==='^'){
      i++;const a=readRaw(src,i);i=a.pos;
      const s=el(c==='_'?'sub':'sup');
      if(a.inner)s.appendChild(parseMath(a.inner));
      flush();frag.appendChild(s);continue;
    }
    if(/[A-Za-z]/.test(c)){flush();frag.appendChild(el('span','mvar',c));i++;continue;}
    if(c===' '){buf+=' ';i++;continue;}
    buf+=c;i++;
  }
  flush();
  return frag;
}
function markTable(node,source){
  node.setAttribute('data-math-engine','native');
  node.setAttribute('data-math-source',source||tableState(node));
  return node;
}
function tableState(node){
  // 'unrenderable', wenn im Tabelleninhalt ein mathErr/unrenderable steckt (G2).
  let bad=false;
  (function walk(n){
    if(bad||!n||n.nodeType!==1)return;
    if(n.getAttribute&&n.getAttribute('data-math-source')==='unrenderable')bad=true;
    if(/(^|\s)(bad|unsup|unrenderable)(\s|$)/.test(String(n.className||'')))bad=true;
    const kids=n.children||[];
    for(let i=0;i<kids.length&&!bad;i++)walk(kids[i]);
  })(node);
  return bad?'unrenderable':'ok';
}
function arrayTable(src,opts){
  opts=opts||{};
  // Array-Zellen sind Teil der Rekonstruktion: sie gehen nie an MathJax (Design 7),
  // auch wenn der Aufrufer MathJax erlaubt. Das native Flag wird durchgereicht.
  const cellOpts=Object.assign({},opts,{native:true});
  const m=/\\begin\{array\}\s*\{([^}]*)\}([\s\S]*?)\\end\{array\}/.exec(src);
  if(!m)throw mathErr('array');
  const spec=m[1].replace(/\s/g,''),body=m[2];
  const aligns=[];const bars=[];
  for(const ch of spec){if(ch==='l'||ch==='c'||ch==='r')aligns.push(ch);else if(ch==='|')bars.push(aligns.length);}
  const t=el('table','mtable');
  body.split(/\\\\/).forEach(raw=>{
    if(!raw.trim())return;
    const hl=/\\hline/.test(raw);
    const cells=raw.replace(/\\hline/g,'').split('&');
    if(cells.length===1&&!cells[0].trim())return;
    const tr=el('tr',hl?'hl':'');
    cells.forEach((ctext,j)=>{
      const td=el('td');
      const cell=ctext.replace(/^[\s\n]+|[\s\n]+$/g,'');
      const al=aligns[j];td.style.textAlign=al==='l'?'left':al==='r'?'right':'center';
      if(cell===''){td.className='ecell';td.title='leere Zelle';td.setAttribute('aria-label','leere Zelle');}
      else{
        try{
          if(cell.indexOf('$')>=0)td.appendChild(richNodes(cell,cellOpts));
          else td.appendChild(mathInline(cell,cellOpts));
        }catch(e){
          td.className='unrenderable';
          td.appendChild(el('code','raw-math',cell));
          td.appendChild(el('div','unsup','Rohtext unverändert angezeigt – Renderfehler in der Zelle.'));
        }
      }
      if(bars.includes(j))td.style.borderLeft='2px solid var(--line-strong)';
      tr.appendChild(td);
    });
    t.appendChild(tr);
  });
  return t;
}
function htmlTable(text,opts){
  const doc=new DOMParser().parseFromString(String(text),'text/html');
  const t=doc.querySelector('table');
  if(!t||!t.querySelector('tr'))return null;
  const out=el('table','mtable');
  Array.from(t.querySelectorAll('tr')).forEach((tr,ri)=>{
    const r=el('tr');
    Array.from(tr.querySelectorAll('th,td')).forEach(c=>{
      const isHead=c.tagName.toLowerCase()==='th'||ri===0;
      const cell=el(isHead?'th':'td');
      const txt=c.textContent.replace(/^[\s\n]+|[\s\n]+$/g,'');
      if(txt===''){cell.className='ecell';cell.title='leere Zelle';cell.setAttribute('aria-label','leere Zelle');}
      else cell.appendChild(richNodes(txt,opts));
      r.appendChild(cell);
    });
    out.appendChild(r);
  });
  return out;
}
/* ---- Engine-Entscheidung ----------------------------------------------------
   MathJax bekommt genau das, was der native Renderer nicht kann: jeder im
   Quelltext vorkommende \befehl wird gegen SYM/OPS/FUNCS geprueft. Unbekannte
   Befehle erzeugen nativ 'Nicht unterstützter Befehl' und gehen an MathJax,
   bekannte bleiben nativ. MJ_NATIVE_ONLY ist absolut: \infer, \substack und
   \begin{array} (Ableitungs-/Geometriekonstruktion) gehen nie an MathJax. */
const MJ_NATIVE_ONLY=/\\infer(?![A-Za-z])|\\substack(?![A-Za-z])|\\begin\{array\}/;
const KNOWN_CMDS=(function(){
  const known={};
  [SYM,OPS,FUNCS].forEach(function(table){
    for(const key in table){if(Object.prototype.hasOwnProperty.call(table,key))known[key]=1;}
  });
  return known;
})();
const CMD_RE=/\\([A-Za-z]+|[\s\S])/g;
function needsMathJax(src){
  const s=String(src==null?'':src);
  if(MJ_NATIVE_ONLY.test(s))return false;
  CMD_RE.lastIndex=0;
  let m;
  while((m=CMD_RE.exec(s))!==null){
    if(!Object.prototype.hasOwnProperty.call(KNOWN_CMDS,m[1]))return true;
  }
  return false;
}
function engineOf(src){return needsMathJax(src)?'mathjax':'native';}

/* ---- Extraktionsproblem vs. Darstellungsproblem -----------------------------
   Nur leerer/whitespace-only Rohtext oder reine Delimiter/Klammern sind ein
   Extraktionsproblem. '=' , '+' oder ein \befehl sind darstellbar und gelten
   deshalb als 'ok' – sonst wuerden korrekt gerenderte Symbole falsch markiert. */
function sourceProblem(src){
  const raw=String(src==null?'':src).replace(/\s+/g,'');
  if(!raw)return 'leer';
  const rest=raw.replace(/\$/g,'').replace(/\\[()\[\]]/g,'').replace(/[{}()]/g,'');
  if(!rest)return 'nur Delimiter oder Klammern';
  return '';
}
const RENDER_NOTE='Rohtext unverändert angezeigt – Renderfehler, keine Formel.';
function markExtractionProblem(node,raw,reason,note){
  node.className=(node.className?node.className+' ':'')+'unrenderable';
  node.setAttribute('data-math-engine','native');
  node.setAttribute('data-math-source','unrenderable');
  node.setAttribute('title','Extraktionsproblem ('+reason+'): Rohtext wird unverändert angezeigt.');
  node.appendChild(el('code','raw-math',raw));
  node.appendChild(el('div','unsup',note||'Rohtext unverändert angezeigt – Extraktionsproblem, keine Formel.'));
  return node;
}

/* ---- MathJax: lokal, lazy, stiller Rueckfall --------------------------------
   Kein externer Abruf. Das Bundle liegt als /assets/mathjax-3.2.1.js neben der Seite.
   Jeder Lade- oder Typeset-Fehler laesst das native Markup stehen. */
const MATHJAX_URL='/assets/mathjax-3.2.1.js';
const MATHJAX_TIMEOUT=4000;
let mathJaxPromise=null;
function mathJaxUsable(m){return !!m&&(typeof m.tex2svgPromise==='function'||typeof m.tex2svg==='function');}
function mathJaxReady(){
  if(mathJaxPromise)return mathJaxPromise;
  mathJaxPromise=new Promise(function(resolve,reject){
    if(mathJaxUsable(global.MathJax)){resolve(global.MathJax);return;}
    const doc=typeof document!=='undefined'?document:null;
    if(!doc||!doc.head||typeof doc.head.appendChild!=='function'){reject(new Error('kein DOM'));return;}
    if(!global.MathJax)global.MathJax={};
    const cfg=global.MathJax;
    cfg.tex=Object.assign({inlineMath:[['$','$']]},cfg.tex||{});
    cfg.svg=Object.assign({fontCache:'local'},cfg.svg||{});
    cfg.startup=Object.assign({typeset:false},cfg.startup||{});
    let done=false,timer=null;
    const fail=function(e){
      if(done)return;done=true;if(timer)clearTimeout(timer);
      reject(e instanceof Error?e:new Error(String(e)));
    };
    try{
      timer=setTimeout(function(){fail(new Error('Zeitüberschreitung'));},MATHJAX_TIMEOUT);
      if(timer&&typeof timer==='object'&&typeof timer.unref==='function')timer.unref();
      const script=doc.createElement('script');
      script.async=true;
      script.src=MATHJAX_URL;
      script.onerror=function(){fail(new Error('MathJax nicht ladbar'));};
      script.onload=function(){
        const st=global.MathJax&&global.MathJax.startup;
        if(!st||!st.promise){fail(new Error('MathJax ohne Start'));return;}
        st.promise.then(function(){
          if(mathJaxUsable(global.MathJax)){if(done)return;done=true;if(timer)clearTimeout(timer);resolve(global.MathJax);}
          else fail(new Error('MathJax ohne Konverter'));
        }).catch(fail);
      };
      doc.head.appendChild(script);
    }catch(e){fail(e);}
  });
  return mathJaxPromise;
}
function mathJaxNode(mj,src,display){
  const opts={display:!!display};
  if(typeof mj.tex2svgPromise==='function')return mj.tex2svgPromise(src,opts);
  return Promise.resolve(mj.tex2svg(src,opts));
}
function upgradeWithMathJax(span,src,display){
  span.setAttribute('data-math-engine','fallback');   // bis zum Erfolg gilt das native Markup
  try{
    mathJaxReady().then(function(mj){return mathJaxNode(mj,src,display);}).then(function(node){
      if(!node)throw new Error('kein Ergebnis');
      if(typeof span.replaceChildren==='function')span.replaceChildren(node);
      else{while(span.firstChild)span.removeChild(span.firstChild);span.appendChild(node);}
      if(/(^|\s)bad(\s|$)/.test(String(span.className||'')))span.className='math';
      span.setAttribute('data-math-engine','mathjax');
      span.setAttribute('title','Mit MathJax gesetzt (Befehl ist dem nativen Renderer unbekannt) – Quellentreue an der Rohformel prüfen.');
    }).catch(function(){
      if(span.getAttribute('data-math-engine')!=='mathjax')span.setAttribute('data-math-engine','fallback');
    });
  }catch(e){span.setAttribute('data-math-engine','fallback');}
}

function mathInline(src,opts){
  opts=opts||{};
  const raw=(opts.display?'$$':'$')+String(src)+(opts.display?'$$':'$');
  try{
    const s=el('span','math');
    const problem=sourceProblem(src);
    if(problem)return markExtractionProblem(s,raw,problem);
    try{s.appendChild(parseMath(src));}
    catch(e){
      if(!e.unsupported)throw e;
      s.className='math bad';
      s.appendChild(el('code',null,src));
      s.appendChild(el('div','unsup','Nicht unterstützter Befehl „\\'+e.unsupported+'“ – Rohcode unverändert angezeigt.'));
    }
    s.setAttribute('data-math-source','ok');
    if(!opts.native&&needsMathJax(src))upgradeWithMathJax(s,String(src),opts.display);
    else s.setAttribute('data-math-engine','native');
    return s;
  }catch(e){
    // catch-all: die eine Formel wird als Problem markiert, nichts nach aussen werfen.
    return markExtractionProblem(el('span','math'),raw,'Renderfehler',RENDER_NOTE);
  }
}
function blockFor(src,opts){
  opts=opts||{};
  if(/\\begin\{array\}/.test(src)){
    try{const w=el('div','tblwrap');w.appendChild(arrayTable(src,opts));return markTable(w);}
    catch(e){const d=el('div','math bad');d.appendChild(el('pre','mt',src));d.appendChild(el('div','unsup','array nicht darstellbar – Rohcode angezeigt.'));return markTable(d);}
  }
  return mathInline(src,{display:true,native:!!opts.native});
}

function renderMarkdownText(text){
  const fragment=document.createDocumentFragment();
  const pattern=/\*\*([^*\n]+)\*\*|\*([^*\n]+)\*/g;
  let last=0;
  let match;

  while((match=pattern.exec(text))!==null){
    if(match.index>last){
      fragment.appendChild(
        document.createTextNode(text.slice(last,match.index))
      );
    }

    const content=match[1]!==undefined?match[1]:match[2];

    if(!content || content.trim()!==content){
      fragment.appendChild(document.createTextNode(match[0]));
    }else{
      const tag=match[1]!==undefined?'strong':'em';
      const element=document.createElement(tag);
      element.textContent=content;
      fragment.appendChild(element);
    }

    last=pattern.lastIndex;
  }

  if(last<text.length){
    fragment.appendChild(document.createTextNode(text.slice(last)));
  }

  return fragment;
}

function richNodes(text,opts){
  const frag=document.createDocumentFragment();
  const re=/\$\$([\s\S]+?)\$\$|\$([^$\n]+?)\$/g;
  const src=String(text);
  let last=0,m;
  while((m=re.exec(src))){
    if(m.index>last)frag.appendChild(renderMarkdownText(src.slice(last,m.index)));
    if(m[1]!==undefined){const d=el('div','dmath');d.appendChild(blockFor(m[1],opts));frag.appendChild(d);}
    else frag.appendChild(mathInline(m[2],opts));
    last=re.lastIndex;
  }
  if(last<src.length)frag.appendChild(renderMarkdownText(src.slice(last)));
  return frag;
}
function renderedFor(node,opts){
  opts=opts||{};
  const t=String(node&&node.text!=null?node.text:'');
  try{
    const native=opts.engine==='native';
    if(node&&(node.kind==='table'||/^\s*<table[\s>]/i.test(t))){
      const tb=/\\begin\{array\}/.test(t)?arrayTable(t,{native:native}):htmlTable(t,{native:native});
      if(!tb)return null;
      const w=el('div','tblwrap');w.appendChild(tb);return markTable(w);
    }
    if(node&&(node.kind==='display_math'||/^\s*\$\$/.test(t))){
      const problem=sourceProblem(t);
      const d=el('div','dmath');
      if(problem)return markExtractionProblem(d,t,problem);
      d.appendChild(richNodes(t,{native:native}));return d;
    }
    const d=el('div');d.appendChild(richNodes(t,{native:native}));return d;
  }catch(e){
    // catch-all: ein Renderfehler markiert genau diese Unit, kein Stacktrace nach aussen.
    return markExtractionProblem(el('div','dmath'),t,'Renderfehler',RENDER_NOTE);
  }
}


return {render:renderedFor,needsMathJax:needsMathJax,engineOf:engineOf};})();
global.SPDFMath=SPDFMath;
if(typeof module!=='undefined'&&module.exports)module.exports=SPDFMath;
})(typeof window!=='undefined'?window:globalThis);
