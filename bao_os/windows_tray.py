"""Windows notification area UI. Imported only for the desktop entry point."""
import ctypes as c
from ctypes import wintypes as w
import webbrowser


user = c.WinDLL("user32", use_last_error=True)
shell = c.WinDLL("shell32", use_last_error=True)
kernel = c.WinDLL("kernel32", use_last_error=True)
WNDPROC = c.WINFUNCTYPE(w.LPARAM, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
TRAY_EVENT = 0x8001
MENU_OPEN, MENU_COPY, MENU_EXIT = 1, 2, 3
WINDOW_CLASS = "BaoOS.Tray"


class WindowClass(c.Structure):
    _fields_ = [
        ("style", w.UINT), ("proc", WNDPROC), ("class_extra", c.c_int),
        ("window_extra", c.c_int), ("instance", w.HINSTANCE), ("icon", w.HICON),
        ("cursor", w.HANDLE), ("background", w.HBRUSH), ("menu", w.LPCWSTR), ("name", w.LPCWSTR),
    ]


class NotifyIcon(c.Structure):
    _fields_ = [
        ("size", w.DWORD), ("window", w.HWND), ("id", w.UINT), ("flags", w.UINT),
        ("callback", w.UINT), ("icon", w.HICON), ("tip", w.WCHAR * 128),
        ("state", w.DWORD), ("state_mask", w.DWORD), ("info", w.WCHAR * 256),
        ("version", w.UINT), ("info_title", w.WCHAR * 64), ("info_flags", w.DWORD),
        ("guid", c.c_byte * 16), ("balloon_icon", w.HICON),
    ]


def _bind(dll, name, result, *arguments):
    function = getattr(dll, name)
    function.restype, function.argtypes = result, arguments
    return function


module_handle = _bind(kernel, "GetModuleHandleW", w.HMODULE, w.LPCWSTR)
register = _bind(user, "RegisterClassW", w.ATOM, c.POINTER(WindowClass))
create = _bind(user, "CreateWindowExW", w.HWND, w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD,
               c.c_int, c.c_int, c.c_int, c.c_int, w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID)
destroy = _bind(user, "DestroyWindow", w.BOOL, w.HWND)
default_proc = _bind(user, "DefWindowProcW", w.LPARAM, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
load_icon = _bind(user, "LoadIconW", w.HICON, w.HINSTANCE, c.c_void_p)
notify = _bind(shell, "Shell_NotifyIconW", w.BOOL, w.DWORD, c.POINTER(NotifyIcon))
get_message = _bind(user, "GetMessageW", w.BOOL, c.POINTER(w.MSG), w.HWND, w.UINT, w.UINT)
dispatch = _bind(user, "DispatchMessageW", w.LPARAM, c.POINTER(w.MSG))
message_box = _bind(user, "MessageBoxW", c.c_int, w.HWND, w.LPCWSTR, w.LPCWSTR, w.UINT)
new_menu = _bind(user, "CreatePopupMenu", w.HMENU)
append_item = _bind(user, "AppendMenuW", w.BOOL, w.HMENU, w.UINT, w.WPARAM, w.LPCWSTR)
cursor_pos = _bind(user, "GetCursorPos", w.BOOL, c.POINTER(w.POINT))
foreground = _bind(user, "SetForegroundWindow", w.BOOL, w.HWND)
track_menu = _bind(user, "TrackPopupMenu", w.BOOL, w.HMENU, w.UINT,
                   c.c_int, c.c_int, c.c_int, w.HWND, w.LPVOID)
destroy_menu = _bind(user, "DestroyMenu", w.BOOL, w.HMENU)
post_message = _bind(user, "PostMessageW", w.BOOL, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
register_message = _bind(user, "RegisterWindowMessageW", w.UINT, w.LPCWSTR)
open_clipboard = _bind(user, "OpenClipboard", w.BOOL, w.HWND)
empty_clipboard = _bind(user, "EmptyClipboard", w.BOOL)
close_clipboard = _bind(user, "CloseClipboard", w.BOOL)
set_clipboard = _bind(user, "SetClipboardData", w.HANDLE, w.UINT, w.HANDLE)
allocate = _bind(kernel, "GlobalAlloc", w.HGLOBAL, w.UINT, c.c_size_t)
lock_memory = _bind(kernel, "GlobalLock", w.LPVOID, w.HGLOBAL)
unlock_memory = _bind(kernel, "GlobalUnlock", w.BOOL, w.HGLOBAL)
free_memory = _bind(kernel, "GlobalFree", w.HGLOBAL, w.HGLOBAL)


def _check(result):
    if not result:
        raise c.WinError(c.get_last_error())
    return result


def error(text, window=None):
    message_box(window, text, "Bao OS", 0x00050010)  # foreground, topmost, error


def _copy(window, text):
    encoded = (text + "\0").encode("utf-16-le")
    handle = _check(allocate(2, len(encoded)))  # GMEM_MOVEABLE
    try:
        target = _check(lock_memory(handle))
        try:
            c.memmove(target, encoded, len(encoded))
        finally:
            unlock_memory(handle)
        _check(open_clipboard(window))
        try:
            _check(empty_clipboard())
            _check(set_clipboard(13, handle))  # CF_UNICODETEXT
            handle = None  # Clipboard now owns the memory.
        finally:
            close_clipboard()
    finally:
        if handle:
            free_memory(handle)


def open_page(url, window=None):
    try:
        if webbrowser.open(url):
            return
    except (webbrowser.Error, OSError):
        pass
    # A windowless second launch has no clipboard owner, so use a small hidden window.
    owner = window or create(0, "STATIC", "Bao OS", 0, 0, 0, 0, 0, None, None, module_handle(None), None)
    try:
        choice = message_box(owner, f"无法打开浏览器。复制地址？\nCould not open your browser. Copy the address?\n\n{url}",
                             "Bao OS", 0x00050124)
        if choice == 6:
            try:
                _copy(owner, url)
            except OSError:
                error(f"无法复制。Could not copy.\n\n{url}", owner)
    finally:
        if owner and not window:
            destroy(owner)


def _menu(window):
    menu = _check(new_menu())
    try:
        for action, label in (
            (MENU_OPEN, "打开 Bao OS / Open Bao OS"),
            (MENU_COPY, "复制地址 / Copy address"),
            (MENU_EXIT, "退出 / Exit"),
        ):
            _check(append_item(menu, 0, action, label))
        point = w.POINT()
        _check(cursor_pos(c.byref(point)))
        foreground(window)
        try:
            return track_menu(menu, 0x0102, point.x, point.y, 0, window, None)  # button, return command
        finally:
            post_message(window, 0, 0, 0)
    finally:
        destroy_menu(menu)


def run(app, url, *, open_browser):
    action = None
    taskbar_created = _check(register_message("TaskbarCreated"))

    @WNDPROC
    def procedure(window, event, wparam, lparam):
        nonlocal action
        if event == TRAY_EVENT:
            notification = lparam & 0xFFFF
            if notification == 0x007B:  # WM_CONTEXTMENU
                action = _menu
            elif notification in (0x0203, 0x0400, 0x0401):  # double-click, select, key select
                action = MENU_OPEN
            return 0
        if event == 0x0010:  # WM_CLOSE
            action = MENU_EXIT
            return 0
        if event == taskbar_created:
            action = _add_icon
            return 0
        return default_proc(window, event, wparam, lparam)

    handle = _check(module_handle(None))
    _check(register(c.byref(WindowClass(proc=procedure, instance=handle, name=WINDOW_CLASS))))
    window = _check(create(0, WINDOW_CLASS, "Bao OS", 0, 0, 0, 0, 0, None, None, handle, None))
    title = f"Bao OS {url.split(':')[-1].rstrip('/')} · {app.data_dir}"
    icon = NotifyIcon(size=c.sizeof(NotifyIcon), window=window, id=1, flags=0x87,
                      callback=TRAY_EVENT, icon=load_icon(None, 32512), version=4,
                      tip=title.encode("utf-16-le")[:254].decode("utf-16-le", errors="ignore"))

    def _add_icon():
        if not notify(0, c.byref(icon)) or not notify(4, c.byref(icon)):
            raise OSError("无法使用 Windows 托盘。The Windows notification area is unavailable.")

    try:
        _add_icon()
        print(url, flush=True)
        if open_browser:
            open_page(url, window)
        message = w.MSG()
        while True:
            received = get_message(c.byref(message), None, 0, 0)
            if received == 0:
                break
            _check(received != -1)
            dispatch(c.byref(message))
            selected, action = action, None
            if selected is _add_icon:
                _add_icon()
            if selected is _menu:
                selected = _menu(window)
            if selected == MENU_OPEN:
                open_page(url, window)
            elif selected == MENU_COPY:
                try:
                    _copy(window, url)
                except OSError:
                    error(f"无法复制。Could not copy.\n\n{url}", window)
            elif selected == MENU_EXIT:
                with app.lock:
                    active = bool(app.jobs or app.background)
                if not active or message_box(
                    window, "仍有任务正在运行，退出会中断任务。确定退出？\n"
                            "Tasks are still running. Exit and interrupt them?",
                    "Bao OS", 0x00050124,
                ) == 6:
                    break
    finally:
        notify(2, c.byref(icon))
        destroy(window)
