# Metro City Facility Booking

This folder is the booking app. The short launch guide is in the project [README](../README.md).

The app books one facility on the Metro City resident portal. You log in once. After that, leave the Streamlit page running. About 90 seconds before 00:00 Hong Kong time it opens the facility page. At 00:00 it refreshes that page and books one open hour.

The computer must stay on. The app does not read the CAPTCHA. When the saved login expires, click **Log in once** again.

## Launch

Windows: double-click **Start Metro Booking** in the project folder. After the first run, use **Metro Booking** on the desktop.

macOS: double-click **Start Metro Booking.command**. If macOS blocks it, right-click the file and choose **Open**. You can also start it from Terminal:

```bash
cd metro_booking_app
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium
cp .env.example .env
streamlit run app.py
```

Opening the page starts the midnight job. You do not need a second `python -m bot` window.

## On the page

1. Click **Log in once** and sign in through the club window.
2. Tick **Book this facility at midnight**.
3. Choose the facility, hour, and days ahead.
4. Leave **Run at** as `00:00`.
5. Click **Save midnight booking**.

**Book once (optional)** is a one-off booking. It does not change the midnight job.

## After midnight

- `logs/metro_booking.log` — what it tried, and how many seconds after 00:00 it submitted
- `screenshots/` — a picture of the page at the end of the run

If the log says the hour was booked, check the resident portal before booking the same day again.

## Facilities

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

## Rules

Use this only for an account you may use, for a booking you may make. Do not reserve courts for other people, hold slots you will not use, or run several copies at once.

`.env` and `storage_state.json` stay on this computer. Do not share them.
