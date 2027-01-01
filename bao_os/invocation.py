"""The limited metadata Bao OS records about one CLI invocation."""
import re

from .cli_output import json_objects


MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,95}")
SECRET_PREFIXES = ("sk-", "ghp_", "gho_", "github_pat_", "xoxb-", "xoxp-")
ACCESS_KEY_ID = re.compile(r"(?:AKIA|ASIA)[A-Z0-9]{16}")
JWT = re.compile(r"eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+")
TOOL_SCOPE = {
    "Read", "Glob", "Grep", "Edit", "Write", "WebSearch", "WebFetch",
    "read-only", "workspace-write", "tools-denied",
}
TOOL_EVENTS = {
    "command_execution", "file_change", "web_search", "mcp_tool_call",
    "file_read", "file_search", "tool_use",
}


def model_id(value):
    if not isinstance(value, str) or not MODEL_ID.fullmatch(value):
        return None
    if any(part.lower().startswith(SECRET_PREFIXES) or ACCESS_KEY_ID.fullmatch(part) or JWT.fullmatch(part)
           for part in value.split("/")):
        return None
    return value


def _option(argv, *names):
    for index, arg in enumerate(argv):
        name, sep, value = arg.partition("=")
        if name in names:
            if sep:
                return value
            if index + 1 < len(argv):
                return argv[index + 1]
    return None


def requested(argv, *, short_model=False):
    options = []
    for arg in argv[1:]:
        if arg in ("--", "--prompt", "{prompt}", "-"):
            break
        options.append(arg)
    sources = _option(options, "--setting-sources")
    enabled_tools = _option(options, "--tools")
    sandbox = _option(options, "--sandbox")
    model = _option(options, "--model", "-m") if short_model else _option(options, "--model")
    effort = _option(options, "--effort")
    scope = None
    if enabled_tools is not None:
        scope = sorted(TOOL_SCOPE.intersection(enabled_tools.split(",")))
    elif sandbox in ("read-only", "workspace-write"):
        scope = [sandbox]
    return {
        "requested_model": model_id(model),
        "reasoning_effort": effort if effort in ("low", "medium", "high") else None,
        "config_source": {"": "isolated", "user": "user"}.get(sources),
        "tool_scope": scope,
    }


def reported(stdout, profile):
    models, events = set(), set()
    if profile in ("claude-result", "codex-events", "opencode-events"):
        for event in json_objects(stdout):
            kind = event.get("type")
            if profile == "claude-result" and kind == "result":
                usage = event.get("modelUsage")
                if isinstance(usage, dict):
                    models.update(usage)
            elif profile == "codex-events":
                item = event.get("item")
                if kind == "item.completed" and isinstance(item, dict) and isinstance(item.get("type"), str):
                    if item["type"] in TOOL_EVENTS:
                        events.add(item["type"])
            elif profile == "opencode-events" and kind == "tool_use":
                part = event.get("part")
                if isinstance(part, dict) and part.get("type") == "tool":
                    events.add("tool_use")
    return {
        "reported_model": model_id(next(iter(models))) if len(models) == 1 else None,
        "tool_events": sorted(events) if events else None,
    }


def describe(agent_id, operation, result, *, builtin=False):
    evidence = result.get("invocation", {})
    scope = evidence.get("tool_scope")
    if builtin and agent_id == "opencode":
        scope = ["tools-denied"]
    config_source = evidence.get("config_source") if builtin else None
    if builtin and agent_id not in ("echo", "organize") and config_source is None and result.get("duration_ms") is not None:
        config_source = "default"
    return {
        "agent_id": agent_id, "operation": operation, "status": result["status"],
        "duration_ms": result.get("duration_ms"), "config_source": config_source,
        "requested_model": evidence.get("requested_model"), "reported_model": evidence.get("reported_model"),
        "reasoning_effort": evidence.get("reasoning_effort"),
        "tool_scope": scope, "tool_events": evidence.get("tool_events"),
    }
