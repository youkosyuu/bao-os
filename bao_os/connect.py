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

from . import model_options, system
from .adapters import load_adapters, validate_adapter
from .cli_output import json_objects
from .invocation import describe
from .results import public_result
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
    cli_version TEXT
);
CREATE TABLE IF NOT EXISTS agent_model_preference (
    agent_id TEXT PRIMARY KEY,
    model TEXT,
    effort TEXT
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
LOGIN_UNKNOWN = ["@python", "-m", "bao_os.demo", "login_unknown"]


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
        if "cli_version" not in columns:
            db.execute("ALTER TABLE agent_state ADD COLUMN cli_version TEXT")
        app.model_preferences = {row["agent_id"]: (row["model"], row["effort"])
                                 for row in db.execute("SELECT * FROM agent_model_preference")}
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


def connection_commands(app, key, adapter, selection=None):
    if key in app.builtins:
        chosen = selection if selection is not None else app.model_preferences.get(key, model_options.DEFAULT)
        return model_options.apply(adapter["run"], chosen), model_options.apply(adapter.get("run_edit"), chosen)
    return command_template(adapter, "run"), command_template(adapter, "run_edit")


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
    command, edit_command = connection_commands(app, key, adapter)
    approved = bool(command and ("run_edit" not in adapter or edit_command)
                    and row and row["approved_command"] == command_approval(command, edit_command))
    selected = app.model_preferences.get(key, model_options.DEFAULT)
    options = model_options.listing(key, row["cli_version"] if row else None, selected)
    return dict(id=key, builtin=key in app.builtins, command=command,
                edit_command=edit_command,
                state=row["state"] if row else "unchecked", approved=approved,
                error_code=row["error_code"] if row else None,
                enabled=bool(approved and row["enabled"] and options["reason"] != "selection_unavailable"),
                model_options=options,
                quota=quota(app, key), **{field: adapter.get(field) for field in (
                    "name", "capabilities", "install_url", "login_url", "tested",
                    "documentation", "cost_note")})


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
    r"(?:not logged in(?:\s*·\s*please run /login)?|authentication required|authentication failed"
    r"|please run /login|please log in)[.!]?",
    re.I,
)


def explicit_auth_failure(result, *, login=False):
    """Only a failed command with structured or verified diagnostic evidence counts."""
    if not result or result.get("status") != "error":
        return False
    if login and any(obj.get("loggedIn") is False or obj.get("authenticated") is False
                     for obj in json_objects(result.get("stdout"))):
        return True
    messages, codes, _ = _result_evidence(result)
    return bool(codes & AUTH_ERROR_CODES) or any(AUTH_DIAGNOSTIC.fullmatch(text) for text in messages)


def record_auth_failure(app, key, adapter, result, snapshot=None):
    if result.get("error_code") != "AUTH_REQUIRED" or app.adapters.get(key) is not adapter:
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
    r"(?:(?:fetch failed|network error)[: ]+)?(?:ECONNRESET|ECONNREFUSED|ENOTFOUND|EAI_AGAIN|ETIMEDOUT)"
    r"|network error|fetch failed|connection (?:reset|refused|closed|timed out)",
    re.I,
)
QUOTA_DIAGNOSTIC = re.compile(
    r"(?:quota exceeded|usage limit reached|insufficient quota|out of quota|quota exhausted)[.!]?",
    re.I,
)
QUOTA_TYPES = frozenset({"insufficient_quota", "quota_exhausted", "quota_exceeded"})
RATE_DIAGNOSTIC = re.compile(
    r"(?:429|(?:HTTP 429 RESOURCE_EXHAUSTED: )?(?:rate limit(?:ed| exceeded)?|too many requests)"
    r"(?:[.;] retry (?:after|in) \d{1,6}(?: seconds?)?)?)[.!]?", re.I,
)
RATE_TYPES = frozenset({"rate_limit_error", "rate_limited", "rate_limit_exceeded", "too_many_requests"})
RETRY_AFTER = re.compile(r"\bretry (?:after|in) (\d{1,6})\b", re.I)
ERROR_EVENTS = frozenset({"error", "turn.failed", "session.error", "response.failed"})


def _result_evidence(result):
    # Plain diagnostics must occupy the complete stderr stream. In event streams only
    # top-level error envelopes contribute evidence, never arbitrary nested tool text.
    messages = [str(result.get("stderr") or "").strip()]
    codes, retries = set(), []
    for stream in ("stdout", "stderr"):
        for obj in json_objects(result.get(stream)):
            kind = obj.get("type")
            if kind == "result" and obj.get("is_error") is True and isinstance(obj.get("result"), str):
                messages.append(obj["result"].strip())
                continue
            if (kind is not None and (not isinstance(kind, str) or kind not in ERROR_EVENTS)
                    or kind is None and "error" not in obj):
                continue
            error = obj.get("error")
            if isinstance(error, str):
                codes.add(error.lower())
            elif isinstance(error, dict):
                obj = error
            for key in ("type", "code"):
                if isinstance(obj.get(key), str):
                    codes.add(obj[key].lower())
            status = obj.get("statusCode", obj.get("status"))
            if status == 401:
                codes.add("authentication_error")
            elif status == 429:
                codes.add("rate_limited")
            if isinstance(obj.get("message"), str):
                messages.append(obj["message"].strip())
            seconds = obj.get("retry_after")
            if type(seconds) is int and 0 <= seconds <= 86400:
                retries.append(seconds)
    return messages, codes, retries


def quota_exhausted_evidence(result):
    messages, codes, _ = _result_evidence(result)
    return bool(codes & QUOTA_TYPES) or any(QUOTA_DIAGNOSTIC.fullmatch(text) for text in messages)


def rate_limited_evidence(result):
    messages, codes, _ = _result_evidence(result)
    return bool(codes & RATE_TYPES) or any(RATE_DIAGNOSTIC.fullmatch(text) for text in messages)


def retry_after_seconds(result):
    messages, _, retries = _result_evidence(result)
    for text in messages:
        if RATE_DIAGNOSTIC.fullmatch(text) and (match := RETRY_AFTER.search(text)):
            seconds = int(match[1])
            if seconds <= 86400:
                retries.append(seconds)
    return max(retries, default=None)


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
            messages, _, _ = _result_evidence(result)
            if quota_exhausted_evidence(result):
                result["error_code"] = "QUOTA_EXHAUSTED"
            elif rate_limited_evidence(result):
                result["error_code"] = "RATE_LIMITED"
                seconds = retry_after_seconds(result)
                if seconds is not None:
                    result["retry_after"] = seconds
            elif any(NETWORK_DIAGNOSTIC.fullmatch(text) for text in messages):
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
            if adapter["login_check"] != LOGIN_UNKNOWN:
                login = run_agent(adapter, "login_check", **options)
                login_auth_failed = explicit_auth_failure(login, login=True)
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
    result = probe(app, agent_id, adapter, timeout)
    result.pop("auth_failed", None)
    if result["quota"] is not None:
        result["quota"] = public_result(result["quota"]) | quota_values(adapter, result["quota"])
    for field in ("detect", "login_check"):
        if result[field] is not None:
            result[field] = public_result(result[field])
    return result


def listing(app, match, body):
    with app.connect_lock:
        return 200, {"agents": [agent(app, key) for key in sorted(app.adapters)]}


def scan(app, match, body):
    with app.scan_lock:
        with app.connect_lock:
            entries = [(key, adapter, _snapshot(app, key, adapter))
                       for key, adapter in app.adapters.items()]
        with ThreadPoolExecutor(max_workers=max(1, len(entries))) as pool:
            results = list(pool.map(lambda entry: probe(app, entry[0], entry[1], PROBE_SECONDS), entries))
        with app.connect_lock, closing(app.store.connect()) as db, db:
            for (key, adapter, snapshot), result in zip(entries, results):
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
                command, edit_command = connection_commands(app, key, adapter)
                previous = db.execute(
                    """SELECT state, tried_ok, tried_command, approved_command, blocking_code, cli_version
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
                    if result.get("auth_failed"):
                        state, error_code = "login", "AUTH_REQUIRED"
                    elif login is not None and login["status"] != "ok":
                        state, error_code = "error", "AUTH_CHECK_FAILED"
                    elif login is None:
                        tried = bool(previous and previous["tried_ok"] and command
                                     and previous["tried_command"] == json.dumps(command))
                        state, error_code = ("ready" if tried else "unverified"), None
                    else:
                        state = "ready"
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
                version = model_options.detected_version(key, result["detect"]) if key in app.builtins else None
                selected = app.model_preferences.get(key, model_options.DEFAULT)
                version_changed = bool(previous and selected != model_options.DEFAULT and version
                                       and version != previous["cli_version"] and previous["cli_version"])
                if version_changed:
                    _reset_model_confirmation(db, key)
                if state == "ready" and key in app.model_preferences:
                    if version_changed or not (previous and previous["tried_ok"]
                                               and previous["tried_command"] == json.dumps(command)):
                        state = "unverified"
                db.execute(
                    """INSERT INTO agent_state (agent_id, state, checked_at, error_code, cli_version) VALUES (?, ?, ?, ?, ?)
                       ON CONFLICT(agent_id) DO UPDATE SET state=excluded.state,
                       checked_at=excluded.checked_at, error_code=excluded.error_code,
                       cli_version=COALESCE(excluded.cli_version, agent_state.cli_version)""",
                    (key, state, result["checked_at"], error_code, version),
                )
                # Scans are serialized. A routine probe must not invalidate a live trial.
                if invalidated or version_changed:
                    _bump_generation(app, key)
    return listing(app, match, body)


def status(app, match, body):
    return 200, get_status(app, match[1])


def _model_options_request(app, key, body):
    current = agent(app, key)
    selection = body.get("model"), body.get("effort")
    if (key not in app.builtins or key not in model_options.VERSIONS
            or not model_options.compatible(key, current["model_options"]["version"], selection)):
        return None
    command, edit_command = connection_commands(app, key, app.adapters[key], selection)
    return selection, {"command": command, "edit_command": edit_command}


def preview_model_options(app, match, body):
    with app.connect_lock:
        requested = _model_options_request(app, match[1], body)
        if requested is None:
            return 409, {"error": "所选模型或思考强度不可用", "error_code": "MODEL_OPTIONS_UNAVAILABLE"}
        return 200, requested[1]


def _reset_model_confirmation(db, key):
    db.execute("""INSERT INTO agent_state (agent_id, state) VALUES (?, 'unverified')
                  ON CONFLICT(agent_id) DO UPDATE SET tried_ok=0, tried_command=NULL, approved_command=NULL,
                  error_code=CASE WHEN blocking_code IS NULL THEN NULL ELSE error_code END,
                  state=CASE WHEN blocking_code IS NULL THEN 'unverified' ELSE state END""", (key,))


def save_model_options(app, match, body):
    key = match[1]
    with app.connect_lock:
        requested = _model_options_request(app, key, body)
        if requested is None:
            return 409, {"error": "所选模型或思考强度不可用", "error_code": "MODEL_OPTIONS_UNAVAILABLE"}
        selection, commands = requested
        if any(body.get(field) != value for field, value in commands.items()):
            return 409, {"error": "请先确认当前完整命令"}
        if selection == app.model_preferences.get(key, model_options.DEFAULT):
            return 200, agent(app, key)
        with closing(app.store.connect()) as db, db:
            db.execute("""INSERT INTO agent_model_preference VALUES (?, ?, ?)
                          ON CONFLICT(agent_id) DO UPDATE SET model=excluded.model, effort=excluded.effort""",
                       (key, *selection))
            _reset_model_confirmation(db, key)
        app.model_preferences[key] = selection
        _bump_generation(app, key)
        return 200, agent(app, key)


def model_unavailable(key, operation, selection, *, cancelled=False):
    result = dict(status="cancelled" if cancelled else "unavailable", answer=None, stdout="", stderr="",
                  error="所选模型或思考强度不可用", error_code="CANCELLED" if cancelled else "MODEL_OPTIONS_UNAVAILABLE",
                  invocation={"requested_model": selection[0], "reasoning_effort": selection[1]})
    result["invocation"] = describe(key, operation, result, builtin=True)
    return public_result(result)


def run_connection(app, key, adapter, *, prompt, cwd, timeout, cancel, edit=False, command=None,
                   selection=None, confirmed_snapshot=None):
    env = local_environment(app, key)
    operation = "run_edit" if edit else "run"
    with app.connect_lock:
        snapshot = _snapshot(app, key, adapter) if app.adapters.get(key) is adapter else None
        saved = app.model_preferences.get(key)
        if ((snapshot is not None and selection != saved)
                or (confirmed_snapshot is not None and (selection is not None or saved is not None)
                    and confirmed_snapshot != snapshot)):
            return model_unavailable(key, operation, selection or model_options.DEFAULT)
    if adapter["run"][0] == "@python":
        env = {**os.environ, "PYTHONPATH": str(app.root.resolve())}
    if key == "opencode" and key in app.builtins:
        env = {**os.environ, "OPENCODE_CONFIG_CONTENT": json.dumps({
            "permission": {"*": "deny"},
            "policies": [{"action": "tool.use", "resource": "*", "effect": "deny"}],
        })}
    execution_adapter = adapter
    if selection is not None and selection != model_options.DEFAULT:
        check = run_agent(adapter, "detect", cwd=app.root, timeout=min(timeout, PROBE_SECONDS), cancel=cancel)
        version = model_options.detected_version(key, check)
        if not model_options.compatible(key, version, selection):
            if check["status"] != "cancelled":
                with app.connect_lock, closing(app.store.connect()) as db, db:
                    if _still_current(app, key, adapter, snapshot):
                        row = db.execute("SELECT cli_version FROM agent_state WHERE agent_id=?", (key,)).fetchone()
                        if version and row and row["cli_version"] != version:
                            _reset_model_confirmation(db, key)
                            _bump_generation(app, key)
                        if version:
                            db.execute("UPDATE agent_state SET cli_version=? WHERE agent_id=?", (version, key))
            return model_unavailable(key, operation, selection, cancelled=check["status"] == "cancelled")
        execution_adapter = dict(adapter, **{operation: model_options.apply(adapter[operation], selection)})
    if key == "ollama" and env is not None:
        check = run_agent(adapter, "login_check", cwd=cwd, timeout=min(timeout, PROBE_SECONDS),
                          cancel=cancel, env=env)
        if check["status"] != "ok":
            check = classify_result(check, "login_check")
            check["invocation"] = describe(key, operation, check, builtin=True)
            return public_result(check)
    result = run_agent(execution_adapter, operation, prompt=prompt, cwd=cwd, timeout=timeout, cancel=cancel,
                       env=env, command=command)
    result = classify_result(result, operation)
    if result.get("error_code") == "QUOTA_EXHAUSTED":
        record_quota_failure(app, key, adapter, result, snapshot)
    record_auth_failure(app, key, adapter, result, snapshot)
    result["invocation"] = describe(key, operation, result, builtin=key in app.builtins)
    return public_result(result)


def try_agent(app, match, body):
    key = match[1]
    with app.connect_lock:
        adapter = app.adapters[key]
        command, _ = connection_commands(app, key, adapter)
        if command is None or body.get("command") != command:
            return 409, {"error": "请先确认当前完整命令", "command": command}
        selection = app.model_preferences.get(key)
        snapshot = _snapshot(app, key, adapter)
    start = time.monotonic()
    cwd = app.data_dir / "chat"
    cwd.mkdir(exist_ok=True)
    result = run_connection(app, key, adapter, prompt=PROMPT, cwd=cwd,
                            timeout=60, cancel=app.stopping,
                            command=command if key not in app.builtins else None, selection=selection,
                            confirmed_snapshot=snapshot)
    ok = result["status"] == "ok" and isinstance(result.get("answer"), str) and bool(result["answer"].strip())
    if result["status"] == "ok" and not ok:
        result = {**result, "status": "error", "answer": None, "error": "没有收到有效答复"}
    with app.connect_lock, closing(app.store.connect()) as db, db:
        if ok and _still_current(app, key, adapter, snapshot) \
                and command == connection_commands(app, key, adapter)[0]:
            db.execute(
                """INSERT INTO agent_state (agent_id, tried_ok, state, tried_command)
                   VALUES (?, 1, 'ready', ?)
                   ON CONFLICT(agent_id) DO UPDATE SET tried_ok=1, state='ready',
                   tried_command=excluded.tried_command, error_code=NULL, blocking_code=NULL""",
                (key, json.dumps(command)))
            _bump_generation(app, key)
    payload = {field: result.get(field) for field in
               ("status", "answer", "stdout", "stderr", "error", "error_code", "invocation")}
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
        needs_trial = key not in app.builtins or adapter.get("login_check") == LOGIN_UNKNOWN or key in app.model_preferences
        if active and agent(app, key)["model_options"]["reason"] == "selection_unavailable":
            return 409, {"error": "所选模型或思考强度不可用", "error_code": "MODEL_OPTIONS_UNAVAILABLE"}
        if active and needs_trial and not (row and row["tried_ok"] and row["tried_command"] == json.dumps(command)):
            return 409, {"error": "请先试问并确认答案"}
        with db:
            db.execute(
                """INSERT INTO agent_state (agent_id, enabled, approved_command) VALUES (?, ?, ?)
                   ON CONFLICT(agent_id) DO UPDATE SET enabled=excluded.enabled,
                   approved_command=excluded.approved_command""",
                (key, active, command_approval(command, edit_command) if active else None),
            )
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
    payload = {field: result.get(field) for field in
               ("status", "answer", "stdout", "stderr", "error", "error_code", "invocation")}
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
    ("POST", ITEM + "/model-options/preview", preview_model_options),
    ("POST", ITEM + "/model-options", save_model_options),
    ("POST", API + "/try-draft", try_draft), ("POST", API, add), ("GET", ITEM + "/export", export), ("POST", ITEM + "/delete", delete),
]
