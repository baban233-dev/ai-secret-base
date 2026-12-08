"""Spec fixing, frozen probes, probe running, failure bookkeeping and
library candidate extraction for secret-base games. Local only, no AI calls.

Files per task (artifacts/task-<id>/):
  spec.json         rules fixed BEFORE generation, with rule IDs R1, R2, ...
  probes.json       one deterministic probe per rule (separate from prompts)
  probes.sha256     freeze hash of probes.json (generation must not edit it)
  failures.jsonl    fixed-format failure reports per run
Library (library/):
  index.json        candidate/formal entries with single-probe records
  candidates/       extracted candidate snippets / unit probes
"""
import hashlib
import json
import os
import re
import subprocess
from datetime import datetime

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
NODE_BIN = os.path.expanduser("~/apps/node/bin/node")
PROBES_JS = os.path.join(BASE_DIR, "probes.js")
LIBRARY_DIR = os.path.join(BASE_DIR, "library")

try:
    import static_check as _sc
except Exception:  # pragma: no cover
    _sc = None


def _now():
    return datetime.now().isoformat(timespec="seconds")


def _artifact_dir(task_id):
    return os.path.join(BASE_DIR, "artifacts", "task-%d" % int(task_id))


# ---------------------------------------------------------------- spec ----
def build_spec(task, sheet=""):
    """Fix a rule-ID spec from the request + spec sheet (deterministic,
    no AI call). Unknown genres still get start/score/game-over rules."""
    text = "%s\n%s\n%s" % (task.get("title", ""), task.get("content", ""), sheet or "")
    genre = "横スクロールアクション" if ("横スクロール" in text or "踏" in text) else \
            "シューティング" if "シューティング" in text or "撃" in text else "ゲーム"
    controls = []
    if "タップ" in text:
        controls.append("タップでジャンプ/決定")
    if "指" in text:
        controls.append("指を置いている間はその方向へ移動")
    if not controls:
        controls.append("タップ/キー入力（土台の標準入力）")
    rules = []
    def add(kind, desc, expected, function):
        rules.append({"id": "R%d" % (len(rules) + 1), "kind": kind,
                      "description": desc, "expected": expected,
                      "function": function})
    is_shooter = ("グラディウス" in text or "横スクロールシューティング" in text
                  or ("パワーアップ" in text and "ミサイル" in text))
    if is_shooter:
        genre = "横スクロールシューティング"
        controls = ["指をスライドで移動（タッチ中は自動射撃）"]
        rules = []
        def sadd(kind, desc, expected, function):
            rules.append({"id": "R%d" % (len(rules) + 1), "kind": kind,
                          "description": desc, "expected": expected,
                          "function": function})
        sadd("touch_slide", "画面に置いた指をスライドさせると、その動きに応じて機体が動く",
             {"player_moves": True}, "update")
        sadd("auto_shot", "指を置いている間、弾を打ち続ける（移動と射撃は同じタッチで同時）",
             {"bullets_fired": True}, "update")
        sadd("item_spawn", "敵を10体倒すごとにパワーアップアイテムが出現する",
             {"item_spawns_at_10_kills": True}, "update")
        sadd("hit_lose", "敵のミサイル、または敵本体に当たると負け（ゲームオーバー）",
             {"gameOver": True}, "update")
        sadd("edge_lose", "上下の画面端に当たっても負け（盾があっても負け）",
             {"gameOver": True, "shield_bypass": True}, "update")
        sadd("powerup", "パワーアップアイテムを取ると、アイテムの種類（type＝色）で決まる効果が1つ付く："
                        "type 0（マゼンタ #f0f）＝弾アップ（shotLevel+1、実際の発射が増える）／"
                        "type 1（緑 #0f0）＝スピードアップ（playerSpeed+50、自機の移動倍率が上がる）／"
                        "type 2（水色 #0ff）＝盾（被弾を3回まで防ぐ）。"
                        "効果はアイテムの type で決まり、取得時の再抽選はしない。"
                        "取得した瞬間に効果名（SHOT UP!／SPEED UP!／SHIELD!）を画面に表示する",
             {"effect_by_item_type": True, "feedback_text": True, "shield_hits": 3}, "update")
        return {
            "task_id": task.get("id"), "title": task.get("title", ""),
            "genre": genre, "controls": controls,
            "win_lose": "クリア条件なし・エンドレス。撃墜数(kills/score)を記録。左右端は負けにせず画面外へ出ないよう止める。盾は敵・ミサイル被弾専用で上下端接触は盾があっても負け（R5優先）。敵は右端から出現し左へ進み、一部の敵はミサイルを撃つ",
            "rules": rules, "fixed_at": _now(),
            "source": "request+spec_sheet (AI生成前の固定、承認不要)",
        }
    m = re.search(r"踏[^。\n]*?\+?\s*(\d+)\s*点", text)
    if "踏" in text:
        pts = int(m.group(1)) if m else 100
        add("stomp", "敵を踏むと+%d点で敵が消滅する" % pts,
            {"score_delta": pts, "enemy_removed": True}, "handleCollision")
    if ("横から" in text) or ("接触" in text and "ゲームオーバー" in text):
        add("side_hit", "敵に横から当たるとゲームオーバー",
            {"gameOver": True}, "handleCollision")
    if "穴" in text or "落下" in text:
        add("hole_fall", "穴に落ちると落下してゲームオーバー",
            {"gameOver": True, "falls": True}, "update")
    m2 = re.search(r"スコア|点数", text)
    if m2 and not any(r["kind"] == "stomp" for r in rules):
        add("score", "対象を取ると点数が増える", {"score_increases": True}, "update")
    add("initial_state", "開始直後はゲームオーバーでなくスコア0",
        {"gameOver": False, "score": 0}, "init")
    return {
        "task_id": task.get("id"), "title": task.get("title", ""),
        "genre": genre, "controls": controls,
        "win_lose": "ゲームオーバー条件は各ルール参照（クリア条件は依頼に明記がある場合のみ）",
        "rules": rules, "fixed_at": _now(),
        "source": "request+spec_sheet (AI生成前の固定、承認不要)",
    }


def shooter_r6_probes(sp, P, PTR):
    """R6 probes (2026-12-08 effect review). One probe per item type:
    the type is fixed, a real item object is picked up, and the
    expectation is an OBSERVABLE difference — bullets on screen, ship
    displacement in px, a shield frame + surviving a hit, the feedback
    text being drawn — never an internal variable value. Internal
    values (shotLevel / speedVal / shield) are still recorded in each
    result's before/actual snapshots as auxiliary information only.
    Fixing the type per probe also covers every branch of the pickup
    logic deterministically (the old single probe ran under a fixed
    Math.random and only ever exercised one branch)."""
    def item(t):
        return {"x": 100, "y": 400, "w": 32, "h": 32, "type": t, "alive": True}
    probes = []
    # type 0 (magenta #f0f): shot up -> more bullets on screen at once;
    # the movement ratio must stay at the base value.
    probes.append({"rule_id": "R6", "kind": "powerup_shot", "function": "update",
        "setup": sp(player=dict(P), pointer=dict(PTR), shotLevel=1, playerSpeed=300,
                    items=[item(0)]),
        "actions": [{"type": "pointerdown", "x": 84, "y": 424, "at_frame": 0},
                    {"type": "pointermove", "x": 184, "y": 424, "at_frame": 30}],
        "frames": 40,
        "expect": {"bullets_count_gte": 5, "player_x_gte": 150, "player_x_lte": 170,
                   "text_present": "SHOT UP!", "gameOver": False}})
    # type 1 (green #0f0): speed up -> a 100px finger move displaces the
    # ship by ~117px (playerSpeed 300 = x1.0, +50 = x1.17); no extra
    # bullets and no shield frame may appear.
    probes.append({"rule_id": "R6", "kind": "powerup_speed", "function": "update",
        "setup": sp(player=dict(P), pointer=dict(PTR), shotLevel=1, playerSpeed=300,
                    items=[item(1)]),
        "actions": [{"type": "pointerdown", "x": 84, "y": 424, "at_frame": 0},
                    {"type": "pointermove", "x": 184, "y": 424, "at_frame": 5}],
        "frames": 12,
        "expect": {"player_x_gte": 170, "player_x_lte": 185,
                   "player_y_gt": 390, "player_y_lt": 410,
                   "bullets_count_lte": 1, "shield_frame_drawn": False,
                   "text_present": "SPEED UP!", "gameOver": False}})
    # type 2 (cyan #0ff): shield -> frame is drawn around the ship, the
    # feedback text appears, a missile hit is survived, and the
    # movement ratio stays at the base value.
    probes.append({"rule_id": "R6", "kind": "powerup_shield", "function": "update",
        "setup": sp(player=dict(P), pointer=dict(PTR), shotLevel=1, playerSpeed=300,
                    items=[item(2)]),
        "stages": [
            {"frames": 3, "expect": {"items_count": 0, "shield_frame_drawn": True,
                                     "text_present": "SHIELD!"}},
            {"setup": {"missiles": [{"x": 65, "y": 405, "w": 14, "h": 8, "alive": True}]},
             "frames": 5, "expect": {"gameOver": False}},
            {"actions": [{"type": "pointerdown", "x": 84, "y": 424, "at_frame": 0},
                         {"type": "pointermove", "x": 184, "y": 424, "at_frame": 2}],
             "frames": 6, "expect": {"player_x_gte": 150, "player_x_lte": 170,
                                     "gameOver": False}},
        ],
        "frames": 0, "expect": {"gameOver": False}})
    return probes


def build_probes(spec):
    """One deterministic probe per testable rule. Setups use the task-59
    geometry (ground top 700, player 48x64, enemy 56x56) as the shell
    standard; setups place state directly instead of relying on a bot."""
    probes = []
    if spec.get("genre") == "横スクロールシューティング":
        base = {"enemies": [], "obstacles": [], "bullets": [], "missiles": [],
                "items": [], "score": 0, "kills": 0, "gameOver": False, "shield": 0}
        def sp(**kw):
            s = dict(base); s.update(kw); return s
        P = {"x": 60, "y": 400}
        PTR = {"down": False, "x": 84, "y": 424}
        # R1 touch slide: pointer slides up 200px -> player must move up
        probes.append({"rule_id": "R1", "kind": "touch_slide", "function": "update",
            "setup": sp(player=dict(P), pointer=dict(PTR)),
            "actions": [{"type": "pointerdown", "x": 84, "y": 424},
                        {"type": "pointermove", "x": 84, "y": 224}],
            "frames": 24, "expect": {"player_y_lt": 370, "gameOver": False}})
        # R2 auto shot while touching
        probes.append({"rule_id": "R2", "kind": "auto_shot", "function": "update",
            "setup": sp(player=dict(P), pointer=dict(PTR)),
            "actions": [{"type": "pointerdown", "x": 84, "y": 424}],
            "frames": 15, "expect": {"bullets_count_gte": 1, "gameOver": False}})
        # R3 9 -> 10th kill spawns an item (bullet starts overlapping the enemy)
        probes.append({"rule_id": "R3", "kind": "item_spawn", "function": "update",
            "setup": sp(player=dict(P), pointer=dict(PTR), kills=9, score=9,
                        enemies=[{"x": 200, "y": 400, "w": 36, "h": 36, "alive": True}],
                        bullets=[{"x": 195, "y": 412, "w": 12, "h": 6, "alive": True}]),
            "frames": 6, "expect": {"kills": 10, "items_count_gte": 1,
                                    "items_valid": True, "items_drawn": True,
                                    "gameOver": False}})
        # R4a enemy body hit (no shield)
        probes.append({"rule_id": "R4", "kind": "hit_lose_body", "function": "update",
            "setup": sp(player=dict(P), pointer=dict(PTR),
                        enemies=[{"x": 65, "y": 405, "w": 36, "h": 36, "alive": True}]),
            "frames": 4, "expect": {"gameOver": True}})
        # R4b enemy missile hit (no shield)
        probes.append({"rule_id": "R4", "kind": "hit_lose_missile", "function": "update",
            "setup": sp(player=dict(P), pointer=dict(PTR),
                        missiles=[{"x": 65, "y": 405, "w": 14, "h": 8, "alive": True}]),
            "frames": 4, "expect": {"gameOver": True}})
        # R5a top edge, even with shield=3
        probes.append({"rule_id": "R5", "kind": "edge_lose_top", "function": "update",
            "setup": sp(player={"x": 60, "y": -2, "h": 36}, shield=3,
                        pointer={"down": False, "x": 84, "y": 10}),
            "frames": 4, "expect": {"gameOver": True}})
        # R5b bottom edge, even with shield=3
        probes.append({"rule_id": "R5", "kind": "edge_lose_bottom", "function": "update",
            "setup": sp(player={"x": 60, "y": 766, "h": 36}, shield=3,
                        pointer={"down": False, "x": 84, "y": 790}),
            "frames": 4, "expect": {"gameOver": True}})
        # R6a-c one probe per item type, judged by observable differences
        # (2026-12-08 effect review; replaces the old powerup_one_of probe
        # whose effect_one_of expectation only watched internal variables
        # and, under the fixed Math.random, only ever took one branch)
        probes.extend(shooter_r6_probes(sp, P, PTR))
        # R6b shield stages: hits 1,2 keep playing, hit 3 breaks shield, hit 4 ends
        hit = {"x": 65, "y": 405, "w": 14, "h": 8, "alive": True}
        probes.append({"rule_id": "R6", "kind": "shield_stages", "function": "update",
            "setup": sp(player=dict(P), pointer=dict(PTR), shield=3),
            "stages": [
                {"setup": {"missiles": [dict(hit)]}, "frames": 5, "expect": {"gameOver": False, "shield": 2}},
                {"setup": {"missiles": [dict(hit)]}, "frames": 5, "expect": {"gameOver": False, "shield": 1}},
                {"setup": {"missiles": [dict(hit)]}, "frames": 5, "expect": {"gameOver": False, "shield": 0}},
                {"setup": {"missiles": [dict(hit)]}, "frames": 5, "expect": {"gameOver": True}},
            ],
            "frames": 0, "expect": {"gameOver": True}})
        return {"task_id": spec.get("task_id"), "created_at": _now(),
                "note": "決定的プローブ: 状態を直接置いて固定フレーム回し結果を見る。生成役は編集不可（ハッシュで凍結）",
                "probes": probes}
    for r in spec["rules"]:
        kind = r["kind"]
        if kind == "stomp":
            pts = (r["expected"] or {}).get("score_delta", 100)
            probes.append({
                "rule_id": r["id"], "kind": kind, "function": r["function"],
                "setup": {
                    "player": {"x": 100, "y": 575, "w": 48, "h": 64, "vy": 500},
                    "enemies": [{"x": 100, "y": 644, "w": 56, "h": 56, "alive": True}],
                    "obstacles": [], "score": 0, "gameOver": False},
                "frames": 3,
                "expect": {"score": pts, "gameOver": False, "enemies_alive": 0}})
        elif kind == "side_hit":
            probes.append({
                "rule_id": r["id"], "kind": kind, "function": r["function"],
                "setup": {
                    "player": {"x": 100, "y": 636, "w": 48, "h": 64, "vy": 0},
                    "enemies": [{"x": 110, "y": 644, "w": 56, "h": 56, "alive": True}],
                    "obstacles": [], "score": 0, "gameOver": False},
                "frames": 3,
                "expect": {"gameOver": True}})
        elif kind == "hole_fall":
            probes.append({
                "rule_id": r["id"], "kind": kind, "function": r["function"],
                "setup": {
                    "player": {"x": 100, "y": 636, "w": 48, "h": 64, "vy": 0},
                    "enemies": [],
                    "obstacles": [{"x": 80, "y": 700, "w": 200, "h": 20}],
                    "score": 0, "gameOver": False},
                "frames": 60,
                "expect": {"gameOver": True, "player_y_gt": 700}})
        elif kind == "initial_state":
            probes.append({
                "rule_id": r["id"], "kind": kind, "function": r["function"],
                "setup": {"enemies": [], "obstacles": [], "score": 0, "gameOver": False},
                "frames": 2,
                "expect": {"score": 0, "gameOver": False}})
    return {"task_id": spec.get("task_id"), "created_at": _now(),
            "note": "決定的プローブ: 状態を直接置いて固定フレーム回し結果を見る。生成役は編集不可（ハッシュで凍結）",
            "probes": probes}


def create_spec_and_probes(task_id, task, sheet=""):
    """Write spec.json + probes.json + freeze hash. Returns (spec, probes_doc).
    Never includes probe contents in any generation prompt."""
    spec = build_spec(dict(task, id=int(task_id)), sheet)
    probes_doc = build_probes(spec)
    d = _artifact_dir(task_id)
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "spec.json"), "w", encoding="utf-8") as f:
        json.dump(spec, f, ensure_ascii=False, indent=2)
    ppath = os.path.join(d, "probes.json")
    with open(ppath, "w", encoding="utf-8") as f:
        json.dump(probes_doc, f, ensure_ascii=False, indent=2)
    digest = hashlib.sha256(open(ppath, "rb").read()).hexdigest()
    with open(os.path.join(d, "probes.sha256"), "w", encoding="utf-8") as f:
        f.write(digest + "  probes.json\n")
    spec["probes_sha256"] = digest
    with open(os.path.join(d, "spec.json"), "w", encoding="utf-8") as f:
        json.dump(spec, f, ensure_ascii=False, indent=2)
    return spec, probes_doc


def probes_frozen_ok(task_id):
    d = _artifact_dir(task_id)
    ppath = os.path.join(d, "probes.json")
    hpath = os.path.join(d, "probes.sha256")
    if not (os.path.exists(ppath) and os.path.exists(hpath)):
        return None
    recorded = open(hpath, encoding="utf-8").read().split()[0]
    actual = hashlib.sha256(open(ppath, "rb").read()).hexdigest()
    return recorded == actual


# -------------------------------------------------------------- probes ----
def _run_probes_raw(task_id, html_path, mutant=None):
    """Run probes.js once (optionally with a PROBE_MUTANT sabotage mode).
    Returns (verdict, results)."""
    d = _artifact_dir(task_id)
    ppath = os.path.join(d, "probes.json")
    env = dict(os.environ)
    if mutant:
        env["PROBE_MUTANT"] = mutant
    r = subprocess.run([NODE_BIN, PROBES_JS, html_path, ppath],
                       capture_output=True, text=True, timeout=60, env=env)
    out = (r.stdout or "").strip()
    results = []
    verdict = ""
    for ln in out.split("\n"):
        ln = ln.strip()
        if ln.startswith("{"):
            try:
                results.append(json.loads(ln))
            except Exception:
                pass
        elif ln.startswith("PROBE_"):
            verdict = ln
    return verdict, results


def run_probes(task_id, html_path):
    """Run deterministic probes locally. Returns (ok, detail, results).
    ok=None when there is no probes.json (caller decides)."""
    d = _artifact_dir(task_id)
    ppath = os.path.join(d, "probes.json")
    if not os.path.exists(ppath):
        return None, "no probes.json", []
    if not os.path.exists(NODE_BIN) or not os.path.exists(PROBES_JS):
        return False, "ERROR: probe runner unavailable (node)", []
    frozen = probes_frozen_ok(task_id)
    if frozen is False:
        return False, "ERROR: probes.json was modified after freezing (hash mismatch)", []
    try:
        r = subprocess.run([NODE_BIN, PROBES_JS, html_path, ppath],
                           capture_output=True, text=True, timeout=60)
        out = (r.stdout or "").strip()
    except Exception as e:
        return False, "ERROR: probe exception: %s" % e, []
    results = []
    verdict = ""
    for ln in out.split("\n"):
        ln = ln.strip()
        if ln.startswith("{"):
            try:
                results.append(json.loads(ln))
            except Exception:
                pass
        elif ln.startswith("PROBE_"):
            verdict = ln
    ok = verdict.startswith("PROBE_OK")
    return ok, verdict or out[-300:], results


def format_probe_failures(results):
    """Fixed format: ルールID／期待／実際／関数"""
    lines = []
    for r in results:
        if not r.get("ok"):
            lines.append("ルールID: %s / 期待: %s / 実際: %s / 関数: %s" % (
                r.get("rule_id"), json.dumps(r.get("expected"), ensure_ascii=False),
                json.dumps(r.get("actual"), ensure_ascii=False) +
                ((" error=" + r["error"]) if r.get("error") else ""),
                r.get("function")))
    return lines


# ------------------------------------------------- gate record (item 5) ----
_INTERNAL_FIELDS = ("shotLevel", "speedVal", "shield", "kills", "score")
_OBSERVED_FIELDS = ("bullets_count", "items_count", "items_valid",
                    "items_drawn", "boss_present", "draw_player",
                    "shield_frame", "player_x", "player_y")


def summarize_gate(results):
    """Split a probe run into the two record sections the completion
    gate must keep apart (2026-12-08 effect review, item 5):
      internal_state_changes : internal variable values that changed
                               (shotLevel, speedVal, shield, kills, score)
      observed_differences   : differences a player could actually see
                               (bullets on screen, drawn items, shield
                               frame, ship displacement, newly drawn
                               texts such as pickup feedback)
    A completion claim needs the observed section; the internal section
    is auxiliary evidence only. Returns a JSON-ready dict built from
    each result's before/actual snapshots."""
    internal, observed = {}, {}
    for r in results or []:
        rid = r.get("rule_id") or "-"
        before = r.get("before") or {}
        actual = r.get("actual") or {}
        ich = {}
        for f in _INTERNAL_FIELDS:
            if before.get(f) is not None or actual.get(f) is not None:
                if before.get(f) != actual.get(f):
                    ich[f] = [before.get(f), actual.get(f)]
        if ich:
            internal.setdefault(rid, {}).update(ich)
        och = {}
        for f in _OBSERVED_FIELDS:
            if before.get(f) is not None or actual.get(f) is not None:
                if before.get(f) != actual.get(f):
                    och[f] = [before.get(f), actual.get(f)]
        new_texts = [t for t in (actual.get("fill_texts") or [])
                     if t not in (before.get("fill_texts") or [])]
        if new_texts:
            och["new_texts"] = new_texts
        if och:
            observed.setdefault(rid, {}).update(och)
    return {"internal_state_changes": internal,
            "observed_differences": observed}


def record_failure(task_id, failure_lines):
    """Append failures to failures.jsonl; return count of the same
    first-failure signature (for the 'same failure twice -> rebuild
    the function, do not stack patches' rule)."""
    if not failure_lines:
        return 0
    d = _artifact_dir(task_id)
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, "failures.jsonl")
    sig = failure_lines[0].split("/ 実際:")[0].strip()
    count = 0
    if os.path.exists(path):
        for ln in open(path, encoding="utf-8"):
            try:
                if json.loads(ln).get("signature") == sig:
                    count += 1
            except Exception:
                pass
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps({"at": _now(), "signature": sig,
                            "failures": failure_lines}, ensure_ascii=False) + "\n")
    return count + 1


# ------------------------------------------------------------- library ----
def _load_library_index():
    os.makedirs(os.path.join(LIBRARY_DIR, "candidates"), exist_ok=True)
    os.makedirs(os.path.join(LIBRARY_DIR, "formal"), exist_ok=True)
    path = os.path.join(LIBRARY_DIR, "index.json")
    if os.path.exists(path):
        try:
            return json.load(open(path, encoding="utf-8"))
        except Exception:
            pass
    return {"entries": []}


def _save_library_index(data):
    with open(os.path.join(LIBRARY_DIR, "index.json"), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def register_library_candidate(entry):
    data = _load_library_index()
    ids = [e["id"] for e in data["entries"]]
    if entry["id"] in ids:
        data["entries"][ids.index(entry["id"])].update(entry)
    else:
        data["entries"].append(entry)
    _save_library_index(data)
    return entry


def extract_library_candidates(task_id, js):
    """Final step of the loop, completed games only: register reusable
    cores found in the code as *candidates* (no pre-building)."""
    found = []
    checks = [
        ("stomp-check", "踏みつけ判定", "handleCollision",
         lambda c: ("score" in c and "vy" in c and ("splice" in c or "alive" in c))),
        ("gravity-jump", "重力・ジャンプ", "update",
         lambda c: ("GRAVITY" in c or "gravity" in c.lower()) and "vy" in c),
        ("enemy-patrol", "敵の徘徊移動", "update",
         lambda c: "enemies" in c and ("speed" in c.lower() or "SPEED" in c)),
    ]
    funcs = {}
    for m in re.finditer(r"function\s+([A-Za-z_$][\w$]*)\s*\(", js):
        i = js.find("{", m.end())
        if i < 0:
            continue
        depth, j = 0, i
        while j < len(js):
            if js[j] == "{":
                depth += 1
            elif js[j] == "}":
                depth -= 1
                if depth == 0:
                    break
            j += 1
        if j < len(js):
            funcs[m.group(1)] = js[m.start():j + 1]
    # shooter candidates: any function whose body matches the pattern
    shooter_checks = [
        ("enemy-spawn", "敵出現（右端から左へ）", lambda c: "enemies.push" in c),
        ("enemy-missile", "敵ミサイル発射", lambda c: "missiles.push" in c),
        ("item-spawn", "パワーアップアイテム出現", lambda c: "items.push" in c),
        ("shield-guard", "盾の被弾処理", lambda c: "shield" in c and "gameOver" in c),
    ]
    for cid, label, pred in shooter_checks:
        body = ""
        for _fn, _b in funcs.items():
            if pred(_b):
                body = _b; break
        if body:
            rel = "candidates/task%d_%s.js" % (int(task_id), cid)
            path = os.path.join(LIBRARY_DIR, rel)
            if not os.path.exists(path):
                with open(path, "w", encoding="utf-8") as f:
                    f.write("// candidate extracted from completed task-%d (%s)\n// パラメータ化と単体プローブ通過後に正式化する\n" % (int(task_id), label))
                    f.write(body + "\n")
            register_library_candidate({
                "id": "task%d-%s" % (int(task_id), cid), "name": label,
                "stage": "candidate", "source_task": int(task_id),
                "file": rel, "single_probe_passed": None,
                "single_probe_at": None, "registered_at": _now()})
            found.append(cid)
    for cid, label, fname, pred in checks:
        body = funcs.get(fname, "")
        if body and pred(body):
            rel = "candidates/task%d_%s.js" % (int(task_id), cid)
            path = os.path.join(LIBRARY_DIR, rel)
            if not os.path.exists(path):
                with open(path, "w", encoding="utf-8") as f:
                    f.write("// candidate extracted from completed task-%d (%s)\n// パラメータ化と単体プローブ通過後に正式化する\n" % (int(task_id), label))
                    f.write(body + "\n")
            register_library_candidate({
                "id": "task%d-%s" % (int(task_id), cid), "name": label,
                "stage": "candidate", "source_task": int(task_id),
                "file": rel, "single_probe_passed": None,
                "single_probe_at": None, "registered_at": _now()})
            found.append(cid)
    return found


# ------------------------------------------------- mutant gate (item 7) ----
MUTANT_MODES = ("nan_items", "no_spawn", "draw_bg")


def update_probes(task_id, probes_doc, reason):
    """Replace probes.json, re-freeze it, and leave an audit record
    (probes_update.log in the artifact dir). Generation roles never see
    probe contents; this is a verification-side operation only."""
    d = _artifact_dir(task_id)
    os.makedirs(d, exist_ok=True)
    ppath = os.path.join(d, "probes.json")
    with open(ppath, "w", encoding="utf-8") as f:
        json.dump(probes_doc, f, ensure_ascii=False, indent=2)
    digest = hashlib.sha256(open(ppath, "rb").read()).hexdigest()
    with open(os.path.join(d, "probes.sha256"), "w", encoding="utf-8") as f:
        f.write(digest + "  probes.json\n")
    with open(os.path.join(d, "probes_update.log"), "a", encoding="utf-8") as f:
        f.write(json.dumps({"at": _now(), "reason": reason,
                            "sha256": digest,
                            "rules": [p.get("rule_id") for p in probes_doc.get("probes", [])]},
                           ensure_ascii=False) + "\n")
    return digest


def mutant_check(task_id, html_path, target_kinds=("item", "powerup")):
    """Item 7 (2026-12-08): a probe set is adopted only if sabotaging the
    behaviour makes the targeted probes fail.

    Sabotage modes (harness-side, the game file is not modified):
      nan_items : spawned items get y=NaN after every step
      no_spawn  : spawned items are removed after every step
      draw_bg   : every fillRect is reported in the background colour
    Criterion per mode: at least one targeted probe (kind contains one of
    target_kinds, or rule R3) that PASSED on the original FAILS under the
    mutant. Returns (ok, report_dict). ok=None when no targeted probe
    passed on the original (nothing to validate against)."""
    try:
        _v, orig = _run_probes_raw(task_id, html_path)
    except Exception as e:
        return False, {"error": "original run failed: %s" % e}
    def targeted(res):
        out = {}
        for r in res:
            kind = r.get("kind") or ""
            # probes.js result lines do not carry kind; match by rule of
            # item-bearing probes recorded in probes.json instead
            out.setdefault(r.get("rule_id"), []).append(bool(r.get("ok")))
        return out
    # determine targeted rule ids from probes.json (kinds live there)
    d = _artifact_dir(task_id)
    target_rules = set()
    try:
        doc = json.load(open(os.path.join(d, "probes.json"), encoding="utf-8"))
        for p in doc.get("probes", []):
            if any(t in (p.get("kind") or "") for t in target_kinds):
                target_rules.add(p.get("rule_id"))
    except Exception:
        pass
    if not target_rules:
        # No item-bearing probes in this set: the item mutants say
        # nothing about it, so there is nothing to validate.
        return None, {"target_rules": [], "note": "no item probes"}
    def passed_rules(res):
        ok_by_rule = {}
        for r in res:
            rid = r.get("rule_id")
            ok_by_rule[rid] = ok_by_rule.get(rid, True) and bool(r.get("ok"))
        return {rid for rid, ok in ok_by_rule.items() if ok}
    orig_pass = passed_rules(orig) & target_rules
    report = {"target_rules": sorted(target_rules),
              "original_passed": sorted(orig_pass),
              "modes": {}}
    if not orig_pass:
        return None, report
    all_ok = True
    for mode in MUTANT_MODES:
        try:
            _v, res = _run_probes_raw(task_id, html_path, mutant=mode)
        except Exception as e:
            report["modes"][mode] = {"error": str(e)}
            all_ok = False
            continue
        m_pass = passed_rules(res) & target_rules
        caught = sorted(orig_pass - m_pass)
        report["modes"][mode] = {"still_passed": sorted(m_pass), "caught": caught}
        if not caught:
            all_ok = False
    return all_ok, report
