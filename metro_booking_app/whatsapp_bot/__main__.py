"""Run the local WhatsApp webhook and the morning slot check."""

import uvicorn

from bot.common import load_environment


def main() -> None:
    load_environment()
    uvicorn.run("whatsapp_bot.server:app", host="127.0.0.1", port=8787, reload=False)


if __name__ == "__main__":
    main()
