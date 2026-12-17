# Metro City

Books one facility on the Metro City resident portal from your own computer.

You log in once. After that, leave the app running. New court hours are released at midnight, so every day at 00:00 Hong Kong time it uses the saved login in the background, finds an open hour, and books it. The app page can open. The club website does not open as a window.

The computer has to stay on. The app does not read the CAPTCHA. When the saved login expires, you log in once more.

## Run it

The app is in `metro_booking_app`. Install steps, the daily settings, and what to do when a login expires are in [metro_booking_app/README.md](metro_booking_app/README.md).

Short version, from that folder:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
playwright install chromium
copy .env.example .env
```

Put your portal username and password in `.env`. Then leave this running:

```powershell
python -m bot
```

Results print in that same window. It does not open a browser. Press Ctrl+C to stop it.

## Change what it books

On the Streamlit page, open **Daily booking (optional)**. Choose the facility and the hour, then click **Save daily booking**.

The run time is already midnight, which is when the new hours open. The job stays on the page and books as soon as the hour is free.

## Do not share

`.env` and `storage_state.json` are the account password and the saved login. They stay on this computer and are not part of the git repo.
