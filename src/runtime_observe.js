// Runtime observation for secret-base shell games (Phase 4, 2026-12-08).
// No real browser exists on this host (no chromium / playwright /
// puppeteer), so this script reuses the probes.js-style harness: it
// loads the game, lets it run idle, fires a sequence of pointer inputs
// at the game's control areas, then lets it run again to watch for
// autonomous opponent behaviour. "Screenshot difference" is replaced
// by a draw-call signature (rects/texts actually drawn), and console
// output / errors are recorded. The result is reported separately
// from deterministic probes as runtime_observation.
// Usage: node runtime_observe.js <html-file> [config-json-file]
// Prints one OBSERVE_RESULT <json> line.
const fs = require('fs');
const realLog = console.log.bind(console); // global.console is replaced below to capture game logs
const html = fs.readFileSync(process.argv[2], 'utf8');
let cfg = { idle_frames: 180, settle_frames: 30, autonomy_frames: 300,
            inputs: [ {type:'tap', x:75, y:735}, {type:'tap', x:185, y:735},
                      {type:'tap', x:295, y:735}, {type:'tap', x:30, y:560},
                      {type:'tap', x:450, y:560},
                      {type:'slide', x:240, y:400, dx:0, dy:-120} ] };
if (process.argv[3]) { try { cfg = Object.assign(cfg, JSON.parse(fs.readFileSync(process.argv[3], 'utf8'))); } catch (e) {} }
const blocks = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].map(m => m[1]);
if (!blocks.length) { realLog('OBSERVE_RESULT ' + JSON.stringify({ status: 'error', error: 'no script' })); process.exit(0); }
blocks[blocks.length - 1] += `
;global.__probe = {
  getState: function () {
    var gs = null;
    try { if (typeof window !== 'undefined' && typeof window.__gameState === 'function') gs = window.__gameState(); } catch (e) {}
    if (!gs) { try { gs = { player: (typeof player !== 'undefined' ? player : null),
      enemies: (typeof enemies !== 'undefined' ? enemies : []),
      score: (typeof score !== 'undefined' ? score : undefined),
      gameOver: (typeof gameOver !== 'undefined' ? gameOver : undefined) }; } catch (e) { gs = {}; } }
    function n(o) { return o ? { x: o.x, y: o.y, hp: o.hp, alive: o.alive } : null; }
    return { player: n(gs.player), enemies: (gs.enemies || []).map(n),
             score: gs.score, gameOver: gs.gameOver,
             playerHp: gs.playerHp, enemyHp: gs.enemyHp,
             kills: gs.kills, shield: gs.shield,
             bullets: (gs.bullets || []).length, missiles: (gs.missiles || []).length,
             items: (gs.items || []).length };
  },
  reset: function () { try { if (typeof init === 'function') init(); } catch (e) {} }
};`;
Math.random = () => 0.42;
global.Image = class { constructor() { this.complete = true; this.naturalWidth = 663; this.naturalHeight = 293; }
  set src(v) { this._src = v; if (this.onload) { try { this.onload(); } catch (e) {} } } get src() { return this._src; }
  addEventListener(n, f) { if (n === 'load') this.onload = f; } };
let drawRects = [], drawTexts = [];
let curFill = null;
const consoleLog = [];
global.console = { log: (...a) => consoleLog.push('log: ' + a.join(' ')),
                   error: (...a) => consoleLog.push('error: ' + a.join(' ')),
                   warn: (...a) => consoleLog.push('warn: ' + a.join(' ')) };
const ctxStub = new Proxy({}, { get: (t, k) => {
  if (k === 'drawImage') return (img, x, y, w, h) => { drawRects.push({ x, y, w, h, style: 'image' }); };
  if (k === 'fillRect') return (x, y, w, h) => { drawRects.push({ x, y, w, h, style: curFill }); };
  if (k === 'fillText') return (text, x, y) => { drawTexts.push({ text: String(text), x, y }); };
  if (k === 'measureText') return () => ({ width: 10 });
  if (k === 'createLinearGradient' || k === 'createRadialGradient') return () => ({ addColorStop: () => {} });
  if (k === 'getImageData') return () => ({ data: [] });
  return () => {};
}, set: (t, k, v) => { if (k === 'fillStyle') curFill = v; return true; } });
const listeners = {};
const mkEl = () => ({ addEventListener: (n, f) => { (listeners[n] = listeners[n] || []).push(f); }, style: {}, width: 480, height: 800, textContent: '', getContext: () => ctxStub, getBoundingClientRect: () => ({ left: 0, top: 0, width: 480, height: 800 }) });
const canvasEl = mkEl();
global.document = { getElementById: () => canvasEl, querySelector: () => canvasEl, querySelectorAll: () => [], addEventListener: (n, f) => { (listeners['doc:' + n] = listeners['doc:' + n] || []).push(f); }, createElement: () => mkEl(), body: mkEl() };
global.window = { addEventListener: (n, f) => { (listeners['win:' + n] = listeners['win:' + n] || []).push(f); }, innerWidth: 480, innerHeight: 800 };
global.innerWidth = 480; global.innerHeight = 800;
global.addEventListener = global.window.addEventListener;
global.removeEventListener = () => {};
let simTime = 0;
global.performance = { now: () => simTime };
let rafCb = null;
global.requestAnimationFrame = (f) => { rafCb = f; return 1; };
global.cancelAnimationFrame = () => {};
global.localStorage = { getItem: () => null, setItem: () => {}, removeItem: () => {} };
global.setInterval = () => 0;
const errors = [];
try { for (const b of blocks) eval(b); } catch (e) {
  realLog('OBSERVE_RESULT ' + JSON.stringify({ status: 'error', error: 'LOAD ' + e.message, console_log: consoleLog }));
  process.exit(0);
}
function step(frames) {
  for (let i = 0; i < frames; i++) {
    if (!rafCb) break;
    const cb = rafCb; rafCb = null; simTime += 16.7;
    try { cb(simTime); } catch (e) { errors.push(String(e && e.message || e)); break; }
  }
}
function fire(type, x, y) {
  const ev = { clientX: x, clientY: y, preventDefault: () => {}, touches: [] };
  (listeners[type] || []).slice().forEach(f => { try { f(ev); } catch (e) { errors.push(String(e && e.message || e)); } });
}
function snap() {
  let st = null;
  try { st = global.__probe.getState(); } catch (e) {}
  let area = 0; for (const r of drawRects) area += Math.abs((r.w || 0) * (r.h || 0));
  return { state: st, texts: [...new Set(drawTexts.map(t => t.text))],
           draw_sig: drawRects.length + ':' + area + ':' + drawTexts.length,
           draw_calls: drawRects.length + drawTexts.length };
}
function diff(a, b) {
  const changed = [];
  if (!a || !b) return changed;
  const sa = JSON.stringify(a.state), sb = JSON.stringify(b.state);
  if (sa !== sb) changed.push('state');
  if (JSON.stringify(a.texts) !== JSON.stringify(b.texts)) changed.push('texts');
  if (a.draw_sig !== b.draw_sig) changed.push('draw');
  return changed;
}
try { if (global.__probe) global.__probe.reset(); } catch (e) {}
step(1);
const s0 = snap();
step(cfg.idle_frames);
const s1 = snap();
for (const inp of cfg.inputs) {
  if (inp.type === 'tap') { fire('pointerdown', inp.x, inp.y); step(3); fire('pointerup', inp.x, inp.y); }
  else if (inp.type === 'hold') { fire('pointerdown', inp.x, inp.y); step(inp.frames || 60); fire('pointerup', inp.x, inp.y); }
  else if (inp.type === 'slide') { fire('pointerdown', inp.x, inp.y); step(3); fire('pointermove', inp.x + (inp.dx || 0), inp.y + (inp.dy || 0)); step(3); fire('pointerup', inp.x + (inp.dx || 0), inp.y + (inp.dy || 0)); }
  else if (inp.type === 'key') { const ev = { code: inp.code, key: inp.code, preventDefault: () => {} };
    (listeners['win:keydown'] || []).forEach(f => { try { f(ev); } catch (e) {} }); step(inp.frames || 10);
    (listeners['win:keyup'] || []).forEach(f => { try { f(ev); } catch (e) {} }); }
  step(cfg.settle_frames);
}
const s2 = snap();
step(cfg.autonomy_frames);
const s3 = snap();
const inputDiff = diff(s1, s2);
const autonomyDiff = diff(s2, s3);
// Draw-call counts fluctuate with idle animation, so a section only
// counts as a real response when the game state or the drawn texts
// changed; a draw-only difference is recorded but not a pass.
const meaningful = (d) => d.includes('state') || d.includes('texts');
const result = {
  status: meaningful(inputDiff) ? 'pass' : 'fail',
  engine: 'probes-harness (no real browser on this host)',
  real_browser: false,
  note: '実ブラウザ観測は未導入（chromium/playwright/puppeteer が無いため）。描画呼び出しの差分で画面変化を代替観測した。',
  sections: {
    idle: { changed: diff(s0, s1) },
    input_response: { changed: inputDiff, ok: meaningful(inputDiff) },
    opponent_autonomy: { changed: autonomyDiff, ok: meaningful(autonomyDiff) }
  },
  before_input: s1, after_input: s2, after_autonomy: s3,
  console_errors: errors, console_log: consoleLog.slice(0, 20)
};
realLog('OBSERVE_RESULT ' + JSON.stringify(result));
