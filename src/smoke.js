// AI SECRET BASE: artifact smoke test (headless, DOM/canvas stubs)
// usage: node smoke.js <html-file>  -> prints SMOKE_OK or SMOKE_FAIL: ...
const fs = require('fs');
const html = fs.readFileSync(process.argv[2], 'utf8');
const blocks = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].map(x => x[1]);
if (!blocks.length) { console.log('SMOKE_FAIL: no script block'); process.exit(0); }
let fillRectCalls = 0;
const ctxStub = new Proxy({}, { get: (t, k) => {
  if (k === 'fillRect') return () => { fillRectCalls++; };
  if (k === 'measureText') return () => ({ width: 10 });
  if (k === 'createLinearGradient' || k === 'createRadialGradient') return () => ({ addColorStop: () => {} });
  if (k === 'getImageData') return () => ({ data: [] });
  return () => {};
}, set: () => true });
const canvasStub = { width: 480, height: 640, getContext: () => ctxStub, addEventListener: () => {}, style: {}, getBoundingClientRect: () => ({ left: 0, top: 0, width: 480, height: 640 }) };
const elStub = () => ({ addEventListener: () => {}, style: {}, textContent: '', innerText: '', width: 480, height: 640, getContext: () => ctxStub, getBoundingClientRect: () => ({ left: 0, top: 0, width: 100, height: 100 }) });
global.document = { getElementById: () => elStub(), querySelector: () => elStub(), querySelectorAll: () => [], addEventListener: () => {}, createElement: () => elStub(), body: elStub() };
// getElementById('canvas') 系は canvas スタブを返すよう差し替え
const _el = global.document.getElementById;
global.document.getElementById = (id) => { const e = _el(id); e.getContext = () => ctxStub; e.width = 480; e.height = 640; return e; };
global.window = { addEventListener: () => {}, innerWidth: 480, innerHeight: 640 };
global.innerWidth = 480; global.innerHeight = 640;
global.addEventListener = () => {};
global.removeEventListener = () => {};
let rafCb = null;
global.requestAnimationFrame = (cb) => { rafCb = cb; return 1; };
global.cancelAnimationFrame = () => {};
global.localStorage = { getItem: () => null, setItem: () => {}, removeItem: () => {} };
global.setInterval = () => 0; // ループ系は RAF 側で検証する
try {
  for (const b of blocks) eval(b);
} catch (e) {
  console.log('SMOKE_FAIL: LOAD ' + e.constructor.name + ': ' + e.message);
  process.exit(0);
}
if (typeof global.window.onload === 'function') {
  try { global.window.onload(); } catch (e) {
    console.log('SMOKE_FAIL: ONLOAD ' + e.constructor.name + ': ' + e.message);
    process.exit(0);
  }
}
let frames = 0;
try {
  for (let i = 0; i < 90 && rafCb; i++) { const cb = rafCb; rafCb = null; cb(16.7 * (i + 1)); frames++; }
} catch (e) {
  console.log('SMOKE_FAIL: RUNTIME(frame ' + (frames + 1) + ') ' + e.constructor.name + ': ' + e.message);
  process.exit(0);
}
if (html.includes('requestAnimationFrame') && frames === 0) {
  console.log('SMOKE_FAIL: RUNTIME loop never ran (requestAnimationFrame registered no frame)');
  process.exit(0);
}
console.log('SMOKE_OK frames=' + frames + ' fillRect=' + fillRectCalls);
