"""Send WhatsApp Cloud API messages. The recipient taps a button or a list row."""

from __future__ import annotations

import os
from pathlib import Path

import requests

from bot.common import get_logger, load_environment

GRAPH = "https://graph.facebook.com/v21.0"


class WhatsAppNotConfigured(RuntimeError):
    """The Cloud API token or phone number id is missing."""


def configured() -> bool:
    load_environment()
    return bool(_token() and _phone_id())


def allowed_numbers() -> set[str]:
    load_environment()
    raw = os.getenv("WHATSAPP_ALLOWED_NUMBERS", "")
    return {digits(part) for part in raw.split(",") if digits(part)}


def digits(value: str) -> str:
    return "".join(character for character in str(value) if character.isdigit())


def send_text(to: str, body: str) -> bool:
    return _send(to, {"type": "text", "text": {"body": body[:4000]}})


def send_buttons(to: str, body: str, buttons: list[dict]) -> bool:
    """buttons items are {'id': ..., 'title': ...}. WhatsApp allows three."""
    payload = {
        "type": "interactive",
        "interactive": {
            "type": "button",
            "body": {"text": body[:1024]},
            "action": {
                "buttons": [
                    {
                        "type": "reply",
                        "reply": {"id": item["id"][:200], "title": item["title"][:20]},
                    }
                    for item in buttons[:3]
                ]
            },
        },
    }
    return _send(to, payload)


def send_list(to: str, body: str, button: str, rows: list[dict], section: str = "Choose") -> bool:
    """One list has at most 10 rows. Callers split longer menus."""
    action_rows = []
    for item in rows[:10]:
        row = {"id": item["id"][:200], "title": item["title"][:24]}
        description = str(item.get("description") or "").strip()
        if description:
            row["description"] = description[:72]
        action_rows.append(row)
    payload = {
        "type": "interactive",
        "interactive": {
            "type": "list",
            "body": {"text": body[:1024]},
            "action": {
                "button": button[:20] or "Choose",
                "sections": [{"title": section[:24] or "Choose", "rows": action_rows}],
            },
        },
    }
    return _send(to, payload)


def send_image(to: str, path: str | None, caption: str) -> bool:
    if not path or not Path(path).is_file():
        return False
    token, phone_id = _require()
    try:
        with Path(path).open("rb") as handle:
            uploaded = requests.post(
                f"{GRAPH}/{phone_id}/media",
                headers={"Authorization": f"Bearer {token}"},
                data={"messaging_product": "whatsapp"},
                files={"file": (Path(path).name, handle, "image/png")},
                timeout=40,
            )
        if not uploaded.ok:
            get_logger().warning("WhatsApp image upload failed: HTTP %s", uploaded.status_code)
            return False
        media_id = uploaded.json().get("id")
        if not media_id:
            return False
    except requests.RequestException as exc:
        get_logger().warning("WhatsApp image upload failed: %s", exc.__class__.__name__)
        return False
    return _send(
        to,
        {"type": "image", "image": {"id": media_id, "caption": caption[:1024]}},
    )


def _send(to: str, content: dict) -> bool:
    token, phone_id = _require()
    payload = {"messaging_product": "whatsapp", "to": digits(to), **content}
    try:
        response = requests.post(
            f"{GRAPH}/{phone_id}/messages",
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            json=payload,
            timeout=30,
        )
    except requests.RequestException as exc:
        get_logger().warning("WhatsApp send failed: %s", exc.__class__.__name__)
        return False
    if response.ok:
        return True
    get_logger().warning("WhatsApp send failed: HTTP %s %s", response.status_code, response.text[:240])
    return False


def _require() -> tuple[str, str]:
    load_environment()
    token, phone_id = _token(), _phone_id()
    if not token or not phone_id:
        raise WhatsAppNotConfigured("Set WHATSAPP_TOKEN and WHATSAPP_PHONE_NUMBER_ID in .env.")
    return token, phone_id


def _token() -> str:
    return os.getenv("WHATSAPP_TOKEN", "").strip()


def _phone_id() -> str:
    return os.getenv("WHATSAPP_PHONE_NUMBER_ID", "").strip()
