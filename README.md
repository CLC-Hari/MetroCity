# Metro City

Books one facility on the Metro City resident portal from your own computer.

You log in once. After that, leave the app running. New court hours are released at midnight, so every day at 00:00 Hong Kong time it uses the saved login in the background, finds an open hour, and books it. The club website opens only for that first login.

The computer has to stay on. The app does not read the CAPTCHA. When the saved login expires, click **Log in once** again. The username and password are filled in from `.env`.

## Download and click

1. Download the zip from [github.com/CLC-Hari/MetroCity](https://github.com/CLC-Hari/MetroCity) and unzip it. Push this project first, or the zip will not contain **Start Metro Booking**.
2. Install Python 3.10 or newer from [python.org/downloads](https://www.python.org/downloads/) and tick **Add python.exe to PATH**.
3. Double-click **Start Metro Booking** in the unzipped folder. The first time installs the app, which takes a few minutes, then opens it and adds **Metro Booking** to the desktop.
4. On the page, click **Log in once**. In the club window, type the username, password, and CAPTCHA, then click **登入**. The app saves the username and password into `metro_booking_app\.env`. Tick **Book this facility at midnight** and click **Save midnight booking**.

You can close the browser tab. The job keeps running. Double-click **Metro Booking** on the desktop again to see the log. Click **Stop the bot** on the page when you want midnight to stop. Leave the computer on through midnight if you still want it to book.

## The whole process

Do this from the `metro_booking_app` folder. More detail is in [metro_booking_app/README.md](metro_booking_app/README.md).

### 1. Install

```powershell
cd C:\Users\ChuHarCC\Desktop\MetroCity\metro_booking_app
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
playwright install chromium
copy .env.example .env
```

Click **Log in once** and sign in through the club window. The app writes `METRO_USERNAME` and `METRO_PASSWORD` into `.env`. Do not commit that file.

### 2. Open the app

```powershell
streamlit run app.py
```

This opens the app in your browser. It does not open the club website. The page is the midnight booking. A one-off booking is tucked under **Book once (optional)** and does not change the midnight job.

### 3. Turn on midnight booking

On the main page:

1. Tick **Book this facility at midnight**.
2. Choose the facility, the hour, and how many days ahead.
3. Leave **Run at** as `00:00`. That is when the new hours are released.
4. Click **Save midnight booking**.

If that box is unticked, midnight does nothing. A check will say `Daily booking is OFF`.

At 00:00 it books one hour for the facility and date you saved. It tries your chosen hour first. If that hour is taken, and the fallback box is ticked, it books the earliest open hour. If nothing is open, it books nothing.

To check without booking, from the `metro_booking_app` folder:

```powershell
.\.venv\Scripts\Activate.ps1
python -m bot --check
```

A working check says the next run is the coming midnight, the saved login is still logged in, and `No booking was submitted.` If it says `Daily booking is OFF`, tick **Book this facility at midnight** and save again.

## Do not share

`.env` and `storage_state.json` are the account password and the saved login. They stay on this computer and are not part of the git repo.
