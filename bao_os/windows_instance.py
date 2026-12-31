"""Discover the ready Windows instance over a directory-specific local named pipe."""
from contextlib import contextmanager
import ctypes as c
from ctypes import wintypes as w
import hashlib
import hmac
from http.client import HTTPConnection, HTTPException
import json
import os
import queue
import threading
import time


kernel = c.WinDLL("kernel32", use_last_error=True)
kernel.CreateNamedPipeW.restype = w.HANDLE
kernel.CreateNamedPipeW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, w.DWORD, w.DWORD, w.DWORD, w.DWORD, w.LPVOID]
kernel.ConnectNamedPipe.argtypes = [w.HANDLE, w.LPVOID]
kernel.WriteFile.argtypes = [w.HANDLE, w.LPCVOID, w.DWORD, c.POINTER(w.DWORD), w.LPVOID]
kernel.PeekNamedPipe.argtypes = [w.HANDLE, w.LPVOID, w.DWORD, w.LPVOID, w.LPVOID, w.LPVOID]
kernel.DisconnectNamedPipe.argtypes = [w.HANDLE]
kernel.CloseHandle.argtypes = [w.HANDLE]
INVALID_HANDLE = c.c_void_p(-1).value


def _address(directory):
    directory_id = hashlib.sha256(os.path.normcase(directory).encode("utf-8")).hexdigest()
    return rf"\\.\pipe\BaoOS-{directory_id}"


@contextmanager
def publish(directory, port, token):
    proof = hashlib.sha256(token.encode()).hexdigest()
    message = f"{port:05d} {proof}\n".encode("ascii")
    # One local-only connection, reserved exclusively by the directory lock holder.
    handle = kernel.CreateNamedPipeW(_address(directory), 0x00080003, 0x0000000F,
                                     1, 512, 0, 0, None)
    if handle == INVALID_HANDLE:
        raise c.WinError(c.get_last_error())
    stopping = threading.Event()

    def serve():
        while not stopping.is_set():
            if not kernel.ConnectNamedPipe(handle, None):
                error = c.get_last_error()
                if error != 535:  # ERROR_PIPE_CONNECTED
                    if error == 232:  # ERROR_NO_DATA
                        kernel.DisconnectNamedPipe(handle)
                    stopping.wait(0.05)
                    continue
            kernel.WriteFile(handle, message, len(message), c.byref(w.DWORD()), None)
            # Leave the message available until the client has read and closed its end.
            deadline = time.monotonic() + 0.5
            while time.monotonic() < deadline and kernel.PeekNamedPipe(handle, None, 0, None, None, None):
                if stopping.wait(0.02):
                    break
            kernel.DisconnectNamedPipe(handle)

    worker = threading.Thread(target=serve)
    try:
        worker.start()
        yield
    finally:
        stopping.set()
        if worker.ident is not None:
            worker.join()
        kernel.CloseHandle(handle)


def _verify(directory):
    with open(_address(directory), "rb", buffering=0) as pipe:
        port_text, proof = pipe.read(71).decode("ascii").split()
    port = int(port_text)
    if not 1 <= port <= 65535 or len(proof) != 64:
        return None
    connection = HTTPConnection("127.0.0.1", port, timeout=0.25)
    try:
        connection.request("GET", "/api/session")
        with connection.getresponse() as response:
            if response.status != 200:
                return None
            session = json.loads(response.read(262144))
    finally:
        connection.close()
    if not isinstance(session, dict):
        return None
    token, data_dir = session.get("token"), session.get("data_dir")
    if (isinstance(token, str) and isinstance(data_dir, str)
            and hmac.compare_digest(hashlib.sha256(token.encode()).hexdigest(), proof)
            and os.path.normcase(data_dir) == os.path.normcase(directory)):
        return f"http://127.0.0.1:{port}/"
    return None


def find_ready(directory):
    deadline = time.monotonic() + 5
    found = queue.Queue()

    def search():
        while time.monotonic() < deadline:
            try:
                url = _verify(directory)
                if url:
                    found.put(url)
                    return
            except (OSError, ValueError, HTTPException):
                pass
            time.sleep(0.1)

    # Bound waiting even if an unrelated local listener stops responding mid-request.
    threading.Thread(target=search, daemon=True).start()
    try:
        return found.get(timeout=5)
    except queue.Empty:
        return None
