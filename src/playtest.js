// Automated playtest for secret-base shell games.
// Usage: node playtest.js <html-file>
// Prints PLAYTEST_OK / PLAYTEST_FAIL: <reason> plus a METRICS line.
const fs = require('fs');
const html = fs.readFileSync(process.argv[2], 'utf8');
const blocks = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].map(m => m[1]);
if (!blocks.length) { console.log('PLAYTEST_FAIL: no script'); process.exit(0); }
blocks[blocks.length - 1] += `
;global.__state = () => {
  const g = (n) => { try { return eval(n); } catch (e) { return undefined; } };
  return {
    player: g('player'), enemies: g('enemies'), obstacles: g('obstacles'),
    shurikens: g('shurikens'), shots: g('shots'), bullets: g('bullets'),
    score: g('score'), gameOver: g('gameOver'), over: g('over')
  };
};`;
let fillRectCalls = 0, arcCalls = 0;
const ctxStub = new Proxy({}, { get: (t, k) => {
  if (k === 'arc') return (x, y, r, a0, a1) => { arcCalls++; if (typeof a0 === 'number' && typeof a1 === 'number') frameArcs.push({ x: x, y: y, mid: Math.round((((a0 + a1) / 2) % (Math.PI * 2)) * 2) / 2 }); };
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
function fire(name, ev) { (listeners[name] || []).forEach(f => { try { f(ev); } catch (e) {} }); }
function pointerEv(x, y) { return { preventDefault: () => {}, clientX: x, clientY: y }; }
function tap(x, y) { fire('pointerdown', pointerEv(x, y)); fire('pointerup', pointerEv(x, y)); }
function key(code, down) { fire('keydown', { code, preventDefault: () => {} }); if (!down) fire('keyup', { code, preventDefault: () => {} }); }

try { for (const b of blocks) eval(b); } catch (e) { console.log('PLAYTEST_FAIL: LOAD ' + e.constructor.name + ': ' + e.message); process.exit(0); }
if (typeof global.__state !== 'function') { console.log('PLAYTEST_FAIL: no state probe'); process.exit(0); }

const S = () => global.__state();
let frames = 0, maxObstacles = 0, obstacleBirths = 0, lastObstacleSet = new Set();
let maxShotSpeed = 0, shotPrev = new Map();
let attackAttempts = 0, attackSuccess = false, closeTime = 0, nanFound = false, restarts = 0;
let prevScore = 0, prevEnemyCount = 0, pendingCheck = null, overFrames = 0;
let holdReleaseAt = 0;
let arcFrames = 0, swingRun = 0, maxSwingRun = 0, swingSeen = false;
let prevSwing = null, sameSwingRun = 0, maxSameSwingRun = 0, stuckSwingValue = 0;
const arcMids = [], faceDirs = new Set();
let frameArcs = [];
const DT = 16.7, TOTAL = 3600; // 60 seconds
function trackShots(arr, dt) {
  if (!Array.isArray(arr)) return;
  const seen = new Set();
  for (const s of arr) {
    if (!s || typeof s.x !== 'number') continue;
    seen.add(s);
    if (shotPrev.has(s)) {
      const p = shotPrev.get(s);
      const d = Math.hypot(s.x - p.x, s.y - p.y);
      const v = d / (dt / 1000);
      if (v > maxShotSpeed && d < 400) maxShotSpeed = v;
    }
    shotPrev.set(s, { x: s.x, y: s.y });
  }
  for (const k of [...shotPrev.keys()]) if (!seen.has(k)) shotPrev.delete(k);
}
function checkNaN(arr) {
  if (!Array.isArray(arr)) return;
  for (const o of arr) if (o && (Number.isNaN(o.x) || Number.isNaN(o.y))) nanFound = true;
}
try {
  while (frames < TOTAL) {
    if (!rafCb) break;
    const f = rafCb; rafCb = null; simTime += DT; f(simTime); frames++;
    const st = S();
    const P = st.player, E = Array.isArray(st.enemies) ? st.enemies : [], O = Array.isArray(st.obstacles) ? st.obstacles : [];
    if (arcCalls > 0) arcFrames++;
    arcCalls = 0;
    if (P && typeof P.swingT === 'number' && P.swingT > 0) {
      for (const a of frameArcs) { const dx = a.x - P.x, dy = a.y - P.y; if (dx * dx + dy * dy <= 25) arcMids.push(a.mid); }
    }
    frameArcs = [];
    if (P && typeof P.swingT === 'number') {
      swingSeen = true;
      if (P.swingT > 0) { swingRun++; if (swingRun > maxSwingRun) maxSwingRun = swingRun; } else swingRun = 0;
      if (P.swingT > 0 && prevSwing === P.swingT) { sameSwingRun++; if (sameSwingRun > maxSameSwingRun) { maxSameSwingRun = sameSwingRun; stuckSwingValue = P.swingT; } } else sameSwingRun = 0;
      prevSwing = P.swingT;
    }
    if (P && typeof P.face === 'number') faceDirs.add(Math.round(((P.face % (Math.PI * 2)) * 2)) / 2);
    const shots = st.shurikens || st.shots || st.bullets || [];
    if (O.length > maxObstacles) maxObstacles = O.length;
    const nowSet = new Set(O);
    for (const o of nowSet) if (!lastObstacleSet.has(o)) obstacleBirths++;
    lastObstacleSet = nowSet;
    trackShots(shots, DT); checkNaN(E); checkNaN(O); checkNaN(shots);
    if (P && Number.isNaN(P.x)) nanFound = true;
    const isOver = st.gameOver === true || st.over === true;
    if (isOver) overFrames++;
    if (holdReleaseAt && frames >= holdReleaseAt) { fire('pointerup', pointerEv(240, 400)); holdReleaseAt = 0; }
    if (isOver) { tap(240, 400); holdReleaseAt = 0; restarts++; continue; }
    if (!P) continue;
    const pc = { x: P.x + (P.w || 0) / 2, y: P.y + (P.h || 0) / 2 };
    // find nearest enemy
    let near = null, nd = 1e9;
    for (const e of E) { const d = Math.hypot(e.x - P.x, e.y - P.y); if (d < nd) { nd = d; near = e; } }
    if (near && nd < 140) {
      closeTime += DT;
      if (frames % 6 === 0) {
        const sBefore = typeof st.score === 'number' ? st.score : 0;
        const eBefore = E.length;
        // press toward the enemy and HOLD: tap = attack/jump, holding = keep moving toward it (platformers)
        fire('pointerdown', pointerEv(Math.round(near.x + (near.w || 0) / 2), Math.round(near.y + (near.h || 0) / 2)));
        holdReleaseAt = frames + 20;
        key('Space', true); key('Space', false);
        attackAttempts++;
        // success is evaluated over the next 40 frames: score up, a tracked enemy
        // vanishing mid-screen, or its alive/active flag flipping off (walking off
        // an edge does NOT count as a kill)
        const tracked = new Map();
        for (const e of E) tracked.set(e, { x: e.x, y: e.y, alive: e.alive, active: e.active });
        pendingCheck = { sBefore, tracked, until: frames + 40 };
      }
    } else if (near) {
      fire('pointerdown', pointerEv(Math.round(near.x + (near.w || 0) / 2), Math.round(near.y + (near.h || 0) / 2)));
    } else if (frames % 120 === 0) {
      fire('pointerdown', pointerEv(240, 300));
    }
    if (pendingCheck) {
      const sNow = typeof st.score === 'number' ? st.score : 0;
      let killed = sNow > pendingCheck.sBefore;
      if (!killed) {
        for (const [e, last] of pendingCheck.tracked) {
          if (E.includes(e)) {
            if ((e.alive === false && last.alive !== false) || (e.active === false && last.active !== false)) { killed = true; break; }
            last.x = e.x; last.y = e.y; last.alive = e.alive; last.active = e.active;
          } else if (last.x > -50 && last.x < 530 && last.y > -50 && last.y < 850) { killed = true; break; }
        }
      }
      if (killed) { attackSuccess = true; pendingCheck = null; }
      else if (frames > pendingCheck.until) pendingCheck = null;
    }
    prevScore = typeof st.score === 'number' ? st.score : prevScore;
    prevEnemyCount = E.length;
  }
} catch (e) {
  console.log('PLAYTEST_FAIL: RUNTIME(frame ' + frames + ') ' + e.constructor.name + ': ' + e.message);
  process.exit(0);
}
const obstacleRate = obstacleBirths / (frames * DT / 1000 || 1);
console.log('METRICS frames=' + frames + ' maxObstacles=' + maxObstacles + ' obstacleRate=' + obstacleRate.toFixed(2) + '/s maxShotSpeed=' + Math.round(maxShotSpeed) + 'px/s attackAttempts=' + attackAttempts + ' attackSuccess=' + attackSuccess + ' closeMs=' + Math.round(closeTime) + ' restarts=' + restarts + ' overFrames=' + overFrames + ' arcFrames=' + arcFrames + ' maxSwingRun=' + maxSwingRun + ' faceDirs=' + faceDirs.size + ' arcDirs=' + new Set(arcMids).size + ' fillRect=' + fillRectCalls);
if (frames < 3000) { console.log('PLAYTEST_FAIL: loop stopped early at frame ' + frames); process.exit(0); }
if (nanFound) { console.log('PLAYTEST_FAIL: NaN position detected'); process.exit(0); }
if (maxObstacles > 15) { console.log('PLAYTEST_FAIL: too many obstacles on field (' + maxObstacles + ')'); process.exit(0); }
if (obstacleRate > 3.5) { console.log('PLAYTEST_FAIL: obstacle spawn rate too high (' + obstacleRate.toFixed(2) + '/s)'); process.exit(0); }
if (maxShotSpeed > 1600) { console.log('PLAYTEST_FAIL: projectile too fast (' + Math.round(maxShotSpeed) + 'px/s)'); process.exit(0); }
if (swingSeen && faceDirs.size >= 3 && arcMids.length > 30 && new Set(arcMids).size <= 1) { console.log('PLAYTEST_FAIL: arc direction never changes while player facing changes'); process.exit(0); }
if (swingSeen && maxSameSwingRun > 45) { console.log('PLAYTEST_FAIL: attack effect stuck (swingT unchanged at ' + stuckSwingValue + ' for ' + maxSameSwingRun + ' frames)'); process.exit(0); }
if (overFrames > TOTAL * 0.6) { console.log('PLAYTEST_FAIL: game over most of the time (restart broken or unplayable), overFrames=' + overFrames); process.exit(0); }
if (closeTime > 3000 && attackAttempts >= 3 && !attackSuccess) { console.log('PLAYTEST_FAIL: attack never scored (attempts=' + attackAttempts + ')'); process.exit(0); }
console.log('PLAYTEST_OK');
