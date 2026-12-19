"""Metro City Facility Booking Bot — local Streamlit UI.

Run from this folder:

    streamlit run app.py

Playwright's sync API cannot run on Streamlit's asyncio thread, so the browser
work is handed to a single worker thread. The Chromium window is a second window
beside this page.
"""

from __future__ import annotations

import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

import streamlit as st

from bot.common import get_logger, load_config, mask_account, today_hk
from whatsapp_bot.jobs import next_run
from whatsapp_bot.store import load_watch, save_watch

st.set_page_config(
    page_title="Metro City Facility Booking Bot",
    page_icon="🏢",
    layout="centered",
    initial_sidebar_state="expanded",
)

try:
    from bot.booker import login_once, run_booking
    from bot.notifier import notify_booking
    from bot.session import test_current_session
except ImportError as exc:
    st.error(
        "Python dependencies are not installed. In this folder run "
        "`pip install -r requirements.txt` and then `playwright install chromium`. "
        f"Import failed: {exc}"
    )
    st.stop()


def main() -> None:
    try:
        config = load_config()
    except (OSError, ValueError) as exc:
        st.error(f"Could not load configuration. {exc}")
        st.stop()

    logger = get_logger(config["_paths"]["log_dir"])
    _ensure_midnight_job()
    _render_sidebar(config)

    st.title("Midnight booking")
    st.caption(
        "At 00:00, when the club releases the new date, this job books one hour. "
        "The facility page opens shortly before midnight so the booking can start at release. "
        "Opening this app starts the job. The club site stays hidden."
    )

    st.caption(
        "The first time, click Log in once and type the username, password, and CAPTCHA "
        "in the club window. Those are saved in .env. Next time the window fills them in, "
        "and a saved login skips the window."
    )
    if st.button("Log in once", type="primary"):
        with st.spinner("Club window is open. Enter the CAPTCHA and click 登入."):
            st.session_state["session_test"] = _run_in_worker(login_once)

    _render_daily(config)
    if st.button("Stop the bot"):
        st.warning("The bot is stopping. Midnight will not book until you open the app again.")
        _stop_bot()
    _render_log(config["_paths"]["log_dir"] / "metro_booking.log")
    _render_once(config, logger)

    test = st.button("Test Current Session", use_container_width=True)

    if test:
        logger.info("UI session test")
        with st.spinner("Checking the saved session in a hidden browser…"):
            st.session_state["session_test"] = _run_in_worker(test_current_session)

    _render_session_test(st.session_state.get("session_test"))
    _render_result(st.session_state.get("last_result"))


def _stop_bot() -> None:
    """Shut down this app process, which is also the midnight job."""
    from whatsapp_bot.jobs import stop_scheduler

    get_logger().info("Bot stopped from the app. Open Metro Booking again to run at midnight.")
    stop_scheduler()
    for handler in get_logger().handlers:
        handler.flush()

    def _exit() -> None:
        time.sleep(0.6)
        os._exit(0)

    threading.Thread(target=_exit, daemon=True).start()


def _ensure_midnight_job() -> None:
    """Start the 00:00 job inside this app. A second call does not start another."""
    from whatsapp_bot.jobs import start_scheduler

    start_scheduler()


def _render_log(log_path: Path) -> None:
    """Show the latest lines from the booking log, with a way to start clean."""
    st.subheader("Activity")
    if st.button("Reset log and start a new session"):
        _start_new_log(log_path)
        st.session_state["last_result"] = None
        st.session_state["session_test"] = None
    _render_log_lines(log_path)


@st.fragment(run_every=timedelta(seconds=2))
def _render_log_lines(log_path: Path) -> None:
    if not log_path.is_file():
        st.info("Nothing has run yet.")
        return
    lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
    st.code("\n".join(lines[-40:]) or "Nothing has run yet.", language="text")


def _start_new_log(log_path: Path) -> None:
    """Clear the activity log and write a single new-session line."""
    logger = get_logger()
    target = log_path.resolve()
    for handler in logger.handlers:
        base = getattr(handler, "baseFilename", None)
        stream = getattr(handler, "stream", None)
        if base is None or stream is None or Path(base).resolve() != target:
            continue
        handler.acquire()
        try:
            stream.seek(0)
            stream.truncate()
            stream.flush()
        finally:
            handler.release()
    from whatsapp_bot.jobs import next_run

    upcoming = next_run().strftime("%Y-%m-%d %H:%M")
    logger.info("New session started. Next run %s.", upcoming)


def _render_once(config: dict, logger) -> None:
    """A single booking. It does not change the midnight job."""
    with st.expander("Book once (optional)"):
        today = today_hk()
        facility = st.selectbox("Facility", config["facilities"], key="once_facility")
        time_slot = st.selectbox("Time slot", config["time_slots"], key="once_slot")
        booking_day = st.date_input(
            "Date", value=today, min_value=today, format="YYYY/MM/DD", key="once_date"
        )
        if st.button("Book this date", use_container_width=True):
            logger.info("One-off booking %s %s %s", facility, booking_day, time_slot)
            with st.spinner("Booking in the background. The club site stays hidden."):
                st.session_state["last_result"] = _run_in_worker(
                    _booking_job,
                    facility,
                    booking_day,
                    time_slot,
                    "",
                    True,
                    config,
                )


def _render_daily(config: dict) -> None:
    """Midnight job. This is the booking that runs when the new date is released."""
    facilities = config["facilities"]
    hours = ["Earliest open hour", *config["time_slots"]]
    watch = load_watch()
    if "daily_facility" not in st.session_state:
        current = str(watch.get("facility") or "")
        slot = str(watch.get("time_slot") or "")
        st.session_state["daily_enabled"] = bool(watch.get("enabled", True))
        st.session_state["daily_facility"] = current if current in facilities else facilities[0]
        st.session_state["daily_slot"] = slot if slot in config["time_slots"] else hours[0]
        st.session_state["daily_offset"] = int(watch.get("date_offset_days") or 4)
        st.session_state["daily_other"] = bool(watch.get("book_other_hour", True))
        st.session_state["daily_clock"] = str(watch.get("clock") or "00:00")

    st.caption(
        "New hours are released at 00:00. The job opens the facility page shortly before midnight, "
        "then books as soon as the hour is free."
    )
    enabled = st.checkbox("Book this facility at midnight", key="daily_enabled")
    facility = st.selectbox("Facility for the morning job", facilities, key="daily_facility")
    time_slot = st.selectbox("Hour to try first", hours, key="daily_slot")
    offset = st.number_input("Days ahead", min_value=0, max_value=30, step=1, key="daily_offset")
    look_day = next_run({"clock": st.session_state.get("daily_clock") or "00:00"}).date() + timedelta(
        days=int(offset)
    )
    st.caption(
        f"The next run looks for {look_day.strftime('%A, %d %B %Y')} ({look_day.strftime('%Y/%m/%d')})."
    )
    other = st.checkbox(
        "If that hour is taken, book the earliest open hour",
        key="daily_other",
        disabled=time_slot == "Earliest open hour",
    )
    clock = st.text_input("Run at (Hong Kong time, HH:MM)", key="daily_clock")
    if st.button("Save midnight booking", type="primary"):
        message = _save_daily(enabled, facility, time_slot, int(offset), other, clock)
        if message.startswith("Saved"):
            st.success(message)
        else:
            st.error(message)


def _save_daily(enabled: bool, facility: str, time_slot: str, offset: int, other: bool, clock: str) -> str:
    hour_text, separator, minute_text = clock.strip().partition(":")
    if separator != ":" or not hour_text.isdigit() or not minute_text.isdigit():
        return "Enter the time as HH:MM, for example 08:00."
    hour = int(hour_text)
    minute = int(minute_text)
    if hour > 23 or minute > 59:
        return "Enter the time as HH:MM, for example 08:00."
    saved = load_watch()
    saved.update(
        {
            "enabled": bool(enabled),
            "facility": facility,
            "time_slot": "" if time_slot == "Earliest open hour" else time_slot,
            "date_offset_days": offset,
            "book_other_hour": bool(other),
            "clock": f"{hour:02d}:{minute:02d}",
        }
    )
    save_watch(saved)
    from whatsapp_bot.jobs import reschedule

    reschedule()
    get_logger().info("Midnight booking saved for %s at %s.", facility, saved["clock"])
    return f"Saved. At {saved['clock']} the app will book {facility}."


def _render_sidebar(config: dict) -> None:
    paths = config["_paths"]
    storage: Path = paths["storage_state"]
    st.sidebar.header("Session")
    if storage.is_file():
        updated = datetime.fromtimestamp(storage.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
        st.sidebar.success(f"Saved session found. Updated {updated}.")
    else:
        st.sidebar.warning("No saved session yet. Click Log in once on this page.")

    username = os.getenv("METRO_USERNAME", "").strip()
    password = os.getenv("METRO_PASSWORD", "").strip()
    if username and password:
        st.sidebar.write(f"Account: {mask_account(username)}")
    else:
        st.sidebar.warning("Add METRO_USERNAME and METRO_PASSWORD to .env, or type them in the login window.")

    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    telegram = "ready" if token and chat else "not set"
    st.sidebar.write(f"Telegram: {telegram}")

    test = st.session_state.get("session_test")
    if test:
        label = "Last test: logged in" if test.get("valid") else "Last test: login required"
        st.sidebar.info(label)

    with st.sidebar.expander("Settings"):
        st.write(f"Portal: {config['login_url']}")
        st.write(f"Date format: {config['settings']['date_format']}")
        st.write(f"Log: {paths['log_dir'] / 'metro_booking.log'}")
        st.caption("The midnight facility is set on this page. The facility list lives in config.yaml.")


def _render_session_test(result: dict | None) -> None:
    if not result:
        return
    if result.get("valid"):
        st.success(result["message"])
    else:
        st.warning(result["message"])
    _render_screenshot(result.get("screenshot"))


def _render_result(result: dict | None) -> None:
    if not result:
        return
    message = result.get("message") or "The run finished without a message."
    if result.get("success"):
        st.success(message)
    elif message.startswith("Prepared "):
        st.warning(message)
    else:
        st.error(message)
    _render_screenshot(result.get("screenshot"))


def _render_screenshot(path: str | None) -> None:
    if not path:
        return
    image = Path(path)
    if image.is_file():
        st.image(str(image), caption=image.name, use_container_width=True)


def _booking_job(facility, booking_day, time_slot, notes, confirm, config) -> dict:
    result = run_booking(
        facility, booking_day, time_slot, notes, confirm=confirm, unattended=True
    )
    if hasattr(booking_day, "strftime"):
        formatted = booking_day.strftime(str(config["settings"]["date_format"]))
    else:
        formatted = str(booking_day)
    try:
        notice = notify_booking(
            success=bool(result.get("success")),
            message=str(result.get("message") or ""),
            screenshot=result.get("screenshot"),
            facility=facility,
            booking_date=formatted,
            time_slot=time_slot,
            notes=notes,
            config=config,
        )
    except Exception as exc:
        notice = f"Notification failed: {exc}"
    if notice:
        result = {**result, "message": f"{result['message']} {notice}"}
    return result


def _run_in_worker(func, *args):
    """Run Playwright off the Streamlit thread that already owns an event loop."""
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(func, *args).result()


main()
