import ast
import errno
import json
import re
import tempfile
import threading
import unittest
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from bao_os import server

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"


class WebTests(unittest.TestCase):
    def test_own_words_have_english(self):
        """Every Chinese status, error and cost note the program itself shows is in lang.js."""
        found = {json.loads(file.read_text(encoding="utf-8")).get("cost_note")
                 for file in (ROOT / "agents").glob("*.json")}
        shown = {"ValueError", "KeyError", "_error", "_state", "_required"}
        for file in (ROOT / "bao_os").glob("*.py"):
            for node in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
                parts = []
                if isinstance(node, ast.Call) and getattr(node.func, "id", "") in shown:
                    parts = node.args
                elif isinstance(node, ast.Call):
                    parts = [word.value for word in node.keywords if word.arg in ("error", "note")]
                elif isinstance(node, ast.Dict):
                    parts = [value for key, value in zip(node.keys, node.values)
                             if getattr(key, "value", "") in ("error", "note")]
                elif isinstance(node, (ast.Assign, ast.AugAssign)):
                    target = node.targets[0] if isinstance(node, ast.Assign) else node.target
                    if getattr(target, "id", "") in ("note", "quota_note", "USER_SKIP", "error"):
                        parts = [node.value]
                for part in parts:
                    found.update(piece.value.strip() for piece in ast.walk(part)
                                 if isinstance(piece, ast.Constant) and isinstance(piece.value, str))
        known = (WEB / "lang.js").read_text(encoding="utf-8")
        missing = [text for text in found if text and re.search("[\u4e00-\u9fff]", text) and text not in known]
        self.assertEqual(missing, [])
        self.assertGreater(len(found), 40)

    # Only the test that talks HTTP starts a server; the others read the files.
    def serve(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.app = server.Application(ROOT, Path(folder.name) / "runs.sqlite3")
        self.addCleanup(self.app.close)
        try:
            self.web = server.make_server(self.app)
        except PermissionError as exc:
            if exc.errno in (errno.EPERM, errno.EACCES):
                self.skipTest("loopback bind denied by environment")
            raise
        thread = threading.Thread(target=self.web.serve_forever)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.web.server_close)
        self.addCleanup(self.web.shutdown)

    def get(self, path):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.web.server_port}{path}", timeout=5) as reply:
            return reply.status, reply.read().decode("utf-8", "replace")

    def test_every_file_of_the_page_arrives_when_asked_for_at_once(self):
        self.serve()
        page = self.get("/")[1]
        files = re.findall(r'(?:src|href)="(/[^"#]+)"', page)
        self.assertGreater(len(files), 12)
        with ThreadPoolExecutor(len(files) * 3) as pool:
            for status, text in pool.map(self.get, files * 3):
                self.assertEqual(status, 200)
                self.assertTrue(text)

    def test_icons_and_styles_point_to_files_that_exist(self):
        for sheet in WEB.rglob("*.css"):
            for name in re.findall(r'url\("?([^")]+)"?\)', sheet.read_text("utf-8")):
                if not name.startswith("data:"):
                    self.assertTrue((sheet.parent / name).is_file() or (WEB / name.lstrip("/")).is_file(), f"{sheet.name}: {name}")

    def test_the_page_needs_nothing_from_outside_and_no_inline_code(self):
        page = (WEB / "index.html").read_text("utf-8")
        self.assertNotRegex(page, r'(?:src|href)="https?:|<script>|\son\w+=|\sstyle=')
        for script in WEB.glob("*.js"):
            text = script.read_text("utf-8")
            self.assertNotRegex(text, r'\sstyle="|\sonclick="', script.name)
            self.assertNotRegex(text, r"fetch\((?!\"/api/\")", script.name)

    def test_connect_page_explains_check_failures_in_both_languages(self):
        text = (WEB / "connect.js").read_text("utf-8")
        for zh, en in [
            ("检测失败", "Check failed"),
            ("状态未知", "Unknown state"),
            ("没找到这个程序，可以安装或检查路径。", "Program not found. Install it or check the path."),
            ("没有权限启动这个程序，请检查权限。", "No permission to start this program. Check its permissions."),
            ("程序启动失败，请检查安装是否完整。", "The program could not start. Check that it is installed correctly."),
            ("检测超时，可以再扫描一次，或检查程序是否卡住。",
             "The check timed out. Scan again, or see whether the program is stuck."),
            ("检测没有成功，可以再扫描一次或检查程序。", "The check did not succeed. Scan again or inspect the program."),
            ("登录状态检查失败，可以重试；这不代表需要重新登录。",
             "Could not check whether you are signed in. Retry; this does not mean you need to sign in again."),
            ("检测遇到未知问题，可以再扫描一次。",
             "The check hit an unknown problem. Scan again."),
            ("目前未登录或登录已失效，请按登录说明处理后再试问。",
             "You are not signed in, or the sign-in has expired. Follow the sign-in guide, then try again."),
            ("请求超时，请稍后重试。", "The request timed out. Try again."),
            ("网络连接异常，请稍后重试。", "Network problem. Try again later."),
            ("工具没有返回有效回答，请重试。", "The tool returned no usable answer. Try again."),
            ("工具返回的格式不符合要求，请检查接入配置后重试。",
             "The tool returned an unexpected format. Check the connection and try again."),
            ("这次请求没有成功，请稍后重试。", "This request did not succeed. Try again later."),
            ("暂时被限流，请稍后重试。", "Temporarily rate limited. Try again later."),
            ("额度已耗尽，请稍后再试或更换接入。", "Quota is used up. Try again later or use another connection."),
            ("已取消。", "Cancelled."),
        ]:
            with self.subTest(zh):
                self.assertIn(f'tr("{zh}", "{en}")', text)
        self.assertRegex(text, r"agentStates\[agent\.state\]\s*\|\|")
        self.assertRegex(text, r"errorHints\[code\]\s*\|\|")
        self.assertRegex(text, r"\$\{issue \? `<p class=\"agent-tried\" role=\"status\">")

    def test_connect_page_guides_install_only_for_missing_and_orders_new_states(self):
        text = (WEB / "connect.js").read_text("utf-8")
        install = re.findall(r'agent\.state === "missing" \? official\([^\n]+', text)
        sign_in = re.findall(r'agent\.state === "login" \? official\([^\n]+', text)
        self.assertEqual(len(install), 1, text)
        self.assertEqual(len(sign_in), 1, text)
        self.assertNotIn('agent.state === "error" ? official', text)
        self.assertRegex(text, r"stateOrder\s*=\s*\{[^}]*unverified:\s*3[^}]*error:\s*5[^}]*\}")
        self.assertRegex(text, r"stateOrder\[agent\.state\]\s*\?\?\s*7")

    def test_connect_page_shows_only_sanitized_attempt_errors(self):
        text = (WEB / "connect.js").read_text("utf-8")
        self.assertNotIn("result.stderr", text)
        self.assertNotIn("result.stdout", text)
        self.assertNotRegex(text, r"result\.error(?!_code)")
        self.assertRegex(text, r"const failureHint = code => errorHints\[code\]")
        self.assertIn("failureHint(result.error_code)", text)
        self.assertIn("retryNote(result.retry_after)", text)

    def test_connect_page_offers_try_for_unverified_without_showing_login(self):
        text = (WEB / "connect.js").read_text("utf-8")
        self.assertNotIn("还没实测", text)
        self.assertNotIn("Tested on macOS", text)
        self.assertIn('tr("点击“试一下”验证当前命令。", "Choose Try to verify the current command.")', text)
        self.assertIn('tr("接入文件实测记录", "Adapter test record")', text)
        self.assertIn('unverified: [tr("待验证", "Verify first")', text)
        self.assertRegex(text, r"usable\s*=\s*[^;]*unverified")
        self.assertRegex(text, r"usable\s*=\s*[^;]*error")
        self.assertEqual(len(re.findall(r'agent\.state === "login" \? official\(', text)), 1)

    def test_claude_settings_dialog_explains_scope_hooks_and_reconfirmation(self):
        text = (WEB / "connect.js").read_text("utf-8")
        for zh, en in [
            ("配置来源：隔离（默认）", "Settings source: isolated (default)"),
            ("配置来源：仅用户配置", "Settings source: user only"),
            ("更改配置来源", "Change settings source"),
            ("Claude 配置来源", "Claude settings source"),
            ("隔离（默认）", "Isolated (default)"),
            ("不加载用户、项目或本地设置。已有环境变量仍可能生效。",
             "Skips user, project and local settings. Existing environment variables may still apply."),
            ("仅用户配置", "User settings only"),
            ("只加载你的用户级设置（~/.claude/settings.json）；不加载项目或本地 .claude 配置，也不会自动扩展。",
             "Loads only your user-level settings (~/.claude/settings.json); project and local .claude configuration stay off."),
            ("提醒：用户配置可能包含 Hooks，它们会在 Claude 运行时执行命令。只选择你信任的配置。",
             "Warning: user settings may contain Hooks that run commands when Claude runs. Only use settings you trust."),
            ("切换后旧命令确认和试问失效；需要重新扫描、确认新命令并试问成功后再启用。",
             "Switching invalidates previous command approval and trial; scan again, confirm the new command, and pass a new trial before enabling."),
            ("确认更改", "Apply change"),
        ]:
            with self.subTest(zh):
                self.assertIn(f'tr("{zh}", "{en}")', text)
        self.assertRegex(text, r'agent\.settings_mode\s*\?\s*`<p[^`]*data-agent-action="settings"')
        self.assertIn('name="settingsMode" value="isolated"', text)
        self.assertIn('name="settingsMode" value="user"', text)
        self.assertRegex(text, r'agent\.settings_mode === "isolated" \? "checked"')
        self.assertRegex(text, r'agent\.settings_mode === "user" \? "checked"')
        self.assertIn("box.returnValue === \"ok\"", text)
        self.assertIn("chosen !== agent.settings_mode ? chosen : null", text)
        self.assertIn("api(`agents/${agent.id}/settings`, { settings_mode: mode })", text)
        self.assertIn("delete tried[agent.id]", text)
        self.assertIn('data-agent-action="settings"', text)

    def test_every_call_of_the_page_has_a_route(self):
        routes = [(verb, re.compile(pattern)) for module in server.MODULES for verb, pattern, _ in module.ROUTES]
        for verb, path in [
            ("GET", "agents"), ("POST", "agents"), ("POST", "agents/scan"), ("POST", "agents/codex/try"),
            ("POST", "agents/codex/enable"), ("POST", "agents/claude-code/settings"),
            ("POST", "agents/codex/delete"), ("GET", "agents/codex/export"),
            ("GET", "discussions"), ("POST", "discussions"), ("GET", "discussions/1"), ("POST", "discussions/1/follow-up"),
            ("POST", "discussions/1/stop"), ("POST", "discussions/1/resume"), ("POST", "discussions/1/skip"),
            ("GET", "plans"), ("POST", "plans"), ("GET", "plans/1"), ("POST", "plans/1/start"), ("POST", "plans/1/stop"),
            ("POST", "plans/1/cards/1"), ("POST", "plans/1/cards/1/retry"), ("GET", "plans/1/cards/1/files/a.txt"),
            ("GET", "memory"), ("POST", "memory"), ("POST", "memory/1"), ("POST", "memory/1/delete"),
        ]:
            self.assertTrue(any(kind == verb and pattern.fullmatch("/api/" + path) for kind, pattern in routes), path)


if __name__ == "__main__":
    unittest.main()
