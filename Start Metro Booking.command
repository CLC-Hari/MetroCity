#!/bin/bash
set -euo pipefail

cd "$(dirname "$0")/metro_booking_app"

alert() {
  osascript -e "display alert \"Metro Booking\" message \"$1\"" >/dev/null 2>&1 || true
  echo "$1"
}

if ! command -v python3 >/dev/null 2>&1; then
  alert "Install Python 3.10 or newer from https://www.python.org/downloads/ then open this file again."
  exit 1
fi

if ! python3 -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)'; then
  alert "Python 3.10 or newer is required. Install it from https://www.python.org/downloads/ then open this file again."
  exit 1
fi

if [ ! -x ".venv/bin/python" ]; then
  echo "First run is installing the app. This can take a few minutes."
  python3 -m venv .venv
  ".venv/bin/python" -m pip install -r requirements.txt
  ".venv/bin/python" -m playwright install chromium
fi

if [ ! -f ".env" ]; then
  cp ".env.example" ".env"
fi

mkdir -p logs

already_running() {
  ".venv/bin/python" - <<'PY'
import socket
probe = socket.socket()
probe.settimeout(0.4)
try:
    probe.connect(("127.0.0.1", 8501))
except OSError:
    raise SystemExit(1)
finally:
    probe.close()
PY
}

if ! already_running; then
  echo "Opening Metro Booking."
  ".venv/bin/python" - <<'PY'
import subprocess
import sys
from pathlib import Path

log = Path("logs/startup.log")
handle = log.open("a", encoding="utf-8")
subprocess.Popen(
    [sys.executable, "-m", "streamlit", "run", "app.py", "--server.headless", "true"],
    stdout=handle,
    stderr=subprocess.STDOUT,
    start_new_session=True,
)
PY
  ready=0
  for _ in $(seq 1 40); do
    if already_running; then
      ready=1
      break
    fi
    sleep 0.5
  done
  if [ "$ready" -ne 1 ]; then
    alert "Metro Booking did not open. See metro_booking_app/logs/startup.log"
    exit 1
  fi
fi

open "http://127.0.0.1:8501"
echo "Metro Booking is open. You can close this window. Leave the Mac on through midnight."
