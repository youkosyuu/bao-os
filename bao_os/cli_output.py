"""Select the final answer from built-in CLI output formats."""
import json


PROFILES = frozenset({"claude-result", "codex-events", "opencode-events"})


class ReportedFailure(Exception):
    """The CLI reported failure inside an otherwise successful process exit."""


def json_objects(text):
    text = (text or "").strip()
    try:
        obj = json.loads(text)
    except ValueError:
        for line in text.splitlines():
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if isinstance(obj, dict):
                yield obj
    else:
        if isinstance(obj, dict):
            yield obj


def final_answer(stdout, profile):
    if profile == "claude-result":
        event = json.loads(stdout)
        if not isinstance(event, dict) or event.get("type") != "result":
            raise ValueError("expected a Claude result")
        if event.get("is_error") is True:
            raise ReportedFailure
        if event.get("subtype") != "success" or not isinstance(event.get("result"), str):
            raise ValueError("expected final Claude text")
        return event["result"]
    if profile == "codex-events":
        answer, completed, reported_error = "", False, False
        for event in json_objects(stdout):
            kind = event.get("type")
            if kind == "turn.failed":
                raise ReportedFailure
            if kind == "error":
                reported_error = True
            if kind == "turn.completed":
                completed = True
            item = event.get("item")
            if not isinstance(item, dict):
                continue
            if item.get("type") in ("command_execution", "mcp_tool_call", "file_change", "web_search",
                                    "reasoning", "collab_tool_call"):
                answer = ""
            elif (kind == "item.completed" and item.get("type") == "agent_message"
                  and item.get("phase") != "commentary" and isinstance(item.get("text"), str)):
                answer = item["text"]
        if not completed:
            if reported_error:
                raise ReportedFailure
            raise ValueError("Codex turn did not complete")
        return answer
    parts, message = {}, None
    for event in json_objects(stdout):
        kind = event.get("type")
        if kind == "error":
            raise ReportedFailure
        if kind in ("tool_use", "reasoning"):
            parts.clear()
        part = event.get("part")
        if (kind == "step_finish" and isinstance(part, dict)
                and part.get("reason") in ("tool-calls", "tool_calls")):
            parts.clear()
        if (kind == "text" and isinstance(part, dict) and part.get("type") == "text"
                and isinstance(part.get("text"), str) and isinstance(part.get("messageID"), str)
                and isinstance(part.get("id"), str)):
            if part["messageID"] != message:
                message = part["messageID"]
                parts.clear()
            parts[part["id"]] = part["text"]
    return "\n".join(parts.values())
