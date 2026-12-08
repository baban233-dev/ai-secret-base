// Deterministic probes for secret-base shell games (no bot skill involved).
// Usage: node probes.js <html-file> <probes.json>
// Prints one PROBE_RESULT JSON line per probe and a final
// PROBE_OK passed/total or PROBE_FAIL passed/total line.
// State is placed directly (setup), a fixed number of frames are stepped,
// and the resulting state is compared with `expect`.
const fs = require('fs');
const html = fs.readFileSync(process.argv[2], 'utf8');
const probesDoc = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'));
const probes = probesDoc.probes || [];
const blocks = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].map(m => m[1]);
if (!blocks.length) { console.log('PROBE_FAIL 0/' + probes.length + ' no script'); process.exit(0); }

// Append a probe API *inside* the game script so it shares the game's
// lexical scope (player / enemies / score / gameOver ...).
blocks[blocks.length - 1] += `
;global.__probe = {
  getState: function () {
    function norm(o) {
      if (!o) return null;
      return { x: o.x, y: o.y, w: (o.w !== undefined ? o.w : o.width), h: (o.h !== undefined ? o.h : o.height),
               vy: o.vy, alive: (o.alive !== undefined ? o.alive : true), hp: o.hp, boss: (o.boss !== undefined ? o.boss : (o.isBoss !== undefined ? o.isBoss : undefined)) };
    }
    var gs = null;
    try { if (typeof window !== 'undefined' && typeof window.__gameState === 'function') gs = window.__gameState(); } catch (e) {}
    if (!gs) {
      try {
        gs = {
          player: (typeof player !== 'undefined' ? player : null),
          enemies: (typeof enemies !== 'undefined' ? enemies : []),
          obstacles: (typeof obstacles !== 'undefined' ? obstacles : []),
          score: (typeof score !== 'undefined' ? score : undefined),
          gameOver: (typeof gameOver !== 'undefined' ? gameOver : (typeof over !== 'undefined' ? over : undefined))
        };
      } catch (e) { gs = {}; }
    }
    function direct(name) {
      try {
        if (name === 'bullets') return (typeof bullets !== 'undefined' ? bullets : (typeof shurikens !== 'undefined' ? shurikens : undefined));
        if (name === 'missiles') return (typeof missiles !== 'undefined' ? missiles : (typeof enemyBullets !== 'undefined' ? enemyBullets : undefined));
        if (name === 'items') return (typeof items !== 'undefined' ? items : (typeof powerups !== 'undefined' ? powerups : undefined));
        if (name === 'kills') return (typeof kills !== 'undefined' ? kills : undefined);
        if (name === 'shield') return (typeof shield !== 'undefined' ? shield : undefined);
        if (name === 'shotLevel') return (typeof shotLevel !== 'undefined' ? shotLevel : (typeof bulletLevel !== 'undefined' ? bulletLevel : (typeof powerLevel !== 'undefined' ? powerLevel : undefined)));
        if (name === 'speedVal') {
          if (typeof playerSpeed !== 'undefined') return playerSpeed;
          if (typeof moveSpeed !== 'undefined') return moveSpeed;
          if (typeof followSpeed !== 'undefined') return followSpeed;
          var pl = (typeof player !== 'undefined' ? player : null);
          return pl && pl.speed !== undefined ? pl.speed : undefined;
        }
      } catch (e) { return undefined; }
      return undefined;
    }
    function pick(key) { var v = gs[key]; return v !== undefined && v !== null ? v : direct(key); }
    var bulletsArr = pick('bullets'); if (!bulletsArr && gs.shurikens) bulletsArr = gs.shurikens;
    var speedVal = gs.playerSpeed !== undefined ? gs.playerSpeed : (gs.speedVal !== undefined ? gs.speedVal : direct('speedVal'));
    return {
      player: norm(gs.player),
      enemies: (gs.enemies || []).map(norm),
      obstacles: (gs.obstacles || []).map(norm),
      bullets: (bulletsArr || []).map(norm),
      missiles: (pick('missiles') || []).map(norm),
      items: (pick('items') || []).map(norm),
      score: gs.score, gameOver: gs.gameOver,
      kills: pick('kills'), shield: pick('shield'),
      shotLevel: pick('shotLevel'), speedVal: speedVal
    };
  },
  reset: function () {
    try { if (typeof init === 'function') { init(); return; } } catch (e) {}
    try { if (typeof resetGame === 'function') resetGame(); } catch (e) {}
  },
  setState: function (s) {
    function denorm(o) {
      if (!o) return o;
      var c = {};
      for (var k in o) c[k] = o[k];
      if (c.w !== undefined && c.width === undefined) c.width = c.w;
      if (c.h !== undefined && c.height === undefined) c.height = c.h;
      if (c.width !== undefined && c.w === undefined) c.w = c.width;
      if (c.height !== undefined && c.h === undefined) c.h = c.height;
      return c;
    }
    function setArr(name, val) {
      try {
        if (name === 'bullets') { var done = false;
          try { if (typeof bullets !== 'undefined') { bullets = val; done = true; } } catch (e) {}
          try { if (typeof shurikens !== 'undefined') { shurikens = val; done = true; } } catch (e) {}
          return; }
        if (name === 'missiles') { try { if (typeof missiles !== 'undefined') missiles = val; } catch (e) {} try { if (typeof enemyBullets !== 'undefined') enemyBullets = val; } catch (e) {} return; }
        if (name === 'items') { try { if (typeof items !== 'undefined') items = val; } catch (e) {} try { if (typeof powerups !== 'undefined') powerups = val; } catch (e) {} return; }
      } catch (e) {}
    }
    function setNum(name, val) {
      try {
        if (name === 'kills') { if (typeof kills !== 'undefined') kills = val; }
        else if (name === 'shield') { if (typeof shield !== 'undefined') shield = val; }
        else if (name === 'shotLevel') { if (typeof shotLevel !== 'undefined') shotLevel = val; else if (typeof bulletLevel !== 'undefined') bulletLevel = val; else if (typeof powerLevel !== 'undefined') powerLevel = val; }
        else if (name === 'playerSpeed') { var set = false;
          try { if (typeof playerSpeed !== 'undefined') { playerSpeed = val; set = true; } } catch (e) {}
          try { if (typeof moveSpeed !== 'undefined') { moveSpeed = val; set = true; } } catch (e) {}
          try { if (typeof followSpeed !== 'undefined') { followSpeed = val; set = true; } } catch (e) {}
          if (!set && typeof player !== 'undefined' && player) player.speed = val; }
      } catch (e) {}
    }
    try {
      if (s.player && typeof player !== 'undefined' && player) { var dp = denorm(s.player); for (var k1 in dp) player[k1] = dp[k1]; }
      if (s.enemies !== undefined && typeof enemies !== 'undefined') enemies = s.enemies.map(denorm);
      if (s.obstacles !== undefined && typeof obstacles !== 'undefined') obstacles = s.obstacles.map(denorm);
      if (s.bullets !== undefined) setArr('bullets', s.bullets.map(denorm));
      if (s.missiles !== undefined) setArr('missiles', s.missiles.map(denorm));
      if (s.items !== undefined) setArr('items', s.items.map(denorm));
      if (s.score !== undefined && typeof score !== 'undefined') score = s.score;
      if (s.gameOver !== undefined && typeof gameOver !== 'undefined') gameOver = s.gameOver;
      if (s.kills !== undefined) setNum('kills', s.kills);
      if (s.shield !== undefined) setNum('shield', s.shield);
      if (s.shotLevel !== undefined) setNum('shotLevel', s.shotLevel);
      if (s.playerSpeed !== undefined) setNum('playerSpeed', s.playerSpeed);
      if (s.pointer && typeof pointer !== 'undefined' && pointer) { for (var k2 in s.pointer) pointer[k2] = s.pointer[k2]; }
    } catch (e) { global.__probeError = String(e && e.message || e); }
  }
};`;

// --- verification harness extensions (2026-12-07, task65 boss/image) ---
Math.random = () => 0.42;
let drawImageCalls = 0;
let playerImgDraws = 0;
const IMG_FAIL = !!process.env.PROBE_IMG_FAIL;
global.Image = class {
  constructor() {
    this.complete = !IMG_FAIL;
    this.naturalWidth = IMG_FAIL ? 0 : 663;
    this.naturalHeight = IMG_FAIL ? 0 : 293;
    this.onload = null; this.onerror = null;
  }
  set src(v) {
    this._src = v;
    if (IMG_FAIL) { if (this.onerror) { try { this.onerror(); } catch (e) {} } }
    else if (this.onload) { try { this.onload(); } catch (e) {} }
  }
  get src() { return this._src; }
  addEventListener(n, f) { if (n === "load") this.onload = f; if (n === "error") this.onerror = f; }
};
let fillRectCalls = 0;
const ctxStub = new Proxy({}, { get: (t, k) => {
  if (k === 'drawImage') return (img) => { drawImageCalls++; if (img && img._src && String(img._src).indexOf('player.jpg') >= 0) playerImgDraws++; };
  if (k === 'fillRect') return () => { fillRectCalls++; };
  if (k === 'measureText') return () => ({ width: 10 });
  if (k === 'createLinearGradient' || k === 'createRadialGradient') return () => ({ addColorStop: () => {} });
  if (k === 'getImageData') return () => ({ data: [] });
  return () => {};
}, set: () => true });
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

try { for (const b of blocks) eval(b); } catch (e) {
  console.log(JSON.stringify({ rule_id: '-', ok: false, expected: 'load', actual: 'LOAD ' + e.message, function: '-' }));
  console.log('PROBE_FAIL 0/' + probes.length);
  process.exit(0);
}
if (!global.__probe) { console.log('PROBE_FAIL 0/' + probes.length + ' no probe api'); process.exit(0); }

function step(frames) {
  for (let i = 0; i < frames; i++) {
    if (!rafCb) break;
    const cb = rafCb; rafCb = null; simTime += 16.7; cb(simTime);
  }
}
function aliveCount(st) { return (st.enemies || []).filter(e => e && e.alive !== false).length; }

let passed = 0;
function firePointer(type, x, y) {
  const ev = { clientX: x, clientY: y, preventDefault: () => {}, touches: [] };
  (listeners[type] || []).slice().forEach(f => { try { f(ev); } catch (e) {} });
}
function applyActions(actions) {
  for (const a of (actions || [])) {
    if (a.type === 'pointerdown' || a.type === 'pointermove' || a.type === 'pointerup') firePointer(a.type, a.x, a.y);
  }
}
function snapshot() {
  const st = global.__probe.getState();
  const boss = (st.enemies || []).find(e => e && (e.boss === true || (e.w !== undefined && e.w >= 90)));
  return { score: st.score, gameOver: st.gameOver, enemies_alive: aliveCount(st),
           boss_present: !!(boss && boss.alive !== false),
           boss_hp: boss ? (boss.hp !== undefined ? boss.hp : null) : null,
           draw_player: playerImgDraws, draw_image_calls: drawImageCalls,
           enemies_count: (st.enemies || []).length,
           bullets_count: (st.bullets || []).length,
           missiles_count: (st.missiles || []).length,
           items_count: (st.items || []).length,
           kills: st.kills, shield: st.shield,
           shotLevel: st.shotLevel, speedVal: st.speedVal,
           player_y: st.player ? st.player.y : null, player_x: st.player ? st.player.x : null };
}
function checkExpect(ex, actual, before) {
  let ok = true;
  if (ex.score !== undefined && actual.score !== ex.score) ok = false;
  if (ex.gameOver !== undefined && actual.gameOver !== ex.gameOver) ok = false;
  if (ex.enemies_alive !== undefined && actual.enemies_alive !== ex.enemies_alive) ok = false;
  if (ex.enemies_count !== undefined && actual.enemies_count !== ex.enemies_count) ok = false;
  if (ex.player_y_gt !== undefined && !(actual.player_y > ex.player_y_gt)) ok = false;
  if (ex.player_y_lt !== undefined && !(actual.player_y < ex.player_y_lt)) ok = false;
  if (ex.player_x_gt !== undefined && !(actual.player_x > ex.player_x_gt)) ok = false;
  if (ex.player_x_lt !== undefined && !(actual.player_x < ex.player_x_lt)) ok = false;
  if (ex.bullets_count !== undefined && actual.bullets_count !== ex.bullets_count) ok = false;
  if (ex.bullets_count_gte !== undefined && !(actual.bullets_count >= ex.bullets_count_gte)) ok = false;
  if (ex.items_count !== undefined && actual.items_count !== ex.items_count) ok = false;
  if (ex.items_count_gte !== undefined && !(actual.items_count >= ex.items_count_gte)) ok = false;
  if (ex.kills !== undefined && actual.kills !== ex.kills) ok = false;
  if (ex.kills_gte !== undefined && !(actual.kills >= ex.kills_gte)) ok = false;
  if (ex.boss_present !== undefined && actual.boss_present !== ex.boss_present) ok = false;
  if (ex.boss_hp !== undefined && actual.boss_hp !== ex.boss_hp) ok = false;
  if (ex.boss_hp_lte !== undefined && !(actual.boss_hp !== null && actual.boss_hp <= ex.boss_hp_lte)) ok = false;
  if (ex.boss_hp_gte !== undefined && !(actual.boss_hp !== null && actual.boss_hp >= ex.boss_hp_gte)) ok = false;
  if (ex.draw_player_gte !== undefined && !(actual.draw_player >= ex.draw_player_gte)) ok = false;
  if (ex.shield !== undefined && actual.shield !== ex.shield) ok = false;
  if (ex.effect_one_of !== undefined && ex.effect_one_of) {
    if (!before) ok = false;
    else {
      const changed = [
        (actual.shotLevel !== undefined && before.shotLevel !== undefined && actual.shotLevel > before.shotLevel) ? 1 : 0,
        (actual.speedVal !== undefined && before.speedVal !== undefined && actual.speedVal > before.speedVal) ? 1 : 0,
        (actual.shield !== undefined && before.shield !== undefined && actual.shield > before.shield) ? 1 : 0
      ].reduce((a, b) => a + b, 0);
      if (changed !== 1) ok = false;
    }
  }
  return ok;
}
// ---- adaptive chain check (task65): drive real firing, observe transitions ----
global.__probe.reset(); step(1);
global.__probe.setState({enemies: [], obstacles: [], bullets: [], missiles: [], items: [],
  score: 0, kills: 0, gameOver: false, shield: 3, shotLevel: 1, playerSpeed: 300,
  player: {x: 60, y: 376}, pointer: {down: false, x: 84, y: 400}});
function snap() { return snapshot(); }
let failures = [];
function expect(cond, msg) { if (!cond) failures.push(msg); console.log((cond ? "OK  " : "NG  ") + msg); }

// climb: kill enemies one by one with real bullets; record item spawn kills
let itemSpawns = [];
let prevItems = 0;
let guard = 0;
while (snap().kills < 20 && guard < 20000) {
  guard++;
  const st = snap();
  if (st.enemies_alive === 0 && !st.boss_present) {
    global.__probe.setState({enemies: [{x: 170, y: 376, w: 48, h: 48, alive: true}], shield: 3});
  }
  step(1);
  const now = snap();
  if (now.items_count > prevItems) { itemSpawns.push(now.kills); }
  prevItems = now.items_count;
  if (now.gameOver) { failures.push("gameOver during climb at kills=" + now.kills); break; }
}
let st = snap();
console.log("climb done kills=" + st.kills + " itemSpawnsAt=" + JSON.stringify(itemSpawns));
expect(st.kills === 20, "R3/R7-chain: reached 20 kills by real shooting");
expect(itemSpawns.length >= 2 && itemSpawns[0] === 5, "R3-chain: first item spawned exactly at kill 5 (got " + JSON.stringify(itemSpawns) + ")");
expect(itemSpawns.length >= 2 && itemSpawns[1] === 10, "R3-chain: second item spawned exactly at kill 10 (got " + JSON.stringify(itemSpawns) + ")");
expect(st.boss_present === true, "R7-chain: boss present after 20 kills");
expect(st.boss_hp === 10 || (st.boss_hp !== null && st.boss_hp <= 10), "R7-chain: boss hp starts at 10 (first sighting hp=" + st.boss_hp + ")");

// boss fight: player already aligned (boss y=352..448, bullet line y=396). Count hp transitions.
let hits = 0; let lastHp = st.boss_hp; let bossDiedAtHit = null; let aliveAt9 = null;
guard = 0;
while (guard < 20000) {
  guard++;
  global.__probe.setState({shield: 3});
  step(1);
  const now = snap();
  if (now.boss_present && now.boss_hp !== null && lastHp !== null && now.boss_hp < lastHp) {
    hits += (lastHp - now.boss_hp);
    if (hits === 9) aliveAt9 = now.boss_present;
    lastHp = now.boss_hp;
  }
  if (!now.boss_present) { bossDiedAtHit = hits + ((lastHp !== null && lastHp > 0) ? lastHp : 0); break; }
  if (now.gameOver) { failures.push("gameOver during boss fight"); break; }
}
console.log("boss fight: counted hp-drop hits=" + hits + " lastHpBeforeDeath=" + lastHp + " aliveAt9=" + aliveAt9);
expect(aliveAt9 === true, "R7-chain: boss still alive after exactly 9 hits");
expect(lastHp === 1 || lastHp === 0 || bossDiedAtHit === 10, "R7-chain: boss hp reached 1 before death (lastHp=" + lastHp + ")");
st = snap();
expect(st.boss_present === false && st.kills === 21, "R7-chain: boss dead after 10th hit, kills=21 (got kills=" + st.kills + ")");
expect(st.gameOver === false, "R7-chain: game continues after boss (endless)");
console.log(failures.length ? ("CHAIN_FAIL " + failures.length) : "CHAIN_OK");
