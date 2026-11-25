@echo off
setlocal EnableExtensions
title Trading Bot installer
echo ============================================================
echo   Trading Bot - one-time Windows installer
echo   Installs: Python 3.12 + tkinter + futu-api + pandas + tzdata
echo ============================================================
echo.

set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY where python >nul 2>nul && set "PY=python"

if not defined PY (
  echo [1/4] Python not found - installing...
  winget install -e --id Python.Python.3.12 --silent --accept-package-agreements --accept-source-agreements
  if errorlevel 1 (
    echo winget unavailable - downloading python.org installer...
    curl -L -o "%TEMP%\python-setup.exe" https://www.python.org/ftp/python/3.12.8/python-3.12.8-amd64.exe
    "%TEMP%\python-setup.exe" /quiet InstallAllUsers=0 PrependPath=1 Include_test=0 Include_launcher=1
    del "%TEMP%\python-setup.exe"
  )
  set "PATH=%PATH%;%LocalAppData%\Programs\Python\Python312;%LocalAppData%\Programs\Python\Python312\Scripts;C:\Program Files\Python312;C:\Program Files\Python312\Scripts;%LocalAppData%\Programs\Python\Launcher"
  where py >nul 2>nul && set "PY=py -3"
  if not defined PY where python >nul 2>nul && set "PY=python"
)
if not defined PY (
  echo.
  echo ERROR: Python installed but not visible yet.
  echo Close this window, wait 30 seconds, then run install.bat again.
  pause
  exit /b 1
)
echo [1/4] Python OK:
%PY% --version

echo [2/4] checking tkinter...
%PY% -c "import tkinter" 2>nul
if errorlevel 1 (
  echo ERROR: tkinter missing. Re-run the Python installer and keep tcl/tk ticked.
  pause
  exit /b 1
)
echo       tkinter OK

echo [3/4] installing packages: futu-api pandas tzdata
%PY% -m pip install --upgrade pip -q
%PY% -m pip install -q futu-api pandas tzdata
if errorlevel 1 (
  echo ERROR: pip install failed - check internet connection and re-run.
  pause
  exit /b 1
)

echo [4/4] smoke test - imports + ET clock...
%PY% -c "import futu, pandas, tkinter, zoneinfo; zoneinfo.ZoneInfo('America/New_York'); print('      all imports OK - ET clock OK')"
if errorlevel 1 (
  echo ERROR: smoke test failed - paste the message above for support.
  pause
  exit /b 1
)

echo.
echo ============================================================
echo   INSTALL COMPLETE
echo   Next: 1. install and start Futu OpenD - see USER_GUIDE 1.2
echo         2. double-click start_gui.bat
echo ============================================================
pause