"""Metro City Facility Booking Bot — local Streamlit UI.

Run from this folder:

    streamlit run app.py

Playwright's sync API cannot run on Streamlit's asyncio thread, so the browser
work is handed to a single worker thread. The Chromium window is a second window
beside this page.
"""

from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import streamlit as st

from bot.common import get_logger, load_config, mask_account, today_hk
from whatsapp_bot.store import load_watch, save_watch

st.set_page_config(
    page_title="Metro City Facility Booking Bot",
    page_icon="🏢",
    layout="centered",
    initial_sidebar_state="expanded",
)

try:
    from bot.booker import run_booking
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
    _render_sidebar(config)

    st.title("Metro City Facility Booking Bot")
    st.caption(
        "Books one facility on the Metro City resident portal with your own login. "
        "A saved session skips the CAPTCHA. When the session is missing or expired, "
        "Chromium opens so you can type the code and click 登入."
    )

    facility, booking_day, time_slot, notes, confirm = _render_form(config)
    _render_daily(config)

    start_column, test_column = st.columns(2)
    start = start_column.button("Start Booking", type="primary", use_container_width=True)
    test = test_column.button("Test Current Session", use_container_width=True)

    if start:
        logger.info("UI start: %s %s %s confirm=%s", facility, booking_day, time_slot, confirm)
        with st.spinner(
            "Running the booking. If Chromium opens, enter the CAPTCHA and click 登入. "
            "Leave that window open until this spinner finishes."
        ):
            st.session_state["last_result"] = _run_in_worker(
                _booking_job,
                facility,
                booking_day,
                time_slot,
                notes,
                confirm,
                config,
            )

    if test:
        logger.info("UI session test")
        with st.spinner("Checking the saved session in a hidden browser…"):
            st.session_state["session_test"] = _run_in_worker(test_current_session)

    _render_session_test(st.session_state.get("session_test"))
    _render_result(st.session_state.get("last_result"))


def _render_form(config: dict):
    today = today_hk()
    left, right = st.columns(2)
    with left:
        facility = st.selectbox("Facility", config["facilities"])
        time_slot = st.selectbox("Time slot", config["time_slots"])
    with right:
        booking_day = st.date_input("Date", value=today, min_value=today, format="YYYY/MM/DD")
        notes = st.text_area("Notes (optional)", placeholder="Optional remark for the booking form")

    if "confirm_submit" not in st.session_state:
        st.session_state["confirm_submit"] = bool(config["booking"].get("auto_confirm", False))
    confirm = st.checkbox(
        "Submit the booking on the portal",
        key="confirm_submit",
        help=(
            "Leave this off until booking.menu_url and the selectors in config.yaml "
            "match the live pages. A dry run still opens the portal and saves a screenshot."
        ),
    )
    return facility, booking_day, time_slot, notes.strip(), bool(confirm)


def _render_daily(config: dict) -> None:
    """Optional morning-job settings. A one-off booking above does not change these."""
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
        st.session_state["daily_clock"] = str(watch.get("clock") or "08:00")

    with st.expander("Daily booking (optional)"):
        st.caption(
            "Used by the morning job. Set the clock to the minute the new day opens. "
            "The job stays on that page and submits as soon as the hour is free. "
            "The form above books once and does not change this."
        )
        enabled = st.checkbox("Book this facility every morning", key="daily_enabled")
        facility = st.selectbox("Facility for the morning job", facilities, key="daily_facility")
        time_slot = st.selectbox("Hour to try first", hours, key="daily_slot")
        offset = st.number_input("Days ahead", min_value=0, max_value=30, step=1, key="daily_offset")
        other = st.checkbox(
            "If that hour is taken, book the earliest open hour",
            key="daily_other",
            disabled=time_slot == "Earliest open hour",
        )
        clock = st.text_input("Run at (Hong Kong time, HH:MM)", key="daily_clock")
        if st.button("Save daily booking"):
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
    get_logger().info("Daily booking saved for %s at %s.", facility, saved["clock"])
    return (
        f"Saved. The morning job will book {facility}. "
        "Restart python -m bot if you changed the time of day."
    )


def _render_sidebar(config: dict) -> None:
    paths = config["_paths"]
    storage: Path = paths["storage_state"]
    st.sidebar.header("Session")
    if storage.is_file():
        updated = datetime.fromtimestamp(storage.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
        st.sidebar.success(f"Saved session found. Updated {updated}.")
    else:
        st.sidebar.warning("No saved session yet. The next booking will ask you to log in.")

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
        st.caption("The daily facility is set under Daily booking. The lists themselves live in config.yaml.")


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
    result = run_booking(facility, booking_day, time_slot, notes, confirm=confirm)
    formatted = booking_day.strftime(str(config["settings"]["date_format"]))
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
