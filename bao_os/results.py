"""Data allowed to leave the process boundary as a run result."""


SAFE_ERRORS = frozenset({
    "没有收到有效答复", "接入尚未启用", "改文件需要编辑命令和明确的工作目录",
    "运行进程已中断", "应用重启，运行已中断", "没有能力和额度符合要求的 AI", "复核未开始",
    "复核结论须为 accepted 或 rejected",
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
    return clean
