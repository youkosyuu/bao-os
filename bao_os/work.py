"""分工卡、执行、复核和成品。"""
import json
import os
import stat
from contextlib import ExitStack, closing, contextmanager
from pathlib import Path
from urllib.parse import unquote

from . import connect, discuss, memory, system
from .results import public_result, stored_invocation

SCHEMA = """
CREATE TABLE IF NOT EXISTS plan (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    discussion_id INTEGER REFERENCES discussion(id),
    request TEXT NOT NULL,
    title TEXT NOT NULL,
    status TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS plan_discussion ON plan(discussion_id);
CREATE TABLE IF NOT EXISTS plan_invocation (
    id INTEGER PRIMARY KEY,
    plan_id INTEGER NOT NULL REFERENCES plan(id),
    invocation TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS plan_invocation_plan ON plan_invocation(plan_id);
CREATE TABLE IF NOT EXISTS card (
    plan_id INTEGER NOT NULL REFERENCES plan(id),
    position INTEGER NOT NULL,
    title TEXT NOT NULL,
    instructions TEXT NOT NULL,
    criteria TEXT NOT NULL,
    needs TEXT NOT NULL,
    depends TEXT NOT NULL,
    agent_id TEXT,
    reviewer_id TEXT,
    status TEXT NOT NULL DEFAULT 'waiting',
    attempt INTEGER NOT NULL DEFAULT 0,
    result TEXT,
    review TEXT,
    PRIMARY KEY (plan_id, position)
);
CREATE TABLE IF NOT EXISTS card_execution (
    plan_id INTEGER NOT NULL,
    position INTEGER NOT NULL,
    attempt INTEGER NOT NULL,
    run_id INTEGER NOT NULL REFERENCES runs(id),
    PRIMARY KEY (plan_id, position, attempt),
    FOREIGN KEY (plan_id, position) REFERENCES card(plan_id, position)
);
CREATE INDEX IF NOT EXISTS card_execution_run ON card_execution(run_id);
CREATE TABLE IF NOT EXISTS card_review (
    plan_id INTEGER NOT NULL,
    position INTEGER NOT NULL,
    attempt INTEGER NOT NULL,
    run_id INTEGER NOT NULL REFERENCES runs(id),
    verdict TEXT,
    PRIMARY KEY (plan_id, position, attempt),
    FOREIGN KEY (plan_id, position, attempt) REFERENCES card_execution(plan_id, position, attempt)
);
CREATE INDEX IF NOT EXISTS card_review_run ON card_review(run_id);
CREATE TABLE IF NOT EXISTS card_preference (
    plan_id INTEGER NOT NULL,
    position INTEGER NOT NULL,
    agent_id TEXT NOT NULL,
    PRIMARY KEY (plan_id, position),
    FOREIGN KEY (plan_id, position) REFERENCES card(plan_id, position)
);
"""
CAPABILITIES = {"chat", "edit_files", "web", "draw"}


def _json(value):
    return json.dumps(value, ensure_ascii=False)


@contextmanager
def _write(app):
    with closing(app.store.connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        yield db


def _required(value, field):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} 不能为空")
    return value.strip()


def _plan(db, plan_id):
    row = db.execute("SELECT * FROM plan WHERE id = ?", (plan_id,)).fetchone()
    if row is None:
        raise KeyError(plan_id)
    return dict(row)


def _cards(db, plan_id):
    cards = []
    for row in db.execute("SELECT * FROM card WHERE plan_id = ? ORDER BY position", (plan_id,)):
        card = dict(row)
        for key in ("needs", "depends", "result", "review"):
            if card[key] is not None:
                value = json.loads(card[key])
                card[key] = public_result(value) if key in ("result", "review") else value
        cards.append(card)
    return cards


def _directory(app, plan_id, position):
    directory = Path(app.data_dir).resolve() / "work" / str(plan_id) / str(position)
    if directory.resolve() != directory:
        raise FileNotFoundError(directory)
    return directory


def _files(directory):
    files = []
    for parent, dirs, names in os.walk(directory):
        dirs[:] = [name for name in dirs if not system.is_link(Path(parent) / name)]
        for name in names:
            path = Path(parent) / name
            if not system.is_link(path) and path.is_file():
                files.append(path.relative_to(directory).as_posix())
    return sorted(files)


def get_plan(app, plan_id):
    with closing(app.store.connect()) as db:
        db.execute("BEGIN")
        plan = _plan(db, plan_id)
        plan["cards"] = _cards(db, plan_id)
        plan["invocations"] = [json.loads(row["invocation"]) for row in db.execute(
            "SELECT invocation FROM plan_invocation WHERE plan_id = ? ORDER BY id", (plan_id,)
        )]
        history = {}
        for table, role in (("card_execution", "execution"), ("card_review", "review")):
            for row in db.execute(
                f"""SELECT h.position, h.attempt, r.id, r.status, r.result FROM {table} h
                    JOIN runs r ON r.id = h.run_id WHERE h.plan_id = ? ORDER BY h.attempt""", (plan_id,)
            ):
                history.setdefault(row["position"], []).append({
                    "attempt": row["attempt"], "run_id": row["id"], "role": role, "status": row["status"],
                    "invocation": stored_invocation(row["result"]),
                })
    for card in plan["cards"]:
        card["invocations"] = sorted(history.get(card["position"], []), key=lambda entry: entry["run_id"])
        try:
            card["files"] = _files(_directory(app, plan_id, card["position"]))
        except (OSError, RuntimeError):
            card["files"] = []
    return plan


def _objects(answer):
    """Every JSON object in an answer; AIs often write a sentence around it."""
    answer = answer if isinstance(answer, str) else ""
    decoder, end = json.JSONDecoder(), 0
    for start, char in enumerate(answer):
        if char == "{" and start >= end:
            try:
                value, end = decoder.raw_decode(answer, start)
            except ValueError:
                continue
            yield value


def _parse_plan(answer):
    for data in _objects(answer):
        try:
            return _parse_cards(data)
        except ValueError:
            continue
    raise ValueError("AI 没有返回有效的分工卡。")


def _parse_review(answer):
    found = [data for data in _objects(answer) if data.get("verdict") in ("accepted", "rejected")]
    if not found:
        raise ValueError("复核结论须为 accepted 或 rejected")
    return found[-1]["verdict"], _required(found[-1].get("reason"), "复核说明")


def _parse_cards(data):
    cards = data.get("cards")
    if not isinstance(cards, list) or not cards:
        raise ValueError("需要至少一张分工卡")
    parsed = []
    for position, card in enumerate(cards, 1):
        if not isinstance(card, dict):
            raise ValueError("分工卡必须是对象")
        needs = card.get("needs", ["chat"])
        depends = card.get("depends", [])
        if not isinstance(needs, list) or any(
            not isinstance(name, str) or name not in CAPABILITIES for name in needs
        ):
            raise ValueError("分工卡含未知能力")
        if not isinstance(depends, list) or any(
            type(dep) is not int or not 1 <= dep < position for dep in depends
        ):
            raise ValueError("分工卡只能依赖排在前面的卡片")
        parsed.append((
            position,
            *(_required(card.get(field), field) for field in ("title", "instructions", "criteria")),
            _json(needs), _json(depends),
        ))
    return parsed


def _quotas(app, needs):
    ids = set.intersection(*(set(connect.enabled(app, need)) for need in needs))
    # Demo AIs only give canned answers, so they step aside once a real one is connected.
    if set(connect.enabled(app, "chat")) - {"echo", "organize"}:
        ids -= {"echo", "organize"}
    eligible = {}
    for agent_id in sorted(ids):
        remaining = connect.quota(app, agent_id).get("remaining")
        if type(remaining) not in (float, int) or not 0 <= remaining <= 100:
            remaining = None
        if remaining != 0:
            eligible[agent_id] = remaining
    return eligible


def _pick(db, quotas, *, reviewing=False):
    if not quotas:
        return None
    history = "card_review" if reviewing else "card_execution"
    last = dict(db.execute(
        f"""SELECT agent_id, MAX(id) FROM runs
            WHERE id IN (SELECT run_id FROM {history}) GROUP BY agent_id"""
    ))
    return min(quotas, key=lambda key: (
        quotas[key] is None, -(quotas[key] or 0), last.get(key, 0), key,
    ))


def _error(message):
    return dict(status="error", answer=None, stdout="", stderr="", returncode=None, error=message)


def _ask(app, agent_id, prompt, cwd=None, *, edit=False):
    try:
        return app.ask(agent_id, prompt, cwd=cwd, edit=edit)
    except Exception as exc:
        return _error(str(exc))


def _draft(app, plan_id):
    with closing(app.store.connect()) as db:
        plan = _plan(db, plan_id)
    try:
        quotas = _quotas(app, ["chat"])
        if not quotas:
            raise ValueError("没有可拆分计划的 AI")
        agent_id = max(quotas, key=lambda key: quotas[key] or 0)
        able = [need for need in ("chat", "edit_files", "web", "draw") if _quotas(app, [need])]
        prompt = (
            "把以下请求拆成分工卡，只规划。返回 JSON 对象，包含 cards。"
            "每张卡填写 title（20 字以内）、instructions、criteria、needs、depends（从 1 开始的前置卡片位置列表）。"
            f"needs 从 {'、'.join(able)} 里选，其他事现在没人能做；成品要存成文件的卡必须有 edit_files。"
            "instructions 和 criteria 各写两三句，只留做这件事要知道的，不复述讨论。文件只写名字，不写路径，存放位置由程序安排。"
            "卡越少越好，一个人一次能做完的事只写一张，最多 6 张。每张卡做完都会自动换一个 AI 检查，不要另写检查卡。"
            "做的时候没有人能回答问题：不要写向用户提问的卡，缺的信息写明合理假设。用请求所用的语言写。"
            f"\n\n{memory.context(app)}\n\n{plan['request']}"
        )
        result = _plan_attempt(app, plan_id, agent_id, prompt)
        if result["status"] != "ok":
            raise ValueError("AI 未能完成分工，请检查接入状态后重试。")
        try:
            cards = _parse_plan(result.get("answer"))
        except ValueError:
            if app.stopping.is_set():
                return
            result = _plan_attempt(app, plan_id, agent_id, prompt + "\n\n请重新生成，只输出有效的分工卡 JSON 对象。")
            if result["status"] != "ok":
                raise ValueError("AI 未能完成分工，请检查接入状态后重试。")
            cards = _parse_plan(result.get("answer"))
    except ValueError as exc:
        if not app.stopping.is_set():
            with _write(app) as db:
                db.execute("UPDATE plan SET status = 'error', note = ? WHERE id = ? AND status = 'planning'",
                           (str(exc), plan_id))
        return
    with _write(app) as db:
        if _plan(db, plan_id)["status"] != "planning":
            return
        db.executemany(
            """INSERT INTO card(plan_id, position, title, instructions, criteria, needs, depends)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            [(plan_id, *card) for card in cards],
        )
        db.execute("UPDATE plan SET status = 'draft' WHERE id = ?", (plan_id,))


def _plan_attempt(app, plan_id, agent_id, prompt):
    result = _ask(app, agent_id, prompt)
    invocation = public_result(result).get("invocation")
    if invocation is not None:
        with _write(app) as db:
            db.execute("INSERT INTO plan_invocation (plan_id, invocation) VALUES (?, ?)", (plan_id, _json(invocation)))
    return result


def plan_cards(app, *, discussion_id=None, request=None):
    if (discussion_id is None) == (request is None):
        raise ValueError("请选择讨论结论或直接输入请求")
    if discussion_id is not None:
        if type(discussion_id) is not int or discussion_id < 1:
            raise ValueError("discussion_id 必须是正整数")
        conclusion = getattr(discuss, "conclusion", None)
        if conclusion is None:
            raise ValueError("讨论模块尚未接入")
        request = conclusion(app, discussion_id)
        title_source = discuss.get_discussion(app, discussion_id)["title"]
    else:
        title_source = _required(request, "请求")
    request = _required(request, "请求")
    with _write(app) as db:
        plan_id = db.execute(
            "INSERT INTO plan(discussion_id, request, title, status) VALUES (?, ?, ?, 'planning')",
            (discussion_id, request, discuss.title(title_source)),
        ).lastrowid
    app.spawn(_draft, app, plan_id)
    return plan_id


def _new_run(db, agent_id, prompt):
    return db.execute(
        "INSERT INTO runs(agent_id, prompt, status) VALUES (?, ?, 'running')", (agent_id, prompt),
    ).lastrowid


def _finish_run(db, run_id, result):
    db.execute(
        "UPDATE runs SET status = ?, result = ?, finished_at = CURRENT_TIMESTAMP WHERE id = ?",
        (result["status"], _json(public_result(result)), run_id),
    )


def _next_card(db, plan_id):
    if _plan(db, plan_id)["status"] != "running":
        return None
    cards = _cards(db, plan_id)
    if any(card["status"] in {"running", "reviewing"} for card in cards):
        return None
    done = {card["position"] for card in cards if card["status"] == "done"}
    for card in cards:
        if card["status"] == "waiting" and done.issuperset(card["depends"]):
            return card
    note = ""
    if any(card["status"] == "waiting" for card in cards):
        note = "有卡片在等待未通过的前置任务"
    elif any(card["status"] == "failed" for card in cards):
        note = "有分工卡未通过"
    db.execute("UPDATE plan SET status = ?, note = ? WHERE id = ?",
               ("error" if note else "done", note, plan_id))
    return None


def _claim(app, plan_id):
    with _write(app) as db:
        card = _next_card(db, plan_id)
    if card is None:
        return None
    quotas = _quotas(app, card["needs"] or ["chat"])
    key = (plan_id, card["position"])
    with _write(app) as db:
        if app.stopping.is_set() or _next_card(db, plan_id) != card:
            return None
        preference = db.execute(
            "SELECT agent_id FROM card_preference WHERE plan_id = ? AND position = ?", key,
        ).fetchone()
        agent_id = preference[0] if preference and preference[0] in quotas else _pick(db, quotas)
        if agent_id is None:
            db.execute("UPDATE card SET status = 'failed', result = ? WHERE plan_id = ? AND position = ?",
                       (_json(_error("没有能力和额度符合要求的 AI")), *key))
            return False
        prior = [item for item in _cards(db, plan_id) if item["position"] in card["depends"]]
        dependencies = [{"position": item["position"], "answer": item["result"].get("answer"),
                         "directory": f"../{item['position']}"} for item in prior]
        prompt = (
            f"执行分工卡「{card['title']}」。\n\n{memory.context(app)}\n\n"
            f"任务：{card['instructions']}\n验收：{card['criteria']}\n"
            "把成品文件放在当前工作文件夹。没有文件要交时，答复本身就是成品；有文件时，答复用三句以内说明做了什么，只写文件名。"
            "用任务所用的语言写。"
            "\n前置任务及参考目录：" + _json(dependencies)
            + "\n上次复核：" + _json(card["review"])
        )
        attempt = card["attempt"] + 1
        run_id = _new_run(db, agent_id, prompt)
        db.execute(
            """UPDATE card SET status = 'running', attempt = ?, agent_id = ?,
               reviewer_id = NULL, result = NULL, review = NULL WHERE plan_id = ? AND position = ?""",
            (attempt, agent_id, *key),
        )
        db.execute("INSERT INTO card_execution VALUES (?, ?, ?, ?)", (*key, attempt, run_id))
    return card, attempt, agent_id, prompt, run_id, quotas[agent_id]


def _execute(app, plan_id, job):
    card, attempt, agent_id, prompt, run_id, remaining = job
    key = (plan_id, card["position"])
    try:
        directory = _directory(app, *key)
        directory.mkdir(parents=True, exist_ok=True)
        result = _ask(app, agent_id, prompt, directory, edit="edit_files" in card["needs"])
        if result["status"] == "ok" and not (result.get("answer") or "").strip() and not any(directory.iterdir()):
            result.update(status="error", error="没有收到有效答复")
    except (OSError, RuntimeError) as exc:
        result = _error(str(exc))
    result["quota_remaining"] = remaining if remaining is not None else "不清楚"
    result = public_result(result)
    quotas = _quotas(app, ["chat"]) if result["status"] == "ok" else {}
    fallback = agent_id if agent_id in quotas else None
    quotas.pop(agent_id, None)
    with _write(app) as db:
        _finish_run(db, run_id, result)
        reviewer = _pick(db, quotas, reviewing=True) or fallback
        if reviewer is None or app.stopping.is_set() or _plan(db, plan_id)["status"] != "running":
            review = _json(_error("复核未开始")) if result["status"] == "ok" else None
            db.execute(
                "UPDATE card SET status = 'failed', result = ?, review = ? WHERE plan_id = ? AND position = ?",
                (_json(result), review, *key),
            )
            return
        prompt = (
            f"复核分工卡「{card['title']}」。\n\n{memory.context(app)}\n\n"
            f"任务：{card['instructions']}\n验收：{card['criteria']}\n"
            "检查当前文件夹内的成品及工作答复。请勿修改成品。理由用任务所用的语言写，尽量短。"
            "返回 JSON 对象，包含 verdict（accepted 或 rejected）和 reason。\n"
            + _json(result.get("answer"))
        )
        review_run = _new_run(db, reviewer, prompt)
        db.execute("INSERT INTO card_review VALUES (?, ?, ?, ?, NULL)", (*key, attempt, review_run))
        db.execute(
            "UPDATE card SET status = 'reviewing', reviewer_id = ?, result = ? WHERE plan_id = ? AND position = ?",
            (reviewer, _json(result), *key),
        )
    review = _ask(app, reviewer, prompt, directory)
    verdict = "error"
    if review["status"] == "ok":
        try:
            verdict, review["reason"] = _parse_review(review.get("answer"))
        except ValueError as exc:
            review.update(status="error", error=str(exc))
    review.update(verdict=verdict, note="没有第二家检查" if reviewer == agent_id else "")
    review = public_result(review)
    with _write(app) as db:
        _finish_run(db, review_run, review)
        db.execute("UPDATE card_review SET verdict = ? WHERE run_id = ?", (verdict, review_run))
        rejected = db.execute(
            "SELECT COUNT(*) FROM card_review WHERE plan_id = ? AND position = ? AND verdict = 'rejected'", key,
        ).fetchone()[0]
        status = "failed"
        if verdict == "accepted":
            status = "done"
        elif verdict == "rejected" and rejected == 1:
            status = "waiting"
        db.execute("UPDATE card SET status = ?, review = ? WHERE plan_id = ? AND position = ?",
                   (status, _json(review), *key))


def _run(app, plan_id):
    while not app.stopping.is_set():
        job = _claim(app, plan_id)
        if job is None:
            return
        if job:
            _execute(app, plan_id, job)


def start_plan(app, plan_id):
    with _write(app) as db:
        if _plan(db, plan_id)["status"] not in {"draft", "stopped"}:
            raise ValueError("只能开工待确认或已停止的计划")
        db.execute("UPDATE plan SET status = 'running', note = '' WHERE id = ?", (plan_id,))
    app.spawn(_run, app, plan_id)
    return get_plan(app, plan_id)


def retry_card(app, plan_id, position):
    with _write(app) as db:
        _plan(db, plan_id)
        if not db.execute(
            "UPDATE card SET status = 'waiting' WHERE plan_id = ? AND position = ? AND status = 'failed'",
            (plan_id, position),
        ).rowcount:
            raise ValueError("只能重试失败的卡片")
        db.execute("UPDATE plan SET status = 'running', note = '' WHERE id = ?", (plan_id,))
    app.spawn(_run, app, plan_id)
    return get_plan(app, plan_id)


def resume(app):
    result = _error("应用重启，运行已中断")
    with _write(app) as db:
        for status, table, field in (
            ("running", "card_execution", "result"),
            ("reviewing", "card_review", "review"),
        ):
            rows = db.execute(
                f"""SELECT card.plan_id, card.position, history.run_id FROM card
                    LEFT JOIN {table} history USING(plan_id, position, attempt)
                    WHERE card.status = ?""", (status,),
            ).fetchall()
            for row in rows:
                if row["run_id"] is not None:
                    _finish_run(db, row["run_id"], result)
                    if status == "reviewing":
                        db.execute("UPDATE card_review SET verdict = 'error' WHERE run_id = ?", (row["run_id"],))
                db.execute(f"UPDATE card SET status = 'failed', {field} = ? WHERE plan_id = ? AND position = ?",
                           (_json(result), row["plan_id"], row["position"]))
        plans = db.execute("SELECT id, status FROM plan WHERE status IN ('planning', 'running')").fetchall()
    for plan in plans:
        app.spawn(_draft if plan["status"] == "planning" else _run, app, plan["id"])


def _list(app, match, body):
    with closing(app.store.connect()) as db:
        return 200, {"plans": [dict(row) for row in db.execute("SELECT * FROM plan ORDER BY id DESC")]}


def _create(app, match, body):
    return 202, {"id": plan_cards(app, discussion_id=body.get("discussion_id"), request=body.get("request"))}


def _detail(app, match, body):
    return 200, get_plan(app, int(match[1]))


def _edit(app, match, body):
    key = (int(match[1]), int(match[2]))
    with _write(app) as db:
        if _plan(db, key[0])["status"] != "draft":
            raise ValueError("只能修改待确认的计划")
        if db.execute("SELECT 1 FROM card WHERE plan_id = ? AND position = ?", key).fetchone() is None:
            raise KeyError(key)
        for field in ("title", "instructions", "criteria"):
            if field in body:
                db.execute(f"UPDATE card SET {field} = ? WHERE plan_id = ? AND position = ?",
                           (_required(body[field], field), *key))
        if "agent_id" in body:
            agent_id = body["agent_id"]
            if agent_id is None:
                db.execute("DELETE FROM card_preference WHERE plan_id = ? AND position = ?", key)
            else:
                agent_id = _required(agent_id, "agent_id")
                if agent_id not in app.adapters:
                    raise ValueError("未知 AI")
                db.execute("INSERT OR REPLACE INTO card_preference VALUES (?, ?, ?)", (*key, agent_id))
            db.execute("UPDATE card SET agent_id = ? WHERE plan_id = ? AND position = ?", (agent_id, *key))
    return 200, get_plan(app, key[0])


def _start(app, match, body):
    return 200, start_plan(app, int(match[1]))


def _stop(app, match, body):
    plan_id = int(match[1])
    with _write(app) as db:
        if _plan(db, plan_id)["status"] not in {"running", "stopped"}:
            raise ValueError("只能停止已开工的计划")
        db.execute("UPDATE plan SET status = 'stopped', note = '已停止派发' WHERE id = ?", (plan_id,))
    return 200, get_plan(app, plan_id)


def _retry(app, match, body):
    return 200, retry_card(app, int(match[1]), int(match[2]))


@contextmanager
def _open(path, flags, parent=None):
    fd = os.open(path, flags, dir_fd=parent)
    try:
        yield fd
    finally:
        os.close(fd)


def _download(app, match, body):
    from .server import File

    key = (int(match[1]), int(match[2]))
    with closing(app.store.connect()) as db:
        if db.execute("SELECT 1 FROM card WHERE plan_id = ? AND position = ?", key).fetchone() is None:
            raise KeyError(key)
    parts = unquote(match[3]).split("/")
    if any(part in {"", ".", ".."} or "\x00" in part for part in parts):
        raise FileNotFoundError(match[3])
    if os.open not in os.supports_dir_fd:
        try:
            return 200, File(system.read_inside(app.data_dir, ["work", str(key[0]), str(key[1]), *parts]), parts[-1])
        except (OSError, ValueError) as exc:
            raise FileNotFoundError(match[3]) from exc
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY
    try:
        with ExitStack() as stack:
            parent = stack.enter_context(_open(Path(app.data_dir).resolve(), flags))
            for part in ["work", str(key[0]), str(key[1]), *parts[:-1]]:
                parent = stack.enter_context(_open(part, flags, parent))
            fd = stack.enter_context(_open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, parent))
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise FileNotFoundError(match[3])
            with os.fdopen(fd, "rb", closefd=False) as stream:
                return 200, File(stream.read(), parts[-1])
    except OSError as exc:
        raise FileNotFoundError(match[3]) from exc


PLAN_PATH = r"/api/plans/([1-9][0-9]{0,17})"
CARD_PATH = PLAN_PATH + r"/cards/([1-9][0-9]{0,17})"
ROUTES = [
    ("GET", "/api/plans", _list),
    ("POST", "/api/plans", _create),
    ("GET", PLAN_PATH, _detail),
    ("POST", CARD_PATH, _edit),
    ("POST", PLAN_PATH + "/start", _start),
    ("POST", PLAN_PATH + "/stop", _stop),
    ("POST", CARD_PATH + "/retry", _retry),
    ("GET", CARD_PATH + "/files/(.+)", _download),
]
