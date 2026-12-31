import hashlib
import json
import os
import queue
from pathlib import Path
import subprocess
import sys
import threading
import tempfile
import time
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from bao_os import system
from bao_os.adapters import load_adapters
from bao_os.runner import resolve_executable, run_agent

ROOT = Path(__file__).resolve().parents[1]
NPM = r'''@ECHO off
GOTO start
:find_dp0
SET dp0=%~dp0
EXIT /b
:start
SETLOCAL
CALL :find_dp0

IF EXIST "%dp0%\node.exe" (
  SET "_prog=%dp0%\node.exe"
) ELSE (
  SET "_prog=node"
  SET PATHEXT=%PATHEXT:;.JS;=;%
)

endLocal & goto #_undefined_# 2>NUL || title %COMSPEC% & "%_prog%"{options}  "%dp0%\node_modules\tool\cli.js" %*
'''


class SystemTests(unittest.TestCase):
    def folder(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        return Path(folder.name).resolve()

    def test_npm_scripts_are_started_without_cmd(self):
        folder = self.folder()
        script = str(folder / "node_modules" / "tool" / "cli.js")
        with patch.object(system.shutil, "which", return_value="node"):
            self.assertEqual(system.script_target(NPM.replace("{options}", ""), str(folder)), ["node", script])
            self.assertEqual(system.script_target(NPM.replace("{options}", " --no-warnings=X"), str(folder)),
                             ["node", "--no-warnings=X", script])
            self.assertEqual(system.script_target('  node  "%~dp0\\node_modules\\tool\\cli.js" %*\n', str(folder)),
                             ["node", script])
        (folder / "node.exe").touch()
        self.assertEqual(system.script_target(NPM.replace("{options}", ""), str(folder))[0], str(folder / "node.exe"))
        self.assertEqual(system.script_target('@"%dp0%\\bin\\tool.exe"   %*\r\n', str(folder)), None)
        self.assertEqual(system.script_target('"%dp0%\\bin\\tool.exe"   %*\r\n', str(folder)),
                         [str(folder / "bin" / "tool.exe")])
        self.assertIsNone(system.script_target(NPM.replace("{options}", "").replace("_prog=node", "_prog=bash"), str(folder)))
        for other in ("@echo off\r\necho hello\r\n", '"%dp0%\\tool.ps1" %*', 'python "%dp0%\\tool.py" %*'):
            self.assertIsNone(system.script_target(other, str(folder)))

    def test_commands_windows_would_change_are_refused(self):
        self.assertIsNone(system.refusal(["codex.cmd", "exec", "--sandbox", "read-only", "-"]))
        for question in ("a & calc", "50%", 'say "hi"', "one\ntwo", "你好"):
            self.assertEqual(system.refusal(["tool.CMD", question]), system.SCRIPT_REFUSED)
            self.assertIsNone(system.refusal(["tool.exe", question]))
        self.assertEqual(system.refusal(["tool.exe", "长" * 33000]), system.TOO_LONG)

    def test_reading_a_result_stays_inside(self):
        base = self.folder()
        (base / "work").mkdir()
        (base / "work" / "成品.txt").write_bytes(b"done")
        (base / "secret").write_bytes(b"no")
        self.assertEqual(system.read_inside(base, ["work", "成品.txt"]), b"done")
        for parts in (["work", "..", "secret"], ["work", "..\\secret"], ["work"], ["work", "none"],
                      ["work", "成品.txt:stream"], ["work", "C:"], ["", "secret"]):
            with self.subTest(parts), self.assertRaises(OSError):
                system.read_inside(base, parts)
        try:
            (base / "work" / "link").symlink_to(base / "secret")
            (base / "linked").symlink_to(base / "work", target_is_directory=True)
        except OSError:
            self.skipTest("this account may not create links")
        for parts in (["work", "link"], ["linked", "成品.txt"]):
            with self.subTest(parts), self.assertRaises(OSError):
                system.read_inside(base, parts)

    def test_stopping_ends_what_the_program_started(self):
        mark = self.folder() / "alive"
        child = f"import time\nwhile True: open({str(mark)!r}, 'a').write('x'); time.sleep(0.05)"
        parent = f"import subprocess, sys; subprocess.run([sys.executable, '-c', {child!r}])"
        result = run_agent({"detect": ["@python", "-c", parent]}, "detect", timeout=3)
        self.assertEqual(result["status"], "timeout")
        size = mark.stat().st_size
        self.assertGreater(size, 0)
        time.sleep(0.5)
        self.assertEqual(mark.stat().st_size, size)

    def test_a_long_question_through_standard_input(self):
        adapter = load_adapters(ROOT / "agents")["echo"]
        question = "第一行\n“引号” & 50% | \"x\" " + "长" * 60000
        self.assertEqual(run_agent(adapter, prompt=question, cwd=self.folder())["answer"], question)

    @unittest.skipUnless(os.name == "nt", "Windows only")
    def test_npm_script_on_windows(self):
        folder = self.folder()
        (folder / "node_modules" / "tool").mkdir(parents=True)
        (folder / "node_modules" / "tool" / "cli.js").write_text(
            "import sys; sys.stdout.buffer.write(sys.argv[1].encode())", encoding="utf-8")
        (folder / "tool").write_text("#!/bin/sh\n", encoding="utf-8")
        (folder / "tool.cmd").write_text(NPM.replace("{options}", ""), encoding="utf-8")
        adapter = dict(load_adapters(ROOT / "agents")["organize"], run=["tool", "{prompt}"], output={"mode": "text"})
        question = '第一行\n"引号" & echo no | 50% ^ %PATH%'
        with patch.dict(os.environ, PATH=str(folder) + os.pathsep + os.environ["PATH"]):
            self.assertTrue(resolve_executable(adapter, "run").lower().endswith("tool.cmd"))
            with patch.object(system, "script_target", side_effect=lambda text, where: [
                    sys.executable, str(folder / "node_modules" / "tool" / "cli.js")]):
                self.assertEqual(run_agent(adapter, prompt=question)["answer"], question)
            with patch.object(system, "script_target", return_value=None):
                self.assertEqual(run_agent(adapter, prompt=question)["error"], system.SCRIPT_REFUSED)

    @unittest.skipUnless(os.name == "nt", "Windows only")
    def test_closing_the_window_ends_a_working_ai(self):
        mark = self.folder() / "alive"
        child = f"import time\nwhile True: open({str(mark)!r}, 'a').write('x'); time.sleep(0.05)"
        code = f"from bao_os.runner import run_agent; run_agent({{'detect': ['@python', '-c', {child!r}]}}, 'detect', timeout=60)"
        process = subprocess.Popen([sys.executable, "-B", "-c", code], cwd=ROOT)
        try:
            for _ in range(200):
                if mark.exists() and mark.stat().st_size:
                    break
                time.sleep(0.05)
        finally:
            process.kill()  # Windows ends a program whose window is closed; no Python code runs after that.
            process.wait()
        time.sleep(0.5)
        size = mark.stat().st_size
        self.assertGreater(size, 0)
        time.sleep(0.5)
        self.assertEqual(mark.stat().st_size, size)

    @unittest.skipUnless(os.name == "nt", "Windows only")
    def test_junctions_are_not_followed(self):
        base = self.folder()
        (base / "outside").mkdir()
        (base / "outside" / "secret.txt").write_text("no", encoding="utf-8")
        subprocess.run(["cmd", "/c", "mklink", "/J", str(base / "door"), str(base / "outside")], check=True,
                       stdout=subprocess.DEVNULL)
        self.assertTrue(system.is_link(base / "door"))
        with self.assertRaises(OSError):
            system.read_inside(base, ["door", "secret.txt"])

    @unittest.skipUnless(os.name == "nt", "Windows only")
    def test_start_file(self):
        """Double-clicking start-windows.bat finds Python and starts the program."""
        result = subprocess.run(["cmd", "/c", str(ROOT / "start-windows.bat"), "--help"], cwd=self.folder(),
                                stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(b"--data-dir", result.stdout)


class InstanceTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name).resolve()
        self.data = self.folder / "Bao 测试 数据"

    def launch(self, data, *options, graceful=False, entry=None):
        if entry is None:
            entry = ["-m", "bao_os"]
        if graceful:
            # Deliver Ctrl+C semantics over stdin without signalling the test runner's console.
            entry = ["-c", "import _thread, runpy, sys, threading\n"
                     "def stop():\n"
                     "    if sys.stdin.readline(): _thread.interrupt_main()\n"
                     "threading.Thread(target=stop, daemon=True).start()\n"
                     "runpy.run_module('bao_os', run_name='__main__')"]
        process = subprocess.Popen(
            [sys.executable, "-B", *entry, "--data-dir", str(data), "--port", "0", "--no-browser", *options],
            cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            encoding="utf-8", env={**os.environ, "PYTHONIOENCODING": "utf-8"})
        self.addCleanup(self.reap, process, graceful)
        return process

    @staticmethod
    def reap(process, graceful):
        if graceful and process.poll() is None:
            try:
                process.communicate(input="stop\n", timeout=5)
                return
            except subprocess.TimeoutExpired:
                pass
        if process.poll() is None:
            process.kill()
        process.communicate(timeout=5)

    @staticmethod
    def startup_line(process):
        lines = queue.Queue()
        threading.Thread(target=lambda: lines.put(process.stdout.readline()), daemon=True).start()
        return lines.get(timeout=10)

    def ready(self, process):
        line = self.startup_line(process)
        if not line:
            self.fail(process.communicate(timeout=5)[1])
        self.assertRegex(line, r"^http://127\.0\.0\.1:[0-9]+/\n$")
        return line.strip().rstrip("/")

    def rejected(self, data):
        process = self.launch(data)
        try:
            stdout, stderr = process.communicate(timeout=5)
        except subprocess.TimeoutExpired as exc:
            self.fail(f"Duplicate did not exit within 5 seconds (stdout: {exc.output!r})")
        self.assertNotEqual(process.returncode, 0)
        self.assertEqual(stdout, "")
        return stderr

    def test_duplicate_data_directory_keeps_first_homepage(self):
        first = self.launch(self.data)
        url = self.ready(first)
        try:
            self.assertIn("Bao OS is already running", self.rejected(self.data))
        finally:
            with urlopen(url + "/", timeout=5) as response:
                self.assertEqual(response.status, 200)

    def test_equivalent_directory_conflicts_but_other_directory_can_start(self):
        first = self.ready(self.launch(self.data))
        other = self.folder / "other"
        second = self.ready(self.launch(other))
        self.assertNotEqual(first, second)
        self.assertIn("Bao OS is already running", self.rejected(other / ".." / self.data.name))
        if os.name == "nt":
            self.assertIn("Bao OS is already running", self.rejected(self.data.with_name(self.data.name.lower())))

    def test_unusable_data_directory_reports_path_and_permissions(self):
        self.data.touch()
        message = self.rejected(self.data)
        self.assertIn("Check its path and permissions", message)
        self.assertNotIn("Bao OS is already running", message)

    def test_can_restart_after_normal_exit_and_force_kill(self):
        first = self.launch(self.data, graceful=True)
        self.ready(first)
        _, error = first.communicate(input="stop\n", timeout=10)
        self.assertEqual(first.returncode, 0, error)
        second = self.launch(self.data)
        self.ready(second)
        second.kill()
        second.wait(timeout=5)
        self.assertNotEqual(second.returncode, 0)
        self.ready(self.launch(self.data))

    @unittest.skipUnless(os.name == "nt", "Windows only")
    def test_reuse_ignores_forged_records_and_another_servers_port(self):
        url = self.ready(self.launch(self.data))
        other = self.ready(self.launch(self.folder / "Other service"))
        other_token = self.request(other, "/api/session")["token"]
        record = self.data / ".instance.json"
        for forged in ({"url": "https://example.invalid/"},
                       {"port": urlsplit(other).port, "proof": hashlib.sha256(other_token.encode()).hexdigest()}):
            with self.subTest(forged=forged):
                record.write_text(json.dumps(forged), encoding="utf-8")
                reopen = self.launch(self.data, "--reuse-instance")
                output, error = reopen.communicate(timeout=8)
                self.assertEqual(reopen.returncode, 0, error)
                self.assertEqual(output.strip(), url + "/")

    @unittest.skipUnless(os.name == "nt", "Windows only")
    def test_reuse_waits_if_first_launch_is_not_ready(self):
        started = self.folder / "starting"
        release = self.folder / "ready"
        first = self.launch(self.data, entry=["-c",
            "import time\n"
            "from pathlib import Path\n"
            "from bao_os import __main__ as app\n"
            "real_server = app.make_server\n"
            "def delayed(*args):\n"
            f"    Path({str(started)!r}).touch()\n"
            "    deadline = time.monotonic() + 20\n"
            f"    while not Path({str(release)!r}).exists():\n"
            "        if time.monotonic() >= deadline: raise TimeoutError()\n"
            "        time.sleep(0.02)\n"
            "    return real_server(*args)\n"
            "app.make_server = delayed\n"
            "app.main()\n",
        ])
        deadline = time.monotonic() + 5
        while not started.exists():
            self.assertLess(time.monotonic(), deadline, "First process never reached startup gate")
            time.sleep(0.02)
        timed_out = self.launch(self.data, "--reuse-instance")
        output, error = timed_out.communicate(timeout=8)
        self.assertEqual(output, "")
        self.assertIn("instance is not ready", error)
        self.assertNotEqual(timed_out.returncode, 0)
        reopen = self.launch(self.data, "--reuse-instance")
        with self.assertRaises(subprocess.TimeoutExpired):
            reopen.communicate(timeout=0.5)
        release.touch()
        output, error = reopen.communicate(timeout=7)
        self.assertEqual(reopen.returncode, 0, error)
        self.assertEqual(output.strip(), self.ready(first) + "/")

    def request(self, url, path, *, token=None, body=None, expected=200):
        headers = {}
        if body is not None:
            body = json.dumps(body).encode()
            headers = {"Content-Type": "application/json", "X-Bao-Token": token}
        with urlopen(Request(url + path, data=body, headers=headers), timeout=5) as response:
            self.assertEqual(response.status, expected)
            return json.load(response)

    def test_duplicate_does_not_interrupt_a_live_discussion(self):
        url = self.ready(self.launch(self.data, graceful=True))
        token = self.request(url, "/api/session")["token"]
        script = self.folder / "offline.py"
        started = self.folder / "started"
        release = self.folder / "release"
        # The trial returns immediately. The real discussion waits on a test-controlled file.
        script.write_text(
            "import sys, time\n"
            "from pathlib import Path\n"
            "started, release = map(Path, sys.argv[1:])\n"
            "if 'Ticket 08 offline question' in sys.stdin.read():\n"
            "    started.touch()\n"
            "    deadline = time.monotonic() + 30\n"
            "    while not release.exists():\n"
            "        if time.monotonic() >= deadline: sys.exit(1)\n"
            "        time.sleep(0.02)\n"
            "print('offline answer')\n", encoding="utf-8")
        adapter = dict(load_adapters(ROOT / "agents")["echo"], name="Offline test",
                       run=["@python", str(script), str(started), str(release)])
        adapter.pop("run_edit")
        adapter["capabilities"]["edit_files"] = False
        agent = "/api/agents/offline"
        imported = self.request(url, "/api/agents", token=token, expected=201,
                                body={"id": "offline", "adapter": adapter})
        command = {"command": imported["command"]}
        self.assertEqual(self.request(url, agent + "/try", token=token, body=command)["status"], "ok")
        self.assertTrue(self.request(url, agent + "/enable", token=token,
                                     body={**command, "enabled": True})["enabled"])
        discussion = self.request(url, "/api/discussions", token=token, expected=202,
                                  body={"question": "Ticket 08 offline question", "agents": ["offline"]})
        path = f"/api/discussions/{discussion['id']}"
        try:
            deadline = time.monotonic() + 10
            while not started.exists():
                self.assertLess(time.monotonic(), deadline, "Offline process did not start")
                time.sleep(0.02)
            answer = self.request(url, path)["turns"][1]
            self.assertEqual(answer["status"], "running")
            run_path = f"/api/runs/{answer['run_id']}"
            duplicate = self.launch(self.data, graceful=True)
            line = self.startup_line(duplicate)
            self.assertEqual(self.request(url, run_path)["status"], "running")
            self.assertEqual(self.request(url, path)["turns"][1], answer)
            self.assertEqual(line, "")
            _, error = duplicate.communicate(timeout=5)
            self.assertNotEqual(duplicate.returncode, 0)
            self.assertIn("Bao OS is already running", error)
            if os.name == "nt":
                reopen = self.launch(self.data, "--reuse-instance")
                output, error = reopen.communicate(timeout=10)
                self.assertEqual(reopen.returncode, 0, error)
                self.assertEqual(output.strip(), url + "/")
                self.assertEqual(self.request(url, run_path)["status"], "running")
                self.assertEqual(self.request(url, path)["turns"][1], answer)
        finally:
            release.touch()
        deadline = time.monotonic() + 10
        while True:
            result = self.request(url, path)
            if result["status"] != "running":
                break
            self.assertLess(time.monotonic(), deadline, result)
            time.sleep(0.02)
        self.assertEqual(result["status"], "done", result)
        answers = [turn for turn in result["turns"] if turn["phase"] == "answer"]
        self.assertEqual([(turn["run_id"], turn["status"], turn["text"]) for turn in answers],
                         [(answer["run_id"], "ok", "offline answer\n")])


if __name__ == "__main__":
    unittest.main()
