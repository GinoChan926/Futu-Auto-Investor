@echo off
cd /d "%~dp0"
set "PATH=%PATH%;%LocalAppData%\Programs\Python\Python312;%LocalAppData%\Programs\Python\Python312\Scripts;C:\Program Files\Python312;C:\Program Files\Python312\Scripts"
if not exist logs mkdir logs
start "TradingBot GUI (logged)" powershell -NoProfile -Command "python -u gui.py 2>&1 | Tee-Object -FilePath logs\session.txt"
timeout /t 3 >nul
python test_harness.py --paper --log logs\session.txt
pause