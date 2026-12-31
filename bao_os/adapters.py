import json
import re
from urllib.parse import urlsplit

from .cli_output import PROFILES

FIELDS = {"name", "detect", "login_check", "run", "input", "output",
          "capabilities", "install_url", "login_url"}


def validate_adapter(data):
    if not isinstance(data, dict) or not FIELDS <= data.keys() <= FIELDS | {"quota", "locations", "quota_output", "tested", "documentation", "cost_note", "run_edit"}:
        raise ValueError("invalid adapter fields")
    if not isinstance(data["name"], str) or not data["name"].strip():
        raise ValueError("name must be nonempty")
    for field in {"detect", "login_check", "run", "run_edit", "quota"} & data.keys():
        argv = data[field]
        if not isinstance(argv, list) or not argv or not argv[0] or not all(
            isinstance(arg, str) and "\0" not in arg for arg in argv
        ):
            raise ValueError(f"{field} must be a nonempty argv array")
        if field not in ("run", "run_edit") and any("{prompt}" in arg for arg in argv):
            raise ValueError(f"{field} cannot interpolate a prompt")
    locations = data.get("locations", [])
    if not isinstance(locations, list) or not all(
        isinstance(path, str) and re.match(r"/|~/|[A-Za-z]:[\\/]", path) and "\0" not in path
        for path in locations
    ):
        raise ValueError("invalid locations")
    for field, keys in (("quota_output", {"remaining", "resets_at"}),
                        ("tested", {"date", "note"}),
                        ("documentation", {"date", "command_url"})):
        if field in data and (
            not isinstance(data[field], dict) or data[field].keys() != keys
            or not all(isinstance(value, str) and value for value in data[field].values())
        ):
            raise ValueError(f"invalid {field}")
    if "cost_note" in data and not isinstance(data["cost_note"], str):
        raise ValueError("invalid cost_note")
    mode = data["input"]
    for field in {"run", "run_edit"} & data.keys():
        argv = data[field]
        count = sum(arg.count("{prompt}") for arg in argv)
        if mode not in ("stdin", "argument") or count != (mode == "argument") or (
            count and "{prompt}" not in argv[1:]
        ):
            raise ValueError(f"{field}: argument mode requires one standalone prompt argument")
    output = data["output"]
    if not isinstance(output, dict) or output.get("mode") not in ("text", "json", "jsonl", *PROFILES):
        raise ValueError("invalid output mode")
    if output["mode"] in ("text", *PROFILES):
        if set(output) != {"mode"}:
            raise ValueError("this output mode takes no field")
    elif set(output) != {"mode", "field"} or not isinstance(output["field"], str) or not all(
        output["field"].split(".")
    ):
        raise ValueError("structured output requires a dotted field")
    caps = data["capabilities"]
    if not isinstance(caps, dict) or set(caps) != {"chat", "edit_files", "web", "draw"} or not all(
        type(value) is bool for value in caps.values()
    ):
        raise ValueError("all four capability flags must be boolean")
    if caps["edit_files"] != ("run_edit" in data):
        raise ValueError("edit_files and run_edit must be configured together")
    urls = [data["install_url"], data["login_url"]]
    if urls == [None, None]:
        return
    for url in urls:
        if not isinstance(url, str) or any(char.isspace() for char in url):
            raise ValueError("documentation URLs must use HTTPS")
        parsed = urlsplit(url)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username is not None:
            raise ValueError("documentation URLs must use HTTPS")


def load_adapters(directory):
    adapters = {}
    for path in sorted(directory.glob("*.json")):
        try:
            if not re.fullmatch(r"[a-z][a-z0-9_-]{0,47}", path.stem):
                raise ValueError("invalid adapter ID")
            data = json.loads(path.read_text(encoding="utf-8"))
            validate_adapter(data)
        except (OSError, ValueError) as exc:
            raise ValueError(f"{path.name}: {exc}") from exc
        adapters[path.stem] = data
    return adapters
