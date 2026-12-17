# Metro City

Books one facility on the Metro City resident portal from your own computer.

You log in once and type the CAPTCHA yourself. After that, leave the app running. Each day, at the time you set, it opens the club site in the background, finds an open hour, and books it. You do not open the website for that daily run.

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

Put your portal username and password in `.env`. Then:

```powershell
streamlit run app.py
```

Type the CAPTCHA and click 登入. Close that page when the login has succeeded. Start the daily job and leave the window open:

```powershell
python -m bot
```

## Change what it books

On the Streamlit page, open **Daily booking (optional)**. Choose the facility and the hour, then click **Save daily booking**.

Set the clock to the minute the new day opens. The job is already on the page and books as soon as that hour is free. A later run is behind people who booked at the opening minute.

## Do not share

`.env` and `storage_state.json` are the account password and the saved login. They stay on this computer and are not part of the git repo.
