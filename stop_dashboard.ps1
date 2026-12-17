# Stops the background ETF dashboard refresher GRACEFULLY.
# We ask the board to quit (by creating etf_dashboard.stop); it notices within
# ~1s and exits cleanly, which lets yfinance close its timezone cache properly.
# A force-kill mid-write can corrupt that cache, so we force only if the board
# ignores the request for ~10 seconds.

$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$stopFile = Join-Path $here 'etf_dashboard.stop'
$pidFile  = Join-Path $here 'etf_dashboard.pid'

# 1) Ask it to stop.
Set-Content -Path $stopFile -Value 'stop' -Encoding ascii

# 2) Learn which process to watch (prefer the pid file; fall back to a scan).
$targetPid = $null
if (Test-Path $pidFile) {
    $raw = Get-Content $pidFile -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($raw -match '^\d+$') { $targetPid = [int]$raw }
}
function Test-BoardAlive {
    if ($targetPid) { return [bool](Get-Process -Id $targetPid -ErrorAction SilentlyContinue) }
    return [bool](Get-CimInstance Win32_Process -Filter "Name='pythonw.exe' OR Name='python.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -match 'etf_dashboard\.py' })
}

if (-not (Test-BoardAlive)) {
    Write-Host 'ETF board was not running.'
    Remove-Item $stopFile -ErrorAction SilentlyContinue
    exit 0
}

# 3) Wait up to 10s for a clean exit.
$deadline = (Get-Date).AddSeconds(10)
while ((Get-Date) -lt $deadline) {
    if (-not (Test-BoardAlive)) { Write-Host 'ETF board stopped cleanly.'; exit 0 }
    Start-Sleep -Milliseconds 400
}

# 4) It ignored us -- force it (last resort).
Write-Host 'Clean stop did not finish within 10s; forcing.'
if ($targetPid) {
    Stop-Process -Id $targetPid -Force -ErrorAction SilentlyContinue
} else {
    Get-CimInstance Win32_Process -Filter "Name='pythonw.exe' OR Name='python.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -match 'etf_dashboard\.py' } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
}
exit 0
