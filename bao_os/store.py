import json
import sqlite3
from contextlib import closing

from .results import public_result


class Store:
    def __init__(self, path, schemas=()):
        self.path = path
        with closing(self.connect()) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                agent_id TEXT NOT NULL,
                prompt TEXT NOT NULL,
                status TEXT NOT NULL,
                result TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                finished_at TEXT
            )""")
            for schema in schemas:
                db.executescript(schema)
            db.execute("PRAGMA user_version = 1")

    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        return db

    def create_run(self, agent_id, prompt):
        with closing(self.connect()) as db, db:
            cursor = db.execute(
                "INSERT INTO runs(agent_id, prompt, status) VALUES (?, ?, 'running')",
                (agent_id, prompt),
            )
            return cursor.lastrowid

    def finish_run(self, run_id, result):
        with closing(self.connect()) as db, db:
            db.execute(
                """UPDATE runs SET status = ?, result = ?, finished_at = CURRENT_TIMESTAMP
                   WHERE id = ? AND status = 'running'""",
                (result["status"], json.dumps(public_result(result), ensure_ascii=False), run_id),
            )

    def get_run(self, run_id):
        with closing(self.connect()) as db:
            row = db.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        if row is None:
            return None
        record = dict(row)
        if record["result"] is not None:
            record["result"] = public_result(json.loads(record["result"]))
        return record
