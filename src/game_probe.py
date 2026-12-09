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
    # Phase 2 (2026-12-08): genre words are matched on negation-stripped
    # text only ("横スクロールではありません" must not classify a game
    # as a side-scroller; task 102). Genre is no longer the entrance to
    # requirement extraction; see build_requirements().
    det = _strip_negations(text)
    genre = "横スクロールアクション" if ("横スクロール" in det or "踏" in det) else \
            "シューティング" if "シューティング" in det or "撃" in det else "ゲーム"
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
    is_shooter = ("グラディウス" in det or "横スクロールシューティング" in det
                  or ("パワーアップ" in det and "ミサイル" in det))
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
    m = re.search(r"踏[^。\n]*?\+?\s*(\d+)\s*点", det)
    if "踏" in det:
        pts = int(m.group(1)) if m else 100
        add("stomp", "敵を踏むと+%d点で敵が消滅する" % pts,
            {"score_delta": pts, "enemy_removed": True}, "handleCollision")
    if ("横から" in det) or ("接触" in det and "ゲームオーバー" in det):
        add("side_hit", "敵に横から当たるとゲームオーバー",
            {"gameOver": True}, "handleCollision")
    if "穴" in det or "落下" in det:
        add("hole_fall", "穴に落ちると落下してゲームオーバー",
            {"gameOver": True, "falls": True}, "update")
    m2 = re.search(r"スコア|点数", det)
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


def create_spec_and_probes(task_id, task, sheet="", ai_extract=None):
    """Write spec.json + probes.json + freeze hash. Returns (spec, probes_doc).
    Never includes probe contents in any generation prompt."""
    spec = build_spec(dict(task, id=int(task_id)), sheet)
    probes_doc = build_probes(spec)
    d = _artifact_dir(task_id)
    os.makedirs(d, exist_ok=True)
    # Phase 2 (2026-12-08): requirement ledger. Always built and saved
    # as requirements.json. Legacy genres (side-scroller / shooter)
    # keep their established spec+probes untouched; for anything else
    # the ledger becomes the spec, so an unknown genre no longer
    # collapses to an initial-state-only probe set (task 102).
    try:
        ledger = build_requirements(dict(task, id=int(task_id)), sheet,
                                    ai_extract=ai_extract)
    except Exception as _e:
        ledger = None
        print("requirement ledger failed: %r" % _e, flush=True)
    if ledger:
        try:
            with open(os.path.join(d, "requirements.json"), "w", encoding="utf-8") as f:
                json.dump(ledger, f, ensure_ascii=False, indent=2)
        except Exception:
            pass
        _legacy = (spec.get("genre") == "横スクロールシューティング"
                   or any(r.get("kind") in ("stomp", "side_hit", "hole_fall")
                          for r in spec.get("rules", [])))
        if not _legacy:
            _lspec, _lprobes = ledger_spec_and_probes(task_id, ledger)
            if _lspec and _lprobes:
                spec, probes_doc = _lspec, _lprobes
                spec["requirements_file"] = "requirements.json"
                spec["extraction"] = ledger.get("extraction")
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
def _run_probes_raw(task_id, html_path, mutant=None, probes_path=None):
    """Run probes.js once (optionally with a PROBE_MUTANT sabotage mode).
    Returns (verdict, results). probes_path overrides the artifact
    dir's probes.json (temp-copy evaluations, Phase 3)."""
    d = _artifact_dir(task_id)
    ppath = probes_path or os.path.join(d, "probes.json")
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
_INTERNAL_FIELDS = ("shotLevel", "speedVal", "shield", "kills", "score",
                    "hp_player", "hp_enemy")
_OBSERVED_FIELDS = ("bullets_count", "items_count", "items_valid",
                    "items_drawn", "boss_present", "draw_player",
                    "shield_frame", "player_x", "player_y",
                    "draw_sig", "bar_w")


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


def probe_coverage(task_id):
    """Phase 1 (2026-12-08 mechanism review): requirement <-> probe
    coverage for one task, read from its frozen spec.json + probes.json.

    Returns None when either file is missing (caller keeps the legacy
    no-probe path). Otherwise a dict:
      rules           rule IDs declared in spec.json, in order
      covered         rule IDs with at least one probe assigned
      uncovered       rule IDs with NO probe assigned (item 1 blocker)
      probe_kinds     kinds of the probes present
      behavioural     number of probes that are not initial_state
      initial_only    True when every probe is initial_state (item 2)
      ok              True only when uncovered is empty AND not
                      initial_only (and at least one rule/probe exists)
    """
    d = _artifact_dir(task_id)
    spath = os.path.join(d, "spec.json")
    ppath = os.path.join(d, "probes.json")
    if not os.path.exists(spath) or not os.path.exists(ppath):
        return None
    try:
        spec = json.load(open(spath, encoding="utf-8"))
        pdoc = json.load(open(ppath, encoding="utf-8"))
    except Exception as e:
        return {"ok": False, "error": "spec/probes unreadable: %s" % e,
                "rules": [], "covered": [], "uncovered": [],
                "probe_kinds": [], "behavioural": 0, "initial_only": False}
    rules = [r.get("id") for r in (spec.get("rules") or []) if r.get("id")]
    probes = pdoc.get("probes") or []
    covered = sorted({p.get("rule_id") for p in probes if p.get("rule_id")})
    uncovered = [rid for rid in rules if rid not in covered]
    kinds = [p.get("kind") for p in probes]
    behavioural = sum(1 for k in kinds if k != "initial_state")
    initial_only = bool(probes) and behavioural == 0
    ok = bool(rules) and not uncovered and not initial_only
    return {"ok": ok, "rules": rules, "covered": covered,
            "uncovered": uncovered, "probe_kinds": kinds,
            "behavioural": behavioural, "initial_only": initial_only,
            "total_probes": len(probes)}


def coverage_failures(cov):
    """Fixed-format failure lines for a probe_coverage() result."""
    lines = []
    if not cov:
        return lines
    for rid in cov.get("uncovered") or []:
        lines.append("ルールID: %s / 期待: そのルールに最低1件のプローブが"
                     "割り当たっていること / 実際: プローブ未対応（対応率100%%必須）"
                     " / 関数: build_probes" % rid)
    if cov.get("initial_only"):
        lines.append("ルールID: - / 期待: 振る舞いを検証するプローブが"
                     "最低1件あること / 実際: プローブが initial_state 種別の"
                     "み（振る舞い検証0件） / 関数: build_probes")
    if cov.get("error"):
        lines.append("ルールID: - / 期待: spec.json/probes.json が読めること"
                     " / 実際: %s / 関数: probe_coverage" % cov["error"])
    return lines


def observed_warning(results):
    """Phase 1 item 4 (warning only, never a blocker): returns a warning
    string when a probe run saw no observable difference at all (every
    expectation rested on internal state), else None. Kept as a warning
    because some legitimate probes (e.g. gameOver transitions) are not
    captured by the observed-field set."""
    if not results:
        return None
    try:
        summary = summarize_gate(results)
    except Exception:
        return None
    if summary.get("observed_differences"):
        return None
    return ("警告（完成はブロックしない）: このプローブ実行では観測可能な差"
            "（描画テキスト・描画・座標変化など）を1つも見ていない。"
            "合否は内部状態の変化のみに基づく。")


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


# ------------------------------------------------ Phase 2: requirements ----
_NEG_MARKERS = ("ではありません", "ではない", "じゃありません", "入れない",
                "は禁止", "禁止です", "しません", "しないでください")


def _strip_negations(text):
    """Remove negated clauses so keyword matching never treats
    'Xではありません / Xは入れない' as a request for X (task 102)."""
    out = []
    for part in re.split(r"(?<=[。\n])", text or ""):
        if any(m in part for m in _NEG_MARKERS):
            frags = re.split(r"[、,]", part)
            if frags and any(m in frags[-1] for m in _NEG_MARKERS):
                continue  # the whole enumeration is negated
            kept = [f for f in frags
                    if not any(m in f for m in _NEG_MARKERS)]
            out.append("、".join(kept))
        else:
            out.append(part)
    return "".join(out)


REQ_CATEGORIES = ("input_response", "state_transition", "visible_feedback",
                  "opponent_autonomy", "collision", "win_lose",
                  "hold_release", "directional", "ui_sync", "initial")


def _tap_areas(text):
    """Button rectangles explicitly specified in the request, e.g.
    'Aボタン領域 x=30,y=690,w=90,h=90' or '左避けボタン領域 x=0,...'."""
    areas = {}
    for m in re.finditer(r"([A-Z])\s*ボタン領域\s*x=(\d+)\s*,\s*y=(\d+)\s*,\s*w=(\d+)\s*,\s*h=(\d+)", text or ""):
        areas[m.group(1)] = {"x": int(m.group(2)), "y": int(m.group(3)),
                             "w": int(m.group(4)), "h": int(m.group(5))}
    for m in re.finditer(r"(左避け|右避け)ボタン[^x\n]{0,16}x=(\d+)\s*,\s*y=(\d+)\s*,\s*w=(\d+)\s*,\s*h=(\d+)", text or ""):
        areas[m.group(1)] = {"x": int(m.group(2)), "y": int(m.group(3)),
                             "w": int(m.group(4)), "h": int(m.group(5))}
    return areas


def build_requirements(task, sheet="", ai_extract=None):
    """Requirement ledger (Phase 2, 2026-12-08): one ID'd requirement
    per request element, extracted on the verification side (never by
    the code-generation role). Deterministic extraction first; a
    single AI extraction attempt only when inputs or a win/lose
    requirement are missing; otherwise a marked minimum fallback set
    (initial + input response + win/lose)."""
    raw = "%s\n%s\n%s" % (task.get("title", ""), task.get("content", ""),
                            sheet or "")
    det = _strip_negations(raw)
    areas = _tap_areas(raw)
    hp_fields = {}
    if "playerHp" in raw:
        hp_fields["player"] = "playerHp"
    if "enemyHp" in raw:
        hp_fields["enemy"] = "enemyHp"
    reqs = []
    seen = set()

    def add(category, description, precondition, action, expected_state,
            observable, input_=None, tap_area=None):
        key = (category, description)
        if key in seen:
            return None
        seen.add(key)
        r = {"id": "Q%d" % (len(reqs) + 1), "category": category,
             "description": description, "precondition": precondition,
             "action": action, "expected_state": expected_state,
             "observable": observable, "input": input_,
             "tap_area": tap_area}
        reqs.append(r)
        return r

    add("initial", "開始直後はゲームオーバーでなく初期状態であること",
        "ゲーム開始直後", "なし", "gameOver=false", "初期画面が描画される")
    # explicit key assignments: Aキー=左パンチ / Yキー+左矢印キー=左避け
    for m in re.finditer(r"([A-Z])\s*キー(?:\+([^\s=、]{1,14}))?\s*[=＝]\s*([^、\n。／]{2,30})", det):
        key, plus, desc = m.group(1), m.group(2), m.group(3).strip()
        combo = ("+" + plus) if plus else ""
        if "ガード" in desc:
            add("hold_release",
                "%sキー%s：%s（押している間だけ有効）" % (key, combo, desc),
                "相手の攻撃が当たる瞬間", "%sキーを押し続ける" % key,
                "体力が減らない", "ガード表示が出て体力ゲージが減らない",
                key, areas.get(key))
        elif "避" in desc:
            add("directional", "%sキー%s：%s" % (key, combo, desc),
                "相手の攻撃が来る", "%sキー%sで避ける" % (key, combo),
                "避けた方向によって被弾/回避が決まる",
                "キャラがその方向へ傾いてずれる", key, areas.get(key))
        else:
            add("input_response", "%sキー：%s" % (key, desc),
                "ゲーム中", "%sキーを押す" % key, "対応する行動が発動する",
                "画面上の行動と状態変化", key, areas.get(key))
    # screen buttons that got no key mapping above
    for name, area in areas.items():
        if len(name) == 1 and not any(r.get("input") == name for r in reqs):
            add("input_response", "%sボタン：タップで対応する行動" % name,
                "ゲーム中", "%sボタンをタップ" % name, "対応する行動が発動する",
                "画面上の行動と状態変化", name, area)
    if "ガード" in det and not any(r["category"] == "hold_release" for r in reqs):
        add("hold_release", "ガード中はダメージを受けない",
            "相手の攻撃が当たる瞬間", "ガード入力を押し続ける",
            "体力が減らない", "体力ゲージが減らない")
    if ("避け" in det or "回避" in det) and not any(r["category"] == "directional" for r in reqs):
        add("directional", "避ける方向によって被弾/回避が変わる",
            "相手の攻撃が来る", "左右へ避ける",
            "攻撃と反対方向なら無事・同じ方向なら被弾",
            "キャラの傾きと体力変化")
    if re.search(r"(相手|敵)は[^。\n]{0,30}(攻撃|撃つ|動く|出現)", det) or \
            ("相手" in det and "攻撃" in det and "ごとに" in det):
        add("opponent_autonomy", "相手/敵が一定間隔で自律的に攻撃・行動する",
            "プレイヤーが何もしない", "時間経過を待つ",
            "相手が行動し状況が変化する", "相手の動き・攻撃の表示")
    if re.search(r"体力|HP|ヒットポイント", det):
        add("state_transition", "攻撃が当たると相手の体力が減る",
            "相手の体力がある", "攻撃を当てる", "相手の体力（enemyHp）が減る",
            "相手の体力ゲージと数字が減る")
        if re.search(r"被弾|食らう|ダメージを受け", det):
            add("state_transition", "相手の攻撃が当たるとプレイヤーの体力が減る",
                "プレイヤーの体力がある", "相手の攻撃を受ける",
                "プレイヤーの体力（playerHp）が減る",
                "プレイヤーの体力ゲージと被弾表示")
    if re.search(r"ゲージ|メーター", det):
        add("ui_sync", "体力ゲージと残り数字が実際の体力と連動して変化する",
            "体力が変化する場面", "攻撃を当てる/受ける",
            "表示が内部の体力と一致する", "ゲージの長さと数字の変化")
    if re.search(r"勝ち|勝利|負け|敗北|ゲームオーバー", det):
        add("win_lose", "勝敗条件を満たすと勝敗が決まり表示される",
            "どちらかの体力が尽きる直前", "最後の一撃を当てる/受ける",
            "gameOver=true になり勝敗が表示される", "WIN/LOSE の表示")
    if re.search(r"当たる|接触", det):
        add("collision", "攻撃/接触が当たったときに結果（ダメージ等）が発生する",
            "対象同士が重なる", "当てる/接触させる", "当たった結果が反映される",
            "相手ののけぞり等の反応")
    if re.search(r"表示|光る|のけぞり|エフェクト", det):
        add("visible_feedback", "当たる/守る/避けると画面にフィードバック表示が出る",
            "各行動の発生時", "攻撃・ガード・回避を行う",
            "フィードバックが描画される", "GUARD/DODGE等のテキストや色の変化")
    if re.search(r"スコア|点数|当てた回数", det):
        add("state_transition", "当てた回数/スコアが増える",
            "攻撃が当たる", "攻撃を当てる", "scoreが増える", "スコア表示の変化")

    def _has_input():
        return any(r["category"] in ("input_response", "hold_release",
                                     "directional") for r in reqs)

    def _has_winlose():
        return any(r["category"] == "win_lose" for r in reqs)

    extraction = "deterministic"
    ai_used = False
    if (not _has_input() or not _has_winlose()) and ai_extract is not None:
        try:
            extra = ai_extract(raw)
        except Exception:
            extra = None
        if extra:
            ai_used = True
            for e in extra:
                if not isinstance(e, dict):
                    continue
                cat = e.get("category")
                if cat not in REQ_CATEGORIES:
                    continue
                add(cat, str(e.get("description") or cat)[:120],
                    str(e.get("precondition") or "-")[:80],
                    str(e.get("action") or "-")[:80],
                    str(e.get("expected_state") or "-")[:120],
                    str(e.get("observable") or "-")[:120],
                    e.get("input"))
    if not _has_input() or not _has_winlose():
        if not _has_input():
            add("input_response", "主要入力（タップ/キー）でゲームが反応する",
                "ゲーム中", "主要入力を与える", "何らかの状態・描画が変化する",
                "画面の変化")
        if not _has_winlose():
            add("win_lose", "勝敗/終了条件でゲームが終了する",
                "終了条件の直前", "終了条件を満たす", "gameOver=true になる",
                "終了表示")
        extraction = "deterministic+ai+fallback" if ai_used else "fallback_minimum"
    elif ai_used:
        extraction = "deterministic+ai"
    ledger = {"task_id": task.get("id"), "title": task.get("title", ""),
              "created_at": _now(),
              "source": "requirement ledger (Phase 2, verification side)",
              "extraction": extraction, "hp_fields": hp_fields,
              "requirements": reqs}
    if "fallback" in extraction:
        ledger["fallback_note"] = (
            "決定的抽出（＋AI抽出）でも入力/勝敗の要求が不足した分を、"
            "最小セット（初期状態＋入力反応＋勝敗）で補った。この台帳の"
            "プローブは最小限であり、不足分は対応ゲートで扱う。")
    return ledger


def _req_action(req):
    """Best observable action for a requirement: tap its button area,
    press its key, else tap the screen centre."""
    area = req.get("tap_area")
    if area:
        cx = area["x"] + area["w"] // 2
        cy = area["y"] + area["h"] // 2
        return [{"type": "pointerdown", "x": cx, "y": cy, "at_frame": 0},
                {"type": "pointerup", "x": cx, "y": cy, "at_frame": 8}]
    key = req.get("input")
    if key and len(str(key)) == 1 and str(key).isalpha():
        code = "Key" + str(key).upper()
        return [{"type": "keydown", "code": code, "at_frame": 0},
                {"type": "keyup", "code": code, "at_frame": 8}]
    return [{"type": "pointerdown", "x": 240, "y": 400, "at_frame": 0},
            {"type": "pointerup", "x": 240, "y": 400, "at_frame": 8}]


def _main_action(ledger):
    for r in ledger.get("requirements", []):
        if r["category"] == "input_response":
            return _req_action(r)
    return _req_action({})


def _hp_target(req):
    """Decide whose HP a damage requirement reduces. Returns
    "player", "enemy", or None when it cannot be decided
    deterministically (the caller must then leave the requirement
    uncovered so the coverage gate stops it, never guess).

    Task 103 R9: the requirement '相手の攻撃が当たるとプレイヤーの
    体力が減る' (the opponent's attack hits -> the PLAYER's HP drops)
    was misread as an enemy-HP requirement because the sentence starts
    with 相手 — the attacker, not the HP owner. The decider is the HP
    field named for the HP that decreases (expected_state first),
    never the actor mentioned first."""
    text = "%s %s" % (req.get("expected_state") or "",
                      req.get("description") or "")
    has_p = "playerHp" in text
    has_e = "enemyHp" in text
    if has_p and not has_e:
        return "player"
    if has_e and not has_p:
        return "enemy"
    if has_p and has_e:
        return None
    if re.search(r"(プレイヤー|自分|自機)[^。]{0,12}(体力|HP)[^。]{0,8}減", text):
        return "player"
    if re.search(r"(相手|敵)[^。]{0,8}(体力|HP)[^。]{0,8}減", text):
        return "enemy"
    if "被弾" in text:
        # In this ledger's vocabulary 被弾 always means the player
        # side takes the hit.
        return "player"
    return None


def build_probes_from_requirements(ledger, rule_ids):
    """One probe per ledger requirement, built from the genre-free
    probe-type skeletons in probe_types.json. Expectations are limited
    to what probes.js can observe: __gameState public values (incl.
    playerHp/enemyHp), drawn texts and the draw signature. A
    requirement whose effect cannot be observed gets a probe that
    fails rather than one that silently passes."""
    reqs = ledger.get("requirements") or []
    hp = ledger.get("hp_fields") or {}
    base = {"enemies": [], "obstacles": [], "score": 0, "gameOver": False}
    if "player" in hp:
        base["playerHp"] = 10
    if "enemy" in hp:
        base["enemyHp"] = 10
    main_action = _main_action(ledger)
    probes = []

    for i, r in enumerate(reqs):
        rid = rule_ids[i]
        cat = r["category"]

        def P(kind, setup, actions, frames, expect):
            probes.append({"rule_id": rid, "req_id": r["id"], "kind": kind,
                           "function": "update", "setup": setup,
                           "actions": actions, "frames": frames,
                           "expect": expect})

        if cat == "initial":
            P("initial_state", dict(base), [], 2,
              {"score": 0, "gameOver": False})
        elif cat == "input_response":
            P("input_response", dict(base), _req_action(r), 24,
              {"state_changed": True})
        elif cat == "hold_release":
            area = r.get("tap_area")
            key = r.get("input")
            if area:
                cx = area["x"] + area["w"] // 2
                cy = area["y"] + area["h"] // 2
                act = [{"type": "pointerdown", "x": cx, "y": cy, "at_frame": 0},
                       {"type": "pointerup", "x": cx, "y": cy, "at_frame": 190}]
            elif key and len(str(key)) == 1:
                code = "Key" + str(key).upper()
                act = [{"type": "keydown", "code": code, "at_frame": 0},
                       {"type": "keyup", "code": code, "at_frame": 190}]
            else:
                act = []
            exp = {"player_hp_eq_before": True} if "player" in hp else {"gameOver": False}
            P("hold_release", dict(base), act, 200, exp)
        elif cat == "directional":
            for code in ("ArrowLeft", "ArrowRight"):
                act = [{"type": "keydown", "code": "KeyY", "at_frame": 0},
                       {"type": "keydown", "code": code, "at_frame": 0},
                       {"type": "keyup", "code": code, "at_frame": 10},
                       {"type": "keyup", "code": "KeyY", "at_frame": 10}]
                P("directional", dict(base), act, 24, {"state_changed": True})
        elif cat == "opponent_autonomy":
            P("opponent_autonomy", dict(base), [], 260, {"state_changed": True})
        elif cat == "state_transition":
            target = _hp_target(r)
            hp_related = ("体力" in r["description"] or "HP" in r["description"]
                          or "体力" in (r.get("expected_state") or "")
                          or "HP" in (r.get("expected_state") or ""))
            if target == "enemy" and "enemy" in hp:
                P("state_transition", dict(base), main_action, 24,
                  {"enemy_hp_lt_before": True})
            elif target == "player" and "player" in hp:
                P("state_transition", dict(base), [], 260,
                  {"player_hp_lt_before": True})
            elif hp_related and target is None:
                # Whose HP drops cannot be decided: emit no probe so
                # the coverage gate flags this rule as uncovered
                # instead of a guessed expectation passing/failing
                # for the wrong reason (task 103 R9 fix, 2026-12-09).
                r["probe_unresolved"] = "hp_target_ambiguous"
            elif hp_related and target is not None and target not in hp:
                r["probe_unresolved"] = "hp_field_not_declared"
            else:
                P("state_transition", dict(base), main_action, 24,
                  {"state_changed": True})
        elif cat == "ui_sync":
            exp = {"text_changed": True}
            # Only tie the gauge probe to a specific HP when the
            # target is decidable (task 103 R9 class of bug): the
            # main action is the player's attack, so an enemy target
            # is observable here; anything else is judged by the
            # display text change alone, never by a guessed HP.
            if _hp_target(r) == "enemy" and "enemy" in hp:
                exp["enemy_hp_lt_before"] = True
            P("ui_sync", dict(base), main_action, 24, exp)
        elif cat == "visible_feedback":
            P("visible_feedback", dict(base), main_action, 24,
              {"draw_changed": True})
        elif cat == "collision":
            if any(w in r["description"] for w in ("パンチ", "攻撃", "当てる")):
                P("collision", dict(base), main_action, 24,
                  {"state_changed": True})
            else:
                setup = dict(base)
                setup["player"] = {"x": 200, "y": 600, "w": 48, "h": 64}
                setup["enemies"] = [{"x": 205, "y": 610, "w": 56, "h": 56,
                                     "alive": True}]
                P("collision", setup, [], 4, {"state_changed": True})
        elif cat == "win_lose":
            if "enemy" in hp:
                s1 = dict(base)
                s1["enemyHp"] = 1
                P("win_lose", s1, main_action, 24, {"gameOver": True})
            if "player" in hp:
                s2 = dict(base)
                s2["playerHp"] = 1
                P("win_lose", s2, [], 260, {"gameOver": True})
            if "enemy" not in hp and "player" not in hp:
                P("win_lose", dict(base), main_action, 24,
                  {"state_changed": True})
    return probes


def ledger_spec_and_probes(task_id, ledger):
    """Turn a requirement ledger into the spec.json / probes.json pair
    the existing gates consume (rule IDs R1.. in ledger order)."""
    reqs = ledger.get("requirements") or []
    if not reqs:
        return None, None
    rules = []
    for i, r in enumerate(reqs):
        rules.append({"id": "R%d" % (i + 1), "kind": r["category"],
                      "description": r["description"],
                      "expected": {"category": r["category"],
                                   "observable": r["observable"]},
                      "function": "update"})
    spec = {"task_id": task_id, "title": ledger.get("title", ""),
            "genre": "要求台帳（ジャンル非依存）",
            "controls": [r["description"] for r in reqs
                         if r["category"] in ("input_response", "hold_release",
                                              "directional")],
            "win_lose": next((r["description"] for r in reqs
                              if r["category"] == "win_lose"),
                             "勝敗条件は要求台帳参照"),
            "rules": rules, "fixed_at": _now(),
            "source": "requirement ledger (Phase 2)"}
    doc = {"task_id": task_id, "created_at": _now(),
           "note": "要求台帳から共通プローブ型で生成（Phase 2）。生成役は編集不可（ハッシュで凍結）",
           "probes": build_probes_from_requirements(
               ledger, [r["id"] for r in rules])}
    unresolved = [{"rule": rules[i]["id"], "req": reqs[i]["id"],
                   "reason": reqs[i].get("probe_unresolved")}
                  for i in range(len(reqs)) if reqs[i].get("probe_unresolved")]
    if unresolved:
        spec["unresolved_rules"] = unresolved
    return spec, doc


# ------------------------------------------------- Phase 3: learning ----
PROBE_TYPES_PATH = os.path.join(BASE_DIR, "probe_types.json")
INCIDENTS_PATH = os.path.join(LIBRARY_DIR, "incidents.json")


def load_probe_types():
    if os.path.exists(PROBE_TYPES_PATH):
        try:
            return json.load(open(PROBE_TYPES_PATH, encoding="utf-8"))
        except Exception:
            pass
    return {"version": 1, "types": [
        {"category": c, "stage": "candidate", "description": "",
         "skeleton": {}, "history": []} for c in REQ_CATEGORIES]}


def save_probe_types(data):
    data["updated_at"] = _now()
    with open(PROBE_TYPES_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    return data


def register_probe_type(category, description="", skeleton=None):
    """New probe types always enter as candidate; promotion happens
    only through evaluate_probe_type_promotions()."""
    data = load_probe_types()
    for t in data["types"]:
        if t["category"] == category:
            return t
    t = {"category": category, "stage": "candidate",
         "description": description, "skeleton": skeleton or {},
         "history": [{"at": _now(), "event": "candidateとして新規登録"}]}
    data["types"].append(t)
    save_probe_types(data)
    return t


def evaluate_probe_type_promotions(evidence):
    """evidence: [{category, task_id, probe_passed, mutant_detected}].
    candidate -> validated: one task with pass + mutant detection.
    validated -> formal: two distinct tasks with pass + detection.
    One stage per call; never demotes. Returns the list of changes."""
    data = load_probe_types()
    by_cat = {}
    for e in evidence or []:
        if e.get("probe_passed") and e.get("mutant_detected"):
            by_cat.setdefault(e["category"], set()).add(e.get("task_id"))
    changes = []
    for t in data["types"]:
        tasks = sorted(x for x in by_cat.get(t["category"], set())
                       if x is not None)
        if t["stage"] == "candidate" and len(tasks) >= 1:
            t["stage"] = "validated"
            t.setdefault("history", []).append(
                {"at": _now(), "tasks": tasks,
                 "event": "validatedへ昇格（プローブ合格＋ミュータント検出の実績）"})
            changes.append({"category": t["category"], "to": "validated"})
        elif t["stage"] == "validated" and len(tasks) >= 2:
            t["stage"] = "formal"
            t.setdefault("history", []).append(
                {"at": _now(), "tasks": tasks,
                 "event": "formalへ昇格（2タスク以上で合格＋検出の実績）"})
            changes.append({"category": t["category"], "to": "formal"})
    if changes:
        save_probe_types(data)
    return changes


def load_incidents():
    if os.path.exists(INCIDENTS_PATH):
        try:
            return json.load(open(INCIDENTS_PATH, encoding="utf-8"))
        except Exception:
            pass
    return {"incidents": []}


def register_incident(incident):
    """Structured failure record (Phase 3): failure_class, symptoms,
    missed_by, root_causes, new_checks. Idempotent by incident id."""
    data = load_incidents()
    ids = [i.get("id") for i in data["incidents"]]
    if incident.get("id") in ids:
        data["incidents"][ids.index(incident["id"])].update(incident)
    else:
        data["incidents"].append(incident)
    os.makedirs(LIBRARY_DIR, exist_ok=True)
    with open(INCIDENTS_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    return incident


EXTENDED_MUTANT_MODES = ("no_input", "freeze_enemies", "no_damage",
                         "ui_freeze", "nan_items", "no_spawn", "draw_bg")


def mutant_score(task_id, html_path, probes_path=None, out_path=None,
                 modes=EXTENDED_MUTANT_MODES):
    """Phase 3 (2026-12-08): Mutation Score for a probe set. Sabotage
    runs on the harness only; the game file is never modified. A mode
    is applicable when at least one probe passed on the original, and
    detected when at least one originally-passing probe fails under
    it. Score = detected / applicable modes."""
    try:
        _v, orig = _run_probes_raw(task_id, html_path,
                                   probes_path=probes_path)
    except Exception as e:
        return {"error": "original run failed: %s" % e}
    orig_ok = [bool(r.get("ok")) for r in orig]
    report = {"task_id": int(task_id), "at": _now(), "modes": {},
              "original_passed_probes": sum(orig_ok),
              "total_probes": len(orig_ok)}
    applicable = detected = 0
    for mode in modes:
        try:
            _v, res = _run_probes_raw(task_id, html_path, mutant=mode,
                                      probes_path=probes_path)
        except Exception as e:
            report["modes"][mode] = {"error": str(e)}
            continue
        if not orig_ok or not any(orig_ok):
            report["modes"][mode] = {"applicable": False,
                                     "note": "no probe passed on original"}
            continue
        applicable += 1
        m_ok = [bool(r.get("ok")) for r in res]
        caught = [i for i in range(min(len(orig_ok), len(m_ok)))
                  if orig_ok[i] and not m_ok[i]]
        report["modes"][mode] = {"applicable": True,
                                 "detected": bool(caught),
                                 "caught_probe_indexes": caught}
        if caught:
            detected += 1
    report["applicable_modes"] = applicable
    report["detected_modes"] = detected
    report["mutation_score"] = (detected / applicable) if applicable else None
    if out_path:
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
    return report


# ------------------------------------------------ Phase 4: observation ----
OBSERVE_JS = os.path.join(BASE_DIR, "runtime_observe.js")


def runtime_observe(task_id, html_path, config=None, out_path=None):
    """Phase 4 (2026-12-08) runtime observation, kept separate from
    deterministic probe results. No real browser exists on this host
    (no chromium / playwright / puppeteer), so observation runs on the
    probes harness: pointer inputs are fired at the control areas and
    screen change is measured as draw-call differences instead of
    screenshots. The record says so honestly (real_browser: false)."""
    if not os.path.exists(NODE_BIN) or not os.path.exists(OBSERVE_JS):
        return {"status": "error", "real_browser": False,
                "error": "observe runner unavailable (node)"}
    import tempfile
    cfg_path = None
    try:
        args = [NODE_BIN, OBSERVE_JS, html_path]
        if config:
            with tempfile.NamedTemporaryFile("w", suffix=".json",
                                             delete=False,
                                             encoding="utf-8") as f:
                json.dump(config, f)
                cfg_path = f.name
            args.append(cfg_path)
        r = subprocess.run(args, capture_output=True, text=True, timeout=120)
        out = (r.stdout or "").strip()
    except Exception as e:
        return {"status": "error", "real_browser": False, "error": str(e)}
    finally:
        if cfg_path:
            try:
                os.unlink(cfg_path)
            except Exception:
                pass
    rec = None
    for ln in out.split("\n"):
        if ln.startswith("OBSERVE_RESULT "):
            try:
                rec = json.loads(ln[len("OBSERVE_RESULT "):])
            except Exception:
                pass
    if rec is None:
        return {"status": "error", "real_browser": False,
                "error": "no OBSERVE_RESULT", "raw": out[-300:]}
    rec["task_id"] = int(task_id)
    rec["at"] = _now()
    if out_path:
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(rec, f, ensure_ascii=False, indent=2)
    return rec
