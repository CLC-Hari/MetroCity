"""Daily Hong Kong-time check. It books one open hour without opening a window."""

from __future__ import annotations

import threading
from datetime import datetime, timedelta

from apscheduler.schedulers.background import BackgroundScheduler

from bot.booker import choose_open_slot, find_open_slots, grab_open_slot, keep_session
from bot.common import HK, get_logger, load_config, today_hk
from bot.notifier import notify_booking
from whatsapp_bot.api import allowed_numbers, configured, send_image, send_text
from whatsapp_bot.flow import preferred_hour_note
from whatsapp_bot.store import load_watch, save_last_scan

_scheduler: BackgroundScheduler | None = None
_expiry_notified = False
_release_guard = threading.Lock()
_claimed_release: str | None = None


def stop_scheduler() -> None:
    """Stop the midnight job. Opening the app starts it again."""
    global _scheduler
    if _scheduler is None:
        return
    _scheduler.shutdown(wait=False)
    _scheduler = None
    get_logger().info("Midnight booking stopped.")


def start_scheduler() -> None:
    global _scheduler
    if _scheduler is not None:
        return
    _scheduler = BackgroundScheduler(timezone=HK)
    _scheduler.start()
    reschedule()
    _schedule_keepalive()
    _catch_up_warmup()
    get_logger().info("Daily booking scheduler started.")


def next_run(watch: dict | None = None) -> datetime:
    """The next midnight-style run in Hong Kong time. This does not start the scheduler."""
    watch = load_watch() if watch is None else watch
    hour, minute = _clock_parts(str(watch.get("clock") or "00:00"))
    from apscheduler.triggers.cron import CronTrigger

    trigger = CronTrigger(hour=hour, minute=minute, timezone=HK)
    upcoming = trigger.get_next_fire_time(None, datetime.now(HK))
    if upcoming is None:
        raise RuntimeError("The daily clock has no next run.")
    return upcoming


def run_check() -> int:
    """Read the saved schedule and the live grid. Do not submit a booking."""
    watch = load_watch()
    logger = get_logger()
    facility = str(watch.get("facility") or "")
    offset = int(watch.get("date_offset_days") or 4)
    day = today_hk() + timedelta(days=offset)
    upcoming = next_run(watch)
    logger.info(
        "Daily booking is %s. Next run %s. %s, %s days ahead, hour %s.",
        "on" if watch.get("enabled", True) else "OFF",
        upcoming.strftime("%Y-%m-%d %H:%M %Z"),
        facility,
        offset,
        watch.get("time_slot") or "earliest open hour",
    )
    if not watch.get("enabled", True):
        logger.warning("Midnight will not book until Daily booking is turned on and saved.")
    logger.info("Checking the club grid without booking.")
    result = find_open_slots(facility, day)
    logger.info("%s", result.get("message") or "The check finished without a message.")
    logger.info("No booking was submitted.")
    return 0 if result.get("success") else 1


def reschedule() -> None:
    if _scheduler is None:
        return
    watch = load_watch()
    hour, minute = _clock_parts(str(watch.get("clock") or "00:00"))
    _scheduler.add_job(
        morning_scan,
        "cron",
        hour=hour,
        minute=minute,
        id="morning-scan",
        replace_existing=True,
        timezone=HK,
        misfire_grace_time=120,
        coalesce=True,
        max_instances=1,
    )
    warmup = _warmup_seconds()
    if warmup > 0:
        warm_at = datetime(2000, 1, 2, hour, minute) - timedelta(seconds=warmup)
        _scheduler.add_job(
            prepare_midnight,
            "cron",
            hour=warm_at.hour,
            minute=warm_at.minute,
            second=warm_at.second,
            id="midnight-warmup",
            replace_existing=True,
            timezone=HK,
            misfire_grace_time=max(30, warmup - 5),
            coalesce=True,
            max_instances=1,
        )
        get_logger().info(
            "Daily booking set for %02d:%02d Asia/Hong_Kong. The facility page opens %s seconds earlier.",
            hour,
            minute,
            warmup,
        )
        return
    get_logger().info("Daily booking set for %02d:%02d Asia/Hong_Kong.", hour, minute)


def prepare_midnight() -> None:
    """Open the facility page before the release clock, then book at that clock."""
    watch = load_watch()
    if not watch.get("enabled", True) or not watch.get("auto_book", True):
        return
    release = _release_after_warmup(watch)
    _run_daily_booking(watch, release, ready_at=release)


def morning_scan() -> None:
    watch = load_watch()
    if not watch.get("enabled", True):
        get_logger().info("Daily booking is turned off.")
        return
    release = _release_at_clock(watch)
    if watch.get("auto_book", True):
        _run_daily_booking(watch, release, ready_at=None)
        return
    facility = str(watch.get("facility") or "")
    day = _target_day(watch, release)
    preferred = str(watch.get("time_slot") or "")
    get_logger().info("Daily scan %s on %s", facility, day.isoformat())
    result = find_open_slots(facility, day)
    note = preferred_hour_note(result, preferred)
    if note:
        result = {**result, "message": f"{note} {result.get('message', '')}".strip()}
    save_last_scan(result)
    _announce(str(result.get("message") or "Scan finished."), result, watch, preferred)


def keep_alive() -> None:
    """Refresh the saved login. Notify once when it can no longer be used."""
    global _expiry_notified
    now = datetime.now(HK)
    upcoming = next_run()
    hour, minute = _clock_parts(str(load_watch().get("clock") or "00:00"))
    previous = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if previous > now:
        previous -= timedelta(days=1)
    if (upcoming - now).total_seconds() <= 180 or (now - previous).total_seconds() <= 180:
        get_logger().info("Skipping session refresh near the booking clock.")
        return
    result = keep_session()
    if result.get("success"):
        _expiry_notified = False
        return
    if _expiry_notified:
        return
    _expiry_notified = True
    _announce(str(result.get("message") or "Saved login needs attention."), result, load_watch(), "")


def choose_slot(open_slots: list, preferred: str, book_other_hour: bool) -> str:
    """Prefer the configured hour, otherwise the earliest open hour."""
    return choose_open_slot(open_slots, preferred, book_other_hour)


def _run_daily_booking(watch: dict, release: datetime, *, ready_at: datetime | None) -> None:
    token = release.strftime("%Y-%m-%d %H:%M")
    if not _claim_release(token):
        get_logger().info("Midnight booking for %s is already running.", token)
        return
    facility = str(watch.get("facility") or "")
    day = _target_day(watch, release)
    preferred = str(watch.get("time_slot") or "")
    get_logger().info("Daily scan %s on %s", facility, day.isoformat())
    try:
        result = grab_open_slot(
            facility,
            day,
            preferred,
            bool(watch.get("book_other_hour", True)),
            ready_at=ready_at,
        )
    except Exception:
        _unclaim_release(token)
        raise
    if not result.get("success") and ready_at is not None and datetime.now(HK) < release:
        _unclaim_release(token)
    save_last_scan(result)
    _announce(str(result.get("message") or "The daily booking finished."), result, watch, preferred)


def _claim_release(token: str) -> bool:
    global _claimed_release
    with _release_guard:
        if _claimed_release == token:
            return False
        _claimed_release = token
        return True


def _unclaim_release(token: str) -> None:
    global _claimed_release
    with _release_guard:
        if _claimed_release == token:
            _claimed_release = None


def _target_day(watch: dict, release: datetime):
    offset = int(watch.get("date_offset_days") or 4)
    return release.date() + timedelta(days=offset)


def _release_at_clock(watch: dict) -> datetime:
    hour, minute = _clock_parts(str(watch.get("clock") or "00:00"))
    now = datetime.now(HK)
    release = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if now - release > timedelta(minutes=5):
        release += timedelta(days=1)
    return release


def _release_after_warmup(watch: dict) -> datetime:
    hour, minute = _clock_parts(str(watch.get("clock") or "00:00"))
    now = datetime.now(HK)
    release = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if release <= now:
        release += timedelta(days=1)
    return release


def _warmup_seconds() -> int:
    try:
        schedule = load_config().get("schedule") or {}
        return max(0, min(300, int(schedule.get("warmup_seconds") or 90)))
    except (OSError, ValueError, TypeError):
        return 90


def _catch_up_warmup() -> None:
    if _scheduler is None:
        return
    watch = load_watch()
    if not watch.get("enabled", True) or not watch.get("auto_book", True):
        return
    warmup = _warmup_seconds()
    if warmup <= 0:
        return
    remaining = (next_run(watch) - datetime.now(HK)).total_seconds()
    if 0 < remaining <= warmup:
        _scheduler.add_job(
            prepare_midnight,
            "date",
            run_date=datetime.now(HK),
            id="midnight-warmup-now",
            replace_existing=True,
        )
        get_logger().info("Release is in %.0f seconds. Opening the facility page now.", remaining)


def _schedule_keepalive() -> None:
    if _scheduler is None:
        return
    minutes = int(load_watch().get("keep_session_minutes") or 0)
    if minutes <= 0:
        return
    _scheduler.add_job(
        keep_alive,
        "interval",
        minutes=minutes,
        id="keep-session",
        replace_existing=True,
        next_run_time=datetime.now(HK) + timedelta(minutes=2),
        timezone=HK,
    )
    get_logger().info("Session refresh every %s minutes.", minutes)


def _announce(message: str, result: dict, watch: dict, time_slot: str) -> None:
    try:
        config = load_config()
    except (OSError, ValueError):
        get_logger().warning("Could not load config to send the daily result.")
        config = {}
    if config:
        notify_booking(
            success=bool(result.get("success")),
            message=message,
            screenshot=result.get("screenshot"),
            facility=str(result.get("facility") or watch.get("facility") or ""),
            booking_date=str(result.get("date") or ""),
            time_slot=time_slot,
            notes="",
            config=config,
        )
    _tell_phone(message, result.get("screenshot"), str(watch.get("phone") or ""))
    get_logger().info("Daily result: %s", message)


def _tell_phone(message: str, screenshot: str | None, phone: str) -> None:
    if not configured():
        return
    recipient = phone or next(iter(allowed_numbers()), "")
    if not recipient:
        return
    try:
        send_text(recipient, message)
        send_image(recipient, screenshot, "Booking result")
    except Exception:
        get_logger().exception("Daily result could not be sent on WhatsApp.")


def _clock_parts(value: str) -> tuple[int, int]:
    hour_text, _, minute_text = value.partition(":")
    try:
        hour = min(max(int(hour_text), 0), 23)
        minute = min(max(int(minute_text or "0"), 0), 59)
    except ValueError:
        return 0, 0
    return hour, minute
