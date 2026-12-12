"""AI SECRET BASE / MY HUB - Ubuntu side app.
Employees/tasks/memories in SQLite; AI execution via Private AI secret-base API.
Run: venv/bin/python app.py (via start.sh, port 8804, Tailscale IP bind)
"""
import os
import sqlite3
import threading
import time
import uuid
from datetime import datetime

from flask import Flask, jsonify, request, g

import private_ai_client as pa

try:
    import game_probe as gp
except Exception as _gp_e:  # probe loop must never break the whole app at import
    gp = None
    print("game_probe import failed: %r" % _gp_e, flush=True)
try:
    import review_gates as rg
except Exception as _rg_e:  # review gates must never break the whole app
    rg = None
    print("review_gates import failed: %r" % _rg_e, flush=True)
try:
    import asset_check as ac
except Exception as _ac_e:
    ac = None
    print("asset_check import failed: %r" % _ac_e, flush=True)
try:
    import unit_stage as us
except Exception as _us_e:  # unit-test stage must never break the whole app
    us = None
    print("unit_stage import failed: %r" % _us_e, flush=True)
try:
    import design_stage as ds
except Exception as _ds_e:  # design stage must never break the whole app
    ds = None
    print("design_stage import failed: %r" % _ds_e, flush=True)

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
    for col in ("kind TEXT NOT NULL DEFAULT 'text'", "artifact_path TEXT", "patch_of INTEGER", "auto_fixed INTEGER NOT NULL DEFAULT 0", "resume_from INTEGER",
                "design_exempt INTEGER NOT NULL DEFAULT 0", "design_exempt_reason TEXT"):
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


AI_MSG_LIMIT = 4000   # Worker の1メッセージ上限（実測・Worker側バリデーション）
AI_MSG_SAFE = 3900    # 余裕を持った送信上限


def _msg_summary(messages):
    """リクエスト形式の要約（件数・各メッセージの文字数・合計）。
    内容そのものは含めない。INVALID_MESSAGES の切り分け用。"""
    lens = [len(m.get("content") or "") for m in messages]
    return "msgs=%d lens=%s total=%d" % (len(messages), lens, sum(lens))


def _fit_messages(messages):
    """各メッセージを Worker の1メッセージ上限に収める。
    超過分は末尾を切って省略マーカーを付ける。戻り値:
    (整形後 messages, 元の形式要約, 切り捨てが起きたか)。
    2026-12-09 タスク104：修正ループ再試行の user が 7,591 字になり、
    全エンジンで即 INVALID_MESSAGES になった事故への恒久対策。"""
    summary = _msg_summary(messages)
    fitted, cut = [], False
    for m in messages:
        c = m.get("content") or ""
        if len(c) > AI_MSG_SAFE:
            c = c[:AI_MSG_SAFE - 20] + "\n…（長さ制限のため省略）"
            cut = True
        fitted.append({"role": m.get("role"), "content": c})
    return fitted, summary, cut


def _request_over_limit(system, user_text):
    """生のリクエストが1メッセージ上限を超えているか。形式起因の
    INVALID_MESSAGES はどのエンジンでも即座に同じ拒否になるため、
    超過時はエンジン切替・再試行を繰り返さない判断に使う。"""
    return max(len(system or ""), len(user_text or "")) > AI_MSG_LIMIT


# --- AI pacing (2026-12-09, task 109 follow-up) ---------------------
# Provider-side short-window rate limits (RPM/TPM style) latch an
# engine to "blocked" after a burst: task 109 saw Gemini succeed 15
# times in ~30 s and then hit QUOTA_EXHAUSTED at only 16 calls/day.
# The local daily caps were nowhere near binding, so the fix is to
# stop bursting: enforce a minimum interval between calls to the
# same engine on every path that goes through pa.execute
# (generation, patch, syntax repair and single verification calls
# alike; single calls rarely wait because the interval has usually
# already elapsed, so sharing the wrapper is harmless).
AI_PACING_INTERVALS = {"gemini": 8.0, "groq": 2.0,
                       "openrouter": 2.0, "workers-ai": 1.0}
AI_PACING_DEFAULT = 1.0
_pacing_lock = threading.Lock()
_pacing_last = {}


def _pace_engine(engine):
    """Wait until the minimum interval for this engine has elapsed
    since the previous call. The next slot is reserved under the
    lock so concurrent callers queue up spaced, not in a burst."""
    interval = AI_PACING_INTERVALS.get(engine, AI_PACING_DEFAULT)
    if interval <= 0:
        return
    with _pacing_lock:
        now = time.monotonic()
        last = _pacing_last.get(engine)
        wait = 0.0
        if last is not None:
            wait = interval - (now - last)
        if wait > 0:
            _pacing_last[engine] = now + wait
        else:
            _pacing_last[engine] = now
            wait = 0.0
    if wait > 0:
        print("AI_PACING engine=%s waited=%.1fs" % (engine, wait),
              flush=True)
        time.sleep(wait)


def _pa_execute_paced(request_id, employee_id, engine, messages):
    _pace_engine(engine)
    return pa.execute(request_id, employee_id, engine, messages)


def call_employee(task_id, employee, user_text):
    system = employee["persona"]
    ctx = memory_context(employee["id"])
    if ctx:
        system += "\n\n" + ctx
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": user_text},
    ]
    messages, _fmt, _cut = _fit_messages(messages)
    if _cut:
        print("AI_REQUEST_FIT call_employee task=%s fmt(before): %s"
              % (task_id, _fmt), flush=True)
    request_id = str(uuid.uuid4())
    status, payload = _pa_execute_paced(request_id, employee["id"], employee["engine"], messages)
    content, error = None, None
    if payload.get("ok") and payload.get("results"):
        r = payload["results"][0]
        if r.get("status") == "success":
            content = r.get("content")
        else:
            error = (r.get("error") or {}).get("code", "ENGINE_ERROR")
    else:
        error = payload.get("error", "HTTP_%s" % status)
    if error == "INVALID_MESSAGES":
        print("AI_INVALID_MESSAGES call_employee task=%s engine=%s fmt: %s"
              % (task_id, employee["engine"], _fmt), flush=True)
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
    messages, _fmt, _cut = _fit_messages(messages)
    if _cut:
        print("AI_REQUEST_FIT _gen_call task=%s label=%s fmt(before): %s"
              % (task_id, label, _fmt), flush=True)
    request_id = str(uuid.uuid4())
    status, payload = _pa_execute_paced(request_id, builder["id"], engine, messages)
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
    if error == "INVALID_MESSAGES":
        print("AI_INVALID_MESSAGES _gen_call task=%s label=%s engine=%s fmt: %s"
              % (task_id, label, engine, _fmt), flush=True)
    db_exec(
        "INSERT INTO executions (task_id, employee_id, engine_id, request_id, status, content, error, created_at) VALUES (?,?,?,?,?,?,?,?)",
        (task_id, builder["id"], engine, request_id,
         "success" if content else "error", label if content else None, error, now_iso()),
    )
    return content, error


QUOTA_ERRORS = ("ENGINE_QUOTA_EXHAUSTED", "PROVIDER_QUOTA")
TRANSIENT_ERRORS = ("INVALID_MESSAGES", "EMPTY_RESPONSE", "CONNECTION_ERROR")


def _is_transient_error(error):
    """一時的なAIエラーか（同じエンジンで再試行する価値があるか）。
    INVALID_MESSAGES は入力形式の一時的な拒否として扱う
    （2026-12-09 タスク103：Gemini の INVALID_MESSAGES 2回で
    修正ループ全体が failed になった事象への対処）。
    ただしリクエスト自体が1メッセージ上限（4,000字）を超えている
    場合は決定的な形式拒否であり、再試行・切替の対象にしない
    （タスク104。呼び出し側の abort_format で打ち切る）。"""
    return bool(error) and (error in TRANSIENT_ERRORS
                            or error.startswith("PROVIDER_HTTP_5"))


def _gen_call_retry_engine(task_id, builder, engine, system, user_text, label,
                           retries=2, log=None):
    """1エンジンに対して、一時エラーなら同一エンジンで再試行する。
    戻り値: (content, error)。試行の記録は log（リスト）に
    {engine, error, action} で残し、DBの executions にも _gen_call が
    1試行ごとに残す。枠切れは再試行しない（当日停止の扱いを維持）。"""
    content, error = None, None
    tries = 0
    while True:
        content, error = _gen_call(task_id, builder, engine, system,
                                   user_text, label)
        tries += 1
        if content:
            if log is not None:
                log.append({"engine": engine, "error": None,
                            "action": "success", "tries": tries})
            return content, None
        if error in QUOTA_ERRORS:
            if log is not None:
                log.append({"engine": engine, "error": error,
                            "action": "quota_stop", "tries": tries})
            return None, error
        if error == "INVALID_MESSAGES" and _request_over_limit(system, user_text):
            # 形式起因の拒否（1メッセージ上限超過）は、同一エンジンで
            # 再試行しても全エンジンでも同じ結果になる（タスク104で
            # 16回連続発生）。形式要約は _gen_call 側でログ済み。
            if log is not None:
                log.append({"engine": engine, "error": error,
                            "action": "abort_format", "tries": tries})
            return None, error
        if _is_transient_error(error) and tries <= retries:
            if log is not None:
                log.append({"engine": engine, "error": error,
                            "action": "retry_same", "tries": tries})
            continue
        if log is not None:
            log.append({"engine": engine, "error": error,
                        "action": "give_up_engine", "tries": tries})
        return None, error


# ゲーム生成・パッチ・修復の経路で「最後の手段」として末尾に回す
# エンジン（2026-12-09）。OpenRouter（openrouter/free）は
# EMPTY_RESPONSE が慢性で成功率が1割強しかなく、通常ローテーションに
# 入っていると、主力エンジンの失敗のたびに空応答→再試行で呼び出しを
# 浪費する。他の全エンジンが使えないときだけ候補にする。
GAME_LAST_RESORT_ENGINES = ("openrouter",)


def _gen_call_resilient(task_id, builder, rotation, system, user_text, label,
                        max_total=8, same_engine_retries=2, log=None,
                        demote=()):
    """持ち回り＋同一エンジン再試行つきの生成呼び出し（2026-12-09）。
    - 一時エラー（INVALID_MESSAGES／5xx／空応答／接続エラー）は
      同一エンジンで最大 same_engine_retries 回まで再試行し、
      それでもダメなら次のエンジンへ切り替える。
    - 枠切れ（QUOTA）は再試行せず即次のエンジンへ。全エンジン
      枠切れなら枠切れエラーを返す（呼び出し側の waiting 扱い維持）。
    - 全体の試行回数は max_total で打ち切り、最後のエラーを返す
      （無限リトライにしない）。
    rotation は成功したエンジンが先頭になるようインプレースで
    更新する（後段の修復系が rotation[0] を使うため）。
    demote に挙げたエンジンは候補の末尾に回し、他の全エンジンが
    失敗したときだけ使う（GAME_LAST_RESORT_ENGINES 参照）。"""
    engines = list(rotation) if rotation else [builder["engine"]]
    if demote:
        engines = ([e for e in engines if e not in demote]
                   + [e for e in engines if e in demote])
    total = 0
    last_error = None
    for idx, engine in enumerate(engines):
        if total >= max_total:
            break
        budget = max_total - total
        tries_cap = min(same_engine_retries,
                        max(0, budget - 1)) if budget > 1 else 0
        elog = []
        content, error = _gen_call_retry_engine(
            task_id, builder, engine, system, user_text, label,
            retries=tries_cap, log=elog)
        total += len(elog)  # 1試行ごとに1エントリ残るので試行数と一致する
        if log is not None:
            log.extend(elog)
        if content:
            if rotation is not None:
                if demote:
                    _rest = [e for e in engines if e != engines[idx]]
                    rotation[:] = ([engines[idx]]
                                   + [e for e in _rest if e not in demote]
                                   + [e for e in _rest if e in demote])
                else:
                    rotation[:] = engines[idx:]
            return content, None
        last_error = error
        if error == "INVALID_MESSAGES" and _request_over_limit(system, user_text):
            # 形式起因の拒否はエンジンを替えても直らない（タスク104）。
            # 持ち回りを打ち切り、形式の問題として呼び出し側へ返す。
            if log is not None:
                log.append({"engine": engine, "error": error,
                            "action": "abort_format"})
            return None, error
        if log is not None and elog and elog[-1]["action"] != "quota_stop":
            log.append({"engine": engine, "error": error,
                        "action": "rotate" if idx + 1 < len(engines) else "give_up"})
    return None, last_error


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


def _playtest_blocker(task_id, assembled, pt_ok, pt_detail):
    """Item 4 (2026-12-08 review): a definitive playtest FAIL blocks
    completion. The bot is fallible (task59 lesson), so a first FAIL is
    re-run once; only two consecutive FAILs block, as 要確認 (needs
    review). ERROR/unavailable never blocks. Returns a failure line or
    None."""
    def _is_fail(ok, detail):
        return (not ok) and detail and ("PLAYTEST_FAIL" in detail) and not detail.startswith("ERROR")
    if not _is_fail(pt_ok, pt_detail):
        return None
    try:
        ok2, detail2 = _playtest_check(task_id, assembled)
    except Exception:
        return None
    if not _is_fail(ok2, detail2):
        return None
    return ("ルールID: PLAYTEST / 期待: 自動プレイテストで遊べること / "
            "実際: 2回連続で PLAYTEST_FAIL（%s） / 関数: -" % detail2[:200])


def _mutant_gate_once(task_id, art_path):
    """Item 7 (2026-12-08): once per task, validate that the adopted
    probes actually catch sabotaged behaviour (mutant check). Writes
    probes.mutant.json as the adoption record. Returns a failure line
    or None (None also when there is nothing to validate)."""
    if gp is None or not hasattr(gp, "mutant_check"):
        return None
    d = _artifact_dir(task_id)
    marker = os.path.join(d, "probes.mutant.json")
    if os.path.exists(marker):
        return None
    try:
        ok, report = gp.mutant_check(task_id, art_path)
    except Exception as e:
        print("mutant check failed to run: %r" % e, flush=True)
        return None
    try:
        import json as _json
        with open(marker, "w", encoding="utf-8") as f:
            _json.dump({"ok": ok, "report": report}, f, ensure_ascii=False, indent=2)
    except Exception:
        pass
    if ok is False:
        return ("ルールID: MUTANT / 期待: 挙動を壊したコピーではプローブが落ちること / "
                "実際: 壊しても通るプローブがある（採用不可） %s / 関数: -" % str(report)[:300])
    return None


def _write_gate_record(task_id, ok, detail, results, runtime_obs=None):
    """Item 5 (2026-12-08 effect review): every gate run leaves a
    gate.json in the artifact dir with 'internal state changes' and
    'observed differences' recorded as separate sections. A result
    whose observed section is empty must not be reported as complete
    on the strength of internal variable changes alone."""
    if gp is None or not hasattr(gp, "summarize_gate"):
        return None
    try:
        import json
        summary = gp.summarize_gate(results)
        rec = {"at": now_iso(), "ok": bool(ok), "detail": detail,
               "internal_state_changes": summary["internal_state_changes"],
               "observed_differences": summary["observed_differences"]}
        # Phase 4 (2026-12-08): runtime observation is recorded in its
        # own section, separate from deterministic probe results.
        if runtime_obs is not None:
            rec["runtime_observation"] = runtime_obs
        # Phase 1 (2026-12-08): record requirement<->probe coverage and
        # the internal-only observation warning in the same gate record.
        try:
            if hasattr(gp, "probe_coverage"):
                rec["coverage"] = gp.probe_coverage(task_id)
        except Exception:
            pass
        try:
            if hasattr(gp, "observed_warning"):
                _warn = gp.observed_warning(results)
                if _warn:
                    rec["warnings"] = [_warn]
        except Exception:
            pass
        d = _artifact_dir(task_id)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "gate.json"), "w", encoding="utf-8") as f:
            json.dump(rec, f, ensure_ascii=False, indent=2)
        return rec
    except Exception as e:
        print("gate record failed: %r" % e, flush=True)
        return None


def _probe_gate(task_id, assembled, js):
    """Completion gate (2026-12-06 hybrid loop, revised 2026-12-08):
    static check -> smoke -> deterministic probes -> mutant validation
    (once per task) -> playtest blocker (two consecutive definitive
    FAILs stop completion as 要確認; a single FAIL or an ERROR does not).
    Returns (ok, detail, metrics, failure_lines)."""
    metrics = ""
    _pt_ok, _pt_detail = True, ""
    try:
        _pt_ok, _pt_detail = _playtest_check(task_id, assembled)
        metrics = _pt_detail
    except Exception as e:
        metrics = "ERROR: playtest metrics unavailable: %s" % e
    if gp is None:
        ok, detail = _smoke_check(task_id, assembled)
        return ok, detail, metrics, ([detail] if not ok else [])
    # static check (before running anything)
    try:
        import static_check as _sc
        fails = _sc.static_check(js, record=True, task_id=task_id)
    except Exception as e:
        fails = []
        print("static check failed to run: %r" % e, flush=True)
    if fails:
        lines = ["ルールID: %s / 期待: %s / 実際: %s / 関数: %s" % (
            f.get("rule_id") or "-", f.get("expected"), f.get("actual"),
            f.get("function")) for f in fails]
        return False, "静的チェック不合格：" + "；".join(lines), metrics, lines
    smoke_ok, smoke_detail = _smoke_check(task_id, assembled)
    if not smoke_ok:
        return False, smoke_detail, metrics, [smoke_detail]
    art_path = os.path.join(_artifact_dir(task_id), "index.html")
    probe_ok, probe_detail, results = gp.run_probes(task_id, art_path)
    if probe_ok is not None:
        _write_gate_record(task_id, probe_ok, probe_detail, results)
    if probe_ok is None:
        _pb = _playtest_blocker(task_id, assembled, _pt_ok, _pt_detail)
        if _pb:
            return False, "プレイテスト要確認（プローブなし・2回連続不合格）：%s" % _pb, metrics, [_pb]
        return True, smoke_detail + "（プローブなし）", metrics, []
    if not probe_ok:
        lines = gp.format_probe_failures(results) or [probe_detail]
        return False, "プローブ不合格 %s：%s" % (probe_detail, "；".join(lines)), metrics, lines
    # Phase 1 (2026-12-08): requirement<->probe coverage gate. Every
    # rule in the frozen spec must have at least one probe, and the
    # probe set must contain at least one behavioural (non
    # initial_state) probe. Task 102 passed 1/1 with only an
    # initial-state probe and one uncovered rule; that hole is closed
    # here, before the mutant/playtest gates.
    try:
        _cov = gp.probe_coverage(task_id) if hasattr(gp, "probe_coverage") else None
    except Exception:
        _cov = None
    if _cov is not None and not _cov.get("ok"):
        _cov_lines = gp.coverage_failures(_cov)
        _write_gate_record(task_id, False,
                           "プローブ対応ゲート不合格（未対応ルール: %s / 初期状態のみ: %s）"
                           % (", ".join(_cov.get("uncovered") or []) or "なし",
                              _cov.get("initial_only")), results)
        return False, ("プローブ対応ゲート不合格：%s" % "；".join(_cov_lines)), metrics, _cov_lines
    _mg = _mutant_gate_once(task_id, art_path)
    if _mg:
        return False, "ミュータント検証で不合格：%s" % _mg, metrics, [_mg]
    _pb = _playtest_blocker(task_id, assembled, _pt_ok, _pt_detail)
    if _pb:
        return False, "プレイテスト要確認（プローブ合格でも完成にしません）：%s" % _pb, metrics, [_pb]
    # Phase 4 (2026-12-08): runtime observation (harness-based; no real
    # browser on this host). Recorded in gate.json under
    # runtime_observation, separate from probe results. Warning only:
    # the observation input grid is not calibrated for every legacy
    # control scheme (task 59 is keyboard-led, and the playtest gate
    # already covers playability), so a fail here does not block
    # completion yet.
    _obs = None
    try:
        if hasattr(gp, "runtime_observe"):
            _obs = gp.runtime_observe(task_id, art_path)
    except Exception as _e:
        print("runtime observe failed: %r" % _e, flush=True)
    _detail = "%s / %s" % (smoke_detail, probe_detail)
    if _obs is not None:
        if _obs.get("status") != "pass":
            _detail += "（実行時観測で入力への反応を確認できず：警告のみ）"
        _write_gate_record(task_id, True, _detail, results, runtime_obs=_obs)
    return True, _detail, metrics, []


def _gate_score(ok, detail, fail_lines):
    """修正ループの到達度スコア（大きいほど良い）。(段階, プローブ合格数, -失敗件数)。
    段階: 6=ゲート全合格 / 5=プローブ合格後の後段ゲート（ミュータント・
    プレイテスト要確認） / 4=プローブ対応ゲート / 3=プローブ実施（不合格）
    / 2=スモーク不合格 / 1=静的チェック不合格 / 0=その他。
    タスク106：初回生成が 15/17（段階3）で最良だったのに、後の周の
    静的・スモーク不合格で成果物が上書きされ続け、最後に壊れた版が
    残った。最良版の保持と比較に使う。"""
    import re as _re
    if ok:
        return (6, 0, 0)
    d = detail or ""
    m = _re.search(r"PROBE_(?:OK|FAIL)\s+(\d+)/(\d+)", d)
    passed = int(m.group(1)) if m else 0
    nfail = len(fail_lines or [])
    if d.startswith("静的チェック不合格"):
        return (1, 0, -nfail)
    if d.startswith("SMOKE") or d.startswith("ERROR: smoke"):
        return (2, 0, -nfail)
    if "プローブ対応ゲート" in d:
        return (4, passed if m else 999, -nfail)
    if "ミュータント" in d or "プローブ合格でも" in d:
        return (5, passed if m else 999, -nfail)
    if "プローブ不合格" in d or m:
        return (3, passed, -nfail)
    return (0, passed, -nfail)


def _record_best(task_id, attempt, score, detail, js):
    """到達度がこれまでで最良なら、その版を best_js.txt / best.json に
    保持する。戻り値: 更新したら True。"""
    try:
        import json as _json
        d = _artifact_dir(task_id)
        os.makedirs(d, exist_ok=True)
        meta_path = os.path.join(d, "best.json")
        prev_score = None
        if os.path.exists(meta_path):
            with open(meta_path, encoding="utf-8") as f:
                prev_score = tuple(_json.load(f).get("score") or ())
        if prev_score is not None and prev_score >= tuple(score):
            return False
        with open(os.path.join(d, "best_js.txt"), "w", encoding="utf-8") as f:
            f.write(js)
        with open(meta_path, "w", encoding="utf-8") as f:
            _json.dump({"attempt": attempt, "score": list(score),
                        "detail": (detail or "")[:300], "at": now_iso()}, f,
                       ensure_ascii=False, indent=2)
        return True
    except Exception as e:
        print("record best failed: %r" % e, flush=True)
        return False


def _load_best(task_id):
    """保持した最良版 {attempt, score(tuple), detail, js}。無ければ None。"""
    try:
        import json as _json
        d = _artifact_dir(task_id)
        meta_path = os.path.join(d, "best.json")
        js_path = os.path.join(d, "best_js.txt")
        if not (os.path.exists(meta_path) and os.path.exists(js_path)):
            return None
        with open(meta_path, encoding="utf-8") as f:
            meta = dict(_json.load(f))
        with open(js_path, encoding="utf-8") as f:
            js = f.read()
        if not js:
            return None
        meta["score"] = tuple(meta.get("score") or ())
        meta["js"] = js
        return meta
    except Exception:
        return None


def _record_last_gate(task_id, attempt, score, detail):
    """直近にゲート判定した版の到達度を last_gate.json に残す。
    次の周が生成段階で失敗して終わる場合、ディスク上の成果物は
    この版のままなので、最良版との比較（どちらを成果物として
    残すか）の基準に使う（2026-12-09, task 107）。"""
    try:
        import json as _json
        d = _artifact_dir(task_id)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "last_gate.json"), "w", encoding="utf-8") as f:
            _json.dump({"attempt": attempt, "score": list(score),
                        "detail": (detail or "")[:300], "at": now_iso()}, f,
                       ensure_ascii=False, indent=2)
    except Exception as e:
        print("record last gate failed: %r" % e, flush=True)


def _load_last_gate_score(task_id):
    """last_gate.json の到達度スコア（tuple）。無ければ None。"""
    try:
        import json as _json
        p = os.path.join(_artifact_dir(task_id), "last_gate.json")
        if not os.path.exists(p):
            return None
        with open(p, encoding="utf-8") as f:
            s = tuple(_json.load(f).get("score") or ())
        return s or None
    except Exception:
        return None


def _restore_best_artifact(task_id, current_score):
    """失敗終了時に、保持した最良版が現在の成果物より到達度が高ければ
    index.html へ書き戻す。戻り値: (結果文への追記, art_path or None)。
    current_score=None は「現在の成果物はゲート未判定（未完成の途中版
    など）」を表し、その場合は最良版が存在すれば書き戻す。
    partial.txt は触らない（枠切れ waiting からの再開や「続きを作る」
    の土台を壊さないため）。最良版が無ければ何もしない。
    タスク107：ループ使い切り以外の失敗経路（生成エラー等）でも
    最良版を成果物として残すための共通処理。"""
    best = _load_best(task_id)
    if not best:
        return "", None
    if current_score is not None and tuple(best["score"]) <= tuple(current_score):
        return "", None
    try:
        shell = _load_shell()
        d = _artifact_dir(task_id)
        art_path = os.path.join(d, "index.html")
        with open(art_path, "w", encoding="utf-8") as f:
            f.write(shell.replace("/*__GAME_CODE__*/", best["js"]))
        note = ("\n（修正ループ中の最良版＝第%d周の生成物（到達度：%s）を成果物として残しました。"
                "最後の生成物はこれより到達度が低かったため破棄しました）"
                % (best["attempt"], best["detail"]))
        return note, art_path
    except Exception as e:
        print("restore best failed: %r" % e, flush=True)
        return "", None


def _probe_counts(task_id, html_path):
    """プローブの (ok, 合格数, 総数)。プローブが無い／実行できない場合は
    None。パッチ適用前後の到達度比較に使う（悪化するパッチの破棄判定）。"""
    if gp is None:
        return None
    try:
        ok, detail, results = gp.run_probes(task_id, html_path)
    except Exception:
        return None
    if ok is None:
        return None
    if not results:
        # スクリプトが読み込めない等で個別結果が無い場合は、判定行の
        # 合格数（PROBE_FAIL 0/13 など）から数える。全滅した候補を
        # 「計測不能」と取り違えて通さないため。
        import re as _re
        m = _re.search(r"PROBE_(?:OK|FAIL)\s+(\d+)/(\d+)", detail or "")
        if not m:
            return None
        return (bool(ok), int(m.group(1)), int(m.group(2)))
    passed = sum(1 for r in results if r.get("ok"))
    return (bool(ok), passed, len(results))


def _ledger_declared_fields(task_id):
    """台帳（requirements.json）が宣言した状態フィールド一覧。無い場合は []。"""
    if task_id is None:
        return []
    try:
        import json as _json
        req_path = os.path.join(_artifact_dir(task_id), "requirements.json")
        if not os.path.exists(req_path):
            return []
        with open(req_path, encoding="utf-8") as f:
            req = _json.load(f)
        fields = []
        for v in (req.get("hp_fields") or {}).values():
            if isinstance(v, str) and v not in fields:
                fields.append(v)
        for v in (req.get("state_fields") or []):
            if isinstance(v, str) and v not in fields:
                fields.append(v)
        return fields
    except Exception:
        return []


def _gamestate_form_note(fields):
    """P8 の必須形（代入形）を差し戻し・パッチ指示に明記するための文。"""
    return ("【__gameState の書き方（必須）】台帳が宣言した状態フィールド（%s）は、"
            "window.__gameState = function(){ return { ..., %s }; } の代入形で定義し、"
            "宣言フィールドを全て含めて返すこと。裸の function __gameState() 宣言は不可"
            "（静的チェックP8で不合格になる）。" % (
                ", ".join(fields),
                ", ".join("%s: %s" % (f, f) for f in fields)))


def _js_skeleton(code):
    """文字列・コメントの中身を空白に置き換えた骨格（長さと改行は保持）。
    波かっこの数え間違い（文字列内の { } など）を防ぐための前処理。"""
    out = []
    i, n = 0, len(code)
    state = None  # None / quote char / 'line' / 'block'
    while i < n:
        c = code[i]
        nxt = code[i + 1] if i + 1 < n else ""
        if state is None:
            if c == "/" and nxt == "/":
                state = "line"; out.append("  "); i += 2; continue
            if c == "/" and nxt == "*":
                state = "block"; out.append("  "); i += 2; continue
            if c in ("'", '"', "`"):
                state = c; out.append(" "); i += 1; continue
            out.append(c); i += 1; continue
        if state == "line":
            if c == "\n":
                state = None; out.append("\n")
            else:
                out.append(" ")
            i += 1; continue
        if state == "block":
            if c == "*" and nxt == "/":
                state = None; out.append("  "); i += 2; continue
            out.append("\n" if c == "\n" else " "); i += 1; continue
        # string state
        if c == "\\":
            out.append(" ")
            if i + 1 < n:
                out.append("\n" if nxt == "\n" else " ")
            i += 2; continue
        if c == state:
            state = None; out.append(" "); i += 1; continue
        out.append("\n" if c == "\n" else " "); i += 1; continue
    return "".join(out)


def _rebalance_functions(js):
    """関数境界で不足する } を補う決定的救済（タスク106の切り分け結果）。
    タスク106の最終コードは末尾が切れていたのではなく、update() の
    閉じ } が1つ欠けていた（partial.txt と index.html の中身は同一で、
    組み立て側は切っていなかった）。_repair_syntax はエラー行（この
    場合はファイル末尾）周辺しか直せず、_try_balance はゲーム経路に
    繋がっていなかったため、救済不能のまま壊れた版が残った。
    ここでは骨格で深さを数え、次のトップレベル関数が始まる直前（と
    末尾）で不足分の } を補う。補った結果が構文チェックを通らなければ
    採用しない（None を返す）。"""
    import re as _re
    skel_lines = _js_skeleton(js).split("\n")
    lines = js.split("\n")
    if len(skel_lines) != len(lines):
        return None
    fn_start = _re.compile(
        r"^(?:function\s+[A-Za-z_$][\w$]*\s*\(|window\.__gameState\s*=|__gameState\s*=)")
    out = []
    depth = 0
    changed = False
    for idx, sline in enumerate(skel_lines):
        if depth > 0 and fn_start.match(sline):
            out.extend(["}"] * depth)
            changed = True
            depth = 0
        out.append(lines[idx])
        depth += sline.count("{") - sline.count("}")
        if depth < 0:
            return None
    if depth > 0:
        out.extend(["}"] * depth)
        changed = True
    if not changed:
        return None
    cand = "\n".join(out)
    st, _, _ = _syntax_check(cand)
    return cand if st == "ok" else None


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


def _design_gate_for(task):
    """Design-approval gate picture for a task row (2026-12-11).

    Gated by default: game generation tasks (kind=artifact and the
    existing _is_game test, or verify=true so a game request that
    happens to lack the word ゲーム cannot slip through) and
    resume_from tasks. Internal patch
    tasks (patch_of set, including the mechanical fix tasks created
    during generation) inherit the parent's approval. Non-game
    artifacts and text tasks are not gated. An explicit exemption
    (design_exempt + recorded reason) is the only other way through;
    there is no silent bypass. Fail closed if design_stage is
    unavailable for a gated task.
    """
    patch_of = task.get("patch_of")
    gated = bool(task.get("kind") == "artifact"
                 and (patch_of or task.get("resume_from")
                      or task.get("verify") or _is_game(task)))
    exempt = bool(task.get("design_exempt"))
    exempt_reason = task.get("design_exempt_reason") or ""
    if ds is None:
        return {
            "present": False, "valid": None, "ok": None,
            "errors": [], "warnings": [], "summary": "",
            "rejection": "", "hash": None, "approved": False,
            "approval": None, "approval_stale": False,
            "hash_match": False, "gated": gated, "exempt": exempt,
            "exempt_reason": exempt_reason,
            "inherit_from": patch_of,
            "gate_open": not gated,
            "gate_reason_code": "design_stage_unavailable"
            if gated else "not_gated",
            "gate_reason": "設計書ステージが使えないため、"
            "安全側で生成を止めています。" if gated
            else "設計書ゲートの対象外のタスクです。",
        }
    return ds.gate_state(task["id"], gated=gated, exempt=exempt,
                         exempt_reason=exempt_reason,
                         inherit_from=patch_of)


def _park_waiting_design(task_id, gate):
    """Park a gated task until its design is approved. Distinct
    status so resume_waiting_loop (quota 'waiting') never picks it
    up and starts generation on its own."""
    db_exec(
        "UPDATE tasks SET status='waiting_design', result=?, "
        "updated_at=? WHERE id=?",
        ("設計書の承認待ち：%s\n"
         "進め方：POST /api/design/prompt（section指定）で"
         "セクション単位の依頼文を作り、POST /api/tasks/%d/design/"
         "sections/<section> へ1セクションずつ保存（全て揃うと"
         "自動で組み立て・照合）→ 照合合格を確認 → "
         "POST /api/tasks/%d/design/approve で"
         "承認すると生成が始まります（start=false なら開始しません）。"
         "免除する場合は理由付きで "
         "POST /api/tasks/%d/design/exempt を使ってください。"
         % (gate["gate_reason"], task_id, task_id, task_id),
         now_iso(), task_id))


def _gate_public(gate):
    """Gate fields safe/compact for API responses."""
    return {
        "present": gate["present"], "valid": gate["valid"],
        "approved": gate["approved"],
        "approval_stale": gate["approval_stale"],
        "hash_match": gate["hash_match"], "hash": gate["hash"],
        "gated": gate["gated"], "exempt": gate["exempt"],
        "exempt_reason": gate["exempt_reason"],
        "inherit_from": gate["inherit_from"],
        "gate_open": gate["gate_open"],
        "gate_reason_code": gate["gate_reason_code"],
        "gate_reason": gate["gate_reason"],
    }


def _approved_design_for_task(task):
    """Approved design for generation prompts (2026-12-11).
    Returns (design, hash, source_task_id). Only a present +
    valid + approved design counts; exempt tasks and tasks
    without an approved design return (None, None, None) so
    their generation prompts stay exactly as before. Patch tasks
    inherit the parent task's approved design."""
    if ds is None or task.get("design_exempt"):
        return None, None, None
    for tid in (task.get("id"), task.get("patch_of")):
        if tid:
            try:
                design, h = ds.approved_design(tid)
            except Exception:
                design, h = None, None
            if design is not None:
                return design, h, tid
    return None, None, None


def _record_design_use(task_id, design_hash, route, detail=""):
    """Trace which approved design (by hash) a generation prompt
    was built from: artifacts/task-<id>/design_use.json, deduped
    by route+hash+detail so retries do not bloat it."""
    import json as _json
    try:
        d = _artifact_dir(task_id)
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, "design_use.json")
        rows = []
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                rows = _json.load(f)
        key = (route, design_hash, detail)
        if not any((r.get("route"), r.get("design_hash"),
                    r.get("detail")) == key for r in rows):
            rows.append({"at": now_iso(), "route": route,
                         "design_hash": design_hash,
                         "detail": detail})
            with open(path, "w", encoding="utf-8") as f:
                _json.dump(rows, f, ensure_ascii=False, indent=2)
    except Exception as _e:
        print("design use record failed: %r" % _e, flush=True)


def _design_ctx_for_function(task, name, route, budget=1400,
                             with_examples=True):
    design, h, _src = _approved_design_for_task(task)
    if design is None:
        return ""
    _record_design_use(task["id"], h, route, name)
    return ds.design_context_for_function(
        design, name, budget=budget, with_examples=with_examples)


def _design_ctx_overview(task, route, budget=2200):
    design, h, _src = _approved_design_for_task(task)
    if design is None:
        return ""
    _record_design_use(task["id"], h, route)
    return ds.design_context_overview(design, budget=budget)


def _fit_design_prompt(head, design_ctx, tail_parts, limit=3850):
    """Assemble a generation prompt keeping the design contract
    intact: tail parts (feedback, decls, sig list, request text)
    are trimmed first; design_ctx is never trimmed here (its
    builder already budgeted it)."""
    parts = [head] + ([design_ctx] if design_ctx else []) \
        + [t for t in tail_parts if t]
    text = "\n\n".join(parts)
    idx = len(parts) - 1
    while len(text) > limit and idx >= 1:
        if design_ctx and parts[idx] is design_ctx:
            idx -= 1
            continue
        excess = len(text) - limit
        part = parts[idx]
        if len(part) > excess + 30:
            parts[idx] = part[:len(part) - excess - 20] \
                + "\n…（長さ制限のため省略）"
        else:
            parts[idx] = ""
        text = "\n\n".join(p for p in parts if p)
        idx -= 1
    return text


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
    "consumeTap()（タップされた瞬間だけ true を返す）, onTap(x,y) を定義するとタップ時に呼ばれる, clamp(v,a,b), rand(a,b), hit(a,b)（矩形の当たり判定。対象は {x, y, w, h} 形式のオブジェクト専用で、ゲーム内のオブジェクトも必ず x, y, w, h で持つこと。width/height は使わない）。"
    "書くのは：状態の変数宣言と、function init(){}、function update(dt){}、function draw(){} の3関数が基本です（必要な補助関数を足してもよい。dtはミリ秒）。"
    "禁止：HTML、canvasの取得、addEventListener、requestAnimationFrame、独自のループ、土台と同じ名前（ctx,W,H,keys,pointer,clamp,rand,hit,consumeTap）の再宣言。"
    "状態は、ゲームに存在する要素について player, enemies, obstacles, shurikens（飛び道具）, score, gameOver という名前の変数で保持すること（無い要素は宣言しなくてよい。決定的プローブが読むので独自の名前にしないこと）。"
    "【状態公開（必須）】ゲーム状態を外から読める形で公開すること：window.__gameState = function(){ return {player: player, enemies: enemies, obstacles: obstacles, score: score, gameOver: gameOver}; } のように、プレイヤー・敵の位置（x, y, w, h形式。敵は alive フラグ）、点数、終了フラグを返す関数を定義すること（無い要素は空配列や null でよい）。決定的プローブ（状態を直接置いて検証するテスト）がこの関数と変数を読みます。"
    "敵の生死フラグは alive のみを使うこと（active は使わない）。地面のあるゲームでは敵は地面の上面（y=700）に接して出すこと（浮かせない）。"
    "【シューティングの場合の追加契約（横スクロールシューティング）】状態変数として bullets（自機の弾の配列）, missiles（敵ミサイルの配列）, items（パワーアップアイテムの配列）, kills（撃墜数）, shield（盾の残り回数、初期0）, shotLevel（弾の数レベル、初期1）, playerSpeed（機体の追従速度を表す数値） を必ず宣言し、window.__gameState では player, enemies, obstacles, bullets, missiles, items, kills, shield, shotLevel, playerSpeed, score, gameOver の全部を返すこと。score は撃墜数 kills と同じ値を常に保持すること。"
    "敵は右端（x=W付近）から出現して左へ進むこと（地面に接するルールはシューティングには適用しない）。上下の画面端に機体が当たったら、画面内に押し戻すのではなく即ゲームオーバーにすること（盾があっても防げない）。左右端はゲームオーバーにせず、機体が画面外へ出ないよう止めること。"
    "盾は敵・ミサイルの被弾専用で、被弾するごとに即座に1回分消費すること（無敵時間は付けない）。3回当たったら盾は壊れ（shieldが0）、次の被弾でゲームオーバー。パワーアップ効果はアイテムの種類（type）で決めること（取得時の再抽選は禁止）：type 0（マゼンタ #f0f）＝弾アップ（shotLevelを+1し、発射処理が shotLevel を読んで実際に弾の本数や軌道が変わること。変数を増やすだけで発射が変わらない実装は禁止）／type 1（緑 #0f0）＝スピードアップ（playerSpeedを+50し、相対移動の移動量に playerSpeed/300 の倍率として効かせること。playerSpeed 300 が倍率1.0、上限は600）／type 2（水色 #0ff）＝盾（shieldを3にする）。アイテム取得の瞬間には、効果名（SHOT UP!／SPEED UP!／SHIELD!）を画面に短時間表示すること（fillText で描くこと）。"
    "【関数サイズ（必須）】1関数は1,700字以内を目安とし、1,900字を超える関数は作らないこと。描画や当たり判定のような大きな仕事は、最初から複数の小さな関数に分割して設計すること（分割した関数もそれぞれ上限以内に収める）。上限を超えた関数は静的チェック（P6）で不合格となり、分割して作り直しになります。"
    "出力はJavaScriptコードだけ。前置き・説明・コードフェンスは禁止です。"
)


def _checklist_verify(task, code):
    """Shion's spec checklist. Phase 1 (2026-12-08): returns
    (status, ng_lines) so an error / not-run check is never read as a
    pass (task 102 completed while this check had errored).
    status: 'pass' (a review was actually returned), 'error' (the
    employee call failed), 'not_run' (no review and no error code)."""
    shion = EMP_BY_ID["shion"]
    review, err = call_employee(
        task["id"], shion,
        "次のゲームのコードが依頼の仕様を満たしているか検証してください。仕様の要件を1つずつ取り上げ、"
        "各行を『OK: 要件』または『NG: 要件 — 理由』の形式だけで答えてください（他の文章は書かないこと）。\n\n依頼：%s\n\nコード：\n%s"
        % (task["content"], code[:2600]),
    )
    if not review:
        return ("error" if err else "not_run"), None
    return "pass", [ln.strip() for ln in review.split("\n") if ln.strip().startswith("NG")]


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
    content, error = _gen_call_retry_engine(task["id"], builder, engine, system, user_text, "syntax-repair")
    if not content:
        return None
    fixed = _strip_code(content).replace("//CONTINUE", "").replace("//END", "").strip()
    if not fixed or len(fixed) > len(region) * 3 + 200:
        return None
    new_js = "\n".join(lines[:lo] + [fixed] + lines[hi:])
    st, _, _ = _syntax_check(new_js)
    return new_js if st == "ok" else None



def _gen_one(task_id, builder, rotation, system, user_text, label,
             demote=()):
    """エンジンを持ち回しながら1回生成する。一時エラーは同一エンジンで
    再試行してから次のエンジンへ（_gen_call_resilient、2026-12-09）。"""
    return _gen_call_resilient(task_id, builder, rotation, system,
                               user_text, label, demote=demote)


def _accept_func_body(name, cand, require_extract=False):
    """生成テキストから対象関数の本体を取り出し、構文チェックと形式
    （function 名前( で始まること。__gameState のみ代入形も可）を
    満たせば本体を返し、満たさなければ None を返す。関数単位生成の
    個別生成・まとめ生成で共用する。require_extract=True のときは
    抽出できた場合だけ受理する（まとめ生成で他関数の混入を防ぐ）。"""
    import re as _re
    cand = _strip_code(cand)
    ext = _extract_functions(cand)
    if name in ext:
        a, b = ext[name]
        cand = cand[a:b]
    elif require_extract:
        return None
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
    _form_ok = ("function %s(" % name) in cand
    if name == "__gameState" and not _form_ok:
        # __gameState のみ代入形も受理する（P8の必須形）。他の
        # 関数では代入形は従来通り受理しない。
        _form_ok = bool(_re.search(r"(?:window\s*\.\s*)?__gameState\s*=\s*function\s*\(", cand))
    if st == "ok" and _form_ok:
        return cand
    return None


_FUNC_BATCH_MAX = 3


def _is_small_func(name, role):
    """まとめ生成に回せる小さい関数か（名前・役割からの決定的判定）。
    大きくなりやすい中核関数（init/update/draw系、描画・当たり判定・
    初期化を担うもの）は対象にせず、従来通り個別生成する。"""
    _ln = (name or "").lower()
    if _ln in ("init", "update", "draw", "checkcollisions"):
        return False
    if _ln.startswith("draw") or _ln.startswith("update"):
        return False
    _role = role or ""
    if any(w in _role for w in ("描画", "当たり判定", "初期化")):
        return False
    return True


def _single_function_prompt(task, name, args, role, decls, sig_list,
                            feedback=""):
    """Prompt for one function. With an approved design, that
    function's contract + related numbers are included and kept
    intact when fitting the per-message limit (feedback / sig
    list / decls shrink first). Without one, the prompt is the
    legacy text unchanged."""
    head = (
        "次の関数のコードだけを出力してください（この関数以外は書かない。前置き・説明・コードフェンス禁止）。\n"
        "関数：%s(%s) — %s\n40行以内・1,700字以内（上限1,900字。超えると静的チェックP6で不合格になり、分割して作り直しになる）、コメントなし。宣言部にある名前だけを使い、新しい名前を発明しないこと。"
        % (name, args, role))
    ctx = _design_ctx_for_function(task, name, "function")
    if not ctx:
        ut = (head + "\n\n宣言部：\n%s\n\n関数一覧：\n%s\n\n依頼：%s"
              % (decls, sig_list, task["title"]))
        if feedback:
            ut += "\n\n【差し戻し】\n" + feedback
    else:
        ut = _fit_design_prompt(head, ctx, [
            "宣言部：\n" + decls,
            "関数一覧：\n" + sig_list,
            "依頼：" + task["title"],
            ("【差し戻し】\n" + feedback) if feedback else "",
        ])
    if name == "__gameState":
        ut += ("\n【__gameState の書き方（必須）】この関数だけは宣言形ではなく、"
               "window.__gameState = function(){ return { ... }; }; の代入形で書くこと"
               "（静的チェックP8が代入形を必須としている）。function __gameState( とは書かないこと。")
    return ut


def _gen_single_function(task, builder, rotation, system, name, args, role,
                         decls, sig_list, feedback=""):
    """関数1個を個別生成する（最大2試行）。戻り値は (本体, エラー)。
    成功したら (本体, None)、失敗したら (None, エラー文字列)。
    プロンプトと受理条件は従来の関数単位生成と同一。feedback が
    あれば単体テスト等の差し戻し文として末尾に付ける。"""
    task_id = task["id"]
    ut = _single_function_prompt(task, name, args, role, decls,
                                 sig_list, feedback=feedback)
    for _try in range(2):
        if _try == 0:
            ut_try = ut
        elif name == "__gameState":
            ut_try = ut + "\n（注意：宣言部や他の関数は絶対に書かず、window.__gameState = function( から書き始めること）"
        else:
            ut_try = ut + "\n（注意：宣言部や他の関数は絶対に書かず、function %s( から書き始めること）" % name
        text, ferr = _gen_one(task_id, builder, rotation, system, ut_try,
                              "game-func-" + name,
                              demote=GAME_LAST_RESORT_ENGINES)
        if not text:
            print("per-function: %s gen failed: %r" % (name, ferr), flush=True)
            return None, ferr
        body = _accept_func_body(name, text)
        if body is not None:
            return body, None
        print("per-function: %s syntax/extraction failed (try %d): %r" % (name, _try, text[:200]), flush=True)
    return None, "SYNTAX_OR_EXTRACTION_FAILED"


def _gen_func_batch(task, builder, rotation, system, batch, decls, sig_list):
    """小さい関数を最大 _FUNC_BATCH_MAX 個までまとめて1回で生成する
    （呼び出し回数削減、2026-12-09）。戻り値は {関数名: 本体} で、
    抽出・構文・形式を通過したものだけを含む。通過しなかった関数は
    呼び出し側が個別生成にフォールバックする。"""
    task_id = task["id"]
    _lines = "\n".join("%s(%s) — %s" % f for f in batch)
    _head = (
        "次の%d個の関数のコードだけを出力してください（これら以外の関数は書かない。前置き・説明・コードフェンス禁止）。\n"
        "各関数は「function 関数名(」で始め、関数ごとに分けて書くこと。\n"
        "各関数とも40行以内・1,700字以内（上限1,900字。超えると静的チェックP6で不合格になる）、コメントなし。宣言部にある名前だけを使い、新しい名前を発明しないこと。"
        % len(batch))
    _ctxs = [_design_ctx_for_function(task, f[0], "function-batch",
                                      budget=550,
                                      with_examples=False)
             for f in batch]
    _ctx = "\n".join(c for c in _ctxs if c)
    if not _ctx:
        ut = (_head + "\n\n対象関数：\n%s\n\n宣言部：\n%s\n\n"
              "関数一覧：\n%s\n\n依頼：%s"
              % (_lines, decls, sig_list, task["title"]))
    else:
        ut = _fit_design_prompt(_head, _ctx, [
            "対象関数：\n" + _lines,
            "宣言部：\n" + decls,
            "関数一覧：\n" + sig_list,
            "依頼：" + task["title"],
        ])
    if any(f[0] == "__gameState" for f in batch):
        ut += ("\n【__gameState の書き方（必須）】この関数だけは宣言形ではなく、"
               "window.__gameState = function(){ return { ... }; }; の代入形で書くこと"
               "（静的チェックP8が代入形を必須としている）。function __gameState( とは書かないこと。")
    _label = "game-func-batch-" + "+".join(f[0] for f in batch)
    text, ferr = _gen_one(task_id, builder, rotation, system, ut, _label,
                          demote=GAME_LAST_RESORT_ENGINES)
    if not text:
        print("per-function: batch %s gen failed: %r" % (_label, ferr), flush=True)
        return {}
    out = {}
    for name, _args, _role in batch:
        body = _accept_func_body(name, text, require_extract=True)
        if body is not None:
            out[name] = body
        else:
            print("per-function: batch member %s not usable; fallback to single" % name, flush=True)
    return out


def _gen_game_by_functions(task, builder, rotation, system):
    """関数単位生成（2026-12-04、ChatGPT/Grok両検証の提案で導入）：
    1) 宣言部と関数一覧（署名つき）を先に決める 2) 関数ごとに生成して個別に構文チェック
    3) 機械的に組み立てる。失敗したら ("", "") を返し、呼び出し側が従来方式（継ぎ足し生成）に倒す。"""
    import re as _re
    task_id = task["id"]
    _manifest_head = (
        "次のゲームについて、コードはまだ書かず、設計だけを次の形式で出力してください。\n"
        "=== DECLS ===\n（状態変数と定数の宣言だけを let/const で書く。必要な状態はすべてここで宣言すること）\n"
        "=== FUNCS ===\n（関数ごとに1行：関数名(引数): 役割。init() / update(dt) / draw() は必須。他に必要な関数だけ追加し、最大12個まで）\n"
        "【関数サイズの設計ルール（必須）】1関数は1,700字以内に収まるよう、最初から役割を小さく分けて設計すること。描画（draw）や当たり判定（checkCollisions）のような大きな仕事は、最初から複数の関数に分割して FUNCS に登録すること。1,900字を超える関数は作らない（静的チェックP6で不合格になり、分割して作り直しになる）。")
    _design_ctx = _design_ctx_overview(task, "manifest")
    if not _design_ctx:
        manifest_text = (_manifest_head + "\n\n依頼：%s\n%s"
                         % (task["title"], task["content"]))
    else:
        # Approved design decides names/contracts: the manifest
        # must transcribe it, not re-invent a function split.
        manifest_text = _fit_design_prompt(
            _manifest_head
            + "\n【承認済み設計書がある場合】FUNCS は設計書の関数契約"
              "通りの関数名・引数で全件登録すること（init/update/draw"
              "が設計書に無い場合は土台必須のため追加してよい）。"
              "DECLS は設計書の状態表通りの名前・初期値で宣言すること。",
            _design_ctx,
            ["依頼：%s\n%s" % (task["title"], task["content"])])
    mtext, merr = _gen_one(task_id, builder, rotation, system, manifest_text, "game-manifest", demote=GAME_LAST_RESORT_ENGINES)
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
    funcs = funcs[:12]
    sig_list = "\n".join("%s(%s): %s" % f for f in funcs)
    if us is not None:
        # 単体テスト方式（2026-12-10、設計書 function-unit-test-design.md）:
        # 名前表を凍結し、関数ごとに契約テストを通してから組み立てる。
        return _gen_game_by_functions_unit(task, builder, rotation, system,
                                           decls, funcs, sig_list)
    bodies = {}
    # 大きくなりやすい中核関数は従来通り個別生成し、小さい関数だけ
    # まとめ生成する（呼び出し回数削減、2026-12-09）。まとめ生成で
    # 取り込めなかった関数は個別生成にフォールバックするので、
    # まとめ化で品質は落とさない。
    _small = [f for f in funcs if _is_small_func(f[0], f[2])]
    _big = [f for f in funcs if not _is_small_func(f[0], f[2])]
    for name, args, role in _big:
        body, _err = _gen_single_function(task, builder, rotation, system,
                                          name, args, role, decls, sig_list)
        if body is None:
            return "", ""
        bodies[name] = body
    for _i in range(0, len(_small), _FUNC_BATCH_MAX):
        _batch = _small[_i:_i + _FUNC_BATCH_MAX]
        _got = {}
        if len(_batch) >= 2:
            _got = _gen_func_batch(task, builder, rotation, system,
                                   _batch, decls, sig_list)
        for name, args, role in _batch:
            if name in _got:
                bodies[name] = _got[name]
                continue
            body, _err = _gen_single_function(task, builder, rotation, system,
                                              name, args, role, decls, sig_list)
            if body is None:
                return "", ""
            bodies[name] = body
    js = decls + "\n" + "\n".join(bodies[f[0]] for f in funcs)
    return js, "関数単位"


def _engine_of_label(task_id, label):
    """executions から、成功した生成ラベルに対応するエンジン名を引く
    （成功時は content 列にラベルが残る）。無ければ None。"""
    try:
        rows = db_query(
            "SELECT engine_id FROM executions WHERE task_id=? AND content=? "
            "ORDER BY id DESC LIMIT 1", (task_id, label))
        if rows:
            return rows[0]["engine_id"]
    except Exception:
        pass
    return None


def _write_unit_results(task_id, records):
    """単体テスト方式の記録（設計書9節：誰が作った関数が何回で
    単体テストを通ったか）を unit_results.json へマージ保存する。"""
    import json as _json
    try:
        d = _artifact_dir(task_id)
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, "unit_results.json")
        data = {}
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                data = _json.load(f)
        for name, meta in (records or {}).items():
            data[name] = dict(meta or {})
        with open(path, "w", encoding="utf-8") as f:
            _json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception as _e:
        print("unit results write failed: %r" % _e, flush=True)


def _gen_function_unit(task, builder, base_rotation, system, name, args,
                       role, decls, sig_list, contracts_by_func, interface):
    """関数1個を、難易度で割り振ったエンジンで生成し、その関数の
    契約テスト（単体テスト）を通す（設計書3・4・9節）。
    戻り値 (body, status, meta)。status:
      ok     … 生成でき、契約があれば単体テスト合格
      parked … 担当エンジン不在／枠切れで今は作れない（設計書9節の
               パーク。タスク全体は止めず、翌日に持ち越す）
      failed … エンジンはあるのに生成／単体テストを通せなかった
    作り直しは最大2回（プールごと）。高難易度で担当プールが無い／
    尽きた場合は、格下プール（workers-ai）で最大2回まで試し、
    それでもダメならパークする。"""
    task_id = task["id"]
    fn = None
    if interface:
        for f in interface.get("functions") or []:
            if f["name"] == name:
                fn = f
                break
    diff = (fn or {}).get("difficulty") or us.assign_difficulty(name, role)
    contracts = (contracts_by_func or {}).get(name) or []
    pools = []
    cand = [e for e in us.engine_candidates(diff) if e in base_rotation]
    if cand:
        pools.append(cand)
    if diff == "high":
        lower = [e for e in us.LOWER_TRIAL_ENGINES
                 if e in base_rotation and e not in cand]
        if lower:
            pools.append(lower)
    if not pools:
        return None, "parked", {"difficulty": diff, "attempts": 0,
                                "engine": None, "unit": "not_run",
                                "reason": "担当エンジン不在"}
    attempts = 0
    feedback = ""
    last_err = None
    unit_fails = []
    for pool in pools:
        for _try in range(2):
            body, err = _gen_single_function(
                task, builder, list(pool), system, name, args, role,
                decls, sig_list, feedback=feedback)
            attempts += 1
            if body is None:
                last_err = err
                if err in QUOTA_ERRORS:
                    break  # このプールは尽きた。次のプール／パークへ
                continue
            if contracts:
                ur = (us.run_unit_tests(task_id, interface, contracts,
                                        {name: body}).get(name) or {})
                if not ur.get("ok"):
                    unit_fails = ur.get("failures") or []
                    feedback = ("前回の生成はその関数の単体テスト（契約）で"
                                "不合格でした。契約を満たすよう、その関数だけを"
                                "作り直してください：\n"
                                + "\n".join(unit_fails[:4]))
                    last_err = "UNIT_TEST_FAILED"
                    continue
            return body, "ok", {
                "difficulty": diff, "attempts": attempts,
                "engine": _engine_of_label(task_id, "game-func-" + name) or pool[0],
                "unit": "passed" if contracts else "no_contract"}
    if last_err in QUOTA_ERRORS:
        return None, "parked", {"difficulty": diff, "attempts": attempts,
                                "engine": None, "unit": "not_run",
                                "reason": "担当エンジンの枠切れ (%s)" % last_err}
    return None, "failed", {"difficulty": diff, "attempts": attempts,
                            "engine": None,
                            "unit": "failed" if unit_fails else "not_run",
                            "reason": str(last_err),
                            "unit_failures": unit_fails[:4]}


def _gen_game_by_functions_unit(task, builder, rotation, system, decls,
                                funcs, sig_list):
    """単体テスト方式の関数単位生成（2026-12-10、設計書
    function-unit-test-design.md 1〜5・9節）。
    マニフェストを名前表（interface.json）に格上げして凍結し、
    契約（contracts.json）を生成前に作り、関数ごとに
    「生成→単体テスト」を通してから組み立てる。
    戻り値 (js, mode): 成功 ("...", "関数単位（単体テスト方式）") /
    ハード失敗 ("", "")（呼び出し側が従来方式へ倒す） /
    パーク ("", "parked")（合格済み関数は unit_bodies.json に保存済み）。"""
    import json as _json
    import re as _re
    task_id = task["id"]
    d = _artifact_dir(task_id)
    ledger = None
    _rp = os.path.join(d, "requirements.json")
    if os.path.exists(_rp):
        try:
            with open(_rp, encoding="utf-8") as f:
                ledger = _json.load(f)
        except Exception:
            ledger = None
    probes_list = None
    _pp = os.path.join(d, "probes.json")
    if os.path.exists(_pp):
        try:
            with open(_pp, encoding="utf-8") as f:
                probes_list = (_json.load(f) or {}).get("probes")
        except Exception:
            probes_list = None
    interface = us.build_interface(task_id, decls, funcs, ledger=ledger,
                                   probes=probes_list)
    try:
        us.save_interface(task_id, interface)
    except Exception as _e:
        print("interface save failed: %r" % _e, flush=True)
    contracts = us.build_contracts(interface, probes=probes_list)
    try:
        us.save_contracts(task_id, contracts)
    except Exception as _e:
        print("contracts save failed: %r" % _e, flush=True)
    contracts_by_func = {}
    for c in contracts:
        contracts_by_func.setdefault(c["function"], []).append(c)
    # 生成プロンプトへ名前表を同梱する（設計書2節）。宣言部＋関数一覧は
    # 従来どおり各プロンプトに入るが、状態・定数・状態公開キーと
    # 難易度・担当ルールまで含む正本は名前表なので、要約を system に足す。
    try:
        _tbl = ["【名前表（interface.json に凍結済み。これが唯一の正本）】",
                "関数: " + " / ".join(
                    "%s(%s)" % (f["name"], f.get("args_raw") or "")
                    for f in interface["functions"]),
                "状態: " + ", ".join(e["name"] for e in interface["state"]),
                "定数: " + ", ".join(e["name"] for e in interface["constants"]),
                "__gameState の返却キー: " + ", ".join(interface["gamestate_keys"]),
                "名前表に無い名前（関数・変数・定数）は絶対に使わないこと。"]
        system = system + "\n" + "\n".join(_tbl)
    except Exception:
        pass
    bodies, parked, hard_fail, records = {}, [], [], {}
    _small = [f for f in funcs if _is_small_func(f[0], f[2])]
    _big = [f for f in funcs if not _is_small_func(f[0], f[2])]
    # 小さい関数は先にまとめ生成し（呼び出し削減）、単体テストで
    # 落ちたものだけ個別生成にフォールバックする。
    batch_bodies = {}
    for _i in range(0, len(_small), _FUNC_BATCH_MAX):
        _batch = _small[_i:_i + _FUNC_BATCH_MAX]
        if len(_batch) >= 2:
            batch_bodies.update(_gen_func_batch(
                task, builder, rotation, system, _batch, decls, sig_list))

    def _accept(name, body, status, meta):
        records[name] = meta
        if status == "ok":
            bodies[name] = body
        elif status == "parked":
            parked.append(name)
        else:
            hard_fail.append(name)

    for name, args, role in _big:
        body, status, meta = _gen_function_unit(
            task, builder, rotation, system, name, args, role, decls,
            sig_list, contracts_by_func, interface)
        _accept(name, body, status, meta)
    for name, args, role in _small:
        body = batch_bodies.get(name)
        if body is not None:
            cs = contracts_by_func.get(name) or []
            if cs:
                ur = (us.run_unit_tests(task_id, interface, cs,
                                        {name: body}).get(name) or {})
                if not ur.get("ok"):
                    body = None  # 個別生成で作り直す
                else:
                    _beng = None
                    try:
                        _rows = db_query(
                            "SELECT engine_id FROM executions WHERE task_id=? "
                            "AND content LIKE 'game-func-batch-%' "
                            "AND content LIKE ? ORDER BY id DESC LIMIT 1",
                            (task_id, "%" + name + "%"))
                        if _rows:
                            _beng = _rows[0]["engine_id"]
                    except Exception:
                        pass
                    records[name] = {
                        "difficulty": us.assign_difficulty(name, role),
                        "attempts": 1, "unit": "passed", "engine": _beng}
                    bodies[name] = body
                    continue
            else:
                records[name] = {"difficulty": us.assign_difficulty(name, role),
                                 "attempts": 1, "unit": "no_contract",
                                 "engine": None}
                bodies[name] = body
                continue
        if body is None:
            body, status, meta = _gen_function_unit(
                task, builder, rotation, system, name, args, role, decls,
                sig_list, contracts_by_func, interface)
            _accept(name, body, status, meta)
    _write_unit_results(task_id, records)
    if hard_fail:
        print("unit-stage: hard failures: %r" % hard_fail, flush=True)
        return "", ""
    if parked:
        try:
            with open(os.path.join(d, "unit_bodies.json"), "w", encoding="utf-8") as f:
                _json.dump({"decls": decls, "bodies": bodies,
                            "parked": parked}, f, ensure_ascii=False, indent=2)
            with open(os.path.join(d, "parked.json"), "w", encoding="utf-8") as f:
                _json.dump({"functions": parked, "at": now_iso()},
                           f, ensure_ascii=False, indent=2)
        except Exception as _e:
            print("parked save failed: %r" % _e, flush=True)
        return "", "parked"
    js = decls + "\n" + "\n".join(bodies[f[0]] for f in funcs)
    # 読み書きする関数の対応は、本文が揃った後に interface_full.json
    # へ補足として記録する（凍結した名前表 itself は書き換えない）。
    try:
        import copy as _copy
        full = _copy.deepcopy(interface)
        for entry in full.get("state") or []:
            nm = entry["name"]
            pat = _re.compile(r"(?<![\w$.])" + _re.escape(nm) + r"(?![\w$])")
            readers, writers = [], []
            for fn_name, body in bodies.items():
                for m in pat.finditer(body):
                    tail = body[m.end():m.end() + 24].lstrip()
                    head = body[max(0, m.start() - 24):m.start()].rstrip()
                    is_write = (tail.startswith(("++", "--", "+=", "-=", "*=", "/="))
                                or head.endswith(("++", "--"))
                                or (tail.startswith("=") and not tail.startswith(("==", "=>"))))
                    (writers if is_write else readers).append(fn_name)
                    break
            entry["readers"] = sorted(set(readers))
            entry["writers"] = sorted(set(writers))
        with open(os.path.join(d, "interface_full.json"), "w", encoding="utf-8") as f:
            _json.dump(full, f, ensure_ascii=False, indent=2)
    except Exception as _e:
        print("interface_full write failed: %r" % _e, flush=True)
    return js, "関数単位（単体テスト方式）"


def _ledger_ai_extract(task_id, raw_text):
    """Verification-side (shion) one-shot requirement extraction for
    the Phase 2 ledger. Returns a list of requirement dicts or None.
    game_probe calls this at most once per task, and only when the
    deterministic extraction lacks inputs or a win/lose requirement.
    The generation role (kai) is never used for extraction."""
    import json as _json
    try:
        shion = EMP_BY_ID["shion"]
        prompt = (
            "次のゲーム依頼文から、検証すべき要求をJSON配列だけで答えてください"
            "（説明文・コードフェンス禁止）。各要素は "
            "{\"category\": \"input_response|state_transition|visible_feedback|"
            "opponent_autonomy|collision|win_lose|hold_release|directional|"
            "ui_sync|initial\", \"description\": \"要求\", "
            "\"precondition\": \"前提\", \"action\": \"操作\", "
            "\"expected_state\": \"期待する状態変化\", "
            "\"observable\": \"画面で観測できる結果\", "
            "\"input\": \"キー名など\"} の形式にしてください。\n\n依頼文:\n%s"
            % raw_text[:3000])
        content, err = call_employee(task_id, shion, prompt)
        if not content:
            return None
        t = content.strip()
        i, j = t.find("["), t.rfind("]")
        if i < 0 or j <= i:
            return None
        data = _json.loads(t[i:j + 1])
        return data if isinstance(data, list) else None
    except Exception as e:
        print("ledger ai extract failed: %r" % e, flush=True)
        return None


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
    _has_design = _approved_design_for_task(task)[0] is not None
    if _has_design and not sheet:
        # The approved design supersedes the spec sheet; asking
        # for a second, possibly conflicting set of numbers would
        # only create contradictions (and spend a call).
        print("spec sheet skipped: approved design present "
              "task=%s" % task_id, flush=True)
    if not sheet and attempt == 1 and not resume and not _has_design:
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
    # 仕様固定＋プローブ先行・凍結（2026-12-06）: 生成前にルールID付き仕様JSONと
    # 決定的プローブを作って保存する。プローブの中身は生成プロンプトに含めない。
    if gp is not None and attempt == 1 and not resume:
        try:
            _spec, _probes = gp.create_spec_and_probes(
                task_id, task, sheet,
                ai_extract=lambda _raw: _ledger_ai_extract(task_id, _raw))
            system += "\n【固定仕様】ルールID付き仕様を spec.json に固定済み（%s）。仕様の数字とルールを必ず守ること。" % (
                ", ".join("%s:%s" % (r["id"], r["description"]) for r in _spec["rules"]))
        except Exception as _e:
            print("spec/probe creation failed: %r" % _e, flush=True)
    # 台帳宣言フィールドの公開形を生成前に明示（2026-12-09, task 105）:
    # requirements.json が hp_fields / state_fields を宣言している場合、
    # その全フィールドを代入形 window.__gameState = function(){...} で
    # 返すよう契約へ追記する。タスク105では裸の function __gameState()
    # 宣言で返され、P8 が5周発火して修正ループを使い切った。宣言
    # フィールドが無いタスク（既存ジャンル等）では何も追記しない。
    try:
        import json as _json_l
        _req_path = os.path.join(_artifact_dir(task_id), "requirements.json")
        if os.path.exists(_req_path):
            with open(_req_path, encoding="utf-8") as _rf:
                _req = _json_l.load(_rf)
            _ledger_fields = []
            for _v in (_req.get("hp_fields") or {}).values():
                if isinstance(_v, str) and _v not in _ledger_fields:
                    _ledger_fields.append(_v)
            for _v in (_req.get("state_fields") or []):
                if isinstance(_v, str) and _v not in _ledger_fields:
                    _ledger_fields.append(_v)
            if _ledger_fields:
                system += (
                    "\n【状態フィールド公開（必須・台帳宣言）】台帳が宣言した状態フィールド：%s。"
                    "これらは window.__gameState = function(){ return { ..., %s }; } の代入形で定義し、"
                    "宣言フィールドを全て含めて返すこと。裸の function __gameState() 宣言は不可"
                    "（静的チェックP8で不合格になる）。" % (
                        ", ".join(_ledger_fields),
                        ", ".join("%s: %s" % (f, f) for f in _ledger_fields)))
    except Exception as _e:
        print("ledger fields contract append failed: %r" % _e, flush=True)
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
        if gen_mode == "parked":
            # 設計書9節のパーク: 担当エンジン不在で作れない関数だけを
            # 未完として置き、タスクは failed にせず waiting で終える。
            # 単体テスト合格済みの関数は unit_bodies.json に保存済みで、
            # 翌日以降 resume_from でパーク分だけを続けられる。
            _parked_names = []
            try:
                import json as _json_p
                _pp = os.path.join(_artifact_dir(task_id), "parked.json")
                if os.path.exists(_pp):
                    with open(_pp, encoding="utf-8") as _pf:
                        _parked_names = (_json_p.load(_pf) or {}).get("functions") or []
            except Exception:
                pass
            db_exec("UPDATE tasks SET status='waiting', result=?, updated_at=? WHERE id=?",
                    ("一部の関数（%s）が担当エンジン不在のため未完のまま置いてあります（パーク）。単体テスト合格済みの関数は保存済みです。枠が回復したら再開（resume_from=%d）でパーク分だけを続けて作れます。"
                     % (", ".join(_parked_names) or "不明", task_id),
                     now_iso(), task_id))
            return
        if js_pf:
            js = js_pf
            complete = True
            try:
                _save_game(task_id, js, _load_shell().replace("/*__GAME_CODE__*/", js))
            except Exception:
                pass
    while not complete and gen_calls < 6:
        if not js:
            _whole_head = (
                "次の依頼のゲームについて、土台に差し込むJavaScriptだけを出力してください。"
                "全体は短く簡潔に（目安200行以内）。1回で終わらない場合は、必ず関数の終わり（}）で止めて最後に //CONTINUE とだけ書いてください（文の途中で止めない）。"
                "完成したら最後に //END を付けてください。")
            _ctx = _design_ctx_overview(task, "whole")
            if not _ctx:
                user_text = (_whole_head + "\n\n依頼：%s\n%s"
                             % (task["title"], task["content"]))
            else:
                user_text = _fit_design_prompt(_whole_head, _ctx, [
                    "依頼：%s\n%s" % (task["title"],
                                       task["content"])])
        else:
            _cont_head = (
                "続きです。次の関数から再開してください（前の末尾の繰り返し・文の途中からの再開は禁止）。"
                "先頭で宣言した名前はそのまま使い、新しい名前を発明しないこと。"
                "完成したら最後に //END、終わらなければ //CONTINUE を付けてください。")
            _ctx = _design_ctx_overview(task, "whole-continue",
                                        budget=1400)
            if not _ctx:
                user_text = (_cont_head
                             + "\n\n依頼：%s\n\n先頭（宣言部）：\n%s"
                               "\n\n前回の末尾：\n%s"
                             % (task["title"], js[:1000],
                                js[-1200:]))
            else:
                user_text = _fit_design_prompt(_cont_head, _ctx, [
                    "依頼：" + task["title"],
                    "先頭（宣言部）：\n" + js[:1000],
                    "前回の末尾：\n" + js[-1200:],
                ])
        content, error = _gen_call_resilient(task_id, builder, rotation,
                                             system, user_text, "game-part",
                                             demote=GAME_LAST_RESORT_ENGINES)
        if content:
            gen_calls += 1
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
        # 生成段階で失敗した周（タスク107：第5周で ENGINE_DAILY_NEURON_LIMIT）。
        # この周では成果物を保存していないため、ディスク上の成果物は
        # 直近にゲート判定した版のまま。その到達度より高い最良版が
        # あれば書き戻してから失敗にする。
        _best_note, _best_path = _restore_best_artifact(
            task_id, _load_last_gate_score(task_id))
        if _best_path:
            db_exec("UPDATE tasks SET status='failed', result=?, artifact_path=?, updated_at=? WHERE id=?",
                    ("ゲームの生成に失敗しました（%s）。%s" % (error, _best_note), _best_path, now_iso(), task_id))
        else:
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
        else:
            # AI修復で直らなかった場合の決定的救済：関数境界で不足する
            # } を補う（タスク106：update() の閉じ } 欠けはエラー行が
            # ファイル末尾になるため行範囲修復では直せなかった）。
            rebalanced = _rebalance_functions(js)
            if rebalanced:
                print("rebalance rescue applied for task %s" % task_id, flush=True)
                js = rebalanced
                assembled = shell.replace("/*__GAME_CODE__*/", js)
    art_path = _save_game(task_id, js, assembled)
    url = "/artifacts/%d/" % task_id
    if not complete:
        if error in ("ENGINE_QUOTA_EXHAUSTED", "PROVIDER_QUOTA"):
            db_exec("UPDATE tasks SET status='waiting', result=?, artifact_path=?, updated_at=? WHERE id=?",
                    ("無料枠に当たったため途中までで止めました。枠が回復したら自動で続きを作ります。\n開く（途中まで）：%s" % url, art_path, now_iso(), task_id))
        else:
            # ここで保存した版はゲート未判定の途中版。到達度が記録済みの
            # 最良版があれば、成果物（index.html）だけ最良版に差し替える。
            # partial.txt は触らない（「続きを作る」の再開土台を壊さない）。
            _best_note, _best_path = _restore_best_artifact(task_id, None)
            if _best_path:
                art_path = _best_path
            db_exec("UPDATE tasks SET status='failed', result=?, artifact_path=?, updated_at=? WHERE id=?",
                    ("ゲームは未完成のまま保存しました（%s）。「続きを作る」ボタンで続きを生成できます。%s\n開く：%s" % (error or "生成上限", _best_note, url), art_path, now_iso(), task_id))
        return
    # 完成判定は決定的プローブ（＋静的チェック＋スモーク）。プレイテストは参考スコアのみ。
    # 修正ループ上限5周。同じ失敗2回でパッチを重ねず関数を作り直すよう指示する。
    smoke_ok, smoke_detail, play_detail, _fail_lines = _probe_gate(task_id, assembled, js)
    # 最良版の保持（2026-12-09, task 106）: この周の到達度を記録し、
    # これまでで最良なら版を保持する。後の周が悪化しても、ループを
    # 使い切った時点で最良版を成果物に戻す（壊れた版を残さない）。
    _score = _gate_score(smoke_ok, smoke_detail, _fail_lines)
    _record_best(task_id, attempt, _score, smoke_detail, js)
    _record_last_gate(task_id, attempt, _score, smoke_detail)
    if not smoke_ok:
        _same = 0
        if gp is not None:
            try:
                _same = gp.record_failure(task_id, _fail_lines)
            except Exception:
                pass
        if attempt < 5:
            retry_task = dict(task)
            retry_task["spec_sheet"] = sheet
            # 失敗行は1行300字・合計1,600字までに切り詰める（タスク104：
            # プローブ失敗行の「実際」JSONが1行約1,100字×6行で user が
            # 7,591字になり、Worker の1メッセージ上限4,000字を超えて
            # 全エンジンで INVALID_MESSAGES になった）。元の依頼文は
            # base_content に保持し、_extra を累積させない。
            _fail_short, _used = [], 0
            for _ln in _fail_lines:
                _s = _ln if len(_ln) <= 300 else _ln[:300] + "…（省略）"
                if _used + len(_s) + 1 > 1600:
                    break
                _fail_short.append(_s)
                _used += len(_s) + 1
            _extra = ("\n【重要】前回の生成では検証で次の問題が出ました（固定形式）：\n%s\n"
                      "この問題を絶対に起こさないこと。使う名前はすべて先頭で宣言すること。" % "\n".join(_fail_short))
            if _same >= 2:
                _extra += "\n【作り直し指示】同じ失敗が2回目です。パッチを重ねず、関係する関数を丸ごと作り直してください。"
            _ledger_fields = _ledger_declared_fields(task_id)
            if _ledger_fields:
                _extra += "\n" + _gamestate_form_note(_ledger_fields)
            _base_content = task.get("base_content") or task["content"]
            retry_task["base_content"] = _base_content
            retry_task["content"] = _base_content + _extra
            partial = os.path.join(_artifact_dir(task_id), "partial.txt")
            if os.path.exists(partial):
                os.unlink(partial)
            db_exec("UPDATE tasks SET result=?, updated_at=? WHERE id=?",
                    ("検証でエラー（%s）を検出したため、作り直しています（%d周目／上限5周）。" % (smoke_detail, attempt + 1), now_iso(), task_id))
            run_game_task(retry_task, resume=False, attempt=attempt + 1)
            return
        _best = _load_best(task_id)
        _best_note = ""
        if _best and _best["score"] > _score:
            try:
                art_path = _save_game(task_id, _best["js"],
                                      shell.replace("/*__GAME_CODE__*/", _best["js"]))
                _best_note = ("\n（修正ループ中の最良版＝第%d周の生成物（到達度：%s）を成果物として残しました。"
                              "最後の周の生成物はこれより悪化していたため破棄しました）"
                              % (_best["attempt"], _best["detail"]))
            except Exception:
                pass
        db_exec("UPDATE tasks SET status='failed', result=?, artifact_path=?, updated_at=? WHERE id=?",
                ("ゲームは生成できましたが、5周の修正ループでも検証を通らなかったため完成とは言いません。落ちた項目：\n%s%s\n開く（現状）：%s" % ("\n".join(_fail_lines), _best_note, url), art_path, now_iso(), task_id))
        return
    note = ""
    shion_status = "pass"
    try:
        chk_task = dict(task)
        if sheet:
            chk_task["content"] = task["content"] + "\n\n【仕様シート】\n" + sheet
        shion_status, ngs = _checklist_verify(chk_task, js)
        if shion_status != "pass":
            note = "\n（仕様チェックは %s のため未実施です）" % shion_status
        if ngs and not task.get("auto_fixed"):
            db_exec("UPDATE tasks SET auto_fixed=1, updated_at=? WHERE id=?", (now_iso(), task_id))
            fix_id = db_exec(
                "INSERT INTO tasks (title, content, assignee, engine, verify, kind, patch_of, status, created_at, updated_at) VALUES (?,?,?,?,0,'artifact',?, 'queued',?,?)",
                ("自動修正：%s" % task["title"], "次の不足を直してください：\n" + "\n".join(ngs), "kai", EMP_BY_ID["kai"]["engine"], task_id, now_iso(), now_iso()),
            )
            threading.Thread(target=run_task, args=(fix_id,), daemon=True).start()
            note = "\n仕様チェックで %d 件の不足が見つかったため、自動で修正タスク（#%d）を作成しました：\n%s" % (len(ngs), fix_id, "\n".join(ngs))
    except Exception:
        # Phase 1: an exception inside the checklist step means the
        # check did not pass; it must not fall through to 'done'.
        shion_status = "error"
    if shion_status != "pass":
        # Phase 1 item 3 (2026-12-08): Shion's spec check erroring or
        # not running blocks completion (task 102's hole). The status
        # is recorded in gate.json, kept distinct from PASS.
        try:
            import json as _json_s
            _gj = os.path.join(_artifact_dir(task_id), "gate.json")
            _grec = {}
            if os.path.exists(_gj):
                _grec = _json_s.load(open(_gj, encoding="utf-8"))
            _grec["shion_check"] = {"status": shion_status, "at": now_iso(),
                                    "detail": "仕様チェックが %s のため完成判定をブロック" % shion_status}
            with open(_gj, "w", encoding="utf-8") as _gf:
                _json_s.dump(_grec, _gf, ensure_ascii=False, indent=2)
        except Exception:
            pass
        _best_note, _best_path = _restore_best_artifact(task_id, _score)
        if _best_path:
            art_path = _best_path
        db_exec("UPDATE tasks SET status='failed', result=?, artifact_path=?, updated_at=? WHERE id=?",
                ("ゲームは生成でき、プローブは合格しましたが、検証役シオンの仕様チェックが %s（エラー／未実施）だったため完成とは言いません。チェックが正常に通った時点で完成にできます。%s\n開く（現状）：%s" % (shion_status, _best_note, url), art_path, now_iso(), task_id))
        return
    _lib_note = ""
    if gp is not None:
        try:
            _found = gp.extract_library_candidates(task_id, js)
            if _found:
                _lib_note = "\nライブラリ候補を登録しました：%s（library/index.json、段階=candidate）" % ", ".join(_found)
        except Exception:
            pass
    result = "ゲームを作成しました（%s担当、エンジン：%s、生成方式：%s、土台＋JS %dバイト）。\n完成判定：決定的プローブ全合格（%s）\n参考スコア（プレイテスト・完成判定には使わない）：%s\n開く：%s%s%s" % (builder["name"], builder["engine"], gen_mode or "従来方式", len(assembled.encode("utf-8")), smoke_detail, play_detail, url, note, _lib_note)
    try:
        import json as _json3
        _gj = os.path.join(_artifact_dir(task_id), "gate.json")
        if os.path.exists(_gj):
            _grec = _json3.load(open(_gj, encoding="utf-8"))
            result += ("\n検証記録（内部状態の変化）: %s\n検証記録（画面で観測した差）: %s" % (
                _json3.dumps(_grec.get("internal_state_changes") or {}, ensure_ascii=False)[:400],
                _json3.dumps(_grec.get("observed_differences") or {}, ensure_ascii=False)[:600]))
    except Exception:
        pass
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
    # __gameState だけの例外（2026-12-09, task 105/P8）: P8 は代入形
    # window.__gameState = function(){...} を必須とするため、この
    # 関数に限り代入形も関数ブロックとして認識する。他の関数の
    # 代入形は従来通り認識しない（例外を広げない）。
    for m in _re.finditer(r"(?:window\s*\.\s*)?__gameState\s*=\s*function\s*\([^)]*\)\s*\{", code):
        i = m.end() - 1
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
            end = j + 1
            if end < len(code) and code[end] == ";":
                end += 1
            out["__gameState"] = (m.start(), end)
    return out



def _patch_prompt(task, code, funcs):
    """Private AI のメッセージ上限に収まるよう、修正に必要な関数だけを渡す。
    上限の実態（2026-12-09 に Worker 側バリデーションで確定）：制限は
    合計ではなく「1メッセージあたり4,000字」。合計は20,000字まで別枠。
    パッチの system は短い（~150字）ため、user を3,700字に抑えれば
    1メッセージ上限に余裕を持って収まる。"""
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
        "次の修正依頼について、差し替える関数だけを出力してください。形式（繰り返し可）：\n"
        "=== REPLACE: 関数名 ===\n（その関数の完全な新しいコード）\n=== END ===\n"
        "存在しない関数名は使わないこと。関数の中身以外（変数宣言など）は変更不可。新しい関数は短く（1関数40行以内・コメントなし）。対象関数が1,900字以内なら全文方式が基本（超える既存関数だけ行単位編集）。差し替え後も1,900字以内（目安1,700字）。収まらない場合のみ、修正依頼に SPLIT_PLAN: 新関数名,... と登録された名前の新関数を追加して分割してよい（未登録の追加は差分ゲートで不合格）。宣言部に無い定数・変数名は絶対に使わないこと（必要なら数値を直接書く）。",
        "修正依頼：%s" % fix,
        "関数一覧：%s" % ", ".join(sorted(funcs.keys())),
        "宣言部：\n%s\n既存の宣言一覧：\n%s" % (head, decl_text),
    ]
    # 台帳宣言フィールドがあるゲームでは、P8 の必須形（代入形）を
    # パッチ指示にも明記する（2026-12-09, task 105/106：生成時の契約文に
    # だけ入っていたため、パッチで裸の宣言形に書き換わり P8 が
    # 繰り返し発火した）。
    _ledger_fields = _ledger_declared_fields(task.get("patch_of"))
    if _ledger_fields and "__gameState" in funcs:
        parts.append(_gamestate_form_note(_ledger_fields))
    # Approved-design contracts for the functions being patched.
    # Added before the body budget below is computed, so function
    # bodies shrink to fit -- the contract is never the part cut.
    _ctx_budget = max(300, min(1200, 3700
                               - sum(len(p) for p in parts) - 500))
    _ctxs = [_design_ctx_for_function(
                 task, _n, "patch",
                 budget=max(300, _ctx_budget // max(1, len(chosen))),
                 with_examples=False)
             for _s, _l, _n, _b in chosen]
    _ctx = "\n".join(c for c in _ctxs if c)
    if _ctx:
        parts.append(_ctx)
    # Prompt budget: the binding limit is per-message (4,000 chars per
    # message in the Private AI Worker's validation; total cap is
    # 20,000). The 2026-12-08 note read this as a system+user total,
    # which task 104 disproved (a 5,533-char total passed, a single
    # 7,591-char user message was rejected by every engine). The
    # employee persona + patch-mode note is ~150 chars, so the user
    # text is capped at 3,700 to stay under the per-message limit.
    budget = 3700 - sum(len(p) for p in parts)
    for _, _, name, body in chosen:
        if budget <= 200:
            break
        if len(body) > 1900 and rg is not None:
            # Item 3 (2026-12-08): functions too long to show in full use
            # line-range edits instead of full regeneration. The diff
            # gate guarantees nothing outside the target functions (and
            # nothing outside the edited line ranges) can change.
            seg = ("関数 %s は長いため全文再生成は禁止です。行単位の差し替えで出力してください：\n"
                   "=== LINES: %s : 開始行-終了行 ===\n（差し替える行の新しい内容だけ）\n=== END ===\n"
                   "行番号は関数内の行番号（1行目が function の行）です。対象行以外は変更されません。"
                   "差分ゲートにより、対象外の関数が変わった候補は自動で差し戻されます。\n"
                   "関数 %s の現在の中身（行番号付き）：\n%s"
                   % (name, name, name, rg.numbered_lines(code, name)[: max(200, min(2600, budget))]))
            parts.append(seg)
            budget -= len(seg)
            continue
        seg = "関数 %s の現在の中身（全文・%d字で上限1,900字以内のため全文方式）：\n%s" % (name, len(body), body[: max(200, min(1900, budget))])
        parts.append(seg)
        budget -= len(seg)
    parts.append("【差分ゲート】対象として指定された関数以外が変更された候補は、自動で不合格になり適用されません。指定された関数だけを変更してください。")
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
    # Split exception (2026-12-08): new functions registered in the task
    # text as `SPLIT_PLAN: name1, name2` may be added by this patch.
    _split_plan = rg.parse_split_plan(task["content"]) if rg is not None else []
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
    line_candidate = None
    line_allowed = []
    # OpenRouter は最後の手段（2026-12-09、GAME_LAST_RESORT_ENGINES）：
    # EMPTY_RESPONSE が慢性で成功率が低いため、候補内では末尾に回し、
    # 先行候補がすべて使えなかった場合の最終候補としてだけ足す。
    _cands = []
    for _e in (builder["engine"], pick_engine("gemini")):
        if _e and _e not in _cands:
            _cands.append(_e)
    engines_try = ([e for e in _cands if e not in GAME_LAST_RESORT_ENGINES]
                   + [e for e in _cands if e in GAME_LAST_RESORT_ENGINES])
    if "openrouter" not in engines_try:
        engines_try.append("openrouter")
    for attempt_i, eng in enumerate(engines_try):
        ut = user_text
        if attempt_i > 0:
            ut = user_text + "\n\n【重要】前回は形式が合わず失敗しました。新しい関数は40行以内・コメントなしで短くし、必ず === REPLACE: 関数名 === で始めてください。"
        # 一時エラー（INVALID_MESSAGES等）は同一エンジンで再試行して
        # から次のエンジンへ（2026-12-09、タスク103の事象への対処）
        content, error = _gen_call_retry_engine(task_id, builder, eng, system, ut, "patch" if attempt_i == 0 else "patch-retry")
        if rg is not None and content:
            _edits = rg.parse_line_blocks(content)
            if _edits:
                _cand, _err = rg.apply_line_edits(code, _edits)
                if _cand:
                    line_candidate = _cand
                    line_allowed = [e["function"] for e in _edits]
                    blocks = [(n, "") for n in line_allowed]
                    break
        blocks = parse_blocks(content)
        if blocks:
            break
    if not blocks:
        db_exec("UPDATE tasks SET status='failed', result=?, updated_at=? WHERE id=?",
                ("修正案の生成に失敗しました（%s）。元のファイルはそのままです。" % (error or "形式不一致"), now_iso(), task_id))
        return
    if any(n not in funcs and n not in _split_plan for n, _ in blocks):
        bad = [n for n, _ in blocks if n not in funcs and n not in _split_plan]
        db_exec("UPDATE tasks SET status='failed', result=?, updated_at=? WHERE id=?",
                ("修正ブロックが不正でした（未登録の新規関数：%s）。新しい関数を足す場合は、依頼に SPLIT_PLAN: 関数名,... と登録してください。元のファイルはそのままです。" % ", ".join(bad), now_iso(), task_id))
        return
    _added = []
    if line_candidate is not None:
        new_code = line_candidate
    else:
        new_code = code
        for name, new_fn in sorted((nb for nb in blocks if nb[0] in funcs),
                                   key=lambda nb: funcs[nb[0]][0], reverse=True):
            s0, s1 = funcs[name]
            new_code = new_code[:s0] + new_fn.strip() + new_code[s1:]
        _add_blocks = [(n, fn) for n, fn in blocks if n not in funcs and n in _split_plan]
        if _add_blocks:
            _spans2 = _extract_functions(new_code)
            _pos = max((v[1] for v in _spans2.values()), default=len(new_code))
            _ins = "\n" + "\n".join(fn.strip() for _, fn in _add_blocks)
            new_code = new_code[:_pos] + _ins + new_code[_pos:]
            _added = [n for n, _ in _add_blocks]
    # Item 1 (2026-12-08): diff gate. Functions that were not patch
    # targets must be byte-identical, and text outside functions must
    # not change. A violating candidate is never written.
    if rg is not None:
        _allowed = line_allowed if line_candidate is not None else [n for n, _ in blocks]
        _dg_ok, _dg_violations = rg.diff_gate(code, new_code, _allowed, split_additions=_added)
        if not _dg_ok:
            try:
                with open(os.path.join(base_dir, "failed-patch-%d.html" % task_id), "w", encoding="utf-8") as _ff:
                    _ff.write(new_code)
                rg.save_version(base_dir, task_id, code, new_code,
                                {"gate": "diff_gate", "ok": False, "violations": _dg_violations,
                                 "allowed": _allowed, "split_plan": _split_plan, "split_added": _added})
            except Exception:
                pass
            _lines = ["ルールID: DIFF-GATE / 期待: 対象外関数のゼロ変更 / 実際: %s（%s） / 関数: %s" % (
                v["detail"], v["kind"], v["function"]) for v in _dg_violations]
            if gp is not None:
                try:
                    gp.record_failure(base_id, _lines)
                except Exception:
                    pass
            db_exec("UPDATE tasks SET status='failed', result=?, updated_at=? WHERE id=?",
                    ("差分ゲートで不合格となったため、元のファイルに戻しました（対象外の変更を検出）。\n%s" % "\n".join(_lines), now_iso(), task_id))
            return
    # P6 (2026-12-08): functions this patch touched (targets + registered
    # split additions) must fit in 1,900 chars. Pre-existing oversized
    # functions the patch did not touch do not block it (they are the
    # split-refactor backlog, handled when they are next patched).
    _overs = []
    try:
        import static_check as _sc6
        _sizes6 = _sc6.function_sizes(new_code)
        _touched6 = line_allowed if line_candidate is not None else [n for n, _ in blocks]
        _overs = [(n, _sizes6[n]) for n in sorted(set(_touched6))
                  if _sizes6.get(n, 0) > _sc6.MAX_FUNCTION_CHARS]
    except Exception:
        _overs = []
    if _overs:
        try:
            with open(os.path.join(base_dir, "failed-patch-%d.html" % task_id), "w", encoding="utf-8") as _ff:
                _ff.write(new_code)
            if rg is not None:
                rg.save_version(base_dir, task_id, code, new_code,
                                {"gate": "function_size_P6", "ok": False,
                                 "oversized": [{"function": n, "chars": c} for n, c in _overs],
                                 "split_plan": _split_plan, "split_added": _added})
        except Exception:
            pass
        _lines = ["ルールID: P6 / 期待: 1関数は1,900字以内（目安1,700字）。超える場合は役割ごとに複数関数へ分割して作り直すこと / 実際: 関数 %s が %d 字で上限1,900字を超過 / 関数: %s" % (n, c, n) for n, c in _overs]
        if gp is not None:
            try:
                gp.record_failure(base_id, _lines)
            except Exception:
                pass
        db_exec("UPDATE tasks SET status='failed', result=?, updated_at=? WHERE id=?",
                ("関数サイズ上限（P6）で不合格となったため、元のファイルに戻しました。対象関数を分割して作り直してください（分割先を足す場合は依頼に SPLIT_PLAN: 関数名,... と登録）。\n%s" % "\n".join(_lines), now_iso(), task_id))
        return
    smoke_ok, smoke_detail = _smoke_check(base_id, new_code)
    if not smoke_ok:
        try:
            with open(os.path.join(base_dir, "failed-patch-%d.html" % task_id), "w", encoding="utf-8") as _ff:
                _ff.write(new_code)
        except Exception:
            pass
        db_exec("UPDATE tasks SET status='failed', result=?, updated_at=? WHERE id=?",
                ("修正後の自動テストでエラー（%s）が出たため、元のファイルに戻しました。" % smoke_detail, now_iso(), task_id))
        return
    _probe_note = ""
    if "consumeTap" in new_code and 'id="game"' in new_code and gp is not None:
        # パッチのたびにそのゲームの全プローブを再実行する（完成判定はこちら）
        # 到達度比較（2026-12-09, task 106）: 適用前の合格数を先に測り、
        # 候補の合格数がそれ未満なら悪化として破棄する。適用前が全合格
        # でないゲームへの改善パッチ（合格数が減らない）は、全合格で
        # なくても最良版として採用する（従来は少しでも不合格だと
        # 改善分まで破棄されていた）。
        _base_counts = None
        _tmp_base = os.path.join(base_dir, "index.base-tmp.html")
        try:
            with open(_tmp_base, "w", encoding="utf-8") as _f:
                _f.write(code)
            _base_counts = _probe_counts(base_id, _tmp_base)
        finally:
            if os.path.exists(_tmp_base):
                os.unlink(_tmp_base)
        _tmp_probe = os.path.join(base_dir, "index.probe-tmp.html")
        try:
            with open(_tmp_probe, "w", encoding="utf-8") as _f:
                _f.write(new_code)
            _p_ok, _p_detail, _p_results = gp.run_probes(base_id, _tmp_probe)
        finally:
            if os.path.exists(_tmp_probe):
                os.unlink(_tmp_probe)
        _cand_counts = None
        if _p_results:
            _cand_counts = (bool(_p_ok),
                            sum(1 for r in _p_results if r.get("ok")),
                            len(_p_results))
        _not_worse = (_base_counts is not None and _cand_counts is not None
                      and _cand_counts[1] >= _base_counts[1])
        if _p_ok is False and _not_worse:
            _probe_note = ("\nプローブ到達度： %d/%d → %d/%d（悪化していないため最良版として採用しました。"
                           "全合格ではないため、ゲーム自体は未完成のままです）"
                           % (_base_counts[1], _base_counts[2],
                              _cand_counts[1], _cand_counts[2]))
        if _p_ok is False and not _not_worse:
            try:
                with open(os.path.join(base_dir, "failed-patch-%d.html" % task_id), "w", encoding="utf-8") as _ff:
                    _ff.write(new_code)
            except Exception:
                pass
            _lines = gp.format_probe_failures(_p_results) or [_p_detail]
            try:
                gp.record_failure(base_id, _lines)
            except Exception:
                pass
            db_exec("UPDATE tasks SET status='failed', result=?, updated_at=? WHERE id=?",
                    ("修正後のプローブで不合格となったため、元のファイルに戻しました。\n%s" % "\n".join(_lines), now_iso(), task_id))
            return
        # Phase 1 (2026-12-08): the same coverage gate as new games —
        # a patch must not complete a game whose frozen spec still has
        # rules with no probe, or only initial_state probes.
        if _p_ok is True and hasattr(gp, "probe_coverage"):
            _pcov = None
            try:
                _pcov = gp.probe_coverage(base_id)
            except Exception:
                _pcov = None
            if _pcov is not None and not _pcov.get("ok"):
                try:
                    with open(os.path.join(base_dir, "failed-patch-%d.html" % task_id), "w", encoding="utf-8") as _ff:
                        _ff.write(new_code)
                except Exception:
                    pass
                _lines = gp.coverage_failures(_pcov)
                try:
                    gp.record_failure(base_id, _lines)
                except Exception:
                    pass
                db_exec("UPDATE tasks SET status='failed', result=?, updated_at=? WHERE id=?",
                        ("修正後のプローブ対応ゲートで不合格となったため、元のファイルに戻しました。\n%s" % "\n".join(_lines), now_iso(), task_id))
                return
    # Item 5 (2026-12-08): per-patch version snapshot (before/after/
    # diff/gate result + restore instructions) before overwriting.
    # Effect review item 5 (2026-12-08): the gate record keeps
    # 'internal state changes' and 'observed differences' apart; the
    # observed section is what completion is judged on.
    _gate_summary = {"internal_state_changes": {}, "observed_differences": {}}
    if gp is not None and hasattr(gp, "summarize_gate"):
        try:
            _gate_summary = gp.summarize_gate(locals().get("_p_results") or [])
        except Exception:
            pass
    _obs_note = ""
    try:
        import json as _json2
        _obs_note = ("\n検証記録（内部状態の変化）: %s"
                     "\n検証記録（画面で観測した差）: %s" % (
                         _json2.dumps(_gate_summary["internal_state_changes"], ensure_ascii=False)[:400],
                         _json2.dumps(_gate_summary["observed_differences"], ensure_ascii=False)[:600]))
    except Exception:
        pass
    _ver_note = ""
    if rg is not None:
        try:
            _vdir = rg.save_version(base_dir, task_id, code, new_code,
                                    {"gate": "diff_gate+smoke+probes", "ok": True,
                                     "allowed": (line_allowed if line_candidate is not None else [n for n, _ in blocks]),
                                     "split_plan": _split_plan, "split_added": _added,
                                     "mode": "lines" if line_candidate is not None else "replace",
                                     "internal_state_changes": _gate_summary["internal_state_changes"],
                                     "observed_differences": _gate_summary["observed_differences"]})
            _ver_note = "\n版を保存しました：versions/%s（before/after/diff/gate結果・戻し方はそのフォルダのREADME）" % os.path.basename(_vdir)
        except Exception:
            pass
    with open(base_path, "w", encoding="utf-8") as f:
        f.write(new_code)
    with open(os.path.join(base_dir, "partial.txt"), "w", encoding="utf-8") as f:
        f.write(new_code)
    # Item 6 (2026-12-08): mechanical check of image assets the game
    # references, recorded in asset_check.json next to the artifact.
    _asset_note = ""
    if ac is not None:
        try:
            import re as _re2
            for _img in sorted(set(_re2.findall(r"[\w./-]+\.(?:jpg|jpeg|png|gif|webp)", new_code))):
                _base = os.path.basename(_img)
                if os.path.exists(os.path.join(base_dir, _base)):
                    _info = ac.record_asset_check(base_dir, _base)
                    if _info:
                        _asset_note += "\n素材チェック %s：%s %sx%s 縦横比%s 透過%s 最頻色%s（%s）" % (
                            _base, _info.get("format"), _info.get("width"), _info.get("height"),
                            _info.get("aspect"), _info.get("has_alpha"),
                            _info.get("most_common_color"), "／".join(_info.get("notes") or []))
        except Exception:
            pass
    names = ", ".join(n for n, _ in blocks)
    db_exec("UPDATE tasks SET status='done', result=?, artifact_path=?, updated_at=? WHERE id=?",
            ("修正しました（関数：%s）。\n開く：/artifacts/%d/%s%s%s" % (names, base_id, _ver_note, _asset_note, _obs_note + _probe_note), base_path, now_iso(), task_id))
    db_exec("INSERT INTO memories (employee_id, kind, content, created_at) VALUES (?,?,?,?)",
            (builder["id"], "patch", "タスク#%dの修正：%s（%s）" % (base_id, task["content"][:200], names), now_iso()))


# ------------------------------------------------- resume-from-best ----
# Resume route (2026-12-09): start from the best surviving code of an
# earlier game task instead of regenerating from scratch. The spec /
# ledger / frozen probes of the source task are reused (no spec-sheet
# or spec-generation AI calls), and only the still-failing rules are
# fed to the existing patch route (run_patch_task) in a loop. One
# round costs roughly one patch-generation call, versus 60-75 calls
# for a full regeneration.
RESUME_MAX_PATCH_ROUNDS = 5


def _resume_base_code(src_id):
    """Pick the base code for a resume. Returns (kind, payload, label):
    kind is 'js' (bare game JS) or 'html' (assembled HTML).
    Priority: best_js.txt -> partial.txt -> index.html.
    Note: best_js.txt only exists for tasks generated after the
    best-version keeping landed (task 107+). Older tasks (e.g. 106)
    only keep their final round, so the label says honestly which
    file the base came from."""
    d = _artifact_dir(src_id)
    p = os.path.join(d, "best_js.txt")
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            js = f.read()
        if js.strip():
            return "js", js, "best_js.txt（最良版保持）"
    for name in ("partial.txt", "index.html"):
        p = os.path.join(d, name)
        if not os.path.exists(p):
            continue
        with open(p, encoding="utf-8") as f:
            data = f.read()
        if not data.strip():
            continue
        if "<html" in data[:2000] or 'id="game"' in data:
            return "html", data, "%s（組み立て済みHTML）" % name
        return "js", data, "%s（最終周のJS）" % name
    return None, None, None


def _seed_resume_base(task, src_id):
    """Create the seed (patch target) task for a resume and copy the
    source task's spec / ledger / frozen probes into it. No AI calls:
    copying plus the deterministic brace rescue only.
    Returns (seed_id, info) or (None, reason)."""
    import shutil as _shutil
    src_dir = _artifact_dir(src_id)
    for req in ("spec.json", "probes.json"):
        if not os.path.exists(os.path.join(src_dir, req)):
            return None, "元タスク#%d に %s が無いため再開できません" % (src_id, req)
    kind, payload, label = _resume_base_code(src_id)
    if payload is None:
        return None, "元タスク#%d に土台にできるコードが残っていません" % src_id
    rescued = False
    if kind == "js":
        js = payload
        syn_status, _, _ = _syntax_check(js)
        if syn_status == "fail":
            rebalanced = _rebalance_functions(js)
            if rebalanced:
                js = rebalanced
                rescued = True
        try:
            assembled = _load_shell().replace("/*__GAME_CODE__*/", js)
        except Exception:
            return None, "土台ファイル（game_shell.html）が見つかりません"
    else:
        assembled = payload
    seed_id = db_exec(
        "INSERT INTO tasks (title, content, assignee, engine, verify, kind, status, created_at, updated_at) VALUES (?,?,?,?,?,'artifact','failed',?,?)",
        ("再開土台：タスク#%d" % src_id,
         "再開タスク#%d の土台として自動作成。このタスク自体は実行しません。" % task["id"],
         "kai", EMP_BY_ID["kai"]["engine"], 0, now_iso(), now_iso()))
    seed_dir = _artifact_dir(seed_id)
    os.makedirs(seed_dir, exist_ok=True)
    for name in ("spec.json", "requirements.json", "probes.json",
                 "probes.sha256", "spec.txt"):
        sp = os.path.join(src_dir, name)
        if os.path.exists(sp):
            _shutil.copyfile(sp, os.path.join(seed_dir, name))
    with open(os.path.join(seed_dir, "index.html"), "w", encoding="utf-8") as f:
        f.write(assembled)
    # Patch-route convention: the base partial.txt holds assembled HTML.
    with open(os.path.join(seed_dir, "partial.txt"), "w", encoding="utf-8") as f:
        f.write(assembled)
    info = {"seed_id": seed_id, "base_label": label, "rescued": rescued,
            "base_kind": kind}
    return seed_id, info


def _resume_unit_repair(task, src_id, seed_id, probe_results):
    """単体テスト方式の再開修理（2026-12-10、設計書7節のパイロット経路）。

    土台コードから名前表を逆起こしし（既にあれば再利用）、契約を作り、
    不合格ルールの担当関数だけを対象に「単体テスト→落ちたらその関数
    だけ作り直し」を行う。全体パッチより前にここで直せるものは直し、
    残りは従来のパッチループに委ねる。
    戻り値 (note, parked_names)。parked_names が非空なら、担当エンジン
    不在で今日は続けられない関数がある（呼び出し側が waiting にする）。"""
    if us is None or gp is None:
        return "", []
    import json as _json
    import shutil as _shutil
    task_id = task["id"]
    seed_dir = _artifact_dir(seed_id)
    own_dir = _artifact_dir(task_id)
    seed_index = os.path.join(seed_dir, "index.html")
    with open(seed_index, encoding="utf-8") as f:
        seed_html = f.read()
    seed_js = None
    try:
        _shell = _load_shell()
        _pre, _post = _shell.split("/*__GAME_CODE__*/")
        if seed_html.startswith(_pre) and seed_html.endswith(_post):
            seed_js = seed_html[len(_pre):len(seed_html) - len(_post)]
    except Exception:
        seed_js = None
    if seed_js is None:
        _kind, _payload, _label = _resume_base_code(src_id)
        if _kind == "js":
            seed_js = _payload
    if seed_js is None:
        return "", []
    ledger = None
    _rp = os.path.join(seed_dir, "requirements.json")
    if os.path.exists(_rp):
        try:
            with open(_rp, encoding="utf-8") as f:
                ledger = _json.load(f)
        except Exception:
            ledger = None
    probes_list = None
    _pp = os.path.join(seed_dir, "probes.json")
    if os.path.exists(_pp):
        try:
            with open(_pp, encoding="utf-8") as f:
                probes_list = (_json.load(f) or {}).get("probes")
        except Exception:
            probes_list = None
    interface = us.load_interface(seed_id) or us.load_interface(src_id)
    if interface is None:
        interface = us.build_interface_from_code(
            seed_id, seed_js, ledger=ledger, probes=probes_list)
        try:
            us.save_interface(seed_id, interface)
        except Exception:
            pass
    contracts = us.load_contracts(seed_id)
    if contracts is None:
        contracts = us.build_contracts(interface, probes=probes_list)
        try:
            us.save_contracts(seed_id, contracts)
        except Exception:
            pass
    for _nm in ("interface.json", "interface.sha256",
                "contracts.json", "contracts.sha256"):
        _sp = os.path.join(seed_dir, _nm)
        if os.path.exists(_sp):
            try:
                _shutil.copyfile(_sp, os.path.join(own_dir, _nm))
            except Exception:
                pass
    contracts_by_func = {}
    for c in contracts or []:
        contracts_by_func.setdefault(c["function"], []).append(c)
    failing_rules = [r.get("rule_id") for r in (probe_results or [])
                     if isinstance(r, dict) and not r.get("ok")]
    targets = []
    for f in interface.get("functions") or []:
        if any(rid in (f.get("rules") or []) for rid in failing_rules):
            targets.append(f["name"])
    _src_parked = os.path.join(_artifact_dir(src_id), "parked.json")
    if os.path.exists(_src_parked):
        try:
            with open(_src_parked, encoding="utf-8") as f:
                for n in (_json.load(f) or {}).get("functions") or []:
                    if n not in targets:
                        targets.append(n)
        except Exception:
            pass
    if not targets:
        return "", []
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
    system = builder["persona"] + "\n" + GAME_CONTRACT
    decls = us.decls_text(interface)
    sig_list = "\n".join(
        "%s(%s): %s" % (f["name"], f.get("args_raw") or "", f.get("role") or "")
        for f in interface.get("functions") or [])
    ext = _extract_functions(seed_js)
    records, repaired, parked, notes = {}, [], [], []
    replacements = []
    for name in targets:
        fn = next((f for f in interface["functions"] if f["name"] == name), {})
        cs = contracts_by_func.get(name) or []
        cur = None
        if name in ext:
            _a, _b = ext[name]
            cur = seed_js[_a:_b]
        if cur is not None and cs:
            ur = (us.run_unit_tests(seed_id, interface, cs,
                                    {name: cur}).get(name) or {})
            if ur.get("ok"):
                records[name] = {"difficulty": fn.get("difficulty"),
                                 "unit": "passed", "action": "kept"}
                continue
        if cur is not None and not cs:
            records[name] = {"difficulty": fn.get("difficulty"),
                             "unit": "no_contract", "action": "kept"}
            continue
        body, status, meta = _gen_function_unit(
            task, builder, rotation, system, name,
            ", ".join(fn.get("args") or []), fn.get("role") or "",
            decls, sig_list, contracts_by_func, interface)
        meta = dict(meta or {})
        meta["action"] = "regenerated" if status == "ok" else status
        records[name] = meta
        if status == "parked":
            parked.append(name)
            continue
        if status != "ok" or body is None:
            notes.append("%s は単体テストを通せなかった" % name)
            continue
        if name in ext:
            _a, _b = ext[name]
            replacements.append((_a, _b, body))
        else:
            replacements.append((len(seed_js), len(seed_js), body))
        repaired.append(name)
    if replacements:
        new_js = seed_js
        for _a, _b, body in sorted(replacements, key=lambda r: -r[0]):
            new_js = new_js[:_a] + body + new_js[_b:]
        try:
            assembled = _load_shell().replace("/*__GAME_CODE__*/", new_js)
        except Exception:
            return "", parked
        with open(seed_index, "w", encoding="utf-8") as f:
            f.write(assembled)
        with open(os.path.join(seed_dir, "partial.txt"), "w", encoding="utf-8") as f:
            f.write(assembled)
    _write_unit_results(task_id, records)
    note = ""
    if repaired:
        note = "単体テスト方式で %s を作り直しました。" % ", ".join(repaired)
    if notes:
        note += "（%s）" % "／".join(notes)
    return note, parked


def run_resume_task(task):
    """Resume a game from the best surviving code of an earlier task.
    Reuses the source task's frozen spec/probes (no spec AI calls) and
    loops the existing patch route over the still-failing rules only.
    Completion mirrors run_game_task: probes all pass + coverage gate
    + Shion checklist pass."""
    import json as _json
    import shutil as _shutil
    task_id = task["id"]
    src_id = task.get("resume_from")
    db_exec("UPDATE tasks SET status='running', updated_at=? WHERE id=?",
            (now_iso(), task_id))

    def _fail(msg):
        db_exec("UPDATE tasks SET status='failed', result=?, updated_at=? WHERE id=?",
                (msg, now_iso(), task_id))

    src_rows = db_query("SELECT * FROM tasks WHERE id = ?", (src_id,))
    if not src_rows:
        _fail("再開元のタスク#%s が見つかりません。" % src_id)
        return
    src_task = src_rows[0]
    seed_id, info = _seed_resume_base(task, src_id)
    if seed_id is None:
        _fail(info)
        return
    seed_dir = _artifact_dir(seed_id)
    seed_index = os.path.join(seed_dir, "index.html")
    own_dir = _artifact_dir(task_id)
    os.makedirs(own_dir, exist_ok=True)
    for name in ("spec.json", "requirements.json", "probes.json",
                 "probes.sha256", "spec.txt"):
        sp = os.path.join(seed_dir, name)
        if os.path.exists(sp):
            _shutil.copyfile(sp, os.path.join(own_dir, name))
    # Approved design lives on the resume task; patch tasks in
    # the loop below point at the seed, so copy design + approval
    # to the seed for them to inherit the contracts (hash same).
    _design, _dhash, _dsrc = _approved_design_for_task(task)
    if _design is not None:
        for name in ("design.json", "design_approval.json"):
            sp = os.path.join(own_dir, name)
            if os.path.exists(sp):
                _shutil.copyfile(sp, os.path.join(seed_dir, name))
        _record_design_use(task_id, _dhash, "resume-seed-copy",
                           "seed=%d" % seed_id)

    def _evaluate():
        if gp is None:
            return None, "no game_probe", []
        return gp.run_probes(seed_id, seed_index)

    ok, detail, results = _evaluate()
    counts = _probe_counts(seed_id, seed_index)
    history = [{"round": 0, "detail": detail, "counts": counts}]
    best_passed = counts[1] if counts else -1
    no_improve = 0
    rounds = 0
    # 単体テスト方式の修理（設計書7節）: 全体パッチの前に、不合格
    # ルールの担当関数だけを単体テストで切り分け、落ちている関数
    # だけを作り直す。担当エンジン不在で作れない関数が残ったら、
    # failed にせず waiting で終えて翌日に持ち越す（設計書9節）。
    _unit_note, _unit_parked = "", []
    try:
        _unit_note, _unit_parked = _resume_unit_repair(
            task, src_id, seed_id, results)
    except Exception as _e:
        print("resume unit repair failed: %r" % _e, flush=True)
    if _unit_parked:
        with open(seed_index, encoding="utf-8") as f:
            _final_html = f.read()
        _art_path = os.path.join(own_dir, "index.html")
        with open(_art_path, "w", encoding="utf-8") as f:
            f.write(_final_html)
        try:
            with open(os.path.join(own_dir, "resume.json"), "w", encoding="utf-8") as f:
                _json.dump({"source_task": src_id, "seed_task": seed_id,
                            "base": info, "rounds": 0, "history": history,
                            "parked": _unit_parked},
                           f, ensure_ascii=False, indent=2)
            with open(os.path.join(own_dir, "parked.json"), "w", encoding="utf-8") as f:
                _json.dump({"functions": _unit_parked, "at": now_iso()},
                           f, ensure_ascii=False, indent=2)
        except Exception:
            pass
        db_exec("UPDATE tasks SET status='waiting', result=?, artifact_path=?, updated_at=? WHERE id=?",
                ("タスク#%d から再開し、単体テスト方式で修理を試みましたが、関数（%s）が担当エンジン不在のため未完のまま置いてあります（パーク）。%s枠が回復したら再開（resume_from=%d）でパーク分だけを続けて作れます。\n開く（現状）：/artifacts/%d/"
                 % (src_id, ", ".join(_unit_parked),
                    (_unit_note + "\n") if _unit_note else "", task_id, task_id),
                 _art_path, now_iso(), task_id))
        return
    if _unit_note:
        ok, detail, results = _evaluate()
        counts = _probe_counts(seed_id, seed_index)
        history.append({"round": 0, "detail": "単体修理後: " + detail,
                        "counts": counts, "unit_note": _unit_note})
        if counts and counts[1] > best_passed:
            best_passed = counts[1]
    while ok is not True and rounds < RESUME_MAX_PATCH_ROUNDS:
        fail_lines = (gp.format_probe_failures(results)
                      if gp is not None else [detail])
        _fail_short, _used = [], 0
        for _ln in fail_lines:
            _s = _ln if len(_ln) <= 300 else _ln[:300] + "…（省略）"
            if _used + len(_s) + 1 > 1600:
                break
            _fail_short.append(_s)
            _used += len(_s) + 1
        fix = (task.get("content") or "").strip()
        fix_content = (
            ((fix + "\n\n") if fix else "")
            + "【再開タスクの自動修正 %d周目】土台（タスク#%d 由来）の未合格ルールだけを直してください。対象外の関数は変更しないこと。\n%s"
            % (rounds + 1, src_id, "\n".join(_fail_short)))
        patch_id = db_exec(
            "INSERT INTO tasks (title, content, assignee, engine, verify, kind, patch_of, status, created_at, updated_at) VALUES (?,?,?,?,0,'artifact',?,'queued',?,?)",
            ("再開修正：タスク#%d（%d周目）" % (src_id, rounds + 1),
             fix_content, "kai", EMP_BY_ID["kai"]["engine"], seed_id,
             now_iso(), now_iso()))
        patch_rows = db_query("SELECT * FROM tasks WHERE id = ?", (patch_id,))
        run_patch_task(patch_rows[0])
        rounds += 1
        ok, detail, results = _evaluate()
        counts = _probe_counts(seed_id, seed_index)
        history.append({"round": rounds, "detail": detail,
                        "counts": counts, "patch_task": patch_id})
        passed = counts[1] if counts else -1
        if passed > best_passed:
            best_passed = passed
            no_improve = 0
        else:
            no_improve += 1
            if no_improve >= 2:
                break
    with open(seed_index, encoding="utf-8") as f:
        final_html = f.read()
    art_path = os.path.join(own_dir, "index.html")
    with open(art_path, "w", encoding="utf-8") as f:
        f.write(final_html)
    # Keep a JS partial for this task too when it can be split back out
    # of the shell deterministically (so 「続きを作る」 stays usable).
    try:
        _shell = _load_shell()
        _pre, _post = _shell.split("/*__GAME_CODE__*/")
        if final_html.startswith(_pre) and final_html.endswith(_post):
            with open(os.path.join(own_dir, "partial.txt"), "w", encoding="utf-8") as f:
                f.write(final_html[len(_pre):len(final_html) - len(_post)])
    except Exception:
        pass
    try:
        with open(os.path.join(own_dir, "resume.json"), "w", encoding="utf-8") as f:
            _json.dump({"source_task": src_id, "seed_task": seed_id,
                        "base": info, "rounds": rounds, "history": history},
                       f, ensure_ascii=False, indent=2)
    except Exception:
        pass
    url = "/artifacts/%d/" % task_id
    _hist_txt = " → ".join(
        ("%d/%d" % (h["counts"][1], h["counts"][2])) if h.get("counts")
        else (h.get("detail") or "?") for h in history)
    head = ("タスク#%d の土台（%s%s）から再開しました。仕様・台帳・プローブは元タスクのものを再利用（仕様生成のAI呼び出しなし）。\nプローブ到達度の推移：%s（修正ループ %d周）"
            % (src_id, info["base_label"],
               "、波かっこ救済で構文修復" if info["rescued"] else "",
               _hist_txt, rounds))
    if ok is not True:
        fail_lines = (gp.format_probe_failures(results)
                      if gp is not None else [detail])
        _fail("ゲームは再開しましたが、修正ループでも検証を通らなかったため完成とは言いません。\n%s\n土台タスク：#%d（版スナップショットは土台側の versions/ にあります）\n残りの不合格：\n%s\n開く（現状）：%s"
              % (head, seed_id, "\n".join(fail_lines), url))
        # _fail() above sets no artifact_path; set it now.
        db_exec("UPDATE tasks SET artifact_path=?, updated_at=? WHERE id=?",
                (art_path, now_iso(), task_id))
        return
    if gp is not None and hasattr(gp, "probe_coverage"):
        _pcov = None
        try:
            _pcov = gp.probe_coverage(seed_id)
        except Exception:
            _pcov = None
        if _pcov is not None and not _pcov.get("ok"):
            db_exec("UPDATE tasks SET status='failed', result=?, artifact_path=?, updated_at=? WHERE id=?",
                    ("プローブは合格しましたが、対応ゲートで不合格のため完成とは言いません。\n%s\n%s\n開く（現状）：%s"
                     % (head, "\n".join(gp.coverage_failures(_pcov)), url),
                     art_path, now_iso(), task_id))
            return
    # Shion checklist, mirroring run_game_task's completion gate.
    sheet = ""
    _sheet_path = os.path.join(seed_dir, "spec.txt")
    if os.path.exists(_sheet_path):
        with open(_sheet_path, encoding="utf-8") as f:
            sheet = f.read()
    chk_task = dict(src_task)
    if sheet:
        chk_task["content"] = src_task["content"] + "\n\n【仕様シート】\n" + sheet
    shion_status, ngs = _checklist_verify(chk_task, final_html)
    if shion_status != "pass":
        try:
            _gj = os.path.join(own_dir, "gate.json")
            _grec = {}
            if os.path.exists(_gj):
                _grec = _json.load(open(_gj, encoding="utf-8"))
            _grec["shion_check"] = {"status": shion_status, "at": now_iso(),
                                    "detail": "仕様チェックが %s のため完成判定をブロック" % shion_status}
            with open(_gj, "w", encoding="utf-8") as _gf:
                _json.dump(_grec, _gf, ensure_ascii=False, indent=2)
        except Exception:
            pass
        db_exec("UPDATE tasks SET status='failed', result=?, artifact_path=?, updated_at=? WHERE id=?",
                ("プローブは全合格しましたが、検証役シオンの仕様チェックが %s（エラー／未実施）だったため完成とは言いません。\n%s\n開く（現状）：%s"
                 % (shion_status, head, url), art_path, now_iso(), task_id))
        return
    note = ""
    if ngs and not task.get("auto_fixed"):
        db_exec("UPDATE tasks SET auto_fixed=1, updated_at=? WHERE id=?",
                (now_iso(), task_id))
        fix_id = db_exec(
            "INSERT INTO tasks (title, content, assignee, engine, verify, kind, patch_of, status, created_at, updated_at) VALUES (?,?,?,?,0,'artifact',?,'queued',?,?)",
            ("自動修正：%s" % task["title"],
             "次の不足を直してください：\n" + "\n".join(ngs),
             "kai", EMP_BY_ID["kai"]["engine"], seed_id, now_iso(), now_iso()))
        threading.Thread(target=run_task, args=(fix_id,), daemon=True).start()
        note = ("\n仕様チェックで %d 件の不足が見つかったため、土台への自動修正タスク（#%d）を作成しました：\n%s"
                % (len(ngs), fix_id, "\n".join(ngs)))
    result = ("ゲームを再開して完成しました（担当：カイ、土台：タスク#%d）。\n%s\n完成判定：決定的プローブ全合格（%s）＋対応ゲート＋仕様チェック合格。\n開く：%s%s"
              % (src_id, head, detail, url, note))
    db_exec("UPDATE tasks SET status='done', result=?, artifact_path=?, updated_at=? WHERE id=?",
            (result, art_path, now_iso(), task_id))
    db_exec("INSERT INTO memories (employee_id, kind, content, created_at) VALUES (?,?,?,?)",
            ("kai", "artifact", "%s：タスク#%d から再開してゲームを作成（%s）"
             % (task["title"], src_id, url), now_iso()))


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
            _art_head = (
                "次の依頼に対して、単一HTMLファイルのコードを出力してください。"
                "全体は短く保ってください（簡潔な実装、目安300行以内。機能は依頼の核だけに絞る）。"
                "1回の出力で終わらない場合は、途中で止めて最後に <!--CONTINUE--> とだけ書いてください。"
                "完成したら最後に <!--END--> を付けてください。")
            _ctx = _design_ctx_overview(task, "artifact-whole")
            if not _ctx:
                user_text = (_art_head + "\n\n依頼：%s\n%s"
                             % (task["title"], task["content"]))
            else:
                user_text = _fit_design_prompt(_art_head, _ctx, [
                    "依頼：%s\n%s" % (task["title"],
                                       task["content"])])
        else:
            user_text = (
                "続きです。この末尾に直接続くコードだけを出力してください（末尾の繰り返し禁止、前置き禁止）。"
                "先頭で宣言した変数・関数名は必ずそのまま使うこと（新しい名前を発明しない、宣言済みのものだけを使う）。"
                "末尾の直前で開いた括弧や関数がまだ閉じていないことがあるので、構造をよく見て自然に続けること（閉じ括弧の重複や不足に注意）。"
                "完成したら最後に <!--END--> を付け、終わらなければ <!--CONTINUE--> を付けてください。\n\n依頼：%s\n\nファイル先頭（宣言部）：\n%s\n\n前回の末尾：\n%s"
                % (task["title"], code[:1000], code[-2500:])
            )
        # 一時エラーは同一エンジン再試行→次のエンジンへ（2026-12-09、
        # _gen_call_resilient）。従来の空応答専用リトライ文は、同一
        # エンジン再試行に統合した。
        content, error = _gen_call_resilient(task_id, builder, rotation,
                                             system, user_text, "part")
        if content:
            gen_calls += 1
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
            _gate = _design_gate_for(rows[0])
            if not _gate["gate_open"]:
                # Pre-gate 'waiting' game task without an approved
                # design: park it visibly instead of auto-generating.
                _park_waiting_design(rows[0]["id"], _gate)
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
        _gate = _design_gate_for(task)
        if not _gate["gate_open"]:
            _park_waiting_design(task_id, _gate)
            return
        if task.get("resume_from"):
            run_resume_task(task)
            return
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
        _msg = "内部エラー：%s" % type(e).__name__
        _apath = None
        try:
            _t = locals().get("task")
            if _t and _t.get("kind") == "artifact" and not _t.get("patch_of") and _is_game(_t):
                _best_note, _best_path = _restore_best_artifact(task_id, None)
                if _best_path:
                    _msg += _best_note
                    _apath = _best_path
        except Exception:
            pass
        if _apath:
            db_exec("UPDATE tasks SET status='failed', result=?, artifact_path=?, updated_at=? WHERE id=?",
                    (_msg, _apath, now_iso(), task_id))
        else:
            db_exec("UPDATE tasks SET status='failed', result=?, updated_at=? WHERE id=?",
                    (_msg, now_iso(), task_id))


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
    resume_from = body.get("resume_from")
    try:
        resume_from = int(resume_from) if resume_from else None
    except Exception:
        resume_from = None
    if resume_from:
        kind = "artifact"
        assignee = "kai"
    if kind == "artifact" and assignee not in ("kai",):
        assignee = "kai"
    # Design-approval gate inputs (2026-12-11). Exemption is explicit
    # and must carry a recorded reason; a bundled design is saved but
    # still needs the separate approve step before generation.
    design_exempt = 1 if body.get("design_exempt") else 0
    design_exempt_reason = (body.get("design_exempt_reason")
                            or "").strip()
    if design_exempt and not design_exempt_reason:
        return jsonify({"ok": False,
                        "error": "DESIGN_EXEMPT_REASON_REQUIRED"}), 400
    design = body.get("design")
    if design is not None and not isinstance(design, dict):
        return jsonify({"ok": False,
                        "error": "DESIGN_MUST_BE_OBJECT"}), 400
    if design is not None and ds is None:
        return jsonify({"ok": False,
                        "error": "DESIGN_STAGE_UNAVAILABLE"}), 503
    start = body.get("start", True)
    task_id = db_exec(
        "INSERT INTO tasks (title, content, assignee, engine, verify, kind, patch_of, resume_from, design_exempt, design_exempt_reason, status, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?, 'queued',?,?)",
        (title, content, assignee, EMP_BY_ID[assignee]["engine"], verify, kind, patch_of, resume_from, design_exempt, design_exempt_reason or None, now_iso(), now_iso()),
    )
    if design is not None:
        ds.save_design(task_id, design)
    _rows = db_query("SELECT * FROM tasks WHERE id = ?", (task_id,))
    gate = _design_gate_for(_rows[0])
    if not gate["gate_open"]:
        _park_waiting_design(task_id, gate)
        status = "waiting_design"
    elif start is False:
        status = "queued"
    else:
        status = "queued"
        threading.Thread(target=run_task, args=(task_id,),
                         daemon=True).start()
    return jsonify({"ok": True, "task_id": task_id,
                    "assignee": assignee, "kind": kind,
                    "status": status,
                    "design_gate": _gate_public(gate)})


def task_phase(task):
    if task["status"] == "done":
        return "完了"
    if task["status"] == "failed":
        return "失敗"
    if task["status"] == "queued":
        return "受付済み（順番待ち）"
    if task["status"] == "waiting":
        return "無料枠の回復待ち（自動で続きを作ります）"
    if task["status"] == "waiting_design":
        return "設計書の承認待ち（生成はまだ始まっていません）"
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
    if task.get("kind") != "artifact" or task["status"] not in ("failed", "waiting", "waiting_design"):
        return jsonify({"ok": False, "error": "NOT_RESUMABLE"}), 400
    gate = _design_gate_for(task)
    if not gate["gate_open"]:
        _park_waiting_design(task_id, gate)
        return jsonify({"ok": False, "error": "DESIGN_GATE_CLOSED",
                        "design_gate": _gate_public(gate)}), 409
    if task["status"] == "waiting_design":
        # Never generated yet: go through the normal entry so a
        # resume_from task takes the resume route and a fresh task
        # takes the fresh route.
        threading.Thread(target=run_task, args=(task_id,),
                         daemon=True).start()
    else:
        threading.Thread(target=run_artifact_task,
                         args=(task, True), daemon=True).start()
    return jsonify({"ok": True, "design_gate": _gate_public(gate)})


@app.route("/api/tasks/<int:task_id>/start", methods=["POST"])
def start_task(task_id):
    # Start a task created with start=false, or parked in
    # waiting_design after approval/exemption. Gate still applies.
    rows = db_query("SELECT * FROM tasks WHERE id = ?", (task_id,))
    if not rows:
        return jsonify({"ok": False, "error": "NOT_FOUND"}), 404
    task = rows[0]
    if task["status"] not in ("queued", "waiting_design"):
        return jsonify({"ok": False, "error": "NOT_STARTABLE"}), 400
    gate = _design_gate_for(task)
    if not gate["gate_open"]:
        _park_waiting_design(task_id, gate)
        return jsonify({"ok": False, "error": "DESIGN_GATE_CLOSED",
                        "design_gate": _gate_public(gate)}), 409
    threading.Thread(target=run_task, args=(task_id,),
                     daemon=True).start()
    return jsonify({"ok": True, "design_gate": _gate_public(gate)})


@app.route("/api/tasks", methods=["GET"])
def list_tasks():
    rows = db_query("SELECT * FROM tasks ORDER BY id DESC LIMIT 50")
    for r in rows:
        r["phase"] = task_phase(r)
        r["artifact_url"] = ("/artifacts/%d/" % r["id"]) if r.get("artifact_path") else None
        if r.get("kind") == "artifact":
            _g = _design_gate_for(r)
            r["design_gate"] = {
                "gate_open": _g["gate_open"],
                "gate_reason_code": _g["gate_reason_code"],
                "present": _g["present"], "valid": _g["valid"],
                "approved": _g["approved"], "exempt": _g["exempt"],
            }
        r.pop("content", None)
        r.pop("result", None)
    return jsonify({"ok": True, "tasks": rows})


@app.route("/api/tasks/<int:task_id>", methods=["GET"])
def get_task(task_id):
    rows = db_query("SELECT * FROM tasks WHERE id = ?", (task_id,))
    if not rows:
        return jsonify({"ok": False, "error": "NOT_FOUND"}), 404
    execs = db_query("SELECT employee_id, engine_id, status, error, created_at FROM executions WHERE task_id = ? ORDER BY id", (task_id,))
    return jsonify({"ok": True, "task": rows[0], "executions": execs,
                    "design_gate": _gate_public(
                        _design_gate_for(rows[0]))})


@app.route("/api/tasks/<int:task_id>/design-check", methods=["GET"])
def design_check(task_id):
    # Read-only design + approval-gate state. Tasks without
    # design.json still return present=False / valid=None as before,
    # now with approved/gate_open/gate_reason added.
    if ds is None:
        return jsonify({"ok": False,
                        "error": "DESIGN_STAGE_UNAVAILABLE"}), 503
    try:
        rows = db_query("SELECT * FROM tasks WHERE id = ?",
                        (task_id,))
        if rows:
            chk = _design_gate_for(rows[0])
        else:
            chk = ds.check_task_design(task_id)
        return jsonify({"ok": True, "present": chk["present"],
                        "valid": chk["valid"],
                        "errors": chk["errors"],
                        "warnings": chk["warnings"],
                        "summary": chk["summary"],
                        "rejection": chk["rejection"],
                        "hash": chk.get("hash"),
                        "approved": chk["approved"],
                        "approval": chk["approval"],
                        "approval_stale": chk["approval_stale"],
                        "hash_match": chk["hash_match"],
                        "gated": chk["gated"],
                        "exempt": chk["exempt"],
                        "exempt_reason": chk["exempt_reason"],
                        "inherit_from": chk["inherit_from"],
                        "gate_open": chk["gate_open"],
                        "gate_reason_code": chk["gate_reason_code"],
                        "gate_reason": chk["gate_reason"],
                        "sections": ds.design_sections_status(
                            task_id)})
    except Exception as e:
        return jsonify({"ok": False, "error": "DESIGN_CHECK_FAIL",
                        "detail": str(e)}), 500


@app.route("/api/tasks/<int:task_id>/design", methods=["POST"])
def design_save(task_id):
    # Save a design document (invalid is allowed: work in progress).
    # Saving different content invalidates any earlier approval by
    # hash mismatch; gate state in the response shows that.
    if ds is None:
        return jsonify({"ok": False,
                        "error": "DESIGN_STAGE_UNAVAILABLE"}), 503
    rows = db_query("SELECT * FROM tasks WHERE id = ?", (task_id,))
    if not rows:
        return jsonify({"ok": False, "error": "NOT_FOUND"}), 404
    body = request.get_json(silent=True) or {}
    design = body.get("design", body)
    if not isinstance(design, dict):
        return jsonify({"ok": False,
                        "error": "DESIGN_MUST_BE_OBJECT"}), 400
    ds.save_design(task_id, design)
    task = rows[0]
    gate = _design_gate_for(task)
    if task["status"] in ("queued", "waiting_design") \
            and not gate["gate_open"]:
        _park_waiting_design(task_id, gate)
    return jsonify({"ok": True, "present": gate["present"],
                    "valid": gate["valid"],
                    "errors": gate["errors"],
                    "warnings": gate["warnings"],
                    "summary": gate["summary"],
                    "rejection": gate["rejection"],
                    "hash": gate["hash"],
                    "approved": gate["approved"],
                    "approval_stale": gate["approval_stale"],
                    "hash_match": gate["hash_match"],
                    "gate_open": gate["gate_open"],
                    "gate_reason_code": gate["gate_reason_code"],
                    "gate_reason": gate["gate_reason"]})


@app.route("/api/tasks/<int:task_id>/design/approve",
           methods=["POST"])
def design_approve(task_id):
    # Approve only a present, valid design. By default approval of a
    # waiting task starts generation; start=false records approval
    # without starting (used for checks and deliberate pauses).
    if ds is None:
        return jsonify({"ok": False,
                        "error": "DESIGN_STAGE_UNAVAILABLE"}), 503
    rows = db_query("SELECT * FROM tasks WHERE id = ?", (task_id,))
    if not rows:
        return jsonify({"ok": False, "error": "NOT_FOUND"}), 404
    body = request.get_json(silent=True) or {}
    approved_by = (body.get("approved_by") or "user").strip() \
        or "user"
    try:
        rec = ds.approve_design(task_id, approved_by, now_iso())
    except ValueError as e:
        gate = _design_gate_for(rows[0])
        return jsonify({"ok": False, "error": str(e),
                        "valid": gate["valid"],
                        "errors": gate["errors"],
                        "rejection": gate["rejection"],
                        "design_gate": _gate_public(gate)}), 409
    task = rows[0]
    gate = _design_gate_for(task)
    started = False
    if body.get("start", True) is not False \
            and task["status"] in ("waiting_design", "queued"):
        threading.Thread(target=run_task, args=(task_id,),
                         daemon=True).start()
        started = True
    elif task["status"] == "waiting_design":
        db_exec("UPDATE tasks SET result=?, updated_at=? WHERE id=?",
                ("設計書は承認済みです（承認者：%s）。生成はまだ"
                 "開始していません。POST /api/tasks/%d/start で"
                 "開始できます。" % (approved_by, task_id),
                 now_iso(), task_id))
    return jsonify({"ok": True, "approval": rec,
                    "started": started,
                    "design_gate": _gate_public(gate)})


@app.route("/api/tasks/<int:task_id>/design/exempt",
           methods=["POST"])
def design_exempt(task_id):
    # Explicit, recorded exemption for a task that already exists.
    # Reason is mandatory; without it the gate stays closed.
    rows = db_query("SELECT * FROM tasks WHERE id = ?", (task_id,))
    if not rows:
        return jsonify({"ok": False, "error": "NOT_FOUND"}), 404
    body = request.get_json(silent=True) or {}
    reason = (body.get("reason")
              or body.get("design_exempt_reason") or "").strip()
    if not reason:
        return jsonify({"ok": False,
                        "error": "DESIGN_EXEMPT_REASON_REQUIRED"}), 400
    db_exec("UPDATE tasks SET design_exempt=1, "
            "design_exempt_reason=?, updated_at=? WHERE id=?",
            (reason, now_iso(), task_id))
    task = db_query("SELECT * FROM tasks WHERE id = ?",
                    (task_id,))[0]
    gate = _design_gate_for(task)
    started = False
    if body.get("start", True) is not False \
            and task["status"] in ("waiting_design", "queued") \
            and gate["gate_open"]:
        threading.Thread(target=run_task, args=(task_id,),
                         daemon=True).start()
        started = True
    return jsonify({"ok": True, "started": started,
                    "design_gate": _gate_public(gate)})


def _design_response(task, gate, extra=None):
    out = {"ok": True, "present": gate["present"],
           "valid": gate["valid"], "errors": gate["errors"],
           "warnings": gate["warnings"],
           "summary": gate["summary"],
           "rejection": gate["rejection"],
           "hash": gate["hash"], "approved": gate["approved"],
           "approval_stale": gate["approval_stale"],
           "hash_match": gate["hash_match"],
           "gate_open": gate["gate_open"],
           "gate_reason_code": gate["gate_reason_code"],
           "gate_reason": gate["gate_reason"],
           "sections": ds.design_sections_status(task["id"])}
    if extra:
        out.update(extra)
    return out


@app.route("/api/tasks/<int:task_id>/design/sections",
           methods=["GET"])
def design_sections(task_id):
    # Section-split intake status: present / missing sections.
    if ds is None:
        return jsonify({"ok": False,
                        "error": "DESIGN_STAGE_UNAVAILABLE"}), 503
    rows = db_query("SELECT * FROM tasks WHERE id = ?", (task_id,))
    if not rows:
        return jsonify({"ok": False, "error": "NOT_FOUND"}), 404
    gate = _design_gate_for(rows[0])
    return jsonify(_design_response(rows[0], gate))


@app.route("/api/tasks/<int:task_id>/design/sections/<section>",
           methods=["POST"])
def design_section_save(task_id, section):
    # Save ONE design section (dict body, {"section_data": {...}},
    # or {"text": "<raw AI response>"}). Unparsable text is not
    # stored; the error names the section so only it is re-asked.
    # When the set completes, design.json is assembled + validated
    # automatically; approval stays a separate step.
    if ds is None:
        return jsonify({"ok": False,
                        "error": "DESIGN_STAGE_UNAVAILABLE"}), 503
    rows = db_query("SELECT * FROM tasks WHERE id = ?", (task_id,))
    if not rows:
        return jsonify({"ok": False, "error": "NOT_FOUND"}), 404
    body = request.get_json(silent=True) or {}
    if "text" in body:
        payload = body.get("text")
    elif "section_data" in body:
        payload = body.get("section_data")
    else:
        payload = body
    try:
        saved = ds.save_design_section(task_id, section, payload)
    except ValueError as e:
        return jsonify({
            "ok": False, "error": str(e), "section": section,
            "sections": ds.design_sections_status(task_id)}), 400
    task = rows[0]
    gate = _design_gate_for(task)
    if task["status"] in ("queued", "waiting_design") \
            and not gate["gate_open"]:
        _park_waiting_design(task_id, gate)
    return jsonify(_design_response(task, gate, {
        "section": saved["section"],
        "assembled": saved["assembled"]}))


@app.route("/api/tasks/<int:task_id>/design/assemble",
           methods=["POST"])
def design_assemble(task_id):
    # Explicit assembly from stored sections (saving the last
    # section already assembles; this is for re-assembly).
    if ds is None:
        return jsonify({"ok": False,
                        "error": "DESIGN_STAGE_UNAVAILABLE"}), 503
    rows = db_query("SELECT * FROM tasks WHERE id = ?", (task_id,))
    if not rows:
        return jsonify({"ok": False, "error": "NOT_FOUND"}), 404
    try:
        ds.assemble_design(task_id)
    except ValueError as e:
        return jsonify({
            "ok": False, "error": str(e),
            "sections": ds.design_sections_status(task_id)}), 409
    task = rows[0]
    gate = _design_gate_for(task)
    if task["status"] in ("queued", "waiting_design") \
            and not gate["gate_open"]:
        _park_waiting_design(task_id, gate)
    return jsonify(_design_response(task, gate,
                                    {"assembled": True}))


@app.route("/api/tasks/<int:task_id>/design/diff", methods=["POST"])
def design_diff_apply(task_id):
    # Diff intake (2026-12-12): the planner returns only changed
    # entries ({"ops":[...]} or {"text": "<raw AI response>"}).
    # The machine applies them to a copy and a diff gate rejects
    # any diff whose validation gets worse (more errors, or a new
    # error code); rejected diffs leave design.json untouched.
    # Accepted diffs save design.json and re-sync section files.
    # Approval stays a separate step; this never starts generation.
    if ds is None:
        return jsonify({"ok": False,
                        "error": "DESIGN_STAGE_UNAVAILABLE"}), 503
    rows = db_query("SELECT * FROM tasks WHERE id = ?", (task_id,))
    if not rows:
        return jsonify({"ok": False, "error": "NOT_FOUND"}), 404
    body = request.get_json(silent=True) or {}
    # Optional mechanical scope ("allowed": {max_ops, allow:[...]});
    # the same declaration the diff prompt was built with.
    # Out-of-scope ops are dropped with reasons, the rest is
    # evaluated (partial acceptance).  No declaration = legacy.
    allowed = body.get("allowed") if isinstance(body, dict) else None
    if isinstance(body, dict) and "text" in body:
        payload = body.get("text")
    elif isinstance(body, dict) and "ops" in body:
        payload = {"ops": body.get("ops")}
        if body.get("unresolved") is not None:
            payload["unresolved"] = body.get("unresolved")
    else:
        payload = body
    try:
        result = ds.apply_design_diff_to_task(
            task_id, payload, recorded_at=now_iso(),
            allowed=allowed)
    except ValueError as e:
        return jsonify({"ok": False, "error": str(e),
                        "accepted": False}), 400
    task = rows[0]
    gate = _design_gate_for(task)
    if task["status"] in ("queued", "waiting_design") \
            and not gate["gate_open"]:
        _park_waiting_design(task_id, gate)
    return jsonify(_design_response(task, gate, {
        "accepted": result["accepted"],
        "diff_reason": result["reason"],
        "before_errors": len(result["before"]["errors"]),
        "after_errors": len(result["after"]["errors"]),
        "new_error_codes": result["new_error_codes"],
        "ops_applied": len(result["ops"])
        if result["accepted"] else 0,
        "partial": result["partial"],
        "ops_dropped": len(result["dropped_ops"]),
        "dropped_ops": result["dropped_ops"],
        "synced_access": result.get("synced_access") or [],
        "allowed": result.get("allowed"),
        "diff_feedback": result["feedback"],
        "unresolved": result["unresolved"],
        "lessons": result.get("lessons"),
        "parts": result.get("parts"),
    }))


@app.route("/api/design/validate", methods=["POST"])
def design_validate():
    # Validate a design document body; nothing is saved, no AI call.
    if ds is None:
        return jsonify({"ok": False,
                        "error": "DESIGN_STAGE_UNAVAILABLE"}), 503
    body = request.get_json(silent=True) or {}
    design = body.get("design", body)
    # Optional caller-supplied spec numbers (timing ranges, hit
    # thresholds, initial values...) checked against the design.
    result = ds.validate_design(
        design, spec_numbers=body.get("spec_numbers"))
    return jsonify({
        "ok": True,
        "valid": result["ok"],
        "errors": result["errors"],
        "warnings": result["warnings"],
        "summary": ds.build_approval_summary(design),
        "rejection": ds.build_rejection_message(design, result),
    })


@app.route("/api/tasks/<int:task_id>/design/spec-numbers",
           methods=["POST"])
def design_spec_numbers_save(task_id):
    # Save caller-supplied spec numbers for this task. From then
    # on the gate/approval validation compares the design against
    # them (artifacts/task-<id>/spec_numbers.json). The numbers
    # themselves are the caller's responsibility; nothing is
    # hard-coded in the checker.
    if ds is None:
        return jsonify({"ok": False,
                        "error": "DESIGN_STAGE_UNAVAILABLE"}), 503
    rows = db_query("SELECT * FROM tasks WHERE id = ?", (task_id,))
    if not rows:
        return jsonify({"ok": False, "error": "NOT_FOUND"}), 404
    body = request.get_json(silent=True) or {}
    spec_numbers = body.get("spec_numbers", body)
    try:
        ds.save_spec_numbers(task_id, spec_numbers)
        gate = _design_gate_for(rows[0])
    except ValueError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    return jsonify(_design_response(rows[0], gate,
                                    {"spec_numbers_saved": True}))


@app.route("/api/design/prompt", methods=["POST"])
def design_prompt():
    # Build the request text for the staff designer. Text only;
    # this endpoint never calls an AI engine. With "section", the
    # prompt asks for that one section only (compact JSON, sized
    # under the response cutoff); prior sections come from
    # "prior_sections" in the body or, with "task_id", from the
    # sections already stored for that task.
    if ds is None:
        return jsonify({"ok": False,
                        "error": "DESIGN_STAGE_UNAVAILABLE"}), 503
    body = request.get_json(silent=True) or {}
    # Spec stage (2026-12-12): {"stage": "spec", "idea": "...",
    # "target_device": "smartphone"|"keyboard"} builds the
    # blank-finding prompt for Noah (decided vs assumptions;
    # recommended options adopted, shown together at approval).
    if body.get("stage") == "spec" or body.get("idea") is not None:
        try:
            prompt = ds.build_spec_prompt(
                body.get("idea", body.get("spec", "")),
                target_device=body.get("target_device"))
        except ValueError as e:
            return jsonify({"ok": False, "error": str(e)}), 400
        return jsonify({"ok": True, "stage": "spec",
                        "prompt": prompt,
                        "prompt_chars": len(prompt)})
    # Diff stage (2026-12-12): {"stage": "diff", "task_id": N,
    # "scope": ["layout"|"state"|"functions"|"rules", ...]} builds
    # a diff-fix prompt from the task's current design + validation
    # errors + assumptions.  Text only; no AI call here.
    if body.get("stage") == "diff":
        if not body.get("task_id"):
            return jsonify({"ok": False,
                            "error": "DIFF_PROMPT_TASK_ID_REQUIRED"}), 400
        design = ds.load_design(int(body["task_id"]))
        if design is None:
            return jsonify({"ok": False,
                            "error": "DESIGN_NOT_PRESENT"}), 404
        result = ds.validate_design(
            design,
            spec_numbers=ds.load_spec_numbers(int(body["task_id"])))
        try:
            prompt = ds.build_design_diff_prompt(
                design, result=result, scope=body.get("scope"),
                assumptions=body.get("assumptions"),
                target_device=body.get("target_device"),
                feedback=(body.get("feedback")
                          or body.get("rejection_reason")),
                allowed=body.get("allowed"))
        except ValueError as e:
            # Protected blocks (name registry/errors/form) alone
            # exceed the prompt limit: refuse a cut-off prompt
            # and tell the caller to split the scope.
            return jsonify({"ok": False, "error": str(e)}), 400
        return jsonify({"ok": True, "stage": "diff",
                        "prompt": prompt,
                        "prompt_chars": len(prompt),
                        "feedback_reserve_chars": (
                            0 if (body.get("feedback")
                                  or body.get("rejection_reason"))
                            else ds.DIFF_PROMPT_FEEDBACK_RESERVE),
                        "allowed": ds.normalize_diff_allow(
                            body.get("allowed")),
                        "lessons_included": (
                            "[教訓（保護" in prompt),
                        "parts_included": (
                            "[設計部品（保護" in prompt),
                        "errors": len(result["errors"])})
    section = body.get("section")
    if not section:
        prompt = ds.build_design_prompt(
            body.get("spec", ""), body.get("rules") or [],
            target_device=body.get("target_device"),
            assumptions=body.get("assumptions"))
        return jsonify({"ok": True, "prompt": prompt,
                        "prompt_chars": len(prompt)})
    prior = body.get("prior_sections")
    if prior is None and body.get("task_id"):
        prior = {k: v for k, v in
                 ds.load_design_sections(
                     int(body["task_id"])).items() if v is not None}
    try:
        prompt = ds.build_design_section_prompt(
            body.get("spec", ""), body.get("rules") or [],
            section, prior_sections=prior,
            function_names=body.get("function_names"),
            target_device=body.get("target_device"),
            assumptions=body.get("assumptions"))
    except ValueError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    return jsonify({"ok": True, "section": section,
                    "prompt": prompt,
                    "prompt_chars": len(prompt),
                    "output_budget_chars":
                        ds.SECTION_OUTPUT_BUDGET})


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


@app.route("/artifacts/<int:task_id>/<path:fname>")
def serve_artifact_file(task_id, fname):
    # Serve static files placed next to an artifact index.html (e.g. player.jpg).
    # Added 2026-12-07 for task65 player image. Restricted to safe extensions
    # and to the artifact directory itself (no path traversal).
    import mimetypes as _mt
    _ext = os.path.splitext(fname)[1].lower()
    if _ext not in (".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg"):
        return "not found", 404
    _dir = os.path.realpath(os.path.join(BASE_DIR, "artifacts", "task-%d" % task_id))
    _path = os.path.realpath(os.path.join(_dir, fname))
    if not _path.startswith(_dir + os.sep) or not os.path.isfile(_path):
        return "not found", 404
    with open(_path, "rb") as _f:
        _data = _f.read()
    return _data, 200, {"Content-Type": _mt.guess_type(_path)[0] or "application/octet-stream"}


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
const statusLabel={queued:'受付済み',running:'実行中',done:'完了',failed:'失敗',waiting:'枠の回復待ち',waiting_design:'設計書の承認待ち'};
const statusColor={queued:'#8a6d1f',running:'#1f4e8a',done:'#1e6b34',failed:'#8a2a2a',waiting:'#6b4e8a',waiting_design:'#8a5a1f'};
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
    ((t.status==='failed'||t.status==='waiting'||t.status==='waiting_design')&&t.kind==='artifact'?'<a href="#" onclick="resumeTask('+t.id+');return false" style="color:#ffd257">▶ 続きを作る</a> ':'')+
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
  alert(d.ok?'続きの生成を始めました':((d.design_gate&&d.design_gate.gate_reason)||d.error||'失敗'));
  loadTasks();
}
loadStatus(); loadEmps(); loadTasks(); setInterval(loadTasks, 5000);
</script></body></html>
"""

if __name__ == "__main__":
    init_db()
    threading.Thread(target=resume_waiting_loop, daemon=True).start()
    app.run(host=HOST, port=PORT, threaded=True)
