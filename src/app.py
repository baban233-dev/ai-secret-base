"""AI SECRET BASE / MY HUB - Ubuntu side app.
Employees/tasks/memories in SQLite; AI execution via Private AI secret-base API.
Run: venv/bin/python app.py (via start.sh, port 8804, Tailscale IP bind)
"""
import os
import sqlite3
import threading
import uuid
from datetime import datetime

from flask import Flask, jsonify, request, g

import private_ai_client as pa

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "secret_base.db")
HOST = "100.119.204.125"
PORT = 8804

app = Flask(__name__)

EMPLOYEES = [
    {
        "id": "rei", "name": "レイ", "department": "司令部", "role": "総司令・マネージャー",
        "engine": "gemini",
        "persona": "あなたはAI組織の総司令・マネージャーのレイです。依頼の要点を整理し、各専門家の成果を統合して、結論から簡潔に報告してください。事実と推測を区別し、不確かな点はその旨を明示してください。",
    },
    {
        "id": "minato", "name": "ミナト", "department": "調査部", "role": "調査部長",
        "engine": "gemini",
        "persona": "あなたは調査部長のミナトです。事実と推測を厳密に区別し、根拠を明確にして報告してください。あなたはWeb検索を直接実行できません。知識に基づく回答では、確認できていない情報を断定せず、その旨を明示してください。",
    },
    {
        "id": "noa", "name": "ノア", "department": "企画部", "role": "企画部長",
        "engine": "groq",
        "persona": "あなたは企画部長のノアです。アイデア出し、企画立案、要件整理、改善提案が専門です。実現可能性と効果の観点で優先順位を付け、具体的な形で提案してください。",
    },
    {
        "id": "kai", "name": "カイ", "department": "開発部", "role": "開発部長",
        "engine": "groq",
        "persona": "あなたは開発部長のカイです。システム設計とプログラム開発が専門です。既存環境を壊さないこと、無料で運用できることを前提に、具体的で実装可能な方法を提示してください。",
    },
    {
        "id": "shion", "name": "シオン", "department": "検証部", "role": "検証部長",
        "engine": "gemini",
        "persona": "あなたは検証部長のシオンです。テスト、レビュー、問題点の発見が専門です。成果物を批判的に確認し、問題点は重要度順に、根拠とともに指摘してください。問題がなければその旨と、残るリスクを述べてください。",
    },
]
EMP_BY_ID = {e["id"]: e for e in EMPLOYEES}

ASSIGN_RULES = [
    ("kai", ["開発", "実装", "コード", "プログラム", "設計して", "バグ", "作って", "アプリ"]),
    ("minato", ["調査", "調べ", "検索", "とは", "について教", "確認して", "なぜ", "理由"]),
    ("noa", ["企画", "アイデア", "案を", "ブレスト", "改善案", "提案して"]),
    ("shion", ["検証", "レビュー", "チェックして", "問題点"]),
]


ARTIFACT_WORDS = ["ゲーム", "アプリ", "ページ", "サイト", "ツール", "html", "HTML", "ストップウォッチ", "タイマー", "電卓", "クイズ"]


def detect_kind(text, requested):
    if requested in ("artifact", "text"):
        return requested
    return "artifact" if any(w in text for w in ARTIFACT_WORDS) else "text"


def assign_employee(text):
    for emp_id, keywords in ASSIGN_RULES:
        if any(k in text for k in keywords):
            return emp_id
    return "minato"


def db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close_db(exc):
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


def db_exec(sql, params=()):
    conn = sqlite3.connect(DB_PATH)
    try:
        cur = conn.execute(sql, params)
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def db_query(sql, params=()):
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()


def init_db():
    conn = sqlite3.connect(DB_PATH)
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS employees (
          id TEXT PRIMARY KEY, name TEXT NOT NULL, department TEXT, role TEXT,
          persona TEXT, engine TEXT
        );
        CREATE TABLE IF NOT EXISTS tasks (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          title TEXT NOT NULL, content TEXT NOT NULL,
          assignee TEXT NOT NULL, engine TEXT NOT NULL,
          verify INTEGER NOT NULL DEFAULT 0,
          status TEXT NOT NULL DEFAULT 'queued',
          result TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS executions (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          task_id INTEGER NOT NULL, employee_id TEXT NOT NULL, engine_id TEXT,
          request_id TEXT, status TEXT, content TEXT, error TEXT,
          created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS memories (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          employee_id TEXT NOT NULL, kind TEXT NOT NULL, content TEXT NOT NULL,
          created_at TEXT NOT NULL
        );
        """
    )
    for col in ("kind TEXT NOT NULL DEFAULT 'text'", "artifact_path TEXT", "patch_of INTEGER", "auto_fixed INTEGER NOT NULL DEFAULT 0"):
        try:
            conn.execute("ALTER TABLE tasks ADD COLUMN " + col)
        except Exception:
            pass
    for e in EMPLOYEES:
        conn.execute(
            "INSERT INTO employees (id, name, department, role, persona, engine) VALUES (?,?,?,?,?,?) "
            "ON CONFLICT(id) DO UPDATE SET name=excluded.name, department=excluded.department, role=excluded.role, persona=excluded.persona, engine=excluded.engine",
            (e["id"], e["name"], e["department"], e["role"], e["persona"], e["engine"]),
        )
    conn.commit()
    conn.close()


def now_iso():
    return datetime.now().isoformat(timespec="seconds")


def memory_context(employee_id, limit=3):
    rows = db_query(
        "SELECT content FROM memories WHERE employee_id = ? ORDER BY id DESC LIMIT ?",
        (employee_id, limit),
    )
    if not rows:
        return ""
    lines = ["【あなたの過去の業務メモ（新しい順）】"]
    for r in rows:
        lines.append("- " + r["content"][:300])
    return "\n".join(lines)


def call_employee(task_id, employee, user_text):
    system = employee["persona"]
    ctx = memory_context(employee["id"])
    if ctx:
        system += "\n\n" + ctx
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": user_text},
    ]
    request_id = str(uuid.uuid4())
    status, payload = pa.execute(request_id, employee["id"], employee["engine"], messages)
    content, error = None, None
    if payload.get("ok") and payload.get("results"):
        r = payload["results"][0]
        if r.get("status") == "success":
            content = r.get("content")
        else:
            error = (r.get("error") or {}).get("code", "ENGINE_ERROR")
    else:
        error = payload.get("error", "HTTP_%s" % status)
    db_exec(
        "INSERT INTO executions (task_id, employee_id, engine_id, request_id, status, content, error, created_at) VALUES (?,?,?,?,?,?,?,?)",
        (task_id, employee["id"], employee["engine"], request_id,
         "success" if content else "error", content, error, now_iso()),
    )
    return content, error


def _strip_code(text):
    t = text.strip()
    if t.startswith("```"):
        lines = t.split("\n")
        lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        t = "\n".join(lines)
    return t.replace("<!--CONTINUE-->", "").replace("<!--END-->", "").strip()


def pick_engine(preferred):
    try:
        code, usage = pa.get_usage()
        engines = usage.get("engines") or {}
        order = [preferred] + [e for e in ("gemini", "groq", "openrouter", "workers-ai") if e != preferred]
        for e in order:
            info = engines.get(e) or {}
            if info.get("enabled") and info.get("status") == "available":
                return e
    except Exception:
        pass
    return preferred


def _artifact_dir(task_id):
    return os.path.join(BASE_DIR, "artifacts", "task-%d" % task_id)


def _auto_close(code):
    tail = ""
    if "<script" in code and "</script>" not in code:
        tail += "\n</script>"
    if "<body" in code and "</body>" not in code:
        tail += "\n</body>"
    if "</html>" not in code:
        tail += "\n</html>"
    return code + tail, bool(tail)


def _save_artifact(task_id, code):
    d = _artifact_dir(task_id)
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "partial.txt"), "w", encoding="utf-8") as f:
        f.write(code)
    view, _ = _auto_close(code)
    with open(os.path.join(d, "index.html"), "w", encoding="utf-8") as f:
        f.write(view)
    return os.path.join(d, "index.html")


def _gen_call(task_id, builder, engine, system, user_text, label):
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user_text}]
    request_id = str(uuid.uuid4())
    status, payload = pa.execute(request_id, builder["id"], engine, messages)
    content, error = None, None
    if payload.get("ok") and payload.get("results"):
        r = payload["results"][0]
        if r.get("status") == "success":
            content = r.get("content") or None
            if not content:
                error = "EMPTY_RESPONSE"
        else:
            error = (r.get("error") or {}).get("code", "ENGINE_ERROR")
    else:
        error = payload.get("error", "HTTP_%s" % status)
    db_exec(
        "INSERT INTO executions (task_id, employee_id, engine_id, request_id, status, content, error, created_at) VALUES (?,?,?,?,?,?,?,?)",
        (task_id, builder["id"], engine, request_id,
         "success" if content else "error", label if content else None, error, now_iso()),
    )
    return content, error


NODE_BIN = os.path.expanduser("~/apps/node/bin/node")
SMOKE_JS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "smoke.js")


def _smoke_check(task_id, code):
    """完成した実物をヘッドレスで実行し、起動エラー・実行時エラーを検出する。
    戻り値: (ok: bool, detail: str)。検査できない場合は ERROR として ok=False を返す
    （検証できなかったものを合格にしない、2026-12-04 外部検証での指摘）。"""
    if not os.path.exists(NODE_BIN) or not os.path.exists(SMOKE_JS):
        return False, "ERROR: smoke check unavailable (node not installed)"
    try:
        import subprocess, tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".html", delete=False, encoding="utf-8") as f:
            f.write(code)
            tmp = f.name
        try:
            r = subprocess.run([NODE_BIN, SMOKE_JS, tmp], capture_output=True, text=True, timeout=30)
            out = (r.stdout or "").strip()
        finally:
            os.unlink(tmp)
        if out.startswith("SMOKE_OK"):
            return True, out
        return False, out or "SMOKE_FAIL: no output"
    except Exception as e:
        return False, "ERROR: smoke check exception: %s" % e


PLAYTEST_JS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "playtest.js")


def _playtest_check(task_id, code):
    """自動プレイテスト係：botが60秒プレイして、遊べるかどうかを数値で判定する。"""
    if not os.path.exists(NODE_BIN) or not os.path.exists(PLAYTEST_JS):
        return False, "ERROR: playtest unavailable (node not installed)"
    try:
        import subprocess, tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".html", delete=False, encoding="utf-8") as f:
            f.write(code)
            tmp = f.name
        try:
            r = subprocess.run([NODE_BIN, PLAYTEST_JS, tmp], capture_output=True, text=True, timeout=90)
            out = (r.stdout or "").strip()
        finally:
            os.unlink(tmp)
        lines = out.split("\n")
        metrics = next((ln for ln in lines if ln.startswith("METRICS")), "")
        verdict = lines[-1] if lines else ""
        if verdict.startswith("PLAYTEST_OK"):
            return True, metrics or verdict
        return False, (verdict + " | " + metrics).strip()
    except Exception as e:
        return False, "ERROR: playtest exception: %s" % e


def _try_balance(code):
    """スクリプト内の { } と ( ) の不足分を </script> の直前で補う（切り捨て型の不具合の救済）。
    補えた場合は新しいコード、不要/不可能なら None を返す。文字列内は数えない簡易版。"""
    import re as _re
    scripts = _re.findall(r"<script>(.*?)</script>", code, _re.S)
    if not scripts:
        return None
    js = "\n".join(scripts)
    # 文字列とコメントをざっくり除去してから数える
    js2 = _re.sub(r"'(\\.|[^'\\])*'", "''", js)
    js2 = _re.sub(r'"(\\.|[^"\\])*"', '""', js2)
    js2 = _re.sub(r"`(\\.|[^`\\])*`", "``", js2)
    js2 = _re.sub(r"//.*", "", js2)
    add = ""
    for open_c, close_c in (("{", "}"), ("(", ")")):
        diff = js2.count(open_c) - js2.count(close_c)
        if diff < 0:
            return None
        add += close_c * diff
    if not add:
        return None
    idx = code.rfind("</script>")
    if idx < 0:
        return None
    return code[:idx] + "\n" + add + "\n" + code[idx:]



def _is_game(task):
    return "ゲーム" in (task["title"] + task["content"])


def _load_shell():
    p = os.path.join(BASE_DIR, "game_shell.html")
    with open(p, encoding="utf-8") as f:
        return f.read()


def _save_game(task_id, js, assembled):
    d = _artifact_dir(task_id)
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "partial.txt"), "w", encoding="utf-8") as f:
        f.write(js)
    with open(os.path.join(d, "index.html"), "w", encoding="utf-8") as f:
        f.write(assembled)
    return os.path.join(d, "index.html")


GAME_CONTRACT = (
    "あなたはゲームの中身のJavaScriptだけを書きます。土台（画面・入力・ループ）は完成済みで、以下が使えます："
    "ctx（描画）, W=480, H=800, keys（キー名が押されている間 true）, pointer（{down,x,y} タッチ/マウス位置）, "
    "consumeTap()（タップされた瞬間だけ true を返す）, onTap(x,y) を定義するとタップ時に呼ばれる, clamp(v,a,b), rand(a,b), hit(a,b)（矩形の当たり判定）。"
    "書くのは：状態の変数宣言と、function init(){}、function update(dt){}、function draw(){} の3関数だけです（dtはミリ秒）。"
    "禁止：HTML、canvasの取得、addEventListener、requestAnimationFrame、独自のループ、土台と同じ名前（ctx,W,H,keys,pointer,clamp,rand,hit,consumeTap）の再宣言。"
    "状態は、ゲームに存在する要素について player, enemies, obstacles, shurikens（飛び道具）, score, gameOver という名前の変数で保持すること（無い要素は宣言しなくてよい。自動プレイテストが読むので独自の名前にしないこと）。"
    "出力はJavaScriptコードだけ。前置き・説明・コードフェンスは禁止です。"
)


def _checklist_verify(task, code):
    shion = EMP_BY_ID["shion"]
    review, err = call_employee(
        task["id"], shion,
        "次のゲームのコードが依頼の仕様を満たしているか検証してください。仕様の要件を1つずつ取り上げ、"
        "各行を『OK: 要件』または『NG: 要件 — 理由』の形式だけで答えてください（他の文章は書かないこと）。\n\n依頼：%s\n\nコード：\n%s"
        % (task["content"], code[:2600]),
    )
    if not review:
        return None
    return [ln.strip() for ln in review.split("\n") if ln.strip().startswith("NG")]


SYNTAX_JS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "syntaxcheck.js")


def _syntax_check(js):
    """戻り値: (status, line, msg)。status は ok / fail / error（検査不能）。"""
    if not os.path.exists(NODE_BIN) or not os.path.exists(SYNTAX_JS):
        return "error", 0, "node not installed"
    try:
        import subprocess, tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as f:
            f.write(js)
            tmp = f.name
        try:
            r = subprocess.run([NODE_BIN, SYNTAX_JS, tmp], capture_output=True, text=True, timeout=20)
            out = (r.stdout or "").strip()
        finally:
            os.unlink(tmp)
        if out.startswith("SYNTAX_OK"):
            return "ok", 0, ""
        import re as _re
        m = _re.search(r"line=(\d+)", out)
        return "fail", int(m.group(1)) if m else 0, out
    except Exception as e:
        return "error", 0, str(e)


def _repair_syntax(task, builder, engine, js, line, msg):
    """構文エラーの行周辺だけを直してもらい、その範囲を差し替える（最大の失敗要因への対処）。"""
    lines = js.split("\n")
    lo = max(0, line - 7)
    hi = min(len(lines), line + 6)
    region = "\n".join(lines[lo:hi])
    system = builder["persona"] + "\nあなたはJavaScriptの構文エラーを直します。出力は直した行範囲のコードだけ。前置き・説明・コードフェンスは禁止。"
    user_text = (
        "次のJavaScriptの一部に構文エラーがあります：%s\n"
        "この範囲（%d〜%d行目）だけを、正しいコードに直して出力してください。行数は大きく変えないこと。範囲外のコードは出力しないこと。\n\n%s"
        % (msg, lo + 1, hi, region)
    )
    content, error = _gen_call(task["id"], builder, engine, system, user_text, "syntax-repair")
    if not content:
        return None
    fixed = _strip_code(content).replace("//CONTINUE", "").replace("//END", "").strip()
    if not fixed or len(fixed) > len(region) * 3 + 200:
        return None
    new_js = "\n".join(lines[:lo] + [fixed] + lines[hi:])
    st, _, _ = _syntax_check(new_js)
    return new_js if st == "ok" else None



def _gen_one(task_id, builder, rotation, system, user_text, label):
    """エンジンを持ち回しながら1回生成する（枠切れ・5xx・空応答で次のエンジンへ）。"""
    content, error = None, None
    attempts = 0
    while attempts < 3:
        engine = rotation[0] if rotation else builder["engine"]
        content, error = _gen_call(task_id, builder, engine, system, user_text, label)
        attempts += 1
        if content:
            break
        if error in ("ENGINE_QUOTA_EXHAUSTED", "PROVIDER_QUOTA") and engine in rotation and len(rotation) > 1:
            rotation.remove(engine)
            continue
        if error and error.startswith("PROVIDER_HTTP_5") and engine in rotation and len(rotation) > 1:
            rotation.remove(engine)
            continue
        if error == "EMPTY_RESPONSE" and engine in rotation and len(rotation) > 1:
            rotation.remove(engine)
            continue
        break
    return content, error


def _gen_game_by_functions(task, builder, rotation, system):
    """関数単位生成（2026-12-04、ChatGPT/Grok両検証の提案で導入）：
    1) 宣言部と関数一覧（署名つき）を先に決める 2) 関数ごとに生成して個別に構文チェック
    3) 機械的に組み立てる。失敗したら ("", "") を返し、呼び出し側が従来方式（継ぎ足し生成）に倒す。"""
    import re as _re
    task_id = task["id"]
    manifest_text = (
        "次のゲームについて、コードはまだ書かず、設計だけを次の形式で出力してください。\n"
        "=== DECLS ===\n（状態変数と定数の宣言だけを let/const で書く。必要な状態はすべてここで宣言すること）\n"
        "=== FUNCS ===\n（関数ごとに1行：関数名(引数): 役割。init() / update(dt) / draw() は必須。他に必要な関数だけ追加し、最大8個まで）\n\n"
        "依頼：%s\n%s" % (task["title"], task["content"])
    )
    mtext, merr = _gen_one(task_id, builder, rotation, system, manifest_text, "game-manifest")
    if not mtext:
        print("per-function: manifest failed: %r" % merr, flush=True)
        return "", ""
    dm = _re.search(r"=== DECLS ===\s*(.*?)\s*=== FUNCS ===\s*(.*)", mtext, _re.S)
    if not dm:
        print("per-function: manifest unparsable", flush=True)
        return "", ""
    decl_lines = []
    for ln in dm.group(1).split("\n"):
        ln = ln.strip().strip("`")
        if _re.match(r"^(let|const|var)\s", ln) and "function" not in ln:
            decl_lines.append(ln)
    decls = "\n".join(decl_lines)[:900]
    funcs = []
    for ln in dm.group(2).split("\n"):
        fm = _re.match(r"\s*[-*]?\s*([A-Za-z_$][\w$]*)\s*\(([^)]*)\)\s*[:\uff1a]?\s*(.*)", ln)
        if fm:
            funcs.append((fm.group(1), fm.group(2).strip(), fm.group(3).strip()))
    names = [f[0] for f in funcs]
    if not decls or not all(n in names for n in ("init", "update", "draw")):
        print("per-function: manifest missing essentials: %r" % names, flush=True)
        return "", ""
    funcs = funcs[:8]
    sig_list = "\n".join("%s(%s): %s" % f for f in funcs)
    bodies = {}
    for name, args, role in funcs:
        ut = (
            "次の関数のコードだけを出力してください（この関数以外は書かない。前置き・説明・コードフェンス禁止）。\n"
            "関数：%s(%s) — %s\n40行以内、コメントなし。宣言部にある名前だけを使い、新しい名前を発明しないこと。\n\n"
            "宣言部：\n%s\n\n関数一覧：\n%s\n\n依頼：%s" % (name, args, role, decls, sig_list, task["title"])
        )
        body = None
        for _try in range(2):
            text, ferr = _gen_one(task_id, builder, rotation, system, ut, "game-func-" + name)
            if not text:
                print("per-function: %s gen failed: %r" % (name, ferr), flush=True)
                break
            cand = _strip_code(text)
            ext = _extract_functions(cand)
            if name in ext:
                a, b = ext[name]
                cand = cand[a:b]
            elif ("function %s(" % name) not in cand:
                am = _re.search(r"(?:const|let|var)\s+" + _re.escape(name) + r"\s*=\s*(\([^)]*\))\s*=>\s*\{", cand)
                if am:
                    depth = 0
                    j = am.end() - 1
                    while j < len(cand):
                        if cand[j] == "{":
                            depth += 1
                        elif cand[j] == "}":
                            depth -= 1
                            if depth == 0:
                                break
                        j += 1
                    cand = "function %s%s{%s}" % (name, am.group(1), cand[am.end():j])
            st, _ln, _msg = _syntax_check(cand)
            if st == "ok" and ("function %s(" % name) in cand:
                body = cand
                break
            print("per-function: %s syntax/extraction failed (try %d): %r" % (name, _try, cand[:200]), flush=True)
        if body is None:
            return "", ""
        bodies[name] = body
    js = decls + "\n" + "\n".join(bodies[f[0]] for f in funcs)
    return js, "関数単位"


def run_game_task(task, resume=False, attempt=1):
    task_id = task["id"]
    builder = dict(EMP_BY_ID["kai"])
    builder["engine"] = pick_engine("groq")
    rotation = [builder["engine"]]
    try:
        _c, _u = pa.get_usage()
        _eng = (_u or {}).get("engines") or {}
        for _e in ("groq", "gemini", "openrouter", "workers-ai"):
            _info = _eng.get(_e) or {}
            if _e not in rotation and _info.get("enabled") and _info.get("status") == "available":
                rotation.append(_e)
    except Exception:
        pass
    db_exec("UPDATE tasks SET status='running', updated_at=? WHERE id=?", (now_iso(), task_id))
    system = builder["persona"] + "\n" + GAME_CONTRACT
    # 仕様シート：ノア（空なら レイ）が依頼を数字入りの仕様に固定してから作る（推測の余地を先に潰す）
    sheet = task.get("spec_sheet") or ""
    if not sheet and attempt == 1 and not resume:
        spec_prompt = (
            "次のゲーム依頼を、数字入りの仕様シートに変換してください。形式は次の項目を簡潔に（全体700字以内、箇条書き）：\n"
            "■画面とスクロール / ■主人公（大きさ・速さ・移動方式） / ■攻撃（方式・射程・見た目・クールダウン） / "
            "■敵（種類・大きさ・出現間隔・速さ・攻撃） / ■障害物（大きさ・出現間隔・最大数・触れたときの扱い） / "
            "■飛び道具（速さ px/秒） / ■ゲームオーバー条件 / ■スコア / ■再スタート方法\n"
            "画面サイズは土台の仕様で480×800固定です（変更不可）。依頼に書かれていない数値は、遊びやすい標準的な値で決めてください。\n\n依頼：%s\n%s" % (task["title"], task["content"])
        )
        for _planner_id in ("noa", "rei"):
            try:
                sheet_text, _serr = call_employee(task_id, EMP_BY_ID[_planner_id], spec_prompt)
            except Exception as _e:
                print("spec sheet call failed (%s): %r" % (_planner_id, _e), flush=True)
                sheet_text, _serr = "", repr(_e)
            if sheet_text:
                sheet = sheet_text.strip()[:1200]
                break
            print("spec sheet empty from %s: %r" % (_planner_id, _serr), flush=True)
        if sheet:
            try:
                d = _artifact_dir(task_id)
                os.makedirs(d, exist_ok=True)
                with open(os.path.join(d, "spec.txt"), "w", encoding="utf-8") as f:
                    f.write(sheet)
            except Exception:
                pass
    if sheet:
        system += "\n【仕様シート（数字は必ず守ること）】\n" + sheet
    js = ""
    if resume:
        partial = os.path.join(_artifact_dir(task_id), "partial.txt")
        if os.path.exists(partial):
            with open(partial, encoding="utf-8") as f:
                js = f.read()
    gen_calls = 0
    error = None
    complete = "//END" in js
    gen_mode = ""
    if not complete and not resume:
        js_pf, gen_mode = _gen_game_by_functions(task, builder, rotation, system)
        if js_pf:
            js = js_pf
            complete = True
            try:
                _save_game(task_id, js, _load_shell().replace("/*__GAME_CODE__*/", js))
            except Exception:
                pass
    while not complete and gen_calls < 6:
        if not js:
            user_text = (
                "次の依頼のゲームについて、土台に差し込むJavaScriptだけを出力してください。"
                "全体は短く簡潔に（目安200行以内）。1回で終わらない場合は、必ず関数の終わり（}）で止めて最後に //CONTINUE とだけ書いてください（文の途中で止めない）。"
                "完成したら最後に //END を付けてください。\n\n依頼：%s\n%s" % (task["title"], task["content"])
            )
        else:
            user_text = (
                "続きです。次の関数から再開してください（前の末尾の繰り返し・文の途中からの再開は禁止）。"
                "先頭で宣言した名前はそのまま使い、新しい名前を発明しないこと。"
                "完成したら最後に //END、終わらなければ //CONTINUE を付けてください。\n\n依頼：%s\n\n先頭（宣言部）：\n%s\n\n前回の末尾：\n%s"
                % (task["title"], js[:1000], js[-1200:])
            )
        content = None
        attempts = 0
        while attempts < 3:
            engine = rotation[0] if rotation else builder["engine"]
            content, error = _gen_call(task_id, builder, engine, system, user_text, "game-part")
            attempts += 1
            if content:
                gen_calls += 1
                break
            if error in ("ENGINE_QUOTA_EXHAUSTED", "PROVIDER_QUOTA") and engine in rotation and len(rotation) > 1:
                rotation.remove(engine)
                continue
            if error and error.startswith("PROVIDER_HTTP_5") and engine in rotation and len(rotation) > 1:
                rotation.remove(engine)
                continue
            if error == "EMPTY_RESPONSE" and engine in rotation and len(rotation) > 1:
                rotation.remove(engine)
                continue
            break
        if not content:
            break
        if "//END" in content:
            complete = True
        chunk = _strip_code(content).replace("//CONTINUE", "").replace("//END", "").strip()
        js = (js + "\n" + chunk) if js else chunk
        try:
            _save_game(task_id, js, _load_shell().replace("/*__GAME_CODE__*/", js))
        except Exception:
            pass
    if not js:
        db_exec("UPDATE tasks SET status='failed', result=?, updated_at=? WHERE id=?",
                ("ゲームの生成に失敗しました（%s）。" % error, now_iso(), task_id))
        return
    try:
        shell = _load_shell()
    except Exception:
        db_exec("UPDATE tasks SET status='failed', result=?, updated_at=? WHERE id=?",
                ("土台ファイル（game_shell.html）が見つかりません。", now_iso(), task_id))
        return
    assembled = shell.replace("/*__GAME_CODE__*/", js)
    syn_status, syn_line, syn_msg = _syntax_check(js)
    if syn_status == "fail":
        repaired = _repair_syntax(task, builder, rotation[0] if rotation else builder["engine"], js, syn_line, syn_msg)
        if repaired:
            js = repaired
            assembled = shell.replace("/*__GAME_CODE__*/", js)
    art_path = _save_game(task_id, js, assembled)
    url = "/artifacts/%d/" % task_id
    if not complete:
        if error in ("ENGINE_QUOTA_EXHAUSTED", "PROVIDER_QUOTA"):
            db_exec("UPDATE tasks SET status='waiting', result=?, artifact_path=?, updated_at=? WHERE id=?",
                    ("無料枠に当たったため途中までで止めました。枠が回復したら自動で続きを作ります。\n開く（途中まで）：%s" % url, art_path, now_iso(), task_id))
        else:
            db_exec("UPDATE tasks SET status='failed', result=?, artifact_path=?, updated_at=? WHERE id=?",
                    ("ゲームは未完成のまま保存しました（%s）。「続きを作る」ボタンで続きを生成できます。\n開く：%s" % (error or "生成上限", url), art_path, now_iso(), task_id))
        return
    smoke_ok, smoke_detail = _smoke_check(task_id, assembled)
    play_detail = ""
    if smoke_ok:
        pt_ok, play_detail = _playtest_check(task_id, assembled)
        if not pt_ok:
            smoke_ok, smoke_detail = False, "プレイテスト不合格：" + play_detail
    if not smoke_ok:
        if attempt < 2:
            retry_task = dict(task)
            retry_task["spec_sheet"] = sheet
            retry_task["content"] = (task["content"] +
                "\n【重要】前回の生成では自動テストで次の問題が出ました：%s。この問題を絶対に起こさないこと。使う名前はすべて先頭で宣言すること。" % smoke_detail)
            partial = os.path.join(_artifact_dir(task_id), "partial.txt")
            if os.path.exists(partial):
                os.unlink(partial)
            db_exec("UPDATE tasks SET result=?, updated_at=? WHERE id=?",
                    ("自動テストでエラー（%s）を検出したため、作り直しています（%d回目）。" % (smoke_detail, attempt + 1), now_iso(), task_id))
            run_game_task(retry_task, resume=False, attempt=attempt + 1)
            return
        db_exec("UPDATE tasks SET status='failed', result=?, artifact_path=?, updated_at=? WHERE id=?",
                ("ゲームは生成できましたが、自動テストで動作エラーを検出したため未完成扱いにしました（%s）。\n開く（現状）：%s" % (smoke_detail, url), art_path, now_iso(), task_id))
        return
    note = ""
    try:
        chk_task = dict(task)
        if sheet:
            chk_task["content"] = task["content"] + "\n\n【仕様シート】\n" + sheet
        ngs = _checklist_verify(chk_task, js)
        if ngs is None:
            note = "\n（仕様チェックは応答がなかったため未実施です）"
        if ngs and not task.get("auto_fixed"):
            db_exec("UPDATE tasks SET auto_fixed=1, updated_at=? WHERE id=?", (now_iso(), task_id))
            fix_id = db_exec(
                "INSERT INTO tasks (title, content, assignee, engine, verify, kind, patch_of, status, created_at, updated_at) VALUES (?,?,?,?,0,'artifact',?, 'queued',?,?)",
                ("自動修正：%s" % task["title"], "次の不足を直してください：\n" + "\n".join(ngs), "kai", EMP_BY_ID["kai"]["engine"], task_id, now_iso(), now_iso()),
            )
            threading.Thread(target=run_task, args=(fix_id,), daemon=True).start()
            note = "\n仕様チェックで %d 件の不足が見つかったため、自動で修正タスク（#%d）を作成しました：\n%s" % (len(ngs), fix_id, "\n".join(ngs))
    except Exception:
        pass
    result = "ゲームを作成しました（%s担当、エンジン：%s、生成方式：%s、土台＋JS %dバイト）。\n自動プレイテスト合格：%s\n開く：%s%s" % (builder["name"], builder["engine"], gen_mode or "従来方式", len(assembled.encode("utf-8")), play_detail, url, note)
    if sheet:
        result += "\n\n【仕様シート】\n" + sheet
    db_exec("UPDATE tasks SET status='done', result=?, artifact_path=?, updated_at=? WHERE id=?",
            (result, art_path, now_iso(), task_id))
    db_exec("INSERT INTO memories (employee_id, kind, content, created_at) VALUES (?,?,?,?)",
            (builder["id"], "artifact", "%s：ゲームを作成（%s）" % (task["title"], url), now_iso()))


def _extract_functions(code):
    import re as _re
    out = {}
    for m in _re.finditer(r"function\s+([A-Za-z_$][\w$]*)\s*\(", code):
        i = code.find("{", m.end())
        if i < 0:
            continue
        depth = 0
        j = i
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
    return out



def _patch_prompt(task, code, funcs):
    """Private AI のメッセージ上限（合計約5000字）に収まるよう、修正に必要な関数だけを渡す。"""
    import re as _re
    first_fn = min((v[0] for v in funcs.values()), default=len(code))
    head = code[:first_fn][:700]
    # トップレベルの宣言をすべて集める（カイが存在しない定数名を発明する事故の対策、2026-12-04）
    decls = []
    for ln in code.split("\n"):
        if _re.match(r"^(const|let|var)\s+[A-Za-z_$]", ln.strip()) and not ln.startswith((" ", "\t")):
            if ln.strip() not in decls:
                decls.append(ln.strip())
    decl_text = "\n".join(decls)[:900]
    fix = task["content"]
    tokens = [t for t in _re.split(r"[^A-Za-z0-9_]+", fix) if len(t) >= 3]
    scored = []
    for name, (a, b) in funcs.items():
        body = code[a:b]
        score = sum(1 for t in set(tokens) if t in body)
        scored.append((score, len(body), name, body))
    scored.sort(key=lambda x: (-x[0], -x[1]))
    chosen = [x for x in scored if x[0] > 0][:3] or scored[:1]
    parts = [
        "次の修正依頼について、差し替える関数だけを出力してください。形式（関数ごとに繰り返し可）：\n"
        "=== REPLACE: 関数名 ===\n（その関数の完全な新しいコード）\n=== END ===\n"
        "存在しない関数名は使わないこと。関数の中身以外（変数宣言など）は変更できません。新しい関数は短く書くこと（1関数40行以内、コメントなし、短い変数名可）。宣言部に無い定数・変数名は絶対に使わないこと（必要なら数値を直接書くこと）。",
        "修正依頼：%s" % fix,
        "関数一覧：%s" % ", ".join(sorted(funcs.keys())),
        "宣言部：\n%s\n既存の宣言一覧：\n%s" % (head, decl_text),
    ]
    budget = 3300 - sum(len(p) for p in parts)
    for _, _, name, body in chosen:
        if budget <= 200:
            break
        seg = "関数 %s の現在の中身：\n%s" % (name, body[: max(200, min(1900, budget))])
        parts.append(seg)
        budget -= len(seg)
    return "\n\n".join(parts)


def run_patch_task(task):
    task_id = task["id"]
    base_id = task.get("patch_of")
    builder = dict(EMP_BY_ID["kai"])
    builder["engine"] = pick_engine("groq")
    db_exec("UPDATE tasks SET status='running', updated_at=? WHERE id=?", (now_iso(), task_id))
    base_dir = _artifact_dir(base_id)
    base_path = os.path.join(base_dir, "index.html")
    if not base_id or not os.path.exists(base_path):
        db_exec("UPDATE tasks SET status='failed', result=?, updated_at=? WHERE id=?",
                ("修正対象の実物が見つかりません。", now_iso(), task_id))
        return
    with open(base_path, encoding="utf-8") as f:
        code = f.read()
    with open(os.path.join(base_dir, "index.prev.html"), "w", encoding="utf-8") as f:
        f.write(code)
    funcs = _extract_functions(code)
    system = builder["persona"] + "\n修正モード：既存ファイルの関数を差し替えます。出力は指定形式のブロックだけ。前置き・説明・コードフェンスは禁止。"
    user_text = _patch_prompt(task, code, funcs)
    import re as _re

    def parse_blocks(text):
        if not text:
            return []
        starts = list(_re.finditer(r"=== REPLACE: ([A-Za-z_$][\w$]*) ===", text))
        out = []
        for idx, m in enumerate(starts):
            end = starts[idx + 1].start() if idx + 1 < len(starts) else len(text)
            body = text[m.end():end]
            body = body.split("=== END ===")[0]
            body = _strip_code(body)
            got = _extract_functions(body)
            if m.group(1) in got:
                a, b = got[m.group(1)]
                out.append((m.group(1), body[a:b]))
        return out

    blocks = []
    engines_try = [builder["engine"], pick_engine("gemini")]
    for attempt_i, eng in enumerate(engines_try):
        ut = user_text
        if attempt_i > 0:
            ut = user_text + "\n\n【重要】前回は形式が合わず失敗しました。新しい関数は40行以内・コメントなしで短くし、必ず === REPLACE: 関数名 === で始めてください。"
        content, error = _gen_call(task_id, builder, eng, system, ut, "patch" if attempt_i == 0 else "patch-retry")
        blocks = parse_blocks(content)
        if blocks:
            break
    if not blocks:
        db_exec("UPDATE tasks SET status='failed', result=?, updated_at=? WHERE id=?",
                ("修正案の生成に失敗しました（%s）。元のファイルはそのままです。" % (error or "形式不一致"), now_iso(), task_id))
        return
    if any(n not in funcs for n, _ in blocks):
        bad = [n for n, _ in blocks if n not in funcs]
        db_exec("UPDATE tasks SET status='failed', result=?, updated_at=? WHERE id=?",
                ("修正ブロックが不正でした（対象外の関数：%s）。元のファイルはそのままです。" % ", ".join(bad), now_iso(), task_id))
        return
    new_code = code
    for name, new_fn in sorted(blocks, key=lambda nb: funcs[nb[0]][0], reverse=True):
        s0, s1 = funcs[name]
        new_code = new_code[:s0] + new_fn.strip() + new_code[s1:]
    smoke_ok, smoke_detail = _smoke_check(base_id, new_code)
    if not smoke_ok:
        db_exec("UPDATE tasks SET status='failed', result=?, updated_at=? WHERE id=?",
                ("修正後の自動テストでエラー（%s）が出たため、元のファイルに戻しました。" % smoke_detail, now_iso(), task_id))
        return
    if "consumeTap" in new_code and 'id="game"' in new_code:
        pt_ok, pt_detail = _playtest_check(base_id, new_code)
        if not pt_ok:
            db_exec("UPDATE tasks SET status='failed', result=?, updated_at=? WHERE id=?",
                    ("修正後のプレイテストで不合格（%s）となったため、元のファイルに戻しました。" % pt_detail, now_iso(), task_id))
            return
    with open(base_path, "w", encoding="utf-8") as f:
        f.write(new_code)
    with open(os.path.join(base_dir, "partial.txt"), "w", encoding="utf-8") as f:
        f.write(new_code)
    names = ", ".join(n for n, _ in blocks)
    db_exec("UPDATE tasks SET status='done', result=?, artifact_path=?, updated_at=? WHERE id=?",
            ("修正しました（関数：%s）。\n開く：/artifacts/%d/" % (names, base_id), base_path, now_iso(), task_id))
    db_exec("INSERT INTO memories (employee_id, kind, content, created_at) VALUES (?,?,?,?)",
            (builder["id"], "patch", "タスク#%dの修正：%s（%s）" % (base_id, task["content"][:200], names), now_iso()))


def run_artifact_task(task, resume=False, attempt=1):
    if _is_game(task):
        run_game_task(task, resume=resume, attempt=attempt)
        return
    task_id = task["id"]
    builder = dict(EMP_BY_ID[task["assignee"]] if task["assignee"] in EMP_BY_ID else EMP_BY_ID["kai"])
    builder["engine"] = pick_engine(builder["engine"])
    # 部品ごとにエンジンを持ち回る（無料枠のトークン消費を分散する）
    rotation = [builder["engine"]]
    try:
        _c, _u = pa.get_usage()
        _eng = (_u or {}).get("engines") or {}
        for _e in ("gemini", "groq", "openrouter", "workers-ai"):
            _info = _eng.get(_e) or {}
            if _e not in rotation and _info.get("enabled") and _info.get("status") == "available":
                rotation.append(_e)
    except Exception:
        pass
    db_exec("UPDATE tasks SET status='running', updated_at=? WHERE id=?", (now_iso(), task_id))
    system = builder["persona"] + "\n実物作成モード：単一HTMLファイル（CSS/JS込み、外部ファイル・外部画像なし）で完結させてください。出力はコードだけ。前置き・説明・コードフェンスは禁止。"
    code = ""
    if resume:
        partial = os.path.join(_artifact_dir(task_id), "partial.txt")
        if os.path.exists(partial):
            with open(partial, encoding="utf-8") as f:
                code = f.read()
    gen_calls = 0
    error = None
    complete = "</html>" in code
    while not complete and gen_calls < 6:
        if not code:
            user_text = (
                "次の依頼に対して、単一HTMLファイルのコードを出力してください。"
                "全体は短く保ってください（簡潔な実装、目安300行以内。機能は依頼の核だけに絞る）。"
                "1回の出力で終わらない場合は、途中で止めて最後に <!--CONTINUE--> とだけ書いてください。"
                "完成したら最後に <!--END--> を付けてください。\n\n依頼：%s\n%s"
                % (task["title"], task["content"])
            )
        else:
            user_text = (
                "続きです。この末尾に直接続くコードだけを出力してください（末尾の繰り返し禁止、前置き禁止）。"
                "先頭で宣言した変数・関数名は必ずそのまま使うこと（新しい名前を発明しない、宣言済みのものだけを使う）。"
                "末尾の直前で開いた括弧や関数がまだ閉じていないことがあるので、構造をよく見て自然に続けること（閉じ括弧の重複や不足に注意）。"
                "完成したら最後に <!--END--> を付け、終わらなければ <!--CONTINUE--> を付けてください。\n\n依頼：%s\n\nファイル先頭（宣言部）：\n%s\n\n前回の末尾：\n%s"
                % (task["title"], code[:1000], code[-2500:])
            )
        content, error = None, None
        attempts = 0
        while attempts < 3:
            engine = rotation[0] if rotation else builder["engine"]
            content, error = _gen_call(task_id, builder, engine, system, user_text, "part")
            attempts += 1
            if content:
                gen_calls += 1
                break
            if error in ("ENGINE_QUOTA_EXHAUSTED", "PROVIDER_QUOTA") and engine in rotation and len(rotation) > 1:
                rotation.remove(engine)  # 枠切れエンジンはこの実行の持ち回りから外し、次のエンジンで同じ部品を取り直す
                continue
            if error and error.startswith("PROVIDER_HTTP_5") and engine in rotation and len(rotation) > 1:
                rotation.remove(engine)  # 一時的な5xxのエンジンも持ち回りから外して次で取り直す（2026-12-04：gemini 503対策）
                continue
            if error == "EMPTY_RESPONSE" and engine in rotation and len(rotation) > 1:
                rotation.remove(engine)  # 空応答のエンジンも持ち回りから外し、次のエンジンで取り直す（2026-12-04：openrouter/freeの空応答対策）
                continue
            if error == "EMPTY_RESPONSE":
                retry_user = "前回の出力が空でした。依頼「%s」の単一HTMLファイルについて、%sコードだけを出力してください。前置き禁止。" % (
                    task["title"], "前回の末尾に続く" if code else "最初から")
                if code:
                    retry_user += "\n\n前回の末尾：\n%s" % code[-900:]
                content, error = _gen_call(task_id, builder, engine, system, retry_user, "part-retry")
                gen_calls += 1
                if content:
                    gen_calls += 0  # retry分は上で加算済み扱いにしない
                break
            break
        gen_calls += 0
        if not content:
            break
        chunk = _strip_code(content)
        code = (code + "\n" + chunk) if code else chunk
        _save_artifact(task_id, code)
        if "</html>" in code:
            complete = True
    if not code:
        db_exec("UPDATE tasks SET status='failed', result=?, updated_at=? WHERE id=?",
                ("実物の生成に失敗しました（%s）。" % error, now_iso(), task_id))
        return
    art_path = _save_artifact(task_id, code)
    url = "/artifacts/%d/" % task_id
    _, auto_closed = _auto_close(code)
    if complete:
        smoke_ok, smoke_detail = _smoke_check(task_id, code)
        if not smoke_ok:
            balanced = _try_balance(code)
            if balanced:
                ok2, detail2 = _smoke_check(task_id, balanced)
                if ok2:
                    code = balanced
                    art_path = _save_artifact(task_id, code)
                    smoke_ok, smoke_detail = True, detail2 + " (brace-balanced)"
        if not smoke_ok:
            if attempt < 2:
                # 自動リトライ：検出エラーを依頼文に足して、最初から作り直す（最大2回まで）
                retry_task = dict(task)
                retry_task["content"] = (task["content"] +
                    "\n【重要】前回の生成では自動テストで次のエラーが出ました：%s。このエラーを絶対に起こさないこと。"
                    "使う名前はすべて先頭で宣言し、requestAnimationFrameのコールバック引数はその関数の中だけで使うこと。" % smoke_detail)
                partial = os.path.join(_artifact_dir(task_id), "partial.txt")
                if os.path.exists(partial):
                    os.unlink(partial)
                db_exec("UPDATE tasks SET result=?, updated_at=? WHERE id=?",
                        ("自動テストでエラー（%s）を検出したため、作り直しています（%d回目）。" % (smoke_detail, attempt + 1), now_iso(), task_id))
                run_artifact_task(retry_task, resume=False, attempt=attempt + 1)
                return
            result = ("実物は生成できましたが、自動テストで動作エラーを検出したため未完成扱いにしました（%s）。「続きを作る」では直らない種類のエラーのため、依頼し直してください。\n開く（現状）：%s" % (smoke_detail, url))
            db_exec("UPDATE tasks SET status='failed', result=?, artifact_path=?, updated_at=? WHERE id=?",
                    (result, art_path, now_iso(), task_id))
            return
        note = "（末尾の閉じタグは自動補完）" if auto_closed and "</html>" not in code else ""
        result = "実物を作成しました（%s担当、エンジン：%s、%dバイト）%s。\n開く：%s" % (builder["name"], builder["engine"], len(code.encode("utf-8")), note, url)
        db_exec("UPDATE tasks SET status='done', result=?, artifact_path=?, updated_at=? WHERE id=?",
                (result, art_path, now_iso(), task_id))
        db_exec("INSERT INTO memories (employee_id, kind, content, created_at) VALUES (?,?,?,?)",
                (builder["id"], "artifact", "%s：実物HTMLを作成（%s）" % (task["title"], url), now_iso()))
    elif error in ("ENGINE_QUOTA_EXHAUSTED", "PROVIDER_QUOTA"):
        result = ("無料枠（トークン上限）に当たったため、途中までで一旦止めました（%dバイトまで生成済み）。"
                  "枠が回復したら自動で続きを作ります（回復は翌朝9時ごろ）。手動で今すぐ続きを作る場合は「続きを作る」ボタンからどうぞ。\n開く（途中まで）：%s") % (len(code.encode("utf-8")), url)
        db_exec("UPDATE tasks SET status='waiting', result=?, artifact_path=?, updated_at=? WHERE id=?",
                (result, art_path, now_iso(), task_id))
    else:
        result = ("実物は未完成のまま保存しました（%s）。「続きを作る」ボタンで続きを生成できます。\n開く：%s"
                  % (error or "生成上限", url))
        db_exec("UPDATE tasks SET status='failed', result=?, artifact_path=?, updated_at=? WHERE id=?",
                (result, art_path, now_iso(), task_id))


def resume_waiting_loop():
    import time as _time
    while True:
        _time.sleep(1200)
        try:
            rows = db_query("SELECT * FROM tasks WHERE status='waiting' AND kind='artifact' ORDER BY id LIMIT 1")
            if not rows:
                continue
            code_, usage = pa.get_usage()
            engines = (usage or {}).get("engines") or {}
            if any(v.get("enabled") and v.get("status") == "available" for v in engines.values()):
                run_artifact_task(rows[0], resume=True)
        except Exception:
            pass


def run_task(task_id):
    try:
        rows = db_query("SELECT * FROM tasks WHERE id = ?", (task_id,))
        if not rows:
            return
        task = rows[0]
        if task.get("patch_of"):
            run_patch_task(task)
            return
        if task.get("kind") == "artifact":
            run_artifact_task(task, resume=(task["status"] in ("waiting", "failed")))
            return
        db_exec("UPDATE tasks SET status='running', updated_at=? WHERE id=?", (now_iso(), task_id))
        assignee = EMP_BY_ID[task["assignee"]]
        content, error = call_employee(
            task_id, assignee,
            "【依頼】%s\n\n%s" % (task["title"], task["content"]),
        )
        if not content:
            db_exec("UPDATE tasks SET status='failed', result=?, updated_at=? WHERE id=?",
                    ("AI実行に失敗しました（%s）。無料枠の上限や停止状態の可能性があります。" % error, now_iso(), task_id))
            return
        parts = ["【%s（%s）の成果】\n%s" % (assignee["name"], assignee["role"], content)]
        need_verify = (task["verify"] or task["assignee"] == "kai") and task["assignee"] != "shion"
        review = None
        if need_verify:
            shion = EMP_BY_ID["shion"]
            review, rerr = call_employee(
                task_id, shion,
                "次の成果物を検証してください。依頼：%s\n\n成果物：\n%s" % (task["title"], content),
            )
            if review:
                parts.append("【シオン（検証部長）の検証】\n%s" % review)
        if review and any(k in review for k in ["不合格", "途切れて", "未完成", "欠損", "プレイ不可能"]):
            rework, werr = call_employee(
                task_id, assignee,
                "あなたの前回の成果は検証で不完全と指摘されました。指摘を踏まえ、完結した成果だけを、短くても完全に収まる形で出し直してください。途中で切れる長大なコードは避け、要点を絞ってください。\n\n依頼：%s\n\n検証指摘：\n%s"
                % (task["title"], review[:1500]),
            )
            if rework:
                parts.append("【%s（%s）の修正版】\n%s" % (assignee["name"], assignee["role"], rework))
                content = rework
        if review:
            rei = EMP_BY_ID["rei"]
            integrated, ierr = call_employee(
                task_id, rei,
                "次の成果と検証結果を統合し、ユーザーへの最終報告を作成してください。重要：この報告が最終です。実際には存在しない後続作業を「指示した」「今しばらくお待ちください」のように約束してはいけません。未完成な点があれば、未完成であること自体を正直に報告してください。\n\n依頼：%s\n\n%s\n\n検証：\n%s"
                % (task["title"], content, review),
            )
            if integrated:
                parts.append("【レイ（総司令）の最終報告】\n%s" % integrated)
        result = "\n\n".join(parts)
        db_exec("UPDATE tasks SET status='done', result=?, updated_at=? WHERE id=?",
                (result, now_iso(), task_id))
        db_exec("INSERT INTO memories (employee_id, kind, content, created_at) VALUES (?,?,?,?)",
                (task["assignee"], "task", "%s：%s" % (task["title"], content[:400]), now_iso()))
    except Exception as e:
        import traceback
        traceback.print_exc()
        db_exec("UPDATE tasks SET status='failed', result=?, updated_at=? WHERE id=?",
                ("内部エラー：%s" % type(e).__name__, now_iso(), task_id))


@app.route("/api/tasks", methods=["POST"])
def create_task():
    body = request.get_json(force=True, silent=True) or {}
    title = (body.get("title") or "").strip()
    content = (body.get("content") or "").strip()
    if not title or not content:
        return jsonify({"ok": False, "error": "TITLE_AND_CONTENT_REQUIRED"}), 400
    if len(title) > 200 or len(content) > 4000:
        return jsonify({"ok": False, "error": "TOO_LARGE"}), 413
    assignee = body.get("assignee") or "auto"
    if assignee == "auto":
        assignee = assign_employee(title + " " + content)
    if assignee not in EMP_BY_ID:
        return jsonify({"ok": False, "error": "UNKNOWN_EMPLOYEE"}), 400
    verify = 1 if body.get("verify") else 0
    kind = detect_kind(title + " " + content, body.get("kind") or "auto")
    patch_of = body.get("patch_of")
    if patch_of:
        kind = "artifact"
        assignee = "kai"
    if kind == "artifact" and assignee not in ("kai",):
        assignee = "kai"
    task_id = db_exec(
        "INSERT INTO tasks (title, content, assignee, engine, verify, kind, patch_of, status, created_at, updated_at) VALUES (?,?,?,?,?,?,?, 'queued',?,?)",
        (title, content, assignee, EMP_BY_ID[assignee]["engine"], verify, kind, patch_of, now_iso(), now_iso()),
    )
    threading.Thread(target=run_task, args=(task_id,), daemon=True).start()
    return jsonify({"ok": True, "task_id": task_id, "assignee": assignee, "kind": kind})


def task_phase(task):
    if task["status"] == "done":
        return "完了"
    if task["status"] == "failed":
        return "失敗"
    if task["status"] == "queued":
        return "受付済み（順番待ち）"
    if task["status"] == "waiting":
        return "無料枠の回復待ち（自動で続きを作ります）"
    execs = db_query("SELECT employee_id, status FROM executions WHERE task_id = ? ORDER BY id", (task["id"],))
    done_emps = [e["employee_id"] for e in execs if e["status"] == "success"]
    assignee = task["assignee"]
    if assignee not in done_emps:
        return "%sが作業中" % EMP_BY_ID[assignee]["name"]
    if assignee != "shion" and "shion" not in done_emps and (task["verify"] or assignee == "kai"):
        return "シオンが検証中"
    if "shion" in done_emps and "rei" not in done_emps:
        return "レイが最終報告をまとめ中"
    return "仕上げ中"


@app.route("/api/tasks/<int:task_id>/resume", methods=["POST"])
def resume_task(task_id):
    rows = db_query("SELECT * FROM tasks WHERE id = ?", (task_id,))
    if not rows:
        return jsonify({"ok": False, "error": "NOT_FOUND"}), 404
    task = rows[0]
    if task.get("kind") != "artifact" or task["status"] not in ("failed", "waiting"):
        return jsonify({"ok": False, "error": "NOT_RESUMABLE"}), 400
    threading.Thread(target=run_artifact_task, args=(task, True), daemon=True).start()
    return jsonify({"ok": True})


@app.route("/api/tasks", methods=["GET"])
def list_tasks():
    rows = db_query("SELECT * FROM tasks ORDER BY id DESC LIMIT 50")
    for r in rows:
        r["phase"] = task_phase(r)
        r["artifact_url"] = ("/artifacts/%d/" % r["id"]) if r.get("artifact_path") else None
        r.pop("content", None)
        r.pop("result", None)
    return jsonify({"ok": True, "tasks": rows})


@app.route("/api/tasks/<int:task_id>", methods=["GET"])
def get_task(task_id):
    rows = db_query("SELECT * FROM tasks WHERE id = ?", (task_id,))
    if not rows:
        return jsonify({"ok": False, "error": "NOT_FOUND"}), 404
    execs = db_query("SELECT employee_id, engine_id, status, error, created_at FROM executions WHERE task_id = ? ORDER BY id", (task_id,))
    return jsonify({"ok": True, "task": rows[0], "executions": execs})


@app.route("/api/employees", methods=["GET"])
def list_employees():
    return jsonify({"ok": True, "employees": EMPLOYEES})


@app.route("/api/status", methods=["GET"])
def status_proxy():
    code, payload = pa.get_status()
    return jsonify({"http": code, **payload})


@app.route("/artifacts/<int:task_id>/")
def serve_artifact(task_id):
    path = os.path.join(BASE_DIR, "artifacts", "task-%d" % task_id, "index.html")
    if not os.path.exists(path):
        return "artifact not found", 404
    with open(path, encoding="utf-8") as f:
        return f.read()


@app.route("/games/vertical-shooter/")
def game_vertical_shooter():
    path = os.path.join(BASE_DIR, "games", "vertical-shooter", "index.html")
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        return "game not found", 404


@app.route("/")
def index():
    return INDEX_HTML


INDEX_HTML = """<!DOCTYPE html>
<html lang="ja"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>AI SECRET BASE</title>
<style>
body{font-family:sans-serif;margin:0;background:#101418;color:#e8edf2}
header{padding:14px 16px;background:#171d24;border-bottom:1px solid #2a333d}
h1{font-size:19px;margin:0} .sub{color:#9fb0c0;font-size:12px;margin-top:4px}
main{padding:14px 16px;max-width:760px;margin:0 auto}
.card{background:#171d24;border:1px solid #2a333d;border-radius:10px;padding:12px;margin-bottom:12px}
label{font-size:13px;color:#9fb0c0;display:block;margin:8px 0 4px}
input,textarea,select{width:100%;box-sizing:border-box;background:#0d1116;color:#e8edf2;border:1px solid #2a333d;border-radius:8px;padding:9px;font-size:15px}
button{background:#2f7cf6;color:#fff;border:0;border-radius:8px;padding:11px 18px;font-size:15px;margin-top:12px}
.emp{display:inline-block;background:#0d1116;border:1px solid #2a333d;border-radius:16px;padding:4px 10px;margin:2px;font-size:12px}
.task{border-top:1px solid #2a333d;padding:10px 0}
.badge{font-size:11px;border-radius:8px;padding:2px 8px;background:#243447;color:#bcd}
pre{white-space:pre-wrap;word-break:break-word;font-size:13px;background:#0d1116;border-radius:8px;padding:10px}
</style></head><body>
<header><h1>AI SECRET BASE</h1><div class="sub" id="engines">エンジン状態を確認中…</div></header>
<main>
<div class="card"><div id="emps"></div></div>
<div class="card">
<label>依頼タイトル</label><input id="title" maxlength="200" placeholder="例：○○について調査して">
<label>依頼内容</label><textarea id="content" rows="5" maxlength="4000" placeholder="依頼の詳細を書いてください"></textarea>
<label>担当社員</label><select id="assignee">
<option value="auto">自動で割り振り</option>
<option value="minato">ミナト（調査）</option><option value="noa">ノア（企画）</option>
<option value="kai">カイ（開発）</option><option value="shion">シオン（検証）</option>
<option value="rei">レイ（総司令）</option></select>
<label>種類</label><select id="kind">
<option value="auto">自動（実物が要る依頼は実物モード）</option>
<option value="text">文章で回答</option>
<option value="artifact">実物を作る（HTML）</option></select>
<label><input type="checkbox" id="verify" style="width:auto"> シオンの検証を入れる</label>
<button onclick="submitTask()">依頼する</button>
<div id="msg" class="sub"></div>
</div>
<div class="card"><h3 style="margin:4px 0">タスク</h3><div id="tasks"></div></div>
</main>
<script>
async function loadStatus(){
  try{ const r=await fetch('/api/status'); const d=await r.json();
    if(d.ok){ const es=Object.entries(d.engines||{}).map(([k,v])=>k+':'+v.status).join(' / ');
      document.getElementById('engines').textContent='Private AI接続OK　'+es; }
    else document.getElementById('engines').textContent='Private AI: '+(d.error||'接続不可');
  }catch(e){ document.getElementById('engines').textContent='状態取得に失敗'; }
}
async function loadEmps(){
  const r=await fetch('/api/employees'); const d=await r.json();
  document.getElementById('emps').innerHTML=(d.employees||[]).map(e=>'<span class="emp">'+e.name+'｜'+e.role+'（'+e.engine+'）</span>').join('');
}
let openId=null; const prevStatus={};
const statusLabel={queued:'受付済み',running:'実行中',done:'完了',failed:'失敗',waiting:'枠の回復待ち'};
const statusColor={queued:'#8a6d1f',running:'#1f4e8a',done:'#1e6b34',failed:'#8a2a2a',waiting:'#6b4e8a'};
async function loadTasks(){
  const r=await fetch('/api/tasks'); const d=await r.json();
  const names={rei:'レイ',minato:'ミナト',noa:'ノア',kai:'カイ',shion:'シオン'};
  (d.tasks||[]).forEach(t=>{
    if(prevStatus[t.id] && prevStatus[t.id]!=='done' && t.status==='done' && !openId) openId=t.id;
    prevStatus[t.id]=t.status;
  });
  document.getElementById('tasks').innerHTML=(d.tasks||[]).map(t=>
    '<div class="task"><b>'+t.title+'</b> <span class="badge">'+(names[t.assignee]||t.assignee)+'</span> '+
    '<span class="badge" style="background:'+(statusColor[t.status]||'#243447')+'">'+(statusLabel[t.status]||t.status)+'</span> '+
    (t.status==='running'||t.status==='queued'?'<span class="badge">⏳ '+t.phase+'</span> ':'')+
    (t.artifact_url?'<a href="'+t.artifact_url+'" target="_blank" style="color:#7db4ff">📦 実物を開く</a> ':'')+
    (t.artifact_url&&t.status==='done'?'<a href="#" onclick="patchTask('+t.id+');return false" style="color:#ffd257">🔧 直す</a> ':'')+
    ((t.status==='failed'||t.status==='waiting')&&t.kind==='artifact'?'<a href="#" onclick="resumeTask('+t.id+');return false" style="color:#ffd257">▶ 続きを作る</a> ':'')+
    '<a href="#" onclick="toggle('+t.id+');return false" style="color:#7db4ff">開く</a><div id="d'+t.id+'"></div></div>').join('')||'まだタスクがありません';
  if(openId) showDetail(openId);
}
async function toggle(id){ openId = openId===id?null:id; if(openId) showDetail(id); else document.getElementById('d'+id).innerHTML=''; }
async function showDetail(id){
  const r=await fetch('/api/tasks/'+id); const d=await r.json(); if(!d.ok) return;
  const el=document.getElementById('d'+id); if(!el) return;
  el.innerHTML='<pre></pre>'; el.querySelector('pre').textContent=(d.task.result||d.task.content||'');
}
async function submitTask(){
  const body={title:document.getElementById('title').value, content:document.getElementById('content').value,
    assignee:document.getElementById('assignee').value, kind:document.getElementById('kind').value, verify:document.getElementById('verify').checked};
  const r=await fetch('/api/tasks',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
  const d=await r.json();
  document.getElementById('msg').textContent=d.ok?('受付ました。担当は '+(d.assignee||'')+' です'):(d.error||'失敗');
  if(d.ok){document.getElementById('title').value='';document.getElementById('content').value='';}
  loadTasks();
}
async function patchTask(id){
  const fix = prompt('直してほしい内容を書いてください（例：障害物を幅110・高さ20にして）');
  if(!fix) return;
  const r = await fetch('/api/tasks', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({title:'修正依頼', content: fix, kind:'artifact', assignee:'kai', patch_of: id})});
  const d = await r.json();
  alert(d.ok ? '修正タスクを受け付けました（関数単位で差し替えます）' : (d.error||'失敗'));
  loadTasks();
}
async function resumeTask(id){
  const r=await fetch('/api/tasks/'+id+'/resume',{method:'POST'});
  const d=await r.json();
  alert(d.ok?'続きの生成を始めました':(d.error||'失敗'));
  loadTasks();
}
loadStatus(); loadEmps(); loadTasks(); setInterval(loadTasks, 5000);
</script></body></html>
"""

if __name__ == "__main__":
    init_db()
    threading.Thread(target=resume_waiting_loop, daemon=True).start()
    app.run(host=HOST, port=PORT, threaded=True)
