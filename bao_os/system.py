"""Everything that Windows does differently: finding, starting and stopping programs, and links."""
import errno
import os
import re
import shutil
import signal
import stat
import subprocess
import threading
from pathlib import Path

WINDOWS = os.name == "nt"
EXTENSIONS = (".exe", ".com", ".cmd", ".bat")
SCRIPTS = (".cmd", ".bat")
COMMAND_LINE_LIMIT = 32766
PROGRAM_FOLDERS = ("~/.local/bin", "~/AppData/Roaming/npm") if WINDOWS else (
    "~/.local/bin", "/opt/homebrew/bin", "/usr/local/bin")
SCRIPT_REFUSED = "这款工具由 .cmd 脚本启动，Windows 会改坏问题里的符号。请改用它的 .exe 版本。"
TOO_LONG = "问题太长，超过了 Windows 一条命令的长度上限。请缩短问题或减少共用记忆。"


class DataDirectoryInUse(Exception):
    pass


def lock_data_directory(directory):
    """Return an open file that holds the instance lock until it is closed."""
    lock = (directory / ".instance.lock").open("a+b")
    try:
        if WINDOWS:
            import msvcrt

            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BaseException as exc:
        lock.close()
        if isinstance(exc, OSError) and exc.errno in (errno.EACCES, errno.EAGAIN):
            raise DataDirectoryInUse from exc
        raise
    # Keep the file in place so all processes contend for the same file.
    return lock


def find(program):
    """Like shutil.which, but on Windows never the extensionless script that npm puts beside the .cmd file."""
    found = shutil.which(program)
    if not WINDOWS or found and found.lower().endswith(EXTENSIONS):
        return found
    base = found or (program if os.path.dirname(program) else None)
    return next((base + end for end in EXTENSIONS if os.path.isfile(base + end)), None) if base else None


def script_target(text, folder):
    """The command inside a .cmd file written by npm, or None when the file is something else.

    A .cmd file runs through cmd.exe, which gives & | % and line breaks in a question a meaning of
    their own. Starting the program behind it directly avoids that.
    """
    match = re.search(r'^(?:.*&\s*)?("%_prog%"\s+)?([^"\r\n]*)"%(?:~dp0|dp0%)\\?([^"%\r\n]+)"\s+%\*\s*$', text, re.M)
    if not match:
        return None
    runner, options, target = match.groups()
    if runner and not re.search(r'SET\s+"_prog=node"', text, re.I):  # npm also wraps bash, bun and Python programs.
        return None
    path = os.path.join(folder, *target.split("\\"))
    if runner is None and options.strip() != "node":
        return [path] if not options.strip() and target.lower().endswith(".exe") else None
    if runner is None:
        options = ""
    beside = os.path.join(folder, "node.exe")
    node = beside if os.path.isfile(beside) else shutil.which("node")
    return [node, *options.split(), path] if node else None


def launcher(program):
    """The words that start this program."""
    if WINDOWS and program.lower().endswith(SCRIPTS):
        try:
            text = Path(program).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return [program]
        return script_target(text, os.path.dirname(program)) or [program]
    return [program]


def refusal(argv):
    """Why Windows cannot pass this command on unchanged, or None."""
    if argv[0].lower().endswith(SCRIPTS) and any(not re.fullmatch(r"[\w@+=:,./\\ -]*", arg, re.A) for arg in argv[1:]):
        return SCRIPT_REFUSED
    if len(subprocess.list2cmdline(argv).encode("utf-16-le")) // 2 > COMMAND_LINE_LIMIT:
        return TOO_LONG
    return None


def own_group():
    """Options that let kill_tree stop a program together with everything it started."""
    if WINDOWS:
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW}
    return {"start_new_session": True}


_job = None
_job_lock = threading.Lock()


def _make_job():
    """A Windows job object that ends its members when Bao OS ends, even if the window was just closed."""
    import ctypes
    from ctypes import wintypes

    class Basic(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD)]

    class Extended(ctypes.Structure):
        _fields_ = [("Basic", Basic), ("IoCounters", ctypes.c_uint64 * 6),
                    ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    handle = kernel.CreateJobObjectW(None, None)
    limits = Extended()
    limits.Basic.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not handle or not kernel.SetInformationJobObject(handle, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
        raise ctypes.WinError(ctypes.get_last_error())
    return kernel, handle


def adopt(process):
    """Make sure the program cannot outlive Bao OS. On other systems the documents say to press Ctrl+C."""
    global _job
    if not WINDOWS:
        return
    with _job_lock:
        if _job is None:
            try:
                _job = _make_job()
            except OSError:  # Then only Ctrl+C and the stop buttons end a working AI.
                _job = ()
    if not _job:
        return
    kernel, handle = _job
    kernel.AssignProcessToJobObject(handle, int(process._handle))  # Fails only when the program has already ended.


def kill_tree(process):
    if not WINDOWS:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        return
    taskkill = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "taskkill.exe")
    try:
        subprocess.run([taskkill, "/F", "/T", "/PID", str(process.pid)], timeout=10,
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       creationflags=subprocess.CREATE_NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        pass
    process.kill()


def is_link(path):
    """Symbolic links, and on Windows also junctions, which need no special rights to make.

    A path that cannot be looked at counts as one, so that nobody follows it.
    """
    try:
        info = os.lstat(path)
    except OSError:
        return True
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))


def read_inside(base, parts):
    """A regular file below base, for systems that cannot open one folder relative to another."""
    path = Path(base).resolve()
    for part in parts:
        if part in {"", ".", ".."} or re.search(r'[\\/:\0]', part):
            raise FileNotFoundError(part)
        path = path / part
        if is_link(path):
            raise FileNotFoundError(part)
    before = os.lstat(path)
    if not stat.S_ISREG(before.st_mode):
        raise FileNotFoundError(parts[-1])
    with path.open("rb") as stream:
        if not os.path.samestat(before, os.fstat(stream.fileno())):
            raise FileNotFoundError(parts[-1])
        return stream.read()
