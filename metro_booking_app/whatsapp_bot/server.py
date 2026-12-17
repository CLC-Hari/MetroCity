"""Webhook for the WhatsApp Cloud API. Meta calls this when someone taps an option."""

from __future__ import annotations

import os

from fastapi import BackgroundTasks, FastAPI, Request, Response

from bot.common import get_logger, load_environment
from whatsapp_bot.api import digits
from whatsapp_bot.flow import handle_message
from whatsapp_bot.jobs import start_scheduler

app = FastAPI(title="Metro City WhatsApp booking")
_started = False


@app.on_event("startup")
def _startup() -> None:
    global _started
    load_environment()
    if not _started:
        start_scheduler()
        _started = True


@app.get("/webhook")
def verify(request: Request) -> Response:
    """Meta's webhook check. The verify token is the one you put in .env."""
    load_environment()
    params = request.query_params
    token = os.getenv("WHATSAPP_VERIFY_TOKEN", "").strip()
    if params.get("hub.mode") == "subscribe" and token and params.get("hub.verify_token") == token:
        return Response(content=params.get("hub.challenge", ""), media_type="text/plain")
    return Response(content="forbidden", status_code=403)


@app.post("/webhook")
async def incoming(request: Request, background: BackgroundTasks) -> dict:
    payload = await request.json()
    for phone, kind, value in _messages(payload):
        background.add_task(_safe_handle, digits(phone), kind, value)
    return {"ok": True}


def _safe_handle(phone: str, kind: str, value: str) -> None:
    try:
        handle_message(phone, kind, value)
    except Exception:
        get_logger().exception("WhatsApp message was not handled.")


@app.get("/health")
def health() -> dict:
    return {"ok": True}


def _messages(payload: dict) -> list[tuple[str, str, str]]:
    found: list[tuple[str, str, str]] = []
    for entry in payload.get("entry") or []:
        for change in entry.get("changes") or []:
            value = change.get("value") or {}
            for message in value.get("messages") or []:
                parsed = _one_message(message)
                if parsed is not None:
                    found.append(parsed)
    if found:
        get_logger().info("WhatsApp received %s message(s).", len(found))
    return found


def _one_message(message: dict) -> tuple[str, str, str] | None:
    phone = str(message.get("from") or "")
    kind = message.get("type")
    if kind == "text":
        return phone, "text", str((message.get("text") or {}).get("body") or "")
    if kind != "interactive":
        return None
    interactive = message.get("interactive") or {}
    if interactive.get("type") == "button_reply":
        return phone, "id", str((interactive.get("button_reply") or {}).get("id") or "")
    if interactive.get("type") == "list_reply":
        return phone, "id", str((interactive.get("list_reply") or {}).get("id") or "")
    return None
