@echo off
REM Double-click to launch the ETF rotation board.
REM Opens the dashboard in your default browser, then refreshes every 60s.
cd /d "%~dp0"
python etf_dashboard.py --open
pause
