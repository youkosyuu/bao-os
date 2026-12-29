"""讨论与干活共用的记忆。"""
from contextlib import closing

SCHEMA = """
CREATE TABLE IF NOT EXISTS memory (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    text TEXT NOT NULL,
    source TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""


def _text(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("记忆内容不能为空")
    return value.strip()


def add(app, text, source):
    with closing(app.store.connect()) as db, db:
        return dict(db.execute(
            "INSERT INTO memory(text, source) VALUES (?, ?) RETURNING *",
            (_text(text), source),
        ).fetchone())


def context(app, limit=6000):
    parts = []
    if limit > 0:
        with closing(app.store.connect()) as db:
            for row in db.execute("SELECT substr(text, 1, ?) FROM memory ORDER BY id DESC", (limit,)):
                part = row[0][:limit]
                parts.append(part)
                limit -= len(part) + 1
                if limit <= 0:
                    break
    return "\n".join(parts)


def _list(app, match, body):
    with closing(app.store.connect()) as db:
        return 200, {"items": [dict(row) for row in db.execute("SELECT * FROM memory ORDER BY id DESC")]}


def _add(app, match, body):
    return 201, add(app, body.get("text"), "user")


def _edit(app, match, body):
    with closing(app.store.connect()) as db, db:
        row = db.execute(
            "UPDATE memory SET text = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ? RETURNING *",
            (_text(body.get("text")), int(match[1])),
        ).fetchone()
        if row is None:
            raise KeyError(match[1])
        return 200, dict(row)


def _delete(app, match, body):
    with closing(app.store.connect()) as db, db:
        if not db.execute("DELETE FROM memory WHERE id = ?", (int(match[1]),)).rowcount:
            raise KeyError(match[1])
    return 200, {"ok": True}


ROUTES = [
    ("GET", "/api/memory", _list),
    ("POST", "/api/memory", _add),
    ("POST", r"/api/memory/([1-9][0-9]{0,17})", _edit),
    ("POST", r"/api/memory/([1-9][0-9]{0,17})/delete", _delete),
]


def resume(app):
    """记忆操作在请求内完成。"""
