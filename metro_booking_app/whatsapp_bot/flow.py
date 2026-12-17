"""Option menus. A booking is submitted only after the Confirm booking tap."""

from __future__ import annotations

from datetime import date, timedelta

from bot.booker import _hour_slots, find_open_slots, run_booking
from bot.common import get_logger, load_config, today_hk
from whatsapp_bot.api import allowed_numbers, send_buttons, send_image, send_list, send_text
from whatsapp_bot.store import clear_state, load_state, load_watch, save_last_scan, save_state, save_watch

MAIN_ROWS = (
    {"id": "menu:book", "title": "Book a court", "description": "Choose facility, date, and an open hour"},
    {"id": "menu:check", "title": "Check open slots", "description": "Look up one date without booking"},
    {"id": "menu:watch", "title": "Set morning watch", "description": "Check one date every morning"},
    {"id": "menu:status", "title": "Show morning watch", "description": "The saved facility, date, and time"},
)


def handle_message(phone: str, kind: str, value: str) -> None:
    if phone not in allowed_numbers():
        get_logger().warning("Ignored a WhatsApp message from a number that is not allowlisted.")
        return
    value = (value or "").strip()
    if kind == "text" and value.lower() in {"menu", "hi", "hello", "start", "help"}:
        clear_state(phone)
        send_main_menu(phone)
        return

    choice = value if kind == "id" else value.lower()
    if choice in {"menu:book", "menu:check", "menu:watch", "menu:status"} or choice.startswith(
        ("facility:", "date:", "book|", "offset:", "prefer:", "clock:", "confirm:")
    ):
        _route_id(phone, choice)
        return
    send_main_menu(phone)


def send_main_menu(phone: str) -> None:
    send_text(phone, "Metro City booking. Tap an option. Send MENU any time to start again.")
    send_list(phone, "What do you want to do?", "Options", list(MAIN_ROWS), "Menu")


def deliver_scan(phone: str, result: dict, *, offer_booking: bool) -> None:
    """Send the scan text, the grid screenshot, and a tappable list of open hours."""
    save_last_scan(result)
    send_text(phone, result.get("message") or "The scan finished.")
    send_image(phone, result.get("screenshot"), "Booking grid")
    if not offer_booking or not result.get("success"):
        return
    facility = str(result.get("facility") or "")
    try:
        day = _portal_day(str(result.get("date") or ""))
    except ValueError:
        return
    rows = [
        {
            "id": f"book|{facility}|{day.isoformat()}|{slot}",
            "title": slot,
            "description": facility[:72],
        }
        for slot in result.get("open_slots") or []
    ]
    if rows:
        send_text(phone, "Tap an open hour. Nothing is booked until you tap Confirm booking.")
        _send_rows(phone, "Open hours", rows)


def _route_id(phone: str, choice: str) -> None:
    state = load_state(phone)
    if choice == "menu:status":
        _send_status(phone)
        return
    if choice == "menu:book":
        save_state(phone, {"step": "facility", "purpose": "book"})
        _send_facilities(phone, "Choose a facility to book.")
        return
    if choice == "menu:check":
        save_state(phone, {"step": "facility", "purpose": "check"})
        _send_facilities(phone, "Choose a facility to check.")
        return
    if choice == "menu:watch":
        save_state(phone, {"step": "facility", "purpose": "watch"})
        _send_facilities(phone, "Which facility should the morning check look at?")
        return

    if choice.startswith("facility:"):
        facility = choice.split(":", 1)[1]
        purpose = state.get("purpose") or "check"
        state.update({"facility": facility, "purpose": purpose})
        save_state(phone, state)
        if purpose == "watch":
            _send_offsets(phone)
        else:
            _send_dates(phone)
        return

    if choice.startswith("date:"):
        _scan_chosen_date(phone, state, choice.split(":", 1)[1])
        return

    if choice.startswith("book|"):
        _ask_confirm(phone, choice)
        return

    if choice.startswith("offset:"):
        state["date_offset_days"] = int(choice.split(":", 1)[1])
        state["step"] = "prefer"
        save_state(phone, state)
        _send_preferences(phone)
        return

    if choice.startswith("prefer:"):
        raw = choice.split(":", 1)[1]
        state["time_slot"] = "" if raw == "any" else raw
        state["step"] = "clock"
        save_state(phone, state)
        send_buttons(
            phone,
            "What time every morning, Hong Kong time?",
            (
                {"id": "clock:07:00", "title": "07:00"},
                {"id": "clock:08:00", "title": "08:00"},
                {"id": "clock:09:00", "title": "09:00"},
            ),
        )
        return

    if choice.startswith("clock:"):
        _save_morning_watch(phone, state, choice.split(":", 1)[1])
        return

    if choice == "confirm:no":
        clear_state(phone)
        send_text(phone, "Cancelled. Nothing was submitted.")
        send_main_menu(phone)
        return

    if choice == "confirm:yes":
        _submit(phone, state)
        return

    send_main_menu(phone)


def _scan_chosen_date(phone: str, state: dict, iso_day: str) -> None:
    facility = str(state.get("facility") or "")
    if not facility:
        send_main_menu(phone)
        return
    try:
        day = date.fromisoformat(iso_day)
    except ValueError:
        send_text(phone, "That date was not recognised. Send MENU to start again.")
        return
    send_text(phone, f"Checking {facility} on {day.strftime('%d %b')}…")
    result = find_open_slots(facility, day)
    offer = state.get("purpose") != "watch"
    deliver_scan(phone, result, offer_booking=offer)
    clear_state(phone)


def _ask_confirm(phone: str, choice: str) -> None:
    parts = choice.split("|")
    if len(parts) != 4:
        send_main_menu(phone)
        return
    _, facility, iso_day, slot = parts
    save_state(phone, {"step": "confirm", "facility": facility, "date": iso_day, "slot": slot})
    send_buttons(
        phone,
        f"Submit {facility} on {iso_day} at {slot}? This sends the booking on the portal.",
        (
            {"id": "confirm:yes", "title": "Confirm booking"},
            {"id": "confirm:no", "title": "Cancel"},
        ),
    )


def _submit(phone: str, state: dict) -> None:
    facility = str(state.get("facility") or "")
    iso_day = str(state.get("date") or "")
    slot = str(state.get("slot") or "")
    clear_state(phone)
    if not facility or not iso_day or not slot:
        send_text(phone, "That confirmation expired. Send MENU to start again.")
        return
    send_text(phone, "Submitting on the portal. If the saved login has expired, log in from the Streamlit window.")
    result = run_booking(facility, iso_day, slot, confirm=True, unattended=True)
    send_text(phone, result.get("message") or "The booking run finished.")
    send_image(phone, result.get("screenshot"), "Booking result")


def _save_morning_watch(phone: str, state: dict, clock: str) -> None:
    facility = str(state.get("facility") or "")
    offset = int(state.get("date_offset_days") or 4)
    slot = str(state.get("time_slot") or "")
    watch = load_watch()
    watch.update(
        {
            "enabled": True,
            "facility": facility,
            "date_offset_days": offset,
            "time_slot": slot,
            "clock": clock,
            "phone": phone,
        }
    )
    save_watch(watch)
    clear_state(phone)
    from whatsapp_bot.jobs import reschedule

    reschedule()
    preference = slot or "any open hour"
    target = (today_hk() + timedelta(days=offset)).strftime("%d %b")
    send_text(
        phone,
        f"Morning watch saved. Every day at {clock} it checks {facility}, {offset} days ahead "
        f"(next check date {target}), looking for {preference}. It reports open hours and does not book them.",
    )


def _send_status(phone: str) -> None:
    watch = load_watch()
    if not watch.get("enabled", True):
        send_text(phone, "The morning watch is off.")
        return
    offset = int(watch.get("date_offset_days") or 4)
    target = (today_hk() + timedelta(days=offset)).strftime("%d %b")
    preference = watch.get("time_slot") or "any open hour"
    send_text(
        phone,
        f"Every day at {watch.get('clock', '08:00')} the bot checks {watch.get('facility')} "
        f"for {target} ({offset} days ahead). Preference: {preference}.",
    )


def _send_facilities(phone: str, prompt: str) -> None:
    config = load_config()
    labels = config["booking"].get("facility_labels") or {}
    rows = [
        {
            "id": f"facility:{name}",
            "title": name[:24],
            "description": str(labels.get(name) or "")[:72],
        }
        for name in config["facilities"]
    ]
    send_text(phone, prompt)
    _send_rows(phone, "Facilities", rows)


def _send_dates(phone: str) -> None:
    today = today_hk()
    rows = []
    for offset in range(0, 10):
        day = today + timedelta(days=offset)
        rows.append(
            {
                "id": f"date:{day.isoformat()}",
                "title": day.strftime("%d %b"),
                "description": "today" if offset == 0 else f"{offset} days ahead",
            }
        )
    send_text(phone, "Choose the date. Days with an empty column have no hours yet.")
    _send_rows(phone, "Dates", rows)


def _send_offsets(phone: str) -> None:
    today = today_hk()
    rows = []
    for offset in range(3, 8):
        day = today + timedelta(days=offset)
        rows.append(
            {
                "id": f"offset:{offset}",
                "title": day.strftime("%d %b"),
                "description": f"{offset} days ahead",
            }
        )
    send_text(
        phone,
        "Which day should the morning check use? Court hours have been opening about 4 days ahead.",
    )
    send_list(phone, "Pick the day counted from each morning.", "Day", rows, "Watch date")


def _send_preferences(phone: str) -> None:
    config = load_config()
    send_buttons(
        phone,
        "Report every open hour, or only tell you about one hour?",
        ({"id": "prefer:any", "title": "Any open hour"},),
    )
    rows = [
        {"id": f"prefer:{slot}", "title": slot, "description": "Only highlight this hour"}
        for slot in config["time_slots"]
    ]
    _send_rows(phone, "One hour", rows)


def _send_rows(phone: str, section: str, rows: list[dict]) -> None:
    for index in range(0, len(rows), 10):
        chunk = rows[index : index + 10]
        send_list(phone, "Tap one.", "Choose", chunk, section[:20])


def _portal_day(value: str) -> date:
    text = value.strip()
    if "/" in text:
        year, month, day = (int(part) for part in text.split("/")[:3])
        return date(year, month, day)
    return date.fromisoformat(text[:10])


def preferred_hour_note(result: dict, time_slot: str) -> str:
    if not time_slot or not result.get("success"):
        return ""
    wanted = _hour_slots(time_slot)
    open_slots = set(result.get("open_slots") or [])
    if wanted and all(hour in open_slots for hour in wanted):
        return f"{time_slot} is open."
    return f"{time_slot} is not open."
