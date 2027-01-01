import json
import os
import re
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from bao_os import connect
from bao_os.server import Application, Handler

ROOT = Path(__file__).resolve().parents[1]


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

    def model_fixture(self):
        folder = self.db.parent
        version = folder / "version"
        version.write_text("codex-cli 0.180.0", encoding="utf-8")
        script = folder / "model_args.py"
        script.write_text(
            "import json, sys\n"
            "print(json.dumps({'type':'item.completed','item':{'type':'agent_message',"
            "'text':json.dumps(sys.argv[1:])}}))\n"
            "print(json.dumps({'type':'turn.completed'}))\n", encoding="utf-8")
        adapter = self.app.adapters["codex"]
        adapter["detect"] = ["@python", "-c", f"from pathlib import Path; print(Path({str(version)!r}).read_text())"]
        adapter["login_check"] = ["@python", "-c", "print('ok')"]
        adapter["run"] = ["@python", str(script), "chat", "-"]
        adapter["run_edit"] = ["@python", str(script), "edit", "-"]
        self.app.adapters = {"codex": adapter}
        _, scanned = self.call("POST", "/api/agents/scan", {})
        return scanned["agents"][0], version

    def test_selecting_model_and_effort_changes_confirmed_trial_arguments(self):
        original, _ = self.model_fixture()
        path = "/api/agents/codex"
        selection = {"model": "gpt-5.5", "effort": "high"}
        status, preview = self.call("POST", path + "/model-options/preview", selection)
        self.assertEqual(status, 200)
        self.assertEqual(preview["command"][-5:], ["--model", "gpt-5.5", "--effort", "high", "-"])
        approval = {**selection, "command": preview["command"], "edit_command": preview["edit_command"]}
        self.assertEqual(self.call("POST", path + "/model-options", approval)[0], 200)
        self.assertEqual(self.call("POST", path + "/try", {"command": original["command"]})[0], 409)
        confirm = {"enabled": True, "command": preview["command"], "edit_command": preview["edit_command"]}
        self.assertEqual(self.call("POST", path + "/enable", confirm)[0], 409)
        _, trial = self.call("POST", path + "/try", {"command": preview["command"]})
        self.assertEqual(json.loads(trial["answer"]), ["chat", "--model", "gpt-5.5", "--effort", "high", "-"])
        self.assertEqual(trial["invocation"]["requested_model"], "gpt-5.5")
        self.assertEqual(trial["invocation"]["reasoning_effort"], "high")
        self.assertTrue(self.call("POST", path + "/enable", confirm)[1]["enabled"])
        edit = self.app.ask("codex", "offline edit", edit=True, cwd=self.db.parent)
        self.assertEqual(json.loads(edit["answer"]), ["edit", "--model", "gpt-5.5", "--effort", "high", "-"])

    def test_invalid_model_options_are_refused_and_default_is_restorable_after_restart(self):
        original, version = self.model_fixture()
        path = "/api/agents/codex/model-options"
        choice = {"model": "gpt-5.5", "effort": "high"}
        with patch.object(connect, "run_agent", side_effect=AssertionError("invalid option launched a process")):
            for invalid in ({"model": "gpt-5.5 --evil"}, {"model": None, "effort": "high"},
                            {"model": "gpt-5.5", "effort": ["high"]}, {"model": "gpt-5.5", "effort": "xhigh"}):
                with self.subTest(invalid=invalid):
                    self.assertEqual(self.call("POST", path + "/preview", invalid)[0], 409)
                    self.assertEqual(self.call("POST", path, invalid)[0], 409)
        _, preview = self.call("POST", path + "/preview", choice)
        self.assertEqual(self.call("POST", path, {**choice, **preview})[0], 200)
        old_app = self.app
        restarted = Application(ROOT, self.db)
        self.addCleanup(restarted.close)
        restarted.adapters = old_app.adapters
        self.app = restarted
        _, listing = self.call("GET", "/api/agents")
        [reloaded] = listing["agents"]
        self.assertEqual(reloaded["model_options"]["model"], "gpt-5.5")
        self.assertEqual(reloaded["command"], preview["command"])
        version.write_text("codex-cli 0.181.0", encoding="utf-8")
        status, trial = self.call("POST", "/api/agents/codex/try", {"command": preview["command"]})
        self.assertEqual((status, trial["error_code"]), (200, "MODEL_OPTIONS_UNAVAILABLE"))
        self.assertIsNone(trial["invocation"]["duration_ms"])
        self.assertEqual(self.call("POST", path + "/preview", choice)[0], 409)
        defaults = {"model": None, "effort": None}
        _, preview = self.call("POST", path + "/preview", defaults)
        self.assertEqual(preview["command"], original["command"])
        self.assertEqual(preview["edit_command"], original["edit_command"])
        _, restored = self.call("POST", path, {**defaults, **preview})
        self.assertIsNone(restored["model_options"]["model"])
        _, trial = self.call("POST", "/api/agents/codex/try", {"command": restored["command"]})
        self.assertEqual(json.loads(trial["answer"]), ["chat", "-"])

    def test_late_trial_cannot_approve_a_new_model_selection(self):
        self.model_fixture()
        path = "/api/agents/codex"

        def select(effort):
            options = {"model": "gpt-5.5", "effort": effort}
            _, preview = self.call("POST", path + "/model-options/preview", options)
            self.assertEqual(self.call("POST", path + "/model-options", {**options, **preview})[0], 200)
            return preview

        old = select("high")
        entered, release = threading.Event(), threading.Event()
        run_agent = connect.run_agent

        def delayed(adapter, operation, **kwargs):
            if operation == "run":
                entered.set()
                if not release.wait(5):
                    raise AssertionError("trial was not released")
            return run_agent(adapter, operation, **kwargs)

        with ThreadPoolExecutor(max_workers=1) as pool, patch.object(connect, "run_agent", side_effect=delayed):
            future = pool.submit(self.call, "POST", path + "/try", {"command": old["command"]})
            try:
                self.assertTrue(entered.wait(5))
                new = select("low")
            finally:
                release.set()
            self.assertEqual(future.result(timeout=5)[1]["invocation"]["reasoning_effort"], "high")
        self.assertEqual(self.call("POST", path + "/enable", {**new, "enabled": True})[0], 409)
        self.assertEqual(self.call("POST", path + "/try", {"command": new["command"]})[1]
                         ["invocation"]["reasoning_effort"], "low")
        self.assertTrue(self.call("POST", path + "/enable", {**new, "enabled": True})[1]["enabled"])

    def test_version_round_trip_invalidates_model_approval(self):
        _, version = self.model_fixture()
        path = "/api/agents/codex"
        selection = {"model": "gpt-5.5", "effort": "high"}
        _, commands = self.call("POST", path + "/model-options/preview", selection)
        self.assertEqual(self.call("POST", path + "/model-options", {**commands, **selection})[0], 200)
        self.assertEqual(self.call("POST", path + "/try", {"command": commands["command"]})[1]["status"], "ok")
        enable = {**commands, "enabled": True}
        self.assertTrue(self.call("POST", path + "/enable", enable)[1]["enabled"])
        version.write_text("codex-cli 0.181.0", encoding="utf-8")
        self.assertEqual(self.app.ask("codex", "check drift")["error_code"], "MODEL_OPTIONS_UNAVAILABLE")
        version.write_text("codex-cli 0.180.0", encoding="utf-8")
        _, scanned = self.call("POST", "/api/agents/scan", {})
        [agent] = scanned["agents"]
        self.assertFalse(agent["enabled"])
        self.assertEqual(self.call("POST", path + "/enable", enable)[0], 409)

    def test_trial_separates_requested_and_reported_model(self):
        report = self.db.parent / "emit-model"
        script = self.db.parent / "model_tool.py"
        script.write_text(
            "import json, sys\n"
            "from pathlib import Path\n"
            "assert sys.argv[1:] == ['--model', 'model-a']\n"
            "result = {'type': 'result', 'subtype': 'success', 'is_error': False,\n"
            "          'result': 'I am actually Model C', 'extra': 'synthetic-secret'}\n"
            f"report = Path({str(report)!r})\n"
            "if report.exists(): result['modelUsage'] = {report.read_text(): {}}\n"
            "print(json.dumps(result))\n", encoding="utf-8")
        config = dict(self.adapter, run=["@python", str(script), "--model", "model-a"],
                      output={"mode": "claude-result"})
        _, imported = self.call("POST", "/api/agents", {"id": "offline", "adapter": config})
        command = {"command": imported["command"]}
        report.write_text("model-b", encoding="utf-8")
        _, trial = self.call("POST", "/api/agents/offline/try", command)
        run = trial["invocation"]
        self.assertEqual((run["agent_id"], run["operation"], run["status"]), ("offline", "run", "ok"))
        self.assertEqual((run["requested_model"], run["reported_model"]), ("model-a", "model-b"))
        self.assertGreaterEqual(run["duration_ms"], 0)
        self.assertNotIn("synthetic-secret", json.dumps(trial))
        for secret in ("AKIAABCDEFGHIJKLMNOP", "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ0ZXN0In0.signature"):
            report.write_text(secret, encoding="utf-8")
            _, trial = self.call("POST", "/api/agents/offline/try", command)
            self.assertIsNone(trial["invocation"]["reported_model"])
            self.assertNotIn(secret, json.dumps(trial))
        report.unlink()
        _, trial = self.call("POST", "/api/agents/offline/try", command)
        self.assertEqual(trial["answer"], "I am actually Model C")
        self.assertIsNone(trial["invocation"]["reported_model"])

    def test_invocation_status_time_and_tool_evidence_are_per_process(self):
        script = self.db.parent / "timing_tool.py"
        started = self.db.parent / "cancel-started"
        script.write_text(
            "import json, sys, time\n"
            "from pathlib import Path\n"
            "prompt = sys.stdin.read()\n"
            "if prompt == 'cancel':\n"
            f"    Path({str(started)!r}).touch()\n"
            "if prompt in ('timeout', 'cancel'): time.sleep(20)\n"
            "if prompt == 'error': sys.exit(7)\n"
            "if prompt == 'tool':\n"
            "    print(json.dumps({'type':'item.completed', 'item':{'type':'command_execution',"
            "'command':'synthetic-secret'}}))\n"
            "print(json.dumps({'type':'item.completed','item':{'type':'agent_message','text':'answer'}}))\n"
            "print(json.dumps({'type':'turn.completed'}))\n", encoding="utf-8")
        config = dict(self.adapter, run=["@python", str(script)], output={"mode": "codex-events"})
        _, imported = self.call("POST", "/api/agents", {"id": "offline", "adapter": config})
        command = {"command": imported["command"]}
        self.assertEqual(self.call("POST", "/api/agents/offline/try", command)[1]["status"], "ok")
        self.assertTrue(self.call("POST", "/api/agents/offline/enable", {**command, "enabled": True})[1]["enabled"])
        cancel = threading.Event()
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = {
                "ok": pool.submit(self.app.ask, "offline", "tool"),
                "error": pool.submit(self.app.ask, "offline", "error"),
                "timeout": pool.submit(self.app.ask, "offline", "timeout", timeout=0.3),
                "cancelled": pool.submit(self.app.ask, "offline", "cancel", cancel=cancel),
            }
            try:
                deadline = time.monotonic() + 5
                while not started.exists():
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(0.02)
            finally:
                cancel.set()
            for status, handle in results.items():
                response = handle.result(timeout=5)
                invocation = response["invocation"]
                self.assertEqual(invocation["status"], status)
                self.assertGreaterEqual(invocation["duration_ms"], 0)
                self.assertEqual(invocation["tool_events"], ["command_execution"] if status == "ok" else None)
                self.assertNotIn("synthetic-secret", json.dumps(response))
        already_cancelled = self.app.ask("offline", "cancel", cancel=cancel)
        self.assertEqual(already_cancelled["invocation"]["status"], "cancelled")
        self.assertIsNone(already_cancelled["invocation"]["duration_ms"])

    def test_run_record_after_restart_keeps_answer_without_diagnostics(self):
        diagnostic = "ticket11-synthetic-secret"
        config = dict(self.adapter, run=[
            "@python", "-c", f"import sys; print('final answer'); print({diagnostic!r}, file=sys.stderr)",
        ])
        _, imported = self.call("POST", "/api/agents", {"id": "offline", "adapter": config})
        command = {"command": imported["command"]}
        _, trial = self.call("POST", "/api/agents/offline/try", command)
        self.assertEqual(trial["answer"].strip(), "final answer")
        self.assertTrue(self.call("POST", "/api/agents/offline/enable", {**command, "enabled": True})[1]["enabled"])
        run_id = self.app.start_run("offline", "offline question")

        def record(app):
            replies = []
            handler = SimpleNamespace(
                path=f"/api/runs/{run_id}", server=SimpleNamespace(app=app),
                allowed=lambda: True, module_route=lambda method, path: False,
                send_json=lambda status, result: replies.append((status, result)),
            )
            Handler.do_GET(handler)
            status, returned = replies[0]
            self.assertEqual(status, 200)
            return returned

        deadline = time.monotonic() + 5
        while record(self.app)["status"] == "running":
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.02)
        self.app.close()
        restarted = Application(ROOT, self.db)
        self.addCleanup(restarted.close)
        run = record(restarted)
        self.assertEqual(run["result"]["answer"].strip(), "final answer")
        self.assertNotIn(diagnostic, json.dumps(run))
        self.assertNotIn(diagnostic, json.dumps(trial))

    def test_old_run_record_hides_raw_output_and_errors(self):
        legacy = {"status": "error", "stdout": "legacy-stdout", "stderr": "legacy-stderr",
                  "error": "legacy-error", "answer": None, "returncode": 1, "error_code": "AUTH_REQUIRED"}
        with closing(sqlite3.connect(self.db)) as db, db:
            cursor = db.execute("INSERT INTO runs (agent_id, prompt, status, result) VALUES (?, ?, ?, ?)",
                                ("echo", "legacy question", "error", json.dumps(legacy)))
            run_id = cursor.lastrowid
        rebuilt = Application(ROOT, self.db)
        self.addCleanup(rebuilt.close)
        replies = []
        Handler.do_GET(SimpleNamespace(
            path=f"/api/runs/{run_id}", server=SimpleNamespace(app=rebuilt),
            allowed=lambda: True, module_route=lambda method, path: False,
            send_json=lambda status, result: replies.append((status, result)),
        ))
        status, payload = replies[0]
        self.assertEqual(status, 200)
        self.assertEqual(payload["result"]["error_code"], "AUTH_REQUIRED")
        self.assertNotIn("legacy-", json.dumps(payload))

    def test_failed_cli_progress_cannot_block_the_connection(self):
        mode = self.db.parent / "mode"
        script = self.db.parent / "progress.py"
        script.write_text(
            "import json, sys\n"
            "from pathlib import Path\n"
            f"mode = Path({str(mode)!r}).read_text()\n"
            "if mode == 'ok':\n"
            "    print('ready'); sys.exit(0)\n"
            "print('Progress: checking docs for 429, Not logged in, quota exceeded', file=sys.stderr)\n"
            "print(json.dumps({'type': 'item.completed', 'item': {'type': 'authentication_error'}}))\n"
            "if mode == 'quota':\n"
            "    print(json.dumps({'type': 'turn.failed', 'error': {'code': 'insufficient_quota'}}))\n"
            "sys.exit(1)\n", encoding="utf-8")
        base = "/api/agents"
        path = base + "/offline"
        config = dict(self.adapter, run=["@python", str(script)])
        mode.write_text("ok")
        _, imported = self.call("POST", base, {"id": "offline", "adapter": config})
        command = {"command": imported["command"]}
        self.assertEqual(self.call("POST", path + "/try", command)[1]["status"], "ok")
        self.assertTrue(self.call("POST", path + "/enable", {**command, "enabled": True})[1]["enabled"])
        mode.write_text("progress")
        _, failed = self.call("POST", path + "/try", command)
        self.assertEqual(failed["error_code"], "UNKNOWN_ERROR")
        self.assertEqual(next(item for item in self.call("GET", base)[1]["agents"] if item["id"] == "offline")["state"],
                         "ready")
        mode.write_text("quota")
        _, failed = self.call("POST", path + "/try", command)
        self.assertEqual(failed["error_code"], "QUOTA_EXHAUSTED")
        self.assertEqual(next(item for item in self.call("GET", base)[1]["agents"] if item["id"] == "offline")["state"],
                         "error")

    def test_codex_event_trial_only_returns_the_final_answer(self):
        events = [
            {"type": "item.completed", "item": {"type": "reasoning", "text": "synthetic-reasoning"}},
            {"type": "item.completed", "item": {"type": "agent_message", "text": "synthetic-update"}},
            {"type": "item.completed", "item": {"type": "command_execution", "text": "synthetic-tool"}},
            {"type": "item.completed", "item": {"type": "agent_message", "text": "final answer"}},
            {"type": "turn.completed", "usage": {"input_tokens": 3}},
        ]
        stdout = "progress line\n" + "\n".join(map(json.dumps, events))
        config = dict(self.adapter, run=["@python", "-c", f"print({stdout!r})"], output={"mode": "codex-events"})
        _, imported = self.call("POST", "/api/agents", {"id": "offline", "adapter": config})
        _, trial = self.call("POST", "/api/agents/offline/try", {"command": imported["command"]})
        self.assertEqual((trial["status"], trial["answer"]), ("ok", "final answer"))
        self.assertNotIn("synthetic-", json.dumps(trial))
        events.pop(-2)
        stdout = "\n".join(map(json.dumps, events))
        config["run"] = ["@python", "-c", f"print({stdout!r})"]
        body = {"id": "progress_only", "adapter": config, "command": connect.command_template(config, "run")}
        _, trial = self.call("POST", "/api/agents/try-draft", body)
        self.assertEqual((trial["status"], trial["error_code"]), ("error", "EMPTY_RESPONSE"))
        self.assertNotIn("synthetic-", json.dumps(trial))

    def test_draft_trial_selects_claude_and_opencode_final_text(self):
        opencode = [
            {"type": "reasoning", "part": {"type": "reasoning", "text": "synthetic-reasoning"}},
            {"type": "text", "part": {"type": "text", "messageID": "old", "id": "a", "text": "synthetic-update"}},
            {"type": "tool_use", "part": {"type": "tool", "text": "synthetic-tool"}},
            {"type": "text", "part": {"type": "text", "messageID": "new", "id": "b", "text": "final"}},
            {"type": "text", "part": {"type": "text", "messageID": "new", "id": "c", "text": "answer"}},
        ]
        claude = {"type": "result", "is_error": False, "subtype": "success",
                  "result": "final\nanswer", "extra": "synthetic-event"}
        for mode, stdout in (("claude-result", json.dumps(claude)),
                             ("opencode-events", "\n".join(map(json.dumps, opencode)))):
            with self.subTest(mode=mode):
                config = dict(self.adapter, run=["@python", "-c", f"print({stdout!r})"], output={"mode": mode})
                body = {"id": "offline", "adapter": config, "command": connect.command_template(config, "run")}
                _, trial = self.call("POST", "/api/agents/try-draft", body)
                self.assertEqual((trial["status"], trial["answer"]), ("ok", "final\nanswer"))
                self.assertNotIn("synthetic-", json.dumps(trial))
        claude.update(is_error=True, subtype="error_during_execution", result="Not logged in · Please run /login")
        stdout = json.dumps(claude)
        config = dict(self.adapter, run=["@python", "-c", f"print({stdout!r})"], output={"mode": "claude-result"})
        body = {"id": "offline", "adapter": config, "command": connect.command_template(config, "run")}
        _, trial = self.call("POST", "/api/agents/try-draft", body)
        self.assertEqual((trial["status"], trial["error_code"]), ("error", "AUTH_REQUIRED"))
        self.assertNotIn("Not logged in", json.dumps(trial))
        unfinished = [opencode[1], {"type": "step_finish", "part": {"reason": "tool-calls"}}]
        stdout = "\n".join(map(json.dumps, unfinished))
        config = dict(self.adapter, run=["@python", "-c", f"print({stdout!r})"], output={"mode": "opencode-events"})
        body = {"id": "offline", "adapter": config, "command": connect.command_template(config, "run")}
        _, trial = self.call("POST", "/api/agents/try-draft", body)
        self.assertEqual((trial["status"], trial["error_code"]), ("error", "EMPTY_RESPONSE"))
        self.assertNotIn("synthetic-", json.dumps(trial))

    def test_unknown_login_requires_matching_trial(self):
        base = "/api/agents"
        path = base + "/opencode"
        adapter = self.app.adapters["opencode"]
        self.app.adapters = {"opencode": adapter}
        adapter["detect"] = ["@python", "-c", "print('version')"]
        adapter["run"] = ["@python", "-c", "print('ok')", "{prompt}"]
        adapter["output"] = {"mode": "text"}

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
