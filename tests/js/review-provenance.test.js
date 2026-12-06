'use strict';
// Zeichenweg vs. Vorschlagsweg – Ende-zu-Ende im echten Chrome, ohne Playwright.
//
// Aufruf:
//   node tests/js/review-provenance.test.js --url http://127.0.0.1:PORT --chrome "C:/.../chrome.exe"
//   optional: --ui http://127.0.0.1:PORT2 (review_ui.html: Zwei-Schritt-Freigabe, Grundpflicht)
//
// Der Treiber startet ein temporaeres headless-Chrome mit eigener Profilsicherung, verbindet sich
// ueber das DevTools-Protokoll (WebSocket ist in Node >= 22 eingebaut, keine npm-Abhaengigkeit)
// und spielt den Ablauf gegen den Testserver ab, der die seitenweise Arbeitskopie ausliefert:
//   1. "Auf Originalseite markieren" auf einem Mehrblock-Kandidaten,
//   2. Pfeiltasten auf der Vorschlagsbox,
//   3. eigener Zeigerzug auf dem Original,
//   4. map -> proposed, Bestaetigen (confirm) -> confirmed, Freigeben (approve) -> approved,
//   5. Widerruf ohne Grund: Senden gesperrt, Server lehnt denselben Payload ab.
// Ausgegeben wird JSON mit den Beobachtungen; die Asserts macht der Python-Test, der zusaetzlich
// serverseitig mitschreibt, ob ein manual_box-POST ankam und welche engine-Aktionen liefen.
//
// Hinweis zum Lesemodus: die Diagnoseansicht ist absichtlich schreibgeschuetzt. Fuer Schritt 6
// wird dieser orthogonale Schalter (diagMode + Panel-Sichtbarkeit) kurz neutralisiert, damit der
// Pruefpfad ueberhaupt erreichbar ist. Der Test prueft damit die Herkunft der Box, nicht die
// Read-only-Sperre.

const {spawn} = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

const args = process.argv.slice(2);
const opt = name => {
  const i = args.indexOf('--' + name);
  return i >= 0 ? args[i + 1] : undefined;
};
const URL_ = opt('url');
const UI_ = opt('ui');
const CHROME = opt('chrome') || process.env.CHROME_PATH ||
  'C:/Program Files/Google/Chrome/Application/chrome.exe';
const RUN = opt('run') || 'e'.repeat(32);
const PAGE = opt('page') || 'p000042';
const NODE = opt('node') || 'd0031';

if (!URL_) {
  console.error('--url fehlt');
  process.exit(2);
}

const sleep = ms => new Promise(r => setTimeout(r, ms));

function launch() {
  const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'q2f-cdp-'));
  const child = spawn(CHROME, [
    '--headless=new', '--remote-debugging-port=0', '--user-data-dir=' + profile,
    '--no-first-run', '--no-default-browser-check', '--disable-extensions',
    '--disable-background-networking', '--disable-gpu', '--hide-scrollbars',
    '--window-size=1440,960', 'about:blank'
  ], {stdio: 'ignore'});
  const portFile = path.join(profile, 'DevToolsActivePort');
  return {child, profile, portFile};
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
    return new Promise((res, rej) => {
      this.pending.set(id, {res, rej});
      this.ws.send(JSON.stringify({id, method, params}));
    });
  }
  async evaluate(expression, timeout = 10000) {
    const r = await this.send('Runtime.evaluate', {
      expression, returnByValue: true, awaitPromise: true, userGesture: true
    });
    if (r.exceptionDetails) {
      const d = r.exceptionDetails;
      throw new Error('JS: ' + (d.exception?.description || d.text));
    }
    return r.result.value;
  }
  async waitFor(expression, timeout = 15000, label = expression) {
    const until = Date.now() + timeout;
    let last;
    while (Date.now() < until) {
      try { if (await this.evaluate(expression)) return true; } catch (e) { last = e; }
      await sleep(100);
    }
    throw new Error('Timeout: ' + label + (last ? ' (' + last.message + ')' : ''));
  }
  async key(key, code, vk) {
    const params = {key, code, windowsVirtualKeyCode: vk, nativeVirtualKeyCode: vk};
    await this.send('Input.dispatchKeyEvent', {...params, type: 'rawKeyDown'});
    await this.send('Input.dispatchKeyEvent', {...params, type: 'keyUp'});
  }
  async mouse(type, x, y, extra = {}) {
    await this.send('Input.dispatchMouseEvent', {type, x, y, button: 'left', ...extra});
  }
}

const rectOf = id => `(()=>{const e=document.getElementById(${JSON.stringify(id)});e.scrollIntoView({block:'center'});const r=e.getBoundingClientRect();return {x:r.x,y:r.y,w:r.width,h:r.height}})()`;
const state = `(()=>({drawn:typeof drawnBox==='undefined'||drawnBox===null?null:drawnBox.slice(),
  drawnOwn:manualBoxCandidate(),
  origin:chosenBoxOrigin,
  chosen:chosenBox===null?null:chosenBox.slice(),
  selected:document.getElementById('selectedBox').textContent}))()`;

async function drag(cdp, from, to, elementId = 'overlay') {
  const r = await cdp.evaluate(rectOf(elementId));
  if (!r.w || !r.h) throw new Error('Overlay ohne Fläche');
  const p = (fx, fy) => [r.x + r.w * fx, r.y + r.h * fy];
  const [x0, y0] = p(...from), [x1, y1] = p(...to);
  await cdp.mouse('mouseMoved', x0, y0, {buttons: 0});
  await cdp.mouse('mousePressed', x0, y0, {buttons: 1, clickCount: 1});
  for (let i = 1; i <= 4; i++) {
    await cdp.mouse('mouseMoved', x0 + (x1 - x0) * i / 4, y0 + (y1 - y0) * i / 4, {buttons: 1});
    await sleep(30);
  }
  await cdp.mouse('mouseReleased', x1, y1, {buttons: 0, clickCount: 1});
  await sleep(80);
}

async function main() {
  const {child, profile, portFile} = launch();
  const out = {steps: {}, consoleErrors: []};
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

    // 0) Anzeige-Wahrheit der Produktionsfunktionen: Serverbefund vor JS-Nachbildung, und ohne
    //    Messwert keine Prozentzahl. Laeuft direkt im Seitenkontext von q2f.html/page-review.js.
    out.steps.tiers = await cdp.evaluate(`(()=>{
      const unit={id:'u1',text:'f(x)=x^2'};
      return {
        layout: prTier({ids:['a'], basis:'native_layout', score:null, text:'f(x)=x^2'},unit),
        mark: prTier({ids:['a'], basis:'isolated_scan_mark', score:null},unit),
        serverMulti: prTier({ids:['a'], basis:'text_exact', score:0.99, text:'ganz anderer Text', bbox_navigation_only:true},unit),
        shared: prTier({ids:['a'], basis:'text_exact', score:0.99, shared_anchor:'d0007'},unit),
        labelNull: prScoreLabel({score:null, basis:'native_layout'}),
        labelNullMark: prScoreLabel({score:null, basis:'isolated_scan_mark'}),
        labelNumber: prScoreLabel({score:0.998, basis:'text_exact'}),
        cardNull: candidateScoreLabel({score:null, basis:'isolated_scan_mark'}),
        cardNumber: candidateScoreLabel({score:0.998, basis:'text_exact'})
      }})()`);

    // Seitenreview: Einheit mit Mehrblock-Kandidat aktivieren, dann Quellenvergleich oeffnen.
    await cdp.evaluate(`(()=>{const c=document.querySelector('.pr-card[data-id="${NODE}"] .pr-title');if(!c)throw Error('Karte ${NODE} fehlt');c.click();return true})()`);
    await cdp.waitFor(`prActive==="${NODE}"`, 10000, 'Einheit aktiv');
    await cdp.waitFor(`!!document.querySelector('.pr-candidate-option')`, 15000, 'Kandidaten geladen');
    await cdp.evaluate("(()=>{document.querySelector('#pr-legacy').click();return true})()");
    await cdp.waitFor(`(document.querySelector('#comparison h3')?.textContent||'').includes('${NODE}')`, 15000, 'Vergleich geladen');
    await cdp.waitFor(`document.getElementById('image').naturalWidth>0`, 15000, 'Originalbild geladen');

    // 1) Vorschlag anzeigen: das darf hoechstens die Anzeige fuellen.
    await cdp.evaluate(`(()=>{const b=[...document.querySelectorAll('#comparison .candidate button')]
      .find(b=>b.textContent.includes('Auf Originalseite markieren'));if(!b)throw Error('Markierknopf fehlt');b.click();return true})()`);
    await sleep(120);
    out.steps.mark = await cdp.evaluate(state);

    // Die Diagnoseansicht ist schreibgeschuetzt; fuer den Pruefpfad wird dieser orthogonale
    // Schalter kurz neutralisiert (Panel-Sichtbarkeit + diagMode), nicht die Herkunftspruefung.
    const relax = "(()=>{diagMode=false;document.body.dataset.mode='review';document.getElementById('comparison-panel').hidden=true;document.getElementById('integrated-editor').hidden=true;document.getElementById('editor-result').textContent='';document.querySelectorAll('#comparison button').forEach(b=>{b.disabled=false});document.getElementById('editor-region').disabled=false;return true})()";
    const restore = "(()=>{document.getElementById('comparison-panel').hidden=false;return true})()";
    const closeDialog = "(()=>{const d=document.getElementById('review-dialog');if(d.open)d.close();return true})()";

    // 2) Pfeiltasten auf der Vorschlagsbox: nur Anzeige, keine eigene Region.
    await cdp.evaluate("(()=>{const o=document.getElementById('overlay');o.focus();return document.activeElement===o})()");
    await cdp.key('ArrowRight', 'ArrowRight', 39);
    await cdp.key('ArrowDown', 'ArrowDown', 40);
    await sleep(120);
    out.steps.nudge = await cdp.evaluate(state);

    // 3) Pruefdialog des Mehrblock-Kandidaten: ohne eigene Zeichnung kein Pruefweg.
    await cdp.evaluate(relax);
    await cdp.evaluate("(()=>{const b=[...document.querySelectorAll('#comparison button')].find(b=>/Mehrblock-Region ansehen|Prüfen und freigeben/.test(b.textContent));if(!b)throw Error('Pruefknopf fehlt');b.click();return true})()");
    await cdp.waitFor("document.getElementById('review-dialog').open===true", 15000, 'Pruefdialog offen');
    await sleep(500);
    out.steps.dialog = await cdp.evaluate(`(()=>({
      text:document.getElementById('review-preview').textContent,
      manualDrawRequired:document.getElementById('review-preview').textContent.includes('manual_draw_required'),
      adoptDrawn:[...document.querySelectorAll('#review-preview button')].some(b=>b.textContent.includes('Gezogene Region prüfen')),
      confirmDisabled:document.getElementById('review-confirm').disabled,
      origin:document.getElementById('review-origin')?.dataset.origin||null,
      originText:document.getElementById('review-origin')?.textContent||'',
      buttons:[...document.querySelectorAll('#review-preview button')].map(b=>b.textContent)}))()`);
    await cdp.evaluate(closeDialog);
    await sleep(150);

    // 4) Pruefpfad bei Vorschlagsbox: er muss die Box ablehnen.
    await cdp.evaluate("(()=>{document.getElementById('editor-result').textContent='';return true})()");
    await cdp.evaluate("(()=>{document.getElementById('editor-region').click();return true})()");
    await sleep(600);
    out.steps.checkSuggestion = await cdp.evaluate(`(()=>({status:document.getElementById('editor-result').textContent,
      dialog:document.getElementById('review-dialog').open}))()`);
    await cdp.evaluate(restore);
    await sleep(150);

    // 5) Eigener Zeigerzug: erst das erzeugt eine pruefbare Region.
    await drag(cdp, [0.22, 0.20], [0.62, 0.48]);
    out.steps.drag = await cdp.evaluate(state);

    // 6) Derselbe Pruefpfad mit eigener Zeichnung: jetzt muss ein manual_box-POST entstehen.
    await cdp.evaluate(relax);
    await cdp.evaluate("(()=>{document.getElementById('review-preview').replaceChildren();document.getElementById('editor-region').click();return true})()");
    await cdp.waitFor("document.querySelector('#review-preview h3')!==null", 15000, 'Vorschau nach eigener Zeichnung');
    out.steps.checkDrawn = await cdp.evaluate(`(()=>({title:document.querySelector('#review-preview h3')?.textContent||'',
      text:document.getElementById('review-preview').textContent,
      confirmEnabled:!document.getElementById('review-confirm').disabled,
      origin:document.getElementById('review-origin')?.dataset.origin||null,
      originText:document.getElementById('review-origin')?.textContent||'',
      ownBox:manualBoxCandidate()}))()`);

    // 7) Offener Befund der Quellensuche muss in der Karte sichtbar sein (Seite 41).
    await cdp.send('Page.navigate', {url: `${URL_}/?review=${RUN}&page=41`});
    await cdp.waitFor('typeof prReady!=="undefined"&&prReady===true', 20000, 'Seite 41 bereit');
    await cdp.waitFor(`!!document.querySelector('.pr-card[data-id="d0007"]')`, 15000, 'Karte d0007');
    out.steps.openFinding = await cdp.evaluate(`(()=>{
      const card=document.querySelector('.pr-card[data-id="d0007"]');
      return {text:card.textContent,
        showsReason:card.textContent.includes('kein belegter Layoutausschnitt'),
        showsDraw:card.textContent.includes('eigene Zeichnung')}})()`);

    // 8) review_ui.html: map -> proposed, Bestaetigen (confirm) -> confirmed, Freigeben (approve)
    //    -> approved. Grundpflicht bei map/revoke; ohne Grund wird nichts gesendet.
    if (UI_) {
      // Zustand der Einheit so, wie die Anzeige ihn zeigt (Serverfeld, keine JS-Nachbildung).
      const uiState = `(()=>{const g=S.view.groups.find(x=>x.id==='${NODE}');
        const c=document.querySelector('[data-action="confirm"]'),a=document.querySelector('[data-action="approve"]'),
              r=document.querySelector('[data-action="revoke"]');
        return {state:g.state,gstate:document.getElementById('gstate')?.textContent||'',
          stateAttr:document.getElementById('gstate')?.dataset.state||null,
          confirmEnabled:!!c&&!c.disabled,approveEnabled:!!a&&!a.disabled,revokeEnabled:!!r&&!r.disabled,
          detailText:(document.getElementById('gdetail')?.textContent||'').slice(0,400)}})()`;
      const attest = `(()=>{const d=document.getElementById('dlg');
        const a=d.querySelector('input[aria-label="Actor"]');a.value='Chrome CDP';
        a.dispatchEvent(new Event('input',{bubbles:true}));
        const c=d.querySelector('input[type="checkbox"]');c.checked=true;
        c.dispatchEvent(new Event('change',{bubbles:true}));
        return !document.getElementById('dlgsend').disabled})()`;
      const cancel = "(()=>{const b=[...document.querySelectorAll('#dlg button')].find(x=>x.textContent==='Abbrechen');if(b)b.click();return true})()";

      await cdp.send('Page.navigate', {url: UI_});
      await cdp.waitFor('document.readyState==="complete"', 20000, 'review_ui geladen');
      await cdp.waitFor('typeof S!=="undefined"&&!!S.view', 20000, 'review_ui Zustand bereit');
      await cdp.evaluate(`loadPage(${JSON.stringify(PAGE)})`);
      await cdp.waitFor(`S.view&&S.page===${JSON.stringify(PAGE)}&&S.imgOk===true`, 20000, 'review_ui Seite geladen');
      await cdp.evaluate(`(()=>{const b=document.querySelector('.gi[data-group-id="${NODE}"]');if(!b)throw Error('Gruppe ${NODE} fehlt');b.click();return true})()`);
      await cdp.waitFor(`S.sel==="${NODE}"&&!!document.getElementById('gstate')`, 10000, 'Gruppe gewählt');
      out.steps.uiInitial = await cdp.evaluate(uiState);

      // Eigene Zeichnung auf dem Original – nur sie macht map moeglich.
      await drag(cdp, [0.18, 0.16], [0.62, 0.40], 'ov');
      out.steps.uiDrawn = await cdp.evaluate(`(()=>({drawBox:S.drawBox&&S.drawBox.slice(),
        mapEnabled:!document.getElementById('mapbtn').disabled}))()`);

      // Grundpflicht 1: map ohne Begruendung -> Senden gesperrt, kein POST.
      await cdp.evaluate("(()=>{document.getElementById('mapbtn').click();return true})()");
      await cdp.waitFor("!!document.getElementById('dlgsend')", 10000, 'map-Dialog offen');
      out.steps.uiMapNoReason = await cdp.evaluate(`(()=>{const s=document.getElementById('dlgsend');
        const disabled=s.disabled;s.click();return {disabledWithoutReason:disabled,stillDisabled:s.disabled,
          dialogOpen:document.getElementById('modal').classList.contains('open')}})()`);
      await cdp.evaluate(cancel);
      await sleep(150);

      // Mit Begruendung: derselbe Dialog, Senden wird erst dann freigeschaltet.
      await cdp.evaluate(`(()=>{const i=[...document.querySelectorAll('#gdetail input')]
        .find(x=>x.getAttribute('aria-label')==='Begründung für die Region');
        i.value='Chrome-Beleg: eigene Zeichnung am Original';i.dispatchEvent(new Event('input',{bubbles:true}));
        document.getElementById('mapbtn').click();return true})()`);
      await cdp.waitFor("!!document.getElementById('dlgreason')", 10000, 'map-Dialog mit Grund');
      out.steps.uiMapDialog = await cdp.evaluate(`(()=>({reason:document.getElementById('dlgreason').value,
        sendDisabledBeforeAttest:document.getElementById('dlgsend').disabled}))()`);
      out.steps.uiMapReady = await cdp.evaluate(attest);
      await cdp.evaluate("(()=>{document.getElementById('dlgsend').click();return true})()");
      await cdp.waitFor(`S.view.groups.find(g=>g.id==='${NODE}').state==='proposed'`, 20000, 'map -> proposed');
      out.steps.uiProposed = await cdp.evaluate(uiState);

      // Schritt 1: Bestaetigen ist KEINE Freigabe.
      await cdp.evaluate("(()=>{document.querySelector('[data-action=\"confirm\"]').click();return true})()");
      await cdp.waitFor("(document.getElementById('dlgtitle')?.textContent||'').includes('Schritt 1')", 10000, 'Bestätigungsdialog');
      out.steps.uiConfirmDialog = await cdp.evaluate(`(()=>({title:document.getElementById('dlgtitle').textContent,
        text:document.getElementById('dlg').textContent,state:document.getElementById('dlgstate')?.dataset.state||null}))()`);
      await cdp.evaluate(attest);
      await cdp.evaluate("(()=>{document.getElementById('dlgsend').click();return true})()");
      await cdp.waitFor(`S.view.groups.find(g=>g.id==='${NODE}').state==='confirmed'`, 20000, 'confirm -> confirmed');
      out.steps.uiConfirmed = await cdp.evaluate(uiState);

      // Schritt 2: erst jetzt ist Freigeben erlaubt.
      await cdp.evaluate("(()=>{document.querySelector('[data-action=\"approve\"]').click();return true})()");
      await cdp.waitFor("(document.getElementById('dlgtitle')?.textContent||'').includes('Schritt 2')", 10000, 'Freigabedialog');
      out.steps.uiApproveDialog = await cdp.evaluate(`(()=>({title:document.getElementById('dlgtitle').textContent,
        text:document.getElementById('dlg').textContent,state:document.getElementById('dlgstate')?.dataset.state||null}))()`);
      await cdp.evaluate(attest);
      await cdp.evaluate("(()=>{document.getElementById('dlgsend').click();return true})()");
      await cdp.waitFor(`S.view.groups.find(g=>g.id==='${NODE}').state==='approved'`, 20000, 'approve -> approved');
      out.steps.uiApproved = await cdp.evaluate(uiState);

      // Widerruf ohne Grund: Senden bleibt gesperrt; derselbe Payload wird vom Server abgelehnt.
      await cdp.evaluate("(()=>{document.querySelector('[data-action=\"revoke\"]').click();return true})()");
      await cdp.waitFor("!!document.getElementById('dlgreason')", 10000, 'Widerrufsdialog');
      out.steps.uiRevokeNoReason = await cdp.evaluate(`(()=>({reason:document.getElementById('dlgreason').value,
        sendDisabled:document.getElementById('dlgsend').disabled}))()`);
      out.steps.uiRevokeRejected = await cdp.evaluate(`(async()=>{const g=S.view.groups.find(x=>x.id==='${NODE}');
        const r=await fetch('/api/pages/${PAGE}/engine',{method:'POST',cache:'no-store',
          headers:{'Content-Type':'application/json','X-Review-Token':S.token},
          body:JSON.stringify({action:'revoke',group_id:g.id,revision:S.view.revision,snapshot:g.snapshot,
            receipt:g.receipt,displayed:g.members,actor:'Chrome CDP',human_confirmed:true})});
        const body=await r.text();return {status:r.status,body:body.slice(0,200)}})()`);
      out.steps.uiRevokeWithReason = await cdp.evaluate(`(()=>{const r=document.getElementById('dlgreason');
        r.value='Chrome-Beleg: Widerruf mit Grund zulässig';r.dispatchEvent(new Event('input',{bubbles:true}));
        return {disabledWithReasonBeforeAttest:document.getElementById('dlgsend').disabled}})()`);
      out.steps.uiRevokeReady = await cdp.evaluate(attest);
      out.steps.uiRevokeWithReason.sendEnabledWithReason = out.steps.uiRevokeReady;
      await cdp.evaluate("(()=>{[...document.querySelectorAll('#dlg button')].find(x=>x.textContent==='Abbrechen').click();return true})()");
      out.steps.uiFinal = await cdp.evaluate(uiState);
    }

    out.consoleErrors = cdp.events.filter(e => e.method === 'Runtime.exceptionThrown')
      .map(e => e.params.exceptionDetails.exception?.description || e.params.exceptionDetails.text);
    out.ok = true;
    console.log(JSON.stringify(out));
    process.exitCode = 0;
  } catch (e) {
    out.ok = false;
    out.error = e.message;
    if (cdp) {
      try {
        out.dump = await cdp.evaluate(`(()=>({href:location.href,ready:document.readyState,
          text:(document.body?.innerText||'').slice(0,1200),
          prReady:typeof prReady,status:document.getElementById('pr-status')?.textContent||'',
          note:document.getElementById('pr-progress')?.textContent||''}))()`);
      } catch (e2) { out.dump = 'dump fehlgeschlagen: ' + e2.message; }
      out.events = cdp.events.slice(-8).map(e => e.method);
    }
    console.log(JSON.stringify(out));
    process.exitCode = 1;
  } finally {
    child.kill();
    await sleep(200);
    try { fs.rmSync(profile, {recursive: true, force: true}); } catch (_) { /* Profil bleibt notfalls liegen */ }
  }
}

main();
