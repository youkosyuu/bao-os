import os
import tempfile
import time
import unittest
from contextlib import closing, contextmanager
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote

from bao_os import demo, server
from bao_os.adapters import load_adapters
from bao_os.runner import run_agent

ROOT = Path(__file__).resolve().parents[1]


@contextmanager
def moved(folder):
    before = os.getcwd()
    os.chdir(folder)
    try:
        yield
    finally:
        os.chdir(before)


class DemoFlowTests(unittest.TestCase):
    def test_question_to_download_with_shared_memory(self):
        with tempfile.TemporaryDirectory() as directory:
            app = server.Application(ROOT, Path(directory) / "runs.sqlite3")
            try:
                self.exercise_flow(app)
            finally:
                app.close()

    def test_demo_answers_in_the_language_of_the_question(self):
        ask = "请独立回答，……\n\n中文记忆\n\n本轮问题\n"
        self.assertTrue(demo.reply("echo", ask + "Plan a picnic\n\nfor four", False).startswith("(Demo answer"))
        self.assertTrue(demo.reply("echo", ask + "安排 picnic", False).startswith("（示范回答"))
        review = "请指出以下回答……\n\n本轮问题\nPlan a picnic\n\n回声演示 的回答\n(Demo answer) 好"
        self.assertTrue(demo.reply("echo", review, False).startswith("(Demo review)"))
        plan = demo.reply("echo", "把以下请求拆成分工卡……\n\n中文记忆\n\nPlan a picnic", False)
        self.assertIn("Make the delivery list", plan)
        with tempfile.TemporaryDirectory() as folder, moved(folder):
            wrote = demo.reply("echo", "执行分工卡「Make the delivery list」。\n\n中文", True)
            self.assertEqual(wrote, "Wrote delivery-list.txt.")
            check = "复核分工卡「Make the delivery list」。\n\n中文\n" + repr(wrote)
            self.assertIn("accepted", demo.reply("organize", check, False))
            Path("delivery-list.txt").write_text("Scope: x", encoding="utf-8")
            self.assertIn("rejected", demo.reply("organize", check, False))

    def test_files_in_a_card_folder_never_run(self):
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "json.py").write_text("open('ran', 'w')", encoding="utf-8")
            for name in ("echo", "organize"):
                adapter = load_adapters(ROOT / "agents")[name]
                for operation in ("run", "run_edit"):
                    result = run_agent(adapter, operation, prompt="你好", cwd=folder)
                    self.assertEqual(result["status"], "ok", result)
            self.assertFalse(Path(folder, "ran").exists())

    def exercise_flow(self, app):
        def route(method, path, body=None, *, expected=200):
            replies = []
            handler = SimpleNamespace(
                server=SimpleNamespace(app=app),
                send_json=lambda status, payload: replies.append((status, payload)),
                send_body=lambda status, data, mime, name: replies.append((status, (name, data))),
            )
            self.assertTrue(server.Handler.module_route(handler, method, "/api/" + path, body))
            status, payload = replies[0]
            self.assertEqual(status, expected, payload)
            return payload

        def settled(path, active):
            deadline = time.monotonic() + 10
            while True:
                item = route("GET", path)
                if item["status"] not in active:
                    return item
                self.assertLess(time.monotonic(), deadline, item)
                time.sleep(0.02)

        entry = route("POST", "memory", {"text": "初版记忆"}, expected=201)
        question = "制作交付清单" * 10
        talk = route("POST", "discussions", {
            "question": question + "\n先讨论怎么验收。",
            "agents": ["echo", "organize"],
        }, expected=202)
        discussion = settled(f"discussions/{talk['id']}", {"running"})
        self.assertEqual(discussion["title"], question[:39] + "…")
        self.assertEqual(discussion["status"], "done", discussion)
        self.assertEqual([turn["phase"] for turn in discussion["turns"]],
                         ["question", "answer", "answer", "critique", "critique", "conclusion"])
        self.assertTrue(all(turn["status"] == "ok" for turn in discussion["turns"]))
        for turn in discussion["turns"][1:]:
            [attempt] = turn["invocations"]
            self.assertEqual(attempt["invocation"]["agent_id"], turn["agent_id"])
            self.assertIsNone(attempt["invocation"]["reported_model"])
        route("POST", f"memory/{entry['id']}", {"text": "更新后的共用记忆"})
        plan = route("POST", "plans", {"discussion_id": talk["id"]}, expected=202)
        path = f"plans/{plan['id']}"
        draft = settled(path, {"planning"})
        self.assertEqual(draft["title"], question[:39] + "…")
        self.assertEqual(draft["status"], "draft", draft)
        self.assertEqual(len(draft["invocations"]), 1)
        self.assertEqual([card["status"] for card in draft["cards"]], ["waiting", "waiting"])
        self.assertFalse((app.data_dir / "work").exists())

        route("POST", path + "/start", {})
        done = settled(path, {"running"})
        self.assertEqual(done["status"], "done", done)
        for card in done["cards"]:
            self.assertNotEqual(card["agent_id"], card["reviewer_id"])
            self.assertEqual(card["review"]["verdict"], "accepted")
            self.assertEqual([entry["invocation"]["agent_id"] for entry in card["invocations"]],
                             [card["agent_id"], card["reviewer_id"]])
        name = "交付清单.txt"
        downloaded, content = route("GET", path + "/cards/1/files/" + quote(name))
        self.assertEqual(downloaded, name)
        self.assertIn("验收：文件可读", content.decode("utf-8"))

        with closing(app.store.connect()) as db:
            prompts = [row["prompt"] for row in db.execute("SELECT prompt FROM runs ORDER BY id")]
        self.assertEqual(len(prompts), 9)
        self.assertTrue(all("初版记忆" in prompt for prompt in prompts[:5]))
        self.assertTrue(all("更新后的共用记忆" in prompt for prompt in prompts[5:]))
        self.assertNotIn("初版记忆", "".join(prompts[5:]))
        self.assertIn("列表演示 的回答", prompts[2])
