# start_lucy.ps1 - keeps Lucy Core running (docs/NETWORK_AND_LOGIN.md).
#
# - Refuses to start without a strong DEV_API_KEY (Lucy would otherwise be open to your whole network).
# - Listens on all interfaces (LUCY_HOST=0.0.0.0) unless LUCY_HOST is already set, so the phone works over Tailscale.
# - Restarts Lucy Core when it crashes or when you press Restart in Settings (exit code 75).
# - Stops for good on a normal stop (exit code 0) or when the server refused a weak key (exit code 2).
#
# Run by hand:      powershell -NoProfile -ExecutionPolicy Bypass -File .\start_lucy.ps1
# Run at log on:    see "Start automatically" in docs/NETWORK_AND_LOGIN.md (Task Scheduler).
# Log of this loop: runtime\logs\start_lucy.log

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$LogDir = Join-Path $Root 'runtime\logs'
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
$Log = Join-Path $LogDir 'start_lucy.log'
function Rotate-Log([string]$path, [int]$maxMB = 5) {          # G6: keep one old copy, start fresh past maxMB
    if ((Test-Path $path) -and ((Get-Item $path).Length -gt $maxMB * 1MB)) {
        Move-Item -Force $path ($path + '.1')
    }
}
Rotate-Log $Log

function Write-Log([string]$msg) {
    $line = "{0}  {1}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $msg
    Write-Host $line
    Add-Content -Path $Log -Value $line -Encoding UTF8
}

# --- the key: process environment first, then the user environment (Task Scheduler may start with an old one)
$key = $env:DEV_API_KEY
if (-not $key) { $key = [Environment]::GetEnvironmentVariable('DEV_API_KEY', 'User') }
if (-not $key -or $key.Trim() -eq 'dev-harness' -or $key.Trim().Length -lt 24) {
    Write-Log 'DEV_API_KEY is missing or weak (needs 24+ characters). Not starting. See docs\NETWORK_AND_LOGIN.md, "Set the key".'
    exit 2
}
$env:DEV_API_KEY = $key
if (-not $env:LUCY_API_KEY) { $env:LUCY_API_KEY = $key }

# --- where and how to run
if (-not $env:LUCY_HOST) { $env:LUCY_HOST = '0.0.0.0' }
if (-not $env:LUCY_PORT) { $env:LUCY_PORT = '47820' }   # src\lucy\ports.py
$env:LUCY_ROOT = $Root
$env:PYTHONPATH = Join-Path $Root 'src'
$env:LUCY_SUPERVISED = '1'            # Restart in Settings = exit code 75, this loop starts Lucy again
$env:PYTHONUNBUFFERED = '1'
$env:PYTHONIOENCODING = 'utf-8'

$candidates = @(
    $env:LUCY_PYTHON,
    (Join-Path $Root '.venv\Scripts\python.exe'),
    (Join-Path $env:USERPROFILE 'venvs\agents-harness\Scripts\python.exe')
) | Where-Object { $_ -and (Test-Path $_) }
if ($candidates) { $py = @($candidates)[0]; $pyArgs = @() }
else { $py = 'py'; $pyArgs = @('-3.12') }

# --- one Lucy at a time
$busy = Get-NetTCPConnection -State Listen -LocalPort ([int]$env:LUCY_PORT) -ErrorAction SilentlyContinue
if ($busy) {
    Write-Log "Port $($env:LUCY_PORT) is already in use (Lucy Core already running?). Not starting a second one."
    exit 1
}

Set-Location $Root
$fastCrashes = 0
while ($true) {
    Write-Log "Starting Lucy Core: $py $($pyArgs -join ' ') -m lucy.server.server (host $($env:LUCY_HOST), port $($env:LUCY_PORT))"
    $started = Get-Date
    & $py @pyArgs -m lucy.server.server
    $code = $LASTEXITCODE
    $ran = ((Get-Date) - $started).TotalSeconds
    if ($code -eq 0) { Write-Log 'Lucy Core stopped (exit code 0). Bye.'; exit 0 }
    if ($code -eq 2) { Write-Log 'Lucy Core refused to start (exit code 2: weak key or bad settings). Stopping.'; exit 2 }
    if ($code -eq 75) { Write-Log 'Restart requested (exit code 75).'; $fastCrashes = 0; Start-Sleep -Seconds 1; continue }
    if ($ran -lt 30) { $fastCrashes++ } else { $fastCrashes = 0 }
    $wait = [Math]::Min(60, 3 * [Math]::Pow(2, [Math]::Min($fastCrashes, 5)))
    Write-Log ("Lucy Core exited with code {0} after {1:N0} s. Restarting in {2} s." -f $code, $ran, $wait)
    Start-Sleep -Seconds $wait
}
