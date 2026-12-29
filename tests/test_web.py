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

    def test_every_call_of_the_page_has_a_route(self):
        routes = [(verb, re.compile(pattern)) for module in server.MODULES for verb, pattern, _ in module.ROUTES]
        for verb, path in [
            ("GET", "agents"), ("POST", "agents"), ("POST", "agents/scan"), ("POST", "agents/codex/try"),
            ("POST", "agents/codex/enable"), ("POST", "agents/codex/delete"), ("GET", "agents/codex/export"),
            ("GET", "discussions"), ("POST", "discussions"), ("GET", "discussions/1"), ("POST", "discussions/1/follow-up"),
            ("POST", "discussions/1/stop"), ("POST", "discussions/1/resume"), ("POST", "discussions/1/skip"),
            ("GET", "plans"), ("POST", "plans"), ("GET", "plans/1"), ("POST", "plans/1/start"), ("POST", "plans/1/stop"),
            ("POST", "plans/1/cards/1"), ("POST", "plans/1/cards/1/retry"), ("GET", "plans/1/cards/1/files/a.txt"),
            ("GET", "memory"), ("POST", "memory"), ("POST", "memory/1"), ("POST", "memory/1/delete"),
        ]:
            self.assertTrue(any(kind == verb and pattern.fullmatch("/api/" + path) for kind, pattern in routes), path)


if __name__ == "__main__":
    unittest.main()
