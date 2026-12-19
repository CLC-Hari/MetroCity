# Metro City Booking

This app books one facility on the Metro City resident portal. You log in once. After that, leave the app running. New hours open at **00:00 Hong Kong time**. Shortly before midnight the app opens the facility page, then books as soon as the hour is free.

The computer must stay on through midnight. The app does not read the CAPTCHA.

## What you need

- Windows or macOS
- Python 3.10 or newer from [python.org/downloads](https://www.python.org/downloads/)
- A Metro City resident account you are allowed to use

On Windows, tick **Add python.exe to PATH** when you install Python.

## First time on Windows

1. Unzip the project folder.
2. Double-click **Start Metro Booking**.
3. Wait while the first run installs the app. This can take a few minutes.
4. The booking page opens in your browser. A **Metro Booking** shortcut is added to the desktop.

## First time on macOS

1. Unzip the project folder.
2. Install Python 3.10 or newer if it is not already installed. In Terminal, `python3 --version` should show 3.10 or higher.
3. Double-click **Start Metro Booking.command**.
4. If macOS blocks the file, right-click it, choose **Open**, then **Open** again.
5. Wait while the first run installs the app. This can take a few minutes.
6. The booking page opens in your browser. You can close the Terminal window after that.

If you prefer Terminal:

```bash
cd metro_booking_app
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium
cp .env.example .env
streamlit run app.py
```

Open [http://127.0.0.1:8501](http://127.0.0.1:8501) if the page does not open itself. Leave that Terminal window open.

## Log in and turn on midnight booking

On the booking page:

1. Click **Log in once**.
2. In the club window, type the username, password, and CAPTCHA, then click **登入**.
3. Tick **Book this facility at midnight**.
4. Choose the facility, the hour, and how many days ahead.
5. Leave **Run at** as `00:00`.
6. Click **Save midnight booking**.

You can close the browser tab. The job keeps running.

## Every day after that

**Windows:** double-click **Metro Booking** on the desktop.

**macOS:** double-click **Start Metro Booking.command** again. If you started the app from Terminal, leave that window open, or run:

```bash
cd metro_booking_app
source .venv/bin/activate
streamlit run app.py
```

Leave the computer on. On a Mac, stop it from sleeping before midnight. Shortly before 00:00 the app opens the saved facility page. At 00:00 it books one hour. The **Activity** log shows the result.

To stop midnight booking, click **Stop the bot**. Open the app again when you want it to run.

## If the saved login expires

Open the app, click **Log in once**, and sign in again. Midnight booking uses that saved login. It will not open a CAPTCHA window by itself.

## Do not share

`.env` and `storage_state.json` hold the account password and the saved login. Keep them on this computer.

## If something fails

| What you see | What to do |
| --- | --- |
| Python is not recognized, or `python3` is not found | Install Python 3.10 or newer, then start again. On Windows, tick **Add python.exe to PATH** |
| macOS cannot open **Start Metro Booking.command** | Right-click the file, choose **Open**, then **Open** again |
| Setup stopped | Read the message in the window, then start the app again |
| Login timed out | Type the CAPTCHA and click **登入** before the club window closes |
| Saved login has expired | Open the app and click **Log in once** |
| Midnight did not book | Check that **Book this facility at midnight** is ticked and saved, and that the computer stayed on and awake |
