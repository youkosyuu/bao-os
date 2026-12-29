import json
from pathlib import Path
import re
import unittest

from bao_os.adapters import validate_adapter
from bao_os.runner import parse_answer

ROOT = Path(__file__).resolve().parent.parent


class DocsTest(unittest.TestCase):
    """The examples and links the documents point to must match the code."""

    def test_example_connection_files_import(self):
        for path in sorted((ROOT / "docs" / "examples").glob("*.json")):
            with self.subTest(path.name):
                data = json.loads(path.read_text(encoding="utf-8"))
                self.assertEqual(set(data), {"id", "adapter"})
                self.assertRegex(data["id"], r"^[a-z][a-z0-9_-]{0,47}$")
                self.assertEqual(data["id"], path.stem)
                validate_adapter(data["adapter"])

    def test_jsonl_example_reads_as_documented(self):
        output = {"mode": "jsonl", "field": "message.text"}
        stdout = '{"message":{"text":"Hel"}}\n{"type":"progress"}\n\n{"message":{"text":"lo"}}\n'
        self.assertEqual(parse_answer(stdout, output), "Hello")

    def test_documented_mistakes_are_rejected(self):
        base = json.loads((ROOT / "docs" / "examples" / "my-ai.json").read_text(encoding="utf-8"))["adapter"]
        for change in ({"run": ["{prompt}"]}, {"run": ["my-ai", "--q={prompt}"]},
                       {"run": ["my-ai", "{prompt}", "{prompt}"]}, {"input": "stdin"},
                       {"login_check": ["my-ai", "{prompt}"]},
                       {"capabilities": {"chat": True, "edit_files": True, "web": False, "draw": False}},
                       {"install_url": None}, {"install_url": "http://example.com"},
                       {"output": {"mode": "text", "field": "answer"}}, {"locations": ["bin/my-ai"]},
                       {"tested": {"date": "2026-12-29"}}, {"extra": 1}):
            with self.subTest(change), self.assertRaises(ValueError):
                validate_adapter({**base, **change})

    def test_local_links_exist(self):
        for document in [ROOT / name for name in ("README.md", "README.en.md", "CONTRIBUTING.md", "SECURITY.md")] + sorted(
                (ROOT / "docs").glob("*.md")):
            for target in re.findall(r"\]\(([^)#:]+)\)", document.read_text(encoding="utf-8")):
                with self.subTest(document=document.name, target=target):
                    self.assertTrue((document.parent / target).exists())


if __name__ == "__main__":
    unittest.main()
