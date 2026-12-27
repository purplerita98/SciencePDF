'use strict';
// Karten-Patch im echten Chrome (CDP, ohne Playwright, ohne npm):
// Zwei Einheiten nacheinander freigeben; die erste Freigabe darf die Seite nicht neu
// laden (pr-Objekt, unbeteiligte Karte, Originalbild bleiben dieselben Objekte) und die
// zweite Karte muss mit den frischen Belegen aus dem Patch ohne Reload freigebbar sein.
//
// Aufruf:
//   node tests/js/card-patch.test.js --url http://127.0.0.1:PORT --chrome "C:/.../chrome.exe" \
//        --run <32-hex> --page p000014 --node-a d0002 --node-b d0003
const {spawn} = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

const args = process.argv.slice(2);
const opt = name => { const i = args.indexOf('--' + name); return i >= 0 ? args[i + 1] : undefined; };
const URL_ = opt('url');
const CHROME = opt('chrome') || process.env.CHROME_PATH || 'C:/Program Files/Google/Chrome/Application/chrome.exe';
const RUN = opt('run') || 'e'.repeat(32);
const PAGE = opt('page') || 'p000014';
const NODE_A = opt('node-a') || 'd0002';
const NODE_B = opt('node-b') || 'd0003';
if (!URL_) { console.error('--url fehlt'); process.exit(2); }

const sleep = ms => new Promise(r => setTimeout(r, ms));

function launch() {
  const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'q2f-card-patch-'));
  const child = spawn(CHROME, [
    '--headless=new', '--remote-debugging-port=0', '--user-data-dir=' + profile,
    '--no-first-run', '--no-default-browser-check', '--disable-extensions',
    '--disable-background-networking', '--disable-gpu', '--hide-scrollbars',
    '--window-size=1440,960', 'about:blank'
  ], {stdio: 'ignore'});
  return {child, profile, portFile: path.join(profile, 'DevToolsActivePort')};
}

async function devtoolsPort(portFile, timeout = 20000) {
  const until = Date.now() + timeout;
  while (Date.now() < until) {
    if (fs.existsSync(portFile)) {
      const text = fs.readFileSync(portFile, 'utf8').trim().split('\n');
      if (text.length >= 2) return Number(text[0]);
    }
    await sleep(100);
  }
  throw new Error('Chrome DevTools-Port nicht bereit');
}

class Cdp {
  constructor(ws) { this.ws = ws; this.id = 0; this.pending = new Map(); this.events = []; }
  static async connect(wsUrl) {
    const ws = new WebSocket(wsUrl);
    await new Promise((res, rej) => { ws.onopen = res; ws.onerror = e => rej(new Error('WS: ' + e.message)); });
    const cdp = new Cdp(ws);
    ws.onmessage = ev => {
      const msg = JSON.parse(ev.data);
      if (msg.id && cdp.pending.has(msg.id)) {
        const {res, rej} = cdp.pending.get(msg.id);
        cdp.pending.delete(msg.id);
        msg.error ? rej(new Error(msg.error.message)) : res(msg.result);
      } else if (msg.method) cdp.events.push(msg);
    };
    return cdp;
  }
  send(method, params = {}) {
    const id = ++this.id;
    return new Promise((res, rej) => { this.pending.set(id, {res, rej}); this.ws.send(JSON.stringify({id, method, params})); });
  }
  async evaluate(expression, timeout = 30000) {
    const r = await this.send('Runtime.evaluate', {expression, returnByValue: true, awaitPromise: true, userGesture: true});
    if (r.exceptionDetails) {
      const d = r.exceptionDetails;
      throw new Error('JS: ' + (d.exception?.description || d.text));
    }
    return r.result.value;
  }
  async waitFor(expression, timeout = 20000, label = expression) {
    const until = Date.now() + timeout;
    let last;
    while (Date.now() < until) {
      try { if (await this.evaluate(expression)) return true; } catch (e) { last = e; }
      await sleep(100);
    }
    throw new Error('Timeout: ' + label + (last ? ' (' + last.message + ')' : ''));
  }
}

const scenario = `(async()=>{
  const sleep=ms=>new Promise(r=>setTimeout(r,ms));
  const wait=async(fn,label,ms=20000)=>{const t=Date.now()+ms;while(Date.now()<t){try{if(fn())return true}catch(e){}await sleep(50)}throw Error('Timeout '+label)};
  const a=${JSON.stringify(NODE_A)}, b=${JSON.stringify(NODE_B)};
  if(typeof pr==='undefined'||!pr)throw Error('Kein Seitenreview geladen');
  const out={steps:{},consoleErrors:[]};
  window.__prKeep=pr;
  window.__cardBKeep=document.querySelector('.pr-card[data-id="'+b+'"]');
  window.__imgKeep=document.getElementById('pr-image');
  const before=pr.units.find(u=>u.id===b);
  const snapBefore=before.snapshot, receiptBefore=JSON.stringify(before.receipt);
  document.getElementById('pr-actor').value='Isolated browser test';

  const cardOf=id=>document.querySelector('.pr-card[data-id="'+id+'"]');
  const unitOf=id=>pr.units.find(u=>u.id===id);
  const freezeOf=id=>cardOf(id).querySelector('.pr-freeze');
  const confirmViewOf=id=>cardOf(id).querySelector('.pr-confirm-view');
  const openConfirm=async id=>{
    await wait(()=>prConfirmUnit===id&&confirmViewOf(id)?.classList.contains('panel-active'),'Bestätigung in Karte '+id);
    const view=confirmViewOf(id);
    if(!view||!cardOf(id).contains(view))throw Error('Bestätigung nicht in der Karte: '+id);
    if(document.getElementById('pr-dialog'))throw Error('Alter Dialog ist noch vorhanden');
    return view;
  };
  const submitConfirm=async id=>{
    const view=await openConfirm(id);
    view.querySelector('.pr-confirm-actor').value='Isolated browser test';
    view.querySelector('.pr-confirm-check').checked=true;
    view.querySelector('.pr-confirm-submit').click();
  };
  const approve=async(id,box)=>{
    activate(id);
    prBoxes.set(id,box);
    await prSaveRegion(unitOf(id),box,'Isolated: Region gespeichert');
    await wait(()=>['proposed','confirmed'].includes(unitOf(id).state)&&!prBusy,'Region '+id);
    const f0=freezeOf(id);
    if(!f0||f0.hidden)throw Error('Freigeben-Knopf fehlt für '+id);
    if(!f0.disabled||f0.dataset.ready!=='false')throw Error('Freigeben muss vor Bestätigen ausgegraut sein: '+id);
    const confirmBtn=cardOf(id).querySelector('.pr-confirm-unit');
    if(confirmBtn&&!confirmBtn.hidden)confirmBtn.click();
    else await changeUnit(unitOf(id),'confirm',{});
    await wait(()=>unitOf(id).state==='confirmed'&&!prBusy,'bestätigt '+id);
    await wait(()=>{const f=freezeOf(id);return f&&!f.disabled&&f.dataset.ready==='true'},'Freigeben grün '+id);
    freezeOf(id).click();
    await submitConfirm(id);
  };

  await approve(a,[20,20,100,60]);
  await wait(()=>pr.units.find(u=>u.id===a).state==='approved'&&!prBusy,'Freigabe '+a);
  const ub=pr.units.find(u=>u.id===b);
  out.steps.a={state:pr.units.find(u=>u.id===a).state,revision:pr.revision,
    samePr:pr===window.__prKeep,
    cardBKept:document.querySelector('.pr-card[data-id="'+b+'"]')===window.__cardBKeep&&window.__cardBKeep.isConnected,
    imageKept:document.getElementById('pr-image')===window.__imgKeep,
    snapshotFresh:ub.snapshot!==snapBefore,
    receiptFresh:JSON.stringify(ub.receipt)!==receiptBefore};

  await approve(b,[20,70,100,90]);
  await wait(()=>pr.units.find(u=>u.id===b).state==='approved'&&!prBusy,'Freigabe '+b);
  out.steps.b={state:pr.units.find(u=>u.id===b).state,revision:pr.revision,
    samePr:pr===window.__prKeep,
    imageKept:document.getElementById('pr-image')===window.__imgKeep,
    cardAKept:document.querySelector('.pr-card[data-id="'+a+'"]')?.dataset.id===a};

  // Regression: gespeicherte + bestaetigte Region mit Mehrblock-Kandidat. "Freigeben"
  // darf nicht auf die unbetaetigten Kandidaten-IDs umlenken (Notice statt Token).
  const id='d0008',cbox=[20,20,100,60];
  activate(id);
  prBoxes.set(id,cbox);
  await prSaveRegion(pr.units.find(u=>u.id===id),cbox,'Isolated: Region gespeichert');
  await wait(()=>pr.units.find(u=>u.id===id).state==='proposed'&&!prBusy,'Region '+id);
  const freezeBefore=document.querySelector('.pr-card[data-id="'+id+'"] .pr-freeze');
  if(!freezeBefore||freezeBefore.hidden)throw Error('Freigeben-Knopf fehlt fuer '+id);
  const beforeConfirm={disabled:freezeBefore.disabled,ready:freezeBefore.dataset.ready};
  if(!freezeBefore.disabled||freezeBefore.dataset.ready!=='false')throw Error('Freigeben muss vor Bestätigen ausgegraut sein: '+id);
  const confirmBtn=document.querySelector('.pr-card[data-id="'+id+'"] .pr-confirm-unit');
  if(confirmBtn&&!confirmBtn.hidden)confirmBtn.click();
  else await changeUnit(pr.units.find(u=>u.id===id),'confirm',{});
  await wait(()=>pr.units.find(u=>u.id===id).state==='confirmed'&&!prBusy,'bestaetigt '+id);
  const freeze=document.querySelector('.pr-card[data-id="'+id+'"] .pr-freeze');
  if(!freeze||freeze.hidden)throw Error('Freigeben-Knopf fehlt fuer '+id);
  await wait(()=>{const f=document.querySelector('.pr-card[data-id="'+id+'"] .pr-freeze');return f&&!f.disabled&&f.dataset.ready==='true'},'Freigeben grün '+id);
  const afterConfirm={disabled:freeze.disabled,ready:freeze.dataset.ready};
  const hBefore=Math.round(cardOf(id).getBoundingClientRect().height);
  freeze.click();
  const inlineView=await openConfirm(id);
  const hConfirm=Math.round(cardOf(id).getBoundingClientRect().height);
  const inlineConfirm={inCard:cardOf(id).contains(inlineView),preview:!!inlineView.querySelector('canvas'),
    title:inlineView.querySelector('.pr-confirm-title')?.textContent||'',
    panelActive:inlineView.classList.contains('panel-active'),
    cropFits:(()=>{const cv=inlineView.querySelector('.pr-confirm-crop'),pv=inlineView.querySelector('.pr-confirm-preview');
      if(!cv||cv.hidden)return true;const c=cv.getBoundingClientRect(),p=pv.getBoundingClientRect();
      return c.height<=p.height+1&&c.width<=p.width+1})()};
  inlineView.querySelector('.pr-confirm-actor').value='Isolated browser test';
  inlineView.querySelector('.pr-confirm-check').checked=true;
  inlineView.querySelector('.pr-confirm-submit').click();
  await wait(()=>pr.units.find(u=>u.id===id).state==='approved'&&!prBusy,'Freigabe '+id);
  const hAfter=Math.round(cardOf(id).getBoundingClientRect().height);
  out.steps.confirmFreeze={state:pr.units.find(u=>u.id===id).state,revision:pr.revision,samePr:pr===window.__prKeep,
    beforeConfirm,afterConfirm,inlineConfirm,heights:{before:hBefore,confirm:hConfirm,after:hAfter}};
  out.ok=true;
  return out;
})()`;

async function main() {
  const {child, profile, portFile} = launch();
  const out = {steps: {}};
  let cdp = null;
  try {
    const port = await devtoolsPort(portFile);
    const list = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
    const target = list.find(t => t.type === 'page');
    cdp = await Cdp.connect(target.webSocketDebuggerUrl);
    await cdp.send('Page.enable');
    await cdp.send('Runtime.enable');
    await cdp.send('Log.enable');
    await cdp.send('Page.navigate', {url: `${URL_}/?review=${RUN}&page=${PAGE.slice(1).replace(/^0+/, '')}`});
    await cdp.waitFor('document.readyState==="complete"', 20000, 'Ladevorgang');
    await cdp.waitFor('typeof prReady!=="undefined"&&prReady===true', 20000, 'Seitenreview bereit');
    const result = await cdp.evaluate(scenario, 120000);
    out.steps = result.steps;
    out.ok = result.ok;
    out.consoleErrors = cdp.events.filter(e => e.method === 'Runtime.exceptionThrown')
      .map(e => e.params?.exceptionDetails?.exception?.description || e.params?.exceptionDetails?.text || 'exception');
  } catch (e) {
    out.ok = false;
    out.error = String(e.message || e);
  } finally {
    try { cdp?.ws?.close(); } catch (_) {}
    try { child.kill(); } catch (_) {}
    try { fs.rmSync(profile, {recursive: true, force: true}); } catch (_) {}
  }
  console.log(JSON.stringify(out));
  process.exit(out.ok ? 0 : 1);
}
main();
