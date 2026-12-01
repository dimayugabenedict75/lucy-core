# tools/phase1_finish.ps1 - finishes Phase 1 of LUCY_PLAN_V2.md on this PC, step by step.
#
#   1. H2  strong DEV_API_KEY (made and saved for your Windows user if missing or weak; never shown)
#   2. L2  clean old logs (they contain the old key), optional approval PIN
#   3. L1  run the test suite, save the result for Claude
#   4. H3  make a clean zip to share (no runtime/, .venv/, secrets, models), with a secret scan
#   5.     print what is left to do by hand (H1 Google credentials, L3 browser checks)
#
# Run from anywhere:
#   powershell -NoProfile -ExecutionPolicy Bypass -File C:\Users\dimay\Lucy\Lucy_Core\tools\phase1_finish.ps1
# Stop Lucy Core first (step 1 changes the key it needs).

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$Out = Join-Path $Root 'runtime\logs'
New-Item -ItemType Directory -Force -Path $Out | Out-Null

function Step([string]$t) { Write-Host ''; Write-Host "=== $t ===" -ForegroundColor Cyan }
function Ask([string]$q) { return ((Read-Host "$q [y/N]") -match '^(y|yes)$') }

# --- Python (same order as start_lucy.ps1)
$candidates = @($env:LUCY_PYTHON, (Join-Path $Root '.venv\Scripts\python.exe'),
                (Join-Path $env:USERPROFILE 'venvs\agents-harness\Scripts\python.exe')) |
              Where-Object { $_ -and (Test-Path $_) }
if ($candidates) { $py = @($candidates)[0] } else { Write-Host 'No Python venv found (set LUCY_PYTHON).' -ForegroundColor Red; exit 1 }
$env:PYTHONPATH = Join-Path $Root 'src'
$env:LUCY_ROOT = $Root
Set-Location $Root
Write-Host "Lucy Core: $Root"
Write-Host "Python:    $py"

function Run-Py([string[]]$pyArgs, [string]$logName) {
    $o = Join-Path $Out "$logName.out.txt"; $e = Join-Path $Out "$logName.err.txt"
    $p = Start-Process -FilePath $py -ArgumentList $pyArgs -WorkingDirectory $Root -NoNewWindow -Wait -PassThru `
         -RedirectStandardOutput $o -RedirectStandardError $e
    return @{ Code = $p.ExitCode; Out = $o; Err = $e }
}

# ---------------------------------------------------------------- 1. key
Step '1/5  API key (H2)'
$key = [Environment]::GetEnvironmentVariable('DEV_API_KEY', 'User')
if ($key -and $key.Trim() -ne 'dev-harness' -and $key.Trim().Length -ge 24) {
    Write-Host 'DEV_API_KEY is already strong. Keeping it.' -ForegroundColor Green
} else {
    $key = (& $py -c "import secrets; print(secrets.token_hex(32))").Trim()
    [Environment]::SetEnvironmentVariable('DEV_API_KEY', $key, 'User')
    [Environment]::SetEnvironmentVariable('LUCY_API_KEY', $key, 'User')
    Write-Host 'New strong DEV_API_KEY saved for your Windows user (not shown).' -ForegroundColor Green
    Write-Host 'Close and reopen terminals, the desktop app and Task Scheduler tasks so they see it.'
}
$env:DEV_API_KEY = $key
if (-not [Environment]::GetEnvironmentVariable('LUCY_API_KEY', 'User')) {
    [Environment]::SetEnvironmentVariable('LUCY_API_KEY', $key, 'User')
}
if (Ask 'Copy the key to the clipboard now (to put in your password manager for the phone sign-in)?') {
    Set-Clipboard -Value $key
    Write-Host 'Copied. Paste it into your password manager, then copy something else to clear the clipboard.'
}

# ---------------------------------------------------------------- 2. logs + PIN
Step '2/5  Clean old logs, approval PIN (L2)'
$r = Run-Py @('-m', 'lucy.server.netguard', 'scrub-logs') 'phase1_scrub'
Get-Content $r.Out | Select-Object -Last 5
if ($r.Code -ne 0) { Write-Host "scrub-logs failed, see $($r.Err)" -ForegroundColor Yellow }
if (Ask 'Set an approval PIN (asked when you approve tools or change safety settings)?') {
    & $py -m lucy.server.netguard set-pin
}

# ---------------------------------------------------------------- 3. tests
Step '3/5  Test suite (L1), takes a few minutes'
$r = Run-Py @('-m', 'pytest', 'tests', '-q', '-p', 'no:cacheprovider', '-W', 'ignore') 'phase1_pytest'
$summary = Get-Content $r.Out | Select-Object -Last 40
$summary | Select-Object -Last 15
if ($r.Code -eq 0) { Write-Host 'All tests passed.' -ForegroundColor Green }
else { Write-Host "Some tests failed. Send Claude this file: $($r.Out)" -ForegroundColor Yellow }

# ---------------------------------------------------------------- 4. clean share zip
Step '4/5  Clean zip for the next Claude session (H3)'
$stage = Join-Path $env:TEMP 'lucy_share_stage'
if (Test-Path $stage) { Remove-Item -Recurse -Force $stage }
$stageRoot = Join-Path $stage 'Lucy_Core'
New-Item -ItemType Directory -Force -Path $stageRoot | Out-Null
foreach ($d in @('src', 'ui', 'tests', 'tools', '.core', 'docs', 'desktop', 'assets')) {
    $srcDir = Join-Path $Root $d
    if (Test-Path $srcDir) {
        robocopy $srcDir (Join-Path $stageRoot $d) /E /NFL /NDL /NJH /NJS /NP `
            /XD node_modules __pycache__ .pytest_cache runtime /XF *.pyc google_client_secret.json google_token.json *.sqlite* .env | Out-Null
    }
}
Get-ChildItem $Root -File | Where-Object { $_.Name -match '\.(ps1|bat|md|txt|yaml|yml|toml|cfg|ini)$' -and
    $_.Name -notmatch '^(google_|\.env)' } | Copy-Item -Destination $stageRoot
Copy-Item $r.Out (Join-Path $stageRoot 'phase1_pytest.txt')           # test result goes with the zip
# secret scan: list files that look like they hold tokens (names only)
$pattern = 'ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|sk-[A-Za-z0-9_-]{20,}|AIza[0-9A-Za-z_-]{30,}|ya29\.[0-9A-Za-z_-]{20,}|"client_secret"\s*:|xox[baprs]-[A-Za-z0-9-]{10,}'
$hits = @(Get-ChildItem $stageRoot -Recurse -File | Where-Object { $_.Length -lt 5MB } |
        Select-String -Pattern $pattern -List -ErrorAction SilentlyContinue |
        Where-Object { $_.Path -notmatch '\\tests\\' })
$hits += @(Get-ChildItem $stageRoot -Recurse -File | Where-Object { $_.Length -lt 5MB } |
         Select-String -SimpleMatch $key -List -ErrorAction SilentlyContinue)
if ($hits.Count -gt 0) {
    Write-Host 'These files look like they contain a token or the key:' -ForegroundColor Yellow
    $hits | ForEach-Object { Write-Host ('  ' + $_.Path.Substring($stageRoot.Length + 1)) }
    if (-not (Ask 'Leave them OUT of the zip? (recommended)')) { Write-Host 'Keeping them (your choice).' }
    else { $hits | ForEach-Object { Remove-Item -Force -ErrorAction SilentlyContinue $_.Path } }
}
$zip = Join-Path ([Environment]::GetFolderPath('Desktop')) 'Lucy_Core_share.zip'
if (Test-Path $zip) { Remove-Item -Force $zip }
Compress-Archive -Path $stageRoot -DestinationPath $zip
Remove-Item -Recurse -Force $stage
Write-Host "Clean zip: $zip ($([math]::Round((Get-Item $zip).Length / 1MB, 1)) MB). Share this one, not the whole folder." -ForegroundColor Green

# ---------------------------------------------------------------- 5. by hand
Step '5/5  Left to do by hand'
Write-Host @'
H1  Rotate the Google credentials (they were in shared zips):
    1. https://myaccount.google.com/permissions -> remove access for the Lucy app.
    2. https://console.cloud.google.com -> project lucy-505310 -> APIs & Services -> Credentials ->
       your OAuth client -> Reset secret (or make a new client), download the JSON as google_client_secret.json.
    3. Delete runtime\google_token.json, run google_auth.bat, sign in again.

L3  Browser checks (start Lucy first: desktop app, or start_lucy.ps1):
    - PC: http://localhost:47820 opens with no sign-in. F12 > Console: no red "Content Security Policy" errors.
    - Phone over Tailscale: sign-in page once, paste the key, stays signed in after closing the browser.
    - Chat: streaming, a code block (colours + Copy), a table, a link (opens a new tab), an image from Lucy,
      a sticker, the Library, voice + mic (phone needs https via Tailscale Serve).
    - Type "my name is ..." -> "Save to memory?" under the reply; Yes = "Saved to memory.", No removes it.
    - Settings: skills, connectors, model list, delete a session, Restart and Stop (also from the desktop app).
    - Health and Memory panels open. With a PIN: approving a tool asks for it.

Optional  Start Lucy at log on (only if you do not use the desktop app):
    schtasks /Create /TN "Lucy Core" /SC ONLOGON /TR "powershell.exe -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File <Lucy_Core>\start_lucy.ps1"

Then tell Claude: the test result (it is inside Lucy_Core_share.zip as phase1_pytest.txt) and anything odd you saw.
'@
