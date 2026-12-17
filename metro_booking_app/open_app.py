"""Open the booking app, or focus it if it is already running.

Double-click Metro Booking on the desktop. This file is what that icon runs.
"""

from __future__ import annotations

import socket
import subprocess
import sys
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
URL = "http://127.0.0.1:8501"


def _already_running() -> bool:
    probe = socket.socket()
    probe.settimeout(0.4)
    try:
        probe.connect(("127.0.0.1", 8501))
        return True
    except OSError:
        return False
    finally:
        probe.close()


def main() -> None:
    if _already_running():
        webbrowser.open(URL)
        return
    pythonw = ROOT / ".venv" / "Scripts" / "pythonw.exe"
    program = str(pythonw if pythonw.is_file() else Path(sys.executable))
    subprocess.Popen(
        [program, "-m", "streamlit", "run", "app.py"],
        cwd=ROOT,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


if __name__ == "__main__":
    main()
