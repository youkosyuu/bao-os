import argparse
import os
from pathlib import Path
import threading
import webbrowser

from contextlib import nullcontext

from .server import Application, make_server
from .system import WINDOWS, DataDirectoryInUse, lock_data_directory

if WINDOWS:
    from . import windows_instance


def main():
    parser = argparse.ArgumentParser(description="Bao OS")
    parser.add_argument("--data-dir", type=Path, default=Path.home() / ".bao-os")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--reuse-instance", action="store_true", help="Open the running instance for this data directory")
    parser.add_argument("--tray", action="store_true", help="Manage Bao OS from the Windows notification area")
    options = parser.parse_args()
    if (options.tray or options.reuse_instance) and not WINDOWS:
        parser.error("--tray and --reuse-instance are available on Windows")
    if options.tray:
        from . import windows_tray

        try:
            run(options, windows_tray)
        except (Exception, SystemExit) as exc:
            windows_tray.error(f"{exc}\n\n可用 start-windows.bat 排查。Run start-windows.bat to troubleshoot.")
            raise SystemExit(1)
    else:
        run(options)


def run(options, tray=None):
    os.umask(0o077)  # On Windows the user's own folder is already closed to other users.
    os.environ.setdefault("NoDefaultCurrentDirectoryInExePath", "1")  # Windows: never run a program from the current folder.
    try:
        data_dir = options.data_dir.resolve()
        data_dir.mkdir(parents=True, exist_ok=True)
        lock = lock_data_directory(data_dir)
    except DataDirectoryInUse:
        if options.reuse_instance or tray:
            url = windows_instance.find_ready(data_dir)
            if url is None:
                raise SystemExit("现有 Bao OS 尚未就绪，请稍后重试。The running Bao OS instance is not ready. Try again.")
            print(url, flush=True)
            if tray and not options.no_browser:
                tray.open_page(url)
            elif not options.no_browser:
                webbrowser.open(url)
            return
        raise SystemExit(f"Bao OS 已在使用此数据目录。Bao OS is already running in this data directory: {data_dir}")
    except (OSError, RuntimeError) as exc:
        raise SystemExit(f"无法锁定数据目录，请检查路径和权限。Cannot lock the data directory. "
                         f"Check its path and permissions: {exc}")
    root = Path(__file__).resolve().parent.parent
    with lock:
        app = Application(root, data_dir / "runs.sqlite3")
        try:
            with make_server(app, options.port) as server:
                url = f"http://127.0.0.1:{server.server_port}/"
                discovery = windows_instance.publish(data_dir, server.server_port, app.token) if WINDOWS else nullcontext()
                with discovery:
                    if tray:
                        background = threading.Thread(target=server.serve_forever)
                        background.start()
                        try:
                            tray.run(app, url, open_browser=not options.no_browser)
                        finally:
                            server.shutdown()
                            background.join()
                    else:
                        print(url, flush=True)
                        if not options.no_browser:
                            threading.Thread(target=webbrowser.open, args=(url,), daemon=True).start()
                        server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            app.close()


if __name__ == "__main__":
    main()
