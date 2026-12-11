"""Function-level unit-test stage for secret-base games (2026-12-10).

Implements the design in docs/function-unit-test-design.md:
  - section 2: the manifest is upgraded to a frozen name table
    (interface.json): functions (name/args/returns/role/difficulty/
    rule mapping), shared state, constants, __gameState return keys.
  - section 3: per-function contracts (premise -> call -> expected),
    built deterministically before generation and frozen as
    contracts.json. Logic functions get state contracts; drawing
    functions only "no exception + at least one draw call".
  - section 4: a function that fails its unit tests is regenerated
    alone (the caller in app.py drives that loop).
  - section 9: engine ranking by difficulty. High-difficulty work is
    assigned to gemini (fallback groq), mid to groq and above, low
    may use workers-ai. openrouter stays last-resort (handled by the
    caller's demote mechanism).

Everything here is local and deterministic: no AI calls. Unit tests
run in node (unit_test.js) with the other interface functions stubbed
and a recording fake ctx.
"""
import hashlib
import json
import os
import re
import subprocess
import tempfile

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
NODE_BIN = os.path.expanduser("~/apps/node/bin/node")
UNIT_JS = os.path.join(BASE_DIR, "unit_test.js")

# --- section 9: engine ranking -------------------------------------
# Measured record for game generation: gemini S, groq A, workers-ai B,
# openrouter last resort only. Candidates per difficulty are tried in
# this order; availability filtering is the caller's job.
DIFFICULTY_ENGINES = {
    "high": ["gemini", "groq"],
    "mid": ["groq", "gemini", "workers-ai"],
    "low": ["workers-ai", "groq", "gemini"],
}
# For high-difficulty functions whose assigned engines are absent, a
# lower engine may try at most twice before the function is parked
# (design section 9). The attempt cap is enforced by the caller.
LOWER_TRIAL_ENGINES = ["workers-ai"]

STANDARD_GAMESTATE_KEYS = ["player", "enemies", "score", "gameOver"]

_HIGH_NAME = {"update", "checkcollisions", "__gamestate"}
_HIGH_WORDS = ("ダメージ", "被弾", "勝敗", "勝利", "敗北", "当たり判定",
               "攻撃判定", "体力を減ら", "体力が減")
_MID_WORDS = ("状態", "遷移", "移動", "出現", "生成", "攻撃", "防御",
              "回避", "判定", "計算", "更新")
_LOW_NAME_PREFIX = ("draw",)
_LOW_WORDS = ("描画", "表示", "テキスト", "初期化", "メッセージ", "演出")


def _artifact_dir(task_id):
    return os.path.join(BASE_DIR, "artifacts", "task-%d" % task_id)


# ------------------------------------------------------------------
# declarations parsing
# ------------------------------------------------------------------
def _parse_literal(raw):
    """Parse a simple JS literal into a Python value.
    Returns (value, ok). Only numbers / booleans / strings / [] / {}
    count as literals; anything else is kept as raw text only."""
    if raw is None:
        return None, False
    s = raw.strip()
    if re.fullmatch(r"-?\d+(?:\.\d+)?", s):
        return (float(s) if "." in s else int(s)), True
    if s in ("true", "false"):
        return s == "true", True
    if s in ("null", "undefined"):
        return None, True
    if len(s) >= 2 and s[0] == s[-1] and s[0] in ("'", '"'):
        return s[1:-1], True
    if s == "[]":
        return [], True
    if s == "{}":
        return {}, True
    return None, False


def _type_of(value, ok):
    if not ok:
        return "unknown"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return "null"


_DECL_RE = re.compile(
    r"^\s*(let|const|var)\s+([A-Za-z_$][\w$]*)\s*(?:=\s*(.+?))?;?\s*$")


def parse_decls(decls_text):
    """Split manifest declarations into (state_vars, constants).
    Each entry: {name, kind, initial (value or None), initial_raw,
    literal (bool), type}."""
    state, consts = [], []
    for ln in (decls_text or "").split("\n"):
        m = _DECL_RE.match(ln.strip().strip("`"))
        if not m:
            continue
        kind, name, raw = m.group(1), m.group(2), m.group(3)
        value, ok = _parse_literal(raw)
        entry = {"name": name, "kind": kind, "initial": value if ok else None,
                 "initial_raw": (raw.strip() if raw else None),
                 "literal": ok, "type": _type_of(value, ok)}
        if kind == "const":
            consts.append(entry)
        else:
            state.append(entry)
    return state, consts


def decls_text(interface):
    """Rebuild declaration source lines from an interface table."""
    lines = []
    for e in (interface.get("state") or []) + (interface.get("constants") or []):
        if e.get("initial_raw") is not None:
            lines.append("%s %s = %s;" % (e["kind"], e["name"], e["initial_raw"]))
        else:
            lines.append("%s %s;" % (e["kind"], e["name"]))
    return "\n".join(lines)


# ------------------------------------------------------------------
# difficulty / rule mapping (deterministic, design sections 2 and 9)
# ------------------------------------------------------------------
def assign_difficulty(name, role):
    n = (name or "").lower()
    role = role or ""
    if name == "__gameState" or n in _HIGH_NAME:
        return "high"
    if any(w in role for w in _HIGH_WORDS):
        return "high"
    if n.startswith(_LOW_NAME_PREFIX) or name in ("init", "resetGame", "reset"):
        return "low"
    if any(w in role for w in _LOW_WORDS):
        return "low"
    if any(w in role for w in _MID_WORDS):
        return "mid"
    return "mid"


def _map_rules(name, role, probes):
    """Rule IDs (spec R-ids) a function answers for. Primary source is
    the frozen probes (each probe names the function it exercises);
    name/role keywords add the obvious extras."""
    rules = []
    for p in probes or []:
        if p.get("function") == name and p.get("rule_id"):
            if p["rule_id"] not in rules:
                rules.append(p["rule_id"])
    return rules


def _gamestate_keys(ledger):
    keys = list(STANDARD_GAMESTATE_KEYS)
    if ledger:
        for v in (ledger.get("hp_fields") or {}).values():
            if isinstance(v, str) and v not in keys:
                keys.append(v)
        for v in ledger.get("state_fields") or []:
            if isinstance(v, str) and v not in keys:
                keys.append(v)
    return keys


# ------------------------------------------------------------------
# interface table (section 2)
# ------------------------------------------------------------------
def build_interface(task_id, decls, funcs, ledger=None, probes=None,
                    derived=False):
    """Build the name table from a manifest.
    decls: declaration source text. funcs: [(name, args_str, role)]."""
    state, consts = parse_decls(decls)
    fns = []
    for name, args_str, role in funcs:
        args = [a.strip() for a in (args_str or "").split(",") if a.strip()]
        fns.append({
            "name": name,
            "args": args,
            "args_raw": args_str or "",
            "returns": "object" if name == "__gameState" else None,
            "role": role or "",
            "difficulty": assign_difficulty(name, role),
            "rules": _map_rules(name, role, probes),
        })
    return {
        "task_id": task_id,
        "version": 1,
        "derived_from_code": bool(derived),
        "functions": fns,
        "state": state,
        "constants": consts,
        "gamestate_keys": _gamestate_keys(ledger),
    }


def build_interface_from_code(task_id, js, ledger=None, probes=None):
    """Reverse-build the table from existing game JS (design section
    7: the task-115 pilot derives its table from the surviving code).
    Access (readers/writers) is computed here because the code exists;
    for generated games it is recorded after generation instead (the
    frozen table is written before any body exists)."""
    import static_check as sc
    clean = sc._strip_noise(sc.extract_js(js))
    spans = sc.extract_function_spans(clean)
    gs_spans, gs_keys = sc._game_state_spans(clean)
    # top-level declarations: declaration lines outside function spans
    decl_lines = []
    pos = 0
    segments = []
    last = 0
    for a, b in sorted(spans.values()):
        segments.append(clean[last:a])
        last = b
    segments.append(clean[last:])
    top = "\n".join(segments)
    for ln in top.split("\n"):
        if _DECL_RE.match(ln.strip()):
            decl_lines.append(ln.strip())
    state, consts = parse_decls("\n".join(decl_lines))
    funcs = []
    for name, (a, b) in sorted(spans.items(), key=lambda kv: kv[1][0]):
        seg = clean[a:b]
        am = re.match(r"function\s+[A-Za-z_$][\w$]*\s*\(([^)]*)\)", seg)
        funcs.append((name, am.group(1) if am else "", ""))
    if gs_spans and "__gameState" not in [f[0] for f in funcs]:
        funcs.append(("__gameState", "", "状態公開"))
    iface = build_interface(task_id, "\n".join(decl_lines), funcs,
                            ledger=ledger, probes=probes, derived=True)
    if gs_keys:
        merged = list(iface["gamestate_keys"])
        for k in sorted(gs_keys):
            if k not in merged:
                merged.append(k)
        iface["gamestate_keys"] = merged
    # access supplement (who reads/writes each state var)
    bodies = {n: clean[a:b] for n, (a, b) in spans.items()}
    for entry in iface["state"]:
        nm = entry["name"]
        readers, writers = [], []
        pat = re.compile(r"(?<![\w$.])" + re.escape(nm) + r"(?![\w$])")
        for fn, body in bodies.items():
            for m in pat.finditer(body):
                tail = body[m.end():m.end() + 24].lstrip()
                head = body[max(0, m.start() - 24):m.start()].rstrip()
                is_write = (tail.startswith(("++", "--", "+=", "-=", "*=", "/="))
                            or head.endswith(("++", "--"))
                            or (tail.startswith("=") and not tail.startswith(("==", "=>"))))
                (writers if is_write else readers).append(fn)
                break
        entry["readers"] = sorted(set(readers))
        entry["writers"] = sorted(set(writers))
    return iface


def _canon(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True)


def save_interface(task_id, interface):
    """Write interface.json frozen by sha256. If a different table is
    already frozen for the task, refuse to overwrite (returns False)."""
    d = _artifact_dir(task_id)
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, "interface.json")
    hp = os.path.join(d, "interface.sha256")
    digest = hashlib.sha256(_canon(interface).encode("utf-8")).hexdigest()
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            old = json.load(f)
        if hashlib.sha256(_canon(old).encode("utf-8")).hexdigest() != digest:
            return False
        return True
    with open(p, "w", encoding="utf-8") as f:
        json.dump(interface, f, ensure_ascii=False, indent=2)
    with open(hp, "w", encoding="utf-8") as f:
        f.write(digest)
    return True


def load_interface(task_id):
    p = os.path.join(_artifact_dir(task_id), "interface.json")
    if not os.path.exists(p):
        return None
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def interface_frozen_ok(task_id):
    p = os.path.join(_artifact_dir(task_id), "interface.json")
    hp = os.path.join(_artifact_dir(task_id), "interface.sha256")
    if not os.path.exists(p) or not os.path.exists(hp):
        return False
    with open(p, encoding="utf-8") as f:
        data = json.load(f)
    with open(hp, encoding="utf-8") as f:
        want = f.read().strip()
    return hashlib.sha256(_canon(data).encode("utf-8")).hexdigest() == want


def save_contracts(task_id, contracts):
    d = _artifact_dir(task_id)
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, "contracts.json")
    hp = os.path.join(d, "contracts.sha256")
    digest = hashlib.sha256(_canon(contracts).encode("utf-8")).hexdigest()
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            old = json.load(f)
        if hashlib.sha256(_canon(old).encode("utf-8")).hexdigest() != digest:
            return False
        return True
    with open(p, "w", encoding="utf-8") as f:
        json.dump(contracts, f, ensure_ascii=False, indent=2)
    with open(hp, "w", encoding="utf-8") as f:
        f.write(digest)
    return True


def load_contracts(task_id):
    p = os.path.join(_artifact_dir(task_id), "contracts.json")
    if not os.path.exists(p):
        return None
    with open(p, encoding="utf-8") as f:
        return json.load(f)


# ------------------------------------------------------------------
# contracts (section 3)
# ------------------------------------------------------------------
def _state_map(interface):
    out = {}
    for e in (interface.get("state") or []) + (interface.get("constants") or []):
        out[e["name"]] = e
    return out


def build_contracts(interface, probes=None):
    """Deterministic contracts, frozen before generation.
    Templates: init/reset state restoration, __gameState exposure,
    update sanity, draw smoke, plus probe-derived contracts for the
    state_transition / win_lose / initial rules (the probe's setup,
    input and expectations translated to a single-function call)."""
    smap = _state_map(interface)
    fns = {f["name"]: f for f in interface.get("functions") or []}
    contracts = []
    seq = [0]

    def add(fn_name, kind, setup, args, frames, expect, rules=None,
            gamestate=False, input_=None, source="template"):
        seq[0] += 1
        contracts.append({
            "id": "C%03d" % seq[0], "function": fn_name, "kind": kind,
            "setup": setup, "args": args, "frames": frames,
            "input": input_ or {}, "gamestate": gamestate,
            "expect": expect, "rules": rules or [], "source": source})

    writable = {n: e for n, e in smap.items() if e["kind"] != "const"}

    # init / reset: perturbed state must return to the declared initials
    for name, f in fns.items():
        if name == "init" or name.startswith("reset") or "初期化" in (f.get("role") or ""):
            setup, expect_state = {}, {}
            for n, e in writable.items():
                if not e["literal"]:
                    continue
                v = e["initial"]
                if isinstance(v, bool):
                    setup[n], expect_state[n] = (not v), v
                elif isinstance(v, (int, float)):
                    setup[n], expect_state[n] = v + 997, v
                elif isinstance(v, str):
                    setup[n], expect_state[n] = "__perturbed__", v
            if expect_state:
                add(name, "logic", setup, [], 1,
                    {"no_throw": True, "state": expect_state})

    # __gameState: every declared key is returned; same-named state
    # vars must come back with the values that were set.
    if "__gameState" in fns:
        setup, retvals = {}, {}
        for k in interface.get("gamestate_keys") or []:
            e = writable.get(k)
            if e is None or not e["literal"]:
                continue
            v = e["initial"]
            if isinstance(v, bool):
                setup[k], retvals[k] = v, v
            elif isinstance(v, (int, float)):
                setup[k], retvals[k] = v + 7, v + 7
            elif isinstance(v, str):
                setup[k], retvals[k] = v + "_x", v + "_x"
        add("__gameState", "logic", setup, [], 1,
            {"no_throw": True, "return_keys": list(interface.get("gamestate_keys") or []),
             "return_values": retvals},
            gamestate=True)

    # update: a few frames from the initial state must not throw and
    # must not end the game out of nowhere.
    if "update" in fns:
        f = fns["update"]
        args = [16] if len(f.get("args") or []) >= 1 else []
        expect = {"no_throw": True}
        go = writable.get("gameOver")
        if go is not None and go["literal"] and go["initial"] is False:
            expect["state"] = {"gameOver": False}
        add("update", "logic", {}, args, 3, expect)

    # draw functions: no exception + at least one draw call (section 3)
    for name, f in fns.items():
        if (name.startswith("draw") or "描画" in (f.get("role") or "")) \
                and not (f.get("args") or []):
            add(name, "draw", {}, [], 1,
                {"no_throw": True, "draw_calls_gte": 1})

    # probe-derived contracts (state rules only; display-only
    # expectations such as text_changed are left to the full probes)
    hp = {}
    # hp field names are gamestate keys beyond the standard set that
    # also exist as state vars; the probe expectations name them via
    # player_hp_*/enemy_hp_* flags, resolved through the ledger order
    # recorded in gamestate_keys (player first, then enemy, matching
    # build_requirements' hp_fields insertion order).
    extra_keys = [k for k in (interface.get("gamestate_keys") or [])
                  if k not in STANDARD_GAMESTATE_KEYS and k in writable]
    for p in probes or []:
        kind = p.get("kind")
        if kind not in ("initial_state", "state_transition", "win_lose"):
            continue
        fname = p.get("function")
        if fname not in fns:
            continue
        setup = {k: v for k, v in (p.get("setup") or {}).items()
                 if k in writable}
        exp = p.get("expect") or {}
        expect = {"no_throw": True}
        state, state_lt = {}, {}
        for k in ("score", "gameOver"):
            if k in exp and k in writable:
                state[k] = exp[k]
        if exp.get("player_hp_lt_before") and len(extra_keys) >= 1 \
                and extra_keys[0] in setup:
            state_lt[extra_keys[0]] = setup[extra_keys[0]]
        if exp.get("enemy_hp_lt_before") and len(extra_keys) >= 2 \
                and extra_keys[1] in setup:
            state_lt[extra_keys[1]] = setup[extra_keys[1]]
        if exp.get("player_hp_eq_before") and len(extra_keys) >= 1 \
                and extra_keys[0] in setup:
            state[extra_keys[0]] = setup[extra_keys[0]]
        if exp.get("state_changed"):
            expect["state_changed"] = True
        if state:
            expect["state"] = state
        if state_lt:
            expect["state_lt"] = state_lt
        if len(expect) <= 1 and not expect.get("state_changed"):
            continue
        # translate probe actions into unit-level input globals
        input_ = {"keys": {}, "pointer": {}}
        for a in p.get("actions") or []:
            if a.get("type") == "keydown":
                input_["keys"][a.get("code")] = True
            elif a.get("type") == "pointerdown":
                input_["pointer"] = {"x": a.get("x"), "y": a.get("y"),
                                     "down": True}
        f = fns[fname]
        args = [16] if len(f.get("args") or []) >= 1 else []
        add(fname, "logic", setup, args, int(p.get("frames") or 1), expect,
            rules=[p["rule_id"]] if p.get("rule_id") else [],
            input_=input_, source="probe:%s" % p.get("rule_id"))
    return contracts


# ------------------------------------------------------------------
# unit test execution (local, node)
# ------------------------------------------------------------------
def _evaluate(test, result, interface):
    """Judge one UNIT_RESULT against the contract's expectations.
    Returns (ok, [failure strings])."""
    exp = test.get("expect") or {}
    fails = []
    if result.get("error"):
        fails.append("例外: %s" % result["error"])
        return False, fails
    state = result.get("state") or {}
    for k, v in (exp.get("state") or {}).items():
        if state.get(k) != v:
            fails.append("状態 %s: 期待 %r / 実際 %r" % (k, v, state.get(k)))
    for k, v in (exp.get("state_lt") or {}).items():
        a = state.get(k)
        if not isinstance(a, (int, float)) or not a < v:
            fails.append("状態 %s: 期待 <%r / 実際 %r" % (k, v, a))
    if exp.get("state_changed"):
        smap = _state_map(interface)
        changed = False
        for k, a in state.items():
            base = (test.get("setup") or {}).get(
                k, (smap.get(k) or {}).get("initial"))
            if a != base:
                changed = True
                break
        if not changed:
            fails.append("状態が変化していない（state_changed 期待）")
    if exp.get("draw_calls_gte"):
        if (result.get("draw_calls") or 0) < exp["draw_calls_gte"]:
            fails.append("描画呼び出し: 期待 %d 回以上 / 実際 %d 回"
                         % (exp["draw_calls_gte"], result.get("draw_calls") or 0))
    if exp.get("return_keys") or exp.get("return_values"):
        ret = result.get("ret")
        if not isinstance(ret, dict):
            fails.append("__gameState の戻り値がオブジェクトでない: %r" % (ret,))
        else:
            for k in exp.get("return_keys") or []:
                if k not in ret:
                    fails.append("__gameState にキー %s が無い" % k)
            for k, v in (exp.get("return_values") or {}).items():
                if ret.get(k) != v:
                    fails.append("__gameState.%s: 期待 %r / 実際 %r"
                                 % (k, v, ret.get(k)))
    return (not fails), fails


def run_unit_tests(task_id, interface, contracts, bodies):
    """Run contracts for the functions present in `bodies`
    ({name: source}). Other interface functions are stubbed.
    Returns {function: {ok, results: [...], failures: [...]}}."""
    by_func = {}
    for c in contracts or []:
        if c["function"] in bodies:
            by_func.setdefault(c["function"], []).append(c)
    out = {}
    if not by_func:
        return out
    state_vars = [e["name"] for e in
                  (interface.get("state") or []) + (interface.get("constants") or [])]
    all_names = [f["name"] for f in interface.get("functions") or []]
    for fname, tests in by_func.items():
        spec = {
            "decls": decls_text(interface),
            "state_vars": state_vars,
            "functions": {fname: bodies[fname]},
            "stub_names": [n for n in all_names if n != fname],
            "tests": tests,
        }
        fd, path = tempfile.mkstemp(suffix=".json", prefix="unit-spec-")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(spec, f, ensure_ascii=False)
            proc = subprocess.run([NODE_BIN, UNIT_JS, path],
                                  capture_output=True, text=True, timeout=60)
        finally:
            try:
                os.unlink(path)
            except Exception:
                pass
        results = {}
        for ln in (proc.stdout or "").splitlines():
            if ln.startswith("UNIT_RESULT "):
                try:
                    r = json.loads(ln[len("UNIT_RESULT "):])
                    results[r["id"]] = r
                except Exception:
                    pass
        fn_fails, fn_results = [], []
        for t in tests:
            r = results.get(t["id"])
            if r is None:
                ok, fails = False, ["単体テストの結果が返らなかった"]
            else:
                ok, fails = _evaluate(t, r, interface)
            fn_results.append({"id": t["id"], "ok": ok, "failures": fails,
                               "rules": t.get("rules") or []})
            fn_fails.extend("%s: %s" % (t["id"], x) for x in fails)
        out[fname] = {"ok": not fn_fails, "results": fn_results,
                      "failures": fn_fails}
    return out


def engine_candidates(difficulty):
    """Ordered engine candidates for a difficulty tier (section 9).
    Availability filtering and the openrouter last-resort demotion are
    the caller's responsibility."""
    return list(DIFFICULTY_ENGINES.get(difficulty, DIFFICULTY_ENGINES["mid"]))
