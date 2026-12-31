import json
import math
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from . import system
from .cli_output import PROFILES, ReportedFailure, final_answer
from .invocation import reported, requested


def parse_answer(stdout, output):
    if output["mode"] in PROFILES:
        return final_answer(stdout, output["mode"])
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
    found = system.find(program)
    if found or os.path.dirname(program):
        return found
    candidates = [Path(directory).expanduser() / program for directory in system.PROGRAM_FOLDERS]
    if program == adapter.get("run", [None])[0]:
        candidates.extend(Path(path).expanduser() for path in adapter.get("locations", []))
    return next(filter(None, (system.find(str(path)) for path in candidates)), None)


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
    prefix = [sys.executable, "-B", "-X", "utf8"] if program == "@python" else system.launcher(program)
    return prefix + args


def run_agent(adapter, operation="run", *, prompt="", cwd=None, timeout=60, cancel=None, env=None, command=None):
    if operation not in ("run", "run_edit", "detect", "login_check", "quota"):
        raise ValueError("invalid operation")
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("timeout must be positive and finite")
    result = dict(status="unavailable", answer=None, stdout="", stderr="", returncode=None, error=None,
                  launch_error=None, error_code=None)
    if operation not in adapter:
        return result
    if cancel is not None and cancel.is_set():
        result["status"] = "cancelled"
        return result
    argv = list(command) if command is not None else expand_command(
        adapter[operation], resolve_executable(adapter, operation) or adapter[operation][0]
    )
    is_run = operation in ("run", "run_edit")
    if is_run:
        # Inspect the resolved command before substituting any prompt.
        program = Path(argv[0]).stem.lower()
        result["invocation"] = requested(argv, short_model=program in ("claude", "codex", "opencode"))
    input_data = None
    if operation in ("run", "run_edit"):
        if adapter["input"] == "stdin":
            input_data = prompt.encode("utf-8")
        else:
            argv[argv.index("{prompt}")] = prompt
    refused = system.refusal(argv) if system.WINDOWS else None
    if refused:
        result.update(status="error", error=refused, launch_error="failed")
        return result
    deadline = time.monotonic() + timeout
    stdin = subprocess.PIPE if input_data is not None else subprocess.DEVNULL
    held = None
    try:
        if system.WINDOWS and input_data is not None:
            # Writing to a pipe blocks there until the program reads, so a stuck program could never be stopped.
            stdin = held = tempfile.TemporaryFile()
            held.write(input_data)
            held.seek(0)
            input_data = None
        started = time.monotonic()
        process = subprocess.Popen(
            argv, cwd=cwd, env=env, shell=False, stdin=stdin,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, **system.own_group(),
        )
        system.adopt(process)
    except FileNotFoundError as exc:
        result.update(status="error", error=str(exc), launch_error="not_found")
        return result
    except PermissionError as exc:
        result.update(status="error", error=str(exc), launch_error="permission")
        return result
    except (OSError, ValueError) as exc:
        result.update(status="error", error=str(exc), launch_error="failed")
        return result
    finally:
        if held is not None:
            held.close()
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
            system.kill_tree(process)
            try:
                stdout, stderr = process.communicate(timeout=1)
            except subprocess.TimeoutExpired as exc:
                stdout, stderr = exc.output or b"", exc.stderr or b""
                if not system.WINDOWS:  # There a reading thread still holds them, and closing would wait for it.
                    process.stdout.close()
                    process.stderr.close()
                process.wait()
    if is_run:
        result["duration_ms"] = int((time.monotonic() - started) * 1000)
    if system.WINDOWS:
        stdout, stderr = stdout.replace(b"\r\n", b"\n"), stderr.replace(b"\r\n", b"\n")
    result.update(status=status, stdout=stdout.decode("utf-8", "replace"),
                  stderr=stderr.decode("utf-8", "replace"), returncode=process.returncode)
    if is_run:
        result["invocation"].update(reported(result["stdout"], adapter["output"]["mode"]))
    if status != "ok":
        return result
    if process.returncode:
        result["status"] = "error"
    elif operation in ("run", "run_edit"):
        try:
            result["answer"] = parse_answer(result["stdout"], adapter["output"])
        except ReportedFailure:
            result["status"] = "error"
        except ValueError as exc:
            result.update(status="error", error=str(exc), error_code="INVALID_OUTPUT")
    return result
