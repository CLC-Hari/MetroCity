"""Send a short booking result to Telegram or email when those are configured."""

from __future__ import annotations

import os
import smtplib
from email.message import EmailMessage
from pathlib import Path

import requests

from bot.common import get_logger, load_environment

TELEGRAM_TIMEOUT = 30


def notify_booking(
    *,
    success: bool,
    message: str,
    screenshot: str | None,
    facility: str,
    booking_date: str,
    time_slot: str,
    notes: str,
    config: dict,
) -> str:
    """Notify according to config.yaml. Failures here never change the booking result."""
    load_environment()
    settings = config.get("notifications") or {}
    if success and not settings.get("notify_on_success", True):
        return ""
    if not success and not settings.get("notify_on_failure", True):
        return ""

    text = _format_text(
        success=success,
        message=message,
        facility=facility,
        booking_date=booking_date,
        time_slot=time_slot,
        notes=notes,
    )
    notes_out: list[str] = []
    if settings.get("telegram", True):
        notes_out.append(_telegram(text, screenshot))
    if settings.get("email", False):
        notes_out.append(_email(text, screenshot, success))
    return " ".join(part for part in notes_out if part)


def _format_text(
    *,
    success: bool,
    message: str,
    facility: str,
    booking_date: str,
    time_slot: str,
    notes: str,
) -> str:
    status = "SUCCESS" if success else "NOT BOOKED"
    lines = [
        f"Metro City booking: {status}",
        f"Facility: {facility}",
        f"Date: {booking_date}",
        f"Time: {time_slot}",
    ]
    if notes.strip():
        lines.append(f"Notes: {notes.strip()}")
    lines.append("")
    lines.append(message.strip())
    return "\n".join(lines)


def _telegram(text: str, screenshot: str | None) -> str:
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        get_logger().info("Telegram is not configured. Notification skipped.")
        return ""

    base = f"https://api.telegram.org/bot{token}"
    logger = get_logger()
    try:
        if screenshot and Path(screenshot).is_file():
            with Path(screenshot).open("rb") as handle:
                response = requests.post(
                    f"{base}/sendPhoto",
                    data={"chat_id": chat_id, "caption": text[:1024]},
                    files={"photo": handle},
                    timeout=TELEGRAM_TIMEOUT,
                )
            if response.ok:
                return "Telegram notification sent."
            logger.warning("Telegram photo was rejected (HTTP %s).", response.status_code)

        response = requests.post(
            f"{base}/sendMessage",
            json={"chat_id": chat_id, "text": text[:4096]},
            timeout=TELEGRAM_TIMEOUT,
        )
        if response.ok:
            return "Telegram notification sent."
        logger.warning("Telegram message was rejected (HTTP %s).", response.status_code)
        return f"Telegram notification failed (HTTP {response.status_code})."
    except requests.RequestException as exc:
        logger.warning("Telegram notification failed: %s", exc.__class__.__name__)
        return "Telegram notification failed."


def _email(text: str, screenshot: str | None, success: bool) -> str:
    host = os.getenv("SMTP_HOST", "").strip()
    recipient = os.getenv("SMTP_TO", "").strip()
    if not host or not recipient:
        get_logger().info("Email is enabled, but SMTP_HOST or SMTP_TO is empty.")
        return "Email is not configured."

    sender = os.getenv("SMTP_FROM", "").strip() or os.getenv("SMTP_USERNAME", "").strip()
    if not sender:
        return "Email is not configured."

    port = int(os.getenv("SMTP_PORT", "587") or "587")
    message = EmailMessage()
    message["Subject"] = "Metro City booking " + ("succeeded" if success else "did not complete")
    message["From"] = sender
    message["To"] = recipient
    message.set_content(text)

    image = Path(screenshot) if screenshot else None
    if image is not None and image.is_file():
        message.add_attachment(
            image.read_bytes(),
            maintype="image",
            subtype="png",
            filename=image.name,
        )

    username = os.getenv("SMTP_USERNAME", "").strip()
    password = os.getenv("SMTP_PASSWORD", "").strip()
    try:
        with smtplib.SMTP(host, port, timeout=30) as smtp:
            smtp.ehlo()
            smtp.starttls()
            smtp.ehlo()
            if username and password:
                smtp.login(username, password)
            smtp.send_message(message)
        return "Email notification sent."
    except (OSError, smtplib.SMTPException) as exc:
        get_logger().warning("Email notification failed: %s", exc.__class__.__name__)
        return "Email notification failed."
