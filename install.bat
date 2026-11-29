@echo off
setlocal EnableExtensions
title Trading Bot installer
echo ============================================================
echo   Trading Bot - one-time Windows installer
echo   Installs: Python 3.12 + tkinter + futu-api + pandas + tzdata
echo             + Futu OpenD (auto-download, manual fallback)
echo ============================================================
echo.

rem ==== [1/5] find a REAL Python (defeats the Microsoft Store stub:
rem         the stub also answers "where python", but its --version
rem         output never contains "Python 3") ====
set "PY="
where py >nul 2>nul
if not errorlevel 1 (
  py -3 --version 2>nul | find /I "Python 3" >nul && set "PY=py -3"
)
if not defined PY (
  where python >nul 2>nul
  if not errorlevel 1 (
    python --version 2>nul | find /I "Python 3" >nul && set "PY=python"
  )
)

if not defined PY (
  echo [1/5] Python not found - installing...
  winget install -e --id Python.Python.3.12 --silent --accept-package-agreements --accept-source-agreements --override "/quiet InstallAllUsers=0 PrependPath=1 Include_tcltk=1 Include_test=0 Include_launcher=1"
  if errorlevel 1 (
    echo winget unavailable - downloading python.org installer...
    curl -L -o "%TEMP%\python-setup.exe" https://www.python.org/ftp/python/3.12.8/python-3.12.8-amd64.exe
    "%TEMP%\python-setup.exe" /quiet InstallAllUsers=0 PrependPath=1 Include_tcltk=1 Include_test=0 Include_launcher=1
    del "%TEMP%\python-setup.exe"
  )
  set "PATH=%PATH%;%LocalAppData%\Programs\Python\Python312;%LocalAppData%\Programs\Python\Python312\Scripts;C:\Program Files\Python312;C:\Program Files\Python312\Scripts;%LocalAppData%\Programs\Python\Launcher"
  where py >nul 2>nul
  if not errorlevel 1 (
    py -3 --version 2>nul | find /I "Python 3" >nul && set "PY=py -3"
  )
  if not defined PY (
    where python >nul 2>nul
    if not errorlevel 1 (
      python --version 2>nul | find /I "Python 3" >nul && set "PY=python"
    )
  )
)
if not defined PY (
  echo.
  echo ERROR: Python installed but not visible yet.
  echo Close this window, wait 30 seconds, then run install.bat again.
  pause
  exit /b 1
)
echo [1/5] Python OK:
%PY% --version

echo [2/5] checking tkinter...
%PY% -c "import tkinter" 2>nul
if errorlevel 1 (
  echo tkinter missing - attempting auto-repair via python.org installer...
  curl -L -o "%TEMP%\python-setup.exe" https://www.python.org/ftp/python/3.12.8/python-3.12.8-amd64.exe
  "%TEMP%\python-setup.exe" /quiet InstallAllUsers=0 PrependPath=1 Include_tcltk=1 Include_test=0 Include_launcher=1
  del "%TEMP%\python-setup.exe" 2>nul
  %PY% -c "import tkinter" 2>nul
  if errorlevel 1 (
    echo ERROR: tkinter still missing after repair. Close this window, wait
    echo 30 seconds, run install.bat again. If it persists, reinstall Python
    echo from python.org manually and keep "tcl/tk and IDLE" ticked.
    pause
    exit /b 1
  )
)
echo       tkinter OK

echo [3/5] installing packages: futu-api pandas tzdata
%PY% -m pip install --upgrade pip -q
%PY% -m pip install -q futu-api pandas tzdata
if errorlevel 1 (
  echo ERROR: pip install failed - check internet connection and re-run.
  pause
  exit /b 1
)
echo       packages OK

rem ==== [4/5] Futu OpenD ================================================
rem OPENURL: paste the DIRECT .exe download link here for full auto-install.
rem How to get it: open OPENPAGE, click the Windows download button with
rem browser DevTools open (Network tab), copy the request URL ending .exe.
rem NOTE: if the link contains % signs, write each as %% in this file.
set "OPENURL="
set "OPENPAGE=https://www.futunn.com/hk/download/OpenAPI"
set "OPEND=C:\Program Files (x86)\mai.OpenD\OpenD.exe"
if not exist "%OPEND%" set "OPEND=C:\Program Files\mai.OpenD\OpenD.exe"
if not exist "%OPEND%" set "OPEND=%LocalAppData%\mai.OpenD\OpenD.exe"
if not exist "%OPEND%" set "OPEND=%LocalAppData%\Programs\OpenD\OpenD.exe"
if not exist "%OPEND%" set "OPEND=C:\Program Files\OpenD\OpenD.exe"
if exist "%OPEND%" goto opend_have
tasklist /FI "IMAGENAME eq OpenD.exe" 2>nul | find /I "opend" >nul
if errorlevel 1 tasklist 2>nul | find /I "opend" >nul
if not errorlevel 1 goto opend_running_unknown
echo [4/5] OpenD not found - downloading...
if "%OPENURL%"=="" goto opend_manual
curl -L -o "%TEMP%\OpenD-setup.exe" "%OPENURL%"
if errorlevel 1 goto opend_manual
powershell -NoProfile -Command "$b=[IO.File]::ReadAllBytes(($env:TEMP)+'\OpenD-setup.exe'); if($b.Length -lt 2 -or $b[0] -ne 77 -or $b[1] -ne 90){exit 1}"
if errorlevel 1 goto opend_manual
echo Downloaded - the installer window will open, click through it.
start /wait "" "%TEMP%\OpenD-setup.exe"
del "%TEMP%\OpenD-setup.exe" 2>nul
if exist "%OPEND%" (
  echo       OpenD installed.
) else (
  echo NOTE: installed to an unknown path. Find OpenD.exe and set OPEND= in
  echo install.bat AND start_gui.bat.
)
goto opend_done

:opend_manual
del "%TEMP%\OpenD-setup.exe" 2>nul
echo Could not auto-download OpenD (no direct link configured, or the link
echo returned a webpage instead of the installer).
echo Opening the official page - click the Windows download, run the installer.
start "" "%OPENPAGE%"
echo When the installer has finished, come back to this window.
pause
if exist "%OPEND%" goto opend_have
echo OpenD still not detected. Finish the install, then run install.bat again -
echo it will detect OpenD and skip this whole step.
goto opend_done

:opend_have
echo [4/5] OpenD already installed - skipping download.
goto opend_done

:opend_running_unknown
echo [4/5] OpenD.exe is RUNNING but not at a known path - skipping reinstall.
echo If the bot cannot connect later, find OpenD.exe and set OPEND= in
echo install.bat AND start_gui.bat.

:opend_done

echo [5/5] smoke test - imports + ET clock...
%PY% -c "import futu, pandas, tkinter, zoneinfo; zoneinfo.ZoneInfo('America/New_York'); print('      all imports OK - ET clock OK')"
if errorlevel 1 (
  echo ERROR: smoke test failed - paste the message above for support.
  pause
  exit /b 1
)

echo.
echo ============================================================
echo   INSTALL COMPLETE
echo   Next: 1. double-click start_gui.bat - it starts OpenD too
echo         2. first time only: log into OpenD, tick REMEMBER / AUTO-LOGIN
echo   (full guide: USER_GUIDE.md)
echo ============================================================
pause