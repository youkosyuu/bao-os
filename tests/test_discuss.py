from contextlib import closing, redirect_stdout
from io import StringIO
from pathlib import Path
import re
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from bao_os import connect, demo, discuss, memory, runner, server


ROOT = Path(__file__).resolve().parents[1]


class DiscussionTests(unittest.TestCase):
    def manage(self, context):
        value = context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)
        return value

    def setUp(self):
        directory = self.manage(tempfile.TemporaryDirectory())
        self.db_path = Path(directory) / "test.sqlite3"
        self.calls = []
        self.app = self.open_app()

    def open_app(self):
        app = server.Application(ROOT, self.db_path)
        self.addCleanup(app.close)
        return app

    def demo(self, agent, prompt, *, cancel):
        self.calls.append((agent, prompt))
        return {"status": "ok", "answer": f"{agent} 的演示答复"}

    def use_demo(self, ask=None):
        return self.manage(patch.object(server.Application, "ask", side_effect=ask or self.demo))

    def route(self, method, path, body=None):
        for verb, pattern, handler in discuss.ROUTES:
            match = re.fullmatch(pattern, "/api/discussions" + path)
            if verb == method and match:
                return handler(self.app, match, body)
        self.fail(f"未登记路由 {method} {path}")

    def wait_for(self, discussion_id, status):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            current = discuss.get_discussion(self.app, discussion_id)
            if current["status"] == status:
                return current
            time.sleep(0.01)
        self.fail(f"未进入 {status}，当前为 {current}")

    def test_builtin_demo_answers_without_subprocess(self):
        def ask(agent, prompt, *, cancel):
            output = StringIO()
            with patch("sys.argv", ["demo", agent, prompt]), patch("sys.stdin", StringIO(prompt)):
                with redirect_stdout(output):
                    demo.main()
            answer = runner.parse_answer(output.getvalue(), self.app.adapters[agent]["output"])
            return {"status": "ok", "answer": answer}

        self.use_demo(ask)
        discussion_id = discuss.start_discussion(self.app, "演示接入", ["echo", "organize"])
        current = self.wait_for(discussion_id, "done")
        self.assertTrue(all(row["status"] == "ok" for row in current["turns"]))
        self.assertIn("验收标准", discuss.conclusion(self.app, discussion_id))

    def test_phases_and_follow_up(self):
        self.use_demo()
        self.manage(patch.object(memory, "context", return_value="演示记忆", create=True))
        status, data = self.route("POST", "", {"question": "首轮问题", "agents": ["echo", "organize"]})
        self.assertEqual(status, 202)
        discussion_id = data["id"]
        current = self.wait_for(discussion_id, "done")
        self.assertEqual([row["phase"] for row in current["turns"]],
                         ["question", "answer", "answer", "critique", "critique", "conclusion"])
        self.assertTrue(all(row["status"] == "ok" for row in current["turns"]))
        self.assertEqual([agent for agent, _ in self.calls],
                         ["echo", "organize", "echo", "organize", "echo"])
        self.assertTrue(all("演示记忆" in prompt for _, prompt in self.calls))
        self.assertNotIn("演示答复", self.calls[1][1])
        self.assertIn("列表演示 的回答", self.calls[2][1])
        self.assertIn("回声演示 的回答", self.calls[3][1])
        self.assertIn("列表演示 的互评", self.calls[4][1])
        self.assertEqual(discuss.conclusion(self.app, discussion_id), "echo 的演示答复")
        for row in current["turns"][1:]:
            self.assertEqual(self.app.store.get_run(row["run_id"])["status"], "ok")

        status, _ = self.route("POST", f"/{discussion_id}/follow-up", {"question": "再问一次"})
        self.assertEqual(status, 202)
        current = self.wait_for(discussion_id, "done")
        self.assertEqual([row["round"] for row in current["turns"]], [1] * 6 + [2] * 6)
        self.assertIn("上一轮结论\necho", self.calls[5][1])
        _, listing = self.route("GET", "")
        self.assertNotIn("turns", listing["discussions"][0])

    def block_demo_at(self, stage):
        started = threading.Event()

        def run(adapter, operation="run", *, prompt, cwd, timeout, cancel, env=None, command=None):
            if stage in prompt and not started.is_set():
                started.set()
                deadline = time.monotonic() + 5
                while not cancel.is_set() and time.monotonic() < deadline:
                    time.sleep(0.01)
                if not cancel.is_set():
                    return {"status": "error", "error": "测试未收到取消"}
                return {"status": "cancelled", "error": None}
            self.calls.append(prompt)
            return {"status": "ok", "answer": "演示答复"}

        self.manage(patch.object(connect, "run_agent", side_effect=run))
        return started

    def assert_cancelled_turn(self, current, index, run_id):
        turn = current["turns"][index]
        self.assertEqual((turn["status"], turn["text"], turn["error"]), ("waiting", None, None))
        self.assertEqual(turn["run_id"], run_id)
        self.assertEqual(self.app.store.get_run(run_id)["status"], "cancelled")

    def test_stop_during_answer_and_resume(self):
        started = self.block_demo_at("请独立回答")
        discussion_id = discuss.start_discussion(self.app, "暂停测试", ["echo", "organize"])
        self.assertTrue(started.wait(5))
        path = f"/{discussion_id}"
        self.assertEqual(self.route("POST", path + "/follow-up", {"question": "追问"})[0], 409)
        _, stopped = self.route("POST", path + "/stop", {})
        self.assertEqual(stopped["status"], "stopped")
        run_id = stopped["turns"][1]["run_id"]
        self.wait_for_turn(discussion_id, 1, "waiting")
        self.assert_cancelled_turn(discuss.get_discussion(self.app, discussion_id), 1, run_id)
        self.route("POST", path + "/resume", {})
        current = self.wait_for(discussion_id, "done")
        self.assertTrue(all(row["status"] == "ok" for row in current["turns"]))
        self.assertNotEqual(current["turns"][1]["run_id"], run_id)
        self.assertEqual(len(self.calls), 5)

    def wait_for_turn(self, discussion_id, index, status):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            current = discuss.get_discussion(self.app, discussion_id)
            if current["turns"][index]["status"] == status:
                return
            time.sleep(0.01)
        self.fail(f"阶段未进入 {status}，当前为 {current}")

    def test_stop_during_conclusion_and_resume(self):
        started = self.block_demo_at("形成结论")
        discussion_id = discuss.start_discussion(self.app, "暂停结论", ["echo"])
        self.assertTrue(started.wait(5))
        path = f"/{discussion_id}"
        _, stopped = self.route("POST", path + "/stop", {})
        run_id = stopped["turns"][-1]["run_id"]
        # 立即续跑，允许取消结果在续跑请求之后写回。
        self.route("POST", path + "/resume", {})
        current = self.wait_for(discussion_id, "done")
        self.assertEqual(self.app.store.get_run(run_id)["status"], "cancelled")
        self.assertEqual(current["turns"][:-1], stopped["turns"][:-1])
        self.assertNotEqual(current["turns"][-1]["run_id"], run_id)
        self.assertEqual(len(self.calls), 2)

    def test_follow_up_after_stop_skips_remaining_turns(self):
        started = self.block_demo_at("请独立回答")
        discussion_id = discuss.start_discussion(self.app, "停止后追问", ["echo", "organize"])
        self.assertTrue(started.wait(5))
        path = f"/{discussion_id}"
        self.route("POST", path + "/stop", {})
        self.wait_for_turn(discussion_id, 1, "waiting")
        self.assertEqual(self.route("POST", path + "/follow-up", {"question": "追问"})[0], 202)
        current = self.wait_for(discussion_id, "done")
        self.assertEqual([row["status"] for row in current["turns"][:3]], ["ok", "skipped", "skipped"])
        self.assertTrue(all(row["status"] == "ok" for row in current["turns"][3:]))

    def test_close_during_conclusion_and_reopen(self):
        started = self.block_demo_at("形成结论")
        discussion_id = discuss.start_discussion(self.app, "关闭后恢复", ["echo", "organize"])
        self.assertTrue(started.wait(5))
        before_close = discuss.get_discussion(self.app, discussion_id)
        run_id = before_close["turns"][-1]["run_id"]
        self.app.close()
        closed = discuss.get_discussion(self.app, discussion_id)
        self.assertEqual(closed["status"], "running")
        self.assert_cancelled_turn(closed, -1, run_id)
        self.app = self.open_app()
        current = self.wait_for(discussion_id, "done")
        self.assertEqual(current["turns"][:-1], before_close["turns"][:-1])
        self.assertNotEqual(current["turns"][-1]["run_id"], run_id)
        self.assertEqual(len(self.calls), 5)

    def test_restart_preserves_completed_turns_and_retries_interrupted_run(self):
        self.use_demo()
        for completed in (1, 4):
            with self.subTest(completed=completed):
                cancel = threading.Event()
                with patch.object(self.app, "spawn", return_value=None):
                    discussion_id = discuss.start_discussion(self.app, "重启测试", ["echo", "organize"])
                self.calls.clear()
                for _ in range(completed):
                    claimed = discuss._claim(self.app, discussion_id, cancel)
                    discuss._execute(self.app, *claimed, cancel)
                _, _, interrupted, _ = discuss._claim(self.app, discussion_id, cancel)
                run_id = self.app.store.create_run(interrupted["agent_id"], "已发出的调用")
                with closing(self.app.store.connect()) as db, db:
                    db.execute("UPDATE turn SET run_id = ? WHERE id = ?", (run_id, interrupted["id"]))
                before_restart = discuss.get_discussion(self.app, discussion_id)
                self.app.close()

                self.calls.clear()
                self.app = self.open_app()
                current = self.wait_for(discussion_id, "done")
                self.assertEqual(current["turns"][:completed + 1],
                                 before_restart["turns"][:completed + 1])
                self.assertTrue(all(row["status"] == "ok" for row in current["turns"]))
                self.assertEqual(self.app.store.get_run(run_id)["status"], "error")
                self.assertNotEqual(current["turns"][completed + 1]["run_id"], run_id)
                self.assertEqual(len(self.calls), 5 - completed)
                self.assertIn("回声演示 的回答", self.calls[-1][1])

    def test_preflight_quota_wait_survives_restart_and_can_skip(self):
        self.use_demo()
        self.manage(patch.object(connect, "quota", create=True, side_effect=lambda app, agent: {
            "remaining": 0 if agent == "echo" else None, "resets_at": "2030-01-01"
        }))
        discussion_id = discuss.start_discussion(self.app, "额度测试", ["echo", "organize"])
        current = self.wait_for(discussion_id, "waiting")
        self.assertIn("2030-01-01", current["note"])
        self.assertFalse(self.calls)
        self.app.close()
        self.app = self.open_app()
        self.assertEqual(discuss.get_discussion(self.app, discussion_id)["status"], "waiting")
        self.assertEqual(self.route("POST", f"/{discussion_id}/skip", {"agent_id": "echo"})[0], 200)
        current = self.wait_for(discussion_id, "done")
        self.assertEqual(current["turns"][1]["status"], "skipped")
        self.assertEqual([agent for agent, _ in self.calls], ["organize", "organize"])

    def test_runtime_quota_wait_then_resume_single_agent(self):
        ask = self.use_demo()
        ask.side_effect = [{"status": "error", "error": "out of quota"},
                           {"status": "ok", "answer": "独立回答"},
                           {"status": "ok", "answer": "最终结论"}]
        self.manage(patch.object(connect, "exhausted", create=True,
                                       side_effect=lambda result: result.get("error") == "out of quota"))
        discussion_id = discuss.start_discussion(self.app, "额度恢复测试", ["echo"])
        current = self.wait_for(discussion_id, "waiting")
        original_run = current["turns"][1]["run_id"]
        self.assertEqual(self.app.store.get_run(original_run)["status"], "error")
        self.route("POST", f"/{discussion_id}/resume", {})
        current = self.wait_for(discussion_id, "done")
        self.assertEqual([row["phase"] for row in current["turns"]], ["question", "answer", "conclusion"])
        self.assertNotEqual(current["turns"][1]["run_id"], original_run)
        self.assertEqual(ask.call_count, 3)
