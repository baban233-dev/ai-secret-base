"""Private AI 専用APIクライアント（AI SECRET BASE側）。
- Bearer Token は .env から読む。ログに出さない。
- AI実行POSTは自動再試行しない（重複実行・二重消費防止）。
"""
import json
import os
import urllib.request
import urllib.error


def _load_env():
    env = {}
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    env[k.strip()] = v.strip()
    except FileNotFoundError:
        pass
    return env


_ENV = _load_env()
BASE_URL = _ENV.get("PRIVATE_AI_URL", "https://private-ai.baban233.workers.dev").rstrip("/")
_TOKEN = _ENV.get("SECRET_BASE_API_TOKEN", "")


def _request(method, path, body=None, timeout=30):
    url = BASE_URL + path
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("User-Agent", "AI-Secret-Base/1.0")
    req.add_header("Authorization", "Bearer " + _TOKEN)
    req.add_header("Accept", "application/json")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:
            return res.status, json.loads(res.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            payload = json.loads(e.read().decode("utf-8"))
        except Exception:
            payload = {"ok": False, "error": "HTTP_%d" % e.code}
        return e.code, payload
    except Exception as e:
        return 0, {"ok": False, "error": "CONNECTION_ERROR", "detail": type(e).__name__}


def get_status():
    return _request("GET", "/api/secret-base/v1/status", timeout=15)


def get_usage():
    return _request("GET", "/api/secret-base/v1/usage", timeout=15)


def execute(request_id, employee_id, engine_id, messages):
    body = {
        "request_id": request_id,
        "employee": {"id": employee_id},
        "engine_ids": [engine_id],
        "messages": messages,
    }
    return _request("POST", "/api/secret-base/v1/execute", body=body, timeout=120)
