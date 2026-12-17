"""Run the daily booking job. Leave this process open.

    python -m bot
"""

from __future__ import annotations

import time

from bot.common import get_logger, load_config, load_environment
from whatsapp_bot.jobs import start_scheduler


def main() -> None:
    load_environment()
    load_config()
    start_scheduler()
    get_logger().info(
        "Daily booking is running. Results print in this window. No browser is opened. Ctrl+C stops it."
    )
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        get_logger().info("Daily booking stopped.")


if __name__ == "__main__":
    main()
