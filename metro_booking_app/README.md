# Metro City Facility Booking

This app books a facility on the Metro City resident portal
(`https://mc.hk-cic.com/MetroCity/zh-hk/Login.aspx`) from your own computer.

You log in once. After that, a background job runs every morning, looks for an
open hour, and submits the booking. You do not open the club website for that
daily run.

The computer must stay on, and this program must stay running. The club still
shows an image CAPTCHA the first time, and again whenever the saved login dies.
The app does not read that image. You type it once in a browser window.

## How it works

1. You save your portal username and password in a local `.env` file.
2. You start the Streamlit page and log in once. The app fills the account and
   password. You type the CAPTCHA and click **登入**.
3. The app stores that login in `storage_state.json` on this PC. Treat that
   file like a password. Do not send it to anyone.
4. You leave `python -m bot` running.
5. Every 20 minutes the app quietly opens the portal and refreshes that saved
   login, so the morning job can stay signed in.
6. Every day at the clock you set (08:00 Hong Kong time unless you change it)
   it looks up **Badminton Court** (羽毛球場 1號場地) **4 days ahead**. Court
   hours on this portal have been opening about four days out. Earlier days can
   appear on the calendar with no hours. Set that clock to the minute the new
   day actually opens. A run hours later is already behind everyone who booked
   at the opening minute. The computer has to be on, and `python -m bot` has to
   be open, before that minute.
7. It tries **07:00–08:00** first. If that hour is already taken, it books the
   earliest open hour that day. If nothing is open, it books nothing.
8. It clicks **預訂**, then **確認預訂**, and saves a screenshot under
   `screenshots/`. The same result is written to `logs/metro_booking.log`.

One booking is one hour. The portal allows at most two hours in a day for that
court. This job submits only one.

Change what it books in `config.yaml` under `schedule`:

| Setting | Meaning | Default |
| --- | --- | --- |
| `morning_time` | When the daily check runs, Hong Kong time | `08:00` |
| `facility` | Which place to book. Names are listed at the top of `config.yaml` | `Badminton Court` |
| `date_offset_days` | How many days ahead to look | `4` |
| `time_slot` | Hour to try first. Leave empty to take the earliest open hour | `07:00-08:00` |
| `book_other_hour` | Book another open hour when the preferred one is taken | `true` |
| `auto_book` | Submit the booking. `false` only looks and writes the result | `true` |
| `enabled` | Turn the daily job off without deleting the settings | `true` |
| `keep_session_minutes` | How often to refresh the saved login | `20` |

A new facility, hour, or day offset is picked up the next morning. You do not
have to restart for those. Restart `python -m bot` only when you change
`morning_time`, because that clock is set when the program starts.

### Change the facility

Open the Streamlit page and expand **Daily booking (optional)**. Pick the
facility, the hour, and how many days ahead, then click **Save daily booking**.
The booking form above that section is a one-off run and does not change the
morning job.

The saved choice is used the next morning. Restart `python -m bot` only when
you change the time of day.

`schedule` in `config.yaml` is the default until someone saves this section.
Saving writes `watch.json`, which overrides that default. WhatsApp **Set
morning watch** writes the same file.

## What you need

- Windows, macOS, or Linux
- Python 3.10 or newer
- The `metro_booking_app` folder
- A Metro City resident account you are allowed to use
- This PC left on, with the daily job window left open

There is nothing to buy. The booking itself does not use WhatsApp or Telegram.
Those are optional ways to receive the result.

## Download and install

Copy the `metro_booking_app` folder onto the computer that will stay on. If you
already have it, open that folder in a terminal.

Windows (PowerShell):

```powershell
cd metro_booking_app
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
playwright install chromium
copy .env.example .env
```

macOS or Linux:

```bash
cd metro_booking_app
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium
cp .env.example .env
```

Open `.env` and set the portal login:

```text
METRO_USERNAME=your_username
METRO_PASSWORD=your_password
```

Leave the Telegram and WhatsApp lines empty. The password stays in `.env`.
Do not put it in `config.yaml`.

## First login

From the same folder, with the virtual environment still active:

```powershell
streamlit run app.py
```

Open `http://127.0.0.1:8501` if it does not open itself.

1. Pick a facility, a date, and an hour.
2. Leave **Submit the booking on the portal** off if you only want to confirm
   that the login works. Turn it on if you want this click to book.
3. Click **Start Booking**.
4. When Chromium shows the login page, type the CAPTCHA and click **登入**.
   Use **看不清楚？** if the image is hard to read. Leave the window open.
5. Wait until the Streamlit page shows the result and a screenshot.

**Test Current Session** checks whether the saved login still works, without
booking anything.

You can close Streamlit after this login. Use it again only when the daily job
says the saved login has expired.

## Run it every day

From the same folder, with the virtual environment active:

```powershell
python -m bot
```

Leave that window open. Closing it stops the morning booking. The first run
happens at the next `morning_time`. Starting the program at 11:00 does not
book immediately. It waits until 08:00 the next day.

Run this command once. Do not also run `python -m whatsapp_bot` on the same
PC. Both start the same morning job, and two of them can try to book twice.

While it is running you do not click the club website. Each morning it:

- signs in with the saved login
- opens the facility page once and stays there
- submits 預訂 and 確認預訂 as soon as the hour is free
- if that day has no hours yet, checks the same page again every 5 seconds for up to 90 seconds, then stops
- writes the outcome to the log and a screenshot

That is one booking. It is quicker than opening the site by hand, and it does
not keep clicking after the day is already listed. It cannot guarantee a slot
when someone else confirms in the same moment. Set the clock to the opening
minute, and leave the computer awake.

If the club rejects the saved login, the job records that and stops for the
day. It does not pop open a browser. Start Streamlit again, log in once, then
leave `python -m bot` running.

## Where to look after a morning run

- `logs/metro_booking.log` — what it tried and whether the portal accepted it
- `screenshots/` — a picture of the page at the end of the run
- `last_scan.json` — the latest open hours and the hour it tried to book

If the log says the hour was booked, check the resident portal before running
another booking for the same day.

## Optional: a message when it finishes

Telegram, if you want a phone message and the screenshot:

1. Create a bot with [@BotFather](https://t.me/BotFather) and paste the token
   into `TELEGRAM_BOT_TOKEN`.
2. Message that bot once, then put your chat id in `TELEGRAM_CHAT_ID`.
3. Leave `notifications.telegram: true` in `config.yaml`.

Empty token lines mean no message is sent. The booking still runs.

WhatsApp is a separate optional menu. It is not required, and a morning message
from Meta’s test number only arrives if you have written to the bot in the last
24 hours. The booking does not wait for that message. Setup for it is in
`.env.example` (`WHATSAPP_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`,
`WHATSAPP_VERIFY_TOKEN`, `WHATSAPP_ALLOWED_NUMBERS`). Use Meta’s free test
number from [developers.facebook.com/apps](https://developers.facebook.com/apps)
and do not add a payment method. Start that menu with `python -m whatsapp_bot`
only when you are not already running `python -m bot`.

## Manual booking

`streamlit run app.py` can still book a chosen facility, date, and hour while
you watch. **Start Booking** shows the browser when the saved login is missing.
Tick **Submit the booking on the portal** to send it. Leave the box unticked
to stop on the fee screen without submitting.

The daily job does not use that checkbox. `schedule.auto_book` controls the
morning run.

## Facilities

The names in `config.yaml` match the club’s 會所預訂 page. There is no gym,
barbecue area, study room, or function room on that page.

| Name in the app | On the portal |
| --- | --- |
| Badminton Court | 羽毛球場(1號場地) |
| Badminton Court 2 | 羽毛球場(2號場地) |
| Table Tennis Court | 乒乓球室 |
| pool table | 桌球室 |
| karaoke 1 | 卡拉OK室 (1號細房間) |
| karaoke 2 | 卡拉OK室 (2號大房間) |
| squash court | 壁球室 |
| piano room 1 | 練琴室(1) |
| piano room 2 | 練琴室(2) |
| tennis court 1 | 網球場 (1號場地) |
| tennis court 2 | 網球場 (2號場地) |
| basketball court | 籃球場(50分鐘) |
| dance room | 舞蹈室 |
| majang table 1 | 麻雀檯 (1) |
| majang table 2 | 麻雀檯 (2) |

Basketball slots may not be one hour. The morning job is set up for the
one-hour badminton grid.

## Rules

The portal belongs to the estate. Their booking rules still apply. Use this
only for an account you may use, for a booking you may make. Do not reserve
courts for other people, hold slots you will not use, or run several copies at
once.

If a result is unclear, read the screenshot and the portal before starting
another run, so the same hour is not submitted twice.

## If something fails

| What you see | What to do |
| --- | --- |
| `python` is not recognized | Install Python 3.10 or newer and tick “Add python to PATH”, then open a new terminal |
| Chromium is not installed | Run `playwright install chromium` inside the virtual environment |
| Login timed out | Type the CAPTCHA and click 登入 before the window closes |
| Saved login has expired | `streamlit run app.py`, log in once, then start `python -m bot` again |
| No hours on that date | Normal for a day the club has not opened yet. The default looks 4 days ahead |
| Preferred hour was taken | With `book_other_hour: true`, it books the earliest open hour and says so in the log |
| Nothing was booked | The log will say there was no open hour, or the portal rejected the click. Read the screenshot |
