"""Data allowed to leave the process boundary as a run result."""

import json

from .invocation import TOOL_EVENTS, TOOL_SCOPE, model_id

SAFE_ERRORS = frozenset({
    "没有收到有效答复", "接入尚未启用", "改文件需要编辑命令和明确的工作目录",
    "运行进程已中断", "应用重启，运行已中断", "没有能力和额度符合要求的 AI", "复核未开始",
    "复核结论须为 accepted 或 rejected",
    "所选模型或思考强度不可用",
})


def failure_text(error):
    return error if isinstance(error, str) and error in SAFE_ERRORS else "没有收到有效答复"


def public_result(result):
    clean = {
        field: result[field] for field in (
            "status", "answer", "returncode", "error_code", "launch_error", "retry_after",
            "quota_remaining", "verdict", "reason", "note",
        ) if field in result
    }
    for field in ("stdout", "stderr"):
        if field in result:
            clean[field] = ""
    error = result.get("error")
    if result["status"] != "ok":
        clean["answer"] = None
        clean["error"] = failure_text(error)
    elif "error" in result:
        clean["error"] = None
    if isinstance(result.get("invocation"), dict):
        evidence = result["invocation"]
        duration = evidence.get("duration_ms")
        clean["invocation"] = {
            "agent_id": evidence.get("agent_id"),
            "operation": evidence.get("operation"),
            "status": result["status"],
            "duration_ms": duration if type(duration) is int and duration >= 0 else None,
            "config_source": evidence.get("config_source")
            if evidence.get("config_source") in ("default", "isolated", "user") else None,
            "requested_model": model_id(evidence.get("requested_model")),
            "reported_model": model_id(evidence.get("reported_model")),
            "reasoning_effort": evidence.get("reasoning_effort")
            if evidence.get("reasoning_effort") in ("low", "medium", "high") else None,
            "tool_scope": _allowed_values(evidence.get("tool_scope"), TOOL_SCOPE),
            "tool_events": _allowed_values(evidence.get("tool_events"), TOOL_EVENTS),
        }
    return clean


def _allowed_values(values, allowed):
    if not isinstance(values, list):
        return None
    return sorted({value for value in values if isinstance(value, str) and value in allowed})


def stored_invocation(value):
    if value is None:
        return None
    return public_result(json.loads(value)).get("invocation")
