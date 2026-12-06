'use strict';
/* Node-Tests fuer sciencepdf_v4/math-render.js (window.SPDFMath).
   Keine Abhaengigkeiten, kein Browser: ein minimaler DOM-Shim plus ein
   deterministischer Serialisierer bilden das HTML des Renderers ab.
   Aufruf:        node tests/js/math-render.test.js        -> Exit 0/1
   Goldens neu:   node tests/js/math-render.test.js --emit  -> JSON auf stdout
   Einzelfall:    node tests/js/math-render.test.js --case <name>   (Kindprozess) */

const path = require('path');
const { spawnSync } = require('child_process');

const REPO = path.resolve(__dirname, '..', '..');
const TARGET = path.join(REPO, 'src', 'sciencepdf', 'pipeline', 'v4', 'math-render.js');

/* ---------- minimaler DOM-Shim (nur was der Renderer benutzt) ---------- */
function mkNode(tag) {
  const node = {
    tagName: tag, nodeType: 1, className: '', children: [], attrs: {}, style: {},
    setAttribute(k, v) { this.attrs[String(k)] = String(v); },
    getAttribute(k) { return Object.prototype.hasOwnProperty.call(this.attrs, k) ? this.attrs[k] : null; },
    appendChild(c) { this.children.push(c); return c; },
    append(...cs) { for (const c of cs) this.children.push(c); },
    set textContent(v) { this._text = String(v); this.children.length = 0; },
    get textContent() {
      return this._text !== undefined ? this._text : this.children.map(c => c.textContent).join('');
    },
  };
  return node;
}
global.document = {
  createElement: t => mkNode(t),
  createElementNS: (ns, t) => mkNode(t),
  createTextNode: t => ({ nodeType: 3, textContent: String(t) }),
  createDocumentFragment: () => ({
    nodeType: 11, children: [],
    appendChild(c) { this.children.push(c); return c; },
    append(...cs) { for (const c of cs) this.children.push(c); },
    get textContent() { return this.children.map(c => c.textContent).join(''); },
  }),
  // bewusst ohne document.head: der MathJax-Loader muss sofort und still aufgeben.
};

/* ---------- deterministische Serialisierung ---------- */
function esc(s) { return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;'); }
function metas(node, out) {
  out = out || [];
  if (!node || node.nodeType === 3) return out;
  if (node.nodeType === 1) {
    out.push({ engine: node.getAttribute('data-math-engine'), source: node.getAttribute('data-math-source'), cls: node.className });
  }
  (node.children || []).forEach(c => metas(c, out));
  return out;
}
function findCls(node, cls) {
  if (!node || node.nodeType === 3) return null;
  if (node.nodeType === 1 && String(node.className).split(/\s+/).includes(cls)) return node;
  for (const c of node.children || []) { const hit = findCls(c, cls); if (hit) return hit; }
  return null;
}
function engines(root) {
  return metas(root).filter(m => m.engine);
}
function ser(node) {
  if (!node) return '';
  if (node.nodeType === 3) return esc(node.textContent);
  if (node.nodeType === 11) return node.children.map(ser).join('');
  const cls = node.className ? ' class="' + esc(node.className) + '"' : '';
  const styles = Object.keys(node.style).sort()
    .map(k => k.replace(/[A-Z]/g, c => '-' + c.toLowerCase()) + ':' + node.style[k]).join(';');
  const st = styles ? ' style="' + esc(styles) + '"' : '';
  const attrs = Object.keys(node.attrs).sort()
    .filter(k => !/^data-math-(engine|source)$/.test(k))   // Metadaten, siehe Bericht
    .map(k => ' ' + k + '="' + esc(node.attrs[k]) + '"').join('');
  const inner = (node._text !== undefined && node.children.length === 0)
    ? esc(node._text) : node.children.map(ser).join('');
  return '<' + node.tagName + cls + st + attrs + '>' + inner + '</' + node.tagName + '>';
}

const M = require(TARGET);
const D = (t) => ({ kind: 'display_math', text: t });
const P = (t) => ({ kind: 'paragraph', text: t });
const T = (t) => ({ kind: 'table', text: t });

/* ---------- Faelle mit eingefrorenem Golden ---------- */
const CASES = [
  ['frac', D('$$\\frac{a}{b}$$')],
  ['frac_nested', D('$$\\frac{x+1}{2n}$$')],
  ['sqrt', D('$$\\sqrt{x^2+1}$$')],
  ['sum', D('$$\\sum_{i=1}^{n} a_i$$')],
  ['int', D('$$\\int_0^1 f(x)\\,dx$$')],
  ['prod', D('$$\\prod_{k=1}^{m} k$$')],
  ['lim', D('$$\\lim_{n \\to \\infty} a_n$$')],
  ['sub_sup', D('$$x_1^2$$')],
  ['sup_sub', D('$$x^2+y_1$$')],
  ['deriv', D("$$f'(x) = 2x + 1$$")],
  ['deriv2', D("$$f''(x)$$")],
  ['mathcal', D('$$\\mathcal{A}\\mathcal{AB}$$')],
  ['substack', D('$$\\substack{a\\\\b}$$')],
  ['infer', D('$$\\infer{P \\to Q \\quad P}{Q}$$')],
  ['infer_label', D('$$\\infer{P \\to Q \\quad P}{Q}[modus ponens]$$')],
  ['array', D('$$\\begin{array}{c|c} a & b \\\\ \\hline c & d \\end{array}$$')],
  ['array_table', T('\\begin{array}{ll} a & b \\end{array}')],
  ['umlaut', D('$$\\text{für alle } x \\in A$$')],
  ['textbf', D('$$\\textbf{Hinweis: } \\mathrm{d}x$$')],
  ['operators', D('$$a \\cdot b \\times c \\div d \\pm e$$')],
  ['greek', D('$$\\alpha, \\beta, \\Gamma, \\Omega, \\infty, \\partial, \\nabla$$')],
  ['sets', D('$$x \\in A \\subset B \\cup C \\setminus D$$')],
  ['arrows', D('$$A \\Rightarrow B \\Leftrightarrow C \\to D$$')],
  ['operatorname', D('$$\\operatorname{rank}(A)$$')],
  ['overflow', D('$$\\overline{AB}$$')],
  ['binom', D('$$\\binom{n}{k}$$')],
  ['mathbb', D('$$\\mathbb{R}^n$$')],
  ['left_right_frac', D('$$\\left( \\frac{a}{b} \\right)$$')],
  ['text_umlaut_md', P('**Satz** (Umlaute: äöüß) und *kursiv*.')],
  ['mixed_inline', P('Sei $x_1$ und **fett**, dann $\\frac{a}{b}$.')],
  ['inline_plain', P('Einführung in die Analysis')],
  ['display_fallback_plain', { kind: 'display_math', text: 'Kein Formeltext' }],
];

/* Goldens erzeugt mit dem 1:1 aus q2f.html kopierten Renderer (vor dem Bugfix). */
const GOLDEN = {
  "frac": "<div class=\"dmath\"><div class=\"dmath\"><span class=\"math\"><span class=\"frac\"><span><span class=\"mvar\">a</span></span><span><span class=\"mvar\">b</span></span></span></span></div></div>",
  "frac_nested": "<div class=\"dmath\"><div class=\"dmath\"><span class=\"math\"><span class=\"frac\"><span><span class=\"mvar\">x</span>+1</span><span>2<span class=\"mvar\">n</span></span></span></span></div></div>",
  "sqrt": "<div class=\"dmath\"><div class=\"dmath\"><span class=\"math\"><span class=\"sqrt\"><span class=\"mvar\">x</span><sup>2</sup>+1</span></span></div></div>",
  "sum": "<div class=\"dmath\"><div class=\"dmath\"><span class=\"math\"><span class=\"mop\">\u2211</span><sub><span class=\"mvar\">i</span>=1</sub><sup><span class=\"mvar\">n</span></sup> <span class=\"mvar\">a</span><sub><span class=\"mvar\">i</span></sub></span></div></div>",
  "int": "<div class=\"dmath\"><div class=\"dmath\"><span class=\"math\"><span class=\"mop\">\u222b</span><sub>0</sub><sup>1</sup> <span class=\"mvar\">f</span>(<span class=\"mvar\">x</span>)<span class=\"mop\"> </span><span class=\"mvar\">d</span><span class=\"mvar\">x</span></span></div></div>",
  "prod": "<div class=\"dmath\"><div class=\"dmath\"><span class=\"math\"><span class=\"mop\">\u220f</span><sub><span class=\"mvar\">k</span>=1</sub><sup><span class=\"mvar\">m</span></sup> <span class=\"mvar\">k</span></span></div></div>",
  "lim": "<div class=\"dmath\"><div class=\"dmath\"><span class=\"math\"><span class=\"mop\">lim</span><sub><span class=\"mvar\">n</span> <span class=\"mop\">\u2192</span> <span class=\"mop\">\u221e</span></sub> <span class=\"mvar\">a</span><sub><span class=\"mvar\">n</span></sub></span></div></div>",
  "sub_sup": "<div class=\"dmath\"><div class=\"dmath\"><span class=\"math\"><span class=\"mvar\">x</span><sub>1</sub><sup>2</sup></span></div></div>",
  "sup_sub": "<div class=\"dmath\"><div class=\"dmath\"><span class=\"math\"><span class=\"mvar\">x</span><sup>2</sup>+<span class=\"mvar\">y</span><sub>1</sub></span></div></div>",
  "deriv": "<div class=\"dmath\"><div class=\"dmath\"><span class=\"math\"><span class=\"mvar\">f</span>'(<span class=\"mvar\">x</span>) = 2<span class=\"mvar\">x</span> + 1</span></div></div>",
  "deriv2": "<div class=\"dmath\"><div class=\"dmath\"><span class=\"math\"><span class=\"mvar\">f</span>''(<span class=\"mvar\">x</span>)</span></div></div>",
  "mathcal": "<div class=\"dmath\"><div class=\"dmath\"><span class=\"math\"><span class=\"math-script\">\ud835\udc9c</span><span class=\"math-script\">\ud835\udc9c\u212c</span></span></div></div>",
  "substack": "<div class=\"dmath\"><div class=\"dmath\"><span class=\"math\"><span class=\"math-stack\"><span class=\"math-stack-row\"><span class=\"mvar\">a</span></span><span class=\"math-stack-row\"><span class=\"mvar\">b</span></span></span></span></div></div>",
  "infer": "<div class=\"dmath\"><div class=\"dmath\"><span class=\"math bad\"><code>\\infer{P \\to Q \\quad P}{Q}</code><div class=\"unsup\">Nicht unterst\u00fctzter Befehl \u201e\\infer\u201c \u2013 Rohcode unver\u00e4ndert angezeigt.</div></span></div></div>",
  "infer_label": "<div class=\"dmath\"><div class=\"dmath\"><span class=\"math bad\"><code>\\infer{P \\to Q \\quad P}{Q}[modus ponens]</code><div class=\"unsup\">Nicht unterst\u00fctzter Befehl \u201e\\infer\u201c \u2013 Rohcode unver\u00e4ndert angezeigt.</div></span></div></div>",
  "array": "<div class=\"dmath\"><div class=\"dmath\"><div class=\"tblwrap\"><table class=\"mtable\"><tr><td style=\"text-align:center\"><span class=\"math\"><span class=\"mvar\">a</span></span></td><td style=\"border-left:2px solid var(--line-strong);text-align:center\"><span class=\"math\"><span class=\"mvar\">b</span></span></td></tr><tr class=\"hl\"><td style=\"text-align:center\"><span class=\"math\"><span class=\"mvar\">c</span></span></td><td style=\"border-left:2px solid var(--line-strong);text-align:center\"><span class=\"math\"><span class=\"mvar\">d</span></span></td></tr></table></div></div></div>",
  "array_table": "<div class=\"tblwrap\"><table class=\"mtable\"><tr><td style=\"text-align:left\"><span class=\"math\"><span class=\"mvar\">a</span></span></td><td style=\"text-align:left\"><span class=\"math\"><span class=\"mvar\">b</span></span></td></tr></table></div>",
  "umlaut": "<div class=\"dmath\"><div class=\"dmath\"><span class=\"math\"><span>f\u00fcr alle </span> <span class=\"mvar\">x</span> <span class=\"mop\">\u2208</span> <span class=\"mvar\">A</span></span></div></div>",
  "textbf": "<div class=\"dmath\"><div class=\"dmath\"><span class=\"math\"><span>Hinweis: </span> <span class=\"mop\">d</span><span class=\"mvar\">x</span></span></div></div>",
  "operators": "<div class=\"dmath\"><div class=\"dmath\"><span class=\"math\"><span class=\"mvar\">a</span> <span class=\"mop\">\u00b7</span> <span class=\"mvar\">b</span> <span class=\"mop\">\u00d7</span> <span class=\"mvar\">c</span> <span class=\"mop\">\u00f7</span> <span class=\"mvar\">d</span> <span class=\"mop\">\u00b1</span> <span class=\"mvar\">e</span></span></div></div>",
  "greek": "<div class=\"dmath\"><div class=\"dmath\"><span class=\"math\"><span class=\"mop\">\u03b1</span>, <span class=\"mop\">\u03b2</span>, <span class=\"mop\">\u0393</span>, <span class=\"mop\">\u03a9</span>, <span class=\"mop\">\u221e</span>, <span class=\"mop\">\u2202</span>, <span class=\"mop\">\u2207</span></span></div></div>",
  "sets": "<div class=\"dmath\"><div class=\"dmath\"><span class=\"math\"><span class=\"mvar\">x</span> <span class=\"mop\">\u2208</span> <span class=\"mvar\">A</span> <span class=\"mop\">\u2282</span> <span class=\"mvar\">B</span> <span class=\"mop\">\u222a</span> <span class=\"mvar\">C</span> <span class=\"mop\">\u2216</span> <span class=\"mvar\">D</span></span></div></div>",
  "arrows": "<div class=\"dmath\"><div class=\"dmath\"><span class=\"math\"><span class=\"mvar\">A</span> <span class=\"mop\">\u21d2</span> <span class=\"mvar\">B</span> <span class=\"mop\">\u21d4</span> <span class=\"mvar\">C</span> <span class=\"mop\">\u2192</span> <span class=\"mvar\">D</span></span></div></div>",
  "operatorname": "<div class=\"dmath\"><div class=\"dmath\"><span class=\"math\"><span class=\"mop\">rank</span>(<span class=\"mvar\">A</span>)</span></div></div>",
  "overflow": "<div class=\"dmath\"><div class=\"dmath\"><span class=\"math bad\"><code>\\overline{AB}</code><div class=\"unsup\">Nicht unterst\u00fctzter Befehl \u201e\\overline\u201c \u2013 Rohcode unver\u00e4ndert angezeigt.</div></span></div></div>",
  "binom": "<div class=\"dmath\"><div class=\"dmath\"><span class=\"math bad\"><code>\\binom{n}{k}</code><div class=\"unsup\">Nicht unterst\u00fctzter Befehl \u201e\\binom\u201c \u2013 Rohcode unver\u00e4ndert angezeigt.</div></span></div></div>",
  "mathbb": "<div class=\"dmath\"><div class=\"dmath\"><span class=\"math bad\"><code>\\mathbb{R}^n</code><div class=\"unsup\">Nicht unterst\u00fctzter Befehl \u201e\\mathbb\u201c \u2013 Rohcode unver\u00e4ndert angezeigt.</div></span></div></div>",
  "left_right_frac": "<div class=\"dmath\"><div class=\"dmath\"><span class=\"math\">( <span class=\"frac\"><span><span class=\"mvar\">a</span></span><span><span class=\"mvar\">b</span></span></span> )</span></div></div>",
  "text_umlaut_md": "<div><strong>Satz</strong> (Umlaute: \u00e4\u00f6\u00fc\u00df) und <em>kursiv</em>.</div>",
  "mixed_inline": "<div>Sei <span class=\"math\"><span class=\"mvar\">x</span><sub>1</sub></span> und <strong>fett</strong>, dann <span class=\"math\"><span class=\"frac\"><span><span class=\"mvar\">a</span></span><span><span class=\"mvar\">b</span></span></span></span>.</div>",
  "inline_plain": "<div>Einf\u00fchrung in die Analysis</div>",
  "display_fallback_plain": "<div class=\"dmath\">Kein Formeltext</div>",
};

/* ---------- needsMathJax-Matrix (F2: aus den Renderer-Faehigkeiten abgeleitet) ---------- */
const MJ_YES = ['\\mathbb{R}', '\\mathbb{R}^n', '\\binom{n}{k}', '\\begin{pmatrix}a\\end{pmatrix}',
  '\\begin{bmatrix}a\\end{bmatrix}', '\\overline{AB}', '\\underline{x}', '\\begin{aligned}a\\end{aligned}',
  '\\vec{v}', '\\hat{x}', '\\|x\\|', '\\dfrac{a}{b}', '\\tfrac{a}{b}'];
const MJ_NO = ['\\frac{a}{b}', '\\sqrt{x}', '\\sqrt[3]{x}', '\\sum_{i=1}^n', '\\int_0^1 f(x)\\,dx',
  '\\prod_{k=1}^m k', '\\lim_{n\\to\\infty} a_n', '\\operatorname{rank}(A)', 'x_1^2', "f'(x)", '\\mathcal{AB}',
  '\\text{Hinweis}', '\\mathrm{d}x', '\\alpha \\beta \\Gamma', '\\infer{a}{b}{r}', '\\infer{P \\to Q}{Q}',
  '\\substack{a\\\\b}', '\\begin{array}{cc}a&b\\end{array}', 'Einführung in die Analysis', '\\left( x \\right)',
  'a \\cdot b \\times c'];

/* ---------- Haenger-Faelle: nur im Kindprozess mit Zeitlimit ---------- */
const HANG = [
  ['brace', '$${ab}$$', 'ab'],
  ['brace_after_symbol', '$$x{ab}$$', 'xab'],
  ['brace_nested', '$${a{b}c}$$', 'abc'],
  ['brace_equation', '$$f(x)={ab}$$', 'f(x)=ab'],
];

let failures = 0;
function ok(name, cond, detail) {
  if (cond) { console.log('ok   ' + name); return true; }
  failures++; console.log('FAIL ' + name + (detail ? '\n     ' + String(detail).replace(/\n/g, '\n     ') : '')); return false;
}

/* ---------- Kindprozess: terminiert der Ausdruck unter 1 s? ---------- */
function childCase(name, src, expectedText) {
  const r = spawnSync(process.execPath, [__filename, '--case', name], { encoding: 'utf8', timeout: 1000 });
  if (r.signal || r.error) {
    return ok('terminiert ' + name + ' <1s', false, 'Zeitlimit/Grenze erreicht: ' + (r.signal || r.error.message));
  }
  const norm = (r.stdout || '').trim().split(/\r?\n/).pop();
  const good = r.status === 0 && norm === expectedText;
  return ok('terminiert ' + name + ' <1s', good, 'status=' + r.status + ' text=' + JSON.stringify(norm) + ' erwartet=' + JSON.stringify(expectedText));
}

function runChild(name) {
  const k = HANG.find(h => h[0] === name);
  if (!k) { console.error('unbekannter Fall ' + name); process.exit(2); }
  const out = M.render(D(k[1]));
  process.stdout.write(out.textContent);
  process.exit(0);
}

function main() {
  const argv = process.argv.slice(2);
  if (argv[0] === '--case') return runChild(argv[1]);

  ok('math-render.js exportiert render', typeof M.render === 'function');
  ok('SPDFMath global gesetzt', typeof (global.SPDFMath || {}).render === 'function');
  ok('needsMathJax exportiert', typeof M.needsMathJax === 'function');
  ok('engineOf exportiert', typeof M.engineOf === 'function');

  for (const [name, node] of CASES) {
    const html = ser(M.render(node));
    if (argv[0] === '--emit') { console.log(JSON.stringify([name, html])); continue; }
    const want = GOLDEN[name];
    ok('golden ' + name, typeof want === 'string' && want === html,
      typeof want === 'string' ? 'erwartet ' + want + '\nbekommen ' + html : 'kein Golden hinterlegt');
  }
  if (argv[0] === '--emit') return;

  for (const s of MJ_YES) ok('needsMathJax ja: ' + s, M.needsMathJax(s) === true, 'engine=' + M.engineOf(s));
  for (const s of MJ_NO) ok('needsMathJax nein: ' + s, M.needsMathJax(s) === false, 'engine=' + M.engineOf(s));
  ok('engineOf(\\frac)=native', M.engineOf('\\frac{a}{b}') === 'native');
  ok('engineOf(\\mathbb)=mathjax', M.engineOf('\\mathbb{R}') === 'mathjax');
  ok('engineOf(infer)=native', M.engineOf('\\infer{P}{Q}') === 'native');

  // Ableitungen/Geometrie: kein MathJax, natives Markup bleibt unveraendert.
  for (const [n, src] of [['infer', '$$\\infer{P \\to Q \\quad P}{Q}$$'], ['array', '$$\\begin{array}{l} a \\end{array}$$']]) {
    const root = M.render(D(src));
    const math = findCls(root, 'math') || findCls(root, 'tblwrap');
    ok('ableitung nativ ' + n,
      !!math && math.getAttribute('data-math-engine') === 'native'
      && metas(root).every(m => m.engine !== 'mathjax' && m.engine !== 'fallback'), JSON.stringify(metas(root)));
  }
  const forcedRoot = M.render(D('$$\\frac{a}{b}$$'), { engine: 'native' });
  const forcedMath = findCls(forcedRoot, 'math');
  ok('engine:native erzwingt nativ',
    !!forcedMath && forcedMath.getAttribute('data-math-engine') === 'native'
    && metas(forcedRoot).every(m => m.engine !== 'mathjax' && m.engine !== 'fallback'), JSON.stringify(metas(forcedRoot)));
  ok('engine:native haelt Markup', /class="math"/.test(ser(forcedRoot)), ser(forcedRoot));

  // Extraktionsfehler werden sichtbar markiert, nicht verschluckt.
  for (const bad of ['$$$$', '$${}$$', '$$ $ $$']) {
    const root = M.render({ kind: 'display_math', text: bad });
    const html = ser(root);
    ok('unrenderable ' + JSON.stringify(bad),
      root.getAttribute('data-math-source') === 'unrenderable' && root.getAttribute('data-math-engine') === 'native', html);
    ok('unrenderable sichtbar ' + JSON.stringify(bad), html.includes(esc(bad)), html);
    ok('unrenderable markiert ' + JSON.stringify(bad), /class="[^"]*unrenderable/.test(html), html);
  }
  const deg = M.render(P('Kosten $ $ hier'));
  const degSpan = findCls(deg, 'math');
  ok('inline verstuemmelt sichtbar',
    !!degSpan && degSpan.getAttribute('data-math-source') === 'unrenderable' && ser(degSpan).includes('$ $'), ser(deg));

  const normal = findCls(M.render(D('$$\\mathbb{R}$$')), 'math');
  ok('data-math-source=ok', !!normal && normal.getAttribute('data-math-source') === 'ok', normal && ser(normal));
  ok('engine fallback ohne head', !!normal && normal.getAttribute('data-math-engine') === 'fallback', normal && ser(normal));

  // F1: engine:'native' muss den GESAMTEN Baum nativ halten, auch in Array-Zellen.
  for (const src of ['$$\\begin{array}{cc}\\frac{a}{b}&c\\end{array}$$',
    '$$f(x)=\\begin{array}{cc}a&b\\end{array}$$',
    '$$\\begin{array}{cc}\\mathbb{R}&\\binom{n}{k}\\end{array}$$']) {
    const forced = M.render(D(src), { engine: 'native' });
    const list = engines(forced);
    ok('F1 array erzwungen nativ ' + src, list.length > 0 && list.every(e => e.engine === 'native'), JSON.stringify(list));
    const plain = M.render(D(src));
    const list2 = engines(plain);
    ok('F1 Array-Zellen bleiben nativ ' + src, list2.length > 0 && list2.every(e => e.engine === 'native'), JSON.stringify(list2));
  }
  // F1 Gegenprobe: ausserhalb von Arrays darf Standardmathe weiter zu MathJax.
  const nonArray = engines(M.render(D('$$\\mathbb{R}$$')));
  ok('F1 Nicht-Array darf mathjax', nonArray.some(e => e.engine === 'fallback') && !nonArray.some(e => e.engine === 'native'),
    JSON.stringify(nonArray));

  // F2: echte Ableitungsform (3 Argumente) rendert nativ und fehlerfrei.
  const infer3 = M.render(D('$$\\infer{P \\to Q \\quad P}{Q}{modus ponens}$$'));
  const inferHtml = ser(infer3);
  ok('F2 infer 3-arg nativ', engines(infer3).length > 0 && engines(infer3).every(e => e.engine === 'native'), JSON.stringify(engines(infer3)));
  ok('F2 infer 3-arg ohne mathErr', !/class="math bad"/.test(inferHtml) && !/unsup/.test(inferHtml), inferHtml);
  ok('F2 infer 3-arg Struktur', /math-inference/.test(inferHtml) && /math-rule-label/.test(inferHtml), inferHtml);
  // F2 Beleg: \\vec/\\hat sind nativ NICHT darstellbar (deshalb MathJax, nicht "bekannt").
  const vecNative = ser(M.render(D('$$\\vec{v}$$'), { engine: 'native' }));
  ok('F2 vec nativ nicht darstellbar', /class="math bad"/.test(vecNative), vecNative);
  ok('F2 vec geht an mathjax', M.needsMathJax('\\vec{v}') === true && M.needsMathJax('\\hat{x}') === true);

  // F3: Extraktionsproblem nur bei leerem/klammer-only Rohtext.
  for (const src of ['=', '+', '\\quad', 'a=b', '\\,', '\\frac{a}{b}']) {
    const span = findCls(M.render(P('$' + src + '$')), 'math');
    ok('F3 ok ' + JSON.stringify(src), !!span && span.getAttribute('data-math-source') === 'ok', span && ser(span));
  }
  for (const bad of ['$$$$', '$$ $ $$', '$${}$$']) {
    const root = M.render({ kind: 'display_math', text: bad });
    ok('F3 unrenderable ' + JSON.stringify(bad), root.getAttribute('data-math-source') === 'unrenderable', ser(root));
  }
  const inlineBlank = findCls(M.render(P('Kosten $ $ hier')), 'math');
  ok('F3 inline leer unrenderable', !!inlineBlank && inlineBlank.getAttribute('data-math-source') === 'unrenderable');

  // F4a: Tabellenknoten tragen Engine/Quelle wie Array-Knoten.
  const tblNode = M.render(T('\\begin{array}{ll} a & b \\end{array}'));
  ok('F4a Tabelle engine/source',
    tblNode.getAttribute('data-math-engine') === 'native' && tblNode.getAttribute('data-math-source') === 'ok',
    JSON.stringify(metas(tblNode)));

  // G1: ein Fehler im Renderer darf die Unit nicht sprengen (kein Throw nach aussen).
  for (const [label, text] of [['backslash', '$$x\\$$'], ['deep_braces', '$$' + '{'.repeat(4000) + '$$']]) {
    let root = null, err = null;
    try { root = M.render({ kind: 'display_math', text: text }); } catch (e) { err = e.name + ': ' + e.message; }
    ok('G1 kein Throw ' + label, err === null, err);
    if (root) ok('G1 unrenderable ' + label, metas(root).some(m => m.source === 'unrenderable'), ser(root).slice(0, 240));
    if (root) ok('G1 Rohcode sichtbar ' + label, ser(root).indexOf('raw-math') >= 0, ser(root).slice(0, 240));
    if (root) ok('G1 Rohtext vollstaendig ' + label, ser(root).indexOf(text) >= 0, ser(root).slice(0, 160));
  }
  // G1: eine fehlerhafte Array-Zelle sprengt die Tabelle nicht.
  const badCell = M.render(D('$$\\begin{array}{cc}x\\&c\\end{array}$$'));
  ok('G1 Tabelle mit Fehlerzelle rendert', !!findCls(badCell, 'mtable') && !!findCls(badCell, 'unrenderable'), ser(badCell).slice(0, 300));
  ok('G1 Fehlerzelle markiert', metas(badCell).some(m => m.source === 'unrenderable' && /unrenderable/.test(String(m.cls))), JSON.stringify(metas(badCell)));

  // G2: Tabellenquelle spiegelt mathErr/unrenderable im Inhalt.
  const cleanTbl = M.render(T('\\begin{array}{cc}a&b\\end{array}'));
  ok('G2 saubere Tabelle ok', cleanTbl.getAttribute('data-math-source') === 'ok', JSON.stringify(metas(cleanTbl)));
  const unknownTbl = M.render(T('\\begin{array}{cc}\\mathbb{R}&b\\end{array}'));
  ok('G2 unbekannter Befehl unrenderable', unknownTbl.getAttribute('data-math-source') === 'unrenderable', JSON.stringify(metas(unknownTbl)));
  ok('G2 Tabelle bleibt engine native', unknownTbl.getAttribute('data-math-engine') === 'native');

  for (const [name, src, expected] of HANG) childCase(name, src, expected);

  console.log(failures ? '\n' + failures + ' Fehlschlag/Fehlschlaege' : '\nalle Pruefungen bestanden');
  process.exit(failures ? 1 : 0);
}

if (require.main === module) main();
module.exports = { ser, GOLDEN, CASES };
