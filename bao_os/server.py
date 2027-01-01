import hmac
import json
import re
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote

from . import connect, discuss, memory, system, work
from .adapters import load_adapters
from .invocation import describe
from .store import Store

MODULES = connect, memory, discuss, work
RUN_PATH = re.compile(r"/api/runs/([1-9][0-9]{0,17})(/cancel)?")
ASSET_PATH = re.compile(r"/((?:themes/|icons/)?[a-z0-9_-]+\.(html|js|css|svg|png))?")
ASSET_TYPES = {"html": "text/html", "js": "text/javascript", "css": "text/css", "svg": "image/svg+xml", "png": "image/png"}


class File:
    """A finished file for the user to save."""

    def __init__(self, data, name):
        self.data, self.name = data, name


class AnyOf:
    """Stops a question when either the user or the closing software says so."""

    def __init__(self, *events):
        self.events = [event for event in events if event is not None]

    def is_set(self):
        return any(event.is_set() for event in self.events)


class Application:
    def __init__(self, root, db_path):
        self.root = root
        self.data_dir = Path(db_path).resolve().parent
        self.adapters = load_adapters(root / "agents")
        self.store = Store(db_path, [module.SCHEMA for module in MODULES])
        self.token = secrets.token_urlsafe(32)
        self.lock = threading.Lock()
        self.jobs = {}
        self.closing = False
        self.stopping = threading.Event()
        self.background = set()
        for module in MODULES:
            module.resume(self)

    def spawn(self, function, *args):
        """Run a long job beside the web server; it has to look at app.stopping."""
        def job():
            try:
                function(*args)
            finally:
                with self.lock:
                    self.background.discard(threading.current_thread())
        thread = threading.Thread(target=job)
        with self.lock:
            if self.closing:
                return None
            self.background.add(thread)
            thread.start()
        return thread

    def ask(self, agent_id, prompt, *, cwd=None, timeout=3600, cancel=None, edit=False):
        """One question to one AI: the only way the modules reach an AI."""
        problem = None
        with self.connect_lock:
            adapter = self.adapters[agent_id]
            connection = connect.agent(self, agent_id)
            selection = self.model_preferences.get(agent_id)
            snapshot = connect._snapshot(self, agent_id, adapter)
            if connection["model_options"]["reason"] == "selection_unavailable":
                return connect.model_unavailable(agent_id, "run_edit" if edit else "run", selection)
            if not connection["enabled"]:
                problem = "接入尚未启用"
            elif edit and (cwd is None or "run_edit" not in adapter):
                problem = "改文件需要编辑命令和明确的工作目录"
        if problem is not None:
            result = dict(status="unavailable", answer=None, stdout="", stderr="", returncode=None, error=problem)
            result["invocation"] = describe(agent_id, "run_edit" if edit else "run", result)
            return result
        command = None if connection["builtin"] else connection["edit_command" if edit else "command"]
        if cwd is None:  # An empty folder: a question needs no files, and no AI should wander through ours.
            cwd = self.data_dir / "chat"
            cwd.mkdir(exist_ok=True)
        return connect.run_connection(self, agent_id, adapter, prompt=prompt, cwd=cwd,
                         timeout=timeout, cancel=AnyOf(cancel, self.stopping), edit=edit, command=command,
                         selection=selection, confirmed_snapshot=snapshot)

    def start_run(self, agent_id, prompt):
        with self.lock:
            if self.closing or len(self.jobs) >= 4:
                return None
            run_id = self.store.create_run(agent_id, prompt)
            cancel = threading.Event()
            worker = threading.Thread(target=self.execute, args=(run_id, agent_id, prompt, cancel))
            self.jobs[run_id] = cancel, worker
            worker.start()
            return run_id

    def execute(self, run_id, agent_id, prompt, cancel):
        try:
            try:
                result = self.ask(agent_id, prompt, timeout=60, cancel=cancel)
            except Exception as exc:
                result = dict(status="error", answer=None, stdout="", stderr="",
                              returncode=None, error=str(exc))
                result["invocation"] = describe(agent_id, "run", result)
            self.store.finish_run(run_id, result)
        finally:
            with self.lock:
                self.jobs.pop(run_id, None)

    def cancel_run(self, run_id):
        with self.lock:
            job = self.jobs.get(run_id)
            if job:
                job[0].set()
            return job is not None

    def close(self):
        with self.lock:
            self.closing = True
            self.stopping.set()
            jobs = list(self.jobs.values())
            background = list(self.background)
            for cancel, _ in jobs:
                cancel.set()
        for worker in [worker for _, worker in jobs] + background:
            worker.join()


class Handler(BaseHTTPRequestHandler):
    def send_body(self, status, body, content_type, download=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if download:
            self.send_header("Content-Disposition", "attachment; filename*=UTF-8''" + quote(download, safe=""))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, status, payload):
        self.send_body(status, json.dumps(payload, ensure_ascii=False).encode("utf-8"), "application/json")

    def allowed(self, write=False):
        host = f"127.0.0.1:{self.server.server_port}"
        origin = self.headers.get("Origin")
        if self.headers.get_all("Host") != [host] or origin not in (None, "http://" + host):
            self.send_json(403, {"error": "invalid host or origin"})
            return False
        # A browser says where a request comes from; another web page may not start anything here.
        if self.path.startswith("/api/") and self.headers.get("Sec-Fetch-Site") not in (None, "same-origin", "none"):
            self.send_json(403, {"error": "invalid request site"})
            return False
        token = self.headers.get("X-Bao-Token", "")
        if write and (not token.isascii() or not hmac.compare_digest(token, self.server.app.token)):
            self.send_json(403, {"error": "invalid local token"})
            return False
        return True

    def module_route(self, method, path, body=None):
        for module in MODULES:
            for verb, pattern, handler in module.ROUTES:
                match = verb == method and re.fullmatch(pattern, path)
                if not match:
                    continue
                try:
                    status, payload = handler(self.server.app, match, body)
                except (KeyError, FileNotFoundError):
                    status, payload = 404, {"error": "not found"}
                except ValueError as exc:
                    status, payload = 400, {"error": str(exc)}
                if isinstance(payload, File):
                    self.send_body(status, payload.data, "application/octet-stream", payload.name)
                else:
                    self.send_json(status, payload)
                return True
        return False

    def read_object(self):
        size = int(self.headers.get("Content-Length", "0"))
        if not 0 < size <= 262144 or self.headers.get_content_type() != "application/json":
            raise ValueError("expected JSON body of at most 262144 bytes")
        payload = json.loads(self.rfile.read(size).decode("utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("expected a JSON object")
        return payload

    def do_GET(self):
        path = self.path.partition("?")[0]
        if not self.allowed() or self.module_route("GET", path):
            return
        app = self.server.app
        asset = ASSET_PATH.fullmatch(path)
        match = RUN_PATH.fullmatch(path)
        if asset and (app.root / "web" / (asset[1] or "index.html")).is_file():
            self.send_body(200, (app.root / "web" / (asset[1] or "index.html")).read_bytes(),
                           ASSET_TYPES[asset[2] or "html"])
        elif path == "/api/session":
            self.send_json(200, {"token": app.token, "data_dir": str(app.data_dir)})
        elif match and not match[2]:
            record = app.store.get_run(int(match[1]))
            self.send_json(200 if record else 404, record or {"error": "unknown run"})
        else:
            self.send_json(404, {"error": "unknown route"})

    def do_POST(self):
        path = self.path.partition("?")[0]
        if not self.allowed(write=True):
            return
        app = self.server.app
        match = RUN_PATH.fullmatch(path)
        if match and match[2]:
            accepted = app.cancel_run(int(match[1]))
            self.send_json(202 if accepted else 404, {"accepted": accepted})
            return
        try:
            payload = self.read_object()
            if self.module_route("POST", path, payload):
                return
            if path != "/api/runs":
                self.send_json(404, {"error": "unknown route"})
                return
            if set(payload) != {"agent_id", "prompt"}:
                raise ValueError("expected agent_id and prompt")
            agent_id, prompt = payload["agent_id"], payload["prompt"]
            if not isinstance(agent_id, str) or agent_id not in app.adapters:
                raise ValueError("unknown agent")
            if not isinstance(prompt, str) or not prompt.strip() or "\0" in prompt:
                raise ValueError("expected nonempty prompt")
            prompt.encode("utf-8")
        except ValueError as exc:
            self.send_json(400, {"error": str(exc)})
            return
        run_id = app.start_run(agent_id, prompt)
        if run_id is None:
            self.send_json(503, {"error": "run capacity reached"})
        else:
            self.send_json(202, {"id": run_id, "status": "running"})


class Server(ThreadingHTTPServer):
    # One page load asks for all its files at once; the default queue of 5 drops some of them.
    request_queue_size = 64
    # On Windows this option would let another program take over the same port.
    allow_reuse_address = not system.WINDOWS

    def get_request(self):
        connection, address = super().get_request()
        connection.settimeout(10)
        return connection, address


def make_server(app, port=0):
    server = Server(("127.0.0.1", port), Handler)
    server.app = app
    return server
