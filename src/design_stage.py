"""Design-document stage for secret-base games (2026-12-11).

User decision: before code generation, staff (planning: Noah,
Gemini preferred) write and freeze a design document. Muse owns
only the form and the mechanical checking -- never an individual
game's design content, and never game code.

Contents: DESIGN_SCHEMA / design_template() (the form),
validate_design() (mechanical check naming every gap),
build_rejection_message(), build_approval_summary(),
build_design_prompt() (text only; never sent here),
load/check helpers for artifacts/task-<id>/design.json.
Local and deterministic. No AI calls, no network.

Lessons baked in (task 118 diagnosis):
  - Every function must declare a return value, orchestrators
    included (update returns an event list). No return = error.
  - One function owning most rules is an error naming it.
  - Timing is seconds only; ms-looking values are named.
  - Hit rules must state distance/overlap, threshold, boundary,
    guard/dodge handling.
  - Example setups must not contradict declared invariants.
"""
import hashlib
import json
import math
import os
import re

try:
    import design_lessons as _lessons
except Exception:  # ledger is an aid, never a hard dependency
    _lessons = None
try:
    import design_parts as _parts
except Exception:  # catalog is an aid, never a hard dependency
    _parts = None

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

REQUIRED_SECTIONS = (
    "layout", "hit_rules", "input_map", "timing",
    "state", "transitions", "functions", "rules",
)
SHELL_HELPERS = ("hit", "clamp", "rand", "consumeTap")
STATE_TYPES = ("number", "boolean", "string", "array", "object")
HIT_KINDS = ("distance", "overlap")
BOUNDARIES = ("inclusive", "exclusive")
NO_RETURN = ("", "none", "void", "null", "undefined", "なし", "無し", "-")
RULE_CONCENTRATION_LIMIT = 0.5
TIMING_MS_SUSPECT_SECONDS = 100
TIMING_LONG_SECONDS = 30
# Function kinds (2026-12-11 strengthening). The design form asks
# every function to declare kind; the four shell-facing roles must
# each be present at least once, or generation has nobody to run
# the frame loop / draw / initialise / publish state (task 127
# had only input handlers). Kind may be inferred from an
# unambiguous name/role for older designs, but the prompt asks
# for the explicit field.
FUNCTION_KINDS = ("orchestrator", "draw", "init", "state_public",
                  "logic", "input", "hit", "other")
REQUIRED_FUNCTION_KINDS = {
    "orchestrator": "束ね役(update相当・毎フレーム全体を進める)",
    "draw": "描画(draw相当)",
    "init": "初期化(init相当)",
    "state_public": "状態公開(__gameState相当)",
}
RESET_TRIGGER_WORDS = (
    "tap", "タップ", "click", "クリック", "key", "キー",
    "button", "ボタン", "押", "入力", "もう一度", "再挑戦",
    "retry", "restart_button", "reset_button")
END_STATE_NAMES = ("gameover", "isgameover", "ended", "isended",
                   "finished", "isfinished", "gameended")
# Semantic checks (2026-12-12, user decision): existence/consistency
# checks alone let task 127 pass with attacks that could never land
# (initial distance 165px > range 150px, no approach), key-only
# dodge on a phone game, an orphan hit function nobody calls,
# timings with no timer state, and a reset with no handler.
# Target device is a DEFAULT, not a fixation: smartphone (vertical
# 480x800, tap) unless the request declares otherwise (keyboard/pc).
DEFAULT_TARGET_DEVICE = "smartphone"
TARGET_DEVICE_ALIASES = {
    "smartphone": "smartphone", "phone": "smartphone",
    "mobile": "smartphone", "touch": "smartphone",
    "スマホ": "smartphone",
    "keyboard": "keyboard", "pc": "keyboard",
    "desktop": "keyboard", "キー": "keyboard",
}
TARGET_DEVICE_LABELS = {
    "smartphone": "smartphone（スマホ・縦画面480×800・タップ操作が既定）",
    "keyboard": "keyboard（PC・キー操作。依頼時に宣言された例外）",
}
# State roles (2026-12-12, user decision: remove meaning
# mismatches). Existence checks alone let an approach declaration
# point at playerHp (hit points) as "the state that closes the
# distance": the name existed, so it passed. States therefore
# declare a role; approach.state must be position/distance and
# timing.timer_state must be timer. The role is never inferred
# from the name -- inference would let the mismatch back in.
# kind stays as before (normal/end); role is a separate field.
STATE_ROLES = ("hp", "position", "distance", "timer", "flag",
               "score", "phase", "other")
STATE_ROLE_LABELS = {
    "hp": "体力", "position": "位置", "distance": "距離",
    "timer": "タイマー", "flag": "フラグ", "score": "スコア",
    "phase": "局面", "other": "その他",
}
APPROACH_STATE_ROLES = ("position", "distance")
# Assumption traceability (2026-12-12, user decision): assumptions
# were display-only free text, so a design could silently trade
# an assumption away (task 127: "initially in range" became
# out-of-range + approach; "60s limit" had no timing entry;
# reset tap sat top-left, not on the result screen) and still
# pass.  Every assumption now declares kind/value/refs pointing
# at the design elements where it materialises; the machine
# checks the refs exist and the values agree.  Kinds outside
# the vocabulary must be declared kind="unchecked" explicitly:
# they pass only with a warning and a visible mark in the
# approval summary -- never silently.
ASSUMPTION_KINDS = (
    "time_limit", "timing_value", "initial_in_range",
    "hit_threshold", "damage", "reset_input", "input_device",
    "state_initial", "unchecked")
ASSUMPTION_KIND_LABELS = {
    "time_limit": "制限時間（秒）= timing項目のseconds",
    "timing_value": "時間の値（秒）= timing項目のseconds",
    "initial_in_range": "初期配置が射程内（refs=hit_rules、"
                        "valueは任意で閾値）",
    "hit_threshold": "射程・閾値 = hit_rulesのthreshold",
    "damage": "ダメージ量 = hit_rulesのdamage",
    "reset_input": "リセット入力（refs=input_map、対象画面要素は"
                   "layout.entitiesで併記し領域の重なりを照合）",
    "input_device": "操作デバイス = target_device"
                    "（refs=input_map併記でarea/keyも照合）",
    "state_initial": "状態の初期値 = stateのinitial",
    "unchecked": "機械照合なし（目視確認。要約に印が出る）",
}
# Approach distance-state initial value vs placement distance:
# absolute tolerance in px (rounding of hand-written initials).
APPROACH_DISTANCE_TOLERANCE_PX = 2.0


def _state_role(state):
    """Declared role of a state entry, or None. No name inference.
    kind is accepted only when it itself is a role word (kind
    normally holds normal/end, which are not roles)."""
    if not isinstance(state, dict):
        return None
    role = str(state.get("role") or "").strip().lower()
    if role:
        return role
    kind = str(state.get("kind") or "").strip().lower()
    return kind if kind in STATE_ROLES else None


def _artifact_dir(task_id):
    return os.path.join(BASE_DIR, "artifacts", "task-%d" % task_id)


DESIGN_SCHEMA = {
    "schema_version": 1,
    "sections": {
        "target_device": "対象デバイス: smartphone（既定）/ keyboard。"
                         "未宣言はsmartphone扱い",
        "assumptions": "仮定一覧: [{item,assumed,reason,kind,value,"
                       "refs}] 仕様に無く推奨案を採用した点。kindは"
                       "time_limit/timing_value/initial_in_range/"
                       "hit_threshold/damage/reset_input/"
                       "input_device/state_initial/unchecked。"
                       "refsは設計要素への参照（例 timing:match_time、"
                       "hit_rules:H1、input_map:tap:Reset、"
                       "layout.entities:ui_result、state:playerHp、"
                       "target_device）で、実在と値の一致を機械照合"
                       "する。kindなし・参照なしは不合格。語彙に無い"
                       "仮定はkind=uncheckedと明示する（警告＋承認"
                       "要約に【未照合】印）",
        "loop": "メインループ: {caller,update,draw} 毎フレーム"
                "update（orchestrator）とdrawを呼ぶ宣言。callerは"
                "frame_loop等の呼び出し元。loop宣言も呼び出し元も"
                "無いupdate/drawは不合格",
        "layout": "配置: screen{w,h}, entities[{name,x,y,w,h}]",
        "hit_rules": "当たり判定: kind, metric, threshold, boundary, "
                     "guard_effect, dodge_effect, function, damage"
                     "（1発のダメージ量。仮定kind=damageの照合先）, "
                     "approach"
                     "（初期配置が射程外なら近づく手段"
                     "{function,state,description}必須。stateは"
                     "role=position/distance、射程内ならapproach"
                     "宣言自体が矛盾で不合格）",
        "input_map": "入力対応: input, action, function, area/key。"
                     "smartphoneでは全件area必須、keyboardでは全件key必須",
        "timing": "時間: [{name, seconds, timer_state}] 秒単位に統一。"
                  "範囲は {name,min_seconds,max_seconds,random,"
                  "timer_state}。timer_stateはrole=timerの宣言済み"
                  "状態で書き手必須。時間ごとに専用とし、別の時間を"
                  "数えている状態を共有・流用しない",
        "state": "状態: [{name,type,initial,writers,readers,kind,"
                 "role}] roleは hp/position/distance/timer/flag/"
                 "score/phase/other（意味の役割。名前から推測しない）。"
                 "終了状態は kind=end、role=flag",
        "transitions": "遷移: [{id,from,to,condition,kind,function,input}]"
                       " リセットは担当関数と対応するinput_map必須",
        "functions": "関数契約: [{name,kind,role,args,returns,"
                     "reads,writes,calls,rules,examples}] kindは"
                     "orchestrator/draw/init/state_public/logic/"
                     "input/hit/other。必須4役割を各1つ以上",
        "rules": "全ルール: [{id,description,function}]",
        "invariants": "(任意) [{id,description,state,"
                      "must_not_be_empty}]",
    },
}


def design_template():
    """Empty skeleton for the staff designer. Form only."""
    return {
        "schema_version": 1,
        "title": "<ゲーム名>",
        "target_device": "smartphone",
        "assumptions": [
            {"item": "<仕様に無かった観点>",
             "assumed": "<採用した推奨案>",
             "reason": "<理由>",
             "kind": "<仮定の種類（語彙は厳守事項）>",
             "value": "<照合する値>",
             "refs": ["timing:<名前>"]},
        ],
        "loop": {"caller": "frame_loop",
                 "update": "<毎フレーム呼ぶorchestrator関数名>",
                 "draw": "<毎フレーム呼ぶdraw関数名>"},
        "layout": {
            "screen": {"w": 480, "h": 800},
            "entities": [
                {"name": "<entity>", "x": 0, "y": 0, "w": 0, "h": 0},
            ],
        },
        "hit_rules": [
            {"id": "H1", "attacker": "<entity>", "target": "<entity>",
             "kind": "distance", "metric": "<何と何の距離か>",
             "threshold": 0, "boundary": "inclusive",
             "guard_effect": "<ガード時の扱い>",
             "dodge_effect": "<回避時の扱い>",
             "function": "<判定する関数名>",
             "damage": 1,
             "approach": {"function": "<近づく処理の担当関数>",
                          "state": "<距離を変える状態（role=position/distance）>",
                          "description": "<どう近づくか。"
                          "初期配置が射程内なら省略可>"}},
        ],
        "input_map": [
            {"input": "tap:<ボタン名>", "action": "<アクション>",
             "function": "<処理する関数名>",
             "area": {"x": 0, "y": 0, "w": 0, "h": 0}},
            {"input": "tap:reset_button", "action": "reset",
             "function": "<リセット担当関数>",
             "area": {"x": 0, "y": 0, "w": 0, "h": 0}},
        ],
        "timing": [{"name": "<名前>", "seconds": 0.0,
                    "timer_state": "<時間を数える状態名（role=timer）>"},
                   {"name": "<範囲の名前>", "min_seconds": 0.0,
                    "max_seconds": 0.0, "random": True,
                    "timer_state": "<時間を数える状態名（role=timer）>"}],
        "state": [
            {"name": "<変数名>", "type": "number", "initial": 0,
             "kind": "normal",
             "role": "<hp/position/distance/timer/flag/score/"
                     "phase/other>",
             "writers": ["<書く関数>"], "readers": ["<読む関数>"]},
            {"name": "gameOver", "type": "boolean",
             "initial": False, "kind": "end", "role": "flag",
             "writers": ["<終了を書く関数>"],
             "readers": ["<読む関数>"]},
        ],
        "transitions": [
            {"id": "T1", "from": "playing", "to": "gameOver",
             "condition": "<終了条件>", "kind": "terminal"},
            {"id": "T2", "from": "gameOver", "to": "playing",
             "condition": "<タップ等の操作でリセット>",
             "kind": "reset",
             "function": "<リセット担当関数>",
             "input": "tap:reset_button"},
        ],
        "functions": [
            {"name": "<関数名>",
             "kind": "<orchestrator/draw/init/state_public/"
                     "logic/input/hit/other>",
             "role": "<役割は1つだけ>",
             "args": [{"name": "<引数>", "type": "number"}],
             "returns": {"type": "<戻り値の型>",
                         "description": "<何を返すか>"},
             "reads": [], "writes": [], "calls": [],
             "rules": ["R1"],
             "examples": [
                 {"rule": "R1", "given": {}, "when": "<呼び方>",
                  "then": {"returns": "<期待する戻り値>",
                           "state": {}}},
             ]},
        ],
        "rules": [
            {"id": "R1", "description": "<ルール>",
             "function": "<担当関数>"},
        ],
        "invariants": [],
    }


class _Issues(object):
    def __init__(self):
        self.errors = []
        self.warnings = []

    def error(self, code, path, message):
        self.errors.append({"code": code, "path": path,
                            "message": message})

    def warn(self, code, path, message):
        self.warnings.append({"code": code, "path": path,
                              "message": message})


def _is_number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _nonempty_str(v):
    return isinstance(v, str) and bool(v.strip())


def _as_list(v):
    return v if isinstance(v, list) else []


def normalize_target_device(raw):
    """Canonical target device, DEFAULT when undeclared, None when
    declared but not a known value."""
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return DEFAULT_TARGET_DEVICE
    return TARGET_DEVICE_ALIASES.get(str(raw).strip().lower())


def _target_device_of(design):
    return normalize_target_device(
        (design or {}).get("target_device"))


def _assumption_texts(design):
    """Assumptions as display lines, including the traceability
    declaration (kind/value/refs) or the unchecked mark, so the
    approval summary and prompts never drop it."""
    out = []
    for a in _as_list((design or {}).get("assumptions")):
        if isinstance(a, str) and a.strip():
            out.append(a.strip()
                       + "【未照合・目視確認（kind未宣言）】")
        elif isinstance(a, dict):
            item = a.get("item") or a.get("topic") or ""
            assumed = (a.get("assumed") or a.get("decision")
                       or a.get("text") or "")
            reason = a.get("reason") or ""
            line = " / ".join(str(x) for x in
                              (item, assumed) if str(x).strip())
            if reason:
                line += "（理由: %s）" % reason
            kind = str(a.get("kind") or "").strip().lower()
            if kind == "unchecked":
                line += "【未照合・目視確認】"
            elif kind:
                refs = ",".join(str(r) for r in
                                _as_list(a.get("refs")))
                line += " [照合: kind=%s%s%s]" % (
                    kind,
                    (" value=%s" % a.get("value"))
                    if "value" in a else "",
                    (" refs=%s" % refs) if refs else " refsなし")
            else:
                line += "【未照合・目視確認（kind未宣言）】"
            if line.strip():
                out.append(line)
    return out


def _type_matches(type_name, value):
    if type_name == "number":
        return _is_number(value)
    if type_name == "boolean":
        return isinstance(value, bool)
    if type_name == "string":
        return isinstance(value, str)
    if type_name == "array":
        return isinstance(value, list)
    if type_name == "object":
        return isinstance(value, dict)
    return False



def _norm_name(v):
    return re.sub(r"[^0-9a-z]+", "", str(v or "").lower())


def _function_kind(f):
    """Declared kind, else inferred from an unambiguous name/role.
    Returns None when neither says (caller warns / required-role
    check then fails if nobody covers the role)."""
    kind = str((f or {}).get("kind") or "").strip().lower()
    if kind in FUNCTION_KINDS:
        return kind
    name = str((f or {}).get("name") or "")
    role = str((f or {}).get("role") or "")
    low = name.lower()
    if name == "__gameState" or "状態公開" in role:
        return "state_public"
    if low in ("update", "tick", "step") or "束ね" in role \
            or "毎フレーム" in role:
        return "orchestrator"
    if low in ("draw", "render") or low.startswith("draw") \
            or "描画" in role:
        return "draw"
    if low in ("init", "setup", "initialize", "startgame") \
            or "初期化" in role:
        return "init"
    if "判定" in role or "hit" in low or "inrange" in low:
        return "hit"
    if low.startswith(("handle", "on")) or "入力" in role:
        return "input"
    return None


def _box(e):
    try:
        return (float(e["x"]), float(e["y"]),
                float(e["w"]), float(e["h"]))
    except Exception:
        return None


def _box_overlap_area(a, b):
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    ox = min(ax + aw, bx + bw) - max(ax, bx)
    oy = min(ay + ah, by + bh) - max(ay, by)
    return ox * oy if ox > 0 and oy > 0 else 0.0


def _metric_value(metric, a, b):
    """Initial-placement value of a hit metric, or None when the
    metric text is not machine-readable. Recognised spellings are
    named in the prompt: center_distance / vertical_gap /
    horizontal_gap / box_gap (Japanese equivalents accepted)."""
    m = str(metric or "").lower()
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    if "center" in m or "中心" in m:
        return math.hypot((ax + aw / 2) - (bx + bw / 2),
                          (ay + ah / 2) - (by + bh / 2))
    if "vertical" in m or "縦" in m or "垂直" in m:
        return max(0.0, max(ay, by) - min(ay + ah, by + bh))
    if "horizontal" in m or "横" in m or "水平" in m:
        return max(0.0, max(ax, bx) - min(ax + aw, bx + bw))
    if "box_gap" in m or "edge" in m or "端" in m or "間隔" in m \
            or "gap" in m:
        dx = max(0.0, max(ax, bx) - min(ax + aw, bx + bw))
        dy = max(0.0, max(ay, by) - min(ay + ah, by + bh))
        return math.hypot(dx, dy)
    return None


def _timing_entries(design):
    timing = (design or {}).get("timing")
    if isinstance(timing, dict):
        return [{"name": k, "seconds": v}
                for k, v in timing.items()]
    return [t for t in _as_list(timing) if isinstance(t, dict)]


def _timing_range_of(entry):
    """(min, max) when an entry represents a range, else None.
    Accepted: min_seconds/max_seconds, seconds=[min,max],
    seconds={min,max}."""
    if _is_number(entry.get("min_seconds")) \
            and _is_number(entry.get("max_seconds")):
        return (float(entry["min_seconds"]),
                float(entry["max_seconds"]))
    sec = entry.get("seconds")
    if isinstance(sec, (list, tuple)) and len(sec) == 2 \
            and all(_is_number(v) for v in sec):
        return (float(sec[0]), float(sec[1]))
    if isinstance(sec, dict) and _is_number(sec.get("min")) \
            and _is_number(sec.get("max")):
        return (float(sec["min"]), float(sec["max"]))
    return None


def _matches(name, tokens):
    n = _norm_name(name)
    return any(_norm_name(t) and _norm_name(t) in n
               for t in (tokens or []))


def _validate_spec_numbers(iss, design, spec_numbers,
                           entity_by_name, state_by_name):
    """Compare design numbers against spec numbers supplied by the
    caller (never hard-coded here). spec_numbers shape:
      {"screen": {"w":480,"h":800},
       "timing_ranges": [{"name":..,"match":[tokens],
                          "min":1.6,"max":2.4}],
       "timing_values": [{"name":..,"match":[tokens],
                          "value":0.3}],
       "hit_thresholds": [{"name":..,"match":[tokens],
                           "value":150}],
       "state_initials": [{"name":..,"match":[tokens],
                           "value":10}],
       "entity_sizes": [{"name":..,"match":[tokens],
                         "w":60,"h":120}]}
    match tokens are substrings of the normalised design-side
    name; an empty match list means "all entries of that kind"."""
    if spec_numbers is None:
        return
    if not isinstance(spec_numbers, dict):
        iss.error("spec_numbers_shape", "spec_numbers",
                  "spec_numbers がオブジェクトではありません")
        return
    layout = design.get("layout") if isinstance(
        design.get("layout"), dict) else {}
    screen_spec = spec_numbers.get("screen")
    if isinstance(screen_spec, dict):
        screen = layout.get("screen") or {}
        for k in ("w", "h"):
            if _is_number(screen_spec.get(k)) \
                    and screen.get(k) != screen_spec[k]:
                iss.error("spec_screen_mismatch",
                          "spec_numbers.screen." + k,
                          "仕様の画面 %s=%s に対し設計は %s です"
                          % (k, screen_spec[k], screen.get(k)))
    entries = _timing_entries(design)
    for spec in _as_list(spec_numbers.get("timing_ranges")):
        if not isinstance(spec, dict):
            continue
        label = spec.get("name") or "timing_range"
        lo, hi = spec.get("min"), spec.get("max")
        if not (_is_number(lo) and _is_number(hi)):
            continue
        hits = [t for t in entries
                if _matches(t.get("name"), spec.get("match"))]
        ranged = [(t, _timing_range_of(t)) for t in hits]
        ranged = [(t, r) for t, r in ranged if r is not None]
        # also accept a min/max pair of fixed entries
        mins = [t for t in hits if "min" in _norm_name(t.get("name"))
                and _is_number(t.get("seconds"))]
        maxs = [t for t in hits if "max" in _norm_name(t.get("name"))
                and _is_number(t.get("seconds"))]
        if mins and maxs:
            ranged.append((mins[0], (float(mins[0]["seconds"]),
                                     float(maxs[0]["seconds"]))))
        if not hits:
            iss.error("spec_timing_missing",
                      "spec_numbers.timing_ranges." + str(label),
                      "仕様の時間範囲 %s（%s〜%s秒）に対応する"
                      "timing項目が設計にありません"
                      % (label, lo, hi))
        elif not ranged:
            fixed = hits[0].get("seconds")
            iss.error("spec_timing_range_fixed",
                      "spec_numbers.timing_ranges." + str(label),
                      "仕様の %s は %s〜%s秒の範囲（ランダム等）"
                      "なのに、設計の timing %s は固定 %s 秒に"
                      "なっています。min_seconds/max_seconds で"
                      "範囲として書くこと"
                      % (label, lo, hi, hits[0].get("name"), fixed))
        elif not any(abs(r[0] - lo) < 1e-9
                     and abs(r[1] - hi) < 1e-9 for _t, r in ranged):
            iss.error("spec_timing_range_mismatch",
                      "spec_numbers.timing_ranges." + str(label),
                      "仕様の %s は %s〜%s秒なのに、設計の範囲は"
                      "%s です" % (label, lo, hi,
                                   [r for _t, r in ranged]))
    for spec in _as_list(spec_numbers.get("timing_values")):
        if not isinstance(spec, dict) \
                or not _is_number(spec.get("value")):
            continue
        label = spec.get("name") or "timing_value"
        hits = [t for t in entries
                if _matches(t.get("name"), spec.get("match"))]
        if not hits:
            iss.error("spec_timing_missing",
                      "spec_numbers.timing_values." + str(label),
                      "仕様の時間 %s（%s秒）に対応するtiming項目が"
                      "設計にありません" % (label, spec["value"]))
        elif not any(_is_number(t.get("seconds"))
                     and abs(t["seconds"] - spec["value"]) < 1e-9
                     for t in hits):
            iss.error("spec_timing_value_mismatch",
                      "spec_numbers.timing_values." + str(label),
                      "仕様の %s は %s秒なのに、設計の timing は"
                      "%s です" % (label, spec["value"],
                                   [(t.get("name"),
                                     t.get("seconds"))
                                    for t in hits]))
    for spec in _as_list(spec_numbers.get("hit_thresholds")):
        if not isinstance(spec, dict) \
                or not _is_number(spec.get("value")):
            continue
        label = spec.get("name") or "hit_threshold"
        tokens = spec.get("match") or []
        hits = []
        for h in _as_list(design.get("hit_rules")):
            if not isinstance(h, dict):
                continue
            hay = " ".join(str(h.get(k) or "") for k in
                           ("id", "function", "attacker", "target"))
            if not tokens or _matches(hay, tokens):
                hits.append(h)
        if not hits:
            iss.error("spec_hit_missing",
                      "spec_numbers.hit_thresholds." + str(label),
                      "仕様の射程 %s（%s）に対応する当たり判定が"
                      "設計にありません" % (label, spec["value"]))
        for h in hits:
            if h.get("threshold") != spec["value"]:
                iss.error("spec_hit_threshold_mismatch",
                          "spec_numbers.hit_thresholds."
                          + str(label),
                          "仕様の %s は %s なのに、当たり判定 %s "
                          "の閾値は %s です"
                          % (label, spec["value"],
                             h.get("id"), h.get("threshold")))
    for spec in _as_list(spec_numbers.get("state_initials")):
        if not isinstance(spec, dict) or "value" not in spec:
            continue
        label = spec.get("name") or "state_initial"
        hits = [s for n, s in state_by_name.items()
                if _matches(n, spec.get("match"))]
        if not hits:
            iss.error("spec_state_missing",
                      "spec_numbers.state_initials." + str(label),
                      "仕様の初期値 %s（%s）に対応する状態変数が"
                      "設計にありません" % (label, spec["value"]))
        for s in hits:
            if s.get("initial") != spec["value"]:
                iss.error("spec_state_initial_mismatch",
                          "spec_numbers.state_initials."
                          + str(label),
                          "仕様の %s 初期値は %s なのに、状態 %s "
                          "の初期値は %s です"
                          % (label, spec["value"], s.get("name"),
                             s.get("initial")))
    for spec in _as_list(spec_numbers.get("entity_sizes")):
        if not isinstance(spec, dict):
            continue
        label = spec.get("name") or "entity_size"
        hits = [e for n, e in entity_by_name.items()
                if _matches(n, spec.get("match"))]
        if not hits:
            iss.error("spec_entity_missing",
                      "spec_numbers.entity_sizes." + str(label),
                      "仕様の大きさ %s に対応する配置要素が"
                      "設計にありません" % label)
        for e in hits:
            for k in ("w", "h"):
                if _is_number(spec.get(k)) \
                        and e.get(k) != spec[k]:
                    iss.error("spec_entity_size_mismatch",
                              "spec_numbers.entity_sizes."
                              + str(label),
                              "仕様の %s は %s=%s なのに、配置 %s "
                              "は %s=%s です"
                              % (label, k, spec[k],
                                 e.get("name"), k, e.get(k)))


# Ref collections an assumption may point at, per kind.  The ref
# spelling is "collection:key" (input keys themselves contain a
# colon, e.g. input_map:tap:Reset, so split only on the first).
_ASSUMPTION_REF_COLLECTIONS = {
    "time_limit": ("timing",),
    "timing_value": ("timing",),
    "initial_in_range": ("hit_rules",),
    "hit_threshold": ("hit_rules",),
    "damage": ("hit_rules",),
    "reset_input": ("input_map", "layout.entities"),
    "input_device": ("target_device", "input_map"),
    "state_initial": ("state",),
    "unchecked": ("timing", "hit_rules", "input_map",
                  "layout.entities", "state", "functions",
                  "transitions", "rules", "target_device"),
}
_ASSUMPTION_VALUE_KINDS = (
    "time_limit", "timing_value", "hit_threshold", "damage",
    "input_device", "state_initial")

# Kinds whose value is a number that must literally appear in
# the assumption text (assumed).  input_device carries a device
# name, reset_input carries no value; initial_in_range is
# checked only when a value is declared.
_ASSUMPTION_NUMERIC_KINDS = (
    "time_limit", "timing_value", "hit_threshold", "damage",
    "state_initial", "initial_in_range")


def _numbers_in_text(text):
    text = str(text or "").translate(str.maketrans(
        "０１２３４５６７８９．－", "0123456789.-"))
    out = []
    for raw in re.findall(r"-?\d+(?:\.\d+)?", text):
        value = float(raw)
        if value == int(value):
            value = int(value)
        if value not in out:
            out.append(value)
    return out


def _assumption_assumed_numbers(assumption):
    """Numbers in the assumption text itself (assumed; decision/
    text as legacy spellings).  item is only a label and reason
    is rationale, so numbers there do NOT count: task 127 picked
    damage=10 from reason "初期体力10" while assumed said
    "1発あたり1", and the old check (value vs design field
    only) let it through."""
    if not isinstance(assumption, dict):
        return _numbers_in_text(assumption)
    for key in ("assumed", "decision", "text"):
        if assumption.get(key):
            return _numbers_in_text(assumption[key])
    return []



def _assumption_ref_maps(design, entity_by_name, state_by_name,
                         fn_by_name):
    def by_key(rows, field):
        return {str(r[field]): r for r in rows
                if isinstance(r, dict) and r.get(field) is not None}
    transitions = {}
    for t in _as_list(design.get("transitions")):
        if isinstance(t, dict):
            if t.get("id"):
                transitions[str(t["id"])] = t
            if t.get("from") is not None \
                    and t.get("to") is not None:
                transitions["%s->%s" % (t["from"], t["to"])] = t
    return {
        "timing": by_key(_timing_entries(design), "name"),
        "hit_rules": by_key(_as_list(design.get("hit_rules")),
                            "id"),
        "input_map": by_key(_as_list(design.get("input_map")),
                            "input"),
        "layout.entities": dict(entity_by_name),
        "state": dict(state_by_name),
        "functions": dict(fn_by_name),
        "transitions": transitions,
        "rules": by_key(_as_list(design.get("rules")), "id"),
        "target_device": {"": design.get("target_device")},
    }


def _validate_assumptions(iss, design, entity_by_name,
                          state_by_name, fn_by_name,
                          target_device):
    """Traceability check: every assumption must say where in
    the design it materialises (kind/value/refs), and the
    referenced elements must exist and agree with the value.
    kind="unchecked" is the explicit escape hatch: warning +
    summary mark, never a silent pass."""
    maps = _assumption_ref_maps(design, entity_by_name,
                                state_by_name, fn_by_name)
    for i, a in enumerate(_as_list(design.get("assumptions"))):
        p = "assumptions[%d]" % i
        label = ""
        if isinstance(a, dict):
            label = a.get("item") or a.get("topic") or ""
        label = label or ("%d件目" % (i + 1))
        if not isinstance(a, dict):
            iss.error(
                "assumption_no_kind", p,
                "仮定「%s」にkindがありません。kind/value/refs"
                "で設計のどこに現れるか示すこと（語彙とrefs形式"
                "は依頼文の参照候補）。機械照合できない仮定は"
                "kind:\"unchecked\"と明示" % label)
            continue
        kind = str(a.get("kind") or "").strip().lower()
        if not kind:
            iss.error(
                "assumption_no_kind", p + ".kind",
                "仮定「%s」にkindがありません。kind/value/refs"
                "で設計のどこに現れるか示すこと（語彙とrefs形式"
                "は依頼文の参照候補）。機械照合できない仮定は"
                "kind:\"unchecked\"と明示" % label)
            continue
        if kind not in ASSUMPTION_KINDS:
            iss.error(
                "assumption_kind_unknown", p + ".kind",
                "仮定「%s」のkind「%s」は語彙 %s にありません。"
                "語彙に無い仮定は kind:\"unchecked\" と明示"
                "すること" % (label, kind,
                              "/".join(ASSUMPTION_KINDS)))
            continue
        if kind == "unchecked":
            iss.warn(
                "assumption_unchecked", p,
                "仮定「%s」は機械照合なし（kind=unchecked）"
                "です。承認時に目視で確認すること" % label)
        refs = a.get("refs")
        if kind != "unchecked" and not (
                isinstance(refs, list) and refs):
            iss.error(
                "assumption_no_refs", p + ".refs",
                "仮定「%s」（kind=%s）に対応する設計要素への"
                "参照refsがありません。名前一覧から選んで"
                "refs（例 %s）に書くこと。対応する要素が"
                "設計に無いなら、先にその要素を追加すること"
                % (label, kind,
                   {"time_limit": "timing:<制限時間のtiming名>",
                    "timing_value": "timing:<timing名>",
                    "initial_in_range": "hit_rules:H1",
                    "hit_threshold": "hit_rules:H1",
                    "damage": "hit_rules:H1",
                    "reset_input": "input_map:tap:Reset",
                    "input_device": "target_device",
                    "state_initial": "state:<状態名>"}.get(
                        kind, "collection:key")))
            continue
        if kind in _ASSUMPTION_VALUE_KINDS and "value" not in a:
            iss.error(
                "assumption_value_missing", p + ".value",
                "仮定「%s」（kind=%s）に照合する値valueが"
                "ありません" % (label, kind))
            continue
        if kind in _ASSUMPTION_NUMERIC_KINDS and "value" in a:
            # value must be a number written in the assumption
            # text itself.  No number in assumed is an error too
            # (write the number into assumed, or declare
            # unchecked): never a silent pass.  Several distinct
            # numbers leave which one value means ambiguous, so
            # warn (shown in the approval summary).
            text_numbers = _assumption_assumed_numbers(a)
            declared = a.get("value")
            if not _is_number(declared) or not any(
                    abs(float(declared) - float(n)) <= 1e-9
                    for n in text_numbers):
                iss.error(
                    "assumption_value_not_in_text", p + ".value",
                    "仮定「%s」（kind=%s）のvalue=%sは仮定文"
                    "（assumed）の数字%sにありません。valueは"
                    "assumedに書かれた数字から選ぶこと（理由文"
                    "reasonや既存の設計値の数字は不可）。"
                    "assumedに数字が無い場合は数字をassumedへ"
                    "書くか、kind:\"unchecked\"と明示すること"
                    % (label, kind, declared,
                       text_numbers or "（なし）"))
            elif len(text_numbers) > 1:
                iss.warn(
                    "assumption_value_ambiguous", p + ".value",
                    "仮定「%s」のassumedに数字が複数%sあり、"
                    "value=%sがどれを指すか曖昧です。対象の"
                    "数字だけをassumedに書くこと"
                    % (label, text_numbers, declared))
        resolved = []  # (collection, key, entry)
        for ref in _as_list(refs):
            if not isinstance(ref, str) or not ref.strip():
                iss.error("assumption_ref_shape", p + ".refs",
                          "仮定「%s」のrefs %r は"
                          "\"collection:key\" の文字列で書くこと"
                          % (label, ref))
                continue
            collection, _sep, key = ref.partition(":")
            collection = collection.strip()
            key = key.strip()
            if collection not in maps:
                iss.error(
                    "assumption_ref_unknown", p + ".refs",
                    "仮定「%s」のrefs「%s」のcollection %s は"
                    "ありません（%s）"
                    % (label, ref, collection,
                       "/".join(sorted(maps))))
                continue
            if collection not in \
                    _ASSUMPTION_REF_COLLECTIONS[kind]:
                iss.error(
                    "assumption_ref_type", p + ".refs",
                    "仮定「%s」（kind=%s）のrefsに %s は使え"
                    "ません（使えるのは %s）"
                    % (label, kind, collection,
                       "/".join(
                           _ASSUMPTION_REF_COLLECTIONS[kind])))
                continue
            entry = maps[collection].get(key)
            if entry is None and not (
                    collection == "target_device" and key == ""):
                iss.error(
                    "assumption_ref_unknown", p + ".refs",
                    "仮定「%s」のrefs「%s」に対応する要素が"
                    "設計にありません。既存の%s: %s。名前を"
                    "発明せず、対応する要素を先に追加すること"
                    % (label, ref, collection,
                       ",".join(sorted(maps[collection]))
                       or "（なし）"))
                continue
            resolved.append((collection, key, entry))
        if kind == "unchecked" or not resolved:
            continue
        value = a.get("value")
        def mismatch(detail):
            iss.error(
                "assumption_value_mismatch", p,
                "仮定「%s」（kind=%s value=%s）と設計が食い"
                "違っています: %s。仮定か設計のどちらかを"
                "直すこと（静かに乗り換えない）"
                % (label, kind, value, detail))
        if kind in ("time_limit", "timing_value"):
            for _c, key, t in resolved:
                sec = t.get("seconds") if isinstance(t, dict) \
                    else None
                if not _is_number(value) or not _is_number(sec) \
                        or abs(float(sec) - float(value)) > 1e-9:
                    mismatch("timing %s は %s秒です"
                             % (key, sec))
        elif kind == "hit_threshold":
            for _c, key, h in resolved:
                if h.get("threshold") != value:
                    mismatch("hit_rules %s のthresholdは %s です"
                             % (key, h.get("threshold")))
        elif kind == "damage":
            for _c, key, h in resolved:
                if h.get("damage") != value:
                    mismatch(
                        "hit_rules %s のdamageは %s です"
                        "（damage欄に1発のダメージ量を書くこと）"
                        % (key, h.get("damage")))
        elif kind == "state_initial":
            for _c, key, st in resolved:
                if st.get("initial") != value:
                    mismatch("state %s のinitialは %s です"
                             % (key, st.get("initial")))
        elif kind == "initial_in_range":
            for _c, key, h in resolved:
                if "value" in a and h.get("threshold") != value:
                    mismatch("hit_rules %s のthresholdは %s です"
                             % (key, h.get("threshold")))
                    continue
                atk = entity_by_name.get(h.get("attacker"))
                tgt = entity_by_name.get(h.get("target"))
                abox = _box(atk) if atk else None
                tbox = _box(tgt) if tgt else None
                if abox is None or tbox is None \
                        or not _is_number(h.get("threshold")):
                    continue  # hit checks already name this
                metric = _metric_value(h.get("metric"),
                                       abox, tbox)
                if metric is None:
                    continue
                thr = float(h["threshold"])
                in_range = metric <= thr \
                    if h.get("boundary") == "inclusive" \
                    else metric < thr
                if not in_range:
                    mismatch(
                        "hit_rules %s は初期配置 %s=%g で射程"
                        " %g の外です（仮定は射程内）"
                        % (key, h.get("metric"), metric, thr))
        elif kind == "reset_input":
            inputs = [(k, e) for c, k, e in resolved
                      if c == "input_map"]
            entities = [(k, e) for c, k, e in resolved
                        if c == "layout.entities"]
            if not inputs:
                iss.error(
                    "assumption_no_refs", p + ".refs",
                    "仮定「%s」（kind=reset_input）には"
                    "input_mapへの参照が必須です"
                    "（例 input_map:tap:Reset）" % label)
            reset_inputs = set()
            reset_fns = set()
            for t in _as_list(design.get("transitions")):
                if isinstance(t, dict) \
                        and t.get("kind") == "reset":
                    if t.get("input"):
                        reset_inputs.add(t["input"])
                    if t.get("function"):
                        reset_fns.add(t["function"])
            for key, m in inputs:
                if key not in reset_inputs \
                        and m.get("function") not in reset_fns:
                    mismatch(
                        "入力 %s はリセット遷移につながって"
                        "いません" % key)
                area = m.get("area")
                abox = _box(area) if isinstance(area, dict) \
                    else None
                for ekey, ent in entities:
                    ebox = _box(ent)
                    if abox is None or ebox is None:
                        mismatch(
                            "入力 %s にタップ領域areaが無いか、"
                            "対象要素 %s の配置が読めません"
                            % (key, ekey))
                    elif _box_overlap_area(abox, ebox) <= 0:
                        mismatch(
                            "入力 %s のタップ領域 %s が対象要素"
                            " %s（x=%s y=%s w=%s h=%s）と重なって"
                            "いません"
                            % (key, area, ekey, ent.get("x"),
                               ent.get("y"), ent.get("w"),
                               ent.get("h")))
        elif kind == "input_device":
            want = normalize_target_device(value)
            if want is None or want != target_device:
                mismatch("target_deviceは %s です"
                         % target_device)
            for collection, key, m in resolved:
                if collection != "input_map":
                    continue
                if want == "smartphone":
                    area = m.get("area")
                    if not (isinstance(area, dict) and all(
                            _is_number(area.get(k))
                            for k in ("x", "y", "w", "h"))):
                        mismatch("入力 %s にタップ領域areaが"
                                 "ありません" % key)
                elif want == "keyboard" \
                        and not _nonempty_str(m.get("key")):
                    mismatch("入力 %s にキーkeyがありません"
                             % key)


def _error_section(e):
    """Which intake section an error belongs to, so the rejection
    message can say exactly which section to rewrite."""
    path = str((e or {}).get("path") or "")
    code = str((e or {}).get("code") or "")
    if path.startswith(("layout", "hit_rules", "input_map",
                        "target_device", "assumptions", "loop")) \
            or code.startswith(("hit_", "entity_", "layout_",
                                "input_", "spec_hit",
                                "spec_entity", "spec_screen",
                                "target_device", "assumption_",
                                "loop_")):
        return "layout"
    if path.startswith(("timing", "state", "transitions",
                        "invariants")) \
            or code.startswith(("timing_", "state_", "transition_",
                                "invariant_", "end_state",
                                "spec_timing", "spec_state")):
        return "state"
    if path.startswith("functions") \
            or code.startswith(("function_", "required_function",
                                "example_", "writer_",
                                "rule_concentration")):
        return "functions"
    if path.startswith("rules") or code.startswith("rule_"):
        return "rules"
    return "other"


def validate_design(design, spec_numbers=None):
    """Mechanical check. Returns {ok, errors[], warnings[]}.
    spec_numbers (optional, caller-supplied) adds spec-vs-design
    number comparison; see _validate_spec_numbers."""
    iss = _Issues()
    if not isinstance(design, dict):
        iss.error("not_object", "$",
                  "設計書がJSONオブジェクトではありません")
        return {"ok": False, "errors": iss.errors,
                "warnings": iss.warnings}
    for sec in REQUIRED_SECTIONS:
        if sec not in design or design[sec] in (None, [], {}):
            iss.error("missing_section", sec,
                      "必須セクション %s が無い／空です" % sec)

    # Target device (2026-12-12): smartphone is the default, not a
    # fixation; keyboard/pc only when the request declares it.
    target_device = _target_device_of(design)
    if target_device is None:
        iss.error("target_device_invalid", "target_device",
                  "target_device「%s」は smartphone / keyboard の"
                  "いずれでもありません。未宣言なら既定の"
                  "smartphone（スマホ・タップ操作）として扱われ"
                  "ます。PCキー操作のゲームだけ keyboard と"
                  "宣言すること" % design.get("target_device"))
        target_device = DEFAULT_TARGET_DEVICE
    if "assumptions" in design \
            and not isinstance(design.get("assumptions"), list):
        iss.error("assumptions_shape", "assumptions",
                  "assumptions（仕様に無く推奨案を採用した仮定の"
                  "一覧）は [{item,assumed,reason,kind,value,refs}]"
                  " のリストで書くこと")
    else:
        for i, a in enumerate(_as_list(design.get("assumptions"))):
            if not (isinstance(a, str) and a.strip()) and not (
                    isinstance(a, dict) and (
                        _nonempty_str(a.get("assumed"))
                        or _nonempty_str(a.get("decision"))
                        or _nonempty_str(a.get("text")))):
                iss.error("assumptions_shape",
                          "assumptions[%d]" % i,
                          "仮定 %d 件目に採用した案（assumed）が"
                          "ありません。{item,assumed,reason,kind,"
                          "value,refs} で書くこと" % (i + 1))

    layout = design.get("layout") if isinstance(
        design.get("layout"), dict) else {}
    screen = layout.get("screen") or {}
    if not (_is_number(screen.get("w"))
            and _is_number(screen.get("h"))):
        iss.error("layout_screen", "layout.screen",
                  "画面サイズ layout.screen{w,h} が数値で"
                  "決まっていません")
    entities = _as_list(layout.get("entities"))
    entity_names = []
    for i, e in enumerate(entities):
        p = "layout.entities[%d]" % i
        if not isinstance(e, dict) or not _nonempty_str(e.get("name")):
            iss.error("entity_name", p, "配置要素に名前がありません")
            continue
        entity_names.append(e["name"])
        for k in ("x", "y", "w", "h"):
            if not _is_number(e.get(k)):
                iss.error("entity_geometry", "%s.%s" % (p, k),
                          "配置 %s の %s が数値で決まっていません"
                          % (e["name"], k))
        if _is_number(e.get("w")) and e["w"] <= 0:
            iss.error("entity_geometry", p + ".w",
                      "配置 %s の幅 w が0以下です" % e["name"])
        if _is_number(e.get("h")) and e["h"] <= 0:
            iss.error("entity_geometry", p + ".h",
                      "配置 %s の高さ h が0以下です" % e["name"])
    entity_by_name = {e["name"]: e for e in entities
                      if isinstance(e, dict)
                      and _nonempty_str(e.get("name"))}
    if entities and len(set(entity_names)) != len(entity_names):
        iss.error("entity_duplicate", "layout.entities",
                  "配置要素の名前が重複しています")

    functions = _as_list(design.get("functions"))
    fn_by_name = {}
    for i, f in enumerate(functions):
        p = "functions[%d]" % i
        if not isinstance(f, dict) or not _nonempty_str(f.get("name")):
            iss.error("function_name", p, "関数に名前がありません")
            continue
        if f["name"] in fn_by_name:
            iss.error("function_duplicate", p,
                      "関数名 %s が重複しています" % f["name"])
        fn_by_name[f["name"]] = f
    fn_names = set(fn_by_name)
    present_kinds = set()
    for name, f in fn_by_name.items():
        declared = str(f.get("kind") or "").strip().lower()
        if declared and declared not in FUNCTION_KINDS:
            iss.error("function_kind_invalid",
                      "functions.%s.kind" % name,
                      "関数 %s の kind %s は %s のいずれでも"
                      "ありません" % (name, declared,
                                      "/".join(FUNCTION_KINDS)))
        elif not declared:
            iss.warn("function_kind_missing",
                     "functions.%s.kind" % name,
                     "関数 %s に kind がありません（%s のいずれか"
                     "を書くこと）" % (name,
                                        "/".join(FUNCTION_KINDS)))
        kind = _function_kind(f)
        if kind:
            present_kinds.add(kind)
    for kind, jp in REQUIRED_FUNCTION_KINDS.items():
        if kind not in present_kinds:
            iss.error("required_function_role_missing", "functions",
                      "必須の役割「%s」（kind=%s）を持つ関数が"
                      "ありません。functionsセクションにその役割の"
                      "関数契約を追加すること" % (jp, kind))

    state_vars = _as_list(design.get("state"))
    state_by_name = {}
    for i, s in enumerate(state_vars):
        p = "state[%d]" % i
        if not isinstance(s, dict) or not _nonempty_str(s.get("name")):
            iss.error("state_name", p, "状態変数に名前がありません")
            continue
        name = s["name"]
        if name in state_by_name:
            iss.error("state_duplicate", p,
                      "状態変数 %s が重複しています" % name)
        state_by_name[name] = s
        if s.get("type") not in STATE_TYPES:
            iss.error("state_type", p + ".type",
                      "状態 %s の型が %s のいずれでもありません"
                      % (name, "/".join(STATE_TYPES)))
        elif "initial" not in s:
            iss.error("state_initial", p + ".initial",
                      "状態 %s の初期値が決まっていません" % name)
        elif not _type_matches(s["type"], s["initial"]):
            iss.error("state_initial_type", p + ".initial",
                      "状態 %s の初期値が型 %s と合っていません"
                      % (name, s["type"]))
        # Role declaration (2026-12-12): an invalid role word is
        # an error; a missing role is only a warning here --
        # it becomes an error where the state is referenced as
        # an approach/timer state (see hit/timing checks), so
        # older designs are not buried under role errors for
        # states nobody references that way.
        declared_role = str(s.get("role") or "").strip().lower()
        if declared_role and declared_role not in STATE_ROLES:
            iss.error("state_role_invalid", p + ".role",
                      "状態 %s の role「%s」は %s のいずれでも"
                      "ありません"
                      % (name, declared_role,
                         "/".join(STATE_ROLES)))
        elif _state_role(s) is None:
            iss.warn("state_role_missing", p + ".role",
                     "状態 %s に role（%s）がありません。"
                     "approach/timerから参照される状態は"
                     "role必須です"
                     % (name, "/".join(STATE_ROLES)))
        writers = _as_list(s.get("writers"))
        if not writers:
            iss.error("state_no_writer", p + ".writers",
                      "状態 %s に書き手がいません" % name)
        for w in writers:
            if w not in fn_names:
                iss.error("state_writer_unknown", p + ".writers",
                          "状態 %s の書き手 %s は設計書内の関数に"
                          "ありません" % (name, w))
        for r in _as_list(s.get("readers")):
            if r not in fn_names:
                iss.error("state_reader_unknown", p + ".readers",
                          "状態 %s の読み手 %s は設計書内の関数に"
                          "ありません" % (name, r))
    state_names = set(state_by_name)

    for name, f in fn_by_name.items():
        p = "functions.%s" % name
        if not _nonempty_str(f.get("role")):
            iss.error("function_role", p + ".role",
                      "関数 %s の役割が書かれていません" % name)
        if "args" not in f or not isinstance(f.get("args"), list):
            iss.error("function_args", p + ".args",
                      "関数 %s の引数が決まっていません"
                      "（無ければ空リスト）" % name)
        ret = f.get("returns")
        ret_type = ret.get("type") if isinstance(ret, dict) else ret
        if not _nonempty_str(ret_type) or \
                str(ret_type).strip().lower() in NO_RETURN:
            iss.error("function_no_return", p + ".returns",
                      "関数 %s の戻り値が決まっていません"
                      "（束ね役も出来事リスト等を返すこと）" % name)
        elif isinstance(ret, dict) and \
                not _nonempty_str(ret.get("description")):
            iss.error("function_return_desc",
                      p + ".returns.description",
                      "関数 %s の戻り値の説明がありません" % name)
        for field in ("reads", "writes"):
            for v in _as_list(f.get(field)):
                if v not in state_names:
                    iss.error("function_state_unknown",
                              "%s.%s" % (p, field),
                              "関数 %s が宣言に無い状態 %s を参照"
                              "しています" % (name, v))
        for c in _as_list(f.get("calls")):
            if c not in fn_names and c not in SHELL_HELPERS:
                iss.error("function_call_unknown", p + ".calls",
                          "関数 %s が呼ぶ相手 %s は設計書内に"
                          "ありません" % (name, c))
        examples = _as_list(f.get("examples"))
        if not examples:
            iss.error("function_no_example", p + ".examples",
                      "関数 %s に具体例（given-when-then）が"
                      "ありません" % name)
        for j, ex in enumerate(examples):
            ep = "%s.examples[%d]" % (p, j)
            if not isinstance(ex, dict):
                iss.error("example_shape", ep, "具体例の形が違います")
                continue
            if "given" not in ex:
                iss.error("example_given", ep + ".given",
                          "関数 %s の具体例に given（前提）が"
                          "ありません" % name)
            if not _nonempty_str(ex.get("when")):
                iss.error("example_when", ep + ".when",
                          "関数 %s の具体例に when（呼び方）が"
                          "ありません" % name)
            then = ex.get("then")
            if not isinstance(then, dict) or not (
                    "returns" in then or then.get("state")
                    or then.get("events")):
                iss.error("example_no_expectation", ep + ".then",
                          "関数 %s の具体例に期待値"
                          "（then.returns または then.state）が"
                          "ありません" % name)
            given = ex.get("given") if isinstance(
                ex.get("given"), dict) else {}
            setup = given.get("setup") if isinstance(
                given.get("setup"), dict) else given
            if isinstance(setup, dict):
                for k in setup:
                    if k in ("input", "args", "dt", "frames"):
                        continue
                    if k not in state_names and k not in entity_names:
                        iss.warn("example_setup_unknown",
                                 ep + ".given",
                                 "関数 %s の具体例の前提 %s は宣言に"
                                 "無い名前です" % (name, k))

    for name, s in state_by_name.items():
        for w in _as_list(s.get("writers")):
            f = fn_by_name.get(w)
            if f is not None and name not in _as_list(f.get("writes")):
                iss.error("writer_mismatch",
                          "state.%s.writers" % name,
                          "状態 %s の書き手 %s の契約 writes に %s が"
                          "ありません" % (name, w, name))
    for name, f in fn_by_name.items():
        for v in _as_list(f.get("writes")):
            s = state_by_name.get(v)
            if s is not None and \
                    name not in _as_list(s.get("writers")):
                iss.error("writer_mismatch",
                          "functions.%s.writes" % name,
                          "関数 %s が書く状態 %s の writers に %s が"
                          "ありません" % (name, v, name))

    rules = _as_list(design.get("rules"))
    rule_ids = []
    for i, r in enumerate(rules):
        p = "rules[%d]" % i
        if not isinstance(r, dict) or not _nonempty_str(r.get("id")):
            iss.error("rule_id", p, "ルールにIDがありません")
            continue
        rid = r["id"]
        if rid in rule_ids:
            iss.error("rule_duplicate", p,
                      "ルールID %s が重複しています" % rid)
        rule_ids.append(rid)
        if not _nonempty_str(r.get("description")):
            iss.error("rule_description", p + ".description",
                      "ルール %s の説明がありません" % rid)
        fn = r.get("function")
        if not _nonempty_str(fn):
            iss.error("rule_no_function", p + ".function",
                      "ルール %s に対応する関数がありません" % rid)
            continue
        if fn not in fn_names:
            iss.error("rule_function_unknown", p + ".function",
                      "ルール %s の担当関数 %s は設計書内に"
                      "ありません" % (rid, fn))
            continue
        f = fn_by_name[fn]
        if rid not in _as_list(f.get("rules")):
            iss.error("rule_not_in_function", p + ".function",
                      "ルール %s が担当関数 %s の rules に入って"
                      "いません" % (rid, fn))
        has_example = any(
            isinstance(ex, dict) and ex.get("rule") == rid
            for ex in _as_list(f.get("examples")))
        if not has_example and not isinstance(r.get("example"), dict):
            iss.error("rule_no_example", p,
                      "ルール %s に対応する具体例が担当関数 %s に"
                      "ありません" % (rid, fn))
    for name, f in fn_by_name.items():
        for rid in _as_list(f.get("rules")):
            if rid not in rule_ids:
                iss.error("function_rule_unknown",
                          "functions.%s.rules" % name,
                          "関数 %s が担当するルール %s は rules に"
                          "ありません" % (name, rid))
    if len(rule_ids) >= 4:
        for name, f in fn_by_name.items():
            owned = [r for r in _as_list(f.get("rules"))
                     if r in rule_ids]
            if len(owned) > len(rule_ids) * RULE_CONCENTRATION_LIMIT:
                iss.error("rule_concentration",
                          "functions.%s.rules" % name,
                          "関数 %s が全ルール %d 件中 %d 件を担当"
                          "しています（過半集中。役割を分割すること）"
                          % (name, len(rule_ids), len(owned)))

    for i, h in enumerate(_as_list(design.get("hit_rules"))):
        p = "hit_rules[%d]" % i
        if not isinstance(h, dict):
            iss.error("hit_rule_shape", p, "当たり判定の形が違います")
            continue
        label = h.get("id") or p
        if h.get("kind") not in HIT_KINDS:
            iss.error("hit_kind", p + ".kind",
                      "当たり判定 %s が距離(distance)か重なり"
                      "(overlap)か決まっていません" % label)
        if h.get("kind") == "distance":
            if not _nonempty_str(h.get("metric")):
                iss.error("hit_metric", p + ".metric",
                          "当たり判定 %s が何と何の距離か決まって"
                          "いません" % label)
            if not _is_number(h.get("threshold")):
                iss.error("hit_threshold", p + ".threshold",
                          "当たり判定 %s の閾値が数値で決まって"
                          "いません" % label)
        if h.get("boundary") not in BOUNDARIES:
            iss.error("hit_boundary", p + ".boundary",
                      "当たり判定 %s の境界（ちょうどで当たるか）が"
                      "決まっていません" % label)
        for field, jp in (("guard_effect", "ガード時"),
                          ("dodge_effect", "回避時")):
            if not _nonempty_str(h.get(field)):
                iss.error("hit_" + field, "%s.%s" % (p, field),
                          "当たり判定 %s の%sの扱いが決まって"
                          "いません" % (label, jp))
        for field in ("attacker", "target"):
            v = h.get(field)
            if not _nonempty_str(v):
                iss.error("hit_" + field, "%s.%s" % (p, field),
                          "当たり判定 %s の %s が決まっていません"
                          % (label, field))
            elif entity_names and v not in entity_names:
                iss.error("hit_entity_unknown", "%s.%s" % (p, field),
                          "当たり判定 %s の %s %s は layout の配置に"
                          "ありません" % (label, field, v))
        fn = h.get("function")
        if not _nonempty_str(fn):
            iss.error("hit_no_function", p + ".function",
                      "当たり判定 %s を判定する関数がありません" % label)
        elif fn not in fn_names:
            iss.error("hit_function_unknown", p + ".function",
                      "当たり判定 %s の関数 %s は設計書内に"
                      "ありません" % (label, fn))
        if "damage" in h and not (_is_number(h.get("damage"))
                                  and h["damage"] > 0):
            iss.error("hit_damage_invalid", p + ".damage",
                      "当たり判定 %s の damage（1発のダメージ量）"
                      "が正の数値ではありません" % label)
        # Placement vs hit rule (2026-12-11): task 127 placed
        # player/enemy almost on top of each other, so a 150px
        # range rule was permanently true and meaningless.
        atk = entity_by_name.get(h.get("attacker"))
        tgt = entity_by_name.get(h.get("target"))
        if h.get("attacker") and h.get("attacker") == h.get("target"):
            iss.error("hit_same_entity", p,
                      "当たり判定 %s の attacker と target が同じ"
                      "要素 %s です" % (label, h.get("attacker")))
        elif atk is not None and tgt is not None:
            abox, tbox = _box(atk), _box(tgt)
            if abox is not None and tbox is not None:
                overlap = _box_overlap_area(abox, tbox)
                if overlap > 0:
                    iss.error(
                        "hit_initial_overlap", p,
                        "当たり判定 %s の %s と %s は初期配置で"
                        "重なっています（重なり面積 %g）。判定が"
                        "常時成立して意味をなさないので、layout"
                        "セクションで配置を離すこと"
                        % (label, h.get("attacker"),
                           h.get("target"), overlap))
                if h.get("kind") == "distance" \
                        and _is_number(h.get("threshold")):
                    thr = float(h["threshold"])
                    if thr <= 0:
                        iss.error("hit_threshold", p + ".threshold",
                                  "当たり判定 %s の閾値が0以下です"
                                  % label)
                    value = _metric_value(h.get("metric"),
                                          abox, tbox)
                    if value is None:
                        iss.error(
                            "hit_metric_unreadable", p + ".metric",
                            "当たり判定 %s の metric「%s」は機械的に"
                            "読めません。center_distance / "
                            "vertical_gap / horizontal_gap / "
                            "box_gap のいずれかで書くこと"
                            % (label, h.get("metric")))
                    in_range = value is not None and (
                        value <= thr
                        if h.get("boundary") == "inclusive"
                        else value < thr)
                    if overlap <= 0 and in_range:
                        iss.warn(
                            "hit_initial_in_range", p,
                            "当たり判定 %s は初期配置（%s=%g）で"
                            "既に射程 %g 内です。意図通りか承認時に"
                            "確認すること"
                            % (label, h.get("metric"), value, thr))
                    # Approach declaration (2026-12-12 role check):
                    # validated whenever declared, not only out of
                    # range. Existence is not enough -- the state
                    # must actually be a position/distance state
                    # (task 127 declared playerHp, hit points, as
                    # the distance-closing state and passed), the
                    # function must write it, and declaring an
                    # approach while already in range contradicts
                    # the placement.
                    approach = h.get("approach")
                    has_approach = isinstance(approach, dict) and (
                        _nonempty_str(approach.get("function"))
                        or _nonempty_str(approach.get("state")))
                    if has_approach and in_range:
                        iss.error(
                            "hit_approach_in_range_contradiction",
                            p + ".approach",
                            "当たり判定 %s は初期配置（%s=%g）で"
                            "既に射程 %g 内なのに、近づく手段"
                            "approachが宣言されています。配置を"
                            "射程外に離すか、approach宣言を消す"
                            "こと（仮定と配置をどちらかに合わせる）"
                            % (label, h.get("metric"), value, thr))
                    if has_approach:
                        afn = approach.get("function")
                        ast = approach.get("state")
                        if not _nonempty_str(afn):
                            iss.error(
                                "hit_approach_function_missing",
                                p + ".approach.function",
                                "当たり判定 %s の approach に担当"
                                "関数 function がありません" % label)
                        elif afn not in fn_names:
                            iss.error(
                                "hit_approach_function_unknown",
                                p + ".approach.function",
                                "当たり判定 %s の approach 担当"
                                "関数 %s は設計書内にありません"
                                % (label, afn))
                        if not _nonempty_str(ast):
                            iss.error(
                                "hit_approach_state_missing",
                                p + ".approach.state",
                                "当たり判定 %s の approach に距離"
                                "を変える状態 state（role=position/"
                                "distance）がありません" % label)
                        elif ast not in state_names:
                            iss.error(
                                "hit_approach_state_unknown",
                                p + ".approach.state",
                                "当たり判定 %s の approach 状態"
                                " %s は state に宣言されて"
                                "いません" % (label, ast))
                        else:
                            astate = state_by_name[ast]
                            arole = _state_role(astate)
                            if arole is None:
                                iss.error(
                                    "hit_approach_state_role_missing",
                                    p + ".approach.state",
                                    "当たり判定 %s の approach 状態"
                                    " %s に role がありません。"
                                    "role=position/distance を宣言"
                                    "すること（名前から推測しない）"
                                    % (label, ast))
                            elif arole not in APPROACH_STATE_ROLES:
                                iss.error(
                                    "hit_approach_state_role_mismatch",
                                    p + ".approach.state",
                                    "当たり判定 %s の approach 状態"
                                    " %s は role=%s（%s）で、距離を"
                                    "変える状態ではありません。"
                                    "role=position/distance の状態を"
                                    "宣言して使うこと"
                                    % (label, ast, arole,
                                       STATE_ROLE_LABELS.get(
                                           arole, arole)))
                            if _nonempty_str(afn) \
                                    and afn in fn_names and afn not in \
                                    _as_list(astate.get("writers")):
                                iss.error(
                                    "hit_approach_function_not_writer",
                                    p + ".approach.function",
                                    "当たり判定 %s の approach 担当"
                                    "関数 %s は状態 %s の書き手では"
                                    "ありません（writersに入れる）"
                                    % (label, afn, ast))
                            # Distance-state initial vs placement
                            # (2026-12-12): task 127 declared
                            # distanceState initial=150 while the
                            # placement distance was ~165px, so
                            # the design disagreed with itself.
                            if arole == "distance" \
                                    and _is_number(
                                        astate.get("initial")) \
                                    and value is not None \
                                    and abs(float(
                                        astate["initial"])
                                        - value) > \
                                    APPROACH_DISTANCE_TOLERANCE_PX:
                                iss.error(
                                    "hit_approach_distance_initial_"
                                    "mismatch",
                                    p + ".approach.state",
                                    "当たり判定 %s の距離状態 %s "
                                    "の初期値 %s が初期配置の距離"
                                    "（%s=%g）と合いません"
                                    "（許容±%gpx）"
                                    % (label, ast,
                                       astate.get("initial"),
                                       h.get("metric"), value,
                                       APPROACH_DISTANCE_TOLERANCE_PX))
                    elif overlap <= 0 and value is not None and not in_range:
                        # Out of range at start (task 127: 165>150).
                        # Playable only with a structured approach
                        # declaration naming who closes the distance.
                        iss.error(
                            "hit_out_of_range_no_approach",
                            p + ".approach",
                            "当たり判定 %s は初期配置（%s=%g）"
                            "が射程 %g の外で、このままでは"
                            "攻撃が当たりません。配置を射程内"
                            "に寄せるか、近づく手段を approach"
                            "{function:担当関数,state:距離を"
                            "変える状態（role=position/distance）,"
                            "description:どう近づくか} で宣言"
                            "すること"
                            % (label, h.get("metric"), value, thr))
                    if _is_number(screen.get("w")) \
                            and _is_number(screen.get("h")) \
                            and thr >= math.hypot(screen["w"],
                                                  screen["h"]):
                        iss.error(
                            "hit_threshold_always", p + ".threshold",
                            "当たり判定 %s の閾値 %g は画面対角以上"
                            "で、どこにいても常時当たります"
                            % (label, thr))

    for i, m in enumerate(_as_list(design.get("input_map"))):
        p = "input_map[%d]" % i
        if not isinstance(m, dict):
            iss.error("input_shape", p, "入力対応の形が違います")
            continue
        label = m.get("input") or p
        if not _nonempty_str(m.get("input")):
            iss.error("input_name", p + ".input",
                      "入力の名前が決まっていません")
        if not _nonempty_str(m.get("action")):
            iss.error("input_action", p + ".action",
                      "入力 %s のアクションが決まっていません" % label)
        fn = m.get("function")
        if not _nonempty_str(fn):
            iss.error("input_no_function", p + ".function",
                      "入力 %s に対応する処理関数がありません" % label)
        elif fn not in fn_names:
            iss.error("input_function_unknown", p + ".function",
                      "入力 %s の処理関数 %s は設計書内にありません"
                      % (label, fn))
        area = m.get("area")
        has_area = isinstance(area, dict) and all(
            _is_number(area.get(k)) for k in ("x", "y", "w", "h")) \
            and area.get("w", 0) > 0 and area.get("h", 0) > 0
        if target_device == "smartphone" and not has_area:
            iss.error("input_no_tap_area", p + ".area",
                      "入力 %s（%s）にタップ領域 area{x,y,w,h} が"
                      "ありません。対象デバイスは既定のsmartphone"
                      "なので、キーだけの操作はスマホでできま"
                      "せん。全アクションにタップ領域を付ける"
                      "こと（PCキー操作のゲームなら "
                      "target_device:\"keyboard\" と宣言すること）"
                      % (label, m.get("action")))
        elif target_device == "keyboard" \
                and not _nonempty_str(m.get("key")):
            iss.error("input_no_key", p + ".key",
                      "入力 %s（%s）にキー key がありません。"
                      "target_device:\"keyboard\" 宣言のゲーム"
                      "では全アクションにキーを付けること"
                      % (label, m.get("action")))

    # Smartphone: a key row carrying an area is not a tap button.
    # Every action a key input performs must also be performable
    # by a tap: input (task 127: dodge existed only as key: rows
    # with areas, while the assumption promised tap areas for
    # every action).  Keys may stay as an extra, but tap must
    # cover the same rule(s) / handler function.
    if target_device == "smartphone":
        def _input_rules(m):
            return set(re.findall(r"R\d+", str(m.get("action") or "")))
        def _reachable_fns(start):
            seen, stack = set(), [start]
            while stack:
                name = stack.pop()
                if not _nonempty_str(name) or name in seen:
                    continue
                seen.add(name)
                f = fn_by_name.get(name) or {}
                stack.extend(_as_list(f.get("calls")))
            return seen
        def _valid_area(m):
            a = m.get("area")
            return isinstance(a, dict) and all(
                _is_number(a.get(k)) for k in ("x", "y", "w", "h")) \
                and a.get("w", 0) > 0 and a.get("h", 0) > 0
        tap_rules, tap_fns = set(), set()
        for m in _as_list(design.get("input_map")):
            if isinstance(m, dict) and str(
                    m.get("input") or "").startswith("tap:") \
                    and _valid_area(m):
                tap_rules |= _input_rules(m)
                tap_fns |= _reachable_fns(m.get("function"))
        for i, m in enumerate(_as_list(design.get("input_map"))):
            if not isinstance(m, dict):
                continue
            name = str(m.get("input") or "")
            if not (name.startswith("key:")
                    or _nonempty_str(m.get("key"))):
                continue
            rules = _input_rules(m)
            missing = sorted(rules - tap_rules,
                             key=lambda r: int(r[1:]))
            fns = _reachable_fns(m.get("function"))
            # Rule ids in the action are the precise coverage
            # signal; without them, fall back to whether a tap
            # reaches the same handler function.
            if (rules and missing) or \
                    (not rules and not (fns & tap_fns)):
                iss.error(
                    "input_key_only_action",
                    "input_map[%d].input" % i,
                    "入力 %s（%s）はキーでしかできない"
                    "アクションです%s。対象デバイスは"
                    "smartphoneなので、key:行にareaを付ける"
                    "だけではタップボタンになりません。"
                    "同じアクションのtap:入力（担当関数と"
                    "タップ領域area付き）を追加すること"
                    "（キーは併用として残してよい）"
                    % (name, m.get("action"),
                       "（タップでできないルール: %s）"
                       % ",".join(missing) if missing else ""))

    timing = design.get("timing")
    timing_items = []
    if isinstance(timing, dict):
        timing_items = [{"name": k, "seconds": v}
                        for k, v in timing.items()]
    elif isinstance(timing, list):
        timing_items = timing
    for i, t in enumerate(timing_items):
        p = "timing[%d]" % i
        if not isinstance(t, dict) or not _nonempty_str(t.get("name")):
            iss.error("timing_name", p, "時間項目に名前がありません")
            continue
        name = t["name"]
        unit = t.get("unit")
        if unit is not None and str(unit).lower() not in (
                "s", "sec", "secs", "second", "seconds", "秒"):
            iss.error("timing_unit", p + ".unit",
                      "時間 %s の単位が秒ではありません（%s）"
                      % (name, unit))
        # Every timing needs a timer state that actually counts it
        # (task 127 declared durations nobody advanced).
        timer_state = (t.get("timer_state") or t.get("state")
                       or t.get("timer"))
        if not _nonempty_str(timer_state):
            iss.error("timing_no_timer_state", p + ".timer_state",
                      "時間 %s に対応するタイマー状態 timer_state"
                      " がありません。stateセクションに時間を"
                      "数える状態変数を宣言し、その名前を"
                      "timer_state に書くこと" % name)
        elif timer_state not in state_by_name:
            iss.error("timing_timer_state_unknown",
                      p + ".timer_state",
                      "時間 %s の timer_state「%s」は state に"
                      "宣言されていません" % (name, timer_state))
        elif not [w for w in _as_list(
                state_by_name[timer_state].get("writers"))
                if w in fn_names]:
            iss.error("timing_timer_state_no_writer",
                      p + ".timer_state",
                      "時間 %s のタイマー状態 %s に書き手（宣言"
                      "済み関数）がいません。誰が時間を進めるか"
                      "決めること" % (name, timer_state))
        # Role check (2026-12-12): the timer state must actually
        # be a timer, not any existing state used to fill the
        # field. No role inference from the name.
        if _nonempty_str(timer_state) \
                and timer_state in state_by_name:
            trole = _state_role(state_by_name[timer_state])
            if trole is None:
                iss.error(
                    "timing_timer_state_role_missing",
                    p + ".timer_state",
                    "時間 %s のタイマー状態 %s に role が"
                    "ありません。role=timer を宣言すること"
                    "（名前からの推測はしません）"
                    % (name, timer_state))
            elif trole != "timer":
                iss.error(
                    "timing_timer_state_role_mismatch",
                    p + ".timer_state",
                    "時間 %s のタイマー状態 %s は role=%s（%s）"
                    "で、時間を数える状態ではありません。"
                    "role=timer の状態を宣言して使うこと"
                    % (name, timer_state, trole,
                       STATE_ROLE_LABELS.get(trole, trole)))
        rng = _timing_range_of(t)
        if rng is not None:
            if rng[0] <= 0 or rng[1] <= 0:
                iss.error("timing_seconds", p,
                          "時間 %s の範囲が0以下です" % name)
            elif rng[0] > rng[1]:
                iss.error("timing_range_order", p,
                          "時間 %s の範囲 min %s > max %s です"
                          % (name, rng[0], rng[1]))
            elif rng[1] >= TIMING_MS_SUSPECT_SECONDS:
                iss.error("timing_ms_suspect", p,
                          "時間 %s の範囲上限が %s 秒です。"
                          "ミリ秒を秒の欄に書いていないか確認"
                          "すること" % (name, rng[1]))
            continue
        sec = t.get("seconds")
        if not _is_number(sec):
            iss.error("timing_seconds", p + ".seconds",
                      "時間 %s が秒の数値で決まっていません" % name)
        elif sec <= 0:
            iss.error("timing_seconds", p + ".seconds",
                      "時間 %s が0以下です" % name)
        elif sec >= TIMING_MS_SUSPECT_SECONDS:
            iss.error("timing_ms_suspect", p + ".seconds",
                      "時間 %s が %s 秒です。ミリ秒を秒の欄に書いて"
                      "いないか確認すること（秒に統一）" % (name, sec))
        elif sec > TIMING_LONG_SECONDS:
            iss.warn("timing_long", p + ".seconds",
                     "時間 %s が %s 秒と長めです。意図通りか確認"
                     % (name, sec))

    # Shared timer_state check (2026-12-12): one state cannot
    # count two different durations.  Task 127 passed with the
    # 60s match timer reusing the enemy attack interval state;
    # role/writer checks all passed because the name existed and
    # was a timer.  Different seconds sharing one state is an
    # error (the two countdowns necessarily interfere).  The
    # same seconds sharing one state can be an intentional
    # shared countdown, but different meanings may still reset
    # each other, so it is a warning shown in the approval
    # summary rather than silently accepted.
    _by_timer_state = {}
    for i, t in enumerate(timing_items):
        if not isinstance(t, dict) \
                or not _nonempty_str(t.get("name")):
            continue
        ts = (t.get("timer_state") or t.get("state")
              or t.get("timer"))
        if not _nonempty_str(ts):
            continue
        rng = _timing_range_of(t)
        if rng is not None:
            sig = ("range", rng[0], rng[1])
            label = "%s〜%s秒" % (rng[0], rng[1])
        elif _is_number(t.get("seconds")):
            sig = ("fixed", float(t["seconds"]))
            label = "%s秒" % t["seconds"]
        else:
            sig = ("unknown",)
            label = "秒数未定"
        _by_timer_state.setdefault(ts, []).append(
            (i, t["name"], sig, label))
    for ts, rows in _by_timer_state.items():
        names = []
        for _i, nm, _sig, _label in rows:
            if nm not in names:
                names.append(nm)
        if len(names) < 2:
            continue
        detail = "、".join(
            "%s（%s）" % (nm, label)
            for _i, nm, _sig, label in rows)
        sigs = {sig for _i, _nm, sig, _label in rows}
        path = "timing[%d].timer_state" % rows[-1][0]
        if len(sigs) > 1:
            iss.error(
                "timing_timer_state_shared", path,
                "タイマー状態 %s を秒数の違う時間 %s が共有"
                "しています。1つの状態で違う長さは数えられ"
                "ません。時間ごとに専用のタイマー状態"
                "（role=timer）を宣言し、timer_stateを"
                "差し替えること（既存のタイマー状態を"
                "流用しないこと）" % (ts, detail))
        else:
            iss.warn(
                "timing_timer_state_shared_same_seconds", path,
                "タイマー状態 %s を同じ秒数の時間 %s が共有"
                "しています。意図した共有でなければ、時間"
                "ごとに専用のタイマー状態に分けること"
                "（意味が違うと互いのリセットが干渉します）"
                % (ts, detail))

    transitions = _as_list(design.get("transitions"))
    has_terminal = False
    has_reset = False
    for i, t in enumerate(transitions):
        p = "transitions[%d]" % i
        if not isinstance(t, dict):
            iss.error("transition_shape", p, "状態遷移の形が違います")
            continue
        for field in ("from", "to", "condition"):
            if not _nonempty_str(t.get(field)):
                iss.error("transition_" + field,
                          "%s.%s" % (p, field),
                          "状態遷移 %s の %s が決まっていません"
                          % (t.get("id") or p, field))
        kind = t.get("kind")
        to = str(t.get("to") or "")
        cond = str(t.get("condition") or "")
        if kind == "terminal" or any(
                w in to for w in ("gameOver", "ended", "finished",
                                  "終了")):
            has_terminal = True
        if kind == "reset" or any(
                w in cond for w in ("reset", "restart", "リセット",
                                    "再開", "やり直し")):
            has_reset = True
        fn = t.get("function")
        if fn is not None and fn not in fn_names:
            iss.error("transition_function_unknown", p + ".function",
                      "状態遷移 %s の関数 %s は設計書内にありません"
                      % (t.get("id") or p, fn))
        if kind == "reset":
            trigger = " ".join(str(t.get(k) or "") for k in
                               ("condition", "trigger", "input"))
            if not any(w in trigger.lower()
                       for w in RESET_TRIGGER_WORDS):
                iss.error(
                    "transition_reset_no_trigger",
                    p + ".condition",
                    "リセット遷移 %s の条件「%s」は状態の条件式"
                    "だけで、リセット操作（タップ／キー／ボタン等）"
                    "が定義されていません。stateセクションで"
                    "操作として書くこと"
                    % (t.get("id") or p, cond))
            # Reset needs a handler and a real input wired to it,
            # not just the word "tap" in the condition (task 127).
            if not _nonempty_str(fn):
                iss.error(
                    "transition_reset_no_function",
                    p + ".function",
                    "リセット遷移 %s に担当関数 function が"
                    "ありません。リセット処理の関数契約を作り、"
                    "その名前を書くこと" % (t.get("id") or p))
            input_rows = [m for m in _as_list(
                design.get("input_map")) if isinstance(m, dict)]
            declared_input = t.get("input")
            wired = False
            if _nonempty_str(declared_input):
                wired = any(m.get("input") == declared_input
                            for m in input_rows)
                if not wired:
                    iss.error(
                        "transition_reset_input_unknown",
                        p + ".input",
                        "リセット遷移 %s の input「%s」に対応する"
                        " input_map がありません。layoutセクション"
                        "にその入力（%s）を追加すること"
                        % (t.get("id") or p, declared_input,
                           "タップ領域area付き"
                           if target_device == "smartphone"
                           else "キーkey付き"))
            elif _nonempty_str(fn):
                wired = any(m.get("function") == fn
                            for m in input_rows)
                if not wired:
                    iss.error(
                        "transition_reset_no_input", p + ".input",
                        "リセット担当関数 %s へつながる input_map"
                        " がありません。リセット操作の入力を"
                        "layoutセクションに追加し、遷移の input"
                        " にその入力名を書くこと" % fn)
    if transitions and not has_terminal:
        iss.error("transition_no_terminal", "transitions",
                  "終了条件（terminal への遷移）が決まっていません")
    if transitions and not has_reset:
        iss.error("transition_no_reset", "transitions",
                  "リセット／再開条件が決まっていません")

    # End state (2026-12-11): task 127 had a terminal transition
    # to "gameOver" but no gameOver state variable at all.
    end_vars = [s for n, s in state_by_name.items()
                if str(s.get("kind") or "").lower() == "end"
                or _norm_name(n) in END_STATE_NAMES
                or "終了状態" in str(s.get("description") or "")]
    if state_by_name and not end_vars:
        iss.error("end_state_missing", "state",
                  "終了状態（gameOver相当、kind=end のboolean状態"
                  "変数）が state にありません。stateセクションに"
                  "追加し、書く関数と読む関数を付けること")
    for s in end_vars:
        if s.get("type") != "boolean":
            iss.error("end_state_type",
                      "state.%s.type" % s.get("name"),
                      "終了状態 %s の型が boolean ではありません"
                      % s.get("name"))
    if end_vars and transitions:
        end_names = {s.get("name") for s in end_vars}
        terminal_fns = [t.get("function") for t in transitions
                        if isinstance(t, dict)
                        and (t.get("kind") == "terminal"
                             or "gameover" in _norm_name(
                                 t.get("to")))]
        for fn in terminal_fns:
            f = fn_by_name.get(fn) if fn else None
            if f is not None and not (
                    end_names & set(_as_list(f.get("writes")))):
                iss.error(
                    "terminal_no_end_writer", "transitions",
                    "終了遷移の担当関数 %s が終了状態 %s を書いて"
                    "いません" % (fn, "/".join(sorted(end_names))))

    # Reachability + main loop (2026-12-12): a function nobody
    # can reach from an input, an entry role, a transition
    # handler, or the declared main loop never runs (task 127
    # checkEnemyAttackHit).  Naming it in rules / hit_rules /
    # state writers is not a call path.  init/state_public are
    # legitimate external entry points, but orchestrator/draw
    # used to be roots unconditionally, so draw passed while
    # nobody called it.  They now need the loop declaration
    # loop:{caller,update,draw} or a real caller.
    loop = design.get("loop")
    loop_refs = {}
    if loop is not None and not isinstance(loop, dict):
        iss.error("loop_shape", "loop",
                  "loop（メインループ宣言）は {caller,update,draw}"
                  " のオブジェクトで書くこと")
        loop = {}
    loop = loop if isinstance(loop, dict) else {}
    for field, want_kind in (("update", "orchestrator"),
                             ("draw", "draw")):
        ref = loop.get(field)
        if ref is None:
            continue
        if not _nonempty_str(ref) or ref not in fn_names:
            iss.error(
                "loop_%s_unknown" % field, "loop." + field,
                "loop.%s「%s」は設計書内の関数にありません。"
                "毎フレーム呼ぶ%s関数の名前を書くこと"
                % (field, ref, want_kind))
        elif _function_kind(fn_by_name[ref]) != want_kind:
            iss.error(
                "loop_%s_kind_mismatch" % field, "loop." + field,
                "loop.%s の %s は kind=%s ではなく %s です"
                % (field, ref, want_kind,
                   _function_kind(fn_by_name[ref])
                   or "未宣言"))
        else:
            loop_refs[field] = ref
    roots = set()
    for m in _as_list(design.get("input_map")):
        if isinstance(m, dict) and m.get("function") in fn_names:
            roots.add(m["function"])
    for name, f in fn_by_name.items():
        if _function_kind(f) in ("init", "state_public"):
            roots.add(name)
    for t in transitions:
        if isinstance(t, dict) and t.get("function") in fn_names:
            roots.add(t["function"])
    roots.update(loop_refs.values())
    reachable = set(roots)
    frontier = list(roots)
    while frontier:
        cur = frontier.pop()
        for callee in _as_list(fn_by_name[cur].get("calls")):
            if callee in fn_names and callee not in reachable:
                reachable.add(callee)
                frontier.append(callee)
    # Orchestrator/draw need the loop declaration or a real
    # caller in someone's calls.  Being a transition handler or
    # input root is not being called every frame.
    called_by = set()
    for f in fn_by_name.values():
        called_by.update(_as_list(f.get("calls")))
    loop_missing = set()
    for name, f in fn_by_name.items():
        kind = _function_kind(f)
        if kind in ("orchestrator", "draw") \
                and name not in loop_refs.values() \
                and name not in called_by:
            field = "update" if kind == "orchestrator" else "draw"
            loop_missing.add(name)
            iss.error(
                "loop_not_declared",
                "loop." + field,
                "%s関数 %s を毎フレーム呼ぶ宣言がありません。"
                "loop:{caller,update,draw}を書くか、呼ぶ側の"
                "callsに追加すること" % (kind, name))
    for name in fn_by_name:
        if name in reachable or name in loop_missing:
            continue
        if True:
            iss.error(
                "function_unreachable",
                "functions.%s.calls" % name,
                "関数 %s は入力・入口役割（init/__gameState"
                "相当）・遷移担当・メインループ宣言のどれからも"
                " calls をたどって到達できず、実行されません。"
                "呼ぶ側の calls に %s を追加するか、不要なら"
                "関数契約ごと削除すること" % (name, name))

    # Example premises vs hit range (narrow, deterministic): a
    # hit-kind example that assumes a distance beyond every
    # declared threshold yet expects a hit contradicts the design.
    thresholds = [float(h["threshold"]) for h in _as_list(
        design.get("hit_rules")) if isinstance(h, dict)
        and h.get("kind") == "distance"
        and _is_number(h.get("threshold"))]
    if thresholds:
        max_thr = max(thresholds)
        hit_fns = {h.get("function") for h in _as_list(
            design.get("hit_rules")) if isinstance(h, dict)}
        for name, f in fn_by_name.items():
            if name not in hit_fns \
                    and _function_kind(f) != "hit":
                continue
            for j, ex in enumerate(_as_list(f.get("examples"))):
                if not isinstance(ex, dict):
                    continue
                given = ex.get("given") if isinstance(
                    ex.get("given"), dict) else {}
                setup = given.get("setup") if isinstance(
                    given.get("setup"), dict) else given
                dists = []
                if isinstance(setup, dict):
                    for k, v in setup.items():
                        kl = str(k).lower()
                        if _is_number(v) and any(
                                w in kl for w in (
                                    "distance", "gap", "range",
                                    "dist")):
                            dists.append(v)
                    for v in _as_list(setup.get("args")):
                        if _is_number(v):
                            dists.append(v)
                then = ex.get("then") if isinstance(
                    ex.get("then"), dict) else {}
                ret = then.get("returns")
                expects_hit = ret is True or (
                    isinstance(ret, dict) and (
                        ret.get("hit") is True
                        or (_is_number(ret.get("damage"))
                            and ret["damage"] > 0)))
                if expects_hit and dists \
                        and min(dists) > max_thr:
                    iss.error(
                        "example_distance_contradiction",
                        "functions.%s.examples[%d].given"
                        % (name, j),
                        "関数 %s の具体例は距離 %g（射程 %g の外）"
                        "で当たる前提になっています。配置・射程・"
                        "具体例のどれかを直すこと"
                        % (name, min(dists), max_thr))

    _validate_assumptions(iss, design, entity_by_name,
                          state_by_name, fn_by_name,
                          target_device)
    _validate_spec_numbers(iss, design, spec_numbers,
                           entity_by_name, state_by_name)

    for inv in _as_list(design.get("invariants")):
        if not isinstance(inv, dict):
            continue
        var = inv.get("state")
        if var is not None and var not in state_names \
                and var not in entity_names:
            iss.error("invariant_state_unknown", "invariants",
                      "不変条件 %s の対象 %s は宣言にありません"
                      % (inv.get("id") or "?", var))
        if not inv.get("must_not_be_empty") or not var:
            continue
        for name, f in fn_by_name.items():
            for j, ex in enumerate(_as_list(f.get("examples"))):
                if not isinstance(ex, dict):
                    continue
                given = ex.get("given") if isinstance(
                    ex.get("given"), dict) else {}
                setup = given.get("setup") if isinstance(
                    given.get("setup"), dict) else given
                if isinstance(setup, dict) and setup.get(var) == []:
                    iss.error(
                        "invariant_violated_by_example",
                        "functions.%s.examples[%d].given" % (name, j),
                        "関数 %s の具体例の前提が %s を空にしており、"
                        "不変条件「%s」と矛盾します"
                        % (name, var, inv.get("description") or var))

    return {"ok": not iss.errors, "errors": iss.errors,
            "warnings": iss.warnings}


def build_rejection_message(design, result):
    errors = (result or {}).get("errors") or []
    if not errors:
        return ""
    title = (design or {}).get("title") or "（無題）"
    grouped = {}
    for e in errors:
        grouped.setdefault(_error_section(e), []).append(e)
    order = [s for s in ("layout", "state", "functions", "rules",
                         "other") if s in grouped]
    counts = "、".join("%s %d件" % (s, len(grouped[s]))
                       for s in order)
    lines = [
        "設計書「%s」の機械照合で不合格になりました（%d件：%s）。"
        % (title, len(errors), counts),
        "コード生成には入らず、以下の項目だけを直して再提出して"
        "ください。セクション別に分けてあるので、該当セクション"
        "だけを書き直し、他のセクションは変えないでください。",
    ]
    for sec in order:
        lines += ["", "[%sセクション] %d件" % (sec, len(grouped[sec]))]
        for e in grouped[sec]:
            lines.append("- [%s] %s" % (e.get("path"),
                                        e.get("message")))
    warnings = (result or {}).get("warnings") or []
    if warnings:
        lines += ["", "（警告：必須ではないが確認すること）"]
        for w in warnings:
            lines.append("- [%s] %s" % (w.get("path"), w.get("message")))
    return "\n".join(lines)


def build_approval_summary(design, result=None):
    d = design if isinstance(design, dict) else {}
    if result is None:
        result = validate_design(d)
    out = ["設計書の承認要約: %s" % (d.get("title") or "(無題)"), ""]
    device = _target_device_of(d)
    out.append("[対象デバイス] %s" % (
        TARGET_DEVICE_LABELS.get(device)
        or "不正な宣言: %s" % d.get("target_device")))
    loop = d.get("loop") if isinstance(d.get("loop"), dict) else {}
    out.append("[メインループ] caller=%s update=%s draw=%s" % (
        loop.get("caller") or "(未宣言)",
        loop.get("update") or "(未宣言)",
        loop.get("draw") or "(未宣言)"))
    assumptions = _assumption_texts(d)
    out.append("[仮定一覧（仕様に無く推奨案を採用した点）]")
    if assumptions:
        for a in assumptions:
            out.append("  - %s" % a)
    else:
        out.append("  - (なし)")
    # Warnings must be visible at approval time (2026-12-12):
    # they used to be dropped here, so "passed" hid every
    # unchecked item.  The gate does not stop on warnings, but
    # the approver always sees them.
    warnings = (result or {}).get("warnings") or []
    if warnings:
        out.append("[⚠ 未確認・警告 %d件（承認前に確認すること）]"
                   % len(warnings))
        for w in warnings:
            out.append("  - [%s] %s" % (w.get("path"),
                                        w.get("message")))
    else:
        out.append("[未確認・警告] なし")
    layout = d.get("layout") if isinstance(d.get("layout"), dict) else {}
    screen = layout.get("screen") or {}
    out.append("[配置] 画面 %sx%s" % (screen.get("w"), screen.get("h")))
    for e in _as_list(layout.get("entities")):
        if isinstance(e, dict):
            out.append("  - %s: x=%s y=%s w=%s h=%s" % (
                e.get("name"), e.get("x"), e.get("y"),
                e.get("w"), e.get("h")))
    out.append("[当たり判定]")
    for h in _as_list(d.get("hit_rules")):
        if isinstance(h, dict):
            approach = h.get("approach") if isinstance(
                h.get("approach"), dict) else {}
            out.append("  - %s: %s -> %s / %s %s 閾値=%s 境界=%s / "
                       "ダメージ=%s / ガード時=%s / 回避時=%s / "
                       "判定=%s%s" % (
                           h.get("id"), h.get("attacker"),
                           h.get("target"), h.get("kind"),
                           h.get("metric") or "", h.get("threshold"),
                           h.get("boundary"), h.get("damage"),
                           h.get("guard_effect"),
                           h.get("dodge_effect"), h.get("function"),
                           (" / 近づく手段=%s" % (
                               approach.get("description")
                               or approach.get("function")))
                           if approach else ""))
    out.append("[入力]")
    for m in _as_list(d.get("input_map")):
        if isinstance(m, dict):
            where = " ".join(x for x in (
                ("area=%s" % m.get("area")) if m.get("area") else "",
                ("key=%s" % m.get("key")) if m.get("key") else "")
                if x) or "area/keyなし"
            out.append("  - %s (%s) -> %s (担当 %s)" % (
                m.get("input"), where, m.get("action"),
                m.get("function")))
    out.append("[時間(秒)]")
    timing = d.get("timing")
    items = ([{"name": k, "seconds": v} for k, v in timing.items()]
             if isinstance(timing, dict) else _as_list(timing))
    for t in items:
        if isinstance(t, dict):
            rng = _timing_range_of(t)
            timer = t.get("timer_state") or t.get("state") \
                or t.get("timer")
            suffix = " (タイマー状態=%s)" % timer if timer else ""
            if rng is not None:
                out.append("  - %s: %s〜%s秒%s%s" % (
                    t.get("name"), rng[0], rng[1],
                    "（ランダム）" if t.get("random") else "",
                    suffix))
            else:
                out.append("  - %s: %s秒%s" % (
                    t.get("name"), t.get("seconds"), suffix))
    out.append("[状態遷移]")
    for t in _as_list(d.get("transitions")):
        if isinstance(t, dict):
            out.append("  - %s -> %s (条件: %s%s%s)" % (
                t.get("from"), t.get("to"), t.get("condition"),
                (" / 担当=%s" % t.get("function"))
                if t.get("function") else "",
                (" / 入力=%s" % t.get("input"))
                if t.get("input") else ""))
    out.append("[関数の割り振り]")
    for f in _as_list(d.get("functions")):
        if not isinstance(f, dict):
            continue
        ret = f.get("returns")
        ret_type = ret.get("type") if isinstance(ret, dict) else ret
        out.append("  - %s [%s]: %s / 戻り値=%s / 担当ルール=%s / "
                   "呼ぶ=%s" % (
            f.get("name"), _function_kind(f) or "kind未記入",
            f.get("role"), ret_type,
            ",".join(_as_list(f.get("rules"))) or "なし",
            ",".join(_as_list(f.get("calls"))) or "なし"))
    out.append("[ルール対応]")
    for r in _as_list(d.get("rules")):
        if isinstance(r, dict):
            out.append("  - %s: %s (担当 %s)" % (
                r.get("id"), r.get("description"), r.get("function")))
    return "\n".join(out)


SPEC_VIEWPOINTS = (
    "勝敗・目的（何をしたら勝ち/負けか、スコア）",
    "操作（対象デバイスで全アクションができるか）",
    "配置と距離（初期位置、射程・当たり判定との関係）",
    "移動（誰がどう動くか、近づく/離れる手段）",
    "時間（間隔・クールダウン・制限時間と、それを数える状態）",
    "状態（体力・スコア等の変数と初期値）",
    "終了とリセット（終了条件、もう一度遊ぶ操作と担当）",
    "画面の反応（当たった/避けた/終わったことが見て分かるか）",
    "難易度（敵の強さ・速さ・増え方）",
)


def build_spec_prompt(idea, target_device=None):
    """Spec-stage blank-finding prompt for the planner (Noah).

    Form only (Muse owns the form, Noah owns the content): from
    the user's free-text idea, ask for a spec draft that separates
    what the idea decided from what was missing, adopting the
    recommended option for every blank and listing it under
    assumptions -- never asking the user mid-way. Assumptions are
    shown to the user together at approval time. Text only; this
    never calls an AI engine."""
    device = normalize_target_device(target_device)
    if device is None:
        raise ValueError(
            "TARGET_DEVICE_INVALID:%s" % target_device)
    device_line = (
        "対象デバイスは既定のsmartphone（スマホ・縦画面480×800・"
        "タップ操作）です。全アクションがタップでできる仕様に"
        "してください。"
        if device == "smartphone" else
        "対象デバイスは依頼時に宣言されたkeyboard（PC・キー操作）"
        "です。全アクションにキーを割り当ててください。")
    return "\n".join([
        "あなたは企画担当です。以下の案から、ゲームの仕様案を"
        "書いてください。コードは書かないでください。",
        "",
        "[案]",
        idea or "(案なし)",
        "",
        "[前提]",
        "- " + device_line,
        "- 案に書かれていない点は、途中で質問せず、あなたが"
        "推奨案を採用して決めてください。採用した点は全て"
        "assumptions（仮定一覧）に残し、最後にまとめて本人が"
        "確認します。",
        "",
        "[観点（全てについて決めること）]",
    ] + ["- " + v for v in SPEC_VIEWPOINTS] + [
        "",
        "[出力形式]",
        "次のキーだけを持つ、インデントなしのコンパクトJSONだけを"
        "返してください。説明文・コードフェンスは付けないで"
        "ください。",
        json.dumps({
            "title": "<ゲーム名>",
            "target_device": device,
            "decided": {"<観点>": "<案で決まっていたこと>"},
            "assumptions": [
                {"item": "<仕様に無かった観点>",
                 "assumed": "<採用した推奨案>",
                 "reason": "<理由>",
                 "kind": "<time_limit/initial_in_range/damage/"
                         "reset_input/input_device/state_initial/"
                         "timing_value/hit_threshold/unchecked>",
                 "value": "<照合する値（制限時間なら秒数等）>",
                 "refs": ["<設計で現れる要素の予定名。例 "
                          "timing:match_time、hit_rules:H1、"
                          "input_map:tap:Reset、"
                          "layout.entities:ui_result>"]}],
            "spec_text": "<設計書を書くための仕様文。数字を含む>",
            "rules": [{"id": "R1",
                       "description": "<ルール>"}],
        }, ensure_ascii=False, separators=(",", ":")),
        "",
        "[厳守事項]",
        "- decided（案で決まっていたこと）と assumptions（仕様に"
        "無かったので推奨案を採用したこと）を混ぜないこと。",
        "- 観点のどれか1つでも未定のまま残さないこと。迷ったら"
        "推奨案を採用し、assumptionsに書くこと。",
        "- 配置と射程・当たり判定の数字は、実際に当たる関係に"
        "すること（初期配置が射程外なら近づく手段を決めること）。",
        "- 時間の数字には、それを数える状態の名前も決めること。",
        "- 終了条件と、もう一度遊ぶ操作・担当も決めること。",
        "- assumptionsの各件に kind/value/refs を付けること。"
        "kindは time_limit（制限時間）/timing_value/"
        "initial_in_range（初期射程内）/hit_threshold/damage"
        "（ダメージ量）/reset_input/input_device/state_initial "
        "のいずれかで、refsには設計書でその仮定が現れる要素の"
        "予定名（timing:名前、hit_rules:H1、input_map:入力名、"
        "layout.entities:要素名、state:状態名、target_device）"
        "を書くこと。設計段階で実在と値の一致を機械照合します。"
        "語彙に当てはまらない仮定だけ kind:\"unchecked\" と明示"
        "すること（承認要約に【未照合】印が出ます）。kindやrefs"
        "の無い仮定は不合格です。",
    ])


def _device_assumptions_lines(target_device, assumptions):
    device = normalize_target_device(target_device)
    lines = ["[対象デバイス] %s" % TARGET_DEVICE_LABELS.get(
        device, str(target_device))]
    # Reason and kind/value/refs ride along: dropping them here
    # is how assumptions became untraceable free text.
    texts = _assumption_texts({"assumptions": assumptions})
    if texts:
        lines.append("[仮定一覧（仕様に無く推奨案を採用した点。"
                     "理由・kind/value/refsごと設計書の"
                     "assumptionsへそのまま引き継ぐこと）]")
        lines += ["- " + t for t in texts if t]
    return lines


def build_design_prompt(spec_text, rules, target_device=None,
                        assumptions=None):
    rule_lines = []
    for r in rules or []:
        if isinstance(r, dict):
            rule_lines.append("- %s: %s" % (
                r.get("id"),
                r.get("description") or r.get("text") or ""))
        else:
            rule_lines.append("- %s" % r)
    return "\n".join([
        "あなたは企画担当です。以下の仕様とルール一覧から、ゲームの"
        "設計書を書いてください。コードは書かないでください。",
        "",
    ] + _device_assumptions_lines(target_device, assumptions) + [
        "",
        "[仕様]",
        spec_text or "(仕様なし)",
        "",
        "[ルール一覧(全件に担当関数と具体例を付けること)]",
        "\n".join(rule_lines) or "(ルールなし)",
        "",
        "[出力形式]",
        "次の型に沿った設計書JSONだけを返してください。説明文は"
        "付けないでください。",
        json.dumps(design_template(), ensure_ascii=False, indent=2),
        "",
        "[厳守事項]",
        "- 配置・当たり判定・入力対応・時間・状態遷移・関数契約を"
        "全部、数字と表で決めること。曖昧な表現で逃げないこと。",
        "- 当たり判定は距離か重なりか、何と何の距離か、閾値、"
        "境界ちょうどで当たるか、ガード時・回避時の扱いを書くこと。",
        "- 対象デバイスを target_device に書き、仮定一覧を"
        "assumptions に引き継ぐこと。smartphone（既定）では"
        "input_map全件にタップ領域areaを付けること。キーだけの"
        "操作は不合格（key:行にareaを付けるだけではタップ"
        "ボタンにならない。全アクションにtap:入力を用意し、"
        "キーは併用としてのみ残すこと）。keyboard宣言では"
        "全件にkeyを付けること。",
        "- 仮定の各件に kind/value/refs を付け、設計のどこに"
        "現れるか refs（timing:名前、hit_rules:H1、"
        "input_map:入力名、layout.entities:要素名、state:状態名、"
        "target_device）で示すこと。参照先の実在と値の一致を"
        "機械照合します（制限時間ならtiming項目、ダメージ量"
        "ならhit_rulesのdamage欄、初期射程内なら初期配置が"
        "実際に射程内、リセットなら入力領域が対象要素と重なる"
        "こと）。kind/refsの無い仮定は不合格。語彙に無い仮定"
        "だけ kind:\"unchecked\" と明示すること。",
        "- メインループ loop:{caller:\"frame_loop\",update:"
        "束ね役の関数名,draw:描画の関数名} を書くこと。"
        "loop宣言も呼び出し元も無いupdate/drawは不合格。",
        "- 時間は秒単位に統一し（ミリ秒で書かない）、各時間に"
        "それを数える専用のタイマー状態 timer_state（role=timerの"
        "宣言済み状態で書き手あり）を付けること。別の時間を"
        "数えている状態を共有・流用しないこと。",
        "- 全状態に role を書くこと（hp/position/distance/timer/"
        "flag/score/phase/other）。意味の合わない状態で欄を"
        "埋めないこと（例: 近づく手段の状態に体力hpは不可）。",
        "- 全関数に戻り値を決めること。束ね役(update等)も"
        "出来事リスト等を返すこと。戻り値なしは不合格。",
        "- 1つの関数に全ルールを背負わせないこと。役割は1関数1つ。",
        "- 全ルールに担当関数と、given-when-then の具体例"
        "(期待する戻り値または状態変化つき)を付けること。",
        "- 宣言していない状態名・関数名を使わないこと。",
        "- 具体例の前提で、常に存在する相手や要素を空にしないこと。",
        "- 全関数に kind を書くこと（orchestrator/draw/init/"
        "state_public/logic/input/hit/other）。必須4役割"
        "（束ね役・描画・初期化・状態公開）を各1つ以上含めること。",
        "- 終了状態（gameOver、kind=end、boolean）を state に入れ、"
        "リセット遷移には担当関数functionと、対応するinput_mapの"
        "入力名inputを付けること。",
        "- 入力・入口役割（init/状態公開）・遷移担当・メイン"
        "ループ宣言のどれからも calls で到達できない関数を"
        "作らないこと（誰も呼ばない関数は不合格）。",
        "- 当たり判定の相手同士を初期配置で重ねないこと。初期配置が"
        "射程外なら近づく手段 approach{function,state,description}"
        "を宣言すること（stateはrole=position/distanceで、"
        "functionがその書き手であること。射程内ならapproach"
        "宣言自体が矛盾で不合格）。metric は"
        "center_distance/vertical_gap/horizontal_gap/box_gap の"
        "いずれかで書くこと。",
        "- 仕様で範囲（例: 1.6〜2.4秒ランダム）の時間は固定値に"
        "せず min_seconds/max_seconds/random で書くこと。",
    ])


def design_hash(design):
    canon = json.dumps(design, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()


def load_design(task_id):
    path = os.path.join(_artifact_dir(task_id), "design.json")
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        return json.load(f)


# ------------------------------------------------------------------
# Approval gate (2026-12-11). Source of truth on disk:
#   artifacts/task-<id>/design.json          (the design document)
#   artifacts/task-<id>/design_approval.json (approval record)
# The approval record holds the canonical-JSON sha256 of the design
# (same canon as unit_stage interface/contracts hashes), so editing
# the design after approval makes the hash mismatch and closes the
# gate again. No AI calls anywhere in here.
# ------------------------------------------------------------------

def _design_path(task_id):
    return os.path.join(_artifact_dir(task_id), "design.json")


def _approval_path(task_id):
    return os.path.join(_artifact_dir(task_id),
                        "design_approval.json")


def save_design(task_id, design):
    """Save (overwrite) design.json. Saving an invalid design is
    allowed so work-in-progress can be parked; approval is what
    requires validity. Any earlier approval stops matching by hash
    unless the content is identical."""
    d = _artifact_dir(task_id)
    os.makedirs(d, exist_ok=True)
    with open(_design_path(task_id), "w", encoding="utf-8") as f:
        json.dump(design, f, ensure_ascii=False, indent=2)
        f.write("\n")
    return check_task_design(task_id)


def _spec_numbers_path(task_id):
    return os.path.join(_artifact_dir(task_id), "spec_numbers.json")


def load_spec_numbers(task_id):
    """Caller-supplied spec numbers for this task, if saved.
    Absent file = no spec-number check (legacy behaviour)."""
    path = _spec_numbers_path(task_id)
    if not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def save_spec_numbers(task_id, spec_numbers):
    if not isinstance(spec_numbers, dict):
        raise ValueError("SPEC_NUMBERS_MUST_BE_OBJECT")
    d = _artifact_dir(task_id)
    os.makedirs(d, exist_ok=True)
    with open(_spec_numbers_path(task_id), "w",
              encoding="utf-8") as f:
        json.dump(spec_numbers, f, ensure_ascii=False, indent=2)
        f.write("\n")
    return check_task_design(task_id)


def load_approval(task_id):
    path = _approval_path(task_id)
    if not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            rec = json.load(f)
        return rec if isinstance(rec, dict) else None
    except Exception:
        return None


def approve_design(task_id, approved_by, approved_at,
                   spec_numbers=None):
    """Record approval. Only a present, valid design can be
    approved; otherwise raises ValueError with a stable code."""
    design = load_design(task_id)
    if design is None:
        raise ValueError("DESIGN_NOT_PRESENT")
    if spec_numbers is None:
        spec_numbers = load_spec_numbers(task_id)
    result = validate_design(design, spec_numbers=spec_numbers)
    if not result["ok"]:
        raise ValueError("DESIGN_INVALID")
    rec = {
        "schema_version": 1,
        "design_hash": design_hash(design),
        "approved_by": approved_by,
        "approved_at": approved_at,
    }
    d = _artifact_dir(task_id)
    os.makedirs(d, exist_ok=True)
    with open(_approval_path(task_id), "w", encoding="utf-8") as f:
        json.dump(rec, f, ensure_ascii=False, indent=2)
        f.write("\n")
    return rec


def gate_state(task_id, gated=True, exempt=False, exempt_reason="",
               inherit_from=None, spec_numbers=None):
    """Full gate picture for one task.

    gated: whether this task needs an approved design at all
      (decided by the caller from kind/game/patch_of).
    exempt/exempt_reason: explicit, recorded exemption. An
      exemption without a reason never opens the gate.
    inherit_from: parent task id for internal patch tasks, which
      inherit the parent's approval instead of being gated alone.
    """
    present = os.path.exists(_design_path(task_id))
    design = None
    unreadable = False
    if present:
        try:
            design = load_design(task_id)
        except Exception:
            unreadable = True
    approval = load_approval(task_id)
    cur_hash = design_hash(design) if design is not None else None
    hash_match = bool(approval and cur_hash
                      and approval.get("design_hash") == cur_hash)
    approval_stale = bool(approval and not hash_match)
    if spec_numbers is None:
        spec_numbers = load_spec_numbers(task_id)
    if design is not None:
        result = validate_design(design,
                                 spec_numbers=spec_numbers)
        valid = result["ok"]
        errors = result["errors"]
        warnings = result["warnings"]
        summary = build_approval_summary(design)
        rejection = build_rejection_message(design, result)
    elif unreadable:
        valid = False
        errors = [{"code": "design_unreadable", "path": "design.json",
                   "message": "design.json がJSONとして読めません"}]
        warnings = []
        summary = ""
        rejection = "設計書ファイルが読めません。JSONとして保存し直してください。"
    else:
        valid = None
        errors = []
        warnings = []
        summary = ""
        rejection = ""
    approved = bool(hash_match and valid)

    if not gated:
        gate_open, code = True, "not_gated"
        reason = "設計書ゲートの対象外のタスクです。"
    elif inherit_from:
        gate_open, code = True, "inherited"
        reason = ("親タスク#%s の承認を継承する内部タスクのため、"
                  "個別の設計書ゲートでは止めません。" % inherit_from)
    elif exempt and (exempt_reason or "").strip():
        gate_open, code = True, "exempt"
        reason = "設計書ゲート免除（理由：%s）として記録されています。" \
            % exempt_reason.strip()
    elif exempt:
        gate_open, code = False, "exempt_reason_missing"
        reason = ("設計書ゲート免除には理由の記録が必要です。"
                  "理由なしの免除では生成に入れません。")
    elif approved:
        gate_open, code = True, "approved"
        reason = "設計書は照合合格・承認済みです。コード生成に入れます。"
    elif approval_stale:
        gate_open, code = False, "approval_stale"
        reason = ("承認後に設計書が書き換わっています"
                  "（ハッシュ不一致）。照合し直して再承認するまで"
                  "コード生成に入れません。")
    elif not present:
        gate_open, code = False, "no_design"
        reason = ("設計書がまだありません。社員（ノア）の設計書を"
                  "保存し、照合合格後に承認されるまで"
                  "コード生成に入れません。")
    elif not valid:
        gate_open, code = False, "invalid_design"
        reason = ("設計書が照合不合格です（%d件）。差し戻し文の"
                  "項目を直して合格し、承認されるまで"
                  "コード生成に入れません。" % len(errors))
    else:
        gate_open, code = False, "not_approved"
        reason = ("設計書は照合合格ですが未承認です。承認要約を"
                  "確認して承認するまでコード生成に入れません。")

    return {
        "present": present,
        "ok": valid,
        "valid": valid,
        "errors": errors,
        "warnings": warnings,
        "summary": summary,
        "rejection": rejection,
        "hash": cur_hash,
        "approved": approved,
        "approval": approval,
        "approval_stale": approval_stale,
        "hash_match": hash_match,
        "gated": bool(gated),
        "exempt": bool(exempt),
        "exempt_reason": exempt_reason or "",
        "inherit_from": inherit_from,
        "spec_numbers_present": spec_numbers is not None,
        "gate_open": gate_open,
        "gate_reason_code": code,
        "gate_reason": reason,
    }


def check_task_design(task_id, gated=True, exempt=False,
                      exempt_reason="", inherit_from=None,
                      spec_numbers=None):
    return gate_state(task_id, gated=gated, exempt=exempt,
                      exempt_reason=exempt_reason,
                      inherit_from=inherit_from,
                      spec_numbers=spec_numbers)


# ------------------------------------------------------------------
# Section-split intake (2026-12-11). Task 127 lesson: asking Noah
# for the whole design JSON in one response hit the output limit
# (~2,600 chars, cut mid-JSON three times). The design is therefore
# received in 4 section groups, each small enough for one response:
#   layout    : title + layout + hit_rules + input_map
#   state     : timing + state + transitions + invariants
#   functions : functions (chunkable: functions_1 .. functions_N)
#   rules     : rules
# Sections are stored under artifacts/task-<id>/design_sections/
# and assembled into design.json only when every group is present.
# A truncated / unparsable section is rejected at save time naming
# the section, so only that section needs re-asking.
# ------------------------------------------------------------------

SECTION_GROUPS = {
    "layout": ("title", "target_device", "assumptions", "loop",
               "layout", "hit_rules", "input_map"),
    "state": ("timing", "state", "transitions", "invariants"),
    "functions": ("functions",),
    "rules": ("rules",),
}
SECTION_ORDER = ("layout", "state", "functions", "rules")
MAX_FUNCTION_CHUNKS = 8
# One design response cut off around 2,600 chars in practice; keep
# each section's requested output comfortably below that.
SECTION_OUTPUT_BUDGET = 2000
# Worker per-message input limit is 4,000 chars; prompts stay under
# the same 3,900 safe line app.py uses for AI messages.
DESIGN_PROMPT_LIMIT = 3900


def _section_name(raw):
    """Normalize a section name, or None if not a known section.
    functions_1 .. functions_<MAX> are function chunks."""
    name = (raw or "").strip().lower()
    if name in SECTION_GROUPS:
        return name
    if name.startswith("functions_"):
        suffix = name[len("functions_"):]
        if suffix.isdigit() and 1 <= int(suffix) <= MAX_FUNCTION_CHUNKS:
            return "functions_%d" % int(suffix)
    return None


def _section_keys(section):
    if section.startswith("functions"):
        return ("functions",)
    return SECTION_GROUPS[section]


def _sections_dir(task_id):
    return os.path.join(_artifact_dir(task_id), "design_sections")


def _section_path(task_id, section):
    return os.path.join(_sections_dir(task_id), section + ".json")


def _parse_section_payload(section, payload):
    """Accept a dict, or raw AI response text. Raise ValueError with
    a stable code naming the section when it cannot be read, so the
    caller can re-ask only that section."""
    data = payload
    if isinstance(payload, str):
        text = payload.strip()
        if text.startswith("```"):
            lines = text.split("\n")
            lines = lines[1:]
            if lines and lines[-1].strip() == "```":
                lines = lines[:-1]
            text = "\n".join(lines).strip()
        try:
            data = json.loads(text)
        except Exception as e:
            raise ValueError(
                "SECTION_JSON_UNREADABLE:%s:%s" % (section, e))
    if not isinstance(data, dict):
        raise ValueError("SECTION_MUST_BE_OBJECT:%s" % section)
    allowed = _section_keys(section)
    extra = [k for k in data if k not in allowed]
    if extra:
        raise ValueError("SECTION_UNEXPECTED_KEYS:%s:%s"
                         % (section, ",".join(sorted(extra))))
    present = [k for k in allowed if k in data]
    if not present:
        raise ValueError("SECTION_EMPTY:%s:expected one of %s"
                         % (section, ",".join(allowed)))
    for key in present:
        v = data[key]
        if key in ("layout", "loop"):
            if not isinstance(v, dict):
                raise ValueError("SECTION_BAD_SHAPE:%s:%s must be "
                                 "an object" % (section, key))
        elif key in ("title", "target_device"):
            if not isinstance(v, str):
                raise ValueError("SECTION_BAD_SHAPE:%s:%s must "
                                 "be a string" % (section, key))
        elif not isinstance(v, list):
            raise ValueError("SECTION_BAD_SHAPE:%s:%s must be "
                             "a list" % (section, key))
    return data


def load_design_sections(task_id):
    """{section_name: payload} for every stored section file."""
    out = {}
    d = _sections_dir(task_id)
    if not os.path.isdir(d):
        return out
    for fname in sorted(os.listdir(d)):
        if not fname.endswith(".json"):
            continue
        name = _section_name(fname[:-5])
        if not name:
            continue
        try:
            with open(os.path.join(d, fname), encoding="utf-8") as f:
                out[name] = json.load(f)
        except Exception:
            out[name] = None
    return out


def _missing_groups(sections):
    missing = []
    for group in SECTION_ORDER:
        if group == "functions":
            if not any(k == "functions" or k.startswith("functions_")
                       for k in sections):
                missing.append(group)
        elif group not in sections:
            missing.append(group)
    return missing


def _assemble_from_sections(sections):
    """Merge section payloads into one design dict (no saving)."""
    design = {"schema_version": 1, "title": ""}
    for group in ("layout", "state", "rules"):
        payload = sections.get(group) or {}
        for key in SECTION_GROUPS[group]:
            if key in payload:
                design[key] = payload[key]
    funcs = []
    chunk_names = sorted(
        (k for k in sections if k.startswith("functions_")),
        key=lambda k: int(k.split("_")[1]))
    names = (["functions"] if "functions" in sections else []) \
        + chunk_names
    for name in names:
        payload = sections.get(name) or {}
        funcs.extend(_as_list(payload.get("functions")))
    design["functions"] = funcs
    return design


def design_sections_status(task_id):
    """Which sections are stored / missing, and whether the stored
    sections differ from the currently assembled design.json (so an
    approval that no longer matches is visible, not silent)."""
    sections = load_design_sections(task_id)
    unreadable = sorted(k for k, v in sections.items() if v is None)
    usable = {k: v for k, v in sections.items() if v is not None}
    missing = _missing_groups(usable)
    complete = not missing and not unreadable
    assembled_hash = None
    if complete:
        assembled_hash = design_hash(_assemble_from_sections(usable))
    current = None
    try:
        current = load_design(task_id)
    except Exception:
        current = None
    current_hash = design_hash(current) if current is not None else None
    return {
        "present_sections": sorted(sections.keys()),
        "missing_sections": missing,
        "unreadable_sections": unreadable,
        "complete": complete,
        "function_chunks": sorted(
            k for k in sections if k.startswith("functions_")),
        "sections_hash": assembled_hash,
        "design_hash": current_hash,
        "sections_match_design": bool(
            assembled_hash and current_hash
            and assembled_hash == current_hash),
        "sections_changed_since_assembly": bool(
            assembled_hash and current_hash
            and assembled_hash != current_hash),
    }


def save_design_section(task_id, section, payload):
    """Store one section. Unparsable payloads are NOT stored and
    raise ValueError naming the section. When this save completes
    the set, the design is assembled into design.json right away
    (an earlier approval then stops matching by hash if the
    content changed, which the gate state shows)."""
    name = _section_name(section)
    if not name:
        raise ValueError("SECTION_UNKNOWN:%s" % section)
    data = _parse_section_payload(name, payload)
    d = _sections_dir(task_id)
    os.makedirs(d, exist_ok=True)
    with open(_section_path(task_id, name), "w",
              encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
    status = design_sections_status(task_id)
    assembled = False
    gate = None
    if status["complete"]:
        gate = assemble_design(task_id)["gate"]
        assembled = True
        status = design_sections_status(task_id)
    return {"section": name, "sections": status,
            "assembled": assembled, "gate": gate}


def assemble_design(task_id):
    """Assemble stored sections into design.json and validate.
    Raises ValueError naming every missing group."""
    sections = load_design_sections(task_id)
    unreadable = sorted(k for k, v in sections.items() if v is None)
    if unreadable:
        raise ValueError("SECTION_JSON_UNREADABLE:%s"
                         % ",".join(unreadable))
    missing = _missing_groups(sections)
    if missing:
        raise ValueError("DESIGN_SECTIONS_MISSING:%s"
                         % ",".join(missing))
    design = _assemble_from_sections(sections)
    gate = save_design(task_id, design)
    return {"design": design, "gate": gate,
            "sections": design_sections_status(task_id)}



# ------------------------------------------------------------------
# Design diff intake (2026-12-12, user decision).
#
# Rewriting a whole section to fix a few entries kept breaking
# unrelated parts (task 127: 13 semantic errors -> 36 after section
# rewrites, because cross-section names were reinvented).  The diff
# form lets the planner return ONLY the entries/fields that change;
# the machine applies them to a copy, untouched entries stay
# byte-identical in content, and a diff gate rejects any diff whose
# validation gets worse (more errors, or a new error code).  Both
# conditions are used: count alone would let a diff trade five old
# errors for five new ones, and new-code alone would let the same
# error multiply.  A diff that needs dependent changes (add a timer
# state AND point timing at it) must carry them in one diff.
# ------------------------------------------------------------------

DIFF_MAX_OPS = 24
DIFF_MAX_CHARS = 2400
DIFF_MAX_VALUE_CHARS = 900

# collection -> (section, key field or None, location in design)
# location: tuple of dict keys to the list (or dict for screen/top)
_DIFF_COLLECTIONS = {
    "top": ("layout", None, ()),
    "assumptions": ("layout", "item", ("assumptions",)),
    "layout.screen": ("layout", None, ("layout", "screen")),
    "loop": ("layout", None, ("loop",)),
    "layout.entities": ("layout", "name", ("layout", "entities")),
    "hit_rules": ("layout", "id", ("hit_rules",)),
    "input_map": ("layout", "input", ("input_map",)),
    "timing": ("state", "name", ("timing",)),
    "state": ("state", "name", ("state",)),
    "transitions": ("state", None, ("transitions",)),
    "invariants": ("state", "id", ("invariants",)),
    "functions": ("functions", "name", ("functions",)),
    "rules": ("rules", "id", ("rules",)),
}
_DIFF_TOP_FIELDS = ("title", "target_device")
_DIFF_OPS = ("replace", "add", "remove")
# Chars kept free in every diff prompt so the previous
# rejection reason can always be attached on the next attempt
# (task 127: prompts filled to the 3,900 limit left no room for
# the feedback, so the same section/collection mix-up repeated).
DIFF_PROMPT_FEEDBACK_RESERVE = 500


def _diff_section_mapping_text():
    """collection -> section table, grouped by section. The
    planner kept confusing the two (section:"timing", correct
    is "state"), so the table rides in the protected part of
    every diff prompt and in section/collection errors."""
    grouped = {}
    for collection, (section, _k, _loc) in \
            _DIFF_COLLECTIONS.items():
        grouped.setdefault(section, []).append(collection)
    parts = []
    for section in SECTION_ORDER:
        if section in grouped:
            parts.append("%s=%s" % (
                section, "/".join(grouped[section])))
    return "section対応表（collection→section）: " \
        + "; ".join(parts)


def _diff_entry_key(collection, entry):
    if not isinstance(entry, dict):
        return None
    if collection == "transitions":
        if entry.get("id"):
            return str(entry["id"])
        if entry.get("from") is not None and entry.get("to") is not None:
            return "%s->%s" % (entry["from"], entry["to"])
        return None
    key_field = _DIFF_COLLECTIONS[collection][1]
    if key_field and entry.get(key_field) is not None:
        return str(entry[key_field])
    return None


def _diff_locate(design, collection, create=False):
    """Return the list (or dict for top/screen) for a collection."""
    _section, _key, loc = _DIFF_COLLECTIONS[collection]
    node = design
    for part in loc:
        if not isinstance(node, dict):
            return None
        if part not in node:
            if not create:
                return None
            node[part] = [] if part == loc[-1] and collection not in (
                "layout.screen", "loop") else {}
        node = node[part]
    return node


def _parse_design_diff_data(payload):
    """Global diff shape checks only (JSON readable, ops list,
    size caps).  Per-op format errors are NOT raised here; see
    parse_design_diff (strict) and parse_design_diff_partial."""
    data = payload
    if isinstance(payload, str):
        text = payload.strip()
        if text.startswith("```"):
            lines = text.split("\n")
            lines = lines[1:]
            if lines and lines[-1].strip() == "```":
                lines = lines[:-1]
            text = "\n".join(lines).strip()
        try:
            data = json.loads(text)
        except Exception as e:
            raise ValueError("DESIGN_DIFF_JSON_UNREADABLE:%s" % e)
    if isinstance(data, list):
        data = {"ops": data}
    if not isinstance(data, dict) or not isinstance(
            data.get("ops"), list):
        raise ValueError(
            "DESIGN_DIFF_MUST_BE_OPS:差分は {\"ops\":[...]} 形式で、"
            "変える項目だけを返すこと。セクション全体の置換は不可")
    extra = [k for k in data if k not in ("ops", "unresolved")]
    if extra:
        raise ValueError(
            "DESIGN_DIFF_UNEXPECTED_KEYS:%s（セクション全体の置換は"
            "不可。opsだけを返すこと）" % ",".join(sorted(extra)))
    ops = data["ops"]
    unresolved = data.get("unresolved")
    if unresolved is not None and not _nonempty_str(unresolved):
        raise ValueError(
            "DESIGN_DIFF_UNRESOLVED_SHAPE:unresolvedは理由の文字列")
    if not ops and not unresolved:
        raise ValueError("DESIGN_DIFF_EMPTY:opsが空です")
    if len(ops) > DIFF_MAX_OPS:
        raise ValueError(
            "DESIGN_DIFF_TOO_MANY_OPS:%d件（上限%d件。直す範囲を"
            "分けること）" % (len(ops), DIFF_MAX_OPS))
    chars = len(json.dumps(data, ensure_ascii=False,
                           separators=(",", ":")))
    if chars > DIFF_MAX_CHARS:
        raise ValueError(
            "DESIGN_DIFF_TOO_LARGE:%d字（上限%d字。変える項目だけに"
            "絞ること）" % (chars, DIFF_MAX_CHARS))
    return ops, unresolved


def _normalize_diff_op(op):
    """Copy an op with section filled in from its collection,
    correcting a wrong section instead of rejecting the op.
    Existing diffs that carry section keep working."""
    op = dict(op)
    collection = op.get("collection")
    if collection in _DIFF_COLLECTIONS:
        op["section"] = _DIFF_COLLECTIONS[collection][0]
    return op


def normalize_diff_allow(allowed):
    """Normalize a diff scope declaration ("allowed").

    Shape: {"max_ops": N, "allow": [{"collection": ...,
    "key"/"keys": ..., "field"/"fields": ..., "op"/"ops": ...}]}
    (a bare list is shorthand for {"allow": [...]}).  An entry
    matches an op when collection matches and every specified
    restriction matches; "*" (or omitting key/field/op) means
    unrestricted on that axis.  For an add op the target key is
    read from the entry being added, so a dependency add can be
    allowed by collection+op alone.  Returns None when no scope
    was declared (legacy behaviour), else
    {"allow": [entry, ...] or None, "max_ops": int or None}
    where allow=None means only the ops cap applies.
    Malformed declarations raise ValueError: a scope that cannot
    be read must not silently become "everything allowed"."""
    if allowed is None:
        return None
    if isinstance(allowed, list):
        allowed = {"allow": allowed}
    if not isinstance(allowed, dict):
        raise ValueError(
            "DESIGN_DIFF_ALLOW_SHAPE:allowedは"
            "{\"max_ops\":N,\"allow\":[{...}]} 形式")
    extra = [k for k in allowed if k not in ("allow", "max_ops")]
    if extra:
        raise ValueError(
            "DESIGN_DIFF_ALLOW_KEYS:%s（allow/max_opsのみ）"
            % ",".join(sorted(extra)))
    max_ops = allowed.get("max_ops")
    if max_ops is not None and (
            not isinstance(max_ops, int)
            or isinstance(max_ops, bool) or max_ops < 1):
        raise ValueError(
            "DESIGN_DIFF_ALLOW_MAX_OPS:max_opsは1以上の整数")
    raw_allow = allowed.get("allow")
    if raw_allow is None:
        if max_ops is None:
            raise ValueError(
                "DESIGN_DIFF_ALLOW_EMPTY:allowかmax_opsの"
                "どちらかが必要")
        return {"allow": None, "max_ops": max_ops}
    if not isinstance(raw_allow, list) or not raw_allow:
        raise ValueError(
            "DESIGN_DIFF_ALLOW_EMPTY:allowは1件以上のリスト")
    entries = []
    for i, entry in enumerate(raw_allow):
        where = "allow[%d]" % i
        if not isinstance(entry, dict):
            raise ValueError(
                "DESIGN_DIFF_ALLOW_SHAPE:%sはオブジェクト" % where)
        extra = [k for k in entry if k not in (
            "collection", "key", "keys", "field", "fields",
            "op", "ops")]
        if extra:
            raise ValueError(
                "DESIGN_DIFF_ALLOW_KEYS:%s %s"
                % (where, ",".join(sorted(extra))))
        collection = entry.get("collection")
        if collection not in _DIFF_COLLECTIONS:
            raise ValueError(
                "DESIGN_DIFF_ALLOW_COLLECTION:%s collection=%s"
                "（%s）" % (where, collection,
                            "/".join(sorted(_DIFF_COLLECTIONS))))
        def _str_list(singular, plural):
            values = []
            if entry.get(singular) is not None:
                values.append(entry[singular])
            if entry.get(plural) is not None:
                if not isinstance(entry[plural], list):
                    raise ValueError(
                        "DESIGN_DIFF_ALLOW_SHAPE:%s %sはリスト"
                        % (where, plural))
                values += entry[plural]
            if not values:
                return None
            out = []
            for v in values:
                if not _nonempty_str(v):
                    raise ValueError(
                        "DESIGN_DIFF_ALLOW_SHAPE:%s %sは文字列"
                        % (where, plural))
                if v == "*":
                    return None
                if v not in out:
                    out.append(v)
            return out
        ops = _str_list("op", "ops")
        if ops is not None and any(o not in _DIFF_OPS
                                   for o in ops):
            raise ValueError(
                "DESIGN_DIFF_ALLOW_OP:%s op=%s"
                "（replace/add/remove）" % (where, ops))
        entries.append({
            "collection": collection,
            "keys": _str_list("key", "keys"),
            "fields": _str_list("field", "fields"),
            "ops": ops,
        })
    return {"allow": entries, "max_ops": max_ops}


def _diff_op_target_key(op):
    if op.get("key") is not None:
        return str(op["key"])
    if op.get("op") == "add" and isinstance(
            op.get("value"), dict):
        return _diff_entry_key(op["collection"], op["value"])
    return None


def _diff_op_in_scope(op, normalized_allow):
    """True when op is inside the declared scope.  Scope is
    enforced mechanically at apply time (out-of-scope ops are
    dropped with a reason, the rest still evaluated): telling
    the planner "only these two" in prose did not stop it
    spreading over every assumption and losing the whole diff
    to a shape error outside the target (task 127)."""
    allow = normalized_allow.get("allow")
    if allow is None:
        return True
    target_key = _diff_op_target_key(op)
    for entry in allow:
        if entry["collection"] != op.get("collection"):
            continue
        if entry["ops"] is not None \
                and op.get("op") not in entry["ops"]:
            continue
        if entry["keys"] is not None \
                and target_key not in entry["keys"]:
            continue
        if entry["fields"] is not None \
                and op.get("field") not in entry["fields"]:
            continue
        return True
    return False


def _diff_allow_text(normalized_allow):
    """Protected prompt block stating the mechanically enforced
    scope, so the planner sees exactly what will be dropped."""
    if not normalized_allow:
        return ""
    lines = ["[今回触ってよい範囲（保護。範囲外のopsは機械が"
             "理由付きで落とし、残りだけ評価します）]"]
    if normalized_allow.get("max_ops") is not None:
        lines.append("- opsは%d件まで（超えた分は落とします）"
                     % normalized_allow["max_ops"])
    for entry in normalized_allow.get("allow") or []:
        parts = [entry["collection"]]
        if entry["keys"] is not None:
            parts.append("key=%s" % "/".join(entry["keys"]))
        if entry["fields"] is not None:
            parts.append("field=%s" % "/".join(entry["fields"]))
        if entry["ops"] is not None:
            parts.append("op=%s" % "/".join(entry["ops"]))
        lines.append("- " + " ".join(parts))
    lines.append("- 上記以外のcollection/key/fieldは"
                 "今回触らないこと")
    return "\n".join(lines)


def parse_design_diff(payload):
    """Strict parse: every op must be well-formed.  Kept for
    callers/tests that want all-or-nothing; the diff gate itself
    uses parse_design_diff_partial so one malformed op cannot
    discard the good ops around it (task 127: a 13-op diff that
    would have fixed 9 of 10 errors was lost whole because the
    last input_map add had a string value)."""
    ops, _unresolved = _parse_design_diff_data(payload)
    for i, op in enumerate(ops):
        _validate_diff_op(i, op)
    return [_normalize_diff_op(op) for op in ops]


def _dropped_op(index, op, reason):
    code = str(reason).split(":", 1)[0]
    return {"index": index, "op": op, "reason": str(reason),
            "code": code if code.startswith("DESIGN_DIFF")
            else "DESIGN_DIFF_OP_INVALID"}


def parse_design_diff_partial(payload):
    """Parse for the diff gate: global shape errors (unreadable
    JSON, not an ops list, section replacement, size caps) still
    raise, but an individual malformed op is dropped with its
    reason instead of rejecting the whole diff.  Returns
    ([(index, op), ...] kept, [dropped, ...])."""
    ops, unresolved = _parse_design_diff_data(payload)
    kept, dropped = [], []
    for i, op in enumerate(ops):
        try:
            _validate_diff_op(i, op)
            kept.append((i, _normalize_diff_op(op)))
        except ValueError as e:
            dropped.append(_dropped_op(i, op, e))
    return kept, dropped, unresolved


def _validate_diff_op(i, op):
    p = "ops[%d]" % i
    if not isinstance(op, dict):
        raise ValueError("DESIGN_DIFF_OP_SHAPE:%s" % p)
    kind = op.get("op")
    if kind not in _DIFF_OPS:
        raise ValueError(
            "DESIGN_DIFF_OP_UNKNOWN:%s op=%s（replace/add/remove）"
            % (p, kind))
    collection = op.get("collection")
    if collection not in _DIFF_COLLECTIONS:
        raise ValueError(
            "DESIGN_DIFF_COLLECTION_UNKNOWN:%s collection=%s（%s）"
            "\n%s"
            % (p, collection,
               "/".join(sorted(_DIFF_COLLECTIONS)),
               _diff_section_mapping_text()))
    # section is NOT required and never an error: it is fully
    # determined by collection, so the machine fills/corrects it
    # (see _normalize_diff_op).  Asking the planner to also write
    # it only created a section/collection mix-up failure mode
    # that no prompt wording removed (task 127, repeated even
    # with the mapping table in the prompt).  An unknown
    # collection above is still an error.
    field = op.get("field")
    if field is not None and not _nonempty_str(field):
        raise ValueError("DESIGN_DIFF_FIELD_SHAPE:%s" % p)
    if collection == "top":
        if field not in _DIFF_TOP_FIELDS:
            raise ValueError(
                "DESIGN_DIFF_TOP_FIELD:%s field=%s（%sのみ。セクション"
                "全体の置換は不可）"
                % (p, field, "/".join(_DIFF_TOP_FIELDS)))
        if kind == "add":
            raise ValueError(
                "DESIGN_DIFF_TOP_ADD:%s topはreplace/removeのみ" % p)
    if collection in ("layout.screen", "loop") and not field:
        raise ValueError(
            "DESIGN_DIFF_SCREEN_FIELD:%s %sはfield必須"
            % (p, collection))
    if kind in ("replace", "add") and "value" not in op:
        raise ValueError("DESIGN_DIFF_VALUE_MISSING:%s" % p)
    if "value" in op:
        vchars = len(json.dumps(op["value"], ensure_ascii=False,
                                separators=(",", ":")))
        if vchars > DIFF_MAX_VALUE_CHARS:
            raise ValueError(
                "DESIGN_DIFF_VALUE_TOO_LARGE:%s %d字（上限%d字。"
                "項目全体ではなくフィールド単位で変えること）"
                % (p, vchars, DIFF_MAX_VALUE_CHARS))
    if kind == "add" and field:
        raise ValueError(
            "DESIGN_DIFF_ADD_FIELD:%s addは新しい項目の追加のみ。"
            "既存項目のフィールド追加・変更はreplace" % p)
    if kind == "add" and collection in (
            "top", "layout.screen", "loop"):
        raise ValueError(
            "DESIGN_DIFF_ADD_TARGET:%s %sへはaddできません"
            % (p, collection))


def apply_design_diff_ops(design, ops):
    """Apply validated ops to a deep copy.  Untouched entries are
    not modified.  Raise ValueError naming the op that cannot be
    applied (unknown key, duplicate add, ...)."""
    import copy as _copy
    new = _copy.deepcopy(design)
    for i, op in enumerate(ops):
        p = "ops[%d]" % i
        kind = op["op"]
        collection = op["collection"]
        field = op.get("field")
        key = op.get("key")
        if collection == "top":
            if kind == "replace":
                new[field] = _copy.deepcopy(op["value"])
            else:  # remove
                new.pop(field, None)
            continue
        if collection in ("layout.screen", "loop"):
            screen = _diff_locate(new, collection, create=True)
            if not isinstance(screen, dict):
                raise ValueError(
                    "DESIGN_DIFF_TARGET_SHAPE:%s %s"
                    % (p, collection))
            if kind == "remove":
                screen.pop(field, None)
            else:
                screen[field] = _copy.deepcopy(op["value"])
            continue
        lst = _diff_locate(new, collection, create=(kind == "add"))
        if lst is None:
            raise ValueError(
                "DESIGN_DIFF_COLLECTION_MISSING:%s %sが設計書に"
                "ありません" % (p, collection))
        if isinstance(lst, dict):
            # timing stored as {name: seconds} dict (legacy shape)
            if collection != "timing":
                raise ValueError(
                    "DESIGN_DIFF_TARGET_SHAPE:%s %s" % (p, collection))
            if kind == "add":
                entry = op["value"]
                k = _diff_entry_key(collection, entry)
                if not k or k in lst:
                    raise ValueError(
                        "DESIGN_DIFF_ADD_DUPLICATE:%s %s" % (p, k))
                lst[k] = entry.get("seconds")
            elif key is not None and str(key) in lst:
                if kind == "remove" and not field:
                    del lst[str(key)]
                elif field == "seconds":
                    lst[str(key)] = op["value"]
                else:
                    raise ValueError(
                        "DESIGN_DIFF_TIMING_DICT:%s timingが辞書形式"
                        "のためfield %s は書けません" % (p, field))
            else:
                raise ValueError(
                    "DESIGN_DIFF_KEY_UNKNOWN:%s %s key=%s は設計書に"
                    "ありません。既存のkey: %s"
                    % (p, collection, key,
                       ", ".join(str(k) for k in lst.keys())))
            continue
        if not isinstance(lst, list):
            raise ValueError(
                "DESIGN_DIFF_TARGET_SHAPE:%s %s" % (p, collection))
        if kind == "add":
            entry = op["value"]
            if not isinstance(entry, dict):
                raise ValueError(
                    "DESIGN_DIFF_ADD_ENTRY:%s addのvalueは項目"
                    "オブジェクト" % p)
            k = _diff_entry_key(collection, entry)
            if not k:
                raise ValueError(
                    "DESIGN_DIFF_ADD_KEY_MISSING:%s %s の項目に"
                    "識別子がありません" % (p, collection))
            if key is not None and str(key) != k:
                raise ValueError(
                    "DESIGN_DIFF_ADD_KEY_MISMATCH:%s key=%s value側=%s"
                    % (p, key, k))
            if any(_diff_entry_key(collection, e) == k for e in lst):
                raise ValueError(
                    "DESIGN_DIFF_ADD_DUPLICATE:%s %s key=%s は既に"
                    "あります（変更はreplace）" % (p, collection, k))
            lst.append(_copy.deepcopy(entry))
            continue
        # replace / remove on an existing entry
        if key is None:
            raise ValueError(
                "DESIGN_DIFF_KEY_MISSING:%s %s の対象keyがありません"
                % (p, collection))
        idx = None
        for j, e in enumerate(lst):
            if _diff_entry_key(collection, e) == str(key):
                idx = j
                break
        if idx is None:
            raise ValueError(
                "DESIGN_DIFF_KEY_UNKNOWN:%s %s key=%s は設計書に"
                "ありません。既存のkey: %s"
                % (p, collection, key,
                   ", ".join(str(_diff_entry_key(collection, e))
                             for e in lst)))
        if kind == "remove":
            if field:
                if isinstance(lst[idx], dict):
                    lst[idx].pop(field, None)
            else:
                del lst[idx]
        else:  # replace
            if field:
                if not isinstance(lst[idx], dict):
                    raise ValueError(
                        "DESIGN_DIFF_TARGET_SHAPE:%s %s" % (p, collection))
                lst[idx][field] = _copy.deepcopy(op["value"])
            else:
                entry = op["value"]
                if not isinstance(entry, dict) or \
                        _diff_entry_key(collection, entry) != str(key):
                    raise ValueError(
                        "DESIGN_DIFF_REPLACE_KEY:%s 項目全体の置換は"
                        "同じkeyの項目のみ" % p)
                lst[idx] = _copy.deepcopy(entry)
    return new


def sync_access_declarations(design):
    """Mechanically sync the duplicated access declarations.

    State writers/readers and function writes/reads declare the
    same relation twice (state.writers=[fn] <=> fn.writes=[state]).
    Requiring the planner to update both sides in one diff is the
    same double-specification trap as section/collection: task 127
    lost two otherwise-correct diffs to writer_mismatch alone.
    Neither side is authoritative; the union of both declarations
    is, because either side stating the access is the planner
    declaring that intent.  There is no meaningful intentional
    mismatch: the two fields are two spellings of one relation.
    Deleting an access therefore means removing it from BOTH
    sides in the same diff (or removing the state/function);
    removing it from one side only is re-added from the other.
    Unknown state/function names are left untouched so validation
    still reports them.  Misspelled field names from the other
    side (function.writers, state.writes, ...) are folded into
    the correct field.  Returns (synced_design, [change, ...]);
    the input is not mutated and entries already in sync are
    left byte-identical.
    """
    import copy as _copy
    new = _copy.deepcopy(design) if isinstance(design, dict) else {}
    changes = []
    states = [st for st in _as_list(new.get("state"))
              if isinstance(st, dict) and st.get("name")]
    funcs = [f for f in _as_list(new.get("functions"))
             if isinstance(f, dict) and f.get("name")]
    state_by_name = {st["name"]: st for st in states}
    fn_by_name = {f["name"]: f for f in funcs}
    # Fold alias field names into the canonical field.
    for entry, alias, canon in (
            [(st, "writes", "writers") for st in states]
            + [(st, "reads", "readers") for st in states]
            + [(f, "writers", "writes") for f in funcs]
            + [(f, "readers", "reads") for f in funcs]):
        if alias in entry:
            merged = list(_as_list(entry.get(canon)))
            for v in _as_list(entry.pop(alias)):
                if v not in merged:
                    merged.append(v)
            entry[canon] = merged
            changes.append("%s.%s->%s" % (entry["name"], alias, canon))
    for state_field, fn_field in (("writers", "writes"),
                                  ("readers", "reads")):
        # Union relation, in design order for determinism.
        pairs = set()
        for st in states:
            for fn_name in _as_list(st.get(state_field)):
                if fn_name in fn_by_name:
                    pairs.add((st["name"], fn_name))
        for f in funcs:
            for st_name in _as_list(f.get(fn_field)):
                if st_name in state_by_name:
                    pairs.add((st_name, f["name"]))
        for st in states:
            want = [f["name"] for f in funcs
                    if (st["name"], f["name"]) in pairs]
            have = list(_as_list(st.get(state_field)))
            # Keep unknown names (validation reports them) and the
            # planner's order; append only what sync adds.
            merged = have + [n for n in want if n not in have]
            if merged != have:
                st[state_field] = merged
                changes.append("state.%s.%s+=%s" % (
                    st["name"], state_field,
                    ",".join(n for n in want if n not in have)))
        for f in funcs:
            want = [st["name"] for st in states
                    if (st["name"], f["name"]) in pairs]
            have = list(_as_list(f.get(fn_field)))
            merged = have + [n for n in want if n not in have]
            if merged != have:
                f[fn_field] = merged
                changes.append("functions.%s.%s+=%s" % (
                    f["name"], fn_field,
                    ",".join(n for n in want if n not in have)))
    return new, changes


def apply_design_diff(design, payload, spec_numbers=None,
                      allowed=None):
    """Diff gate with partial acceptance.

    Ops are applied one at a time to a copy.  An op that is
    malformed (parse level) or cannot be applied (unknown key,
    duplicate add, string value where an entry object belongs,
    ...) is dropped with its index and reason, and the remaining
    ops are still evaluated: one bad op must not discard the
    good ops around it, because the planner does not remember
    the rejected diff and the good content would be lost.

    Dependency handling is the safe side in two layers:
    - apply-level: a later op that depended on a dropped op
      (e.g. replacing an entry whose add was dropped) fails to
      apply on its own and is dropped with its own reason.
    - semantic: a later op that applies mechanically but now
      references something the dropped op was supposed to
      declare makes validation worse, so the gate below rejects
      the whole remaining diff and the design stays unchanged.

    The gate itself is unchanged: accept only when validation
    does not get worse (error count must not increase AND no new
    error code may appear), even for a partially applied diff.
    A diff whose error count does not decrease is still accepted
    (preparatory steps must not be blocked); the before/after
    counts ride in the result so callers can see the transition.
    If every op is dropped the diff is rejected.  Global shape
    errors (unreadable JSON, size caps) still raise ValueError.
    """
    import copy as _copy
    normalized_allow = normalize_diff_allow(allowed)
    indexed_ops, dropped, unresolved = \
        parse_design_diff_partial(payload)
    if normalized_allow is not None:
        # Mechanical scope enforcement: out-of-scope ops and ops
        # beyond the declared cap are dropped with reasons
        # (partial acceptance), never applied.  The cap counts
        # in-scope ops, so a stray out-of-scope op cannot eat
        # the budget of the ops that were asked for.
        kept_ops = []
        max_ops = normalized_allow.get("max_ops")
        for i, op in indexed_ops:
            if not _diff_op_in_scope(op, normalized_allow):
                dropped.append(_dropped_op(
                    i, op,
                    "DESIGN_DIFF_OUT_OF_SCOPE:ops[%d] "
                    "collection=%s key=%s field=%s は今回の"
                    "許可範囲外です" % (
                        i, op.get("collection"),
                        _diff_op_target_key(op), op.get("field"))))
            elif max_ops is not None and len(kept_ops) >= max_ops:
                dropped.append(_dropped_op(
                    i, op,
                    "DESIGN_DIFF_SCOPE_MAX_OPS:ops[%d] は"
                    "許可されたops件数上限%d件を超えています"
                    % (i, max_ops)))
            else:
                kept_ops.append((i, op))
        indexed_ops = kept_ops
    before = validate_design(design, spec_numbers=spec_numbers)
    candidate = _copy.deepcopy(design)
    applied = []
    for i, op in indexed_ops:
        try:
            candidate = apply_design_diff_ops(candidate, [op])
            applied.append(op)
        except ValueError as e:
            reason = str(e).replace("ops[0]", "ops[%d]" % i, 1)
            dropped.append(_dropped_op(i, op, reason))
    dropped.sort(key=lambda d: d["index"])
    # Writers/readers vs writes/reads are one relation declared
    # twice; sync mechanically so a diff that declares access on
    # one side only is not lost to writer_mismatch.
    candidate, synced_access = sync_access_declarations(candidate)
    after = validate_design(candidate, spec_numbers=spec_numbers)
    before_codes = set(e["code"] for e in before["errors"])
    after_codes = set(e["code"] for e in after["errors"])
    new_codes = sorted(after_codes - before_codes)
    reasons = []
    if not applied and unresolved and not dropped:
        # Planner declared a missing prerequisite instead of
        # filling a field with a wrong-meaning name.  Not an
        # error: record it and let the caller split the stage.
        reasons.append("未解決として返されました: %s" % unresolved)
    elif not applied:
        reasons.append(
            "全てのopsが形式エラーのため不受理（%d件）"
            % len(dropped))
    if len(after["errors"]) > len(before["errors"]):
        reasons.append(
            "不合格が %d件→%d件 に増えました"
            % (len(before["errors"]), len(after["errors"])))
    if new_codes:
        reasons.append(
            "新しい種類の不合格が増えました: %s（依存する変更は"
            "同じ差分にまとめること）" % ", ".join(new_codes))
    accepted = not reasons
    dropped_note = "；".join(
        "ops[%d]を落としました: %s" % (d["index"], d["reason"])
        for d in dropped)
    reason = "；".join(reasons)
    if dropped_note:
        reason = (reason + "；" if reason else "") + dropped_note
    return {
        "accepted": accepted,
        "partial": bool(dropped and applied),
        "reason": reason,
        # Feedback text for the next diff prompt: gate reasons
        # plus every dropped op, so the planner can fix exactly
        # the ops that fell out.
        "feedback": reason,
        "ops": applied,
        "applied_ops": applied,
        "dropped_ops": dropped,
        "synced_access": synced_access,
        "allowed": normalized_allow,
        "unresolved": unresolved,
        "before_errors": len(before["errors"]),
        "after_errors": len(after["errors"]),
        "design": candidate if accepted else design,
        "candidate": candidate,
        "before": before,
        "after": after,
        "new_error_codes": new_codes,
    }


def _sync_sections_from_design(task_id, design):
    """Rewrite section files from design.json content (mechanical
    split, no content change) so sections and design stay in sync
    after a diff.  Functions keep the existing chunk count when
    possible."""
    existing = load_design_sections(task_id)
    chunk_names = sorted(
        (k for k in existing if k.startswith("functions_")),
        key=lambda k: int(k.split("_")[1]))
    d = _sections_dir(task_id)
    os.makedirs(d, exist_ok=True)
    for group in ("layout", "state", "rules"):
        payload = {k: design[k] for k in SECTION_GROUPS[group]
                   if k in design}
        with open(_section_path(task_id, group), "w",
                  encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
            f.write("\n")
    funcs = _as_list(design.get("functions"))
    n_chunks = max(1, len(chunk_names))
    per = max(1, -(-len(funcs) // n_chunks)) if funcs else 1
    chunks = [funcs[i:i + per] for i in range(0, len(funcs), per)] \
        or [[]]
    for i, chunk in enumerate(chunks, 1):
        with open(_section_path(task_id, "functions_%d" % i), "w",
                  encoding="utf-8") as f:
            json.dump({"functions": chunk}, f,
                      ensure_ascii=False, indent=2)
            f.write("\n")
    for name in chunk_names[len(chunks):]:
        try:
            os.remove(_section_path(task_id, name))
        except OSError:
            pass
    plain = os.path.join(d, "functions.json")
    if os.path.exists(plain):
        os.remove(plain)


def apply_design_diff_to_task(task_id, payload, recorded_at="",
                              allowed=None):
    """Load the task design, run the diff gate, and on acceptance
    save design.json + synced sections.  Every attempt (accepted or
    rejected) is recorded under design_diffs/ for audit."""
    design = load_design(task_id)
    if design is None:
        raise ValueError("DESIGN_NOT_PRESENT:task %s" % task_id)
    spec_numbers = load_spec_numbers(task_id)
    try:
        result = apply_design_diff(design, payload,
                                   spec_numbers=spec_numbers,
                                   allowed=allowed)
    except ValueError as e:
        if _lessons is not None:
            _lessons.record_diff_format_error(
                str(e), task_id=task_id,
                recorded_at=recorded_at)
        raise
    record = {
        "recorded_at": recorded_at,
        "accepted": result["accepted"],
        "partial": result["partial"],
        "reason": result["reason"],
        "feedback": result["feedback"],
        "ops": result["ops"],
        "dropped_ops": result["dropped_ops"],
        "synced_access": result.get("synced_access") or [],
        "allowed": result.get("allowed"),
        "unresolved": result["unresolved"],
        "before_errors": len(result["before"]["errors"]),
        "after_errors": len(result["after"]["errors"]),
        "new_error_codes": result["new_error_codes"],
        "before_hash": design_hash(design),
        "after_hash": design_hash(result["candidate"]),
    }
    ddir = os.path.join(_artifact_dir(task_id), "design_diffs")
    os.makedirs(ddir, exist_ok=True)
    stamp = re.sub(r"[^0-9A-Za-z]+", "", recorded_at or "") \
        or "diff"
    path = os.path.join(ddir, "diff_%s_%s.json" % (
        stamp, record["after_hash"][:8]))
    with open(path, "w", encoding="utf-8") as f:
        json.dump(record, f, ensure_ascii=False, indent=2)
        f.write("\n")
    result["record_path"] = path
    if result["accepted"]:
        save_design(task_id, result["design"])
        _sync_sections_from_design(task_id, result["design"])
    # Failure ledger: record dropped ops / new error codes /
    # the generalised shape of accepted ops, tagged for later
    # prompt selection.  Never blocks the diff outcome.
    if _lessons is not None:
        result["lessons"] = _lessons.record_diff_result(
            result, task_id=task_id, recorded_at=recorded_at,
            source=os.path.relpath(path, BASE_DIR))
    else:
        result["lessons"] = {"recorded": False,
                             "reason": "ledger_unavailable"}
    # Design-parts catalog: an accepted, improving diff grows
    # the matching candidate parts' track records (never
    # promotes; formal needs another task's passing design).
    if _parts is not None:
        result["parts"] = _parts.record_accepted_diff(
            result, task_id=task_id, recorded_at=recorded_at)
    else:
        result["parts"] = {"recorded": False,
                           "reason": "catalog_unavailable"}
    result["gate"] = check_task_design(task_id)
    result["sections"] = design_sections_status(task_id)
    return result


# Collections whose entry keys a diff may reference.  The name
# registry built from these is a protected prompt block: it is
# never trimmed, because a planner that cannot see the exact
# existing names invents plausible ones (task 127: input keys
# were truncated out of the prompt and the planner kept writing
# "KeyA" for "key:KeyA"; a state name was invented the same way).
_DIFF_REGISTRY_COLLECTIONS = (
    "assumptions", "layout.entities", "hit_rules", "input_map",
    "timing", "state", "transitions", "invariants", "functions",
    "rules")


def _diff_name_registry(design):
    """{collection: [entry keys]} for every diff-addressable
    collection, in design order, duplicates removed."""
    d = design if isinstance(design, dict) else {}
    registry = {}
    for collection in _DIFF_REGISTRY_COLLECTIONS:
        node = _diff_locate(d, collection)
        keys = []
        if isinstance(node, dict):
            # timing stored as {name: seconds} dict (legacy shape)
            keys = [str(k) for k in node.keys()]
        elif isinstance(node, list):
            for entry in node:
                key = _diff_entry_key(collection, entry)
                if key is not None:
                    keys.append(key)
        seen = set()
        uniq = []
        for key in keys:
            if key not in seen:
                seen.add(key)
                uniq.append(key)
        if uniq:
            registry[collection] = uniq
    return registry


def _diff_name_registry_text(registry):
    lines = [
        "[名前一覧（保護：無い名前を発明しない。新しい名前は"
        "宣言のaddも同じ差分に入れる。keyは表記そのまま）]"]
    for collection in _DIFF_REGISTRY_COLLECTIONS:
        keys = registry.get(collection)
        if keys:
            lines.append("- %s: %s" % (
                collection,
                json.dumps(keys, ensure_ascii=False,
                           separators=(",", ":"))))
    return "\n".join(lines)


def _verify_diff_prompt(prompt, registry, registry_text,
                        mapping_text=None, reserve=0,
                        candidates_text=None,
                        protected_texts=()):
    """Pre-send check: the prompt must fit the limit (minus the
    feedback reserve when no feedback is attached yet) and
    carry the whole name registry and the role-candidate block
    untruncated.  Raise instead of returning a prompt whose
    names were cut off; the caller then splits the scope."""
    if len(prompt) > DESIGN_PROMPT_LIMIT - reserve:
        raise ValueError(
            "DESIGN_DIFF_PROMPT_NO_FEEDBACK_MARGIN:%d字"
            "（差し戻し理由を添える余白%d字を残すと上限%d字。"
            "scopeを分けて依頼すること）"
            % (len(prompt), reserve,
               DESIGN_PROMPT_LIMIT - reserve))
    if candidates_text and candidates_text not in prompt:
        raise ValueError(
            "DESIGN_DIFF_PROMPT_CANDIDATES_CUT:"
            "参照候補が途切れた依頼文は返しません"
            "（scopeを分けて依頼すること）")
    for label, text in protected_texts:
        if text and text not in prompt:
            raise ValueError(
                "DESIGN_DIFF_PROMPT_PROTECTED_CUT:"
                "%sが途切れた依頼文は返しません"
                "（scopeを分けて依頼すること）" % label)
    if len(prompt) > DESIGN_PROMPT_LIMIT:
        raise ValueError(
            "DESIGN_DIFF_PROMPT_TOO_LARGE:%d字（上限%d字。"
            "scopeを分けて依頼すること）"
            % (len(prompt), DESIGN_PROMPT_LIMIT))
    if registry_text not in prompt or "省略" in registry_text:
        raise ValueError(
            "DESIGN_DIFF_PROMPT_REGISTRY_CUT:"
            "名前一覧が途切れた依頼文は返しません"
            "（scopeを分けて依頼すること）")
    for collection, keys in registry.items():
        for key in keys:
            if json.dumps(key, ensure_ascii=False) \
                    not in registry_text:
                raise ValueError(
                    "DESIGN_DIFF_PROMPT_REGISTRY_CUT:%s key=%s "
                    "が名前一覧にありません（scopeを分けて"
                    "依頼すること）" % (collection, key))
    return prompt


def _diff_relevant_entries(design, scope):
    """Current entries related to the requested scope, compact, so
    the planner diffs against what exists instead of reinventing
    names.  Identifiers live in the protected name registry, not
    here, so this detail block is the part that may be trimmed."""
    d = design if isinstance(design, dict) else {}
    out = {}
    if "functions" in scope and "state" in scope:
        out["functions"] = [{
            "name": f.get("name"), "kind": f.get("kind"),
            "calls": f.get("calls"), "reads": f.get("reads"),
            "writes": f.get("writes"), "rules": f.get("rules"),
        } for f in _as_list(d.get("functions"))
            if isinstance(f, dict)]
    if "layout" in scope:
        out["target_device"] = d.get("target_device")
        out["loop"] = d.get("loop")
        out["assumptions"] = d.get("assumptions")
        layout = d.get("layout") if isinstance(
            d.get("layout"), dict) else {}
        out["layout"] = {
            "screen": layout.get("screen"),
            "entities": layout.get("entities"),
        }
        out["hit_rules"] = [{
            "id": h.get("id"), "attacker": h.get("attacker"),
            "target": h.get("target"), "kind": h.get("kind"),
            "metric": h.get("metric"),
            "threshold": h.get("threshold"),
            "damage": h.get("damage"),
            "function": h.get("function"),
            "approach": h.get("approach"),
        } for h in _as_list(d.get("hit_rules"))
            if isinstance(h, dict)]
        out["input_map"] = [{
            "input": m.get("input"), "function": m.get("function"),
            "area": m.get("area"), "key": m.get("key"),
        } for m in _as_list(d.get("input_map"))
            if isinstance(m, dict)]
    if "state" in scope:
        out["timing"] = d.get("timing")
        out["state"] = [{
            "name": s.get("name"), "type": s.get("type"),
            "initial": s.get("initial"), "kind": s.get("kind"),
            "role": s.get("role"),
            "writers": s.get("writers"),
            "readers": s.get("readers"),
        } for s in _as_list(d.get("state"))
            if isinstance(s, dict)]
        out["transitions"] = d.get("transitions")
    if "functions" in scope:
        out["functions"] = [{
            "name": f.get("name"), "kind": f.get("kind"),
            "calls": f.get("calls"), "reads": f.get("reads"),
            "writes": f.get("writes"), "rules": f.get("rules"),
        } for f in _as_list(d.get("functions"))
            if isinstance(f, dict)]
    if "rules" in scope:
        out["rules"] = d.get("rules")
    return out


# Error codes whose fix must reference a state of a specific
# role.  The diff prompt lists ONLY the states whose role fits
# as usable candidates, so the planner cannot fill the field
# with a wrong-meaning existing name (task 127: playerHp as
# the approach state).  Prompt wording alone did not stop
# that; narrowing the candidate set does.
_DIFF_CANDIDATE_RULES = (
    ("approach.state", APPROACH_STATE_ROLES,
     ("hit_out_of_range_no_approach", "hit_approach_state",
      "hit_approach_function")),
    ("timing.timer_state", ("timer",),
     ("timing_no_timer_state", "timing_timer_state_")),
)


def _assumption_number_candidates(assumption):
    """Numbers literally present in the assumption text
    (assumed only; reason/item numbers are excluded, matching
    the assumption_value_not_in_text check).  The diff prompt
    shows these so the planner picks value from assumed instead
    of inventing one or borrowing a reason/design number
    (task 127: damage 10 came from reason "初期体力10")."""
    return _assumption_assumed_numbers(assumption)


def _assumption_kind_candidates(assumption):
    """Narrow kind candidates from keywords in the assumption
    text.  This is a shortlist, not a decision: the prompt says
    another kind (or explicit unchecked) is allowed when none
    fit.  Narrowing matters because the planner otherwise
    pairs kinds and refs by surface resemblance (task 127:
    a damage assumption declared initial_in_range)."""
    if isinstance(assumption, dict):
        text = " ".join(str(assumption.get(k) or "") for k in
                        ("item", "topic", "assumed", "decision",
                         "text", "reason")).lower()
    else:
        text = str(assumption or "").lower()
    kinds = []
    def add(kind, *words):
        if kind not in kinds and any(w in text for w in words):
            kinds.append(kind)
    if "射程" in text and any(w in text for w in
                              ("初期", "届く", "当たる", "射程内")):
        kinds.append("initial_in_range")
    add("hit_threshold", "射程", "閾値", "threshold")
    add("damage", "ダメージ", "damage")
    add("time_limit", "制限時間", "試合時間", "time limit",
        "time_limit")
    add("timing_value", "秒", "クールダウン", "タイマー",
        "間隔", "timer", "cooldown")
    # Reset/device are judged on item+assumed only: a reason
    # mentioning スマホ or an action list mentioning リセット
    # does not make the assumption about reset/device.
    if isinstance(assumption, dict):
        main = " ".join(str(assumption.get(k) or "") for k in
                        ("item", "topic", "assumed", "decision",
                         "text")).lower()
    else:
        main = text
    item_text = ""
    if isinstance(assumption, dict):
        item_text = str(assumption.get("item")
                        or assumption.get("topic") or "")
    if any(w in main for w in ("リセット操作", "結果画面",
                               "reset")) or \
            "リセット" in item_text:
        if "reset_input" not in kinds:
            kinds.append("reset_input")
    if any(w in main for w in ("スマートフォン", "スマホ",
                               "操作デバイス", "キーボード",
                               "keyboard", "タップ操作",
                               "キー操作", "target_device")):
        if "input_device" not in kinds:
            kinds.append("input_device")
    add("state_initial", "初期値", "初期体力", "初期hp",
        "initial")
    return kinds or ["unchecked"]


def _diff_assumption_hints_text(assumptions, scoped_errors):
    """Protected block: per-assumption numbers found in its own
    text plus narrowed kind candidates, for the assumptions
    that actually have scoped errors.  Empty when no assumption
    error is in scope."""
    if not any((e.get("code") or "").startswith("assumption_")
               for e in scoped_errors):
        return ""
    rows = _as_list(assumptions)
    indices = set()
    for e in scoped_errors:
        m = re.match(r"assumptions\[(\d+)\]",
                     str(e.get("path") or ""))
        if m:
            indices.add(int(m.group(1)))
    if not indices:
        indices = set(range(len(rows)))
    lines = [
        "[仮定の値・kind候補（保護）]",
        "仮定のkindは候補から選ぶ（合わなければ他kind、"
        "語彙外はunchecked明示）。valueの数値は仮定文"
        "（assumed）の数字だけから選ぶ（理由文の数字・既存値は"
        "不可。assumedに数字が無ければassumedへ数字を書く）。"
        "input_deviceはtarget_device既存値。"]
    for i in sorted(indices):
        if i >= len(rows):
            continue
        a = rows[i]
        if isinstance(a, dict):
            label = a.get("item") or a.get("topic") or \
                ("%d件目" % (i + 1))
        else:
            label = str(a)[:40] or ("%d件目" % (i + 1))
        numbers = _assumption_number_candidates(a)
        lines.append(
            "- %s: 数字%s kind候補%s" % (
                label,
                json.dumps(numbers, ensure_ascii=False)
                if numbers else "なし",
                "/".join(_assumption_kind_candidates(a))))
    return "\n".join(lines) if len(lines) > 2 else ""


def _diff_example_text(assumptions, scoped_errors):
    """Protected block: concrete op shapes for the error kinds
    in scope, placeholders only (never this design's answers).
    Showing the shape is what finally got loop fixed on task
    127; without it the planner rewrote approach.state on
    hit_rules instead of the distance state's initial, and
    paired assumption kinds/refs wrongly.  Dependency examples
    (add the element AND point the assumption at it, in one
    diff) are included only for kinds the erroneous
    assumptions plausibly need."""
    codes = [e.get("code") or "" for e in scoped_errors]
    lines = []
    if "hit_approach_distance_initial_mismatch" in codes:
        lines.append(
            "- 距離初期値: {\"op\":\"replace\","
            "\"collection\":\"state\",\"key\":\"<距離状態名>\","
            "\"field\":\"initial\",\"value\":0}"
            "（valueは配置距離に合わせる。"
            "hit_rules.approach.stateでは直らない。"
            "配置移動はlayout.entitiesのx/y）")
    if any(c.startswith("loop_") for c in codes):
        lines.append(
            "- loop: {\"op\":\"replace\",\"collection\":\"loop\","
            "\"field\":\"caller\",\"value\":\"<caller名>\"}"
            "＋field=update/drawも同じ形で各1件（add不可）")
    if any(c.startswith("assumption_") for c in codes):
        lines.append(
            "- 仮定: {\"op\":\"replace\","
            "\"collection\":\"assumptions\",\"key\":\"<仮定item>\","
            "\"field\":\"kind\",\"value\":\"<kind>\"}"
            "＋field=value/refsも各1件"
            "（refsは[\"collection:key\"]）")
        kinds = set()
        rows = _as_list(assumptions)
        indices = set()
        for e in scoped_errors:
            m = re.match(r"assumptions\[(\d+)\]",
                         str(e.get("path") or ""))
            if m:
                indices.add(int(m.group(1)))
        for i, a in enumerate(rows):
            if indices and i not in indices:
                continue
            if isinstance(a, dict) and a.get("kind"):
                kinds.add(str(a["kind"]).strip().lower())
            kinds.update(_assumption_kind_candidates(a))
        if kinds & {"time_limit", "timing_value"}:
            lines.append(
                "- 時間の依存追加: {\"op\":\"add\","
                "\"collection\":\"timing\",\"value\":{\"name\":"
                "\"<新timing名>\",\"seconds\":0,\"timer_state\":"
                "\"<専用role=timerの状態名>\"}}＋仮定kind/value/refs"
                "（refs=[\"timing:<新timing名>\"]、"
                "value=seconds=仮定文の数字。timer_stateは専用"
                "（流用不可）。無ければstate addも）")
        if "damage" in kinds:
            lines.append(
                "- damageの依存追加: {\"op\":\"replace\","
                "\"collection\":\"hit_rules\",\"key\":\"<判定id>\","
                "\"field\":\"damage\",\"value\":0}"
                "＋仮定kind/value/refs"
                "（refs=[\"hit_rules:<判定id>\"]、"
                "value=damage=仮定文の数字）")
        if "reset_input" in kinds:
            lines.append(
                "- リセット領域の依存変更: {\"op\":\"replace\","
                "\"collection\":\"input_map\",\"key\":\"<入力名>\","
                "\"field\":\"area\",\"value\":{\"x\":0,\"y\":0,"
                "\"w\":1,\"h\":1}}＋仮定kind/refs"
                "（refs=[\"input_map:<入力名>\","
                "\"layout.entities:<対象要素名>\"]、"
                "areaは対象要素と重ねる）")
    if not lines:
        return ""
    return ("[差分の具体例（保護。形だけ。名前・数値は"
            "名前一覧と仮定文から）]\n"
            + "\n".join(lines))


def _diff_candidate_text(design, scoped_errors,
                         suppress_assumption_kind_list=False):
    """Protected prompt block: role-fitting reference candidates
    for the scoped errors, or an explicit 'no candidate' line
    telling the planner to declare that role first (or return
    unresolved) instead of substituting a wrong-meaning name.
    Empty string when no scoped error needs a role reference."""
    codes = [e.get("code") or "" for e in scoped_errors]
    states = [st for st in _as_list(design.get("state"))
              if isinstance(st, dict) and st.get("name")]
    lines = []
    for field, roles, prefixes in _DIFF_CANDIDATE_RULES:
        if not any(c.startswith(prefixes) for c in codes):
            continue
        cands = [st["name"] for st in states
                 if _state_role(st) in roles]
        if field == "timing.timer_state":
            # A timer state already counting another timing is
            # not a candidate: reusing it is exactly the shared
            # timer_state failure.  Only unused timer states
            # (or a fresh declaration) can take a new timing.
            used = set()
            for t in _timing_entries(design):
                ts = (t.get("timer_state") or t.get("state")
                      or t.get("timer"))
                if _nonempty_str(ts):
                    used.add(ts)
            cands = [c for c in cands if c not in used]
        role_text = "/".join("role=" + r for r in roles)
        if cands:
            lines.append(
                "- %sに使える候補（%s）: %s。候補以外の名前を"
                "この欄に書かないこと"
                % (field, role_text,
                   json.dumps(cands, ensure_ascii=False)))
        else:
            lines.append(
                "- %sに使える候補（%s）: 候補なし。先にその"
                "役割の状態をstateへ追加すること（writersに"
                "書き手の関数名を書けば、関数側のwritesは"
                "機械がそろえます）。"
                "別の意味の名前で代用しないこと。追加できない"
                "場合はopsを空にしてunresolvedに理由を書いて"
                "返すこと" % (field, role_text))
    # Assumption traceability / loop: refs must be chosen from
    # elements that exist.  The name registry above already
    # lists every key, so this block only says which collections
    # fit the declared kinds (enumerating every ref spelling
    # again blew the prompt limit on task 127).
    if any(c.startswith("assumption_") for c in codes):
        # Only the assumptions actually in error: kinds declared
        # by already-fixed assumptions otherwise re-list whole
        # collections and crowd out lessons/parts blocks.
        indices = set()
        for e in scoped_errors:
            m = re.match(r"assumptions\[(\d+)\]",
                         str(e.get("path") or ""))
            if m:
                indices.add(int(m.group(1)))
        kinds = []
        for i, a in enumerate(_as_list(design.get("assumptions"))):
            if indices and i not in indices:
                continue
            if isinstance(a, dict):
                k = str(a.get("kind") or "").strip().lower()
                if k in _ASSUMPTION_REF_COLLECTIONS \
                        and k != "unchecked" \
                        and k not in kinds:
                    kinds.append(k)
        if kinds:
            maps = _assumption_ref_maps(
                design,
                {e["name"]: e for e in _as_list(
                    (design.get("layout") or {}).get("entities"))
                 if isinstance(e, dict) and e.get("name")},
                {st["name"]: st for st in states},
                {f["name"]: f for f in _as_list(
                    design.get("functions"))
                 if isinstance(f, dict) and f.get("name")})
            collections = []
            for k in kinds:
                for c in _ASSUMPTION_REF_COLLECTIONS[k]:
                    if c not in collections:
                        collections.append(c)
            parts = []
            for c in collections:
                if c == "target_device":
                    parts.append("target_device")
                else:
                    keys = sorted(maps.get(c) or {})
                    parts.append("%s: %s" % (
                        c, json.dumps(keys, ensure_ascii=False)
                        if keys else "候補なし"))
            lines.append(
                "- 仮定refsに使える候補（refsは\"collection:key\""
                "形式、keyは名前一覧の表記そのまま）: "
                + " / ".join(parts)
                + "。候補に無い要素が要る場合はその要素のaddも"
                  "同じ差分に入れること")
        elif not suppress_assumption_kind_list:
            lines.append(
                "- 仮定のkindは %s。refsは\"collection:key\""
                "（keyは名前一覧から。要素が無ければaddも同じ"
                "差分に）" % "/".join(ASSUMPTION_KINDS))
    if any(c.startswith("loop_") for c in codes):
        fns = [f for f in _as_list(design.get("functions"))
               if isinstance(f, dict) and f.get("name")]
        parts = []
        for field, want in (("loop.update", "orchestrator"),
                            ("loop.draw", "draw")):
            cands = [f["name"] for f in fns
                     if _function_kind(f) == want]
            parts.append("%s候補: %s" % (
                field,
                json.dumps(cands, ensure_ascii=False)
                if cands else "なし（先に関数契約を追加）"))
        lines.append("- " + " / ".join(parts))
    if not lines:
        return ""
    return "[参照候補（役割・対応に合うものだけ）]\n" + "\n".join(lines)


def build_design_diff_prompt(design, result=None, scope=None,
                             assumptions=None, target_device=None,
                             feedback=None, allowed=None,
                             lessons=None, lessons_ledger=None,
                             parts=None, parts_catalog=None):
    """Request text for ONE diff fix.  Form only: the planner
    decides the content, but must return only changed entries.
    feedback (previous rejection reason) rides as a protected
    block; without it, DIFF_PROMPT_FEEDBACK_RESERVE chars are
    kept free so the caller can always attach that reason."""
    d = design if isinstance(design, dict) else {}
    if result is None:
        result = validate_design(d)
    errors = result.get("errors") or []
    if scope:
        scope = [s for s in scope if s in SECTION_ORDER]
    if not scope:
        scope = sorted(set(_error_section(e) for e in errors)
                       & set(SECTION_ORDER)) or list(SECTION_ORDER)
    scoped_errors = [e for e in errors
                     if _error_section(e) in scope]
    if assumptions is None:
        assumptions = d.get("assumptions")
    if target_device is None:
        target_device = _target_device_of(d) \
            or DEFAULT_TARGET_DEVICE
    # Protected blocks (never trimmed): intro, name registry,
    # role candidates, feedback, errors, output form.
    # Trimmable detail: assumptions text and the
    # current-entries JSON.  The registry sits in the front
    # half so every identifier stays visible.
    normalized_allow = normalize_diff_allow(allowed)
    allow_text = _diff_allow_text(normalized_allow)
    registry = _diff_name_registry(d)
    registry_text = _diff_name_registry_text(registry)
    hints_text = _diff_assumption_hints_text(
        assumptions, scoped_errors)
    examples_text = _diff_example_text(
        assumptions, scoped_errors)
    candidates_text = _diff_candidate_text(
        d, scoped_errors,
        suppress_assumption_kind_list=bool(hints_text))
    # Failure-ledger lessons whose tags match the scoped
    # errors (exact code, then collection, then repeat count),
    # capped and protected.  lessons=False disables, a string
    # is used as-is, None selects automatically.  A ledger
    # problem yields no block; prompt generation continues.
    # Failure-ledger lessons and design-parts whose tags match
    # the scoped errors, capped and protected.  lessons/parts
    # =False disables, a string is used as-is, None selects
    # automatically.  A ledger/catalog problem yields no
    # block; prompt generation continues.  Candidate pairs go
    # largest first; smaller caps are tried when the protected
    # blocks would break the limit / feedback reserve.  The
    # chosen blocks themselves are never cut mid-way.
    extra_codes = re.findall(
        r"(?:DESIGN_DIFF_[A-Z_]+|[a-z]+(?:_[a-z]+)+)",
        str(feedback or ""))
    extra_work = (("diff_scope",) if normalized_allow else ())
    cap_pairs = ((4, 700, 3, 520), (4, 520, 3, 420),
                 (3, 420, 3, 340), (2, 320, 3, 340),
                 (2, 320, 2, 260), (1, 220, 2, 260),
                 (1, 220, 1, 200), (0, 0, 1, 200),
                 (1, 220, 0, 0))
    block_pairs = []
    for l_items, l_chars, p_items, p_chars in cap_pairs:
        if lessons is False or l_items == 0:
            lessons_text = ""
        elif isinstance(lessons, str):
            lessons_text = lessons
        elif _lessons is not None:
            lessons_text = _lessons.lessons_block_for_errors(
                scoped_errors, ledger=lessons_ledger,
                extra_codes=extra_codes, extra_work=extra_work,
                max_items=l_items, max_chars=l_chars)
        else:
            lessons_text = ""
        if parts is False or p_items == 0:
            parts_text = ""
        elif isinstance(parts, str):
            parts_text = parts
        elif _parts is not None:
            parts_text = _parts.parts_block_for_errors(
                scoped_errors, catalog=parts_catalog,
                extra_codes=extra_codes, extra_work=extra_work,
                max_items=p_items, max_chars=p_chars)
        else:
            parts_text = ""
        pair = (lessons_text, parts_text)
        if pair not in block_pairs:
            block_pairs.append(pair)
        if isinstance(lessons, str) or lessons is False:
            if isinstance(parts, str) or parts is False:
                break
    feedback_text = str(feedback or "").strip()
    if len(feedback_text) > DIFF_PROMPT_FEEDBACK_RESERVE - 60:
        feedback_text = feedback_text[
            :DIFF_PROMPT_FEEDBACK_RESERVE - 65] + "…（省略）"
    reserve = 0 if feedback_text else DIFF_PROMPT_FEEDBACK_RESERVE
    target_limit = DESIGN_PROMPT_LIMIT - reserve
    head_lines = [
        "あなたは企画担当です。設計書「%s」の不合格を、差分形式で"
        "直してください。コードは書かないでください。"
        % (d.get("title") or "(無題)"),
        "セクション全体の書き直しは禁止。変える項目だけopsで"
        "返すこと。",
        "",
        "[対象デバイス] %s" % target_device,
    ]
    if allow_text:
        head_lines += ["", allow_text]
    head_lines += ["", registry_text]
    if candidates_text:
        head_lines += ["", candidates_text]
    if hints_text:
        head_lines += ["", hints_text]
    if examples_text:
        head_lines += ["", examples_text]
    assumption_texts = _assumption_texts(
        {"assumptions": assumptions})
    assumption_lines = []
    if assumption_texts:
        assumption_lines.append("[仮定一覧（前提として守ること）]")
        assumption_lines += ["  - %s" % a
                             for a in assumption_texts]
    error_lines = ["[直す不合格 %d件（%s）]"
                   % (len(scoped_errors), "/".join(scope))]
    seen_codes = set()
    for e in scoped_errors:
        # With the protected example/hint blocks present, a
        # repeated code's full message is shown once and later
        # occurrences keep only their path, so the examples fit
        # inside the limit with the feedback reserve intact.
        # Every error path is still listed.
        if (hints_text or examples_text) \
                and e.get("code") in seen_codes:
            error_lines.append("- [%s]（同上）" % e.get("path"))
        else:
            error_lines.append("- [%s] %s" % (e.get("path"),
                                              e.get("message")))
        seen_codes.add(e.get("code"))
    entries_text = json.dumps(
        _diff_relevant_entries(d, scope),
        ensure_ascii=False, separators=(",", ":"))
    form_lines = [
        "[出力形式]",
        "次の形のコンパクトJSONだけを返してください。説明文・"
        "コードフェンスは付けないでください。全体で%d字以内、"
        "opsは%d件以内です。" % (DIFF_MAX_CHARS, DIFF_MAX_OPS),
        ('{"ops":[<上の具体例の形のops>]}' if examples_text else
         '{"ops":[{"op":"replace",'
         '"collection":"layout.entities","key":"enemy",'
         '"field":"y","value":0},'
         '{"op":"add","collection":"state",'
         '"value":{"name":"...","type":"number","initial":0,'
         '"role":"timer","writers":["update"],'
         '"readers":["update"]}}]}'),
        "- opはreplace/add/remove。collectionは名前一覧の見出し"
        "＋top/layout.screen/loop。keyは名前一覧の表記そのまま。",
        ("- 仮定・loopは上の具体例の形で直すこと。"
         if examples_text else
         "- 仮定はkind/value/refsで直すこと（refsは参照候補から。"
         "要素が無ければaddも同じ差分に）。loopは"
         "collection=loop、field=update/draw/callerで直すこと。"),
        "- sectionは書かないこと（collectionから機械が"
        "補います）。",
        "- 状態role必須（approachはrole=position/distance、"
        "timer_stateはrole=timer）。意味の合わない名前で"
        "埋めないこと。timer_stateは時間ごとに専用（流用不可）。",
        "- 書き手・読み手の宣言は片方だけでよいこと"
        "（状態のwriters/readersか関数のwrites/readsの"
        "どちらか。もう片方は機械がそろえます）。",
        "- 依存する変更は同じ差分にまとめること。不合格が増える"
        "差分は差し戻します。",
        "- 関係ない項目はopsに入れないこと。",
    ]
    def assemble(assumptions_block, entries_block,
                 lessons_block="", parts_block=""):
        parts = ["\n".join(head_lines)]
        if lessons_block:
            parts.append(lessons_block)
        if parts_block:
            parts.append(parts_block)
        if assumptions_block:
            parts.append("\n".join(assumptions_block))
        if feedback_text:
            parts.append(
                "[前回の差し戻し理由（同じ間違いを繰り返さない"
                "こと）]\n" + feedback_text)
        parts.append("\n".join(error_lines))
        if entries_block is not None:
            parts.append(
                "[現在の関係項目（詳細。名前は上の名前一覧の"
                "通りに使うこと）]\n" + entries_block)
        parts.append("\n".join(form_lines))
        return "\n\n".join(parts)

    def build_with_blocks(lessons_block, parts_block):
        prompt = assemble(assumption_lines, entries_text,
                          lessons_block, parts_block)
        if len(prompt) > target_limit:
            # Trim only the detail entries; the registry,
            # candidates, feedback, errors and form are
            # protected and never cut.  target_limit keeps the
            # feedback reserve free when no feedback is
            # attached yet.
            fixed = assemble(assumption_lines, "",
                             lessons_block, parts_block)
            budget = target_limit - len(fixed)
            if budget >= 40:
                prompt = assemble(
                    assumption_lines,
                    entries_text[:budget - 5] + "…（省略）",
                    lessons_block, parts_block)
            else:
                prompt = assemble(
                    assumption_lines,
                    "（詳細は省略）", lessons_block, parts_block)
        if len(prompt) > target_limit and assumption_lines:
            # Next trimmable part: assumption detail text.  Keep
            # a pointer so the planner knows assumptions exist
            # in the design, but never cut protected blocks.
            prompt = assemble(
                ["[仮定一覧の詳細は省略]"],
                "（詳細は省略）", lessons_block, parts_block)
        return prompt

    lessons_text, parts_text = block_pairs[-1]
    prompt = build_with_blocks(lessons_text, parts_text)
    for cand_lessons, cand_parts in block_pairs:
        trial = build_with_blocks(cand_lessons, cand_parts)
        if len(trial) <= target_limit:
            lessons_text, parts_text = cand_lessons, cand_parts
            prompt = trial
            break
    # Pre-send verification: fit (with feedback reserve) +
    # whole registry and candidates present.  If the protected
    # blocks alone exceed that, raise so the caller splits
    # the scope instead of sending a cut-off prompt.
    return _verify_diff_prompt(
        prompt, registry, registry_text,
        reserve=reserve, candidates_text=candidates_text,
        protected_texts=(("許可範囲", allow_text),
                         ("仮定の値・kind候補", hints_text),
                         ("差分の具体例", examples_text),
                         ("失敗台帳の教訓", lessons_text),
                         ("設計部品", parts_text)))


def _prior_names_text(prior):
    """Names/numbers already decided in earlier sections, so later
    sections stay consistent (entities, state vars, functions...)."""
    prior = prior if isinstance(prior, dict) else {}
    lines = []
    layout_sec = prior.get("layout") or {}
    if layout_sec.get("target_device") \
            or layout_sec.get("assumptions"):
        lines += _device_assumptions_lines(
            layout_sec.get("target_device"),
            layout_sec.get("assumptions"))
    layout = layout_sec.get("layout") or {}
    entities = [e for e in _as_list(layout.get("entities"))
                if isinstance(e, dict)]
    if entities:
        lines.append("配置要素: " + " / ".join(
            "%s(x=%s,y=%s,w=%s,h=%s)" % (e.get("name"), e.get("x"),
                                         e.get("y"), e.get("w"),
                                         e.get("h"))
            for e in entities))
    hit_fns = sorted({h.get("function")
                      for h in _as_list(layout_sec.get("hit_rules"))
                      if isinstance(h, dict) and h.get("function")})
    input_rows = [m for m in _as_list(layout_sec.get("input_map"))
                  if isinstance(m, dict)]
    if input_rows:
        lines.append("入力対応: " + " / ".join(
            "%s->%s(担当%s)" % (m.get("input"), m.get("action"),
                                m.get("function"))
            for m in input_rows))
    state_sec = prior.get("state") or {}
    timing = state_sec.get("timing")
    t_items = ([{"name": k, "seconds": v}
                for k, v in timing.items()]
               if isinstance(timing, dict) else _as_list(timing))
    if t_items:
        def _t_text(t):
            rng = _timing_range_of(t)
            if rng is not None:
                return "%s=%s〜%s" % (t.get("name"), rng[0], rng[1])
            return "%s=%s" % (t.get("name"), t.get("seconds"))
        lines.append("時間(秒): " + " / ".join(
            _t_text(t) for t in t_items if isinstance(t, dict)))
    state_rows = [s for s in _as_list(state_sec.get("state"))
                  if isinstance(s, dict)]
    if state_rows:
        lines.append("状態変数: " + " / ".join(
            "%s:%s role=%s 初期=%s 書く=%s 読む=%s" % (
                s.get("name"), s.get("type"),
                s.get("role") or "未宣言", s.get("initial"),
                ",".join(_as_list(s.get("writers"))),
                ",".join(_as_list(s.get("readers"))))
            for s in state_rows))
    func_names = []
    for key in sorted(prior.keys()):
        if key.startswith("functions"):
            for f in _as_list((prior.get(key) or {}).get("functions")):
                if isinstance(f, dict) and f.get("name"):
                    func_names.append(f["name"])
    referenced = sorted(set(hit_fns)
                        | {m.get("function") for m in input_rows
                           if m.get("function")}
                        | {w for s in state_rows
                           for w in _as_list(s.get("writers"))}
                        | {r for s in state_rows
                           for r in _as_list(s.get("readers"))})
    if referenced:
        lines.append("先行セクションが参照する関数名: "
                     + ", ".join(referenced))
    if func_names:
        lines.append("定義済みの関数: " + ", ".join(func_names))
    return "\n".join(lines)


_SECTION_GUIDE = {
    "layout": (
        "配置・当たり判定・入力対応を決めるセクションです。",
        ["- 当たり判定は距離か重なりか、閾値、境界ちょうどで"
         "当たるか、ガード時・回避時の扱い、判定する関数名を"
         "書くこと。metric は center_distance / vertical_gap / "
         "horizontal_gap / box_gap のいずれかで書くこと。",
         "- 当たり判定の相手同士（attackerとtarget）を初期配置で"
         "重ねないこと。重なると判定が常時成立して不合格になる。"
         "初期配置が射程外なら、近づく手段 approach{function:"
         "担当関数,state:距離を変える状態,description} を宣言"
         "すること（stateはrole=position/distanceの状態で、"
         "functionがその書き手。体力など意味の合わない状態で"
         "埋めると不合格。初期配置が射程内ならapproach宣言"
         "自体が矛盾で不合格）。",
         "- target_device（既定smartphone）と assumptions を"
         "書くこと。仮定の各件にkind/value/refsを付け、設計の"
         "どこに現れるかrefs（timing:名前、hit_rules:H1、"
         "input_map:入力名、layout.entities:要素名、state:状態名、"
         "target_device）で示すこと。kindはtime_limit/"
         "initial_in_range/damage/reset_input/input_device/"
         "state_initial/timing_value/hit_threshold/unchecked"
         "（実在と値の一致を機械照合。kind/refsなしは不合格、"
         "語彙に無い仮定だけuncheckedと明示）。当たり判定には"
         "damage（1発のダメージ量）も書くこと。smartphoneは"
         "全アクションにtap:入力＋area必須（key:行のareaだけ"
         "不可）。keyboardは全件key必須。リセットも含める。",
         "- loop:{caller:\"frame_loop\",update:束ね役,draw:描画}"
         "を書くこと（宣言も呼び出し元も無いupdate/drawは"
         "不合格）。"]),
    "state": (
        "時間・状態・状態遷移を決めるセクションです。",
        ["- 時間は秒単位に統一すること(ミリ秒で書かない)。仕様で"
         "範囲の時間は固定値にせず {name,min_seconds,max_seconds,"
         "random:true} で書くこと。各時間に、それを数える"
         "専用のタイマー状態 timer_state（このセクションで宣言"
         "するrole=timerの状態で書き手あり）を必ず付けること。"
         "別の時間を数えている状態を共有・流用しないこと。",
         "- 状態変数は型・初期値・書く関数・読む関数・roleを全部"
         "書くこと。roleは hp/position/distance/timer/flag/score/"
         "phase/other のいずれか（意味の役割。approachの状態は"
         "position/distance、timer_stateはtimerでなければ不合格）。",
         "終了状態 gameOver（type=boolean、kind=end）を必ず入れ、"
         "書く関数・読む関数を付けること。",
         "- 終了遷移(kind=terminal)とリセット遷移(kind=reset)を"
         "必ず入れること。リセット遷移には担当関数functionと、"
         "layoutのinput_mapにある入力名inputを付けること"
         "（条件文にタップと書くだけでは不合格）。",
         "- 常に存在する相手や要素は invariants に書き、"
         "空にならないことを明記すること。"]),
    "functions": (
        "関数契約を決めるセクションです。",
        ["- 全関数に戻り値を決めること。束ね役(update等)も"
         "出来事リスト等を返すこと。戻り値なしは不合格。",
         "- 全関数に kind を書くこと（orchestrator/draw/init/"
         "state_public/logic/input/hit/other）。関数契約全体で"
         "必須4役割（束ね役orchestrator・描画draw・初期化init・"
         "状態公開state_public）を各1つ以上必ず含めること。"
         "入力ハンドラだけでは不合格。",
         "- 役割は1関数1つ。1つの関数に全ルールを背負わせないこと。",
         "- 各関数に担当ルールと、given-when-then の具体例"
         "(期待する戻り値または状態変化つき)を付けること。"
         "具体例は1ルールにつき1件でよい。",
         "- 宣言していない状態名・関数名を使わないこと。"
         "具体例の前提で、常に存在する相手や要素を空にしないこと。",
         "- 入力・入口役割（init/状態公開）・遷移担当・メイン"
         "ループ宣言（layoutのloop）のどれからも calls で到達"
         "できない関数を作らないこと。判定関数などは、呼ぶ側"
         "（updateや入力ハンドラ）の calls に必ず入れること。"
         "update/draw自体はloop宣言で呼ばれる形にすること。"]),
    "rules": (
        "全ルールと担当関数の対応を決めるセクションです。",
        ["- ルール一覧の全件に、担当関数を1つずつ付けること。"
         "担当関数は定義済みの関数名だけを使うこと。"]),
}


def build_design_section_prompt(spec_text, rules, section,
                                prior_sections=None,
                                function_names=None,
                                target_device=None,
                                assumptions=None):
    """Request text for ONE design section. Compact-JSON-only
    output, sized to stay under the observed ~2,600-char response
    cutoff, and the prompt itself under the 3,900-char safe input
    line (spec text is the part trimmed if space runs out; rules,
    template and prior names are never trimmed)."""
    name = _section_name(section)
    if not name:
        raise ValueError("SECTION_UNKNOWN:%s" % section)
    group = "functions" if name.startswith("functions") else name
    guide, strict = _SECTION_GUIDE[group]
    template = design_template()
    excerpt = {k: template[k] for k in _section_keys(name)
               if k in template}
    rule_lines = []
    for r in rules or []:
        if isinstance(r, dict):
            rule_lines.append("- %s: %s" % (
                r.get("id"),
                r.get("description") or r.get("text") or ""))
        else:
            rule_lines.append("- %s" % r)
    prior_text = _prior_names_text(prior_sections)
    chunk_note = ""
    if name.startswith("functions_"):
        chunk_note = "これは関数契約の分割 %s です。" % name
        if function_names:
            chunk_note += ("この回は次の関数だけを書くこと: %s。"
                           % ", ".join(function_names))
        else:
            chunk_note += ("関数は3個までを目安に書き、残りは"
                           "次の分割で書きます。")
    rule_ids = [str(r.get("id")) for r in (rules or [])
                if isinstance(r, dict) and r.get("id")]
    rules_note = ""
    if group == "rules" and rule_ids:
        rules_note = (
            "\n[重要] ルールは全部で%d件（%s）です。rules配列には"
            "この%d件を1件も欠かさず全部入れること。要素数が%d件"
            "でない応答は不合格です。説明文は短くしてよいので、"
            "件数を優先すること。"
            % (len(rule_ids), ", ".join(rule_ids),
               len(rule_ids), len(rule_ids)))
    device_lines = []
    if target_device is not None or assumptions:
        device_lines = [""] + _device_assumptions_lines(
            target_device, assumptions)
    head = "\n".join([
        "あなたは企画担当です。以下の仕様とルール一覧から、ゲームの"
        "設計書のうち「%s」セクションだけを書いてください。"
        "コードは書かないでください。%s" % (name, guide),
        chunk_note,
    ] + device_lines + [
        "",
        "[ルール一覧(全件に担当関数と具体例を付けること)]",
        "\n".join(rule_lines) or "(ルールなし)",
    ]) + rules_note
    tail_parts = []
    if prior_text:
        tail_parts += ["", "[先行セクションで決まった名前・数字"
                       "(これに合わせること。新しい名前を発明しない)]",
                       prior_text]
    tail_parts += [
        "",
        "[出力形式]",
        "次のキーだけを持つ、インデントなしのコンパクトJSONだけを"
        "返してください。説明文・コードフェンスは付けないでください。"
        "出力は全体で%d字以内に収めること(説明文は短く)。"
        % SECTION_OUTPUT_BUDGET,
        json.dumps(excerpt, ensure_ascii=False,
                   separators=(",", ":")),
        "",
        "[厳守事項]",
    ] + strict
    tail = "\n".join(tail_parts)
    spec = spec_text or "(仕様なし)"
    budget = DESIGN_PROMPT_LIMIT - len(head) - len(tail) \
        - len("\n\n[仕様]\n")
    if len(spec) > budget:
        spec = spec[:max(0, budget - 20)] \
            + "\n…（仕様は長さ制限のため省略）"
    return head + "\n\n[仕様]\n" + spec + tail


# ------------------------------------------------------------------
# Approved-design context for generation prompts (2026-12-11).
# The gate alone only checked approval; the design content never
# reached the generator. These builders render the approved design
# into compact prompt text, prioritized so the contract itself is
# never the part trimmed away. Callers cap the surrounding prompt
# and shrink other parts first.
# ------------------------------------------------------------------

def approved_design(task_id):
    """(design, hash) only when present + valid + approved with a
    matching hash; otherwise (None, None). Exempt / no-design tasks
    therefore keep their legacy prompts unchanged."""
    try:
        design = load_design(task_id)
    except Exception:
        return None, None
    if design is None:
        return None, None
    approval = load_approval(task_id)
    if not approval:
        return None, None
    h = design_hash(design)
    if approval.get("design_hash") != h:
        return None, None
    if not validate_design(
            design,
            spec_numbers=load_spec_numbers(task_id))["ok"]:
        return None, None
    return design, h


def _compact(obj):
    return json.dumps(obj, ensure_ascii=False,
                      separators=(",", ":"))


def _fn_contract_line(f):
    args = ",".join(
        (a.get("name") or "") if isinstance(a, dict) else str(a)
        for a in _as_list(f.get("args")))
    ret = f.get("returns")
    ret_type = ret.get("type") if isinstance(ret, dict) else ret
    ret_desc = ret.get("description") if isinstance(ret, dict) else ""
    return "%s(%s)->%s%s 読む=%s 書く=%s 呼ぶ=%s ルール=%s" % (
        f.get("name"), args, ret_type,
        ("(%s)" % ret_desc) if ret_desc else "",
        ",".join(_as_list(f.get("reads"))) or "-",
        ",".join(_as_list(f.get("writes"))) or "-",
        ",".join(_as_list(f.get("calls"))) or "-",
        ",".join(_as_list(f.get("rules"))) or "-")


def _tables_text(design, func_name=None):
    """Layout / hit / input / timing / transition numbers. With
    func_name, hit and input rows are narrowed to that function."""
    lines = []
    layout = design.get("layout") or {}
    entities = [e for e in _as_list(layout.get("entities"))
                if isinstance(e, dict)]
    if entities:
        lines.append("配置: " + " / ".join(
            "%s(x=%s,y=%s,w=%s,h=%s)" % (e.get("name"), e.get("x"),
                                         e.get("y"), e.get("w"),
                                         e.get("h"))
            for e in entities))
    hits = [h for h in _as_list(design.get("hit_rules"))
            if isinstance(h, dict)
            and (func_name is None or h.get("function") == func_name)]
    if hits:
        lines.append("当たり判定: " + " / ".join(
            "%s:%s->%s %s %s 閾値=%s 境界=%s ガード時=%s 回避時=%s "
            "判定=%s" % (h.get("id"), h.get("attacker"),
                         h.get("target"), h.get("kind"),
                         h.get("metric") or "", h.get("threshold"),
                         h.get("boundary"), h.get("guard_effect"),
                         h.get("dodge_effect"), h.get("function"))
            for h in hits))
    inputs = [m for m in _as_list(design.get("input_map"))
              if isinstance(m, dict)
              and (func_name is None or m.get("function") == func_name)]
    if inputs:
        lines.append("入力: " + " / ".join(
            "%s(%s)->%s 担当=%s" % (
                m.get("input"),
                ("area=%s" % _compact(m.get("area")))
                if m.get("area") else ("key=%s" % m.get("key")),
                m.get("action"), m.get("function"))
            for m in inputs))
    timing = design.get("timing")
    t_items = ([{"name": k, "seconds": v}
                for k, v in timing.items()]
               if isinstance(timing, dict) else _as_list(timing))
    if t_items:
        lines.append("時間(秒): " + " / ".join(
            "%s=%s" % (t.get("name"), t.get("seconds"))
            for t in t_items if isinstance(t, dict)))
    transitions = [t for t in _as_list(design.get("transitions"))
                   if isinstance(t, dict)]
    if transitions:
        lines.append("状態遷移: " + " / ".join(
            "%s->%s(%s)" % (t.get("from"), t.get("to"),
                            t.get("condition"))
            for t in transitions))
    return lines


def design_context_for_function(design, func_name, budget=1400,
                                with_examples=True):
    """Contract + related numbers for one function. The contract
    line and examples come first; tables follow. Trimming, if the
    budget is exceeded, drops table lines from the end and marks
    it -- the contract itself is never cut."""
    if not design:
        return ""
    fn = None
    for f in _as_list(design.get("functions")):
        if isinstance(f, dict) and f.get("name") == func_name:
            fn = f
            break
    lines = ["【承認済み設計書の契約（厳守。設計書に無い名前・数字を"
             "発明しないこと）】"]
    if fn is None:
        lines.append("関数 %s は設計書に無い。設計書の関数名だけを"
                     "使うこと: %s" % (
                         func_name,
                         ", ".join(f.get("name") for f in
                                   _as_list(design.get("functions"))
                                   if isinstance(f, dict))))
    else:
        lines.append("対象関数の契約: " + _fn_contract_line(fn))
        if fn.get("role"):
            lines.append("役割: %s" % fn["role"])
        if with_examples:
            for ex in _as_list(fn.get("examples"))[:2]:
                lines.append("具体例: " + _compact(ex))
        wanted = set(_as_list(fn.get("reads"))
                     + _as_list(fn.get("writes")))
        state_rows = [s for s in _as_list(design.get("state"))
                      if isinstance(s, dict)
                      and s.get("name") in wanted]
        if state_rows:
            lines.append("関係する状態: " + " / ".join(
                "%s:%s 初期=%s" % (s.get("name"), s.get("type"),
                                   s.get("initial"))
                for s in state_rows))
    lines.extend(_tables_text(design, func_name=func_name))
    text = "\n".join(lines)
    if len(text) > budget:
        kept = [lines[0]]
        used = len(lines[0])
        for ln in lines[1:]:
            if used + 1 + len(ln) > budget - 30:
                kept.append("…（設計書の残りの表は長さ制限のため省略。"
                            "契約は上記の通り厳守）")
                break
            kept.append(ln)
            used += 1 + len(ln)
        text = "\n".join(kept)
    return text


def design_context_overview(design, budget=2200):
    """Whole-design summary for manifest / whole-game generation:
    every table plus one contract line per function."""
    if not design:
        return ""
    lines = ["【承認済み設計書（厳守。関数名・状態名・数字は設計書"
             "通りとし、設計書に無い名前・数字を発明しないこと）】",
             "題名: %s" % (design.get("title") or "")]
    lines.extend(_tables_text(design))
    state_rows = [s for s in _as_list(design.get("state"))
                  if isinstance(s, dict)]
    if state_rows:
        lines.append("状態: " + " / ".join(
            "%s:%s 初期=%s 書く=%s" % (
                s.get("name"), s.get("type"), s.get("initial"),
                ",".join(_as_list(s.get("writers"))))
            for s in state_rows))
    lines.append("関数契約:")
    for f in _as_list(design.get("functions")):
        if isinstance(f, dict):
            lines.append("- " + _fn_contract_line(f))
    rules = [r for r in _as_list(design.get("rules"))
             if isinstance(r, dict)]
    if rules:
        lines.append("ルール: " + " / ".join(
            "%s:%s(担当%s)" % (r.get("id"), r.get("description"),
                               r.get("function"))
            for r in rules))
    text = "\n".join(lines)
    if len(text) > budget:
        kept = []
        used = 0
        for ln in lines:
            if ln.startswith("ルール:") and used + len(ln) > budget:
                kept.append("…（ルール一覧は長さ制限のため省略）")
                continue
            if used + 1 + len(ln) > budget \
                    and not ln.startswith("- "):
                kept.append("…（設計書の一部は長さ制限のため省略。"
                            "関数契約は以下を厳守）")
                used = budget
                continue
            kept.append(ln)
            used += 1 + len(ln)
        text = "\n".join(kept)
    return text
