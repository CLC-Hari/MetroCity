"""Paths, configuration, and logging shared by the booking bot."""

from __future__ import annotations

import logging
import os
import sys
from datetime import date, datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
HK = ZoneInfo("Asia/Hong_Kong")
LOGGER_NAME = "metro_booking"

DEFAULTS: dict = {
    "settings": {
        "login_timeout_seconds": 180,
        "navigation_timeout_ms": 45000,
        "action_delay_ms": 500,
        "slow_mo_ms": 80,
        "headless_if_session_valid": False,
        "browser_channel": "",
        "storage_state": "storage_state.json",
        "session_meta": "session_meta.json",
        "screenshot_dir": "screenshots",
        "log_dir": "logs",
        "date_format": "%Y/%m/%d",
    },
    "booking": {
        "menu_url": "",
        "menu_link_texts": [],
        "facility_labels": {},
        "date_input_selectors": [],
        "notes_selectors": [],
        "confirm_button_texts": ["確認", "提交"],
        "full_markers": ["名額已滿", "已滿額", "沒有可預約"],
        "success_markers": ["預約成功"],
        "error_markers": ["預約失敗", "申請失敗"],
        "step_order": [
            "open_menu",
            "select_facility",
            "choose_date",
            "select_time_slot",
            "enter_notes",
            "confirm",
        ],
        "auto_confirm": False,
    },
    "notifications": {
        "telegram": True,
        "email": False,
        "notify_on_success": True,
        "notify_on_failure": True,
    },
    "schedule": {
        "enabled": True,
        "morning_time": "00:00",
        "date_offset_days": 4,
        "facility": "Badminton Court",
        "time_slot": "",
        "auto_book": True,
        "book_other_hour": True,
        "keep_session_minutes": 20,
        "warmup_seconds": 90,
        "wait_for_open_seconds": 90,
        "retry_seconds": 0.5,
    },
}


def today_hk() -> date:
    """Portal dates follow Asia/Hong_Kong, independent of the PC clock zone."""
    return datetime.now(HK).date()


def load_environment() -> None:
    """Load `.env` from the project root. A saved login replaces older values."""
    load_dotenv(ROOT / ".env", override=True)


def load_config() -> dict:
    """Read config.yaml and fill any missing sections from DEFAULTS."""
    load_environment()
    raw_path = os.getenv("METRO_CONFIG", "").strip()
    path = Path(raw_path) if raw_path else ROOT / "config.yaml"
    if not path.is_file():
        raise FileNotFoundError(f"Config file not found: {path}")

    try:
        with path.open(encoding="utf-8") as handle:
            loaded = yaml.safe_load(handle) or {}
    except yaml.YAMLError as exc:
        raise ValueError(f"config.yaml is not valid YAML: {exc}") from exc

    if not isinstance(loaded, dict):
        raise ValueError("config.yaml must be a mapping of settings.")

    config = _merge(DEFAULTS, loaded)
    config["facilities"] = _string_list(config.get("facilities"), "facilities")
    config["time_slots"] = _string_list(config.get("time_slots"), "time_slots")
    login_url = str(config.get("login_url") or "").strip()
    if not login_url.startswith("https://"):
        raise ValueError("config.yaml login_url must be an https URL.")
    config["login_url"] = login_url
    config["_paths"] = _resolve_paths(config)
    config["_config_path"] = str(path)
    return config


def get_logger(log_dir: Path | None = None) -> logging.Logger:
    """Log to the terminal and to logs/metro_booking.log."""
    logger = logging.getLogger(LOGGER_NAME)
    if logger.handlers:
        return logger

    logger.setLevel(logging.INFO)
    logger.propagate = False
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S")

    stream = logging.StreamHandler(_utf8_stream())
    stream.setFormatter(formatter)
    logger.addHandler(stream)

    if log_dir is not None:
        try:
            log_dir.mkdir(parents=True, exist_ok=True)
            file_handler = RotatingFileHandler(
                log_dir / "metro_booking.log",
                maxBytes=1_000_000,
                backupCount=3,
                encoding="utf-8",
            )
            file_handler.setFormatter(formatter)
            logger.addHandler(file_handler)
        except OSError:
            logger.warning("File logging is unavailable. Messages stay on the terminal.")
    return logger


def save_screenshot(page, directory: Path) -> str | None:
    """Capture the current portal page. Returns None when the page is already gone."""
    if page is None:
        return None
    try:
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"metro_{datetime.now(HK).strftime('%Y%m%d_%H%M%S')}.png"
        page.screenshot(path=str(path), full_page=True)
        get_logger().info("Saved screenshot %s", path)
        return str(path)
    except Exception:
        get_logger().warning("Could not save a screenshot.", exc_info=True)
        return None


def mask_account(value: str) -> str:
    text = value.strip()
    if len(text) <= 2:
        return "*" * len(text)
    return f"{text[0]}{'*' * (len(text) - 2)}{text[-1]}"


def _string_list(value, label: str) -> list[str]:
    if not isinstance(value, list) or not value:
        raise ValueError(f"config.yaml {label} must be a non-empty list.")
    items: list[str] = []
    for entry in value:
        if not isinstance(entry, str) or not entry.strip():
            raise ValueError(f"config.yaml {label} must contain only non-empty text.")
        items.append(entry.strip())
    return items


def _resolve_paths(config: dict) -> dict[str, Path]:
    settings = config["settings"]

    def resolve(key: str) -> Path:
        path = Path(str(settings[key]))
        return path if path.is_absolute() else ROOT / path

    return {
        "storage_state": resolve("storage_state"),
        "session_meta": resolve("session_meta"),
        "screenshot_dir": resolve("screenshot_dir"),
        "log_dir": resolve("log_dir"),
    }


def _merge(base: dict, override: dict) -> dict:
    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def _utf8_stream():
    stream = sys.stderr
    reconfigure = getattr(stream, "reconfigure", None)
    if reconfigure is not None:
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    return stream
