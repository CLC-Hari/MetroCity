@echo off
setlocal
cd /d "%~dp0metro_booking_app"

where python >nul 2>&1
if errorlevel 1 (
  echo Install Python 3.10 or newer from https://www.python.org/downloads/
  echo Tick "Add python.exe to PATH" during setup, then double-click this file again.
  pause
  exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
  echo First run is installing the app. This can take a few minutes.
  python -m venv .venv
  if errorlevel 1 goto fail
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt
  if errorlevel 1 goto fail
  ".venv\Scripts\python.exe" -m playwright install chromium
  if errorlevel 1 goto fail
)

if not exist ".env" copy /Y ".env.example" ".env" >nul

set "APPDIR=%CD%"
powershell -NoProfile -Command "$d=$env:APPDIR; $desk=[Environment]::GetFolderPath('Desktop'); $s=(New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $desk 'Metro Booking.lnk')); $s.TargetPath=(Join-Path $d '.venv\Scripts\pythonw.exe'); $s.Arguments='open_app.py'; $s.WorkingDirectory=$d; $s.Description='Metro City midnight booking'; $s.Save()"

echo Opening Metro Booking.
".venv\Scripts\pythonw.exe" open_app.py
exit /b 0

:fail
echo Setup stopped. Read the message above, then double-click this file again.
pause
exit /b 1
