"""Small JSON files for the chat step, the morning watch, and the latest scan."""

from __future__ import annotations

import json
from pathlib import Path

from bot.common import ROOT, load_config

WATCH_PATH = ROOT / "watch.json"
STATE_PATH = ROOT / "whatsapp_state.json"
LAST_SCAN_PATH = ROOT / "last_scan.json"


def load_watch() -> dict:
    saved = _read(WATCH_PATH)
    whatsapp = {}
    schedule = {}
    try:
        loaded = load_config()
        whatsapp = loaded.get("whatsapp") or {}
        schedule = loaded.get("schedule") or {}
    except (OSError, ValueError):
        whatsapp = {}
        schedule = {}
    watch = {
        "enabled": bool(schedule.get("enabled", True)),
        "facility": schedule.get("facility") or whatsapp.get("facility") or "Badminton Court",
        "date_offset_days": int(schedule.get("date_offset_days") or whatsapp.get("date_offset_days") or 4),
        "time_slot": str(
            schedule.get("time_slot") if "time_slot" in schedule else whatsapp.get("time_slot") or ""
        ),
        "clock": str(schedule.get("morning_time") or whatsapp.get("morning_time") or "08:00"),
        "phone": str(whatsapp.get("phone") or ""),
        "auto_book": bool(schedule.get("auto_book", True)),
        "book_other_hour": bool(schedule.get("book_other_hour", True)),
        "keep_session_minutes": int(schedule.get("keep_session_minutes") or 20),
    }
    watch.update(saved)
    return watch


def save_watch(watch: dict) -> None:
    _write(WATCH_PATH, watch)


def load_state(phone: str) -> dict:
    states = _read(STATE_PATH)
    value = states.get(phone) if isinstance(states, dict) else None
    return dict(value) if isinstance(value, dict) else {"step": "menu"}


def save_state(phone: str, state: dict) -> None:
    states = _read(STATE_PATH)
    if not isinstance(states, dict):
        states = {}
    states[phone] = state
    _write(STATE_PATH, states)


def clear_state(phone: str) -> None:
    save_state(phone, {"step": "menu"})


def save_last_scan(result: dict) -> None:
    kept = {
        "success": result.get("success"),
        "message": result.get("message"),
        "facility": result.get("facility"),
        "date": result.get("date"),
        "open_slots": result.get("open_slots") or [],
        "bookable_dates": result.get("bookable_dates") or [],
        "screenshot": result.get("screenshot"),
    }
    _write(LAST_SCAN_PATH, kept)


def load_last_scan() -> dict:
    loaded = _read(LAST_SCAN_PATH)
    return loaded if isinstance(loaded, dict) else {}


def _read(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return loaded if isinstance(loaded, dict) else {}


def _write(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
