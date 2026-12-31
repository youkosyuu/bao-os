import json
import os
import re
import sqlite3
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from bao_os import connect
from bao_os.server import Application

ROOT = Path(__file__).resolve().parents[1]

CLAUDE_STUB = """\
import pathlib
import sys

argv = sys.argv[1:]
mode_file = pathlib.Path(__file__).with_name("claude_stub_mode.txt")
mode = mode_file.read_text(encoding="utf-8").strip() if mode_file.exists() else "user-only"


def fail(code, message):
    sys.stderr.write(message + "\\n")
    raise SystemExit(code)


def source():
    if "--setting-sources" not in argv:
        return None, None
    index = argv.index("--setting-sources")
    if index + 1 >= len(argv):
        fail(2, "missing setting source")
    return argv[index + 1], index


if "--version" in argv:
    print("stub-claude 1.0")
    raise SystemExit(0)

if "auth" in argv and "status" in argv:
    src, index = source()
    if src is None:
        fail(2, "missing --setting-sources")
    if index > argv.index("auth"):
        fail(2, "error: unknown option '--setting-sources'")
    if src in ("project", "local") or (src and "," in src):
        fail(2, "unsupported setting sources")
    allowed = {None, "user"} | ({""} if mode == "isolated-ok" else set())
    if src not in allowed:
        fail(1, "Not logged in. Run claude auth login to authenticate.")
    print("Logged in. fake-auth-marker-7c2e")
    raise SystemExit(0)

src, index = source()
if src is None:
    fail(3, "missing --setting-sources")
if src in ("project", "local") or (src and "," in src) or src not in ("", "user"):
    fail(2, "unsupported setting sources")
if mode != "isolated-ok" and src == "":
    fail(1, "Not logged in · Please run /login")
for flag in ("--tools", "--allowedTools", "--strict-mcp-config", "--disallowedTools"):
    if flag not in argv:
        fail(3, "tool limits missing")
if argv[argv.index("--disallowedTools") + 1] != "mcp__*":
    fail(3, "mcp limits missing")
tools = argv[argv.index("--tools") + 1]
is_edit = "--permission-mode" in argv
if is_edit:
    if argv[argv.index("--permission-mode") + 1] != "acceptEdits":
        fail(3, "edit mode missing")
    if "Edit" not in tools or "Write" not in tools:
        fail(3, "edit tools missing")
elif "Edit" in tools or "Write" in tools:
    fail(3, "write tools leaked")
print("Stub Claude reply")
"""


class ConnectTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR"))
        self.addCleanup(directory.cleanup)
        self.db = Path(directory.name) / "bao.sqlite3"
        self.app = Application(ROOT, self.db)
        self.addCleanup(self.app.close)
        self.adapter = dict(self.app.adapters["echo"], name="本地测试")
        self.adapter.pop("run_edit")
        self.adapter["capabilities"] = dict(self.adapter["capabilities"], edit_files=False)

    def call(self, method, path, body=None):
        for verb, pattern, handler in connect.ROUTES:
            match = re.fullmatch(pattern, path)
            if method == verb and match:
                return handler(self.app, match, body)
        self.fail(path)

    def call_on(self, app, method, path, body=None):
        for verb, pattern, handler in connect.ROUTES:
            match = re.fullmatch(pattern, path)
            if method == verb and match:
                return handler(app, match, body)
        self.fail(path)

    def claude_stub(self, mode="user-only", app=None):
        app = app or self.app
        stub = self.db.parent / "claude_stub.py"
        stub.write_text(CLAUDE_STUB, encoding="utf-8")
        (self.db.parent / "claude_stub_mode.txt").write_text(mode, encoding="utf-8")
        base = app.adapters["claude-code"]
        adapter = dict(base)
        for field in ("detect", "login_check", "run", "run_edit"):
            if field in base:
                adapter[field] = ["@python", str(stub), *base[field][1:]]
        app.adapters["claude-code"] = adapter
        return adapter

    def test_unknown_login_requires_matching_trial(self):
        base = "/api/agents"
        path = base + "/opencode"
        adapter = self.app.adapters["opencode"]
        self.app.adapters = {"opencode": adapter}
        adapter["detect"] = ["@python", "-c", "print('version')"]
        adapter["run"] = ["@python", "-c", "print('ok')", "{prompt}"]

        def scan():
            return self.call("POST", base + "/scan", {})[1]["agents"][0]

        item = scan()
        self.assertEqual((item["state"], item["error_code"]), ("unverified", None))
        command = item["command"]
        enable = dict(enabled=True, command=command)
        self.assertEqual(self.call("POST", path + "/enable", enable)[0], 409)
        self.assertEqual(self.call("POST", path + "/try", dict(command=command))[1]["status"], "ok")
        self.assertEqual(scan()["state"], "ready")
        self.assertEqual(self.call("POST", path + "/enable", enable)[0], 200)
        adapter["run"] = ["@python", "-c", "import sys; sys.exit('Not logged in')", "{prompt}"]
        changed = scan()
        self.assertEqual((changed["state"], changed["enabled"]), ("unverified", False))
        self.call("POST", path + "/try", dict(command=changed["command"]))
        failed = scan()
        self.assertEqual((failed["state"], failed["error_code"]), ("login", "AUTH_REQUIRED"))

    def test_import_requires_confirmation_and_try(self):
        base = "/api/agents"
        item = base + "/custom"
        config = dict(self.adapter, detect=["must-not-execute"], login_check=["must-not-execute"])
        status, imported = self.call("POST", base, dict(id="custom", adapter=config))
        self.assertEqual(status, 201)
        command = imported["command"]
        self.assertEqual(command, [sys.executable, "-B", "-X", "utf8",
                                   *(arg.replace("{app_root}", str(ROOT)) for arg in config["run"][1:])])
        self.assertEqual(self.call("POST", item + "/enable", dict(enabled=True, command=command))[0], 409)
        self.assertEqual(self.call("POST", item + "/try", dict(command=["wrong"]))[0], 409)
        self.assertEqual(self.app.ask("custom", "hello")["status"], "unavailable")
        with patch.object(connect, "run_agent", side_effect=AssertionError("unexpected launch")):
            self.assertEqual(self.call("GET", item + "/status")[1]["detect"]["status"], "ok")
        self.assertEqual(self.call("POST", item + "/try", dict(command=command))[1]["answer"], "你好，离线演示已就绪。")
        self.assertTrue(self.call("POST", item + "/enable", dict(enabled=True, command=command))[1]["enabled"])
        self.assertEqual(self.app.ask("custom", "hello")["answer"], "hello")
        exported = self.call("GET", item + "/export")[1]
        self.assertEqual(json.loads(exported.data), dict(id="custom", adapter=config))
        second = Application(ROOT, self.db)
        self.addCleanup(second.close)
        self.assertIn("custom", connect.enabled(second))

    def test_draft_is_saved_only_after_matching_trial(self):
        base = "/api/agents"
        draft = dict(id="custom", adapter=self.adapter, command=self.adapter["run"])
        with patch.object(connect, "run_agent", side_effect=AssertionError("unexpected launch")):
            status, preview = self.call("POST", base + "/try-draft", draft)
        self.assertEqual(status, 409)
        self.assertEqual(preview["command"][0], sys.executable)
        draft["command"] = preview["command"]
        status, response = self.call("POST", base + "/try-draft", draft)
        self.assertEqual(status, 200)
        self.assertNotIn("custom", self.app.adapters)
        draft["trial"] = response["trial"]
        self.assertEqual(self.call("POST", base, draft)[0], 409)
        draft["confirmed"] = True
        changed = dict(draft, adapter=dict(self.adapter, name="changed"))
        self.assertEqual(self.call("POST", base, changed)[0], 409)
        self.assertEqual(self.call("POST", base, draft)[0], 201)

    def test_import_approves_the_resolved_executable(self):
        base = "/api/agents"
        item = base + "/custom"
        end, text = (".cmd", "@<nul set /p =local reply\n@exit /b 0\n") if os.name == "nt" else ("", "#!/bin/sh\nprintf 'local reply'\n")
        script = self.db.parent / f"first{end}"
        replacement = self.db.parent / f"second{end}"
        for executable in (script, replacement):
            executable.write_text(text, encoding="utf-8")
            executable.chmod(0o700)
        config = dict(self.adapter, run=["missing-bao-test-command"], locations=[str(script)])
        status, preview = self.call("POST", base, dict(id="custom", adapter=config))
        self.assertEqual(status, 201)
        self.assertEqual(preview["command"], [str(script)])
        with patch.object(connect, "run_agent", side_effect=AssertionError("unexpected launch")):
            self.assertEqual(self.call("POST", item + "/try", dict(command=config["run"]))[0], 409)
        self.assertEqual(self.call("POST", item + "/try", dict(command=[str(script)]))[1]["answer"],
                         "local reply")
        self.assertTrue(self.call("POST", item + "/enable", dict(enabled=True, command=[str(script)]))[1]["enabled"])
        self.assertEqual(self.app.ask("custom", "hello")["answer"], "local reply")
        self.app.adapters["custom"]["locations"] = [str(replacement)]
        self.assertEqual(self.app.ask("custom", "hello")["status"], "unavailable")
        self.assertEqual(self.call("POST", item + "/enable", dict(enabled=True, command=[str(script)]))[0], 409)
        self.assertEqual(self.call("POST", item + "/enable", dict(enabled=True, command=[str(replacement)]))[0], 409)

    def test_builtins_and_edit_command_approval(self):
        base = "/api/agents"
        agents = {item["id"]: item for item in self.call("GET", base)[1]["agents"]}
        self.assertEqual(set(agents), {"echo", "organize", "claude-code", "codex", "agy",
                                      "gemini", "opencode", "qwen", "kimi", "ollama"})
        self.assertTrue(agents["codex"]["cost_note"])
        item = base + "/codex"
        body = dict(enabled=True, command=agents["codex"]["command"])
        self.assertEqual(self.call("POST", item + "/enable", body)[0], 409)
        body["edit_command"] = agents["codex"]["edit_command"]
        self.assertTrue(self.call("POST", item + "/enable", body)[1]["enabled"])
        with patch.object(connect, "run_agent", return_value={"status": "ok", "answer": "ok"}) as run:
            self.assertEqual(self.app.ask("codex", "test", cwd=ROOT, edit=True)["status"], "ok")
            self.assertEqual(run.call_args.args[1], "run_edit")
            self.assertEqual(run.call_args.kwargs["cwd"], ROOT)
            self.app.ask("codex", "test")
            self.assertEqual(run.call_args.args[1], "run")
            self.assertEqual(self.app.ask("codex", "test", edit=True)["status"], "unavailable")
        self.app.adapters["codex"]["run_edit"] = ["changed"]
        updated = {item["id"]: item for item in self.call("GET", base)[1]["agents"]}
        self.assertFalse(updated["codex"]["enabled"])

    def test_scan_timeout_is_not_missing_and_other_tools_still_scan(self):
        base = "/api/agents"

        def fake_run(adapter, operation, **options):
            if adapter["name"] == "Claude Code":
                return dict(status="timeout", stdout="", stderr="")
            return dict(status="ok", stdout="", stderr="")

        with patch.object(connect, "run_agent", side_effect=fake_run):
            code, listing = self.call("POST", base + "/scan", {})
        self.assertEqual(code, 200)
        agents = {item["id"]: item for item in listing["agents"]}
        self.assertEqual((agents["claude-code"]["state"], agents["claude-code"]["error_code"]),
                         ("error", "DETECT_TIMEOUT"))
        self.assertEqual((agents["echo"]["state"], agents["echo"]["error_code"]), ("ready", None))

    def test_default_claude_scan_checks_isolated_auth_and_reports_login(self):
        base = "/api/agents"
        self.claude_stub("user-only")
        status, snapshot = self.call("GET", base + "/claude-code/status")
        self.assertEqual(status, 200)
        self.assertEqual(snapshot["login_check"]["status"], "error")
        code, listing = self.call("POST", base + "/scan", {})
        self.assertEqual(code, 200)
        claude = {item["id"]: item for item in listing["agents"]}["claude-code"]
        self.assertEqual((claude["state"], claude["error_code"]), ("login", "AUTH_REQUIRED"))
        for command in (claude["command"], claude["edit_command"]):
            index = command.index("--setting-sources")
            self.assertEqual(command[index + 1], "")
            self.assertNotIn("project", command)
            self.assertNotIn("local", command)

    def test_isolated_authenticated_claude_can_try_chat_and_edit_with_tool_limits(self):
        base = "/api/agents"
        self.claude_stub("isolated-ok")
        status, snapshot = self.call("GET", base + "/claude-code/status")
        self.assertEqual((status, snapshot["login_check"]["status"]), (200, "ok"))
        code, listing = self.call("POST", base + "/scan", {})
        self.assertEqual(code, 200)
        claude = {item["id"]: item for item in listing["agents"]}["claude-code"]
        self.assertEqual(claude["error_code"], None)
        for command in (claude["command"], claude["edit_command"]):
            index = command.index("--setting-sources")
            self.assertEqual(command[index + 1], "")
        status, result = self.call("POST", base + "/claude-code/try", dict(command=claude["command"]))
        self.assertEqual((status, result["status"], result["answer"].strip()),
                         (200, "ok", "Stub Claude reply"))
        enabled = self.call("POST", base + "/claude-code/enable",
                            dict(enabled=True, command=claude["command"],
                                 edit_command=claude["edit_command"]))
        self.assertEqual(enabled[0], 200)
        self.assertEqual(self.app.ask("claude-code", "hello")["answer"].strip(), "Stub Claude reply")
        edit_dir = self.db.parent / "edit"
        edit_dir.mkdir()
        self.assertEqual(self.app.ask("claude-code", "change a file", cwd=edit_dir, edit=True)["answer"].strip(),
                         "Stub Claude reply")

    def test_scan_separates_missing_program_from_failed_detection(self):
        missing = dict(self.app.adapters["echo"], name="Missing probe",
                       detect=["bao-missing-command-for-test", "--version"])
        failing = dict(self.app.adapters["echo"], name="Failing probe",
                       detect=["@python", "-c", "import sys; sys.exit(3)"])
        self.app.adapters.update(missing_probe=missing, failing_probe=failing)
        self.app.builtins = self.app.builtins | {"missing_probe", "failing_probe"}
        code, listing = self.call("POST", "/api/agents/scan", {})
        self.assertEqual(code, 200)
        agents = {item["id"]: item for item in listing["agents"]}
        self.assertEqual((agents["missing_probe"]["state"], agents["missing_probe"]["error_code"]),
                         ("missing", "CLI_NOT_FOUND"))
        self.assertEqual((agents["failing_probe"]["state"], agents["failing_probe"]["error_code"]),
                         ("error", "DETECT_FAILED"))
        self.assertEqual((agents["echo"]["state"], agents["echo"]["error_code"]), ("ready", None))

    def test_scan_separates_launch_permission_from_other_launch_failures(self):
        permission = dict(self.app.adapters["echo"], name="Permission probe",
                          detect=["@python", "-c", "pass", "permission-probe"])
        broken = dict(self.app.adapters["echo"], name="Broken probe",
                      detect=["@python", "-c", "pass", "launch-probe"])
        self.app.adapters.update(permission_probe=permission, broken_probe=broken)
        self.app.builtins = self.app.builtins | {"permission_probe", "broken_probe"}
        real_popen = __import__("subprocess").Popen

        def fake_popen(argv, *args, **options):
            if "permission-probe" in argv:
                raise PermissionError(13, "Permission denied")
            if "launch-probe" in argv:
                raise OSError(8, "Exec format error")
            return real_popen(argv, *args, **options)

        with patch("bao_os.runner.subprocess.Popen", side_effect=fake_popen):
            code, listing = self.call("POST", "/api/agents/scan", {})
        self.assertEqual(code, 200)
        agents = {item["id"]: item for item in listing["agents"]}
        self.assertEqual((agents["permission_probe"]["state"], agents["permission_probe"]["error_code"]),
                         ("error", "CLI_PERMISSION_DENIED"))
        self.assertEqual((agents["broken_probe"]["state"], agents["broken_probe"]["error_code"]),
                         ("error", "CLI_LAUNCH_FAILED"))
        self.assertEqual((agents["echo"]["state"], agents["echo"]["error_code"]), ("ready", None))

    def test_scan_does_not_treat_a_failed_login_check_as_needing_login(self):
        auth = dict(self.app.adapters["echo"], name="Auth check probe",
                    detect=["@python", "-c", "pass"],
                    login_check=["@python", "-c", "import sys; sys.exit(1)"])
        self.app.adapters["auth_probe"] = auth
        self.app.builtins = self.app.builtins | {"auth_probe"}
        code, listing = self.call("POST", "/api/agents/scan", {})
        self.assertEqual(code, 200)
        agents = {item["id"]: item for item in listing["agents"]}
        self.assertEqual((agents["auth_probe"]["state"], agents["auth_probe"]["error_code"]),
                         ("error", "AUTH_CHECK_FAILED"))
        self.assertEqual((agents["echo"]["state"], agents["echo"]["error_code"]), ("ready", None))

    def test_scan_keeps_a_ready_conclusion_through_a_temporary_detect_timeout(self):
        base = "/api/agents"

        def ok_run(adapter, operation, **options):
            return dict(status="ok", stdout="", stderr="")

        def timeout_codex(adapter, operation, **options):
            if adapter["name"] == "Codex CLI" and operation == "detect":
                return dict(status="timeout", stdout="", stderr="")
            return dict(status="ok", stdout="", stderr="")

        with patch.object(connect, "run_agent", side_effect=ok_run):
            self.call("POST", base + "/scan", {})
        with patch.object(connect, "run_agent", side_effect=timeout_codex):
            code, listing = self.call("POST", base + "/scan", {})
        self.assertEqual(code, 200)
        agents = {item["id"]: item for item in listing["agents"]}
        self.assertEqual((agents["codex"]["state"], agents["codex"]["error_code"]),
                         ("ready", "DETECT_TIMEOUT"))
        self.assertEqual((agents["echo"]["state"], agents["echo"]["error_code"]), ("ready", None))
        persisted = {item["id"]: item for item in self.call("GET", base)[1]["agents"]}
        self.assertEqual((persisted["codex"]["state"], persisted["codex"]["error_code"]),
                         ("ready", "DETECT_TIMEOUT"))
        with patch.object(connect, "run_agent", side_effect=ok_run):
            code, listing = self.call("POST", base + "/scan", {})
        agents = {item["id"]: item for item in listing["agents"]}
        self.assertEqual((agents["codex"]["state"], agents["codex"]["error_code"]), ("ready", None))

    def test_old_database_keeps_choices_and_newer_failure_after_restart(self):
        folder = tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR"))
        self.addCleanup(folder.cleanup)
        db_path = Path(folder.name) / "old.sqlite3"
        codex = self.app.adapters["codex"]
        approved = connect.command_approval(codex["run"], codex.get("run_edit"))
        connection = sqlite3.connect(db_path)
        connection.execute("""CREATE TABLE agent_state (
            agent_id TEXT PRIMARY KEY,
            enabled INTEGER NOT NULL DEFAULT 0,
            approved_command TEXT,
            state TEXT NOT NULL DEFAULT 'unchecked',
            checked_at TEXT,
            tried_ok INTEGER NOT NULL DEFAULT 0,
            tried_command TEXT
        )""")
        connection.execute(
            """INSERT INTO agent_state
               (agent_id, enabled, approved_command, state, checked_at, tried_ok, tried_command)
               VALUES (?, 1, ?, 'ready', ?, 1, ?)""",
            ("codex", approved, "2026-06-01T00:00:00+00:00", json.dumps(codex["run"])),
        )
        connection.commit()
        connection.close()

        def route(app, method, path, body=None):
            for verb, pattern, handler in connect.ROUTES:
                match = re.fullmatch(pattern, path)
                if method == verb and match:
                    return handler(app, match, body)
            self.fail(path)

        old = Application(ROOT, db_path)
        self.addCleanup(old.close)
        agents = {item["id"]: item for item in route(old, "GET", "/api/agents")[1]["agents"]}
        self.assertEqual((agents["codex"]["state"], agents["codex"]["error_code"],
                          agents["codex"]["enabled"], agents["codex"]["approved"]),
                         ("ready", None, True, True))
        run_id = old.store.create_run("echo", "hello")
        old.store.finish_run(run_id, dict(status="ok", answer="hi"))

        def fail_codex(adapter, operation, **options):
            if adapter["name"] == "Codex CLI":
                return dict(status="error", stdout="", stderr="", launch_error="permission")
            return dict(status="ok", stdout="", stderr="")

        with patch.object(connect, "run_agent", side_effect=fail_codex):
            code, payload = route(old, "POST", "/api/agents/scan", {})
        self.assertEqual(code, 200)
        agents = {item["id"]: item for item in payload["agents"]}
        self.assertEqual((agents["codex"]["state"], agents["codex"]["error_code"],
                          agents["codex"]["enabled"], agents["codex"]["approved"]),
                         ("error", "CLI_PERMISSION_DENIED", True, True))
        old.close()

        restarted = Application(ROOT, db_path)
        self.addCleanup(restarted.close)
        agents = {item["id"]: item for item in route(restarted, "GET", "/api/agents")[1]["agents"]}
        self.assertEqual((agents["codex"]["state"], agents["codex"]["error_code"],
                          agents["codex"]["enabled"], agents["codex"]["approved"]),
                         ("error", "CLI_PERMISSION_DENIED", True, True))
        self.assertEqual((restarted.store.get_run(run_id)["status"],
                          restarted.store.get_run(run_id)["result"]),
                         ("ok", dict(status="ok", answer="hi")))

    def test_scan_marks_untried_custom_tool_unverified_and_missing_custom_missing(self):
        base = "/api/agents"
        marker = self.db.parent / "custom-detected"
        detect = ["@python", "-c", f"import pathlib; pathlib.Path(r'{marker}').write_text('ran')"]
        run = ["@python", "-c",
               f"import pathlib, sys; pathlib.Path(r'{marker}').write_text('run'); print(sys.stdin.read())"]
        config = dict(self.adapter, name="Custom probe", detect=detect, login_check=detect, run=run)
        self.assertEqual(self.call("POST", base, dict(id="custom", adapter=config))[0], 201)
        missing = dict(config, name="Missing custom", run=["bao-missing-custom-for-test"])
        self.assertEqual(self.call("POST", base, dict(id="custom_missing", adapter=missing))[0], 201)
        status, listing = self.call("POST", base + "/scan", {})
        self.assertEqual(status, 200)
        agents = {item["id"]: item for item in listing["agents"]}
        self.assertEqual((agents["custom"]["state"], agents["custom"]["error_code"]), ("unverified", None))
        self.assertEqual((agents["custom"]["approved"], agents["custom"]["enabled"]), (False, False))
        self.assertEqual((agents["custom_missing"]["state"], agents["custom_missing"]["error_code"]),
                         ("missing", "CLI_NOT_FOUND"))
        self.assertFalse(marker.exists())
        self.assertEqual((agents["echo"]["state"], agents["echo"]["error_code"]), ("ready", None))

    def test_blank_or_failed_trial_cannot_enable_a_custom_tool(self):
        base = "/api/agents"
        for key, run in (("blank", ["@python", "-c", "print('   ')"]),
                         ("failing", ["@python", "-c", "import sys; sys.exit(2)"])):
            with self.subTest(key):
                config = dict(self.adapter, name=f"Custom {key}", run=run)
                status, imported = self.call("POST", base, dict(id=key, adapter=config))
                self.assertEqual(status, 201)
                command = imported["command"]
                status, result = self.call("POST", f"{base}/{key}/try", dict(command=command))
                self.assertEqual(status, 200)
                self.assertNotEqual(result["status"], "ok")
                self.assertEqual(self.call("POST", f"{base}/{key}/enable",
                                           dict(enabled=True, command=command))[0], 409)

    def test_successful_trial_enables_custom_tool_and_survives_scan(self):
        base = "/api/agents"
        status, imported = self.call("POST", base, dict(id="custom", adapter=self.adapter))
        self.assertEqual(status, 201)
        command = imported["command"]
        agents = {item["id"]: item for item in self.call("POST", base + "/scan", {})[1]["agents"]}
        self.assertEqual(agents["custom"]["state"], "unverified")
        status, result = self.call("POST", base + "/custom/try", dict(command=command))
        self.assertEqual(status, 200)
        self.assertEqual((result["status"], result["answer"]), ("ok", "你好，离线演示已就绪。"))
        agents = {item["id"]: item for item in self.call("POST", base + "/scan", {})[1]["agents"]}
        self.assertEqual((agents["custom"]["state"], agents["custom"]["error_code"]), ("ready", None))
        self.assertFalse(agents["custom"]["enabled"])
        status, enabled = self.call("POST", base + "/custom/enable", dict(enabled=True, command=command))
        self.assertEqual(status, 200)
        self.assertTrue(enabled["enabled"])
        agents = {item["id"]: item for item in self.call("POST", base + "/scan", {})[1]["agents"]}
        self.assertEqual((agents["custom"]["state"], agents["custom"]["error_code"],
                          agents["custom"]["enabled"]), ("ready", None, True))

    def test_resolved_path_change_invalidates_old_approval_and_allows_retry(self):
        base = "/api/agents"
        item = base + "/custom"
        end, first_text, second_text = ((".cmd", "@<nul set /p =first reply\n@exit /b 0\n",
                                         "@<nul set /p =second reply\n@exit /b 0\n")
                                        if os.name == "nt" else
                                        ("", "#!/bin/sh\nprintf 'first reply'\n", "#!/bin/sh\nprintf 'second reply'\n"))
        script = self.db.parent / f"first{end}"
        replacement = self.db.parent / f"second{end}"
        script.write_text(first_text, encoding="utf-8")
        replacement.write_text(second_text, encoding="utf-8")
        for executable in (script, replacement):
            executable.chmod(0o700)
        config = dict(self.adapter, name="Custom script", run=["missing-bao-test-command"],
                      locations=[str(script)])
        status, imported = self.call("POST", base, dict(id="custom", adapter=config))
        self.assertEqual(status, 201)
        old_command = imported["command"]
        new_command = [str(replacement)]
        self.assertEqual(self.call("POST", item + "/try", dict(command=old_command))[1]["answer"], "first reply")
        self.assertTrue(self.call("POST", item + "/enable", dict(enabled=True, command=old_command))[1]["enabled"])

        self.app.adapters["custom"]["locations"] = [str(replacement)]
        custom = {i["id"]: i for i in self.call("POST", base + "/scan", {})[1]["agents"]}["custom"]
        self.assertEqual((custom["state"], custom["approved"], custom["enabled"]), ("unverified", False, False))
        self.assertEqual(custom["command"], new_command)
        self.assertEqual(self.call("POST", item + "/enable", dict(enabled=True, command=old_command))[0], 409)
        self.assertEqual(self.call("POST", item + "/enable", dict(enabled=True, command=new_command))[0], 409)

        self.app.adapters["custom"]["locations"] = [str(script)]
        custom = {i["id"]: i for i in self.call("POST", base + "/scan", {})[1]["agents"]}["custom"]
        self.assertEqual((custom["state"], custom["approved"], custom["enabled"]), ("unverified", False, False))

        self.app.adapters["custom"]["locations"] = [str(replacement)]
        self.call("POST", base + "/scan", {})
        self.assertEqual(self.call("POST", item + "/try", dict(command=new_command))[1]["answer"], "second reply")
        self.assertTrue(self.call("POST", item + "/enable", dict(enabled=True, command=new_command))[1]["enabled"])
        custom = {i["id"]: i for i in self.call("POST", base + "/scan", {})[1]["agents"]}["custom"]
        self.assertEqual((custom["state"], custom["error_code"], custom["approved"], custom["enabled"]),
                         ("ready", None, True, True))

    def test_trial_auth_failure_pauses_dispatch_and_keeps_enabled_choice(self):
        base = "/api/agents"
        adapter = dict(self.adapter, name="Auth Tool",
                       detect=["@python", "-c", "pass"], login_check=["@python", "-c", "pass"],
                       run=["@python", "-c",
                            "import sys; sys.stderr.write('Not logged in · Please run /login\\n'); sys.exit(1)"])
        self.app.adapters["auth_tool"] = adapter
        self.app.builtins = self.app.builtins | {"auth_tool"}
        self.assertEqual(self.call("POST", base + "/scan", {})[0], 200)
        command = adapter["run"]
        status, enabled = self.call("POST", base + "/auth_tool/enable", dict(enabled=True, command=command))
        self.assertEqual((status, enabled["enabled"]), (200, True))
        self.assertIn("auth_tool", connect.enabled(self.app))

        status, result = self.call("POST", base + "/auth_tool/try", dict(command=command))
        self.assertEqual(status, 200)
        self.assertNotEqual(result["status"], "ok")
        agents = {item["id"]: item for item in self.call("GET", base)[1]["agents"]}
        item = agents["auth_tool"]
        self.assertEqual((item["state"], item["error_code"], item["enabled"], item["approved"]),
                         ("login", "AUTH_REQUIRED", True, True))
        self.assertNotIn("auth_tool", connect.enabled(self.app))

    def test_successful_probes_do_not_clear_a_known_run_failure(self):
        base = "/api/agents"
        adapter = dict(self.adapter, name="Probe Auth",
                       detect=["@python", "-c", "pass"], login_check=["@python", "-c", "pass"],
                       run=["@python", "-c",
                            "import sys; sys.stderr.write('Not logged in · Please run /login\\n'); sys.exit(1)"])
        self.app.adapters["probe_auth"] = adapter
        self.app.builtins = self.app.builtins | {"probe_auth"}
        self.call("POST", base + "/scan", {})
        command = adapter["run"]
        self.assertTrue(self.call("POST", base + "/probe_auth/enable",
                                  dict(enabled=True, command=command))[1]["enabled"])
        self.call("POST", base + "/probe_auth/try", dict(command=command))
        for _ in range(2):
            self.assertEqual(self.call("POST", base + "/scan", {})[0], 200)
            item = {i["id"]: i for i in self.call("GET", base)[1]["agents"]}["probe_auth"]
            self.assertEqual((item["state"], item["error_code"], item["enabled"], item["approved"]),
                             ("login", "AUTH_REQUIRED", True, True))
        self.assertNotIn("probe_auth", connect.enabled(self.app))

    def test_scan_reports_explicit_auth_failure_from_login_check(self):
        base = "/api/agents"
        adapter = dict(self.adapter, name="Structured Auth",
                       detect=["@python", "-c", "pass"],
                       login_check=["@python", "-c",
                                    "import json, sys; print(json.dumps({'loggedIn': False, 'authMethod': 'none'})); sys.exit(1)"],
                       run=["@python", "-c", "print('hi')"])
        self.app.adapters["structured_auth"] = adapter
        self.app.builtins = self.app.builtins | {"structured_auth"}
        code, listing = self.call("POST", base + "/scan", {})
        self.assertEqual(code, 200)
        item = {i["id"]: i for i in listing["agents"]}["structured_auth"]
        self.assertEqual((item["state"], item["error_code"]), ("login", "AUTH_REQUIRED"))
        self.assertNotIn("structured_auth", connect.enabled(self.app))

    def test_known_auth_failure_persists_across_restart_and_recovers_only_by_trial(self):
        base = "/api/agents"
        mode = self.db.parent / "mode.txt"
        mode.write_text("ok", encoding="utf-8")
        script = self.db.parent / "auth_tool.py"
        script.write_text(
            "import pathlib, sys\n"
            f"mode = pathlib.Path({str(mode)!r}).read_text().strip()\n"
            "if mode == 'fail':\n"
            "    sys.stderr.write('Not logged in · Please run /login\\n')\n"
            "    sys.exit(1)\n"
            "print('still here')\n",
            encoding="utf-8",
        )
        config = dict(self.adapter, name="Auth Script", run=["@python", str(script)])
        status, imported = self.call("POST", base, dict(id="auth_tool", adapter=config))
        self.assertEqual(status, 201)
        command = imported["command"]
        self.call("POST", base + "/scan", {})
        status, result = self.call("POST", base + "/auth_tool/try", dict(command=command))
        self.assertEqual((status, result["status"], result["answer"].strip()), (200, "ok", "still here"))
        self.assertTrue(self.call("POST", base + "/auth_tool/enable",
                                  dict(enabled=True, command=command))[1]["enabled"])

        def route(app, method, path, body=None):
            for verb, pattern, handler in connect.ROUTES:
                match = re.fullmatch(pattern, path)
                if method == verb and match:
                    return handler(app, match, body)
            self.fail(path)

        def auth_item(app):
            return {i["id"]: i for i in route(app, "GET", base)[1]["agents"]}["auth_tool"]

        mode.write_text("fail", encoding="utf-8")
        self.call("POST", base + "/auth_tool/try", dict(command=command))
        for app in (self.app,):
            item = auth_item(app)
            self.assertEqual((item["state"], item["error_code"], item["enabled"], item["approved"]),
                             ("login", "AUTH_REQUIRED", True, True))
        self.call("POST", base + "/scan", {})
        item = auth_item(self.app)
        self.assertEqual((item["state"], item["error_code"], item["enabled"]),
                         ("login", "AUTH_REQUIRED", True))

        restarted = Application(ROOT, self.db)
        self.addCleanup(restarted.close)
        item = auth_item(restarted)
        self.assertEqual((item["state"], item["error_code"], item["enabled"], item["approved"]),
                         ("login", "AUTH_REQUIRED", True, True))
        route(restarted, "POST", base + "/scan", {})
        item = auth_item(restarted)
        self.assertEqual((item["state"], item["error_code"], item["enabled"]),
                         ("login", "AUTH_REQUIRED", True))
        self.assertEqual(route(restarted, "POST", base + "/auth_tool/try", dict(command=["wrong"]))[0], 409)
        item = auth_item(restarted)
        self.assertEqual((item["state"], item["error_code"]), ("login", "AUTH_REQUIRED"))

        mode.write_text("ok", encoding="utf-8")
        status, result = route(restarted, "POST", base + "/auth_tool/try", dict(command=command))
        self.assertEqual((status, result["status"]), (200, "ok"))
        item = auth_item(restarted)
        self.assertEqual((item["state"], item["error_code"], item["enabled"], item["approved"]),
                         ("ready", None, True, True))
        route(restarted, "POST", base + "/scan", {})
        item = auth_item(restarted)
        self.assertEqual((item["state"], item["error_code"], item["enabled"]), ("ready", None, True))

        mode.write_text("fail", encoding="utf-8")
        route(restarted, "POST", base + "/auth_tool/try", dict(command=command))
        status, off = route(restarted, "POST", base + "/auth_tool/enable",
                            dict(enabled=False, command=command))
        self.assertEqual((status, off["enabled"], off["approved"]), (200, False, False))
        mode.write_text("ok", encoding="utf-8")
        status, result = route(restarted, "POST", base + "/auth_tool/try", dict(command=command))
        self.assertEqual((status, result["status"]), (200, "ok"))
        item = auth_item(restarted)
        self.assertEqual((item["state"], item["error_code"], item["enabled"], item["approved"]),
                         ("ready", None, False, False))

    def test_regular_call_records_auth_failure_but_plain_answer_words_do_not(self):
        base = "/api/agents"
        mode = self.db.parent / "regular-mode.txt"
        mode.write_text("ok", encoding="utf-8")
        script = self.db.parent / "regular_tool.py"
        script.write_text(
            "import pathlib, sys\n"
            f"mode = pathlib.Path({str(mode)!r}).read_text().strip()\n"
            "if mode == 'fail':\n"
            "    sys.stderr.write('Not logged in · Please run /login\\n')\n"
            "    sys.exit(1)\n"
            "if mode == 'words':\n"
            "    print('未登录也能看这段普通回答')\n"
            "    sys.exit(0)\n"
            "print('hello')\n",
            encoding="utf-8",
        )
        config = dict(self.adapter, name="Regular Auth", run=["@python", str(script)])
        status, imported = self.call("POST", base, dict(id="regular_auth", adapter=config))
        self.assertEqual(status, 201)
        command = imported["command"]
        self.call("POST", base + "/scan", {})
        self.call("POST", base + "/regular_auth/try", dict(command=command))
        self.assertTrue(self.call("POST", base + "/regular_auth/enable",
                                  dict(enabled=True, command=command))[1]["enabled"])

        mode.write_text("fail", encoding="utf-8")
        result = self.app.ask("regular_auth", "hello")
        self.assertEqual(result["status"], "error")
        item = {i["id"]: i for i in self.call("GET", base)[1]["agents"]}["regular_auth"]
        self.assertEqual((item["state"], item["error_code"], item["enabled"]),
                         ("login", "AUTH_REQUIRED", True))

        mode.write_text("words", encoding="utf-8")
        status, result = self.call("POST", base + "/regular_auth/try", dict(command=command))
        self.assertEqual((status, result["status"]), (200, "ok"))
        result = self.app.ask("regular_auth", "hello")
        self.assertEqual((result["status"], result["answer"].strip()), ("ok", "未登录也能看这段普通回答"))
        item = {i["id"]: i for i in self.call("GET", base)[1]["agents"]}["regular_auth"]
        self.assertEqual((item["state"], item["error_code"], item["enabled"]),
                         ("ready", None, True))

    def test_upgrade_with_known_auth_failure_stays_blocked_after_probe_success(self):
        folder = tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR"))
        self.addCleanup(folder.cleanup)
        db_path = Path(folder.name) / "auth.sqlite3"
        codex = self.app.adapters["codex"]
        connection = sqlite3.connect(db_path)
        connection.execute("""CREATE TABLE agent_state (
            agent_id TEXT PRIMARY KEY,
            enabled INTEGER NOT NULL DEFAULT 0,
            approved_command TEXT,
            state TEXT NOT NULL DEFAULT 'unchecked',
            checked_at TEXT,
            tried_ok INTEGER NOT NULL DEFAULT 0,
            tried_command TEXT,
            error_code TEXT
        )""")
        connection.execute(
            """INSERT INTO agent_state
               (agent_id, enabled, approved_command, state, checked_at, tried_ok, tried_command, error_code)
               VALUES (?, 1, ?, 'login', ?, 1, ?, 'AUTH_REQUIRED')""",
            ("codex", connect.command_approval(codex["run"], codex.get("run_edit")),
             "2026-06-01T00:00:00+00:00", json.dumps(codex["run"])),
        )
        connection.commit()
        connection.close()

        def route(app, method, path, body=None):
            for verb, pattern, handler in connect.ROUTES:
                match = re.fullmatch(pattern, path)
                if method == verb and match:
                    return handler(app, match, body)
            self.fail(path)

        upgraded = Application(ROOT, db_path)
        self.addCleanup(upgraded.close)
        with patch.object(connect, "run_agent", return_value=dict(status="ok", stdout="", stderr="")):
            code, listing = route(upgraded, "POST", "/api/agents/scan", {})
        self.assertEqual(code, 200)
        item = {i["id"]: i for i in listing["agents"]}["codex"]
        self.assertEqual((item["state"], item["error_code"], item["enabled"]),
                         ("login", "AUTH_REQUIRED", True))
        self.assertNotIn("codex", connect.enabled(upgraded))

    def test_request_timeout_keeps_health_and_allows_manual_retry(self):
        base = "/api/agents"
        item = base + "/timeout_tool"
        script = self.db.parent / "timeout_tool.py"
        script.write_text("print('hello again')\n", encoding="utf-8")
        config = dict(self.adapter, name="Timeout Tool", run=["@python", str(script)])
        status, imported = self.call("POST", base, dict(id="timeout_tool", adapter=config))
        self.assertEqual(status, 201)
        command = imported["command"]
        self.call("POST", base + "/scan", {})
        self.assertEqual(self.call("POST", item + "/try", dict(command=command))[0], 200)
        self.assertTrue(self.call("POST", item + "/enable", dict(enabled=True, command=command))[1]["enabled"])
        with patch.object(connect, "run_agent", return_value=dict(
                status="timeout", answer=None, stdout="", stderr="", returncode=None, error=None, launch_error=None)):
            status, result = self.call("POST", item + "/try", dict(command=command))
        self.assertEqual(status, 200)
        self.assertEqual((result["status"], result["error_code"]), ("timeout", "REQUEST_TIMEOUT"))
        item_state = {i["id"]: i for i in self.call("GET", base)[1]["agents"]}["timeout_tool"]
        self.assertEqual((item_state["state"], item_state["error_code"], item_state["enabled"],
                          item_state["approved"]), ("ready", None, True, True))
        status, result = self.call("POST", item + "/try", dict(command=command))
        self.assertEqual((status, result["status"], result["answer"].strip(), result["error_code"]),
                         (200, "ok", "hello again", None))

    def test_trial_failures_are_classified_without_creating_success_records(self):
        base = "/api/agents"
        mode = self.db.parent / "failure_mode.txt"
        mode.write_text("ok", encoding="utf-8")
        script = self.db.parent / "failure_tool.py"
        script.write_text(
            "import pathlib, sys\n"
            f"mode = pathlib.Path({str(mode)!r}).read_text().strip()\n"
            "if mode == 'network':\n"
            "    sys.stderr.write('fetch failed: ECONNRESET'); sys.exit(1)\n"
            "if mode == 'unknown':\n"
            "    sys.stderr.write('boom'); sys.exit(7)\n"
            "if mode == 'empty':\n"
            "    sys.stdout.write('   \\n'); sys.exit(0)\n"
            "print('hello')\n",
            encoding="utf-8",
        )
        config = dict(self.adapter, name="Failure Tool", run=["@python", str(script)])
        status, imported = self.call("POST", base, dict(id="failure_tool", adapter=config))
        self.assertEqual(status, 201)
        command = imported["command"]
        self.call("POST", base + "/scan", {})
        for name, expected in (("network", "NETWORK_ERROR"), ("unknown", "UNKNOWN_ERROR"),
                               ("empty", "EMPTY_RESPONSE")):
            with self.subTest(name):
                mode.write_text(name, encoding="utf-8")
                status, result = self.call("POST", base + "/failure_tool/try", dict(command=command))
                self.assertEqual(status, 200)
                self.assertEqual((result["status"], result["error_code"]), ("error", expected))
                self.assertEqual(self.call("POST", base + "/failure_tool/enable",
                                           dict(enabled=True, command=command))[0], 409)
                item = {i["id"]: i for i in self.call("GET", base)[1]["agents"]}["failure_tool"]
                self.assertEqual((item["state"], item["error_code"], item["enabled"]),
                                 ("unverified", None, False))
        with patch.object(connect, "run_agent", return_value=dict(
                status="cancelled", answer=None, stdout="", stderr="", returncode=None, error=None)):
            status, result = self.call("POST", base + "/failure_tool/try", dict(command=command))
        self.assertEqual((status, result["status"], result["error_code"]), (200, "cancelled", "CANCELLED"))
        self.assertEqual(self.call("POST", base + "/failure_tool/enable",
                                   dict(enabled=True, command=command))[0], 409)

        bad_format = dict(self.adapter, name="Format Tool", run=["@python", "-c", "print('not json')"],
                          output={"mode": "json", "field": "value"})
        status, formatted = self.call("POST", base, dict(id="format_tool", adapter=bad_format))
        self.assertEqual(status, 201)
        self.call("POST", base + "/scan", {})
        status, result = self.call("POST", base + "/format_tool/try", dict(command=formatted["command"]))
        self.assertEqual((status, result["status"], result["error_code"]), (200, "error", "INVALID_OUTPUT"))
        self.assertEqual(self.call("POST", base + "/format_tool/enable",
                                   dict(enabled=True, command=formatted["command"]))[0], 409)
        item = {i["id"]: i for i in self.call("GET", base)[1]["agents"]}["format_tool"]
        self.assertEqual((item["state"], item["error_code"], item["enabled"]), ("unverified", None, False))

    def test_rate_limit_is_not_quota_and_keeps_healthy_tool_available(self):
        base = "/api/agents"
        mode = self.db.parent / "rate_mode.txt"
        script = self.db.parent / "rate_tool.py"
        script.write_text(
            "import pathlib, sys\n"
            f"mode = pathlib.Path({str(mode)!r}).read_text().strip()\n"
            "if mode == 'only429':\n"
            "    sys.stderr.write('429'); sys.exit(1)\n"
            "if mode == 'rate':\n"
            "    sys.stderr.write('rate limit exceeded; retry after 30'); sys.exit(1)\n"
            "if mode == 'resource':\n"
            "    sys.exit('HTTP 429 RESOURCE_EXHAUSTED: Rate limit exceeded. Retry in 30 seconds')\n"
            "print('hello')\n",
            encoding="utf-8",
        )
        mode.write_text("ok", encoding="utf-8")
        config = dict(self.adapter, name="Rate Tool", run=["@python", str(script)])
        status, imported = self.call("POST", base, dict(id="rate_tool", adapter=config))
        self.assertEqual(status, 201)
        command = imported["command"]
        self.call("POST", base + "/scan", {})
        self.assertEqual(self.call("POST", base + "/rate_tool/try", dict(command=command))[1]["status"], "ok")
        self.assertTrue(self.call("POST", base + "/rate_tool/enable",
                                  dict(enabled=True, command=command))[1]["enabled"])
        for name, retry_after in (("only429", None), ("rate", 30), ("resource", 30)):
            with self.subTest(name):
                mode.write_text(name, encoding="utf-8")
                status, result = self.call("POST", base + "/rate_tool/try", dict(command=command))
                self.assertEqual(status, 200)
                self.assertEqual((result["status"], result["error_code"]), ("error", "RATE_LIMITED"))
                self.assertEqual(result.get("retry_after"), retry_after)
                self.assertFalse(connect.exhausted(result))
                item = {i["id"]: i for i in self.call("GET", base)[1]["agents"]}["rate_tool"]
                self.assertEqual((item["state"], item["error_code"], item["enabled"]),
                                 ("ready", None, True))

    def test_quota_exhaustion_blocks_pauses_and_recovers_on_success(self):
        base = "/api/agents"
        mode = self.db.parent / "quota_mode.txt"
        script = self.db.parent / "quota_tool.py"
        script.write_text(
            "import pathlib, sys\n"
            f"mode = pathlib.Path({str(mode)!r}).read_text().strip()\n"
            "if mode == 'quota':\n"
            "    sys.stderr.write('quota exceeded'); sys.exit(1)\n"
            "if mode == 'auth':\n"
            "    sys.stderr.write('Not logged in · Please run /login'); sys.exit(1)\n"
            "print('hello')\n",
            encoding="utf-8",
        )
        mode.write_text("ok", encoding="utf-8")
        config = dict(self.adapter, name="Quota Run Tool", run=["@python", str(script)])
        status, imported = self.call("POST", base, dict(id="quota_run", adapter=config))
        self.assertEqual(status, 201)
        command = imported["command"]
        self.call("POST", base + "/scan", {})
        self.call("POST", base + "/quota_run/try", dict(command=command))
        self.assertTrue(self.call("POST", base + "/quota_run/enable",
                                  dict(enabled=True, command=command))[1]["enabled"])
        mode.write_text("quota", encoding="utf-8")
        status, result = self.call("POST", base + "/quota_run/try", dict(command=command))
        self.assertEqual((status, result["status"], result["error_code"]), (200, "error", "QUOTA_EXHAUSTED"))
        self.assertTrue(connect.exhausted(result))
        self.assertNotIn("quota_run", connect.enabled(self.app))
        self.call("POST", base + "/scan", {})
        item = {i["id"]: i for i in self.call("GET", base)[1]["agents"]}["quota_run"]
        self.assertEqual((item["state"], item["error_code"], item["enabled"], item["approved"]),
                         ("error", "QUOTA_EXHAUSTED", True, True))
        self.assertNotIn("quota_run", connect.enabled(self.app))
        mode.write_text("ok", encoding="utf-8")
        status, result = self.call("POST", base + "/quota_run/try", dict(command=command))
        self.assertEqual((status, result["status"], result["error_code"]), (200, "ok", None))
        item = {i["id"]: i for i in self.call("GET", base)[1]["agents"]}["quota_run"]
        self.assertEqual((item["state"], item["error_code"], item["enabled"], item["approved"]),
                         ("ready", None, True, True))
        self.assertIn("quota_run", connect.enabled(self.app))
        mode.write_text("auth", encoding="utf-8")
        self.call("POST", base + "/quota_run/try", dict(command=command))
        item = {i["id"]: i for i in self.call("GET", base)[1]["agents"]}["quota_run"]
        self.assertEqual((item["state"], item["error_code"]), ("login", "AUTH_REQUIRED"))
        mode.write_text("quota", encoding="utf-8")
        status, result = self.call("POST", base + "/quota_run/try", dict(command=command))
        self.assertEqual((status, result["error_code"]), (200, "QUOTA_EXHAUSTED"))
        item = {i["id"]: i for i in self.call("GET", base)[1]["agents"]}["quota_run"]
        self.assertEqual((item["state"], item["error_code"], item["enabled"]), ("login", "AUTH_REQUIRED", True))

    def test_quota_block_clears_only_after_a_reliable_quota_probe_recovery(self):
        quota_mode = self.db.parent / "quota_probe_mode.txt"
        quota_mode.write_text("zero", encoding="utf-8")
        quota_script = self.db.parent / "quota_probe.py"
        quota_script.write_text(
            "import json, pathlib\n"
            f"mode = pathlib.Path({str(quota_mode)!r}).read_text().strip()\n"
            "print(json.dumps({'remaining': 0 if mode == 'zero' else 50, 'resets_at': None}))\n",
            encoding="utf-8",
        )
        run_mode = self.db.parent / "quota_run_mode2.txt"
        run_mode.write_text("quota", encoding="utf-8")
        run_script = self.db.parent / "quota_run2.py"
        run_script.write_text(
            "import pathlib, sys\n"
            f"mode = pathlib.Path({str(run_mode)!r}).read_text().strip()\n"
            "if mode == 'quota':\n"
            "    sys.stderr.write('quota exceeded'); sys.exit(1)\n"
            "print('hello')\n",
            encoding="utf-8",
        )
        adapter = dict(self.adapter, name="Quota Probe Tool",
                       detect=["@python", "-c", "pass"], login_check=["@python", "-c", "pass"],
                       run=["@python", str(run_script)], quota=["@python", str(quota_script)],
                       quota_output={"remaining": "remaining", "resets_at": "resets_at"})
        self.app.adapters["quota_probe"] = adapter
        self.app.builtins = self.app.builtins | {"quota_probe"}
        self.assertEqual(self.call("POST", "/api/agents/scan", {})[0], 200)
        command = adapter["run"]
        self.assertTrue(self.call("POST", "/api/agents/quota_probe/enable",
                                  dict(enabled=True, command=command))[1]["enabled"])
        status, result = self.call("POST", "/api/agents/quota_probe/try", dict(command=command))
        self.assertEqual((status, result["error_code"]), (200, "QUOTA_EXHAUSTED"))
        item = {i["id"]: i for i in self.call("GET", "/api/agents")[1]["agents"]}["quota_probe"]
        self.assertEqual((item["state"], item["error_code"], item["enabled"]),
                         ("error", "QUOTA_EXHAUSTED", True))
        self.call("POST", "/api/agents/scan", {})
        item = {i["id"]: i for i in self.call("GET", "/api/agents")[1]["agents"]}["quota_probe"]
        self.assertEqual((item["state"], item["error_code"]), ("error", "QUOTA_EXHAUSTED"))
        quota_mode.write_text("full", encoding="utf-8")
        self.call("POST", "/api/agents/scan", {})
        item = {i["id"]: i for i in self.call("GET", "/api/agents")[1]["agents"]}["quota_probe"]
        self.assertEqual((item["state"], item["error_code"], item["enabled"]), ("ready", None, True))
        self.assertIn("quota_probe", connect.enabled(self.app))

    def test_sensitive_marker_in_raw_output_does_not_enter_agent_listing_or_code(self):
        base = "/api/agents"
        marker = "bao-fake-secret-marker-9f3a"
        script = self.db.parent / "marker_tool.py"
        script.write_text(f"import sys\nsys.stderr.write('{marker}')\nsys.exit(1)\n", encoding="utf-8")
        config = dict(self.adapter, name="Marker Tool", run=["@python", str(script)])
        status, imported = self.call("POST", base, dict(id="marker_tool", adapter=config))
        self.assertEqual(status, 201)
        self.call("POST", base + "/scan", {})
        status, result = self.call("POST", base + "/marker_tool/try", dict(command=imported["command"]))
        self.assertEqual((status, result["status"], result["error_code"]), (200, "error", "UNKNOWN_ERROR"))
        self.assertNotIn(marker, result["error_code"])
        listing = self.call("GET", base)[1]
        self.assertNotIn(marker, json.dumps(listing, ensure_ascii=False))

    def test_old_scan_failure_cannot_overwrite_a_newer_successful_trial(self):
        base = "/api/agents"
        key = "race_tool"
        adapter = dict(self.adapter, name="Race Tool", detect=["@python", "-c", "pass"],
                       login_check=["@python", "-c", "pass"], run=["@python", "-c", "print('hello')"])
        self.app.adapters[key] = adapter
        self.app.builtins = self.app.builtins | {key}
        self.call("POST", base + "/scan", {})
        command = adapter["run"]
        self.assertTrue(self.call("POST", base + f"/{key}/enable",
                                  dict(enabled=True, command=command))[1]["enabled"])
        started, release = threading.Event(), threading.Event()

        def fake_run(adapter, operation, **options):
            if adapter["name"] == "Race Tool":
                if operation == "run":
                    return dict(status="ok", answer="fresh", stdout="fresh", stderr="", returncode=0, error=None)
                if operation == "detect" and not started.is_set():
                    started.set()
                    self.assertTrue(release.wait(5))
                    return dict(status="timeout", answer=None, stdout="", stderr="", returncode=None, error=None)
            return dict(status="ok", answer=None, stdout="", stderr="", returncode=0, error=None)

        errors = []
        with patch.object(connect, "run_agent", side_effect=fake_run):
            def old_scan():
                try:
                    self.call("POST", base + "/scan", {})
                except BaseException as exc:
                    errors.append(exc)

            thread = threading.Thread(target=old_scan)
            thread.start()
            try:
                self.assertTrue(started.wait(5), "old scan did not start")
                status, result = self.call("POST", base + f"/{key}/try", dict(command=command))
                self.assertEqual((status, result["status"], result["answer"]), (200, "ok", "fresh"))
            finally:
                release.set()
                thread.join(5)
            self.assertFalse(thread.is_alive())
        self.assertEqual(errors, [])
        item = {i["id"]: i for i in self.call("GET", base)[1]["agents"]}[key]
        self.assertEqual((item["state"], item["error_code"], item["enabled"], item["approved"]),
                         ("ready", None, True, True))

    def test_old_scan_success_cannot_clear_a_newer_auth_failure(self):
        base = "/api/agents"
        key = "race_auth"
        adapter = dict(self.adapter, name="Race Auth", detect=["@python", "-c", "pass"],
                       login_check=["@python", "-c", "pass"], run=["@python", "-c", "print('hello')"])
        self.app.adapters[key] = adapter
        self.app.builtins = self.app.builtins | {key}
        self.call("POST", base + "/scan", {})
        command = adapter["run"]
        self.assertTrue(self.call("POST", base + f"/{key}/enable",
                                  dict(enabled=True, command=command))[1]["enabled"])
        started, release = threading.Event(), threading.Event()

        def fake_run(adapter, operation, **options):
            if adapter["name"] == "Race Auth":
                if operation == "detect" and not started.is_set():
                    started.set()
                    self.assertTrue(release.wait(5))
                    return dict(status="ok", answer=None, stdout="", stderr="", returncode=0, error=None)
                if operation == "login_check":
                    return dict(status="ok", answer=None, stdout="", stderr="", returncode=0, error=None)
                if operation == "run":
                    return dict(status="error", answer=None, stdout="", stderr="Not logged in · Please run /login",
                                returncode=1, error=None)
            return dict(status="ok", answer=None, stdout="", stderr="", returncode=0, error=None)

        errors = []
        with patch.object(connect, "run_agent", side_effect=fake_run):
            def old_scan():
                try:
                    self.call("POST", base + "/scan", {})
                except BaseException as exc:
                    errors.append(exc)

            thread = threading.Thread(target=old_scan)
            thread.start()
            try:
                self.assertTrue(started.wait(5), "old scan did not start")
                status, result = self.call("POST", base + f"/{key}/try", dict(command=command))
                self.assertEqual((status, result["status"], result["error_code"]), (200, "error", "AUTH_REQUIRED"))
            finally:
                release.set()
                thread.join(5)
            self.assertFalse(thread.is_alive())
        self.assertEqual(errors, [])
        item = {i["id"]: i for i in self.call("GET", base)[1]["agents"]}[key]
        self.assertEqual((item["state"], item["error_code"], item["enabled"], item["approved"]),
                         ("login", "AUTH_REQUIRED", True, True))

    def test_routine_scan_does_not_discard_an_inflight_trial(self):
        base = "/api/agents"
        status, imported = self.call("POST", base, dict(id="custom", adapter=self.adapter))
        self.assertEqual(status, 201)
        command = imported["command"]
        started, release = threading.Event(), threading.Event()

        def run(adapter, operation, **options):
            if operation == "run":
                started.set()
                self.assertTrue(release.wait(5))
            return dict(status="ok", answer="hello", stdout="hello", stderr="", error=None)

        with patch.object(connect, "run_agent", side_effect=run), ThreadPoolExecutor(1) as pool:
            trial = pool.submit(self.call, "POST", base + "/custom/try", dict(command=command))
            try:
                self.assertTrue(started.wait(5))
                self.assertEqual(self.call("POST", base + "/scan", {})[0], 200)
            finally:
                release.set()
            self.assertEqual(trial.result(timeout=5)[1]["status"], "ok")
        item = next(a for a in self.call("GET", base)[1]["agents"] if a["id"] == "custom")
        self.assertEqual(item["state"], "ready")
        self.assertEqual(self.call("POST", base + "/custom/enable", dict(enabled=True, command=command))[0], 200)

    def test_stale_trial_result_cannot_verify_a_changed_command(self):
        base = "/api/agents"
        script = self.db.parent / "changing.py"
        script.write_text("print('old reply')\n", encoding="utf-8")
        config = dict(self.adapter, name="Changing Tool", run=["@python", str(script)])
        status, imported = self.call("POST", base, dict(id="changing", adapter=config))
        self.assertEqual(status, 201)
        old_command = imported["command"]
        self.call("POST", base + "/scan", {})
        started, release = threading.Event(), threading.Event()

        def fake_run(adapter, operation, **options):
            if not started.is_set():
                started.set()
                self.assertTrue(release.wait(5))
            return dict(status="ok", answer="old reply", stdout="old reply", stderr="", returncode=0, error=None)

        errors = []
        with patch.object(connect, "run_agent", side_effect=fake_run):
            def old_try():
                try:
                    self.call("POST", base + "/changing/try", dict(command=old_command))
                except BaseException as exc:
                    errors.append(exc)

            thread = threading.Thread(target=old_try)
            thread.start()
            try:
                self.assertTrue(started.wait(5), "old trial did not start")
                self.app.adapters["changing"]["run"] = ["@python", "-c", "print('new reply')"]
                new_command = connect.connection_commands(
                    self.app, "changing", self.app.adapters["changing"])[0]
            finally:
                release.set()
                thread.join(5)
            self.assertFalse(thread.is_alive())
        self.assertEqual(errors, [])
        item = {i["id"]: i for i in self.call("GET", base)[1]["agents"]}["changing"]
        self.assertEqual((item["state"], item["error_code"], item["enabled"]), ("unverified", None, False))
        self.assertEqual(self.call("POST", base + "/changing/enable",
                                   dict(enabled=True, command=new_command))[0], 409)

    def test_stale_results_cannot_verify_a_recreated_same_id_tool(self):
        base = "/api/agents"
        old_script = self.db.parent / "reborn_old.py"
        new_script = self.db.parent / "reborn_new.py"
        old_script.write_text("print('old reply')\n", encoding="utf-8")
        new_script.write_text("print('new reply')\n", encoding="utf-8")

        old_config = dict(self.adapter, name="Old Reborn", run=["@python", str(old_script)])
        new_config = dict(self.adapter, name="New Reborn", run=["@python", str(new_script)])
        status, imported = self.call("POST", base, dict(id="reborn", adapter=old_config))
        self.assertEqual(status, 201)
        started, release = threading.Event(), threading.Event()
        real_resolve = connect.resolve_executable

        def blocking_resolve(adapter, operation):
            if adapter.get("name") == "Old Reborn":
                started.set()
                self.assertTrue(release.wait(5))
            return real_resolve(adapter, operation)

        errors = []
        with patch.object(connect, "resolve_executable", side_effect=blocking_resolve):
            thread = threading.Thread(target=lambda: self._scan_catching(errors))
            thread.start()
            try:
                self.assertTrue(started.wait(5), "old scan did not start")
                self.assertEqual(self.call("POST", base + "/reborn/delete", {})[0], 200)
                status, added = self.call("POST", base, dict(id="reborn", adapter=new_config))
                self.assertEqual(status, 201)
                new_command = added["command"]
            finally:
                release.set()
                thread.join(5)
            self.assertFalse(thread.is_alive())
        self.assertEqual(errors, [])
        item = {i["id"]: i for i in self.call("GET", base)[1]["agents"]}["reborn"]
        self.assertEqual((item["state"], item["error_code"], item["enabled"], item["approved"]),
                         ("unchecked", None, False, False))
        self.assertEqual(self.call("POST", base + "/reborn/enable",
                                   dict(enabled=True, command=new_command))[0], 409)
        self.call("POST", base + "/scan", {})
        item = {i["id"]: i for i in self.call("GET", base)[1]["agents"]}["reborn"]
        self.assertEqual(item["state"], "unverified")

        old_config = dict(self.adapter, name="Old Reborn Trial", run=["@python", str(old_script)])
        status, imported = self.call("POST", base, dict(id="reborn_try", adapter=old_config))
        self.assertEqual(status, 201)
        old_command = imported["command"]
        self.call("POST", base + "/scan", {})
        started, release = threading.Event(), threading.Event()
        errors.clear()

        def fake_run(adapter, operation, **options):
            if not started.is_set():
                started.set()
                self.assertTrue(release.wait(5))
            return dict(status="ok", answer="old reply", stdout="old reply", stderr="",
                        returncode=0, error=None, launch_error=None)

        with patch.object(connect, "run_agent", side_effect=fake_run):
            thread = threading.Thread(target=lambda: self._try_catching("reborn_try", old_command, errors))
            thread.start()
            try:
                self.assertTrue(started.wait(5), "old trial did not start")
                self.assertEqual(self.call("POST", base + "/reborn_try/delete", {})[0], 200)
                new_trial = dict(self.adapter, name="New Reborn Trial", run=["@python", str(new_script)])
                status, added = self.call("POST", base, dict(id="reborn_try", adapter=new_trial))
                self.assertEqual(status, 201)
                new_trial_command = added["command"]
            finally:
                release.set()
                thread.join(5)
            self.assertFalse(thread.is_alive())
        self.assertEqual(errors, [])
        item = {i["id"]: i for i in self.call("GET", base)[1]["agents"]}["reborn_try"]
        self.assertEqual((item["state"], item["error_code"], item["enabled"], item["approved"]),
                         ("unchecked", None, False, False))
        self.assertEqual(self.call("POST", base + "/reborn_try/enable",
                                   dict(enabled=True, command=new_trial_command))[0], 409)

    def test_old_scan_after_config_change_cannot_clear_newer_trial(self):
        base = "/api/agents"
        old_script = self.db.parent / "reconfig_old.py"
        new_script = self.db.parent / "reconfig_new.py"
        old_script.write_text("print('old reply')\n", encoding="utf-8")
        new_script.write_text("print('new reply')\n", encoding="utf-8")
        config = dict(self.adapter, name="Old Config", run=["@python", str(old_script)])
        status, imported = self.call("POST", base, dict(id="reconfig", adapter=config))
        self.assertEqual(status, 201)
        adapter = self.app.adapters["reconfig"]
        started, release = threading.Event(), threading.Event()
        real_resolve = connect.resolve_executable

        def blocking_resolve(target, operation):
            if target.get("name") == "Old Config":
                started.set()
                self.assertTrue(release.wait(5))
            return real_resolve(target, operation)

        errors = []
        with patch.object(connect, "resolve_executable", side_effect=blocking_resolve):
            thread = threading.Thread(target=lambda: self._scan_catching(errors))
            thread.start()
            try:
                self.assertTrue(started.wait(5), "old scan did not start")
                adapter["name"] = "New Config"
                adapter["run"] = ["@python", str(new_script)]
                new_command = connect.connection_commands(self.app, "reconfig", adapter)[0]
                status, result = self.call("POST", base + "/reconfig/try", dict(command=new_command))
                self.assertEqual((status, result["status"], result["answer"].strip()),
                                 (200, "ok", "new reply"))
            finally:
                release.set()
                thread.join(5)
            self.assertFalse(thread.is_alive())
        self.assertEqual(errors, [])
        item = {i["id"]: i for i in self.call("GET", base)[1]["agents"]}["reconfig"]
        self.assertEqual((item["state"], item["error_code"], item["enabled"]), ("ready", None, False))

    def test_switching_claude_settings_invalidates_old_approval_and_survives_restart(self):
        base = "/api/agents"
        self.claude_stub("isolated-ok")
        status, listing = self.call("GET", base)
        initial = {i["id"]: i for i in listing["agents"]}
        self.assertEqual(initial["claude-code"]["settings_mode"], "isolated")
        self.assertNotIn("settings_mode", initial["codex"])
        status, listing = self.call("POST", base + "/scan", {})
        self.assertEqual(status, 200)
        claude = {i["id"]: i for i in listing["agents"]}["claude-code"]
        self.assertEqual(claude["state"], "unverified")
        old_command, old_edit = claude["command"], claude["edit_command"]
        status, result = self.call("POST", base + "/claude-code/try", dict(command=old_command))
        self.assertEqual((status, result["status"], result["answer"].strip()),
                         (200, "ok", "Stub Claude reply"))
        status, enabled = self.call("POST", base + "/claude-code/enable",
                                    dict(enabled=True, command=old_command, edit_command=old_edit))
        self.assertEqual((status, enabled["enabled"], enabled["approved"]), (200, True, True))
        self.assertIn("claude-code", connect.enabled(self.app))

        status, switched = self.call("POST", base + "/claude-code/settings", dict(settings_mode="user"))
        self.assertEqual(status, 200)
        self.assertEqual((switched["settings_mode"], switched["state"], switched["enabled"], switched["approved"]),
                         ("user", "unchecked", False, False))
        new_command, new_edit = switched["command"], switched["edit_command"]
        self.assertNotEqual(new_command, old_command)
        for command in (new_command, new_edit):
            self.assertEqual(command[command.index("--setting-sources") + 1], "user")
            self.assertNotIn("project", command)
            self.assertNotIn("local", command)
        self.assertNotIn("claude-code", connect.enabled(self.app))
        self.assertEqual(self.call("POST", base + "/claude-code/try", dict(command=old_command))[0], 409)
        self.assertEqual(self.call("POST", base + "/claude-code/enable",
                                   dict(enabled=True, command=old_command, edit_command=old_edit))[0], 409)

        second = Application(ROOT, self.db)
        self.addCleanup(second.close)
        self.claude_stub("isolated-ok", second)
        status, listing = self.call_on(second, "GET", base)
        claude2 = {i["id"]: i for i in listing["agents"]}["claude-code"]
        self.assertEqual((claude2["settings_mode"], claude2["state"], claude2["enabled"], claude2["approved"]),
                         ("user", "unchecked", False, False))
        self.assertEqual((claude2["command"], claude2["edit_command"]), (new_command, new_edit))
        self.assertEqual(self.call_on(second, "POST", base + "/claude-code/try", dict(command=old_command))[0], 409)
        self.assertEqual(self.call_on(second, "POST", base + "/claude-code/enable",
                                      dict(enabled=True, command=new_command, edit_command=new_edit))[0], 409)
        status, listing = self.call_on(second, "POST", base + "/scan", {})
        self.assertEqual(status, 200)
        claude2 = {i["id"]: i for i in listing["agents"]}["claude-code"]
        self.assertEqual((claude2["state"], claude2["enabled"], claude2["approved"]),
                         ("unverified", False, False))
        self.assertEqual(self.call_on(second, "POST", base + "/claude-code/enable",
                                      dict(enabled=True, command=new_command, edit_command=new_edit))[0], 409)
        status, result = self.call_on(second, "POST", base + "/claude-code/try", dict(command=new_command))
        self.assertEqual((status, result["status"], result["answer"].strip()),
                         (200, "ok", "Stub Claude reply"))
        claude2 = {i["id"]: i for i in self.call_on(second, "GET", base)[1]["agents"]}["claude-code"]
        self.assertEqual((claude2["state"], claude2["enabled"], claude2["approved"]), ("ready", False, False))
        status, enabled2 = self.call_on(second, "POST", base + "/claude-code/enable",
                                        dict(enabled=True, command=new_command, edit_command=new_edit))
        self.assertEqual((status, enabled2["enabled"], enabled2["approved"]), (200, True, True))
        self.assertIn("claude-code", connect.enabled(second))

        status, back = self.call_on(second, "POST", base + "/claude-code/settings", dict(settings_mode="isolated"))
        self.assertEqual((status, back["settings_mode"], back["state"], back["enabled"], back["approved"]),
                         (200, "isolated", "unchecked", False, False))
        self.assertEqual(self.call_on(second, "POST", base + "/claude-code/try",
                                      dict(command=new_command))[0], 409)

    def test_user_mode_uses_user_settings_for_scan_try_chat_and_edit(self):
        base = "/api/agents"
        self.claude_stub("user-only")
        before = {i["id"]: i for i in self.call("GET", base)[1]["agents"]}
        status, changed = self.call("POST", base + "/claude-code/settings", dict(settings_mode="user"))
        self.assertEqual((status, changed["settings_mode"], changed["state"]), (200, "user", "unchecked"))
        for command in (changed["command"], changed["edit_command"]):
            self.assertEqual(command[command.index("--setting-sources") + 1], "user")
            self.assertNotIn("project", command)
            self.assertNotIn("local", command)
        status, snapshot = self.call("GET", base + "/claude-code/status")
        self.assertEqual((status, snapshot["login_check"]["status"]), (200, "ok"))
        status, listing = self.call("POST", base + "/scan", {})
        self.assertEqual(status, 200)
        claude = {i["id"]: i for i in listing["agents"]}["claude-code"]
        self.assertEqual((claude["state"], claude["enabled"]), ("unverified", False))
        status, result = self.call("POST", base + "/claude-code/try", dict(command=changed["command"]))
        self.assertEqual((status, result["status"], result["answer"].strip()),
                         (200, "ok", "Stub Claude reply"))
        status, enabled = self.call("POST", base + "/claude-code/enable",
                                    dict(enabled=True, command=changed["command"],
                                         edit_command=changed["edit_command"]))
        self.assertEqual((status, enabled["enabled"]), (200, True))
        self.assertEqual(self.app.ask("claude-code", "hello")["answer"].strip(), "Stub Claude reply")
        edit_dir = self.db.parent / "user-edit"
        edit_dir.mkdir()
        self.assertEqual(self.app.ask("claude-code", "change a file", cwd=edit_dir, edit=True)["answer"].strip(),
                         "Stub Claude reply")
        after = {i["id"]: i for i in self.call("GET", base)[1]["agents"]}
        for key in ("codex", "agy", "echo", "organize"):
            self.assertEqual(after[key]["command"], before[key]["command"])
            self.assertEqual(after[key]["edit_command"], before[key]["edit_command"])
            self.assertNotIn("settings_mode", after[key])
        with self.assertRaises(ValueError):
            self.call("POST", base + "/codex/settings", dict(settings_mode="user"))
        marker = "fake-auth-marker-7c2e"
        self.assertNotIn(marker, json.dumps(after, ensure_ascii=False))
        connection = sqlite3.connect(self.db)
        try:
            rows = connection.execute("SELECT * FROM agent_state").fetchall()
            runs = connection.execute("SELECT * FROM runs").fetchall()
        finally:
            connection.close()
        self.assertNotIn(marker, json.dumps(rows, ensure_ascii=False))
        self.assertNotIn(marker, json.dumps(runs, ensure_ascii=False))

    def test_settings_validation_same_mode_and_old_database_default(self):
        base = "/api/agents"
        self.claude_stub("isolated-ok")
        self.call("POST", base + "/scan", {})
        claude = {i["id"]: i for i in self.call("GET", base)[1]["agents"]}["claude-code"]
        self.call("POST", base + "/claude-code/try", dict(command=claude["command"]))
        status, enabled = self.call("POST", base + "/claude-code/enable",
                                    dict(enabled=True, command=claude["command"],
                                         edit_command=claude["edit_command"]))
        self.assertEqual((status, enabled["enabled"], enabled["state"]), (200, True, "ready"))
        for body in ({}, {"settings_mode": "project"}, {"settings_mode": "local"}, {"settings_mode": None}):
            with self.subTest(body):
                with self.assertRaises(ValueError):
                    self.call("POST", base + "/claude-code/settings", body)
        status, same = self.call("POST", base + "/claude-code/settings", dict(settings_mode="isolated"))
        self.assertEqual((status, same["state"], same["enabled"], same["approved"]),
                         (200, "ready", True, True))

        folder = tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR"))
        self.addCleanup(folder.cleanup)
        db_path = Path(folder.name) / "legacy.sqlite3"
        connection = sqlite3.connect(db_path)
        connection.execute("""CREATE TABLE agent_state (
            agent_id TEXT PRIMARY KEY,
            enabled INTEGER NOT NULL DEFAULT 0,
            approved_command TEXT,
            state TEXT NOT NULL DEFAULT 'unchecked',
            checked_at TEXT,
            tried_ok INTEGER NOT NULL DEFAULT 0,
            tried_command TEXT,
            error_code TEXT,
            blocking_code TEXT
        )""")
        connection.commit()
        connection.close()
        upgraded = Application(ROOT, db_path)
        self.addCleanup(upgraded.close)
        status, listing = self.call_on(upgraded, "GET", base)
        self.assertEqual(status, 200)
        legacy = {i["id"]: i for i in listing["agents"]}["claude-code"]
        self.assertEqual(legacy["settings_mode"], "isolated")
        status, changed = self.call_on(upgraded, "POST", base + "/claude-code/settings",
                                       dict(settings_mode="user"))
        self.assertEqual((status, changed["settings_mode"]), (200, "user"))

    def test_claude_switch_before_launch_cannot_redirect_trial_or_chat(self):
        self.claude_stub("isolated-ok")
        base = "/api/agents/claude-code"
        mkdir = Path.mkdir

        def switch_before_launch(path, *args, **kwargs):
            if path == self.app.data_dir / "chat":
                self.call("POST", base + "/settings", {"settings_mode": "user"})
            return mkdir(path, *args, **kwargs)

        for operation in ("trial", "chat"):
            with self.subTest(operation):
                _, agent = self.call("POST", base + "/settings", {"settings_mode": "isolated"})
                request = {"command": agent["command"]}
                if operation == "chat":
                    self.assertEqual(self.call("POST", base + "/try", request)[1]["status"], "ok")
                    self.assertEqual(self.call("POST", base + "/enable", dict(
                        request, enabled=True, edit_command=agent["edit_command"]))[0], 200)
                with patch.object(Path, "mkdir", switch_before_launch):
                    if operation == "trial":
                        status, response = self.call("POST", base + "/try", request)
                        self.assertEqual(status, 409)
                        self.assertNotIn("answer", response)
                    else:
                        result = self.app.ask("claude-code", "hello")
                        self.assertEqual(result["status"], "unavailable")
                        self.assertIsNone(result["answer"])

    def test_late_results_from_previous_settings_mode_are_discarded(self):
        base = "/api/agents"
        self.claude_stub("isolated-ok")
        status, changed = self.call("POST", base + "/claude-code/settings", dict(settings_mode="user"))
        self.assertEqual(status, 200)
        started, release = threading.Event(), threading.Event()

        def fake_run(adapter, operation, **options):
            if adapter.get("name") == "Claude Code" and operation == "detect":
                started.set()
                self.assertTrue(release.wait(5), "scan release timed out")
            if operation == "quota":
                return {"status": "unavailable", "answer": None, "stdout": "", "stderr": "",
                        "returncode": None, "error": None, "launch_error": None, "error_code": None}
            return {"status": "ok", "answer": None, "stdout": "", "stderr": "", "returncode": 0,
                    "error": None, "launch_error": None, "error_code": None}

        errors = []
        with patch.object(connect, "run_agent", side_effect=fake_run):
            thread = threading.Thread(target=lambda: self._scan_catching(errors))
            thread.start()
            try:
                self.assertTrue(started.wait(5), "old scan did not start")
                status, back = self.call("POST", base + "/claude-code/settings",
                                         dict(settings_mode="isolated"))
                self.assertEqual((status, back["settings_mode"], back["state"]), (200, "isolated", "unchecked"))
            finally:
                release.set()
                thread.join(5)
            self.assertFalse(thread.is_alive())
        self.assertEqual(errors, [])
        item = {i["id"]: i for i in self.call("GET", base)[1]["agents"]}["claude-code"]
        self.assertEqual((item["settings_mode"], item["state"], item["enabled"], item["approved"]),
                         ("isolated", "unchecked", False, False))

        status, changed = self.call("POST", base + "/claude-code/settings", dict(settings_mode="user"))
        self.assertEqual(status, 200)
        user_command = changed["command"]
        started2, release2 = threading.Event(), threading.Event()

        def blocking_run(adapter, operation, **options):
            started2.set()
            self.assertTrue(release2.wait(5), "trial release timed out")
            return {"status": "ok", "answer": "late reply", "stdout": "late reply", "stderr": "",
                    "returncode": 0, "error": None, "launch_error": None, "error_code": None}

        with patch.object(connect, "run_agent", side_effect=blocking_run), ThreadPoolExecutor(1) as pool:
            trial = pool.submit(self.call, "POST", base + "/claude-code/try", dict(command=user_command))
            try:
                self.assertTrue(started2.wait(5), "old trial did not start")
                status, back = self.call("POST", base + "/claude-code/settings",
                                         dict(settings_mode="isolated"))
                self.assertEqual((status, back["settings_mode"], back["state"]), (200, "isolated", "unchecked"))
            finally:
                release2.set()
            status, response = trial.result(timeout=5)
            self.assertEqual(status, 409)
            self.assertNotIn("answer", response)
        item = {i["id"]: i for i in self.call("GET", base)[1]["agents"]}["claude-code"]
        self.assertEqual((item["settings_mode"], item["state"], item["enabled"], item["approved"]),
                         ("isolated", "unchecked", False, False))
        self.assertEqual(self.call("POST", base + "/claude-code/enable",
                                   dict(enabled=True, command=item["command"],
                                        edit_command=item["edit_command"]))[0], 409)

    def _scan_catching(self, errors):
        try:
            self.call("POST", "/api/agents/scan", {})
        except BaseException as exc:
            errors.append(exc)

    def _try_catching(self, key, command, errors):
        try:
            self.call("POST", f"/api/agents/{key}/try", dict(command=command))
        except BaseException as exc:
            errors.append(exc)

    def test_scan_keeps_commands_from_imports_inert(self):
        base = "/api/agents"
        self.call("POST", base, dict(id="custom", adapter=self.adapter))

        def fake_run(adapter, operation, **options):
            self.assertNotEqual(adapter["name"], self.adapter["name"])
            self.assertNotEqual(operation, "run")
            ok = adapter["name"] in ("回声演示", "Codex CLI")
            return dict(status="ok" if ok else "error", stdout="", stderr="")

        with patch.object(connect, "run_agent", side_effect=fake_run):
            code, listing = self.call("POST", base + "/scan", {})
        self.assertEqual(code, 200)
        statuses = {item["id"]: item["state"] for item in listing["agents"]}
        self.assertEqual(statuses["custom"], "unverified")
        self.assertEqual(statuses["echo"], "ready")
        self.assertEqual(statuses["codex"], "ready")
        self.assertEqual(statuses["ollama"], "error")
        self.assertEqual({item["id"]: item["error_code"] for item in listing["agents"]}["ollama"],
                         "DETECT_FAILED")
