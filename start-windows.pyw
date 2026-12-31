"""Double-click this file to start Bao OS in the Windows notification area."""
from pathlib import Path
import subprocess
import sys


if __name__ == "__main__":
    from bao_os.windows_tray import error

    try:
        python = Path(sys.executable).with_name("python.exe")
        subprocess.Popen(
            [str(python), "-B", "-m", "bao_os", "--tray", *sys.argv[1:]],
            cwd=Path(__file__).resolve().parent,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except OSError as exc:
        error(f"{exc}\n\n可用 start-windows.bat 排查。Run start-windows.bat to troubleshoot.")
