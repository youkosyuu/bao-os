"""Model/effort combinations supported by verified CLI versions."""
import re


VERSIONS = {
    "claude-code": re.compile(r"(\d+\.\d+\.\d+) \(Claude Code\)"),
    "codex": re.compile(r"codex-cli (\d+\.\d+\.\d+)"),
    "opencode": re.compile(r"opencode v(\d+\.\d+\.\d+)"),
}
EFFORTS = ("low", "medium", "high")
PROFILES = {
    ("claude-code", "2.1.323"): {"sonnet": EFFORTS},
    ("codex", "0.180.0"): {"gpt-5.5": EFFORTS},
}
DEFAULT = (None, None)


def detected_version(key, result):
    pattern = VERSIONS.get(key)
    if pattern and result["status"] == "ok":
        match = pattern.fullmatch((result.get("stdout") or "").strip())
        if match:
            return match[1]
    return None


def compatible(key, version, selection):
    model, effort = selection
    if model is None:
        return effort is None
    profile = PROFILES.get((key, version), {})
    return isinstance(model, str) and model in profile and (effort is None or effort in profile[model])


def listing(key, version, selection):
    profile = PROFILES.get((key, version), {})
    reason = None
    if selection != DEFAULT and not compatible(key, version, selection):
        reason = "selection_unavailable"
    elif not version and key in VERSIONS:
        reason = "scan_version"
    elif not profile:
        reason = "unverified_combinations"
    return {"model": selection[0], "effort": selection[1], "version": version, "choices": profile, "reason": reason}


def apply(command, selection):
    if command is None or selection == DEFAULT:
        return command
    model, effort = selection
    flags = ["--model", model]
    if effort is not None:
        flags += ["--effort", effort]
    # Claude's prompt follows --. Codex reads stdin when its final argument is "-".
    position = command.index("--") if "--" in command else len(command) - int(command[-1] == "-")
    return command[:position] + flags + command[position:]
