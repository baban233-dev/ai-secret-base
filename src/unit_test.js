// Function-level unit test runner for secret-base games (no AI calls).
// Usage: node unit_test.js <spec.json>
// Spec: {
//   decls: "let playerHp = 10; ...",
//   state_vars: ["playerHp", ...],
//   functions: { name: "function name(...) { ... }", ... },
//   stub_names: ["draw", ...],
//   tests: [{ id, function, gamestate?, setup, args, frames,
//             input: { keys: {Code: true}, pointer: {x, y, down} } }]
// }
// Prints one "UNIT_RESULT {json}" line per test:
//   { id, ok_to_run, error, state, ret, draw_calls, stub_calls }
// Expectation judgement lives on the Python side (unit_stage.py).
const fs = require('fs');
const vm = require('vm');
const spec = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));

function makeCtx(counter) {
  const target = {};
  return new Proxy(target, {
    get(t, prop) {
      if (prop in t) return t[prop];
      if (prop === 'canvas') return {};
      if (typeof prop === 'string') {
        return function () { counter.calls++; return undefined; };
      }
      return undefined;
    },
    set(t, prop, v) { t[prop] = v; return true; }
  });
}

function runTest(test) {
  const drawCounter = { calls: 0 };
  const listeners = {};
  const canvasStub = { width: 480, height: 800, getContext: () => ctxObj, addEventListener: () => {}, style: {} };
  const ctxObj = makeCtx(drawCounter);
  const sandbox = {
    console: console,
    Math: Math, JSON: JSON, Array: Array, Object: Object, Number: Number,
    String: String, Boolean: Boolean, Set: Set, Map: Map, Promise: Promise,
    Error: Error, TypeError: TypeError, Date: Date, RegExp: RegExp,
    parseInt: parseInt, parseFloat: parseFloat, isNaN: isNaN, isFinite: isFinite,
    performance: { now: () => 0 },
    requestAnimationFrame: () => 1, cancelAnimationFrame: () => {},
    addEventListener: () => {}, removeEventListener: () => {},
    setInterval: () => 0, setTimeout: () => 0, clearInterval: () => {}, clearTimeout: () => {},
    localStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
    document: {
      getElementById: () => canvasStub,
      createElement: () => canvasStub,
      addEventListener: () => {}, body: {}
    },
    W: 480, H: 800,
    keys: {}, pointer: { down: false, x: 240, y: 400 },
    ctx: ctxObj, cvs: canvasStub,
    clamp: (v, a, b) => Math.max(a, Math.min(b, v)),
    rand: (a, b) => a + Math.random() * (b - a),
    hit: (a, b) => !!(a && b && a.x < b.x + (b.w || 0) && a.x + (a.w || 0) > b.x && a.y < b.y + (b.h || 0) && a.y + (a.h || 0) > b.y),
    consumeTap: () => false,
    onTap: () => {},
    __draw: drawCounter,
    __stubCalls: {}
  };
  sandbox.window = sandbox;
  sandbox.globalThis = sandbox;
  vm.createContext(sandbox);

  let src = '';
  src += spec.decls + '\n';
  for (const n of (spec.stub_names || [])) {
    if (spec.functions && Object.prototype.hasOwnProperty.call(spec.functions, n)) continue;
    src += 'function ' + n + '(){ globalThis.__stubCalls[' + JSON.stringify(n) + '] = (globalThis.__stubCalls[' + JSON.stringify(n) + '] || 0) + 1; return undefined; }\n';
  }
  for (const n of Object.keys(spec.functions || {})) {
    src += spec.functions[n] + '\n';
  }
  // driver
  const setup = test.setup || {};
  let drv = ';globalThis.__unit_out = (function(){\n';
  drv += 'var __out = { error: null, state: {}, ret: null, has_ret: false };\n';
  drv += 'try {\n';
  for (const k of Object.keys(setup)) {
    drv += '  ' + k + ' = ' + JSON.stringify(setup[k]) + ';\n';
  }
  const inp = test.input || {};
  if (inp.keys) {
    for (const code of Object.keys(inp.keys)) {
      drv += '  keys[' + JSON.stringify(code) + '] = ' + JSON.stringify(inp.keys[code]) + ';\n';
    }
  }
  if (inp.pointer) {
    const p = inp.pointer;
    if (p.x !== undefined) drv += '  pointer.x = ' + JSON.stringify(p.x) + ';\n';
    if (p.y !== undefined) drv += '  pointer.y = ' + JSON.stringify(p.y) + ';\n';
    if (p.down !== undefined) drv += '  pointer.down = ' + JSON.stringify(p.down) + ';\n';
  }
  const argsJson = JSON.stringify(test.args || []);
  const frames = Math.max(1, Math.min(300, test.frames || 1));
  if (test.gamestate) {
    drv += '  var __r = window.__gameState(); __out.ret = __r; __out.has_ret = true;\n';
  } else {
    drv += '  var __args = ' + argsJson + ';\n';
    drv += '  var __r2; for (var __i = 0; __i < ' + frames + '; __i++) { __r2 = ' + test.function + '.apply(null, __args); }\n';
    drv += '  if (__r2 !== undefined) { __out.ret = __r2; __out.has_ret = true; }\n';
  }
  drv += '} catch (e) { __out.error = String((e && e.message) || e); }\n';
  drv += 'try { __out.state = {';
  drv += (spec.state_vars || []).map(v =>
    JSON.stringify(v) + ': (typeof ' + v + " !== 'undefined' ? " + v + ' : null)').join(', ');
  drv += '}; } catch (e) {}\n';
  drv += 'return __out;\n})();\n';
  src += drv;

  let out;
  try {
    vm.runInContext(src, sandbox, { timeout: 5000 });
    out = sandbox.__unit_out || { error: 'no output' };
  } catch (e) {
    out = { error: 'LOAD ' + String((e && e.message) || e), state: {}, ret: null, has_ret: false };
  }
  function clean(v) {
    if (v === undefined) return null;
    try { return JSON.parse(JSON.stringify(v)); } catch (e) { return String(v); }
  }
  console.log('UNIT_RESULT ' + JSON.stringify({
    id: test.id, error: out.error || null,
    state: clean(out.state || {}),
    ret: clean(out.ret), has_ret: !!out.has_ret,
    draw_calls: drawCounter.calls,
    stub_calls: sandbox.__stubCalls || {}
  }));
}

for (const t of (spec.tests || [])) {
  try { runTest(t); }
  catch (e) {
    console.log('UNIT_RESULT ' + JSON.stringify({ id: t.id, error: 'RUNNER ' + String((e && e.message) || e), state: {}, ret: null, has_ret: false, draw_calls: 0, stub_calls: {} }));
  }
}
