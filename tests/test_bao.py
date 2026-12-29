import errno
import http.client
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest

from bao_os.adapters import load_adapters, validate_adapter
from bao_os.runner import parse_answer, run_agent
from bao_os.server import Application, make_server
from bao_os.store import Store

ROOT = Path(__file__).resolve().parents[1]


class BaoTests(unittest.TestCase):
    def test_demos(self):
        adapters = load_adapters(ROOT / "agents")
        for adapter in (adapters["echo"], adapters["organize"]):
            for operation in ("detect", "login_check"):
                self.assertEqual(run_agent(adapter, operation, cwd=ROOT)["status"], "ok")
            self.assertEqual(run_agent(adapter, "quota")["status"], "unavailable")
        for agent_id, expected in (("echo", "甲\n乙"), ("organize", "1. 甲\n2. 乙\n")):
            result = run_agent(adapters[agent_id], prompt="甲\n乙", cwd=ROOT)
            self.assertEqual(result["answer"], expected, result)
        invalid = dict(adapters["echo"], input="argument")
        with self.assertRaises(ValueError):
            validate_adapter(invalid)

    def test_answer_and_errors(self):
        self.assertEqual(parse_answer('{"item":{"text":"ok"}}', {
            "mode": "json", "field": "item.text"
        }), "ok")
        adapter = {"detect": ["@python", "-c", "import sys;sys.stderr.write('raw\\n');sys.exit(7)"]}
        result = run_agent(adapter, "detect")
        self.assertEqual((result["status"], result["stderr"], result["returncode"]),
                         ("error", "raw\n", 7))

    def test_timeout_and_cancellation(self):
        adapter = {"detect": ["@python", "-c", "import time; time.sleep(10)"]}
        self.assertEqual(run_agent(adapter, "detect", timeout=0.1)["status"], "timeout")
        cancel = threading.Event()
        timer = threading.Timer(0.1, cancel.set)
        timer.start()
        try:
            self.assertEqual(run_agent(adapter, "detect", cancel=cancel)["status"], "cancelled")
        finally:
            timer.cancel()
            timer.join()

    def test_storage(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "test.sqlite3"
            store = Store(path)
            run_id = store.create_run("echo", "hello")
            self.assertEqual(store.get_run(run_id)["status"], "running")
            store.finish_run(run_id, {"status": "ok", "answer": "hello"})
            self.assertEqual(Store(path).get_run(run_id)["result"]["answer"], "hello")

    def test_http(self):
        with tempfile.TemporaryDirectory() as directory:
            app = Application(ROOT, Path(directory) / "test.sqlite3")
            try:
                server = make_server(app)
            except PermissionError as exc:
                if exc.errno in (errno.EPERM, errno.EACCES):
                    self.skipTest("loopback bind denied by environment")
                raise
            thread = threading.Thread(target=server.serve_forever)
            thread.start()
            self.addCleanup(thread.join)
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)
            self.addCleanup(app.close)

            def request(method, path, body=None, headers=None):
                with_connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
                try:
                    with_connection.request(method, path, body, headers or {})
                    response = with_connection.getresponse()
                    return response.status, json.load(response)
                finally:
                    with_connection.close()

            self.assertEqual(request("GET", "/api/session", headers={"Host": "wrong.invalid"})[0], 403)
            self.assertEqual(request("GET", "/api/session", headers={"Sec-Fetch-Site": "cross-site"})[0], 403)
            status, session = request("GET", "/api/session?source=test")
            self.assertEqual(status, 200)
            body = json.dumps({"agent_id": "echo", "prompt": "hello"})
            headers = {"Content-Type": "application/json"}
            self.assertEqual(request("POST", "/api/runs", body, headers)[0], 403)
            headers["X-Bao-Token"] = session["token"]
            self.assertEqual(request("POST", "/api/runs", body, {
                **headers, "Origin": "http://wrong.invalid"
            })[0], 403)
            status, run = request("POST", "/api/runs", body, headers)
            self.assertEqual(status, 202)
            for _ in range(100):
                status, record = request("GET", f"/api/runs/{run['id']}")
                self.assertEqual(status, 200)
                if record["result"]:
                    break
                time.sleep(0.02)
            self.assertEqual(record["result"]["answer"], "hello")
