"""Review gates for secret-base patches (2026-12-08 review, items 1/3/5).

Local only, no AI calls.

- extract_function_spans(code): {name: (start, end)} for top-level
  `function name(...) { ... }` blocks (same brace-counting style as app.py).
- diff_gate(before, after, allowed, split_additions=None): every function
  NOT in `allowed` must be byte-identical, and all text outside function
  blocks must be identical. Returns (ok, violations[list of dict]).
  Split exception (2026-12-08): functions named in `split_additions` that
  did not exist before may be ADDED (their blocks are removed from the
  candidate before comparing). Unregistered additions/removals still
  fail. The split plan is registered in the patch task text as a line
  `SPLIT_PLAN: name1, name2` (see parse_split_plan()).
- Line edits (item 3): an edit is {function, start, end, lines} where
  start/end are 1-based line numbers *inside the function block* (line 1 is
  the `function name(...) {` line). apply_line_edits() replaces exactly
  those lines; everything outside the ranges is unchanged by construction,
  and the result is verified with diff_gate().
- save_version(...): item 5 snapshot writer (versions/vNNN/).
"""
import difflib
import json
import os
import re
from datetime import datetime


def extract_function_spans(code):
    out = {}
    for m in re.finditer(r"function\s+([A-Za-z_$][\w$]*)\s*\(", code):
        i = code.find("{", m.end())
        if i < 0:
            continue
        depth, j = 0, i
        while j < len(code):
            if code[j] == "{":
                depth += 1
            elif code[j] == "}":
                depth -= 1
                if depth == 0:
                    break
            j += 1
        if j < len(code):
            out[m.group(1)] = (m.start(), j + 1)
    # __gameState only (2026-12-09, task 105/P8): the assignment form
    # window.__gameState = function(){...} is mandatory under P8, so
    # recognise that one block as a function span too; otherwise a
    # REPLACE of __gameState would look like a removal plus outside
    # text change to the diff gate. No other assignment form is
    # recognised.
    for m in re.finditer(r"(?:window\s*\.\s*)?__gameState\s*=\s*function\s*\([^)]*\)\s*\{", code):
        i = m.end() - 1
        depth, j = 0, i
        while j < len(code):
            if code[j] == "{":
                depth += 1
            elif code[j] == "}":
                depth -= 1
                if depth == 0:
                    break
            j += 1
        if j < len(code):
            end = j + 1
            if end < len(code) and code[end] == ";":
                end += 1
            out["__gameState"] = (m.start(), end)
    return out


def _outside_text(code, spans):
    """Code with every function block replaced by a marker, in order."""
    parts, last = [], 0
    for name, (a, b) in sorted(spans.items(), key=lambda kv: kv[1][0]):
        parts.append(code[last:a])
        parts.append("\x00FUNC:%s\x00" % name)
        last = b
    parts.append(code[last:])
    return "".join(parts)


def parse_split_plan(text):
    """Registered split-target function names from a patch task text.

    Registration format (one line, anywhere in the task content):
        SPLIT_PLAN: drawBackground, drawEntities
    Japanese markers (分割計画: / 分割先関数:) are accepted too. Only
    ASCII identifiers are picked up. Names that already exist in the
    base code are harmless: callers filter additions to new names."""
    names = []
    for m in re.finditer(r"(?:SPLIT_PLAN|split_plan|分割計画|分割先関数)\s*[:：]?\s*([^\n]*)",
                         text or ""):
        for tok in re.findall(r"[A-Za-z_$][\w$]*", m.group(1)):
            if tok not in names and tok not in ("SPLIT", "PLAN"):
                names.append(tok)
    return names


def diff_gate(before, after, allowed, split_additions=None):
    """Guarantee: functions not in `allowed` are byte-identical, and the
    text outside functions is identical. Returns (ok, violations).

    Split exception: a function named in `split_additions` that did not
    exist in `before` may be added; its block (plus one adjacent
    newline) is removed from `after` before the comparison, so the rest
    of the guarantee is unchanged. Unregistered additions and any
    removal still fail."""
    allowed = set(allowed or [])
    if split_additions:
        sb0 = extract_function_spans(before)
        for n in split_additions:
            if n in sb0:
                continue
            sa0 = extract_function_spans(after)
            if n not in sa0:
                continue
            a, b = sa0[n]
            if b < len(after) and after[b] == "\n":
                b += 1
            after = after[:a] + after[b:]
            # drop a leftover separator newline where the block sat,
            # but only when it creates a doubled newline at the junction
            # (a single trailing newline may be original text)
            if 0 < a <= len(after) and after[a - 1] == "\n" and (
                    (a < len(after) and after[a] == "\n") or
                    (a >= len(after) and a >= 2 and after[a - 2] == "\n")):
                after = after[:a - 1] + after[a:]
    sb = extract_function_spans(before)
    sa = extract_function_spans(after)
    violations = []
    for name in sorted(set(sb) | set(sa)):
        if name in allowed:
            continue
        if name not in sb:
            violations.append({"function": name, "kind": "function_added",
                               "detail": "対象外の関数が追加された"})
        elif name not in sa:
            violations.append({"function": name, "kind": "function_removed",
                               "detail": "対象外の関数が削除された"})
        elif before[sb[name][0]:sb[name][1]] != after[sa[name][0]:sa[name][1]]:
            violations.append({"function": name, "kind": "function_changed",
                               "detail": "対象外の関数が変更された"})
    if _outside_text(before, sb) != _outside_text(after, sa):
        violations.append({"function": "(outside)", "kind": "outside_changed",
                           "detail": "関数外のテキストが変更された"})
    return (not violations), violations


def apply_line_edits(code, edits):
    """Apply line-range edits inside named functions.

    edits: [{function, start, end, replacement}] - start/end are 1-based
    line numbers within the function block, replacement is the new text
    for those lines (may be multi-line, may be empty to delete).
    Returns (new_code, error). Guarantees via diff_gate that only the
    edited functions changed, and (by construction) only the given line
    ranges inside them."""
    spans = extract_function_spans(code)
    # apply from the end of the file backwards so offsets stay valid
    ordered = sorted(edits, key=lambda e: spans.get(e["function"], (0, 0))[0],
                     reverse=True)
    new_code = code
    for e in ordered:
        name = e["function"]
        if name not in spans:
            return None, "line edit target not found: %s" % name
        a, b = spans[name]
        block = new_code[a:b]
        lines = block.split("\n")
        s, en = int(e["start"]), int(e["end"])
        if s < 1 or en < s or en > len(lines):
            return None, "line range out of bounds: %s %d-%d (function has %d lines)" % (
                name, s, en, len(lines))
        repl = (e.get("replacement") or "").split("\n") if e.get("replacement") else []
        lines[s - 1:en] = repl
        new_code = new_code[:a] + "\n".join(lines) + new_code[b:]
        spans = extract_function_spans(new_code)
    ok, violations = diff_gate(code, new_code, [e["function"] for e in edits])
    if not ok:
        return None, "line edit escaped its function: %s" % violations
    return new_code, None


def parse_line_blocks(text):
    """Parse === LINES: name : start-end === blocks from a patch reply.
    Returns (edits, error)."""
    edits = []
    pat = re.compile(r"=== LINES: ([A-Za-z_$][\w$]*) : (\d+)-(\d+) ===\n?(.*?)(?:=== END ===|$)", re.S)
    for m in pat.finditer(text or ""):
        body = m.group(4)
        # strip a single trailing code fence if present
        body = re.sub(r"```[a-zA-Z]*\n?|```", "", body).strip("\n")
        edits.append({"function": m.group(1), "start": int(m.group(2)),
                      "end": int(m.group(3)), "replacement": body})
    return edits


def numbered_lines(code, name, max_lines=120):
    """Function block with 1-based line numbers (for LINES prompts)."""
    spans = extract_function_spans(code)
    if name not in spans:
        return ""
    a, b = spans[name]
    lines = code[a:b].split("\n")
    out = []
    for i, ln in enumerate(lines[:max_lines], 1):
        out.append("%d: %s" % (i, ln))
    if len(lines) > max_lines:
        out.append("... (%d lines total, truncated)" % len(lines))
    return "\n".join(out)


def save_version(artifact_dir, patch_task_id, before, after, gate_info):
    """Item 5: per-patch version snapshot under versions/vNNN/.

    Writes before.html, after.html (candidate if rejected), diff.patch,
    gate.json and README.md (how to restore). Returns the version dir."""
    vroot = os.path.join(artifact_dir, "versions")
    os.makedirs(vroot, exist_ok=True)
    nums = []
    for d in os.listdir(vroot):
        m = re.match(r"v(\d+)$", d)
        if m:
            nums.append(int(m.group(1)))
    vdir = os.path.join(vroot, "v%03d" % ((max(nums) + 1) if nums else 1))
    os.makedirs(vdir, exist_ok=True)
    with open(os.path.join(vdir, "before.html"), "w", encoding="utf-8") as f:
        f.write(before or "")
    with open(os.path.join(vdir, "after.html"), "w", encoding="utf-8") as f:
        f.write(after or "")
    diff = "\n".join(difflib.unified_diff(
        (before or "").split("\n"), (after or "").split("\n"),
        fromfile="before.html", tofile="after.html", lineterm=""))
    with open(os.path.join(vdir, "diff.patch"), "w", encoding="utf-8") as f:
        f.write(diff)
    info = dict(gate_info or {})
    info["patch_task_id"] = patch_task_id
    info["saved_at"] = datetime.now().isoformat(timespec="seconds")
    info["version"] = os.path.basename(vdir)
    with open(os.path.join(vdir, "gate.json"), "w", encoding="utf-8") as f:
        json.dump(info, f, ensure_ascii=False, indent=2)
    with open(os.path.join(vdir, "README.md"), "w", encoding="utf-8") as f:
        f.write("# version %s (patch task %s)\n\n"
                "- before.html: 適用前のコード\n"
                "- after.html: 適用後のコード（差分ゲートで不合格の場合は候補のまま・未適用）\n"
                "- diff.patch: before→after の unified diff\n"
                "- gate.json: その時点のゲート結果\n\n"
                "## 戻し方\n"
                "このフォルダの before.html を、1つ上のフォルダの index.html と "
                "partial.txt にコピーすれば、このパッチ適用前の状態に戻ります。\n"
                % (os.path.basename(vdir), patch_task_id))
    return vdir


# ---------------------------------------------------------------------------
# Mechanical extraction (EXTRACT), 2026-12-08.
#
# Deterministic refactor, NO AI generation: a contiguous range of lines
# inside one function is moved verbatim (byte for byte) into a new
# function, and the original location keeps a single call line. This was
# added because oversized functions (>1,900 chars) cannot be shown to the
# patch generator in full, so AI-generated splits kept rewriting the
# unseen tail; moving lines mechanically cannot change the moved code.
#
# extract_function(code, source, new_name, start, end, params=()):
#   start/end are 1-based line numbers *inside the source function block*
#   (line 1 is the `function name(...) {` line), same convention as the
#   LINES edits. Returns (new_code, error, info). Safety conditions are
#   checked mechanically and any violation aborts with an error:
#     - the range must be brace-balanced by itself (it may not cut
#       through a block: no partial if/for/while/try bodies);
#     - no `return` or nested `function` in the range (they would change
#       meaning across a function boundary); arrow functions are allowed
#       only when they capture nothing but globals / their own params
#       (enforced by the name-scope check below);
#     - `break`/`continue` in the range only when the loop/switch that
#       encloses them lies completely inside the range;
#     - every name the range uses must be a global (top-level binding or
#       another top-level function), a JS builtin, declared inside the
#       range itself, or passed explicitly via `params` (the caller must
#       list source-function locals/params the range depends on; the
#       generated call passes them by value);
#     - the result must pass verify_extract(): reconstruction of the
#       original function (call line replaced by the new function's body)
#       is byte-identical to the original, and diff_gate() agrees that
#       nothing else changed.
# ---------------------------------------------------------------------------
import re as _re_extract

_JS_KEYWORDS = {
    "break", "case", "catch", "class", "const", "continue", "debugger",
    "default", "delete", "do", "else", "export", "extends", "finally",
    "for", "function", "if", "import", "in", "instanceof", "new", "return",
    "super", "switch", "this", "throw", "try", "typeof", "var", "void",
    "while", "with", "yield", "let", "static", "await", "async", "of",
    "true", "false", "null", "undefined",
}
_JS_BUILTINS = {
    "Math", "JSON", "console", "window", "document", "Image", "Array",
    "Object", "String", "Number", "Boolean", "Promise", "Date", "Error",
    "TypeError", "RangeError", "parseInt", "parseFloat", "isNaN",
    "isFinite", "requestAnimationFrame", "cancelAnimationFrame",
    "setTimeout", "setInterval", "clearTimeout", "clearInterval",
    "localStorage", "navigator", "location", "performance", "alert",
    "NaN", "Infinity", "globalThis", "Reflect", "Symbol", "Map", "Set",
    "WeakMap", "WeakSet", "RegExp", "encodeURIComponent",
    "decodeURIComponent",
}


def _blank_js_noise(text):
    """Replace string/comment contents with spaces, preserving newlines
    and total structure, so token analysis sees code only."""
    out = []
    i, n = 0, len(text)
    state = None  # None | "'" | '"' | '`' | 'line' | 'block'
    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if state is None:
            if ch == "/" and nxt == "/":
                state = "line"; out.append("  "); i += 2; continue
            if ch == "/" and nxt == "*":
                state = "block"; out.append("  "); i += 2; continue
            if ch in ("'", '"', "`"):
                state = ch; out.append(" "); i += 1; continue
            out.append(ch); i += 1; continue
        if state == "line":
            if ch == "\n":
                state = None; out.append("\n")
            else:
                out.append(" ")
            i += 1; continue
        if state == "block":
            if ch == "*" and nxt == "/":
                state = None; out.append("  "); i += 2; continue
            out.append("\n" if ch == "\n" else " "); i += 1; continue
        # inside a string
        if ch == "\\":
            out.append(" ")
            if i + 1 < n:
                out.append("\n" if text[i + 1] == "\n" else " ")
            i += 2; continue
        if ch == state:
            state = None; out.append(" "); i += 1; continue
        out.append("\n" if ch == "\n" else " "); i += 1; continue
    return "".join(out)


def _js_tokens(clean_text):
    """(kind, value, line) tokens from noise-blanked JS text."""
    toks = []
    i, n, line = 0, len(clean_text), 1
    while i < n:
        ch = clean_text[i]
        if ch == "\n":
            line += 1; i += 1; continue
        if ch.isspace():
            i += 1; continue
        if ch.isalpha() or ch in "_$":
            j = i
            while j < n and (clean_text[j].isalnum() or clean_text[j] in "_$"):
                j += 1
            toks.append(("id", clean_text[i:j], line)); i = j; continue
        if ch.isdigit():
            j = i
            while j < n and (clean_text[j].isalnum() or clean_text[j] == "."):
                j += 1
            toks.append(("num", clean_text[i:j], line)); i = j; continue
        if clean_text.startswith("=>", i):
            toks.append(("sym", "=>", line)); i += 2; continue
        toks.append(("sym", ch, line)); i += 1
    return toks


def _declared_in(clean_lines):
    """Names declared with let/const/var or as function names in lines."""
    names = set()
    for ln in clean_lines:
        for m in _re_extract.finditer(
                r"\b(?:let|const|var)\s+([A-Za-z_$][\w$]*)", ln):
            names.add(m.group(1))
        for m in _re_extract.finditer(
                r"\bfunction\s+([A-Za-z_$][\w$]*)\s*\(", ln):
            names.add(m.group(1))
    return names


def verify_extract(before, after, source, new_name):
    """Gate for a mechanical extraction: reconstructing the original
    function from `after` (the call line in `source` replaced by the new
    function's body lines) must reproduce `before` byte for byte, and
    diff_gate must agree nothing else changed. Returns (ok, violations).
    """
    violations = []
    sb = extract_function_spans(before)
    sa = extract_function_spans(after)
    if source not in sb or source not in sa:
        return False, [{"function": source, "kind": "extract_source_missing",
                        "detail": "切り出し元の関数が見つからない"}]
    if new_name not in sa:
        return False, [{"function": new_name, "kind": "extract_new_missing",
                        "detail": "切り出し先の関数が見つからない"}]
    if new_name in sb:
        return False, [{"function": new_name, "kind": "extract_new_existed",
                        "detail": "切り出し先の関数名が既に存在する"}]
    na, nb = sa[new_name]
    new_lines = after[na:nb].split("\n")
    if len(new_lines) < 3 or not new_lines[-1].strip() == "}":
        return False, [{"function": new_name, "kind": "extract_new_shape",
                        "detail": "切り出し先の関数の形が不正"}]
    body = new_lines[1:-1]
    aa, ab = sa[source]
    after_lines = after[aa:ab].split("\n")
    call_pat = _re_extract.compile(
        r"^\s*" + _re_extract.escape(new_name) + r"\s*\(.*\)\s*;\s*$")
    hits = [i for i, ln in enumerate(after_lines) if call_pat.match(ln)]
    if len(hits) != 1:
        return False, [{"function": source, "kind": "extract_call_count",
                        "detail": "呼び出し行がちょうど1行でない（%d行）" % len(hits)}]
    recon = "\n".join(after_lines[:hits[0]] + body + after_lines[hits[0] + 1:])
    orig = before[sb[source][0]:sb[source][1]]
    if recon != orig:
        violations.append({"function": source, "kind": "extract_reconstruct",
                           "detail": "再構成した元の関数が元の本文と一致しない"})
    ok, dv = diff_gate(before, after, [source], split_additions=[new_name])
    if not ok:
        violations.extend(dv)
    return (not violations), violations


def extract_function(code, source, new_name, start, end, params=()):
    """Move lines [start, end] (1-based, inside `source`) verbatim into a
    new function `new_name`, leaving one call line behind.
    Returns (new_code, error, info); on any safety violation new_code is
    None and error explains why."""
    params = list(params or ())
    if not _re_extract.match(r"^[A-Za-z_$][\w$]*$", new_name or ""):
        return None, "invalid new function name: %r" % (new_name,), None
    spans = extract_function_spans(code)
    if source not in spans:
        return None, "source function not found: %s" % source, None
    if new_name in spans:
        return None, "new function name already exists: %s" % new_name, None
    a, b = spans[source]
    block = code[a:b]
    lines = block.split("\n")
    if not lines[-1].strip() == "}":
        return None, "source function end not recognized: %s" % source, None
    if start < 2 or end < start or end > len(lines) - 1:
        return None, ("line range out of bounds: %s %d-%d (function has %d "
                      "lines; body is 2..%d)" % (source, start, end,
                                                 len(lines), len(lines) - 1)), None
    raw_range = lines[start - 1:end]
    clean_lines = _blank_js_noise(block).split("\n")
    clean_range = clean_lines[start - 1:end]

    # (1) brace balance of the range itself (no partial blocks)
    depth = 0
    for ln in clean_range:
        depth += ln.count("{") - ln.count("}")
        if depth < 0:
            return None, ("extract range cuts through a block "
                          "(brace depth goes negative)"), None
    if depth != 0:
        return None, ("extract range is not a complete block "
                      "(brace depth ends at %d)" % depth), None

    # token scan of the whole source function: frames for break/continue,
    # plus forbidden constructs inside the range
    toks = _js_tokens("\n".join(clean_lines))
    frames = []       # every brace frame: {kind, start_line, end_line}
    stack = []
    paren_depth = 0
    recent_ids = []   # identifiers since last { } ; boundary
    events = []       # (word, line, [enclosing frames])
    arrow_params = set()
    for ti, (kind, val, ln) in enumerate(toks):
        if kind == "id":
            if val in ("break", "continue", "return", "function"):
                events.append((val, ln, list(stack)))
            recent_ids.append(val)
            continue
        if val == "=>":
            # Arrow functions are allowed: their parameters are local to
            # the range (added to the declared-in-range set below), and
            # any capture of a source-function local is caught by the
            # name-scope check, since such a name is neither global nor
            # declared inside the range.
            if ti >= 1 and toks[ti - 1][0] == "id":
                arrow_params.add(toks[ti - 1][1])
            elif ti >= 1 and toks[ti - 1][1] == ")":
                depth = 0
                for tj in range(ti - 1, -1, -1):
                    if toks[tj][1] == ")":
                        depth += 1
                    elif toks[tj][1] == "(":
                        depth -= 1
                        if depth == 0:
                            for tk in range(tj + 1, ti - 1):
                                if toks[tk][0] == "id" and toks[tk][1] not in _JS_KEYWORDS:
                                    arrow_params.add(toks[tk][1])
                            break
            recent_ids = []
            continue
        if val == "{":
            hdr = set(recent_ids)
            if hdr & {"for", "while", "switch", "do"}:
                fkind = "loop"
            elif "function" in hdr:
                fkind = "function"
            else:
                fkind = "block"
            fr = {"kind": fkind, "start_line": ln, "end_line": None}
            frames.append(fr)
            stack.append(fr)
            recent_ids = []
            continue
        if val == "}":
            if stack:
                stack.pop()["end_line"] = ln
            recent_ids = []
            continue
        if val == "(":
            paren_depth += 1
            continue
        if val == ")":
            paren_depth = max(0, paren_depth - 1)
            continue
        if val == ";":
            if paren_depth == 0:
                recent_ids = []
            continue
    for word, ln, enclosing in events:
        if not (start <= ln <= end):
            continue
        if word == "return":
            return None, ("extract range contains `return` (line %d of %s); "
                          "it would change meaning across a function boundary"
                          % (ln, source)), None
        if word == "function":
            return None, ("extract range contains a nested function "
                          "definition (line %d of %s)" % (ln, source)), None
        if word in ("break", "continue"):
            loops = [f for f in enclosing if f["kind"] == "loop"]
            if not loops:
                return None, ("%s at line %d of %s has no enclosing loop"
                              % (word, ln, source)), None
            inner = loops[-1]
            if not (start <= (inner["start_line"] or 0) and
                    (inner["end_line"] or 10 ** 9) <= end):
                return None, ("%s at line %d of %s belongs to a loop that "
                              "starts before the extract range; the loop "
                              "must be extracted as a whole"
                              % (word, ln, source)), None

    # (2) name scope: everything the range uses must be global, builtin,
    # declared inside the range, or passed via params
    sig = lines[0]
    m = _re_extract.search(r"\(([^)]*)\)", sig)
    src_params = set()
    if m:
        for tok in m.group(1).split(","):
            tok = tok.strip()
            if _re_extract.match(r"^[A-Za-z_$][\w$]*$", tok):
                src_params.add(tok)
    declared_range = _declared_in(clean_range) | arrow_params
    declared_elsewhere = _declared_in(
        clean_lines[:start - 1] + clean_lines[end:]) | src_params
    outside_text = _outside_text(code, spans)
    globals_ = set(spans) | _declared_in(
        _blank_js_noise(outside_text).split("\n"))
    rtoks = _js_tokens("\n".join(clean_range))
    used = set()
    prev = None
    for i, (kind, val, ln) in enumerate(rtoks):
        if kind == "id":
            nxt = rtoks[i + 1][1] if i + 1 < len(rtoks) else None
            if prev == ".":
                pass                      # property access
            elif nxt == ":":
                pass                      # object key / label
            elif val in _JS_KEYWORDS:
                pass
            else:
                used.add(val)
        prev = val
    unknown = sorted(u for u in used
                     if u not in declared_range and u not in globals_
                     and u not in _JS_BUILTINS and u not in params)
    needs_param = sorted(u for u in unknown if u in declared_elsewhere)
    if needs_param:
        return None, ("extract range uses name(s) local to %s: %s; pass "
                      "them via params" % (source, ", ".join(needs_param))), None
    if unknown:
        return None, ("extract range uses unresolved name(s): %s"
                      % ", ".join(unknown)), None

    # (3) build: verbatim body, one call line at the range's indentation
    indent = _re_extract.match(r"\s*", raw_range[0]).group(0)
    call_line = "%s%s(%s);" % (indent, new_name, ", ".join(params))
    new_source_lines = lines[:start - 1] + [call_line] + lines[end:]
    new_source = "\n".join(new_source_lines)
    new_fn = "\n".join(
        ["function %s(%s) {" % (new_name, ", ".join(params))]
        + raw_range + ["}"])
    new_code = code[:a] + new_source + code[b:]
    spans2 = extract_function_spans(new_code)
    if source not in spans2:
        return None, "internal: source function lost during extract", None
    ins_at = spans2[source][1]
    new_code = new_code[:ins_at] + "\n" + new_fn + new_code[ins_at:]

    # (4) gate: reconstruction + diff gate must both agree
    ok, violations = verify_extract(code, new_code, source, new_name)
    if not ok:
        return None, ("extract gate failed: %s" % violations), None
    info = {"source": source, "new_function": new_name,
            "start": start, "end": end, "params": params,
            "moved_lines": list(raw_range), "call_line": call_line}
    return new_code, None, info
