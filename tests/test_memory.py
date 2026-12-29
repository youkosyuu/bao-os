import os
import re
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from bao_os import memory
from bao_os.store import Store


class MemoryTests(unittest.TestCase):
    def test_shared_context_and_routes(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as directory:
            app = SimpleNamespace(store=Store(Path(directory) / "runs.sqlite3", [memory.SCHEMA]))

            def call(method, path, body=None):
                for verb, pattern, handler in memory.ROUTES:
                    match = re.fullmatch(pattern, path)
                    if verb == method and match:
                        return handler(app, match, body)
                self.fail(path)

            status, user = call("POST", "/api/memory", {"text": "用户记忆"})
            self.assertEqual((status, user["source"]), (201, "user"))
            original = memory.add(app, "演示记忆", "demo")
            url = f"/api/memory/{original['id']}"
            status, edited = call("POST", url, {"text": "已修改"})
            self.assertEqual((status, edited["source"]), (200, "demo"))
            self.assertEqual(edited["created_at"], original["created_at"])
            self.assertEqual(memory.context(app), "已修改\n用户记忆")
            self.assertEqual(memory.context(app, 5), "已修改\n用")
            self.assertEqual(call("GET", "/api/memory")[1]["items"], [edited, user])
            with self.assertRaises(ValueError):
                call("POST", url, {"text": " "})
            self.assertEqual(call("POST", url + "/delete", {}), (200, {"ok": True}))
            self.assertEqual(memory.context(app), "用户记忆")
            with self.assertRaises(KeyError):
                call("POST", url + "/delete", {})
