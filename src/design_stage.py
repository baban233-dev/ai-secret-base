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


def _artifact_dir(task_id):
    return os.path.join(BASE_DIR, "artifacts", "task-%d" % task_id)


DESIGN_SCHEMA = {
    "schema_version": 1,
    "sections": {
        "layout": "配置: screen{w,h}, entities[{name,x,y,w,h}]",
        "hit_rules": "当たり判定: kind, metric, threshold, boundary, "
                     "guard_effect, dodge_effect, function",
        "input_map": "入力対応: input, action, function, area/key",
        "timing": "時間: [{name, seconds}] 秒単位に統一。"
                  "範囲は {name,min_seconds,max_seconds,random}",
        "state": "状態: [{name,type,initial,writers,readers,kind}]"
                 " 終了状態は kind=end",
        "transitions": "遷移: [{id,from,to,condition,kind}]",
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
             "function": "<判定する関数名>"},
        ],
        "input_map": [
            {"input": "tap:<ボタン名>", "action": "<アクション>",
             "function": "<処理する関数名>",
             "area": {"x": 0, "y": 0, "w": 0, "h": 0}},
            {"input": "key:<キー>", "action": "<アクション>",
             "function": "<処理する関数名>", "key": "KeyA"},
        ],
        "timing": [{"name": "<名前>", "seconds": 0.0},
                   {"name": "<範囲の名前>", "min_seconds": 0.0,
                    "max_seconds": 0.0, "random": True}],
        "state": [
            {"name": "<変数名>", "type": "number", "initial": 0,
             "kind": "normal",
             "writers": ["<書く関数>"], "readers": ["<読む関数>"]},
            {"name": "gameOver", "type": "boolean",
             "initial": False, "kind": "end",
             "writers": ["<終了を書く関数>"],
             "readers": ["<読む関数>"]},
        ],
        "transitions": [
            {"id": "T1", "from": "playing", "to": "gameOver",
             "condition": "<終了条件>", "kind": "terminal"},
            {"id": "T2", "from": "gameOver", "to": "playing",
             "condition": "<タップ等の操作でリセット>",
             "kind": "reset"},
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


def _error_section(e):
    """Which intake section an error belongs to, so the rejection
    message can say exactly which section to rewrite."""
    path = str((e or {}).get("path") or "")
    code = str((e or {}).get("code") or "")
    if path.startswith(("layout", "hit_rules", "input_map")) \
            or code.startswith(("hit_", "entity_", "layout_",
                                "input_", "spec_hit",
                                "spec_entity", "spec_screen")):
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
                    elif overlap <= 0 and (
                            value <= thr
                            if h.get("boundary") == "inclusive"
                            else value < thr):
                        iss.warn(
                            "hit_initial_in_range", p,
                            "当たり判定 %s は初期配置（%s=%g）で"
                            "既に射程 %g 内です。意図通りか承認時に"
                            "確認すること"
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
            _is_number(area.get(k)) for k in ("x", "y", "w", "h"))
        if not has_area and not _nonempty_str(m.get("key")):
            iss.error("input_no_area_or_key", p,
                      "入力 %s にタップ領域 area もキー key も"
                      "決まっていません" % label)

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


def build_approval_summary(design):
    d = design if isinstance(design, dict) else {}
    out = ["設計書の承認要約: %s" % (d.get("title") or "(無題)"), ""]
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
            out.append("  - %s: %s -> %s / %s %s 閾値=%s 境界=%s / "
                       "ガード時=%s / 回避時=%s / 判定=%s" % (
                           h.get("id"), h.get("attacker"),
                           h.get("target"), h.get("kind"),
                           h.get("metric") or "", h.get("threshold"),
                           h.get("boundary"), h.get("guard_effect"),
                           h.get("dodge_effect"), h.get("function")))
    out.append("[入力]")
    for m in _as_list(d.get("input_map")):
        if isinstance(m, dict):
            where = ("area=%s" % m.get("area")) if m.get("area") \
                else ("key=%s" % m.get("key"))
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
            if rng is not None:
                out.append("  - %s: %s〜%s秒%s" % (
                    t.get("name"), rng[0], rng[1],
                    "（ランダム）" if t.get("random") else ""))
            else:
                out.append("  - %s: %s秒" % (t.get("name"),
                                             t.get("seconds")))
    out.append("[状態遷移]")
    for t in _as_list(d.get("transitions")):
        if isinstance(t, dict):
            out.append("  - %s -> %s (条件: %s)" % (
                t.get("from"), t.get("to"), t.get("condition")))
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


def build_design_prompt(spec_text, rules):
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
        "- 入力はタップ領域とキーの対応を全部書くこと。",
        "- 時間は秒単位に統一すること(ミリ秒で書かない)。",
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
        "リセットはタップ等の操作として定義すること。",
        "- 当たり判定の相手同士を初期配置で重ねないこと。metric は"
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
    "layout": ("title", "layout", "hit_rules", "input_map"),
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
        if key == "layout":
            if not isinstance(v, dict):
                raise ValueError("SECTION_BAD_SHAPE:%s:%s must be "
                                 "an object" % (section, key))
        elif key == "title":
            if not isinstance(v, str):
                raise ValueError("SECTION_BAD_SHAPE:%s:title must "
                                 "be a string" % section)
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


def _prior_names_text(prior):
    """Names/numbers already decided in earlier sections, so later
    sections stay consistent (entities, state vars, functions...)."""
    prior = prior if isinstance(prior, dict) else {}
    lines = []
    layout_sec = prior.get("layout") or {}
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
            "%s:%s 初期=%s 書く=%s 読む=%s" % (
                s.get("name"), s.get("type"), s.get("initial"),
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
         "重ねないこと。重なると判定が常時成立して不合格になる。",
         "- 入力はタップ領域(area)とキー(key)の対応を全部書き、"
         "処理する関数名を付けること。"]),
    "state": (
        "時間・状態・状態遷移を決めるセクションです。",
        ["- 時間は秒単位に統一すること(ミリ秒で書かない)。仕様で"
         "範囲の時間は固定値にせず {name,min_seconds,max_seconds,"
         "random:true} で書くこと。",
         "- 状態変数は型・初期値・書く関数・読む関数を全部書くこと。"
         "終了状態 gameOver（type=boolean、kind=end）を必ず入れ、"
         "書く関数・読む関数を付けること。",
         "- 終了遷移(kind=terminal)とリセット遷移(kind=reset)を"
         "必ず入れること。リセット条件は状態の条件式ではなく"
         "タップ／キー等の操作として書くこと。",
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
         "具体例の前提で、常に存在する相手や要素を空にしないこと。"]),
    "rules": (
        "全ルールと担当関数の対応を決めるセクションです。",
        ["- ルール一覧の全件に、担当関数を1つずつ付けること。"
         "担当関数は定義済みの関数名だけを使うこと。"]),
}


def build_design_section_prompt(spec_text, rules, section,
                                prior_sections=None,
                                function_names=None):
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
    head = "\n".join([
        "あなたは企画担当です。以下の仕様とルール一覧から、ゲームの"
        "設計書のうち「%s」セクションだけを書いてください。"
        "コードは書かないでください。%s" % (name, guide),
        chunk_note,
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
