"""Booking steps for the Metro City resident portal.

The login page is mapped in ``bot/session.py``. Everything after login depends on
menus that are not public, so each step below tries the selectors in config.yaml
and stops with a screenshot when the live page does not match.

Replace ``booking.menu_url``, ``facility_labels``, and ``date_input_selectors``
after one manual walkthrough. Keep ``auto_confirm`` off until a dry run shows
the correct facility, date, and time in the screenshot.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from urllib.parse import urljoin

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page
from playwright.sync_api import TimeoutError as PlaywrightTimeout
from playwright.sync_api import sync_playwright

from bot.common import HK, get_logger, load_config, save_screenshot, today_hk
from bot.session import (
    LoginRequired,
    LoginTimeout,
    confirm_saved_session,
    consume_dialog_messages,
    ensure_logged_in,
    open_browser,
)

# One portal browser at a time, shared by Streamlit, WhatsApp, and the morning scan.
_portal_lock = threading.Lock()


def login_once() -> dict:
    """Open the club login window, then save the session after the person clicks 登入."""
    from dotenv import load_dotenv

    from bot.common import ROOT

    load_dotenv(ROOT / ".env", override=True)
    config = load_config()
    logger = get_logger(config["_paths"]["log_dir"])
    browser = None
    playwright = None
    acquired = False
    try:
        _portal_lock.acquire()
        acquired = True
        playwright = sync_playwright().start()
        browser, _context, page = open_browser(
            playwright, config, headless=False, use_storage=False
        )
        ensure_logged_in(page, config, allow_interactive=True)
        logger.info("Login saved from the app.")
        return {
            "valid": True,
            "message": "Login saved. Midnight booking can use this session.",
            "screenshot": None,
        }
    except LoginTimeout as exc:
        return {"valid": False, "message": str(exc), "screenshot": None}
    except PlaywrightError as exc:
        logger.warning("Login window failed: %s", exc)
        return {"valid": False, "message": f"The login window could not open ({exc}).", "screenshot": None}
    except Exception as exc:
        logger.exception("Login once failed.")
        return {"valid": False, "message": f"Login did not finish: {exc}", "screenshot": None}
    finally:
        if browser is not None:
            try:
                browser.close()
            except PlaywrightError:
                pass
        if playwright is not None:
            try:
                playwright.stop()
            except Exception:
                logger.warning("Playwright did not stop cleanly.", exc_info=True)
        if acquired:
            _portal_lock.release()

STEP_ORDER = (
    "open_menu",
    "select_facility",
    "choose_date",
    "select_time_slot",
    "enter_notes",
    "confirm",
)


class BookingError(Exception):
    """A booking step finished without a reservation."""


class ElementNotFound(BookingError):
    """A configured control is missing. The selector map needs an update."""


class BookingFull(BookingError):
    """The portal says this facility and time cannot be taken."""


@dataclass
class BookingRequest:
    facility: str
    facility_label: str
    day: date
    day_text: str
    time_slot: str
    slot_variants: list[str]
    notes: str
    warnings: list[str] = field(default_factory=list)


def run_booking(
    facility: str,
    booking_date: date | datetime | str,
    time_slot: str,
    notes: str = "",
    *,
    confirm: bool | None = None,
    unattended: bool = False,
) -> dict:
    """Book one facility slot.

    Returns ``{"success": bool, "message": str, "screenshot": str | None}``.
    Playwright's sync API runs in this function. Streamlit calls it on a worker
    thread because the UI thread already has an asyncio loop.
    """
    try:
        config = load_config()
    except (OSError, ValueError) as exc:
        return _result(False, str(exc), None)
    if unattended:
        config = _for_speed(config)

    logger = get_logger(config["_paths"]["log_dir"])
    facility = (facility or "").strip()
    time_slot = (time_slot or "").strip()
    notes = (notes or "").strip()

    if facility not in config["facilities"]:
        return _result(False, f"{facility} is not listed under facilities in config.yaml.", None)
    if time_slot not in config["time_slots"]:
        return _result(False, f"{time_slot} is not listed under time_slots in config.yaml.", None)

    try:
        day = _coerce_date(booking_date)
    except ValueError as exc:
        return _result(False, str(exc), None)
    if day < today_hk():
        return _result(False, "Choose today or a later date in Hong Kong.", None)

    do_confirm = bool(config["booking"].get("auto_confirm", False)) if confirm is None else bool(confirm)
    request = _build_request(config, facility, day, time_slot, notes)
    logger.info(
        "Start booking %s on %s %s (submit=%s)",
        facility,
        request.day_text,
        time_slot,
        do_confirm,
    )

    success = False
    message = "Booking did not finish."
    screenshot = None
    browser = None
    page = None
    playwright = None
    acquired = False
    try:
        _portal_lock.acquire()
        acquired = True
        playwright = sync_playwright().start()
        browser, page = _open_booking_browser(playwright, config, unattended=unattended)
        ensure_logged_in(page, config, allow_interactive=not unattended)
        consume_dialog_messages()
        success, message = _execute(page, config, request, do_confirm)
    except LoginRequired as exc:
        if "No saved login" in str(exc):
            message = "No saved login yet. On this page, click Log in once."
        else:
            message = (
                "The saved login has expired. On this page, click Log in once. "
                "The daily job stays hidden and does not open a browser for the CAPTCHA."
            )
        logger.warning("%s", message)
    except LoginTimeout as exc:
        message = str(exc)
        logger.warning("%s", message)
    except BookingError as exc:
        message = str(exc)
        logger.warning("Booking stopped: %s", message)
    except PlaywrightTimeout as exc:
        message = f"The portal took too long to respond ({exc})."
        logger.warning("%s", message)
    except PlaywrightError as exc:
        message = _playwright_message(exc)
        logger.warning("%s", message)
    except Exception as exc:
        message = f"Booking stopped because of an unexpected error: {exc}"
        logger.exception("Unexpected booking failure.")
    finally:
        if page is not None and screenshot is None:
            screenshot = save_screenshot(page, config["_paths"]["screenshot_dir"])
        if browser is not None:
            try:
                browser.close()
            except PlaywrightError:
                logger.warning("The browser had already closed.")
        if playwright is not None:
            try:
                playwright.stop()
            except Exception:
                logger.warning("Playwright did not stop cleanly.", exc_info=True)
        if acquired:
            _portal_lock.release()
            acquired = False

    logger.info("Booking result success=%s", success)
    return _result(success, message, screenshot)


def _scan_result(
    success: bool,
    message: str,
    screenshot: str | None = None,
    *,
    facility: str = "",
    day_text: str = "",
    slots: list | None = None,
    open_slots: list | None = None,
    bookable_dates: list | None = None,
) -> dict:
    return {
        "success": success,
        "message": message,
        "screenshot": screenshot,
        "facility": facility,
        "date": day_text,
        "slots": slots or [],
        "open_slots": open_slots or [],
        "bookable_dates": bookable_dates or [],
    }


def find_open_slots(facility: str, booking_date: date | datetime | str) -> dict:
    """Read one day's grid and return which hours are still free.

    This never clicks 預訂. A WhatsApp morning check uses it with the saved login.
    If that login has expired, the result asks for a Streamlit login instead of
    waiting on a CAPTCHA nobody can see.
    """
    try:
        config = load_config()
    except (OSError, ValueError) as exc:
        return _scan_result(False, str(exc))

    logger = get_logger(config["_paths"]["log_dir"])
    facility = (facility or "").strip()
    if facility not in config["facilities"]:
        return _scan_result(False, f"{facility} is not listed under facilities in config.yaml.")
    try:
        day = _coerce_date(booking_date)
    except ValueError as exc:
        return _scan_result(False, str(exc))

    request = _build_request(config, facility, day, "07:00-08:00", "")
    browser = None
    page = None
    playwright = None
    screenshot = None
    acquired = False
    try:
        if not config["_paths"]["storage_state"].is_file():
            return _scan_result(
                False,
                "No saved login yet. On this page, click Log in once.",
                facility=facility,
                day_text=request.day_text,
            )
        _portal_lock.acquire()
        acquired = True
        playwright = sync_playwright().start()
        browser, _context, page = open_browser(
            playwright, config, headless=True, use_storage=True
        )
        try:
            ensure_logged_in(page, config, allow_interactive=False)
        except LoginRequired:
            return _scan_result(
                False,
                "The saved login has expired. On this page, click Log in once.",
                facility=facility,
                day_text=request.day_text,
            )
        consume_dialog_messages()
        step_open_menu(page, config, request)
        step_select_facility(page, config, request)
        _show_week_containing(page, config, request.day_text)
        bookable = _dates_with_slots(page)
        slots: list[dict] = []
        for column in _read_week_grid(page):
            if str(column.get("day") or "") != request.day_text:
                continue
            slots = [
                {"time": str(item.get("time") or ""), "state": str(item.get("state") or "blocked")}
                for item in column.get("hours") or []
                if item.get("time")
            ]
            break
        open_slots = [item["time"] for item in slots if item["state"] == "available"]
        if not slots:
            listed = ", ".join(bookable) if bookable else "no day on this screen"
            message = f"No hours are listed for {request.day_text}. Hours are listed for {listed}."
        elif not open_slots:
            message = f"No open hours on {request.day_text} for {facility}."
        else:
            message = f"Open on {request.day_text} for {facility}: {', '.join(open_slots)}."
        screenshot = save_screenshot(page, config["_paths"]["screenshot_dir"])
        logger.info("Scan %s", message)
        return _scan_result(
            True,
            message,
            screenshot,
            facility=facility,
            day_text=request.day_text,
            slots=slots,
            open_slots=open_slots,
            bookable_dates=bookable,
        )
    except (BookingError, PlaywrightTimeout, PlaywrightError) as exc:
        logger.warning("Slot scan stopped: %s", exc)
        if page is not None:
            screenshot = save_screenshot(page, config["_paths"]["screenshot_dir"])
        return _scan_result(False, str(exc), screenshot, facility=facility, day_text=request.day_text)
    except Exception as exc:
        logger.exception("Slot scan failed.")
        return _scan_result(False, f"Slot scan failed: {exc}", screenshot, facility=facility)
    finally:
        if browser is not None:
            try:
                browser.close()
            except PlaywrightError:
                pass
        if playwright is not None:
            try:
                playwright.stop()
            except Exception:
                logger.warning("Playwright did not stop cleanly.", exc_info=True)
        if acquired:
            _portal_lock.release()


def keep_session() -> dict:
    """Reload the portal in a hidden browser and refresh the saved cookies.

    An expired login is reported. This does not open a window or touch the CAPTCHA.
    """
    try:
        config = load_config()
    except (OSError, ValueError) as exc:
        return _result(False, str(exc), None)

    logger = get_logger(config["_paths"]["log_dir"])
    if not config["_paths"]["storage_state"].is_file():
        return _result(False, "No saved login yet. On this page, click Log in once.", None)

    browser = None
    playwright = None
    acquired = False
    try:
        _portal_lock.acquire()
        acquired = True
        playwright = sync_playwright().start()
        browser, _context, page = open_browser(
            playwright, config, headless=True, use_storage=True
        )
        ensure_logged_in(page, config, allow_interactive=False)
        logger.info("Saved login is still valid.")
        return _result(True, "Saved login is still valid.", None)
    except LoginRequired:
        message = "The saved login has expired. On this page, click Log in once."
        logger.warning(message)
        return _result(False, message, None)
    except (PlaywrightTimeout, PlaywrightError) as exc:
        logger.warning("Session refresh stopped: %s", exc)
        return _result(False, str(exc), None)
    except Exception as exc:
        logger.exception("Session refresh failed.")
        return _result(False, f"Session refresh failed: {exc}", None)
    finally:
        if browser is not None:
            try:
                browser.close()
            except PlaywrightError:
                pass
        if playwright is not None:
            try:
                playwright.stop()
            except Exception:
                logger.warning("Playwright did not stop cleanly.", exc_info=True)
        if acquired:
            _portal_lock.release()


def choose_open_slot(open_slots: list, preferred: str, book_other_hour: bool) -> str:
    """Prefer the configured hour, otherwise the earliest open hour."""
    available = [str(slot) for slot in open_slots]
    wanted = _hour_slots(preferred) if preferred else []
    if wanted and all(hour in available for hour in wanted):
        return wanted[0]
    if preferred and not book_other_hour:
        return ""
    return available[0] if available else ""


def grab_open_slot(
    facility: str,
    booking_date: date | datetime | str,
    preferred: str = "",
    book_other_hour: bool = True,
    ready_at: datetime | None = None,
) -> dict:
    """Open the facility page, wait until release if asked, then book at once.

    The hidden browser is opened before ``ready_at`` so midnight only has to
    refresh the grid and submit. If that day has no hours yet, the same page
    is checked again until ``wait_for_open_seconds`` runs out.
    """
    try:
        config = _for_speed(load_config())
    except (OSError, ValueError) as exc:
        return _result(False, str(exc), None)

    logger = get_logger(config["_paths"]["log_dir"])
    facility = (facility or "").strip()
    preferred = (preferred or "").strip()
    if facility not in config["facilities"]:
        return _result(False, f"{facility} is not listed under facilities in config.yaml.", None)
    if preferred and preferred not in config["time_slots"] and len(_hour_slots(preferred)) == 1:
        return _result(False, f"{preferred} is not listed under time_slots in config.yaml.", None)
    try:
        day = _coerce_date(booking_date)
    except ValueError as exc:
        return _result(False, str(exc), None)

    schedule = config.get("schedule") or {}
    wait_seconds = max(0, min(180, int(schedule.get("wait_for_open_seconds") or 0)))
    retry_seconds = _retry_seconds(schedule)
    probe = _build_request(config, facility, day, preferred or "07:00-08:00", "")
    browser = None
    page = None
    playwright = None
    screenshot = None
    acquired = False
    try:
        if not config["_paths"]["storage_state"].is_file():
            return _result(False, "No saved login yet. On this page, click Log in once.", None)
        _portal_lock.acquire()
        acquired = True
        playwright = sync_playwright().start()
        browser, page = _open_booking_browser(playwright, config, unattended=True)
        _open_facility_ready(page, config, probe)
        if ready_at is not None:
            _wait_until_release(ready_at, logger)
        started = time.monotonic()
        deadline = started + wait_seconds
        on_grid = False
        fresh_after_release = ready_at is not None
        open_hours: list[str] = []
        while True:
            try:
                if fresh_after_release or on_grid:
                    _refresh_week(page, config, probe.day_text)
                    on_grid = True
                    fresh_after_release = False
                else:
                    _show_week_containing(page, config, probe.day_text)
                    on_grid = True
            except ElementNotFound:
                on_grid = False
                if time.monotonic() >= deadline:
                    raise
                logger.info("The day is not on the grid yet. Checking again in %.1fs.", retry_seconds)
                page.wait_for_timeout(int(retry_seconds * 1000))
                continue
            open_hours, listed = _open_hours_on_day(page, probe.day_text)
            slot = choose_open_slot(open_hours, preferred, book_other_hour)
            if slot:
                logger.info("Open hour found. Booking %s immediately.", slot)
                request = _build_request(config, facility, day, slot, "")
                step_select_time_slot(page, config, request)
                step_confirm(page, config, request)
                elapsed = time.monotonic() - started
                delay = (datetime.now(HK) - ready_at).total_seconds() if ready_at is not None else elapsed
                message = f"Booked {facility} on {probe.day_text} at {slot}."
                if ready_at is not None:
                    message += f" Submitted {delay:.1f}s after {ready_at.strftime('%H:%M:%S')}."
                    logger.info("Submit finished %.1fs after release, %.0f ms on the booking path.", delay, elapsed * 1000)
                else:
                    logger.info("Submit finished in %.0f ms.", elapsed * 1000)
                screenshot = save_screenshot(page, config["_paths"]["screenshot_dir"])
                return {
                    **_result(True, message, screenshot),
                    "facility": facility,
                    "date": probe.day_text,
                    "open_slots": open_hours,
                }
            if listed or time.monotonic() >= deadline:
                if not listed:
                    message = f"No hours were listed for {probe.day_text}."
                elif preferred and not book_other_hour:
                    message = f"{preferred} is not open on {probe.day_text}."
                else:
                    message = f"No open hours on {probe.day_text} for {facility}."
                screenshot = save_screenshot(page, config["_paths"]["screenshot_dir"])
                return {
                    **_result(False, message, screenshot),
                    "facility": facility,
                    "date": probe.day_text,
                    "open_slots": open_hours,
                }
            logger.info("No hours on %s yet. Checking again in %.1fs.", probe.day_text, retry_seconds)
            page.wait_for_timeout(int(retry_seconds * 1000))
    except LoginRequired:
        message = (
            "The saved login has expired. On this page, click Log in once. "
            "The daily job stays hidden and does not open a browser for the CAPTCHA."
        )
        logger.warning("%s", message)
        return _result(False, message, screenshot)
    except (BookingError, PlaywrightTimeout, PlaywrightError) as exc:
        logger.warning("Fast booking stopped: %s", exc)
        if page is not None:
            screenshot = save_screenshot(page, config["_paths"]["screenshot_dir"])
        return _result(False, str(exc), screenshot)
    except Exception as exc:
        logger.exception("Fast booking failed.")
        return _result(False, f"Booking stopped because of an unexpected error: {exc}", screenshot)
    finally:
        if browser is not None:
            try:
                browser.close()
            except PlaywrightError:
                pass
        if playwright is not None:
            try:
                playwright.stop()
            except Exception:
                logger.warning("Playwright did not stop cleanly.", exc_info=True)
        if acquired:
            _portal_lock.release()


def _open_booking_browser(playwright, config: dict, *, unattended: bool = False):
    """Use a hidden window only when a saved session is allowed to skip the UI.

    If that session is already expired, close it and reopen a visible window
    before anyone is asked for a CAPTCHA.
    """
    logger = get_logger()
    storage = config["_paths"]["storage_state"]
    use_storage = storage.is_file()
    if unattended:
        if not use_storage:
            raise LoginRequired("No saved login yet.")
        browser, _context, page = open_browser(
            playwright, config, headless=True, use_storage=True
        )
        return browser, page
    headless = bool(config["settings"].get("headless_if_session_valid") and use_storage)
    if not headless:
        browser, _context, page = open_browser(
            playwright, config, headless=False, use_storage=use_storage
        )
        return browser, page

    browser, _context, page = open_browser(
        playwright, config, headless=True, use_storage=True
    )
    reuse = False
    try:
        ensure_logged_in(page, config, allow_interactive=False)
        reuse = True
        return browser, page
    except LoginRequired:
        logger.info("Saved session needs a fresh login. Opening a visible browser.")
    except PlaywrightError:
        logger.warning("Headless session check failed. Opening a visible browser.", exc_info=True)
    finally:
        if not reuse:
            try:
                browser.close()
            except PlaywrightError:
                pass

    browser, _context, page = open_browser(
        playwright, config, headless=False, use_storage=True
    )
    return browser, page


def _execute(page: Page, config: dict, request: BookingRequest, do_confirm: bool) -> tuple[bool, str]:
    booking = config["booking"]
    order = [str(step) for step in booking.get("step_order") or STEP_ORDER]
    unknown = [step for step in order if step not in STEP_ORDER]
    if unknown:
        raise BookingError(
            "config.yaml step_order has unknown steps: " + ", ".join(unknown)
        )

    completed: list[str] = []
    summary = f"{request.facility} · {request.day_text} · {request.time_slot}"
    handlers = {
        "open_menu": step_open_menu,
        "select_facility": step_select_facility,
        "choose_date": step_choose_date,
        "select_time_slot": step_select_time_slot,
        "enter_notes": step_enter_notes,
        "confirm": step_confirm,
    }

    for name in order:
        if name == "confirm" and not do_confirm:
            return False, _prepared_message(summary, completed, request.warnings)
        if name == "enter_notes" and not request.notes:
            continue

        _guard_session(page, config)
        get_logger().info("Step %s at %s", name, page.url)
        try:
            handlers[name](page, config, request)
        except BookingError as exc:
            raise BookingError(_with_progress(exc, completed)) from exc
        completed.append(name)
        _pause(page, config)
        if name == "select_time_slot":
            _raise_if_full(page, config, completed)

    if "confirm" not in completed:
        return False, _prepared_message(summary, completed, request.warnings)

    extra = _warning_text(request.warnings)
    marker = _matching_marker(page, booking.get("success_markers") or [])
    if marker:
        return True, f"Booking submitted for {summary}. The page showed “{marker}”.{extra}"
    return True, (
        f"Booking submitted for {summary}. "
        f"The chosen hour is now marked booked, or the result page used an unlisted success phrase.{extra}"
    )


def step_open_menu(page: Page, config: dict, request: BookingRequest) -> None:
    """Open 會所預訂, or the facility's Booking-Details page when its URL is known."""
    detail = _facility_url(config, request.facility)
    target = detail or str(config["booking"].get("menu_url") or "").strip()
    if target:
        page.goto(urljoin(config["login_url"], target), wait_until="domcontentloaded")
        _pause(page, config)
        _guard_session(page, config)
        return

    texts = [str(item) for item in config["booking"].get("menu_link_texts") or []]
    for text in texts:
        if _click_named(page, [text], roles=("link", "button")):
            _wait_document(page)
            _guard_session(page, config)
            return

    raise ElementNotFound(
        f"Could not open the booking menu from {page.url}. "
        f"Tried: {', '.join(texts) or '(no menu text configured)'}. "
        "Set booking.menu_url or booking.facility_urls in config.yaml."
    )


def step_select_facility(page: Page, config: dict, request: BookingRequest) -> None:
    """Open the facility grid.

    Booking-Details.aspx shows the facility name in ``.pe_booking_detail_name``.
    When the bot is still on Facility.aspx, it clicks that name. Other facilities
    need ``booking.facility_urls`` once you copy ``Booking-Details.aspx?Id=``
    from the address bar.
    """
    label = request.facility_label
    if _detail_shows_facility(page, label):
        get_logger().info("Already on the details page for %s", label)
        return

    detail = _facility_url(config, request.facility)
    if detail and "Booking-Details.aspx" not in page.url:
        page.goto(urljoin(config["login_url"], detail), wait_until="domcontentloaded")
        _pause(page, config)
        _guard_session(page, config)
        if _detail_shows_facility(page, label):
            return

    if _select_option(page, label):
        return
    if _click_named(page, [label], roles=("link",), exact=True):
        _wait_document(page)
        _guard_session(page, config)
        return
    if _click_named(page, [label, request.facility], roles=("button", "link")):
        _wait_document(page)
        _guard_session(page, config)
        return

    visible = _facility_names_on_page(page)
    shown = ", ".join(visible) if visible else "none"
    raise ElementNotFound(
        f"Could not find facility “{label}” on {page.url}. "
        f"Facilities on this page: {shown}."
    )


def step_choose_date(page: Page, config: dict, request: BookingRequest) -> None:
    """Show the week that contains the chosen date.

    The details page keeps the date in ``#ContentPlaceHolder1_txtSearchDate``
    (readonly, format yyyy/mm/dd). 查詢 (``#ContentPlaceHolder1_btnSearch``) posts
    the form and reloads the seven ``i.WeekOfDate`` columns. If that column is
    already on screen, 查詢 is skipped.
    """
    if page.locator("#ContentPlaceHolder1_txtSearchDate").count() or page.locator("i.WeekOfDate").count():
        _show_week_containing(page, config, request.day_text)
        return

    selectors = [str(item) for item in config["booking"].get("date_input_selectors") or []]
    for selector in selectors:
        target = _first_visible(page.locator(selector))
        if target is None:
            continue
        try:
            target.evaluate("el => el.removeAttribute('readonly')")
            target.click()
            target.fill(request.day_text)
            target.evaluate(
                """(el, value) => {
                    el.value = value;
                    el.dispatchEvent(new Event('input', {bubbles: true}));
                    el.dispatchEvent(new Event('change', {bubbles: true}));
                    el.dispatchEvent(new Event('blur', {bubbles: true}));
                }""",
                request.day_text,
            )
            get_logger().info("Entered date %s with selector %s", request.day_text, selector)
            return
        except PlaywrightError:
            get_logger().info("Date selector %s was not usable.", selector)
            continue

    raise ElementNotFound(
        f"Could not find a date field for {request.day_text} on {page.url}. "
        "Update booking.date_input_selectors after inspecting the date control."
    )


def step_select_time_slot(page: Page, config: dict, request: BookingRequest) -> None:
    """Tick the hour cell for this date, then open the 預訂 summary.

    Available cells use ``p.pe_booking_tab4`` and a hidden ``input[name=timeLot]``.
    Booked cells use ``p.pe_booking_tab2`` and a clock icon. The click has to hit
    the ``li`` so the page script selects that day and clears any other day.
    A value such as 09:00-11:00 selects 09:00-10:00 and 10:00-11:00.
    """
    if page.locator("i.WeekOfDate").count():
        _select_week_slots(page, request)
        _open_booking_summary(page)
        return

    full_markers = [str(item) for item in config["booking"].get("full_markers") or []]
    for variant in request.slot_variants:
        clicked = _click_named(page, [variant], roles=("button", "link", "radio"))
        if not clicked:
            clicked = _click_cell(page, variant)
        if not clicked:
            continue
        _pause(page, config)
        if _element_text_has_marker(page, variant, full_markers):
            raise BookingFull(
                f"The {variant} slot looks unavailable. The page includes a full-booking message."
            )
        get_logger().info("Selected time slot %s", variant)
        return

    raise ElementNotFound(
        f"Could not find time slot “{request.time_slot}” on {page.url}. "
        "Change the time_slots entry so it matches the portal text exactly."
    )


def step_enter_notes(page: Page, config: dict, request: BookingRequest) -> None:
    """Write optional notes when a remarks box exists.

    Missing notes fields are a warning, not a failed booking. The note still
    appears in the Streamlit result and in any notification.
    """
    if not request.notes:
        return
    selectors = [str(item) for item in config["booking"].get("notes_selectors") or []]
    for selector in selectors:
        target = _first_visible(page.locator(selector))
        if target is None:
            continue
        try:
            target.click()
            target.fill(request.notes)
            get_logger().info("Filled notes with selector %s", selector)
            return
        except PlaywrightError:
            continue
    request.warnings.append(
        "No remarks field was found, so the notes were not sent to the portal."
    )
    get_logger().warning(request.warnings[-1])


def step_confirm(page: Page, config: dict, request: BookingRequest) -> None:
    """Click 確認預訂.

    預訂 only opens the summary dialog. The submit control is
    ``#ContentPlaceHolder1_btnSend``. After the postback, a slot that was free
    and is now ``pe_booking_tab2`` counts as booked.
    """
    if page.locator("#btnSendBook").count() or page.locator("#ContentPlaceHolder1_btnSend").count():
        _confirm_portal_booking(page, config, request)
        return

    texts = [str(item) for item in config["booking"].get("confirm_button_texts") or []]
    if not _click_named(page, texts, roles=("button", "link"), exact=True):
        if not _click_submit_value(page, texts):
            if not _click_named(page, texts, roles=("button", "link"), exact=False):
                raise ElementNotFound(
                    f"Could not find a confirmation button on {page.url}. "
                    f"Tried: {', '.join(texts) or '(none)'}."
                )
    _wait_document(page)
    _pause(page, config)

    booking = config["booking"]
    full = _matching_marker(page, booking.get("full_markers") or [])
    if full:
        raise BookingFull(f"The portal refused the slot ({full}).")
    error = _matching_marker(page, booking.get("error_markers") or [])
    if error:
        raise BookingError(f"The portal returned an error ({error}).")
    success = _matching_marker(page, booking.get("success_markers") or [])
    if not success:
        raise BookingError(
            "The confirmation control was clicked, but no success message appeared. "
            "Check the screenshot before trying again so the same slot is not submitted twice. "
            "Then set booking.success_markers to the exact text on the result page."
        )


def _guard_session(page: Page, config: dict) -> None:
    """Log in again if a step lands back on Login.aspx. One interactive attempt only."""
    if is_login_redirect(page):
        get_logger().warning("The portal returned to the login page during booking.")
        ensure_logged_in(page, config, allow_interactive=True)


def is_login_redirect(page: Page) -> bool:
    from bot.session import is_login_page

    return is_login_page(page)


def _facility_names_on_page(page: Page) -> list[str]:
    """Visible facility titles on Facility.aspx, skipping the 可預訂 buttons."""
    links = page.locator("a[href*='Booking-Details.aspx']")
    names: list[str] = []
    try:
        count = min(links.count(), 40)
    except PlaywrightError:
        return names
    for index in range(count):
        try:
            text = " ".join(links.nth(index).inner_text(timeout=1000).split())
        except PlaywrightError:
            continue
        if text and text != "可預訂" and text not in names:
            names.append(text)
    return names


def _facility_url(config: dict, facility: str) -> str:
    urls = config["booking"].get("facility_urls") or {}
    return str(urls.get(facility) or "").strip()


def _detail_shows_facility(page: Page, label: str) -> bool:
    if "Booking-Details.aspx" not in page.url:
        return False
    heading = page.locator(".pe_booking_detail_name, .pub_tit_b")
    try:
        if heading.count() == 0:
            return False
        return label in heading.first.inner_text(timeout=3000)
    except PlaywrightError:
        return False


def _refresh_week(page: Page, config: dict, day_text: str) -> None:
    """Reload the target day even when that date is already on the week grid."""
    field = page.locator("#ContentPlaceHolder1_txtSearchDate")
    search = page.locator("#ContentPlaceHolder1_btnSearch")
    if field.count() and search.count():
        _reload_week(page, config, day_text)
        return
    _show_week_containing(page, config, day_text)


def _reload_week(page: Page, config: dict, day_text: str) -> None:
    """Run 查詢 again on the page that is already open."""
    field = page.locator("#ContentPlaceHolder1_txtSearchDate")
    search = page.locator("#ContentPlaceHolder1_btnSearch")
    if field.count() == 0 or search.count() == 0:
        raise ElementNotFound("The 查詢 date box is missing, so the grid cannot be refreshed.")
    field.evaluate(
        """(el, value) => {
            el.removeAttribute('readonly');
            el.value = value;
            el.dispatchEvent(new Event('input', {bubbles: true}));
            el.dispatchEvent(new Event('change', {bubbles: true}));
        }""",
        day_text,
    )
    search.click()
    _wait_document(page)
    _pause(page, config)
    _guard_session(page, config)
    _raise_for_portal_alert()


def _open_hours_on_day(page: Page, day_text: str) -> tuple[list[str], bool]:
    for column in _read_week_grid(page):
        if str(column.get("day") or "") != day_text:
            continue
        hours = [item for item in column.get("hours") or [] if item.get("time")]
        open_hours = [str(item["time"]) for item in hours if item.get("state") == "available"]
        return open_hours, bool(hours)
    return [], False


def _read_week_grid(page: Page) -> list[dict]:
    """Read every visible day and hour in one page script."""
    try:
        rows = page.evaluate(
            """() => {
                const headers = Array.from(document.querySelectorAll("i.WeekOfDate"));
                const columns = Array.from(document.querySelectorAll("tr.pe_booking_con > td"));
                const out = [];
                const count = Math.min(headers.length, columns.length);
                for (let i = 0; i < count; i++) {
                    const day = (headers[i].textContent || "").trim();
                    const hours = [];
                    for (const item of columns[i].querySelectorAll("li")) {
                        const label = item.querySelector("span.pe_time_slot");
                        if (!label) continue;
                        const time = (label.textContent || "").trim();
                        if (!time) continue;
                        const mark = item.querySelector("p");
                        const cls = mark ? (mark.className || "") : "";
                        let state = "blocked";
                        if (cls.includes("pe_booking_tab4")) state = "available";
                        else if (cls.includes("pe_booking_tab2")) state = "booked";
                        hours.push({time, state});
                    }
                    out.push({day, hours});
                }
                return out;
            }"""
        )
    except PlaywrightError:
        return []
    return rows if isinstance(rows, list) else []


def _for_speed(config: dict) -> dict:
    """Drop the visible-browser pauses for a hidden booking."""
    settings = dict(config["settings"])
    settings["slow_mo_ms"] = 0
    settings["action_delay_ms"] = 0
    faster = dict(config)
    faster["settings"] = settings
    return faster


def _retry_seconds(schedule: dict) -> float:
    try:
        value = float(schedule.get("retry_seconds") or 0.5)
    except (TypeError, ValueError):
        value = 0.5
    return max(0.25, min(15.0, value))


def _wait_until_release(ready_at: datetime, logger) -> None:
    """Hold the already-open facility page until the release clock."""
    target = ready_at if ready_at.tzinfo is not None else ready_at.replace(tzinfo=HK)
    logger.info("Facility page is open. Waiting until %s to book.", target.strftime("%Y-%m-%d %H:%M:%S %Z"))
    while True:
        remaining = (target - datetime.now(HK)).total_seconds()
        if remaining <= 0:
            logger.info("Release time reached. Booking now.")
            return
        time.sleep(0.02 if remaining < 1 else min(0.25, remaining))


def _open_facility_ready(page: Page, config: dict, request: BookingRequest) -> None:
    """Open the facility grid with the saved login, skipping the extra probe page."""
    detail = _facility_url(config, request.facility)
    if detail:
        page.goto(urljoin(config["login_url"], detail), wait_until="domcontentloaded")
        confirm_saved_session(page, config)
        consume_dialog_messages()
        if _detail_shows_facility(page, request.facility_label):
            return
    ensure_logged_in(page, config, allow_interactive=False)
    consume_dialog_messages()
    step_open_menu(page, config, request)
    step_select_facility(page, config, request)


def _show_week_containing(page: Page, config: dict, day_text: str) -> None:
    if _week_column(page, day_text) is not None:
        get_logger().info("Date %s is already on the week grid.", day_text)
        return

    field = page.locator("#ContentPlaceHolder1_txtSearchDate")
    search = page.locator("#ContentPlaceHolder1_btnSearch")
    if field.count() == 0 or search.count() == 0:
        raise ElementNotFound(
            f"The week grid does not include {day_text}, and the 查詢 date box is missing."
        )

    field.evaluate(
        """(el, value) => {
            el.removeAttribute('readonly');
            el.value = value;
            el.dispatchEvent(new Event('input', {bubbles: true}));
            el.dispatchEvent(new Event('change', {bubbles: true}));
        }""",
        day_text,
    )
    get_logger().info("Searching the week that contains %s", day_text)
    search.click()
    _wait_document(page)
    _pause(page, config)
    _guard_session(page, config)
    _raise_for_portal_alert()
    if _week_column(page, day_text) is None:
        raise ElementNotFound(
            f"The booking grid does not include {day_text}. "
            "The date picker on this screen only offers a limited range of days."
        )


def _select_week_slots(page: Page, request: BookingRequest) -> None:
    column = _week_column(page, request.day_text)
    if column is None:
        raise ElementNotFound(f"Could not find the column for {request.day_text}.")

    hours = _hour_slots(request.time_slot)
    if len(hours) > 2:
        raise BookingError(
            f"{request.time_slot} is {len(hours)} hours. This details page allows at most 2 hours in one booking."
        )

    listed = _column_hours(column)
    for hour in hours:
        item = _slot_item(column, hour)
        if item is None:
            if not listed:
                bookable = _dates_with_slots(page)
                when = ", ".join(bookable) if bookable else "none of the days on this screen"
                raise ElementNotFound(
                    f"{request.day_text} is on the calendar, but this facility has no hours that day. "
                    f"Hours are listed for {when}."
                )
            raise ElementNotFound(
                f"Could not find {hour} on {request.day_text}. "
                f"Hours that day: {', '.join(listed)}."
            )
        state = _slot_state(item)
        if state != "available":
            description = "already booked" if state == "booked" else "not open for booking"
            raise BookingFull(f"{request.day_text} {hour} is {description}.")
        item.scroll_into_view_if_needed()
        item.click()
        checkbox = item.locator("input[name='timeLot']")
        checked = _wait_until_checked(page, checkbox)
        if not checked:
            raise BookingError(
                f"The page did not keep {hour} selected. It may require a neighbouring hour as well."
            )
        get_logger().info("Selected %s %s", request.day_text, hour)

    _raise_for_portal_alert()


def _open_booking_summary(page: Page) -> None:
    """Click 預訂. This opens the fee dialog and does not submit the booking."""
    button = page.locator("#btnSendBook")
    if button.count() == 0:
        raise ElementNotFound("Could not find the 預訂 button (#btnSendBook).")
    button.click()
    try:
        page.locator(".fixed_dialog").wait_for(state="visible", timeout=8000)
    except PlaywrightTimeout:
        _raise_for_portal_alert()
        raise BookingError("預訂 did not open the confirmation dialog.")
    _raise_for_portal_alert()
    get_logger().info("Opened the booking summary dialog.")


def _confirm_portal_booking(page: Page, config: dict, request: BookingRequest) -> None:
    dialog = page.locator(".fixed_dialog")
    try:
        visible = dialog.count() > 0 and dialog.first.is_visible()
    except PlaywrightError:
        visible = False
    if not visible:
        _open_booking_summary(page)

    submit = page.locator("#ContentPlaceHolder1_btnSend")
    if submit.count() == 0:
        raise ElementNotFound("Could not find 確認預訂 (#ContentPlaceHolder1_btnSend).")
    get_logger().info("Submitting 確認預訂")
    submit.click()
    _wait_document(page)
    _pause(page, config)
    _guard_session(page, config)
    note = _portal_alert_or_error()
    if note:
        get_logger().info("Portal reported success: %s", note)
        return

    booking = config["booking"]
    success = _matching_marker(page, booking.get("success_markers") or [])
    if success:
        return
    for hour in _hour_slots(request.time_slot):
        column = _week_column(page, request.day_text)
        item = _slot_item(column, hour) if column is not None else None
        if item is not None and _slot_state(item) == "booked":
            get_logger().info("After submit, %s %s is marked booked.", request.day_text, hour)
            return

    error = _matching_marker(page, booking.get("error_markers") or [])
    if error:
        raise BookingError(f"The portal returned an error ({error}).")
    raise BookingError(
        "確認預訂 was clicked, but the slot is not marked booked and no success message appeared. "
        "Check the screenshot before trying again."
    )


def _week_column(page: Page, day_text: str):
    headers = page.locator("i.WeekOfDate")
    try:
        count = headers.count()
    except PlaywrightError:
        return None
    for index in range(count):
        try:
            text = headers.nth(index).inner_text(timeout=2000).strip()
        except PlaywrightError:
            continue
        if text == day_text:
            columns = page.locator("tr.pe_booking_con > td")
            if columns.count() <= index:
                return None
            return columns.nth(index)
    return None


def _column_hours(column) -> list[str]:
    labels = column.locator("span.pe_time_slot")
    hours: list[str] = []
    try:
        count = labels.count()
    except PlaywrightError:
        return hours
    for index in range(count):
        try:
            text = labels.nth(index).inner_text(timeout=1000).strip()
        except PlaywrightError:
            continue
        if text and text not in hours:
            hours.append(text)
    return hours


def _dates_with_slots(page: Page) -> list[str]:
    """Week dates whose column actually contains time cells."""
    found: list[str] = []
    for column in _read_week_grid(page):
        day = str(column.get("day") or "").strip()
        hours = column.get("hours") or []
        if day and hours and day not in found:
            found.append(day)
    return found


def _slot_item(column, hour: str):
    if column is None:
        return None
    items = column.locator("li").filter(has_text=hour)
    try:
        if items.count():
            return items.first
    except PlaywrightError:
        return None
    return None


def _slot_state(item) -> str:
    """Return available, booked, or blocked from the cell class on this page."""
    try:
        class_name = item.locator("p").first.get_attribute("class") or ""
    except PlaywrightError:
        return "blocked"
    if "pe_booking_tab4" in class_name:
        return "available"
    if "pe_booking_tab2" in class_name:
        return "booked"
    return "blocked"


def _hour_slots(slot: str) -> list[str]:
    """Split a same-day range into the one-hour labels used on the grid."""
    compact = slot.strip().replace(" ", "")
    if compact.count("-") != 1:
        return [slot.strip()]
    start, end = compact.split("-", 1)
    try:
        start_hour, start_minute = (int(part) for part in start.split(":"))
        end_hour, end_minute = (int(part) for part in end.split(":"))
    except ValueError:
        return [slot.strip()]
    if (start_minute, end_minute) != (0, 0) or end_hour <= start_hour or end_hour - start_hour > 6:
        return [slot.strip()]
    return [f"{hour:02d}:00-{(hour + 1):02d}:00" for hour in range(start_hour, end_hour)]


def _raise_for_portal_alert() -> None:
    messages = consume_dialog_messages()
    if messages:
        raise BookingError("The portal said: " + " ".join(messages))


def _portal_alert_or_error() -> str:
    """Raise for a refusal alert. Return text when the alert itself reports success."""
    notes: list[str] = []
    errors: list[str] = []
    for message in consume_dialog_messages():
        if "成功" in message:
            notes.append(message)
        else:
            errors.append(message)
    if errors:
        raise BookingError("The portal said: " + " ".join(errors))
    return " ".join(notes)


def _wait_until_checked(page: Page, checkbox) -> bool:
    deadline = time.monotonic() + 0.8
    while time.monotonic() < deadline:
        try:
            if checkbox.count() > 0 and checkbox.first.is_checked():
                return True
        except PlaywrightError:
            return False
        page.wait_for_timeout(20)
    try:
        return checkbox.count() > 0 and checkbox.first.is_checked()
    except PlaywrightError:
        return False


def _pause_brief(page: Page) -> None:
    page.wait_for_timeout(40)


def _build_request(config: dict, facility: str, day: date, time_slot: str, notes: str) -> BookingRequest:
    labels = config["booking"].get("facility_labels") or {}
    label = str(labels.get(facility) or facility).strip()
    day_text = day.strftime(str(config["settings"]["date_format"]))
    variants = [time_slot]
    if "-" in time_slot:
        variants.extend(
            [
                time_slot.replace("-", " - "),
                time_slot.replace("-", "–"),
                time_slot.replace("-", "~"),
            ]
        )
    # Preserve order while dropping duplicates.
    unique = list(dict.fromkeys(variants))
    return BookingRequest(
        facility=facility,
        facility_label=label,
        day=day,
        day_text=day_text,
        time_slot=time_slot,
        slot_variants=unique,
        notes=notes,
    )


def _coerce_date(value: date | datetime | str) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    try:
        return date.fromisoformat(text[:10])
    except ValueError as exc:
        raise ValueError("The booking date must be a real calendar date.") from exc


def _prepared_message(summary: str, completed: list[str], warnings: list[str]) -> str:
    done = ", ".join(completed) if completed else "none"
    text = (
        f"Prepared {summary} and stopped before the final submit. "
        f"Completed steps: {done}. "
        "The screenshot shows how far the mapped pages got. "
        "Turn on “Submit the booking on the portal” when that screen is the right facility and time."
    )
    return text + _warning_text(warnings)


def _with_progress(exc: Exception, completed: list[str]) -> str:
    if not completed:
        return str(exc)
    return f"Completed steps: {', '.join(completed)}. {exc}"


def _warning_text(warnings: list[str]) -> str:
    if not warnings:
        return ""
    return " " + " ".join(warnings)


def _raise_if_full(page: Page, config: dict, completed: list[str]) -> None:
    marker = _matching_marker(page, config["booking"].get("full_markers") or [])
    if marker:
        message = f"The portal reports this slot is unavailable ({marker})."
        raise BookingFull(_with_progress(BookingError(message), completed))


def _matching_marker(page: Page, markers: list) -> str:
    if not markers:
        return ""
    text = _body_text(page)
    for marker in markers:
        token = str(marker).strip()
        if token and token in text:
            return token
    return ""


def _element_text_has_marker(page: Page, label: str, markers: list[str]) -> bool:
    if not markers:
        return False
    locator = page.get_by_text(label, exact=False)
    count = min(locator.count(), 4)
    for index in range(count):
        try:
            snippet = locator.nth(index).inner_text(timeout=2000)
        except PlaywrightError:
            continue
        if any(marker in snippet for marker in markers):
            return True
    return False


def _body_text(page: Page) -> str:
    try:
        return page.inner_text("body", timeout=5000)
    except PlaywrightError:
        return ""


def _select_option(page: Page, label: str) -> bool:
    selects = page.locator("select")
    try:
        count = min(selects.count(), 12)
    except PlaywrightError:
        return False
    for index in range(count):
        control = selects.nth(index)
        try:
            if not control.is_visible():
                continue
            control.select_option(label=label)
            get_logger().info("Selected facility option %s", label)
            return True
        except PlaywrightError:
            continue
    return False


def _click_named(page: Page, texts: list[str], *, roles: tuple[str, ...], exact: bool = False) -> bool:
    for text in texts:
        cleaned = text.strip()
        if not cleaned:
            continue
        for role in roles:
            locator = page.get_by_role(role, name=cleaned, exact=exact)
            if _click_first_visible(locator):
                get_logger().info("Clicked %s “%s”", role, cleaned)
                return True
    return False


def _click_submit_value(page: Page, texts: list[str]) -> bool:
    for text in texts:
        cleaned = text.strip()
        if not cleaned or any(char in cleaned for char in "\"'[]"):
            continue
        locator = page.locator(
            f"input[type='submit'][value='{cleaned}'], input[type='button'][value='{cleaned}']"
        )
        try:
            clicked = _click_first_visible(locator)
        except PlaywrightError:
            continue
        if clicked:
            get_logger().info("Clicked submit value “%s”", cleaned)
            return True
    return False


def _click_text_node(page: Page, texts: list[str]) -> bool:
    for text in texts:
        cleaned = text.strip()
        if not cleaned:
            continue
        locator = page.locator("a, button, label, td").filter(has_text=cleaned)
        if _click_first_visible(locator):
            get_logger().info("Clicked text “%s”", cleaned)
            return True
    return False


def _click_cell(page: Page, text: str) -> bool:
    locator = page.locator("td, label, li, a, button").filter(has_text=text)
    if _click_first_visible(locator):
        get_logger().info("Clicked slot cell “%s”", text)
        return True
    return False


def _click_first_visible(locator) -> bool:
    try:
        count = min(locator.count(), 6)
    except PlaywrightError:
        return False
    for index in range(count):
        item = locator.nth(index)
        try:
            if item.is_visible():
                item.click()
                return True
        except PlaywrightError:
            continue
    return False


def _first_visible(locator):
    try:
        count = min(locator.count(), 8)
    except PlaywrightError:
        return None
    for index in range(count):
        item = locator.nth(index)
        try:
            if item.is_visible():
                return item
        except PlaywrightError:
            continue
    return None


def _wait_document(page: Page) -> None:
    try:
        page.wait_for_load_state("domcontentloaded", timeout=8000)
    except PlaywrightTimeout:
        pass


def _pause(page: Page, config: dict) -> None:
    page.wait_for_timeout(int(config["settings"]["action_delay_ms"]))


def _playwright_message(exc: PlaywrightError) -> str:
    text = str(exc)
    lowered = text.lower()
    if "closed" in lowered or "target page" in lowered:
        return "The browser window was closed before the run finished."
    if "Executable doesn't exist" in text or "BrowserType.launch" in text:
        return (
            "Chromium is not installed for Playwright. Run `playwright install chromium`, "
            "or set settings.browser_channel to chrome or msedge."
        )
    return f"The browser stopped the run: {exc}"


def _result(success: bool, message: str, screenshot: str | None) -> dict:
    return {"success": success, "message": message, "screenshot": screenshot}
