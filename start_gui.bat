@echo off
cd /d "%~dp0"
set "PATH=%PATH%;%LocalAppData%\Programs\Python\Python312;%LocalAppData%\Programs\Python\Python312\Scripts;C:\Program Files\Python312;C:\Program Files\Python312\Scripts"

rem ==== keep the PC awake while the bot may run unattended ====
rem (displays can still sleep; only system standby matters for the ticker)
powercfg /change standby-timeout-ac 0 >nul 2>nul
powercfg /change standby-timeout-dc 0 >nul 2>nul
powercfg /change monitor-timeout-ac 15 >nul 2>nul

rem ==== OpenD location — adjust once if your install path differs ====
set "OPEND=C:\Program Files (x86)\mai.OpenD\OpenD.exe"
if not exist "%OPEND%" set "OPEND=%LocalAppData%\Programs\OpenD\OpenD.exe"
if not exist "%OPEND%" set "OPEND=C:\Program Files\OpenD\OpenD.exe"

tasklist /FI "IMAGENAME eq OpenD.exe" 2>nul | find /I "OpenD.exe" >nul
if errorlevel 1 (
  if not exist "%OPEND%" (
    echo ERROR: OpenD not found at any known path and not running.
    echo Edit the OPEND path at the top of this file, or run install.bat.
    pause
    exit /b 1
  )
  echo Starting OpenD...
  start "" "%OPEND%"
  echo If a login window appears: log in once and tick REMEMBER / AUTO-LOGIN.
) else (
  echo OpenD already running.
)

echo Waiting for OpenD to listen on 127.0.0.1:11111 ...
set /a tries=0
:waitloop
netstat -an | find "11111" | find "LISTENING" >nul && goto ready
set /a tries+=1
if %tries% geq 60 (
  echo ERROR: OpenD not ready after 120s - is the login window still open?
  echo Log into OpenD, then run start_gui.bat again.
  pause
  exit /b 1
)
timeout /t 2 /nobreak >nul
goto waitloop

:ready
echo OpenD ready - launching trading panel.
python gui.py
if errorlevel 1 pause