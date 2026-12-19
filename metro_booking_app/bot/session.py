"""Login and Playwright storage-state handling for the resident portal.

The login page (verified against the live form) is:

- ``#txtUserName``  placeholder 請輸入登入帳戶
- ``#txtPwd``       placeholder 請輸入密碼
- ``#txtCheckCode`` placeholder 驗證碼  (image ``#checkimg``, refresh link 看不清楚？)
- ``#btnLogin``     submit 登入

The bot fills the account and password, focuses the CAPTCHA box, and waits.
It never reads the CAPTCHA image and it never clicks 登入.
"""

from __future__ import annotations

import json
from datetime import datetime

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page
from playwright.sync_api import TimeoutError as PlaywrightTimeout
from playwright.sync_api import sync_playwright

from bot.common import HK, get_logger, load_config, save_screenshot

USERNAME_SELECTOR = "#txtUserName"
PASSWORD_SELECTOR = "#txtPwd"
CAPTCHA_SELECTOR = "#txtCheckCode"
CAPTCHA_IMAGE_SELECTOR = "#checkimg"
LOGIN_BUTTON_SELECTOR = "#btnLogin"

LOGIN_BANNER = (
    "請輸入帳戶、密碼和驗證碼，然後按「登入」。完成後帳戶和密碼會儲存，下次不用再輸入。"
    "  /  Enter the account, password, and CAPTCHA, then click Login. "
    "They are saved for next time."
)


class LoginTimeout(TimeoutError):
    """The visible browser waited, and login was not completed in time."""


class LoginRequired(RuntimeError):
    """The saved cookies are no longer accepted, so a person must log in."""


def is_storage_state_valid(page: Page, cfg: dict | None = None) -> bool:
    """Open the last known resident page and report whether the login form is gone.

    A storage_state file can exist after the server session has already died.
    This check loads the site. It does not submit the login form.
    """
    config = cfg or load_config()
    _open_probe(page, config)
    logged_in = not is_login_page(page)
    get_logger(config["_paths"]["log_dir"]).info(
        "Session check at %s: %s",
        page.url,
        "logged in" if logged_in else "login form is showing",
    )
    return logged_in


def ensure_logged_in(page: Page, cfg: dict | None = None, *, allow_interactive: bool = True) -> None:
    """Leave ``page`` authenticated, saving ``storage_state.json`` when login succeeds.

    When the login form is showing and ``allow_interactive`` is false, raise
    ``LoginRequired`` instead of waiting. Headless runs use that path so a CAPTCHA
    is never requested from a window nobody can see.
    """
    config = cfg or load_config()
    logger = get_logger(config["_paths"]["log_dir"])
    _open_probe(page, config)

    if not is_login_page(page):
        logger.info("Existing session is still logged in.")
        _persist_session(page, config)
        return

    if not allow_interactive:
        raise LoginRequired("Saved session is not logged in.")

    _prepare_login_form(page, config)
    _wait_until_logged_in(page, int(config["settings"]["login_timeout_seconds"]))
    _persist_session(page, config)
    logger.info("Login completed and the session was saved.")


def confirm_saved_session(page: Page, cfg: dict | None = None) -> None:
    """Trust the page already loaded. Raise if the login form is showing."""
    config = cfg or load_config()
    if is_login_page(page):
        raise LoginRequired("Saved session is not logged in.")
    get_logger(config["_paths"]["log_dir"]).info("Existing session is still logged in.")
    _persist_session(page, config)


def test_current_session() -> dict:
    """Headless check used by the Streamlit "Test Current Session" button.

    Returns ``{"valid": bool, "message": str, "screenshot": str | None}``.
    """
    config = load_config()
    logger = get_logger(config["_paths"]["log_dir"])
    storage = config["_paths"]["storage_state"]

    if not storage.is_file():
        return _session_result(
            False,
            "No saved session yet. Start Booking opens a browser so you can log in once.",
        )

    try:
        payload = json.loads(storage.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return _session_result(
            False,
            "storage_state.json could not be read. Delete it and log in again.",
        )

    if not isinstance(payload, dict) or not payload.get("cookies"):
        return _session_result(
            False,
            "The saved session has no cookies. Start Booking will ask you to log in.",
        )

    browser = None
    page = None
    screenshot = None
    try:
        with sync_playwright() as playwright:
            browser, _context, page = open_browser(
                playwright, config, headless=True, use_storage=True
            )
            valid = is_storage_state_valid(page, config)
            if valid:
                _persist_session(page, config)
            screenshot = save_screenshot(page, config["_paths"]["screenshot_dir"])
            browser.close()
            browser = None
    except PlaywrightError as exc:
        logger.warning("Session test could not use the browser: %s", exc)
        return _session_result(False, _browser_launch_message(exc), screenshot)
    except Exception as exc:
        logger.exception("Session test failed.")
        return _session_result(False, f"Session test failed: {exc}", screenshot)

    if valid:
        message = "Saved session is still logged in. Booking can skip the CAPTCHA."
    else:
        message = (
            "Saved session has expired, or the login form is showing. "
            "Start Booking will open a visible browser so you can log in again."
        )
    return _session_result(valid, message, screenshot)


def open_browser(playwright, cfg: dict, *, headless: bool, use_storage: bool):
    """Launch Chromium. Visible windows are required whenever a person must log in."""
    settings = cfg["settings"]
    launch_kwargs: dict = {
        "headless": headless,
        "slow_mo": int(settings.get("slow_mo_ms") or 0),
    }
    channel = str(settings.get("browser_channel") or "").strip()
    if channel:
        launch_kwargs["channel"] = channel

    browser = playwright.chromium.launch(**launch_kwargs)
    context_kwargs: dict = {
        "locale": "zh-HK",
        "timezone_id": "Asia/Hong_Kong",
        "viewport": {"width": 1600, "height": 1000},
    }
    storage = cfg["_paths"]["storage_state"]
    if use_storage and storage.is_file():
        context_kwargs["storage_state"] = str(storage)

    context = browser.new_context(**context_kwargs)
    timeout = int(settings["navigation_timeout_ms"])
    context.set_default_navigation_timeout(timeout)
    context.set_default_timeout(timeout)
    page = context.new_page()
    page.on("dialog", _accept_dialog)
    return browser, context, page


def is_login_page(page: Page) -> bool:
    """True when the account field from Login.aspx is on screen.

    A member page, including Booking-Details.aspx, shows 登出 instead.
    """
    try:
        logout = page.locator("a[href='Logout.aspx'], a[href$='/Logout.aspx']")
        if logout.count() > 0 and logout.first.is_visible():
            return False
    except PlaywrightError:
        pass
    locator = page.locator(USERNAME_SELECTOR)
    try:
        return locator.count() > 0 and locator.first.is_visible()
    except PlaywrightError:
        return False


def _open_probe(page: Page, cfg: dict) -> None:
    """Visit the last post-login URL, falling back to the login page."""
    logger = get_logger(cfg["_paths"]["log_dir"])
    target = _probe_url(cfg)
    logger.info("Opening %s", target)
    page.goto(target, wait_until="domcontentloaded")
    page.wait_for_timeout(int(cfg["settings"]["action_delay_ms"]))


def _probe_url(cfg: dict) -> str:
    meta = _read_meta(cfg)
    saved = str(meta.get("post_login_url") or "").strip()
    if saved and "Login.aspx" not in saved:
        return saved
    return cfg["login_url"]


def _prepare_login_form(page: Page, cfg: dict) -> None:
    """Fill account and password, then focus the CAPTCHA field for the user."""
    logger = get_logger(cfg["_paths"]["log_dir"])
    if "Login.aspx" not in page.url:
        page.goto(cfg["login_url"], wait_until="domcontentloaded")
        page.wait_for_timeout(int(cfg["settings"]["action_delay_ms"]))

    try:
        page.bring_to_front()
    except PlaywrightError:
        pass

    username = _env("METRO_USERNAME")
    password = _env("METRO_PASSWORD")
    delay = int(cfg["settings"]["action_delay_ms"])
    try:
        if username:
            page.locator(USERNAME_SELECTOR).fill(username)
            page.wait_for_timeout(min(delay, 400))
        if password:
            page.locator(PASSWORD_SELECTOR).fill(password)
            page.wait_for_timeout(min(delay, 400))
        # Focus only. The image at #checkimg is left for the person to read.
        page.locator(CAPTCHA_SELECTOR).click()
        logger.info("Account fields are filled. Waiting for the CAPTCHA and the 登入 click.")
    except PlaywrightError:
        logger.warning("Could not fill the login form. Complete it in the browser window.")

    _show_login_banner(page)
    if not username or not password:
        logger.warning("METRO_USERNAME or METRO_PASSWORD is empty. Type them in the browser.")


def _wait_until_logged_in(page: Page, timeout_seconds: int) -> None:
    logger = get_logger()
    deadline = _monotonic() + timeout_seconds
    next_log = _monotonic()
    remembered = ("", "")
    while _monotonic() < deadline:
        remembered = _remembered_login(page, remembered)
        if not is_login_page(page):
            # A postback can hide the form for a moment and then show it again
            # when the CAPTCHA or password is rejected.
            page.wait_for_timeout(900)
            if not is_login_page(page):
                try:
                    page.wait_for_load_state("domcontentloaded", timeout=8000)
                except PlaywrightTimeout:
                    pass
                if not is_login_page(page):
                    _save_login_to_env(*remembered)
                    return
        if _monotonic() >= next_log:
            logger.info("Still waiting. Enter the account, password, and CAPTCHA, then click 登入.")
            next_log = _monotonic() + 15
        page.wait_for_timeout(500)

    raise LoginTimeout(
        f"Login was not completed within {timeout_seconds} seconds. "
        "Enter the CAPTCHA and click 登入, or raise settings.login_timeout_seconds."
    )


def _remembered_login(page: Page, current: tuple[str, str]) -> tuple[str, str]:
    """Keep the latest account and password typed into the club form."""
    try:
        username = page.locator(USERNAME_SELECTOR).input_value(timeout=400).strip()
        password = page.locator(PASSWORD_SELECTOR).input_value(timeout=400)
    except PlaywrightError:
        return current
    if username and password:
        return username, password
    return current


def _save_login_to_env(username: str, password: str, path=None) -> None:
    """Write the portal login to .env so the next visit fills it in."""
    import os

    from bot.common import ROOT

    username = username.strip()
    if not username or not password:
        get_logger().warning("Login succeeded, but the account fields were empty and were not saved.")
        return
    path = ROOT / ".env" if path is None else path
    if not path.is_file():
        example = ROOT / ".env.example"
        text = example.read_text(encoding="utf-8") if example.is_file() else ""
        path.write_text(text, encoding="utf-8")
    lines = path.read_text(encoding="utf-8").splitlines()
    updates = {"METRO_USERNAME": username, "METRO_PASSWORD": password}
    seen: set[str] = set()
    new_lines: list[str] = []
    for line in lines:
        key = line.split("=", 1)[0].strip()
        if key in updates:
            new_lines.append(f"{key}={_dotenv_value(updates[key])}")
            seen.add(key)
        else:
            new_lines.append(line)
    for key, value in updates.items():
        if key not in seen:
            new_lines.append(f"{key}={_dotenv_value(value)}")
    path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
    os.environ["METRO_USERNAME"] = username
    os.environ["METRO_PASSWORD"] = password
    get_logger().info("Saved the portal username and password to .env.")


def _dotenv_value(value: str) -> str:
    if any(char in value for char in " \t#'\""):
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    return value


def _persist_session(page: Page, cfg: dict) -> None:
    paths = cfg["_paths"]
    paths["storage_state"].parent.mkdir(parents=True, exist_ok=True)
    page.context.storage_state(path=str(paths["storage_state"]))

    current = page.url
    meta = _read_meta(cfg)
    if current and "Login.aspx" not in current:
        meta["post_login_url"] = current
    meta["saved_at"] = datetime.now(HK).isoformat(timespec="seconds")
    paths["session_meta"].write_text(json.dumps(meta, indent=2), encoding="utf-8")
    get_logger().info("Saved session to %s", paths["storage_state"].name)


def _read_meta(cfg: dict) -> dict:
    path = cfg["_paths"]["session_meta"]
    if not path.is_file():
        return {}
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return loaded if isinstance(loaded, dict) else {}


def _show_login_banner(page: Page) -> None:
    try:
        page.evaluate(
            """(message) => {
                const existing = document.getElementById("metro-booking-banner");
                if (existing) existing.remove();
                const bar = document.createElement("div");
                bar.id = "metro-booking-banner";
                bar.textContent = message;
                bar.style.cssText = [
                    "position:fixed", "top:0", "left:0", "right:0",
                    "z-index:2147483647", "background:#143d2c", "color:#fff",
                    "padding:12px 16px", "font:15px/1.45 Segoe UI, sans-serif",
                    "text-align:center", "pointer-events:none"
                ].join(";");
                document.body.style.paddingTop = "52px";
                document.body.appendChild(bar);
            }""",
            LOGIN_BANNER,
        )
    except PlaywrightError:
        pass


_dialog_messages: list[str] = []


def consume_dialog_messages() -> list[str]:
    """Return alerts accepted since the last call, then clear the list."""
    found = list(_dialog_messages)
    _dialog_messages.clear()
    return found


def _accept_dialog(dialog) -> None:
    """Portal validation uses alert() for an empty CAPTCHA or a booking rule."""
    _dialog_messages.append(dialog.message)
    get_logger().info("Browser dialog: %s", dialog.message)
    dialog.accept()


def _env(name: str) -> str:
    import os

    return os.getenv(name, "").strip()


def _monotonic() -> float:
    import time

    return time.monotonic()


def _session_result(valid: bool, message: str, screenshot: str | None = None) -> dict:
    return {"valid": valid, "message": message, "screenshot": screenshot}


def _browser_launch_message(exc: Exception) -> str:
    text = str(exc)
    if "Executable doesn't exist" in text or "BrowserType.launch" in text:
        return (
            "Chromium is not installed for Playwright. "
            "Run `playwright install chromium`, or set settings.browser_channel "
            "to chrome or msedge in config.yaml."
        )
    return f"Could not open the browser: {exc}"
