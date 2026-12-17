"""Open the booking app, or focus it if it is already running.

Double-click Metro Booking on the desktop. This file is what that icon runs.
"""

from __future__ import annotations

import ctypes
import socket
import subprocess
import sys
import time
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


def _popup(message: str) -> None:
    ctypes.windll.user32.MessageBoxW(0, message, "Metro Booking", 0x10)


def _start_server() -> subprocess.Popen:
    pythonw = ROOT / ".venv" / "Scripts" / "pythonw.exe"
    program = str(pythonw if pythonw.is_file() else Path(sys.executable))
    log_dir = ROOT / "logs"
    log_dir.mkdir(exist_ok=True)
    log_file = open(log_dir / "startup.log", "a", encoding="utf-8")
    return subprocess.Popen(
        [program, "-m", "streamlit", "run", "app.py", "--server.headless", "true"],
        cwd=ROOT,
        stdout=log_file,
        stderr=log_file,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def main() -> None:
    if not _already_running():
        proc = _start_server()
        for _ in range(40):
            if _already_running():
                break
            if proc.poll() is not None:
                _popup(
                    "Metro Booking stopped while starting.\n"
                    "See metro_booking_app\\logs\\startup.log"
                )
                return
            time.sleep(0.5)
        else:
            _popup(
                "Metro Booking did not open.\n"
                "See metro_booking_app\\logs\\startup.log"
            )
            return
    webbrowser.open(URL)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        _popup(str(exc))
        raise
