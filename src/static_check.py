"""Static checks for secret-base game JS (no AI calls, local only).

Checks (conservative, to avoid false positives on working games):
  P1 hit_width_height : hit(...) called with .width/.height, or hit() used while
                        object literals only carry width/height (no w/h)
  P2 undeclared_name  : identifier used but never declared (token scan;
                        properties, keywords, shell globals and builtins excluded)
  P3 enemy_flag_active: enemy objects / enemy handling use `active` instead of `alive`
  P4 enemy_floating   : spawned enemy y does not sit on the ground top (700)
                        when y and height are numeric literals/constants
  P5 helper_arity_nan : known helper called with wrong argument count, or
                        a coordinate literal NaN
  P6 function_size    : any single function over 1,900 chars (target 1,700).
                        Oversized functions must be split into several
                        smaller functions and rebuilt. Scope: the game JS
                        handed to static_check() (generation gate passes the
                        game code only, so shell functions in
                        game_shell.html such as _toGame/_loop are NOT
                        measured; the patch path excludes them by name too).
  P7 write_only_state : an effect-state variable (exposed via __gameState
                        beyond the standard contract set, or one of the
                        known effect names shotLevel/playerSpeed/shield...)
                        that gameplay code WRITES but no gameplay code ever
                        READS. References that do not count as reads:
                        assignment/initialisation, the __gameState exposure
                        block, and draw* (HUD/display) functions. This is
                        the task65 incident shape: shotLevel/playerSpeed
                        were incremented on item pickup while the firing /
                        movement code never referenced them, so the effect
                        changed nothing a player could feel.
  P8 gamestate_fields : state fields declared by the requirement
                        ledger (requirements.json hp_fields /
                        state_fields, e.g. playerHp/enemyHp) are not
                        returned by the generated code's __gameState.
                        Task 104: the code defined no __gameState of
                        its own, the shell fallback answered instead,
                        and HP probes observed null. Only applies to
                        tasks that have a requirements.json.
                        Task 105: a bare `function __gameState()`
                        declaration is also a failure — the required
                        form is the assignment
                        `window.__gameState = function(){...}`, and
                        the failure text states that form explicitly
                        (with the declared field names) so the repair
                        loop can converge on it.
  P9 interface_mismatch : code does not conform to the frozen name
                        table (interface.json): off-table top-level
                        function definitions, or calls whose argument
                        count differs from the table. Only applies to
                        tasks that have an interface.json.
Each failure is a dict: {pattern_id, rule_id, expected, actual, function}
Failures are also accumulated into bug_patterns.json by record_failures().
"""
import json
import os
import re
from datetime import datetime

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PATTERNS_PATH = os.path.join(BASE_DIR, "bug_patterns.json")

SHELL_GLOBALS = {
    "ctx", "W", "H", "keys", "pointer", "consumeTap", "onTap", "clamp", "rand",
    "hit", "cvs", "performance", "requestAnimationFrame", "cancelAnimationFrame",
    "addEventListener", "removeEventListener", "document", "window", "global",
    "localStorage", "setInterval", "setTimeout", "clearInterval", "clearTimeout",
    # game-state names the shell fallback / probe contract may reference via typeof
    "player", "enemies", "obstacles", "bullets", "shurikens", "missiles", "items",
    "powerups", "enemyBullets", "kills", "shield", "shotLevel", "bulletLevel",
    "powerLevel", "playerSpeed", "moveSpeed", "followSpeed", "score", "gameOver",
}
BUILTINS = {
    "Math", "JSON", "Array", "Object", "Number", "String", "Boolean", "Set",
    "Map", "Promise", "Error", "TypeError", "ReferenceError", "Date", "RegExp",
    "parseInt", "parseFloat", "isNaN", "isFinite", "console", "undefined",
    "NaN", "Infinity", "true", "false", "null", "this", "arguments",
}
KEYWORDS = {
    "let", "const", "var", "function", "return", "if", "else", "for", "while",
    "do", "switch", "case", "break", "continue", "new", "typeof", "in", "of",
    "instanceof", "void", "delete", "try", "catch", "finally", "throw",
    "class", "extends", "yield", "await", "async", "static", "get", "set",
}

DEFAULT_PATTERNS = [
    {"pattern_id": "P1", "name": "hit_width_height",
     "description": "hit() is {x,y,w,h}-only; width/height objects always miss"},
    {"pattern_id": "P2", "name": "undeclared_name",
     "description": "name used without any declaration (invented names)"},
    {"pattern_id": "P3", "name": "enemy_flag_active",
     "description": "enemy alive flag must be `alive`, not `active`"},
    {"pattern_id": "P4", "name": "enemy_floating",
     "description": "spawned enemy y must equal ground_top(700) - enemy height"},
    {"pattern_id": "P5", "name": "helper_arity_nan",
     "description": "known helper called with wrong argument count (rand/clamp/hit) "
                    "or a coordinate literal NaN: coordinates can become NaN and "
                    "the object is drawn nowhere and can never be hit"},
    {"pattern_id": "P6", "name": "function_size",
     "description": "one function must fit in 1,900 chars (target 1,700); "
                    "oversized functions (drawing, collision, ...) must be "
                    "split into several smaller functions and rebuilt"},
    {"pattern_id": "P7", "name": "write_only_state",
     "description": "effect-state variable written by gameplay code but "
                    "never read by gameplay code (assignments, init, the "
                    "__gameState exposure and HUD/display reads do not "
                    "count): the effect is not connected to the game "
                    "(task65: shotLevel/playerSpeed)"},
    {"pattern_id": "P9", "name": "interface_mismatch",
     "description": "code does not conform to the frozen name table "
                    "(interface.json): a top-level function that is not "
                    "in the table is defined, or an interface function "
                    "is called with a different argument count than "
                    "the table declares. Only applies to tasks that "
                    "have an interface.json (2026-12-10 unit-test design)"},
]

# --- P6: function size limit (2026-12-08, user-approved policy) ---
MAX_FUNCTION_CHARS = 1900
TARGET_FUNCTION_CHARS = 1700
# Shell-side common functions (game_shell.html). They are not game code:
# the generation gate passes game JS only, and the patch path excludes
# these names explicitly, so existing passing games are never failed
# because of the shell.
SHELL_FUNCTION_NAMES = {"consumeTap", "clamp", "rand", "hit", "_toGame", "_loop"}


def extract_function_spans(js):
    """{name: (start, end)} for `function name(...) { ... }` blocks,
    brace-counted. Call on noise-stripped JS so braces inside strings or
    comments cannot break the counting."""
    out = {}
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
            out[m.group(1)] = (m.start(), j + 1)
    return out


def function_sizes(code, exclude=SHELL_FUNCTION_NAMES):
    """{function_name: char_count} for the JS in `code` (HTML or raw JS).

    Sizes are measured on noise-stripped JS (string/comment contents
    removed), so they can differ slightly from a raw source count."""
    js = _strip_noise(extract_js(code))
    spans = extract_function_spans(js)
    excl = set(exclude or ())
    return {name: (b - a) for name, (a, b) in spans.items() if name not in excl}


# --- P7: write-only effect state (2026-12-08 effect review) ---
# Candidates are top-level let/var variables that belong to the game's
# effect-state surface: keys returned by __gameState beyond the standard
# contract set, or known effect names. Shell variables and the standard
# contract names (score, kills, ...) are out of scope by construction.
_P7_EFFECT_NAMES = {"shotLevel", "bulletLevel", "powerLevel",
                    "playerSpeed", "moveSpeed", "followSpeed", "shield"}
_P7_STANDARD_STATE = {"player", "enemies", "obstacles", "bullets",
                      "shurikens", "missiles", "enemyBullets", "items",
                      "powerups", "score", "gameOver", "kills"}
_P7_SHELL_VARS = {"cvs", "ctx", "W", "H", "keys", "pointer", "_tapFlag",
                  "_downT", "_downX", "_downY", "_last"}
_P7_SHELL_FUNCS = {"consumeTap", "clamp", "rand", "hit", "_toGame", "_loop"}


def _game_state_spans(js):
    """(start, end) spans of `__gameState = function ... { ... }` blocks
    and the return-object keys found inside them."""
    spans, keys = [], set()
    for m in re.finditer(r"__gameState\s*=\s*function", js):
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
            spans.append((m.start(), j + 1))
            for km in re.finditer(r"([A-Za-z_$][\w$]*)\s*:", js[i:j + 1]):
                keys.add(km.group(1))
    return spans, keys


def _top_level_declarations(js, context_of):
    """{name: position} for let/var declarators outside any function."""
    out = {}
    for m in re.finditer(r"\b(?:let|var)\s+", js):
        if context_of(m.start()) != "toplevel":
            continue
        i = m.end()
        # depth-aware scan of the declarator list (up to the closing ';')
        depth = 0
        expect_name = True
        while i < len(js):
            c = js[i]
            if c in "([{":
                depth += 1
            elif c in ")]}":
                if depth == 0:
                    break
                depth -= 1
            elif c == ";" and depth == 0:
                break
            elif c == "," and depth == 0:
                expect_name = True
                i += 1
                continue
            if expect_name:
                nm = re.match(r"\s*([A-Za-z_$][\w$]*)", js[i:])
                if nm:
                    out[nm.group(1)] = i + nm.start(1)
                    i += nm.end()
                    expect_name = False
                    continue
                expect_name = False
            i += 1
    return out


def _p7_write_only_state(js):
    """Flag effect-state variables that gameplay code writes but never
    reads. `js` must be noise-stripped. Returns failure dicts."""
    spans = extract_function_spans(js)
    gs_spans, gs_keys = _game_state_spans(js)

    def context_of(pos):
        for a, b in gs_spans:
            if a <= pos < b:
                return "exposure"
        for name, (a, b) in spans.items():
            if a <= pos < b:
                if name in _P7_SHELL_FUNCS:
                    return "shell"
                if name.startswith("draw"):
                    return "display"
                if name in ("init", "resetGame", "reset"):
                    return "init"
                return "gameplay"
        return "toplevel"

    decls = _top_level_declarations(js, context_of)
    candidates = [n for n in decls
                  if (n in _P7_EFFECT_NAMES or n in gs_keys)
                  and n not in _P7_STANDARD_STATE
                  and n not in _P7_SHELL_VARS]
    failures = []
    for name in sorted(candidates):
        writes, reads = 0, 0
        first_write_fn = None
        pat = re.compile(r"(?<![\w$.])" + re.escape(name) + r"(?![\w$])")
        for m in pat.finditer(js):
            pos = m.start()
            if pos == decls[name]:
                continue  # the declaration itself
            tail = js[m.end():m.end() + 24].lstrip()
            if tail.startswith(":"):
                continue  # object key / label
            head = js[max(0, pos - 24):pos].rstrip()
            is_write = (tail.startswith(("++", "--", "+=", "-=", "*=", "/=", "%="))
                        or head.endswith(("++", "--"))
                        or (tail.startswith("=") and not tail.startswith(("==", "=>"))))
            ctx = context_of(pos)
            if ctx in ("exposure", "shell", "display", "init"):
                continue  # not gameplay: never counts as a gameplay read,
                          # and writes there are initialisation, not effects
            if is_write:
                if ctx == "gameplay":
                    writes += 1
                    if first_write_fn is None:
                        first_write_fn = _function_of(js, pos)
            else:
                reads += 1  # gameplay or top-level read: a real consumer
        if writes >= 1 and reads == 0:
            failures.append({
                "pattern_id": "P7", "rule_id": None,
                "expected": "効果の状態変数は、代入だけでなく発射・移動などの"
                            "遊び側の処理から参照されること（書いたが読まれて"
                            "いない変数は、効果が遊びに効いていない）",
                "actual": "変数 %s は遊び側で一度も参照されていない"
                          "（代入・初期化・状態公開・描画以外での参照がゼロ）" % name,
                "function": first_write_fn or "(top-level)"})
    return failures


def load_patterns():
    if os.path.exists(PATTERNS_PATH):
        try:
            with open(PATTERNS_PATH, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and "patterns" in data:
                return data
        except Exception:
            pass
    return {"patterns": [dict(p, count=0, last_seen=None) for p in DEFAULT_PATTERNS],
            "failures": []}


def record_failures(failures, task_id=None):
    """Accumulate failure patterns (bug_patterns.json). Returns the data."""
    data = load_patterns()
    by_id = {p["pattern_id"]: p for p in data["patterns"]}
    for p in DEFAULT_PATTERNS:
        if p["pattern_id"] not in by_id:
            np = dict(p, count=0, last_seen=None)
            data["patterns"].append(np)
            by_id[p["pattern_id"]] = np
    for fl in failures:
        pid = fl.get("pattern_id")
        if pid in by_id:
            by_id[pid]["count"] = int(by_id[pid].get("count") or 0) + 1
            by_id[pid]["last_seen"] = datetime.now().isoformat(timespec="seconds")
        entry = dict(fl)
        entry["task_id"] = task_id
        entry["at"] = datetime.now().isoformat(timespec="seconds")
        data.setdefault("failures", []).append(entry)
    data["failures"] = data.get("failures", [])[-200:]
    with open(PATTERNS_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    return data


def extract_js(code):
    """Accept full HTML or raw JS; return JS text."""
    if "<script" in code:
        blocks = re.findall(r"<script>(.*?)</script>", code, re.S)
        return "\n".join(blocks)
    return code


def _strip_noise(js):
    js = re.sub(r"'(\\.|[^'\\])*'", "''", js)
    js = re.sub(r'"(\\.|[^"\\])*"', '""', js)
    js = re.sub(r"`(\\.|[^`\\])*`", "``", js)
    js = re.sub(r"//[^\n]*", "", js)
    js = re.sub(r"/\*.*?\*/", "", js, flags=re.S)
    return js


def _function_of(js, pos):
    name = None
    for m in re.finditer(r"function\s+([A-Za-z_$][\w$]*)\s*\(", js):
        if m.start() <= pos:
            name = m.group(1)
        else:
            break
    return name or "(top-level)"


def _declared_names(js):
    names = set()
    # every declarator in let/const/var statements (handles `let a=1, b=2;`)
    for m in re.finditer(r"\b(?:let|const|var)\s+([^;]+);", js):
        for part in m.group(1).split(","):
            pm = re.match(r"\s*([A-Za-z_$][\w$]*)", part)
            if pm:
                names.add(pm.group(1))
    for m in re.finditer(r"function\s+([A-Za-z_$][\w$]*)\s*\(([^)]*)\)", js):
        names.add(m.group(1))
        for p in m.group(2).split(","):
            p = p.strip().split("=")[0].strip()
            if re.match(r"^[A-Za-z_$][\w$]*$", p):
                names.add(p)
    for m in re.finditer(r"\bfor\s*\(\s*(?:let|const|var)\s+([A-Za-z_$][\w$]*)", js):
        names.add(m.group(1))
    for m in re.finditer(r"\bcatch\s*\(\s*([A-Za-z_$][\w$]*)", js):
        names.add(m.group(1))
    # constants table for numeric resolution
    consts = {}
    for m in re.finditer(r"\bconst\s+([A-Za-z_$][\w$]*)\s*=\s*(\d+(?:\.\d+)?)\s*;", js):
        consts[m.group(1)] = float(m.group(2))
    return names, consts


def static_check(code, record=False, task_id=None):
    js_raw = extract_js(code)
    js = _strip_noise(js_raw)
    failures = []

    # --- P1: hit() with width/height ---
    for m in re.finditer(r"\bhit\s*\(([^;{}]*)\)", js):
        args = m.group(1)
        if ".width" in args or ".height" in args or "width:" in args or "height:" in args:
            failures.append({
                "pattern_id": "P1", "rule_id": None,
                "expected": "hit() arguments in {x,y,w,h} form",
                "actual": "hit(%s) uses width/height" % args.strip()[:80],
                "function": _function_of(js, m.start())})
    hit_calls = [m for m in re.finditer(r"\bhit\s*\(", js)
                 if js[max(0, m.start() - 9):m.start()] != "function "]
    if hit_calls:
        # hit() called but some object literal carries width/height and no w:
        for m in re.finditer(r"\{[^{}]*\bwidth\s*:[^{}]*\}", js):
            if not re.search(r"\bw\s*:", m.group(0)):
                failures.append({
                    "pattern_id": "P1", "rule_id": None,
                    "expected": "objects passed around hit() carry w/h",
                    "actual": "object literal with width but no w: %s" % m.group(0)[:80],
                    "function": _function_of(js, m.start())})
                break

    # --- P3: enemy flag `active` ---
    for m in re.finditer(r"\bactive\s*:", js):
        failures.append({
            "pattern_id": "P3", "rule_id": None,
            "expected": "enemy flag is `alive` only",
            "actual": "object literal uses `active:` (%s)" % m.group(0),
            "function": _function_of(js, m.start())})
        break
    for m in re.finditer(r"\.active\b", js):
        # allow player.active etc.? enemies are the rule; flag any `.active`
        # read in a function that also touches `enemies`
        fn = _function_of(js, m.start())
        failures.append({
            "pattern_id": "P3", "rule_id": None,
            "expected": "enemy flag is `alive` only",
            "actual": "`.active` read in %s" % fn,
            "function": fn})
        break

    # --- P4: enemy floating (numeric y at spawn) ---
    _, consts = _declared_names(js)
    ground_top = 700.0  # shell games: ground top = H-100 = 700
    for m in re.finditer(r"enemies\.push\s*\(\s*\{([^{}]*)\}", js):
        body = m.group(1)
        ym = re.search(r"\by\s*:\s*([A-Za-z_$][\w$]*|\d+(?:\.\d+)?)", body)
        hm = re.search(r"\b(?:height|h)\s*:\s*([A-Za-z_$][\w$]*|\d+(?:\.\d+)?)", body)
        if not ym:
            continue
        def num(tok):
            if re.match(r"^\d", tok):
                return float(tok)
            return consts.get(tok)
        yv, hv = num(ym.group(1)), num(hm.group(1)) if hm else None
        if yv is not None and hv is not None:
            expected_y = ground_top - hv
            if abs(yv - expected_y) > 2:
                failures.append({
                    "pattern_id": "P4", "rule_id": None,
                    "expected": "enemy spawn y == %g (ground 700 - height %g)" % (expected_y, hv),
                    "actual": "enemy spawn y == %g" % yv,
                    "function": _function_of(js, m.start())})

    # --- P5: helper arity / NaN coordinates (2026-12-08 review) ---
    # Known shell helpers have fixed arity: rand(a,b), clamp(v,a,b), hit(a,b).
    # Calling rand(600) makes b undefined -> NaN coordinates (task65 incident:
    # spawnPowerup used rand(600), items spawned with y=NaN, invisible).
    _ARITY = {"rand": 2, "clamp": 3, "hit": 2}
    for fname, want in _ARITY.items():
        for m in re.finditer(r"(?<![\w$.])" + fname + r"\s*\(", js):
            # count top-level commas in the argument list
            i = m.end(); depth = 0; commas = 0; has_arg = False
            while i < len(js):
                c = js[i]
                if c in "([{":
                    depth += 1
                elif c in ")]}":
                    if depth == 0:
                        break
                    depth -= 1
                elif c == "," and depth == 0:
                    commas += 1
                if not c.isspace():
                    has_arg = True
                i += 1
            argc = commas + 1 if has_arg else 0
            if argc != want:
                failures.append({
                    "pattern_id": "P5", "rule_id": None,
                    "expected": "%s() takes exactly %d arguments" % (fname, want),
                    "actual": "%s() called with %d argument(s): %s" % (
                        fname, argc, js[m.start():i + 1][:80]),
                    "function": _function_of(js, m.start())})
    for m in re.finditer(r"\b[xy]\s*:\s*NaN\b", js):
        failures.append({
            "pattern_id": "P5", "rule_id": None,
            "expected": "coordinates are finite numbers",
            "actual": "coordinate literal is NaN: %s" % m.group(0),
            "function": _function_of(js, m.start())})

    # --- P6: function size limit ---
    # The patch prompt can only show a whole function when it fits the
    # budget; oversized functions were the root cause of the task78
    # incident (unseen parts got reinvented). Any function over the
    # limit fails, with the split-and-rebuild instruction in `expected`.
    for _name, _size in sorted(function_sizes(js_raw).items()):
        if _size > MAX_FUNCTION_CHARS:
            failures.append({
                "pattern_id": "P6", "rule_id": "P6",
                "expected": "1関数は%d字以内（目安%d字）に収めること。超える場合は、"
                            "その関数を丸ごと長く作り直すのではなく、役割ごとに"
                            "複数の小さな関数へ分割して作り直すこと"
                            % (MAX_FUNCTION_CHARS, TARGET_FUNCTION_CHARS),
                "actual": "関数 %s が %d 字で上限 %d 字を超過"
                          % (_name, _size, MAX_FUNCTION_CHARS),
                "function": _name})

    # --- P7: write-only effect state (2026-12-08 effect review) ---
    failures.extend(_p7_write_only_state(js))

    # --- P8: ledger-declared state fields exposed via __gameState ---
    # (2026-12-09, task 104: the requirement ledger declared hp_fields
    # playerHp/enemyHp, but the generated code never defined its own
    # __gameState, so only the shell fallback answered and every HP
    # probe observed null.) Applies only when the task's
    # requirements.json declares fields; older tasks (59/65) have no
    # requirements.json and are untouched.
    if task_id is not None:
        _declared_fields = []
        try:
            _req_path = os.path.join(BASE_DIR, "artifacts",
                                     "task-%d" % task_id, "requirements.json")
            if os.path.exists(_req_path):
                with open(_req_path, encoding="utf-8") as _rf:
                    _req = json.load(_rf)
                for _v in (_req.get("hp_fields") or {}).values():
                    if isinstance(_v, str) and _v not in _declared_fields:
                        _declared_fields.append(_v)
                for _v in (_req.get("state_fields") or []):
                    if isinstance(_v, str) and _v not in _declared_fields:
                        _declared_fields.append(_v)
        except Exception:
            _declared_fields = []
        if _declared_fields:
            _spans, _keys = _game_state_spans(js)
            # Shorthand keys (`return { playerHp, enemyHp }`) carry no
            # ':' for the span scan to catch; parse return objects too.
            for _a, _b in _spans:
                _seg = js[_a:_b]
                _rm = re.search(r"return\s*\{", _seg)
                if not _rm:
                    continue
                _i = _seg.find("{", _rm.start())
                _depth, _j = 0, _i
                while _j < len(_seg):
                    if _seg[_j] == "{":
                        _depth += 1
                    elif _seg[_j] == "}":
                        _depth -= 1
                        if _depth == 0:
                            break
                    _j += 1
                _obj = _seg[_i + 1:_j]
                _depth = 0
                _entries, _cur = [], ""
                for _ch in _obj:
                    if _ch in "([{":
                        _depth += 1
                    elif _ch in ")]}":
                        _depth -= 1
                    if _ch == "," and _depth == 0:
                        _entries.append(_cur)
                        _cur = ""
                    else:
                        _cur += _ch
                if _cur.strip():
                    _entries.append(_cur)
                for _e in _entries:
                    _km = re.match(r"\s*(?:\.\.\.)?([A-Za-z_$][\w$]*)", _e)
                    if _km:
                        _keys.add(_km.group(1))
            _missing = [f for f in _declared_fields if f not in _keys]
            if _missing:
                # Task 105: the code returned the fields from a bare
                # `function __gameState()` declaration, which this
                # check (and the shell fallback) do not recognise, and
                # the old feedback never said WHICH form is required,
                # so the repair loop could not converge in 5 rounds.
                # State the mandatory assignment form, with the actual
                # field names, in the feedback itself.
                _form = ("window.__gameState = function(){ return { ..., %s }; }"
                         % ", ".join("%s: %s" % (f, f) for f in _declared_fields))
                failures.append({
                    "pattern_id": "P8", "rule_id": None,
                    "expected": "__gameState は台帳が宣言した状態フィールド"
                                "（%s）を全て返すこと。定義は必ず代入形 "
                                "「%s」で window に付けること。"
                                "裸の function __gameState() 宣言は不可"
                                "（チェック側・土台側は代入形しか認識しない）"
                                % (", ".join(_declared_fields), _form),
                    "actual": "__gameState does not return: %s"
                              % ", ".join(_missing),
                    "function": "__gameState"})

    # --- P9: interface (name table) cross-check (2026-12-10) ---
    if task_id is not None:
        try:
            failures.extend(_p9_interface_check(js, task_id))
        except Exception:
            pass

    # --- P2: undeclared names (conservative token scan) ---
    declared, _ = _declared_names(js)
    allowed = declared | SHELL_GLOBALS | BUILTINS | KEYWORDS
    seen = set()
    for m in re.finditer(r"(?<![\w$.])([A-Za-z_$][\w$]*)(?![\w$])", js):
        name = m.group(1)
        if name in allowed or name in seen:
            continue
        # skip object-literal keys and labels: identifier followed by ':'
        tail = js[m.end():m.end() + 1]
        if tail == ":":
            continue
        seen.add(name)
        failures.append({
            "pattern_id": "P2", "rule_id": None,
            "expected": "every used name is declared",
            "actual": "undeclared name used: %s" % name,
            "function": _function_of(js, m.start())})
        if len([f for f in failures if f["pattern_id"] == "P2"]) >= 5:
            break

    if record and failures:
        try:
            record_failures(failures, task_id=task_id)
        except Exception:
            pass
    return failures


def _p9_interface_check(js, task_id):
    """P9: conformance to the frozen name table (interface.json).

    Two deterministic checks, only for tasks that have an
    interface.json (tasks predating the unit-test design — 59/65 —
    have none and are untouched):
      1. a top-level function defined in the code but absent from
         the table (the table is the single source of truth for
         names; off-table helpers are how name drift starts);
      2. a call to a table function with an argument count that
         differs from the table's declared count. The shell entry
         points init/update/draw are exempt from the arity check
         (their calling convention belongs to the shell and varies),
         and call sites using spread (...) are skipped.
    `js` must be noise-stripped."""
    failures = []
    ipath = os.path.join(BASE_DIR, "artifacts",
                         "task-%d" % task_id, "interface.json")
    if not os.path.exists(ipath):
        return failures
    try:
        with open(ipath, encoding="utf-8") as f:
            iface = json.load(f)
    except Exception:
        return failures
    table = {}
    for fn in iface.get("functions") or []:
        if isinstance(fn, dict) and fn.get("name"):
            table[fn["name"]] = len(fn.get("args") or [])
    if not table:
        return failures
    spans = extract_function_spans(js)
    extra = [n for n in spans
             if n not in table and n not in SHELL_FUNCTION_NAMES]
    for n in sorted(extra)[:5]:
        failures.append({
            "pattern_id": "P9", "rule_id": None,
            "expected": "定義する関数は名前表（interface.json）に登録された"
                        "ものだけにすること。表に無い関数が必要なら、まず"
                        "名前表へ追加してから使うこと",
            "actual": "名前表に無い関数が定義されている: %s" % n,
            "function": n})
    _ARITY_EXEMPT = {"init", "update", "draw", "__gameState"}
    checked = 0
    for name, want in sorted(table.items()):
        if name in _ARITY_EXEMPT or checked >= 5:
            continue
        for m in re.finditer(r"(?<![\w$.])" + re.escape(name) + r"\s*\(", js):
            # skip the definition site itself
            head = js[max(0, m.start() - 9):m.start()]
            if head.endswith("function "):
                continue
            i = m.end()
            depth, commas, has_arg, spread = 0, 0, False, False
            while i < len(js):
                c = js[i]
                if c in "([{":
                    depth += 1
                elif c in ")]}":
                    if depth == 0:
                        break
                    depth -= 1
                elif c == "," and depth == 0:
                    commas += 1
                if js.startswith("...", i):
                    spread = True
                if not c.isspace():
                    has_arg = True
                i += 1
            if spread:
                continue
            argc = commas + 1 if has_arg else 0
            if argc != want:
                failures.append({
                    "pattern_id": "P9", "rule_id": None,
                    "expected": "%s は名前表の宣言どおり %d 引数で呼ぶこと"
                                % (name, want),
                    "actual": "%s が %d 引数で呼ばれている: %s"
                              % (name, argc, js[m.start():i + 1][:80]),
                    "function": _function_of(js, m.start())})
                checked += 1
                break
    return failures


def format_failures(failures):
    lines = []
    for fl in failures:
        lines.append("ルールID: %s / 期待: %s / 実際: %s / 関数: %s [%s]" % (
            fl.get("rule_id") or "-", fl.get("expected"), fl.get("actual"),
            fl.get("function"), fl.get("pattern_id")))
    return "\n".join(lines)


if __name__ == "__main__":
    import sys
    path = sys.argv[1]
    with open(path, encoding="utf-8") as f:
        code = f.read()
    fails = static_check(code)
    if fails:
        print("STATIC_FAIL count=%d" % len(fails))
        print(format_failures(fails))
    else:
        print("STATIC_OK")
