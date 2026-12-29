import json
import math
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path


def parse_answer(stdout, output):
    if output["mode"] == "text":
        return stdout
    lines = stdout.splitlines() if output["mode"] == "jsonl" else [stdout]
    answers = []
    for line in lines:
        if not line.strip() and output["mode"] == "jsonl":
            continue
        value = json.loads(line)
        for key in output["field"].split("."):
            if not isinstance(value, dict) or key not in value:
                break
            value = value[key]
        else:
            if not isinstance(value, str):
                raise ValueError("answer field must contain a string")
            answers.append(value)
    if not answers:
        raise ValueError("answer field missing")
    return "".join(answers)


def resolve_executable(adapter, operation):
    program = adapter[operation][0]
    if program == "@python":
        return program
    found = shutil.which(program)
    if found or os.path.dirname(program):
        return found
    candidates = [Path(directory).expanduser() / program for directory in
                  ("~/.local/bin", "/opt/homebrew/bin", "/usr/local/bin")]
    if program == adapter.get("run", [None])[0]:
        candidates.extend(Path(path).expanduser() for path in adapter.get("locations", []))
    return next((str(path) for path in candidates if shutil.which(path)), None)


def command_template(adapter, operation):
    if operation not in adapter:
        return None
    program = resolve_executable(adapter, operation)
    if program is None:
        return None
    return expand_command(adapter[operation], program if program == "@python" else os.path.abspath(program))


def expand_command(command, program):
    app_root = str(Path(__file__).resolve().parents[1])
    args = [arg.replace("{app_root}", app_root) for arg in command[1:]]
    prefix = [sys.executable, "-B", "-X", "utf8"] if program == "@python" else [program]
    return prefix + args


def run_agent(adapter, operation="run", *, prompt="", cwd=None, timeout=60, cancel=None, env=None, command=None):
    if operation not in ("run", "run_edit", "detect", "login_check", "quota"):
        raise ValueError("invalid operation")
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("timeout must be positive and finite")
    result = dict(status="unavailable", answer=None, stdout="", stderr="", returncode=None, error=None)
    if operation not in adapter:
        return result
    if cancel is not None and cancel.is_set():
        result["status"] = "cancelled"
        return result
    argv = list(command) if command is not None else expand_command(
        adapter[operation], resolve_executable(adapter, operation) or adapter[operation][0]
    )
    input_data = None
    if operation in ("run", "run_edit"):
        if adapter["input"] == "stdin":
            input_data = prompt.encode("utf-8")
        else:
            argv[argv.index("{prompt}")] = prompt
    deadline = time.monotonic() + timeout
    try:
        process = subprocess.Popen(
            argv, cwd=cwd, env=env, shell=False, start_new_session=True,
            stdin=subprocess.PIPE if input_data is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
    except (OSError, ValueError) as exc:
        result.update(status="error", error=str(exc))
        return result
    status = "ok"
    try:
        while True:
            remaining = deadline - time.monotonic()
            if cancel is not None and cancel.is_set():
                status = "cancelled"
                break
            if remaining <= 0:
                status = "timeout"
                break
            try:
                stdout, stderr = process.communicate(input_data, timeout=min(0.1, remaining))
                break
            except subprocess.TimeoutExpired:
                input_data = None
    finally:
        if status != "ok" or sys.exc_info()[0] is not None:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            try:
                stdout, stderr = process.communicate(timeout=1)
            except subprocess.TimeoutExpired as exc:
                stdout, stderr = exc.output or b"", exc.stderr or b""
                process.stdout.close()
                process.stderr.close()
                process.wait()
    result.update(status=status, stdout=stdout.decode("utf-8", "replace"),
                  stderr=stderr.decode("utf-8", "replace"), returncode=process.returncode)
    if status != "ok":
        return result
    if process.returncode:
        result["status"] = "error"
    elif operation in ("run", "run_edit"):
        try:
            result["answer"] = parse_answer(result["stdout"], adapter["output"])
        except ValueError as exc:
            result.update(status="error", error=str(exc))
    return result
