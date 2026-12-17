@echo off
REM Stops the background ETF dashboard refresher GRACEFULLY (force only if it
REM ignores the request for ~10s). A clean exit lets yfinance close its cache,
REM which a force-kill can corrupt. See stop_dashboard.ps1 for the logic.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0stop_dashboard.ps1"
echo.
echo Done. (Auto-start will relaunch it at next login. To disable auto-start,
echo  run: schtasks /Change /TN "ETF Rotation Board" /DISABLE )
pause
