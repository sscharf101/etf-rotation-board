@echo off
REM Stops the background ETF dashboard refresher (the hidden pythonw loop).
REM The auto-start task will start it again at your next login.
powershell -NoProfile -Command ^
  "Get-CimInstance Win32_Process | Where-Object { $_.Name -eq 'pythonw.exe' -and $_.CommandLine -match 'etf_dashboard.py' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force; Write-Host ('stopped pid ' + $_.ProcessId) }; if (-not $?) { Write-Host 'nothing to stop' }"
echo.
echo Done. (Auto-start will relaunch it at next login. To disable auto-start,
echo  run: schtasks /Change /TN "ETF Rotation Board" /DISABLE )
pause
