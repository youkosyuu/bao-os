"""Management of local AI connections."""

import hmac
import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone

from . import system
from .adapters import load_adapters, validate_adapter
from .runner import command_template, resolve_executable, run_agent

SCHEMA = """
CREATE TABLE IF NOT EXISTS agent_state (
    agent_id TEXT PRIMARY KEY,
    enabled INTEGER NOT NULL DEFAULT 0,
    approved_command TEXT,
    state TEXT NOT NULL DEFAULT 'unchecked',
    checked_at TEXT,
    tried_ok INTEGER NOT NULL DEFAULT 0,
    tried_command TEXT,
    error_code TEXT,
    blocking_code TEXT,
    settings_mode TEXT NOT NULL DEFAULT 'isolated'
);
"""
API = "/api/agents"
ID = r"[a-z][a-z0-9_-]{0,47}"
ITEM = API + rf"/({ID})"
# Tools built on Node.js need longer for their first start on Windows.
PROBE_SECONDS = 20 if system.WINDOWS else 5
PROMPT = "请只回复一句问候，不调用工具，不访问文件。"
TRANSIENT_ERRORS = frozenset({"DETECT_TIMEOUT", "DETECT_FAILED", "AUTH_CHECK_FAILED"})
RELIABLE_STATES = frozenset({"ready", "login"})
SETTINGS_AGENT = "claude-code"
SETTINGS_MODES = ("isolated", "user")


def resume(app):
    app.connect_lock = threading.RLock()
    app.scan_lock = threading.Lock()
    app.builtins = frozenset(app.adapters)
    app.quota_cache = {}
    app.connect_generation = {}
    custom = load_adapters(app.data_dir / "agents")
    if custom.keys() & app.builtins:
        raise ValueError("duplicate built-in adapter ID")
    app.adapters.update(custom)
    with closing(app.store.connect()) as db, db:
        columns = {row["name"] for row in db.execute("PRAGMA table_info(agent_state)")}
        if "error_code" not in columns:
            db.execute("ALTER TABLE agent_state ADD COLUMN error_code TEXT")
            columns.add("error_code")
        if "blocking_code" not in columns:
            db.execute("ALTER TABLE agent_state ADD COLUMN blocking_code TEXT")
            db.execute("""UPDATE agent_state SET blocking_code='AUTH_REQUIRED'
                          WHERE state='login' AND error_code='AUTH_REQUIRED'""")
        if "settings_mode" not in columns:
            db.execute("ALTER TABLE agent_state ADD COLUMN settings_mode TEXT NOT NULL DEFAULT 'isolated'")
        for key in {"echo", "organize"} & app.builtins:
            db.execute(
                """INSERT INTO agent_state
                   (agent_id, enabled, approved_command, state, tried_ok)
                   VALUES (?, 1, ?, 'ready', 1) ON CONFLICT(agent_id) DO UPDATE SET
                   approved_command=excluded.approved_command WHERE agent_state.approved_command = ?""",
                (key, command_approval(*connection_commands(app, key, app.adapters[key])),
                 json.dumps(app.adapters[key]["run"])),
            )


def quota(app, agent_id):
    cached = app.quota_cache.get(agent_id)
    if cached and time.monotonic() - cached[0] < 300 and cached[1]["status"] == "ok":
        return quota_values(app.adapters[agent_id], cached[1])
    return {"remaining": None, "resets_at": None}


def quota_values(adapter, result):
    values = {"remaining": None, "resets_at": None}
    if not result or result.get("status") != "ok":
        return values
    try:
        data = json.loads(result["stdout"])
        for key, path in adapter.get("quota_output", {}).items():
            value = data
            for part in path.split("."):
                value = value[part]
            if (key == "remaining" and type(value) in (int, float) and 0 <= value <= 100
                    or key == "resets_at" and isinstance(value, str)):
                values[key] = value
    except (ValueError, TypeError, KeyError):
        pass
    return values


def settings_mode(app, key, db=None):
    if key != SETTINGS_AGENT:
        return "isolated"
    if db is None:
        with closing(app.store.connect()) as connection:
            row = connection.execute(
                "SELECT settings_mode FROM agent_state WHERE agent_id=?", (key,)
            ).fetchone()
    else:
        row = db.execute("SELECT settings_mode FROM agent_state WHERE agent_id=?", (key,)).fetchone()
    return row["settings_mode"] if row and row["settings_mode"] in SETTINGS_MODES else "isolated"


def adapter_for_mode(key, adapter, mode):
    if key != SETTINGS_AGENT or mode != "user":
        return adapter
    effective = dict(adapter)
    for field in ("login_check", "run", "run_edit"):
        if field in adapter:
            command = list(adapter[field])
            if "--setting-sources" in command:
                index = command.index("--setting-sources")
                if index + 1 < len(command):
                    command[index + 1] = "user"
                else:
                    command.append("user")
            else:
                command[1:1] = ["--setting-sources", "user"]
            effective[field] = command
    return effective


def _commands_for(app, key, adapter):
    if key in app.builtins:
        return adapter["run"], adapter.get("run_edit")
    return command_template(adapter, "run"), command_template(adapter, "run_edit")


def connection_commands(app, key, adapter):
    return _commands_for(app, key, adapter_for_mode(key, adapter, settings_mode(app, key)))


def command_approval(command, edit_command):
    if edit_command is None:
        return json.dumps(command)
    return json.dumps({"command": command, "edit_command": edit_command})


def _generation(app, key):
    return app.connect_generation.get(key, 0)


def _bump_generation(app, key):
    app.connect_generation[key] = app.connect_generation.get(key, 0) + 1


def _fingerprint(adapter):
    return json.dumps(adapter, sort_keys=True, ensure_ascii=True)


def _snapshot(app, key, adapter):
    return _generation(app, key), _fingerprint(adapter)


def _still_current(app, key, adapter, snapshot):
    if app.adapters.get(key) is not adapter:
        return False
    return snapshot is None or snapshot == _snapshot(app, key, adapter)


def agent(app, key):
    adapter = app.adapters[key]
    with closing(app.store.connect()) as db:
        row = db.execute("SELECT * FROM agent_state WHERE agent_id=?", (key,)).fetchone()
    mode = (row["settings_mode"]
            if row and key == SETTINGS_AGENT and row["settings_mode"] in SETTINGS_MODES
            else "isolated")
    effective = adapter_for_mode(key, adapter, mode)
    command, edit_command = _commands_for(app, key, effective)
    approved = bool(command and ("run_edit" not in adapter or edit_command)
                    and row and row["approved_command"] == command_approval(command, edit_command))
    item = dict(id=key, builtin=key in app.builtins, command=command,
                edit_command=edit_command,
                state=row["state"] if row else "unchecked", approved=approved,
                error_code=row["error_code"] if row else None,
                enabled=bool(approved and row["enabled"]),
                quota=quota(app, key), **{field: adapter.get(field) for field in (
                    "name", "capabilities", "install_url", "login_url", "tested",
                    "documentation", "cost_note")})
    if key == SETTINGS_AGENT:
        item["settings_mode"] = mode
    return item


def enabled(app, capability="chat"):
    with app.connect_lock:
        return [item["id"] for item in (agent(app, key) for key in app.adapters)
                if item["enabled"] and item["state"] == "ready"
                and item["capabilities"].get(capability)]


def exhausted(result):
    if result.get("error_code"):
        return result["error_code"] == "QUOTA_EXHAUSTED"
    return result.get("status") != "ok" and quota_exhausted_evidence(result)


AUTH_ERROR_CODES = frozenset({
    "authentication_error", "authentication_required", "auth_required", "not_logged_in",
    "unauthenticated", "unauthorized", "invalid_api_key",
})
AUTH_DIAGNOSTIC = re.compile(
    r"\bnot logged in\b|\bauthentication required\b|\bauthentication failed\b"
    r"|\bplease run /login\b|\bplease log in\b",
    re.I,
)


def _json_objects(text):
    text = (text or "").strip()
    if not text:
        return
    for candidate in [text] + text.splitlines():
        try:
            value = json.loads(candidate)
        except (TypeError, ValueError):
            continue
        if isinstance(value, dict):
            yield value


def _structured_auth_failure(value):
    if isinstance(value, dict):
        if value.get("loggedIn") is False or value.get("authenticated") is False:
            return True
        for key in ("type", "code"):
            if isinstance(value.get(key), str) and value[key].lower() in AUTH_ERROR_CODES:
                return True
        error = value.get("error")
        if isinstance(error, str) and error.lower() in AUTH_ERROR_CODES:
            return True
        return any(_structured_auth_failure(item) for item in value.values() if isinstance(item, (dict, list)))
    if isinstance(value, list):
        return any(_structured_auth_failure(item) for item in value)
    return False


def explicit_auth_failure(result):
    """Only a failed command with structured or verified diagnostic evidence counts."""
    if not result or result.get("status") != "error":
        return False
    fields = [str(result.get(field) or "") for field in ("stdout", "stderr", "error")]
    for text in fields:
        if any(_structured_auth_failure(obj) for obj in _json_objects(text)):
            return True
    return bool(AUTH_DIAGNOSTIC.search("\n".join(fields)))


def record_auth_failure(app, key, adapter, result, snapshot=None):
    if not explicit_auth_failure(result) or app.adapters.get(key) is not adapter:
        return False
    with app.connect_lock, closing(app.store.connect()) as db, db:
        if not _still_current(app, key, adapter, snapshot):
            return False
        db.execute(
            """INSERT INTO agent_state (agent_id, state, error_code, blocking_code)
               VALUES (?, 'login', 'AUTH_REQUIRED', 'AUTH_REQUIRED')
               ON CONFLICT(agent_id) DO UPDATE SET state='login', error_code='AUTH_REQUIRED',
               blocking_code='AUTH_REQUIRED', tried_ok=0, tried_command=NULL""",
            (key,),
        )
        _bump_generation(app, key)
    return True


def record_quota_failure(app, key, adapter, result, snapshot=None):
    if result.get("error_code") != "QUOTA_EXHAUSTED" or app.adapters.get(key) is not adapter:
        return False
    with app.connect_lock, closing(app.store.connect()) as db, db:
        if not _still_current(app, key, adapter, snapshot):
            return False
        row = db.execute(
            "SELECT state, error_code, blocking_code FROM agent_state WHERE agent_id=?", (key,)
        ).fetchone()
        if row and (row["blocking_code"] == "AUTH_REQUIRED"
                    or row["state"] == "login" and row["error_code"] == "AUTH_REQUIRED"):
            return False
        db.execute(
            """INSERT INTO agent_state (agent_id, state, error_code, blocking_code)
               VALUES (?, 'error', 'QUOTA_EXHAUSTED', 'QUOTA_EXHAUSTED')
               ON CONFLICT(agent_id) DO UPDATE SET state='error', error_code='QUOTA_EXHAUSTED',
               blocking_code='QUOTA_EXHAUSTED'""",
            (key,),
        )
        _bump_generation(app, key)
    return True


def local_environment(app, key):
    if key == "ollama" and key in app.builtins:
        return {**os.environ, "OLLAMA_HOST": "http://127.0.0.1:11434", "OLLAMA_NO_CLOUD": "1"}
    return None


NETWORK_DIAGNOSTIC = re.compile(
    r"\b(?:ECONNRESET|ECONNREFUSED|ENOTFOUND|EAI_AGAIN|ETIMEDOUT)\b"
    r"|\bnetwork error\b|\bfetch failed\b|\bconnection (?:reset|refused|closed|timed out)\b",
    re.I,
)
QUOTA_DIAGNOSTIC = re.compile(
    r"\b(?:quota exceeded|usage limit|insufficient quota|out of quota"
    r"|quota exhausted)\b",
    re.I,
)
QUOTA_TYPES = frozenset({"insufficient_quota", "quota_exhausted", "quota_exceeded"})
RATE_DIAGNOSTIC = re.compile(r"\b(?:rate limit(?:ed)?|rate_limit|too many requests)\b|(?:^|\D)429(?:\D|$)", re.I)
RATE_TYPES = frozenset({"rate_limit_error", "rate_limited", "rate_limit_exceeded", "too_many_requests"})
RETRY_AFTER = re.compile(r"\bretry[- ]after[:= ]+(\d+)\b|\bretry in (\d+)\s*(?:seconds?|s)\b", re.I)


def _collect_codes(value, codes):
    if isinstance(value, dict):
        for key in ("type", "code"):
            if isinstance(value.get(key), str):
                codes.add(value[key].lower())
        for item in value.values():
            if isinstance(item, (dict, list)):
                _collect_codes(item, codes)
    elif isinstance(value, list):
        for item in value:
            if isinstance(item, (dict, list)):
                _collect_codes(item, codes)


def _result_evidence(result):
    fields = [str(result.get(field) or "") for field in ("stdout", "stderr", "error")]
    codes = set()
    for text in fields:
        for obj in _json_objects(text):
            _collect_codes(obj, codes)
    return "\n".join(fields), codes


def quota_exhausted_evidence(result):
    message, codes = _result_evidence(result)
    return bool(codes & QUOTA_TYPES) or bool(QUOTA_DIAGNOSTIC.search(message))


def rate_limited_evidence(result):
    message, codes = _result_evidence(result)
    return bool(codes & RATE_TYPES) or bool(RATE_DIAGNOSTIC.search(message))


def retry_after_seconds(result):
    match = RETRY_AFTER.search("\n".join(str(result.get(field) or "")
                                         for field in ("stdout", "stderr", "error")))
    return int(match.group(1) or match.group(2)) if match else None


def classify_result(result, operation="run"):
    """Add an error_code to a run result without changing its status or raw fields."""
    if result["status"] == "ok":
        answer = result.get("answer")
        if operation in ("run", "run_edit") and not (isinstance(answer, str) and answer.strip()):
            result.update(status="error", answer=None, error="没有收到有效答复", error_code="EMPTY_RESPONSE")
        else:
            result.setdefault("error_code", None)
    elif result["status"] == "timeout":
        result["error_code"] = "REQUEST_TIMEOUT" if operation in ("run", "run_edit") else "DETECT_TIMEOUT"
    elif result["status"] == "cancelled":
        result["error_code"] = "CANCELLED"
    elif result["status"] == "error":
        if result.get("error_code"):
            pass
        elif explicit_auth_failure(result):
            result["error_code"] = "AUTH_REQUIRED"
        elif result.get("launch_error") == "not_found":
            result["error_code"] = "CLI_NOT_FOUND"
        elif result.get("launch_error") == "permission":
            result["error_code"] = "CLI_PERMISSION_DENIED"
        elif result.get("launch_error") == "failed":
            result["error_code"] = "CLI_LAUNCH_FAILED"
        else:
            message = "\n".join(str(result.get(field) or "") for field in ("stderr", "stdout", "error"))
            if quota_exhausted_evidence(result):
                result["error_code"] = "QUOTA_EXHAUSTED"
            elif rate_limited_evidence(result):
                result["error_code"] = "RATE_LIMITED"
                seconds = retry_after_seconds(result)
                if seconds is not None:
                    result["retry_after"] = seconds
            elif NETWORK_DIAGNOSTIC.search(message):
                result["error_code"] = "NETWORK_ERROR"
            else:
                result["error_code"] = "UNKNOWN_ERROR"
    else:
        result.setdefault("error_code", None)
    return result


def probe(app, agent_id, adapter, timeout):
    login = usage = None
    login_auth_failed = False
    if agent_id in app.builtins:
        options = dict(timeout=timeout, cwd=app.root, cancel=app.stopping,
                       env=local_environment(app, agent_id))
        detect = run_agent(adapter, "detect", **options)
        if detect["status"] == "ok":
            if adapter["login_check"] != ["@python", "-m", "bao_os.demo", "login_unknown"]:
                login = run_agent(adapter, "login_check", **options)
                login_auth_failed = explicit_auth_failure(login)
                login.update(stdout="", stderr="")
            if login and login["status"] == "ok" and "quota" in adapter:
                usage = run_agent(adapter, "quota", **options)
    else:
        found = resolve_executable(adapter, "run")
        detect = dict(status="ok" if found else "unavailable", answer=None, stdout="",
                      stderr="", returncode=None, error=None,
                      launch_error=None if found else "not_found")
    return dict(agent_id=agent_id, checked_at=datetime.now(timezone.utc).isoformat(),
                detect=detect, login_check=login, quota=usage, auth_failed=login_auth_failed)


def get_status(app, agent_id, *, timeout=PROBE_SECONDS):
    with app.connect_lock:
        adapter = app.adapters[agent_id]
        effective = adapter_for_mode(agent_id, adapter, settings_mode(app, agent_id))
    result = probe(app, agent_id, effective, timeout)
    result.pop("auth_failed", None)
    return result


def listing(app, match, body):
    with app.connect_lock:
        return 200, {"agents": [agent(app, key) for key in sorted(app.adapters)]}


def scan(app, match, body):
    with app.scan_lock:
        with app.connect_lock:
            entries = []
            for key, adapter in app.adapters.items():
                effective = adapter_for_mode(key, adapter, settings_mode(app, key))
                entries.append((key, adapter, effective, _snapshot(app, key, adapter)))
        with ThreadPoolExecutor(max_workers=max(1, len(entries))) as pool:
            results = list(pool.map(lambda entry: probe(app, entry[0], entry[2], PROBE_SECONDS), entries))
        with app.connect_lock, closing(app.store.connect()) as db, db:
            for (key, adapter, effective, snapshot), result in zip(entries, results):
                if app.adapters.get(key) is not adapter:
                    continue
                if snapshot[0] != _generation(app, key):
                    continue
                if snapshot[1] != _fingerprint(adapter):
                    previous = db.execute(
                        "SELECT approved_command, tried_command FROM agent_state WHERE agent_id=?", (key,)
                    ).fetchone()
                    if previous:
                        command, edit_command = connection_commands(app, key, adapter)
                        if (previous["approved_command"] is not None
                                and previous["approved_command"] != command_approval(command, edit_command)):
                            db.execute("UPDATE agent_state SET approved_command=NULL WHERE agent_id=?", (key,))
                        if (previous["tried_command"] is not None
                                and previous["tried_command"] != json.dumps(command)):
                            db.execute("UPDATE agent_state SET tried_ok=0, tried_command=NULL WHERE agent_id=?", (key,))
                        db.execute(
                            """UPDATE agent_state SET blocking_code=NULL, state='unchecked',
                               error_code=NULL WHERE agent_id=?""", (key,),
                        )
                        _bump_generation(app, key)
                    continue
                if result["quota"] is not None:
                    app.quota_cache[key] = time.monotonic(), result["quota"]
                command, edit_command = _commands_for(app, key, effective)
                previous = db.execute(
                    """SELECT state, tried_ok, tried_command, approved_command, blocking_code
                       FROM agent_state WHERE agent_id=?""",
                    (key,),
                ).fetchone()
                invalidated = False
                if previous:
                    if (previous["approved_command"] is not None
                            and previous["approved_command"] != command_approval(command, edit_command)):
                        db.execute("UPDATE agent_state SET approved_command=NULL WHERE agent_id=?", (key,))
                        invalidated = True
                    if (previous["tried_command"] is not None
                            and previous["tried_command"] != json.dumps(command)):
                        db.execute("UPDATE agent_state SET tried_ok=0, tried_command=NULL WHERE agent_id=?", (key,))
                        invalidated = True
                if invalidated:
                    db.execute("UPDATE agent_state SET blocking_code=NULL WHERE agent_id=?", (key,))
                previous_state = previous["state"] if previous and not invalidated else "unchecked"
                previous_blocking = previous["blocking_code"] if previous and not invalidated else None
                if previous_blocking == "QUOTA_EXHAUSTED":
                    usage = result.get("quota")
                    if usage is not None and usage.get("status") == "ok":
                        remaining = quota_values(adapter, usage)["remaining"]
                        if remaining is not None and remaining > 0:
                            db.execute("UPDATE agent_state SET blocking_code=NULL WHERE agent_id=?", (key,))
                            previous_blocking = None
                state, error_code = "missing", None
                if result["detect"]["status"] == "ok":
                    login = result["login_check"]
                    if key not in app.builtins:
                        tried = bool(previous and previous["tried_ok"] and command
                                     and previous["tried_command"] == json.dumps(command))
                        state, error_code = ("ready", None) if tried else ("unverified", None)
                    elif result.get("auth_failed"):
                        state, error_code = "login", "AUTH_REQUIRED"
                    elif login is not None and login["status"] != "ok":
                        state, error_code = "error", "AUTH_CHECK_FAILED"
                    elif key == SETTINGS_AGENT:
                        tried = bool(previous and previous["tried_ok"] and command
                                     and previous["tried_command"] == json.dumps(command))
                        state, error_code = ("ready" if tried else "unverified"), None
                    else:
                        tried = (login is None and previous
                                 and previous["tried_ok"] and command
                                 and previous["tried_command"] == json.dumps(command))
                        state = "ready" if (login or {}).get("status") == "ok" or tried else "login"
                elif result["detect"].get("launch_error") == "not_found":
                    state, error_code = "missing", "CLI_NOT_FOUND"
                elif result["detect"].get("launch_error") == "permission":
                    state, error_code = "error", "CLI_PERMISSION_DENIED"
                elif result["detect"].get("launch_error") == "failed":
                    state, error_code = "error", "CLI_LAUNCH_FAILED"
                elif result["detect"]["status"] == "timeout":
                    state, error_code = "error", "DETECT_TIMEOUT"
                else:
                    state, error_code = "error", "DETECT_FAILED"
                if error_code in TRANSIENT_ERRORS and previous_state in RELIABLE_STATES:
                    state = previous_state
                if previous_blocking == "AUTH_REQUIRED":
                    state, error_code = "login", "AUTH_REQUIRED"
                elif previous_blocking == "QUOTA_EXHAUSTED":
                    state, error_code = "error", "QUOTA_EXHAUSTED"
                db.execute(
                    """INSERT INTO agent_state (agent_id, state, checked_at, error_code) VALUES (?, ?, ?, ?)
                       ON CONFLICT(agent_id) DO UPDATE SET state=excluded.state,
                       checked_at=excluded.checked_at, error_code=excluded.error_code""",
                    (key, state, result["checked_at"], error_code),
                )
                # Scans are serialized. A routine probe must not invalidate a live trial.
                if invalidated:
                    _bump_generation(app, key)
    return listing(app, match, body)


def status(app, match, body):
    return 200, get_status(app, match[1])


def run_connection(app, key, adapter, *, prompt, cwd, timeout, cancel, edit=False, command=None):
    env = local_environment(app, key)
    with app.connect_lock:
        current = app.adapters.get(key) is adapter
        if key == SETTINGS_AGENT and not current and command is None:
            return dict(status="unavailable", answer=None, stdout="", stderr="",
                        returncode=None, error="请先确认当前完整命令")
        snapshot = _snapshot(app, key, adapter) if current else None
        mode = settings_mode(app, key) if current else None
        effective = adapter_for_mode(key, adapter, mode)
    if adapter["run"][0] == "@python":
        env = {**os.environ, "PYTHONPATH": str(app.root.resolve())}
    if key == "opencode" and key in app.builtins:
        env = {**os.environ, "OPENCODE_CONFIG_CONTENT": json.dumps({
            "permission": {"*": "deny"},
            "policies": [{"action": "tool.use", "resource": "*", "effect": "deny"}],
        })}
    if key == "ollama" and env is not None:
        check = run_agent(effective, "login_check", cwd=cwd, timeout=min(timeout, PROBE_SECONDS),
                          cancel=cancel, env=env)
        if check["status"] != "ok":
            return check
    operation = "run_edit" if edit else "run"
    result = run_agent(effective, operation, prompt=prompt, cwd=cwd, timeout=timeout, cancel=cancel,
                       env=env, command=command)
    result = classify_result(result, operation)
    if result.get("error_code") == "QUOTA_EXHAUSTED":
        record_quota_failure(app, key, adapter, result, snapshot)
    record_auth_failure(app, key, adapter, result, snapshot)
    return result


def try_agent(app, match, body):
    key = match[1]
    with app.connect_lock:
        adapter = app.adapters[key]
        effective = adapter_for_mode(key, adapter, settings_mode(app, key))
        command, _ = _commands_for(app, key, effective)
        if command is None or body.get("command") != command:
            return 409, {"error": "请先确认当前完整命令", "command": command}
        snapshot = _snapshot(app, key, adapter)
    start = time.monotonic()
    cwd = app.data_dir / "chat"
    cwd.mkdir(exist_ok=True)
    result = run_connection(app, key, adapter, prompt=PROMPT, cwd=cwd,
                            timeout=60, cancel=app.stopping,
                            command=command if key not in app.builtins else None)
    ok = result["status"] == "ok" and isinstance(result.get("answer"), str) and bool(result["answer"].strip())
    if result["status"] == "ok" and not ok:
        result = {**result, "status": "error", "answer": None, "error": "没有收到有效答复"}
    with app.connect_lock, closing(app.store.connect()) as db, db:
        if key == SETTINGS_AGENT and app.adapters.get(key) is not adapter:
            return 409, {"error": "请先确认当前完整命令"}
        if ok and _still_current(app, key, adapter, snapshot) \
                and command == connection_commands(app, key, adapter)[0]:
            db.execute(
                """INSERT INTO agent_state (agent_id, tried_ok, state, tried_command)
                   VALUES (?, 1, 'ready', ?)
                   ON CONFLICT(agent_id) DO UPDATE SET tried_ok=1, state='ready',
                   tried_command=excluded.tried_command, error_code=NULL, blocking_code=NULL""",
                (key, json.dumps(command)))
            _bump_generation(app, key)
    payload = {field: result.get(field) for field in ("status", "answer", "stdout", "stderr", "error", "error_code")}
    if "retry_after" in result:
        payload["retry_after"] = result["retry_after"]
    return 200, payload | {"seconds": time.monotonic() - start}


def enable(app, match, body):
    key = match[1]
    active = body.get("enabled")
    if type(active) is not bool:
        raise ValueError("enabled must be boolean")
    with app.connect_lock, closing(app.store.connect()) as db:
        adapter = app.adapters[key]
        command, edit_command = connection_commands(app, key, adapter)
        if active and (command is None or ("run_edit" in adapter and edit_command is None)
                       or body.get("command") != command or body.get("edit_command") != edit_command):
            return 409, {"error": "请先确认当前完整命令"}
        row = db.execute("SELECT tried_ok, tried_command FROM agent_state WHERE agent_id=?", (key,)).fetchone()
        if active and (key not in app.builtins or key == SETTINGS_AGENT) and not (row and row["tried_ok"]
                and row["tried_command"] == json.dumps(command)):
            return 409, {"error": "请先试问并确认答案"}
        with db:
            db.execute(
                """INSERT INTO agent_state (agent_id, enabled, approved_command) VALUES (?, ?, ?)
                   ON CONFLICT(agent_id) DO UPDATE SET enabled=excluded.enabled,
                   approved_command=excluded.approved_command""",
                (key, active, command_approval(command, edit_command) if active else None),
            )
        return 200, agent(app, key)


def settings(app, match, body):
    key = match[1]
    requested = body.get("settings_mode")
    if requested not in SETTINGS_MODES:
        raise ValueError("Claude 配置来源只能是 isolated 或 user")
    with app.connect_lock:
        with closing(app.store.connect()) as db:
            app.adapters[key]
            if key != SETTINGS_AGENT:
                raise ValueError("只有 Claude Code 可以选择配置来源")
            current = settings_mode(app, key, db)
            if requested != current:
                with db:
                    db.execute(
                        """INSERT INTO agent_state
                           (agent_id, settings_mode, enabled, approved_command, state, checked_at,
                            tried_ok, tried_command, error_code, blocking_code)
                           VALUES (?, ?, 0, NULL, 'unchecked', NULL, 0, NULL, NULL, NULL)
                           ON CONFLICT(agent_id) DO UPDATE SET
                           settings_mode=excluded.settings_mode, enabled=0, approved_command=NULL,
                           state='unchecked', checked_at=NULL, tried_ok=0, tried_command=NULL,
                           error_code=NULL, blocking_code=NULL""",
                        (key, requested),
                    )
                # Invalidate callers holding the previous approval, even after switching back.
                app.adapters[key] = dict(app.adapters[key])
                _bump_generation(app, key)
        return 200, agent(app, key)


def draft_adapter(body):
    key, adapter = body.get("id"), body.get("adapter")
    if not isinstance(key, str) or not re.fullmatch(ID, key):
        raise ValueError("invalid adapter ID")
    validate_adapter(adapter)
    return key, adapter


def trial_ticket(app, key, adapter, command):
    message = json.dumps([key, adapter, command], sort_keys=True, ensure_ascii=True).encode()
    return hmac.digest(app.token.encode(), message, "sha256").hex()


def try_draft(app, match, body):
    key, adapter = draft_adapter(body)
    command = command_template(adapter, "run")
    if command is None or body.get("command") != command:
        return 409, {"error": "请先确认当前完整命令", "command": command}
    start = time.monotonic()
    cwd = app.data_dir / "chat"
    cwd.mkdir(exist_ok=True)
    result = run_connection(app, key, adapter, prompt=PROMPT, cwd=cwd, timeout=60,
                            cancel=app.stopping, command=command)
    ok = result["status"] == "ok" and isinstance(result.get("answer"), str) and bool(result["answer"].strip())
    if result["status"] == "ok" and not ok:
        result = {**result, "status": "error", "answer": None, "error": "没有收到有效答复"}
    payload = {field: result.get(field) for field in ("status", "answer", "stdout", "stderr", "error", "error_code")}
    if "retry_after" in result:
        payload["retry_after"] = result["retry_after"]
    payload["seconds"] = time.monotonic() - start
    if ok:
        payload["trial"] = trial_ticket(app, key, adapter, command)
    return 200, payload


def add(app, match, body):
    key, adapter = draft_adapter(body)
    trial = body.get("trial")
    command = command_template(adapter, "run")
    if trial is not None and (
        type(trial) is not str or not re.fullmatch(r"[a-f0-9]{64}", trial)
        or body.get("confirmed") is not True
        or not hmac.compare_digest(trial, trial_ticket(app, key, adapter, command))
    ):
        return 409, {"error": "请先试问并确认当前答案"}
    payload = json.dumps(adapter, ensure_ascii=True, indent=2)
    with app.connect_lock:
        if key in app.adapters:
            return 409, {"error": "接入 ID 已存在"}
        directory = app.data_dir / "agents"
        directory.mkdir(exist_ok=True)
        try:
            with (directory / f"{key}.json").open("x", encoding="utf-8") as stream:
                stream.write(payload)
        except FileExistsError:
            return 409, {"error": "接入 ID 已存在"}
        app.adapters[key] = adapter
        if trial:
            with closing(app.store.connect()) as db, db:
                db.execute(
                    """INSERT INTO agent_state (agent_id, tried_ok, state, tried_command)
                       VALUES (?, 1, 'ready', ?)""", (key, json.dumps(command)))
        _bump_generation(app, key)
        return 201, agent(app, key)


def export(app, match, body):
    from .server import File

    with app.connect_lock:
        payload = {"id": match[1], "adapter": app.adapters[match[1]]}
    return 200, File(json.dumps(payload, ensure_ascii=True, indent=2).encode(), f"{match[1]}.json")


def delete(app, match, body):
    key = match[1]
    with app.connect_lock:
        if key in app.builtins:
            raise ValueError("不能删除自带接入")
        app.adapters[key]
        (app.data_dir / "agents" / f"{key}.json").unlink()
        del app.adapters[key]
        with closing(app.store.connect()) as db, db:
            db.execute("DELETE FROM agent_state WHERE agent_id=?", (key,))
        _bump_generation(app, key)
    return 200, {"ok": True}


ROUTES = [
    ("GET", API, listing), ("GET", ITEM + "/status", status), ("POST", API + "/scan", scan),
    ("POST", ITEM + "/try", try_agent), ("POST", ITEM + "/enable", enable),
    ("POST", ITEM + "/settings", settings),
    ("POST", API + "/try-draft", try_draft), ("POST", API, add), ("GET", ITEM + "/export", export), ("POST", ITEM + "/delete", delete),
]
