import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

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


if __name__ == "__main__":
    unittest.main()
