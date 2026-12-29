from pathlib import Path
import http.client
import json
import tempfile
import threading
import unittest

from bao_os import memory, server

ROOT = Path(__file__).resolve().parents[1]


class ModuleTests(unittest.TestCase):
    def test_module_routes_files_and_background_work(self):
        def handler(app, match, body):
            if match[1] == "file":
                return 200, server.File("好".encode("utf-8"), "成品 1.txt")
            if match[1] == "bad":
                raise ValueError("no")
            if match[1] == "gone":
                raise KeyError(match[1])
            return 200, {"got": body}

        routes, memory.ROUTES = memory.ROUTES, [(verb, r"/api/probe/(\w+)", handler) for verb in ("GET", "POST")]
        self.addCleanup(setattr, memory, "ROUTES", routes)
        with tempfile.TemporaryDirectory() as directory:
            app = server.Application(ROOT, Path(directory) / "test.sqlite3")
            stopped = threading.Event()
            app.spawn(lambda: (app.stopping.wait(10), stopped.set()))
            self.assertEqual(app.ask("echo", "hello")["answer"], "hello")
            try:
                web = server.make_server(app)
            except PermissionError:
                app.close()
                self.skipTest("loopback bind denied by environment")
            thread = threading.Thread(target=web.serve_forever)
            thread.start()

            def call(method, path, body=None, token=app.token):
                connection = http.client.HTTPConnection("127.0.0.1", web.server_port, timeout=5)
                try:
                    connection.request(method, path, body, {"Content-Type": "application/json", "X-Bao-Token": token})
                    response = connection.getresponse()
                    return response.status, response.read(), response.headers
                finally:
                    connection.close()

            try:
                self.assertEqual(json.loads(call("POST", "/api/probe/x", '{"a": 1}')[1]), {"got": {"a": 1}})
                self.assertEqual(call("POST", "/api/probe/x", "{}", token="wrong")[0], 403)
                self.assertEqual((call("GET", "/api/probe/bad")[0], call("GET", "/api/probe/gone")[0]), (400, 404))
                status, data, headers = call("GET", "/api/probe/file")
                self.assertEqual((status, data.decode("utf-8")), (200, "好"))
                self.assertIn("attachment", headers["Content-Disposition"])
                self.assertEqual(call("GET", "/")[0], 200)
                self.assertEqual(call("GET", "/../bao_os/server.py")[0], 404)
            finally:
                web.shutdown()
                web.server_close()
                thread.join()
                app.close()
            self.assertTrue(stopped.is_set())
