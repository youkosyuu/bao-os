import json
import os
import re
import tempfile
import threading
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from bao_os import connect, discuss, memory, server, work
from bao_os.store import Store

ROOT = Path(__file__).resolve().parents[1]


class ForeignKeyStore(Store):
    def connect(self):
        db = super().connect()
        db.execute("PRAGMA foreign_keys = ON")
        return db


class DemoApplication:
    def __init__(self, directory):
        self.data_dir = Path(directory)
        self.store = ForeignKeyStore(self.data_dir / "runs.sqlite3", [
            "CREATE TABLE discussion (id INTEGER PRIMARY KEY);", work.SCHEMA, memory.SCHEMA,
        ])
        with closing(self.store.connect()) as db, db:
            db.execute("INSERT INTO discussion(id) VALUES (7)")
        self.stopping = threading.Event()
        self.jobs = []
        self.calls = []
        self.adapters = {"demo_a": {"chat", "edit_files"}, "demo_b": {"chat", "edit_files"},
                         "demo_chat": {"chat"}}
        self.remaining = {}
        self.verdicts = []
        self.cards = [
            dict(title="第一件", instructions="写第一件", criteria="有文件", needs=["edit_files"]),
            dict(title="第二件", instructions="写第二件", criteria="有文件",
                 needs=["edit_files"], depends=[1]),
        ]

    def spawn(self, target, *args):
        self.jobs.append((target, args))

    def drain(self):
        while self.jobs:
            target, args = self.jobs.pop(0)
            target(*args)

    def ask(self, agent_id, prompt, *, cwd, edit=False):
        self.calls.append((agent_id, prompt, cwd))
        if "只规划" in prompt:
            answer = json.dumps({"title": "演示计划", "cards": self.cards})
        elif "复核分工卡" in prompt:
            if not (cwd / "成品.txt").is_file():
                raise ValueError("未找到成品")
            verdict = self.verdicts.pop(0) if self.verdicts else "accepted"
            answer = json.dumps({"verdict": verdict, "reason": "演示复核"})
        else:
            if not edit:
                raise ValueError("执行写文件卡需要编辑模式")
            (cwd / "成品.txt").write_text(agent_id, encoding="utf-8")
            answer = "已写成品"
        return {"status": "ok", "answer": answer}


class WorkTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR"))
        self.addCleanup(temporary.cleanup)
        self.app = DemoApplication(temporary.name)
        mocked = (
            patch.object(connect, "enabled", self.enabled, create=True),
            patch.object(connect, "quota", self.quota, create=True),
            patch.object(discuss, "get_discussion", return_value={"title": "演示议题"}),
            patch.object(discuss, "conclusion", lambda app, key: f"讨论 {key} 的结论", create=True),
        )
        for fixture in mocked:
            fixture.start()
            self.addCleanup(fixture.stop)

    @staticmethod
    def enabled(app, capability):
        return [key for key, capabilities in app.adapters.items() if capability in capabilities]

    @staticmethod
    def quota(app, key):
        return {"remaining": app.remaining.get(key), "resets_at": None}

    def route(self, verb, path, body=None):
        for method, pattern, handler in work.ROUTES:
            match = re.fullmatch(pattern, path)
            if method == verb and match:
                return handler(self.app, match, body)
        self.fail(path)

    def draft(self, *, request="任务", discussion_id=None):
        body = {"request": request} if discussion_id is None else {"discussion_id": discussion_id}
        status, result = self.route("POST", "/api/plans", body)
        self.assertEqual(status, 202)
        self.app.drain()
        return result["id"]

    def test_confirmation_dependencies_rotation_and_download(self):
        memory.add(self.app, "共用资料", "user")
        plan_id = self.draft(discussion_id=7)
        plan = work.get_plan(self.app, plan_id)
        self.assertEqual((plan["status"], plan["request"]), ("draft", "讨论 7 的结论"))
        self.assertEqual(len(self.app.calls), 1)
        self.assertFalse((self.app.data_dir / "work").exists())
        self.route("POST", f"/api/plans/{plan_id}/cards/2", {"title": "改后的卡片"})
        self.route("POST", f"/api/plans/{plan_id}/start", {})
        with self.assertRaises(ValueError):
            work.start_plan(self.app, plan_id)
        self.app.drain()
        plan = work.get_plan(self.app, plan_id)
        self.assertEqual(plan["status"], "done")
        first, second = plan["cards"]
        self.assertEqual(second["title"], "改后的卡片")
        self.assertEqual([first["agent_id"], second["agent_id"]], ["demo_a", "demo_b"])
        for card in (first, second):
            self.assertNotEqual(card["agent_id"], card["reviewer_id"])
            self.assertEqual(card["result"]["quota_remaining"], "不清楚")
            self.assertEqual(card["files"], ["成品.txt"])
        for _, prompt, _ in self.app.calls:
            self.assertIn("共用资料", prompt)
        folders = [call[2] for call in self.app.calls[1:]]
        self.assertEqual([folder.name for folder in folders], ["1", "1", "2", "2"])
        url = f"/api/plans/{plan_id}/cards/1/files/"
        status, file = self.route("GET", url + "%E6%88%90%E5%93%81.txt")
        self.assertEqual((status, file.name, file.data), (200, "成品.txt", b"demo_a"))
        try:
            (folders[0] / "外部链接").symlink_to(self.app.data_dir / "runs.sqlite3")
        except OSError:
            pass  # Windows lets only some accounts create links; the paths below must fail either way.
        self.assertEqual(work.get_plan(self.app, plan_id)["cards"][0]["files"], ["成品.txt"])
        for path in ("%2e%2e/2/成品.txt", "外部链接"):
            with self.assertRaises(FileNotFoundError):
                self.route("GET", url + path)

    def test_invalid_draft_is_retried_once(self):
        wrapped = "分工如下：\n" + json.dumps({"cards": self.app.cards})
        for answers, expected in [
            (["没有 JSON", wrapped], "draft"),
            (["没有 JSON", "{}"], "error"),
        ]:
            with self.subTest(expected=expected), patch.object(
                self.app, "ask", side_effect=[{"status": "ok", "answer": answer} for answer in answers],
            ) as ask:
                plan_id = self.draft(request="第一行\n不进标题")
                plan = work.get_plan(self.app, plan_id)
                self.assertEqual((plan["title"], plan["status"]), ("第一行", expected))
                self.assertEqual(ask.call_count, 2)
                if expected == "error":
                    self.assertEqual(plan["note"], "AI 没有返回有效的分工卡。")
                    self.assertEqual(plan["cards"], [])

    def test_demo_steps_aside_for_a_real_ai(self):
        app = self.app
        app.adapters.update(echo={"chat", "edit_files"}, organize={"chat", "edit_files"})
        self.assertEqual(set(work._quotas(app, ["chat"])), {"demo_a", "demo_b", "demo_chat"})
        for name in ("demo_a", "demo_b", "demo_chat"):
            app.adapters.pop(name)
        self.assertEqual(set(work._quotas(app, ["edit_files"])), {"echo", "organize"})

    def test_quota_filter_and_single_reviewer_notice(self):
        self.app.adapters.pop("demo_chat")
        self.app.remaining.update(demo_a=0, demo_b=60)
        plan_id = self.draft()
        work.start_plan(self.app, plan_id)
        self.app.drain()
        card = work.get_plan(self.app, plan_id)["cards"][0]
        self.assertEqual((card["agent_id"], card["reviewer_id"]), ("demo_b", "demo_b"))
        self.assertEqual(card["review"]["note"], "没有第二家检查")
        self.assertEqual(card["result"]["quota_remaining"], 60)

    def test_review_inside_a_sentence_and_empty_work(self):
        said = '里面有 {"a": 1}，我看过了。\n```json\n{"verdict": "rejected", "reason": "缺文件"}\n```\n以上。'
        self.assertEqual(work._parse_review(said), ("rejected", "缺文件"))
        for useless in ("没问题", '{"verdict": "ok"}', '{"verdict": "accepted"}', None):
            with self.assertRaises(ValueError):
                work._parse_review(useless)
        plan_id = self.draft()
        work.start_plan(self.app, plan_id)
        with patch.object(self.app, "ask", lambda *args, **options: {"status": "ok", "answer": ""}):
            self.app.drain()
        card = work.get_plan(self.app, plan_id)["cards"][0]
        self.assertEqual((card["status"], card["result"]["error"], card["review"]),
                         ("failed", "没有收到有效答复", None))

    def test_rejection_limit_and_explicit_retry(self):
        self.app.remaining.update(demo_a=20, demo_b=80, demo_chat=100)
        self.app.verdicts = ["rejected", "rejected"]
        plan_id = self.draft()
        work.start_plan(self.app, plan_id)
        self.app.drain()
        plan = work.get_plan(self.app, plan_id)
        first, second = plan["cards"]
        self.assertEqual(plan["status"], "error")
        self.assertEqual((first["status"], first["attempt"], second["status"]), ("failed", 2, "waiting"))
        self.assertEqual((first["agent_id"], first["reviewer_id"]), ("demo_b", "demo_chat"))
        self.assertIn("演示复核", self.app.calls[3][1])
        with closing(self.app.store.connect()) as db:
            self.assertEqual([tuple(row) for row in db.execute(
                "SELECT attempt, verdict FROM card_review ORDER BY attempt"
            )], [(1, "rejected"), (2, "rejected")])
        work.retry_card(self.app, plan_id, 1)
        self.app.drain()
        self.assertEqual(work.get_plan(self.app, plan_id)["status"], "done")

    def test_restart_marks_claim_failed_and_runs_independent_card(self):
        self.app.cards[1]["depends"] = []
        plan_id = self.draft()
        work.start_plan(self.app, plan_id)
        _, _, _, _, run_id, _ = work._claim(self.app, plan_id)
        self.app.jobs.clear()
        work.resume(self.app)
        self.app.drain()
        plan = work.get_plan(self.app, plan_id)
        self.assertEqual([card["status"] for card in plan["cards"]], ["failed", "done"])
        self.assertEqual(self.app.store.get_run(run_id)["status"], "error")

    def test_timeout_failure_is_not_retried_or_reassigned(self):
        plan_id = self.draft()
        calls = []

        def failing(agent_id, prompt, *, cwd, edit=False):
            calls.append(agent_id)
            return {"status": "timeout", "answer": None, "stdout": "", "stderr": "",
                    "returncode": None, "error": None, "error_code": "REQUEST_TIMEOUT"}

        self.app.ask = failing
        work.start_plan(self.app, plan_id)
        self.app.drain()
        plan = work.get_plan(self.app, plan_id)
        self.assertEqual(plan["status"], "error")
        self.assertEqual(len(calls), 1)
        self.assertEqual(plan["cards"][0]["status"], "failed")

    def test_stop_prevents_dispatch_and_start_resumes(self):
        plan_id = self.draft()
        work.start_plan(self.app, plan_id)
        _, stopped = self.route("POST", f"/api/plans/{plan_id}/stop", {})
        self.assertEqual(stopped["status"], "stopped")
        self.app.drain()
        self.assertEqual(len(self.app.calls), 1)
        work.start_plan(self.app, plan_id)
        self.app.drain()
        self.assertEqual(work.get_plan(self.app, plan_id)["status"], "done")


class AuthCandidateIntegrationTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR"))
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        good = root / "good_tool.py"
        good.write_text(
            "import json, sys\n"
            "prompt = sys.stdin.read()\n"
            "if '只规划' in prompt:\n"
            "    print(json.dumps({'title': '真实计划', 'cards': [{'title': '写文件',"
            " 'instructions': '写成品', 'criteria': '有成品', 'needs': ['chat'], 'depends': []}]}))\n"
            "elif '复核分工卡' in prompt:\n"
            "    print(json.dumps({'verdict': 'accepted', 'reason': '通过'}))\n"
            "else:\n"
            "    print('好的')\n",
            encoding="utf-8",
        )
        bad = root / "bad_tool.py"
        bad.write_text("import sys\nsys.stderr.write('Not logged in · Please run /login\\n')\nsys.exit(1)\n",
                       encoding="utf-8")
        self.app = server.Application(ROOT, root / "bao.sqlite3")
        self.addCleanup(self.app.close)
        base = {"name": "Good Tool", "detect": ["@python", "-c", "pass"],
                "login_check": ["@python", "-c", "pass"], "run": ["@python", str(good)],
                "input": "stdin", "output": {"mode": "text"},
                "capabilities": {"chat": True, "edit_files": False, "web": False, "draw": False},
                "install_url": None, "login_url": None}
        self.app.adapters.update(
            good_tool=dict(base, name="Good Tool"),
            bad_tool=dict(base, name="Bad Tool", run=["@python", str(bad)]),
        )
        self.app.builtins = self.app.builtins | {"good_tool", "bad_tool"}
        self.assertEqual(self.route("POST", "/api/agents/scan", {})[0], 200)
        for key in ("good_tool", "bad_tool"):
            status, enabled = self.route("POST", f"/api/agents/{key}/enable",
                                         {"enabled": True, "command": self.app.adapters[key]["run"]})
            self.assertEqual((status, enabled["enabled"]), (200, True))
        self.assertEqual(self.app.ask("bad_tool", "hello")["status"], "error")

    def route(self, verb, path, body=None):
        for method, pattern, handler in connect.ROUTES:
            match = re.fullmatch(pattern, path)
            if method == verb and match:
                return handler(self.app, match, body)
        self.fail(path)

    def test_auth_failed_tool_is_left_out_of_roundtable_and_work_candidates(self):
        agents = {item["id"]: item for item in self.route("GET", "/api/agents")[1]["agents"]}
        item = agents["bad_tool"]
        self.assertEqual((item["state"], item["error_code"], item["enabled"], item["approved"]),
                         ("login", "AUTH_REQUIRED", True, True))
        self.assertIn("good_tool", connect.enabled(self.app, "chat"))
        self.assertNotIn("bad_tool", connect.enabled(self.app, "chat"))
        with self.assertRaises(ValueError):
            discuss.start_discussion(self.app, "问题", ["bad_tool"])
        self.assertIsInstance(discuss.start_discussion(self.app, "问题", ["good_tool"]), int)

        plan_id = work.plan_cards(self.app, request="做一件小事")
        deadline = time.time() + 20
        while time.time() < deadline:
            plan = work.get_plan(self.app, plan_id)
            if plan["status"] != "planning":
                break
            time.sleep(0.05)
        self.assertEqual(plan["status"], "draft")
        self.assertEqual([card["title"] for card in plan["cards"]], ["写文件"])
        work.start_plan(self.app, plan_id)
        deadline = time.time() + 20
        while time.time() < deadline:
            plan = work.get_plan(self.app, plan_id)
            if plan["status"] != "running":
                break
            time.sleep(0.05)
        self.assertEqual(plan["status"], "done")
        card = plan["cards"][0]
        self.assertEqual((card["agent_id"], card["reviewer_id"], card["status"]),
                         ("good_tool", "good_tool", "done"))
        self.assertEqual(card["review"]["verdict"], "accepted")
        agents = {entry["id"]: entry for entry in self.route("GET", "/api/agents")[1]["agents"]}
        self.assertEqual((agents["bad_tool"]["state"], agents["bad_tool"]["error_code"]),
                         ("login", "AUTH_REQUIRED"))
