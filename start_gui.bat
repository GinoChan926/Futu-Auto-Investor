@echo off
cd /d "%~dp0"
set "PATH=%PATH%;%LocalAppData%\Programs\Python\Python312;%LocalAppData%\Programs\Python\Python312\Scripts;C:\Program Files\Python312;C:\Program Files\Python312\Scripts"

rem ==== keep the PC awake while the bot may run unattended ====
powercfg /change standby-timeout-ac 0 >nul 2>nul
powercfg /change monitor-timeout-ac 15 >nul 2>nul

rem ==== locate OpenD (exe name may be OpenD.exe or FutuOpenD.exe) ====
set "OPEND=C:\Program Files (x86)\mai.OpenD\OpenD.exe"
if not exist "%OPEND%" set "OPEND=C:\Program Files\mai.OpenD\OpenD.exe"
if not exist "%OPEND%" set "OPEND=%LocalAppData%\mai.OpenD\OpenD.exe"
if not exist "%OPEND%" set "OPEND=%LocalAppData%\Programs\OpenD\OpenD.exe"
if not exist "%OPEND%" set "OPEND=C:\Program Files\OpenD\OpenD.exe"

tasklist /FI "IMAGENAME eq OpenD.exe" 2>nul | find /I "opend" >nul
if errorlevel 1 tasklist 2>nul | find /I "opend" >nul
if not errorlevel 1 goto opend_ok

if not exist "%OPEND%" (
  echo OpenD.exe was not found at a known path.
  set /p "OPEND=Paste the FULL path to OpenD.exe (or FutuOpenD.exe) and press Enter: "
)
if not exist "%OPEND%" (
  echo That path does not exist - check it and run start_gui.bat again.
  pause
  exit /b 1
)
echo Starting OpenD...
start "" "%OPEND%"
echo If a login window appears: log in once and tick REMEMBER / AUTO-LOGIN.
goto wait_port

:opend_ok
echo OpenD already running.

:wait_port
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