import argparse
import os
from pathlib import Path
import threading
import webbrowser

from .server import Application, make_server


def main():
    parser = argparse.ArgumentParser(description="Bao OS")
    parser.add_argument("--data-dir", type=Path, default=Path.home() / ".bao-os")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--no-browser", action="store_true")
    options = parser.parse_args()
    os.umask(0o077)  # On Windows the user's own folder is already closed to other users.
    os.environ.setdefault("NoDefaultCurrentDirectoryInExePath", "1")  # Windows: never run a program from the current folder.
    options.data_dir.mkdir(parents=True, exist_ok=True)
    root = Path(__file__).resolve().parent.parent
    app = Application(root, options.data_dir / "runs.sqlite3")
    with make_server(app, options.port) as server:
        url = f"http://127.0.0.1:{server.server_port}/"
        print(url, flush=True)
        if not options.no_browser:
            threading.Thread(target=webbrowser.open, args=(url,), daemon=True).start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            app.close()


if __name__ == "__main__":
    main()
