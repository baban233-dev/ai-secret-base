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
      hp_player: (gs.playerHp !== undefined ? gs.playerHp : undefined),
      hp_enemy: (gs.enemyHp !== undefined ? gs.enemyHp : undefined),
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
      if (s.playerHp !== undefined) { try { if (typeof playerHp !== 'undefined') playerHp = s.playerHp; } catch (e) {} }
      if (s.enemyHp !== undefined) { try { if (typeof enemyHp !== 'undefined') enemyHp = s.enemyHp; } catch (e) {} }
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
let drawRects = []; // every fillRect/drawImage call: {x,y,w,h,style}
let drawTexts = []; // every fillText call: {text,x,y} (2026-12-08 effect review)
let drawStrokes = []; // every strokeRect call: {x,y,w,h,style}
let curFill = null;
let curStroke = null;
const MUTANT = process.env.PROBE_MUTANT || '';
const ctxStub = new Proxy({}, { get: (t, k) => {
  if (k === 'drawImage') return (img, x, y, w, h) => { drawImageCalls++; drawRects.push({ x: x, y: y, w: w, h: h, style: 'image' }); if (img && img._src && String(img._src).indexOf('player.jpg') >= 0) playerImgDraws++; };
  if (k === 'fillRect') return (x, y, w, h) => { fillRectCalls++; drawRects.push({ x: x, y: y, w: w, h: h, style: (MUTANT === 'draw_bg' ? '#111' : curFill) }); };
  if (k === 'fillText') return (text, x, y) => { if (MUTANT === 'ui_freeze') return; drawTexts.push({ text: String(text), x: x, y: y }); };
  if (k === 'strokeRect') return (x, y, w, h) => { drawStrokes.push({ x: x, y: y, w: w, h: h, style: curStroke }); };
  if (k === 'measureText') return () => ({ width: 10 });
  if (k === 'createLinearGradient' || k === 'createRadialGradient') return () => ({ addColorStop: () => {} });
  if (k === 'getImageData') return () => ({ data: [] });
  return () => {};
}, set: (t, k, v) => { if (k === 'fillStyle') curFill = v; if (k === 'strokeStyle') curStroke = v; return true; } });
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

let _mutBase = null, _mutFrozen = null;
function applyMutant() {
  if (!MUTANT) return;
  try {
    const st = global.__probe.getState();
    if (MUTANT === 'nan_items' && (st.items || []).length) {
      global.__probe.setState({ items: st.items.map(o => ({ x: o.x, y: NaN, w: o.w, h: o.h, alive: true })) });
    } else if (MUTANT === 'no_spawn') {
      global.__probe.setState({ items: [] });
    } else if (MUTANT === 'no_damage') {
      // Phase 3: damage / win-lose negation. Baseline is captured at
      // the first post-setup call; score / gameOver / kills / HP are
      // restored after every step, so no hit can ever change them.
      if (!_mutBase) _mutBase = { score: st.score, kills: st.kills, hp_player: st.hp_player, hp_enemy: st.hp_enemy };
      const back = { score: _mutBase.score, gameOver: false };
      if (_mutBase.kills !== undefined) back.kills = _mutBase.kills;
      if (_mutBase.hp_player !== undefined) back.playerHp = _mutBase.hp_player;
      if (_mutBase.hp_enemy !== undefined) back.enemyHp = _mutBase.hp_enemy;
      global.__probe.setState(back);
    } else if (MUTANT === 'freeze_enemies') {
      // Phase 3: opponent update freeze. Enemy positions are pinned
      // to where they were when first seen after the setup.
      if (!_mutFrozen) _mutFrozen = (st.enemies || []).map(o => ({ x: o.x, y: o.y }));
      if ((st.enemies || []).length && _mutFrozen.length) {
        global.__probe.setState({ enemies: st.enemies.map((o, i) => ({ x: (_mutFrozen[i] || o).x, y: (_mutFrozen[i] || o).y, w: o.w, h: o.h, alive: o.alive, hp: o.hp })) });
      }
    }
  } catch (e) {}
}
function step(frames) {
  for (let i = 0; i < frames; i++) {
    if (!rafCb) break;
    const cb = rafCb; rafCb = null; simTime += 16.7; cb(simTime);
  }
  applyMutant();
}
function aliveCount(st) { return (st.enemies || []).filter(e => e && e.alive !== false).length; }

let passed = 0;
function firePointer(type, x, y) {
  if (MUTANT === 'no_input') return; // Phase 3: input handler disconnect
  const ev = { clientX: x, clientY: y, preventDefault: () => {}, touches: [] };
  (listeners[type] || []).slice().forEach(f => { try { f(ev); } catch (e) {} });
}
function fireKey(type, code) {
  if (MUTANT === 'no_input') return; // Phase 3: input handler disconnect
  const ev = { code: code, key: code, preventDefault: () => {} };
  for (const lst of ['win:' + type, 'doc:' + type, type]) {
    (listeners[lst] || []).slice().forEach(f => { try { f(ev); } catch (e) {} });
  }
}
function applyActions(actions) {
  for (const a of (actions || [])) {
    if (a.type === 'pointerdown' || a.type === 'pointermove' || a.type === 'pointerup') firePointer(a.type, a.x, a.y);
    else if (a.type === 'keydown' || a.type === 'keyup') fireKey(a.type, a.code);
  }
}
// Timed actions (2026-12-08): an action may carry `at_frame: N`; it is
// fired just before frame N (0-based) of the step run instead of all at
// once up front. This lets a probe act *after* an in-game event (e.g.
// pick up an item first, then measure how the ship answers the finger).
function stepTimed(frames, actions) {
  const timed = (actions || []).filter(a => a && a.at_frame !== undefined);
  if (!timed.length) { step(frames); return; }
  for (let i = 0; i < frames; i++) {
    for (const a of timed) if (a.at_frame === i) {
      if (a.type === 'keydown' || a.type === 'keyup') fireKey(a.type, a.code);
      else firePointer(a.type, a.x, a.y);
    }
    step(1);
  }
}
function _validList(arr) {
  return (arr || []).every(o => o && isFinite(o.x) && isFinite(o.y) &&
    o.x >= -80 && o.x <= 560 && o.y >= -80 && o.y <= 880);
}
function _drawnFor(arr) {
  // a small (non-background) rect with finite coords overlapping the object
  return (arr || []).some(o => o && drawRects.some(r =>
    isFinite(r.x) && isFinite(r.y) && isFinite(r.w) && isFinite(r.h) &&
    Math.abs(r.w) <= 90 && Math.abs(r.h) <= 90 &&
    r.style !== '#111' && r.style !== '#333' &&
    r.x < o.x + (o.w || 0) && r.x + r.w > o.x && r.y < o.y + (o.h || 0) && r.y + r.h > o.y));
}
function snapshot() {
  const st = global.__probe.getState();
  const boss = (st.enemies || []).find(e => e && (e.boss === true || (e.w !== undefined && e.w >= 90)));
  const pl = st.player;
  const shieldFrame = !!(pl && drawStrokes.some(r =>
    isFinite(r.x) && isFinite(r.y) && isFinite(r.w) && isFinite(r.h) &&
    r.x < pl.x + (pl.w || 0) && r.x + r.w > pl.x && r.y < pl.y + (pl.h || 0) && r.y + r.h > pl.y));
  let drawArea = 0; for (const r of drawRects) drawArea += Math.abs((r.w || 0) * (r.h || 0));
  let barW = null;
  for (const r of drawRects) {
    if (isFinite(r.w) && isFinite(r.h) && r.h >= 6 && r.h <= 30 && r.w >= 30) barW = (barW === null ? r.w : Math.max(barW, r.w));
  }
  return { score: st.score, gameOver: st.gameOver, enemies_alive: aliveCount(st),
           hp_player: (st.hp_player !== undefined ? st.hp_player : null),
           hp_enemy: (st.hp_enemy !== undefined ? st.hp_enemy : null),
           fill_texts: [...new Set(drawTexts.map(t => t.text))],
           draw_sig: drawRects.length + ':' + drawArea + ':' + drawTexts.length,
           bar_w: barW,
           shield_frame: shieldFrame,
           items_list: st.items || [], bullets_list: st.bullets || [],
           missiles_list: st.missiles || [], enemies_list: st.enemies || [],
           items_valid: _validList(st.items), bullets_valid: _validList(st.bullets),
           missiles_valid: _validList(st.missiles), enemies_valid: _validList(st.enemies),
           items_drawn: _drawnFor(st.items), bullets_drawn: _drawnFor(st.bullets),
           missiles_drawn: _drawnFor(st.missiles),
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
  if (ex.bullets_count_lte !== undefined && !(actual.bullets_count <= ex.bullets_count_lte)) ok = false;
  // Observable-difference expectations (2026-12-08 effect review): the
  // pass/fail of an effect is judged by what a player can see, never by
  // internal variable values alone.
  if (ex.text_present !== undefined && !(actual.fill_texts || []).includes(ex.text_present)) ok = false;
  if (ex.shield_frame_drawn !== undefined && actual.shield_frame !== ex.shield_frame_drawn) ok = false;
  if (ex.items_count !== undefined && actual.items_count !== ex.items_count) ok = false;
  if (ex.items_count_gte !== undefined && !(actual.items_count >= ex.items_count_gte)) ok = false;
  if (ex.kills !== undefined && actual.kills !== ex.kills) ok = false;
  if (ex.kills_gte !== undefined && !(actual.kills >= ex.kills_gte)) ok = false;
  if (ex.boss_present !== undefined && actual.boss_present !== ex.boss_present) ok = false;
  if (ex.boss_hp !== undefined && actual.boss_hp !== ex.boss_hp) ok = false;
  if (ex.boss_hp_lte !== undefined && !(actual.boss_hp !== null && actual.boss_hp <= ex.boss_hp_lte)) ok = false;
  if (ex.boss_hp_gte !== undefined && !(actual.boss_hp !== null && actual.boss_hp >= ex.boss_hp_gte)) ok = false;
  if (ex.draw_player_gte !== undefined && !(actual.draw_player >= ex.draw_player_gte)) ok = false;
  if (ex.items_valid !== undefined && actual.items_valid !== ex.items_valid) ok = false;
  if (ex.items_drawn !== undefined && actual.items_drawn !== ex.items_drawn) ok = false;
  if (ex.bullets_valid !== undefined && actual.bullets_valid !== ex.bullets_valid) ok = false;
  if (ex.bullets_drawn !== undefined && actual.bullets_drawn !== ex.bullets_drawn) ok = false;
  if (ex.missiles_valid !== undefined && actual.missiles_valid !== ex.missiles_valid) ok = false;
  if (ex.enemies_valid !== undefined && actual.enemies_valid !== ex.enemies_valid) ok = false;
  if (ex.shield !== undefined && actual.shield !== ex.shield) ok = false;
  // Phase 2 ledger expectations: judged against the before snapshot.
  if (ex.enemy_hp_lt_before !== undefined && ex.enemy_hp_lt_before) {
    if (!(before && before.hp_enemy !== null && actual.hp_enemy !== null && actual.hp_enemy < before.hp_enemy)) ok = false;
  }
  if (ex.player_hp_lt_before !== undefined && ex.player_hp_lt_before) {
    if (!(before && before.hp_player !== null && actual.hp_player !== null && actual.hp_player < before.hp_player)) ok = false;
  }
  if (ex.player_hp_eq_before !== undefined && ex.player_hp_eq_before) {
    if (!(before && before.hp_player !== null && actual.hp_player !== null && actual.hp_player === before.hp_player)) ok = false;
  }
  if (ex.text_changed !== undefined && ex.text_changed) {
    if (!before || JSON.stringify(before.fill_texts || []) === JSON.stringify(actual.fill_texts || [])) ok = false;
  }
  if (ex.draw_changed !== undefined && ex.draw_changed) {
    if (!before || (before.draw_sig === actual.draw_sig && JSON.stringify(before.fill_texts || []) === JSON.stringify(actual.fill_texts || []))) ok = false;
  }
  if (ex.bar_w_lt_before !== undefined && ex.bar_w_lt_before) {
    if (!(before && before.bar_w !== null && actual.bar_w !== null && actual.bar_w < before.bar_w)) ok = false;
  }
  if (ex.state_changed !== undefined && ex.state_changed) {
    if (!before) ok = false;
    else {
      const fields = ['score', 'gameOver', 'enemies_alive', 'enemies_count', 'bullets_count', 'missiles_count', 'items_count', 'kills', 'shield', 'shotLevel', 'speedVal', 'player_x', 'player_y', 'hp_player', 'hp_enemy', 'boss_hp', 'draw_sig'];
      let changed = fields.some(f => before[f] !== actual[f]);
      if (JSON.stringify(before.fill_texts || []) !== JSON.stringify(actual.fill_texts || [])) changed = true;
      if (!changed) ok = false;
    }
  }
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
for (const p of probes) {
  let actual = null, ok = false, err = '';
  var beforeSnap = null;
  try {
    drawRects = []; drawTexts = []; drawStrokes = []; fillRectCalls = 0; drawImageCalls = 0; playerImgDraws = 0;
    global.__probe.reset();
    step(1);
    if (p.setup) global.__probe.setState(p.setup);
    // Mutant sabotage must also land right after the setup: a probe that
    // places an item next to the player picks it up on frame 0, before
    // the first per-step sabotage would clear it (2026-12-08: the R6
    // per-type probes otherwise passed every item mutant untouched).
    if (MUTANT) applyMutant();
    if (global.__probeError) { err = global.__probeError; global.__probeError = null; }
    const before = snapshot();
    beforeSnap = before;
    applyActions((p.actions || []).filter(a => a.at_frame === undefined));
    if (p.stages && p.stages.length) {
      ok = true;
      var stageOks = [];
      for (const stage of p.stages) {
        if (stage.setup) global.__probe.setState(stage.setup);
        if (MUTANT) applyMutant();
        applyActions((stage.actions || []).filter(a => a.at_frame === undefined));
        stepTimed(stage.frames || 5, stage.actions);
        actual = snapshot();
        const sok = checkExpect(stage.expect || {}, actual, before); stageOks.push(sok ? 1 : 0); if (!sok) ok = false;
      }
    } else if (p.chain_pickup) {
      step(p.frames || 5);
      const st0 = global.__probe.getState();
      const it = (st0.items || [])[0];
      if (!it || !isFinite(it.x) || !isFinite(it.y)) {
        actual = snapshot(); ok = false;
      } else {
        global.__probe.setState({ player: { x: it.x, y: it.y } });
        step(p.chain_frames || 4);
        actual = snapshot();
        ok = checkExpect(p.expect || {}, actual, before);
      }
    } else {
      stepTimed(p.frames || 5, p.actions);
      actual = snapshot();
      ok = checkExpect(p.expect || {}, actual, before);
    }
  } catch (e) { err = String(e && e.message || e); ok = false; }
  if (ok) passed++;
  console.log(JSON.stringify({ rule_id: p.rule_id, ok: ok, expected: p.expect || {},
    actual: actual, before: beforeSnap, function: p.function || '-', error: err || undefined, stages: (typeof stageOks !== 'undefined' ? stageOks : undefined) }));
}
console.log((passed === probes.length ? 'PROBE_OK ' : 'PROBE_FAIL ') + passed + '/' + probes.length);
