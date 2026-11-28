# tools/check.ps1 - every check in one command (plan item G3). Exit code 1 if anything fails.
#
#   powershell -NoProfile -ExecutionPolicy Bypass -File .\tools\check.ps1          full: all tests (~30 min)
#   powershell -NoProfile -ExecutionPolicy Bypass -File .\tools\check.ps1 -Fast    quick: code health + doctor
#
# Steps: compile every Python file, secret scan of all tracked files, the test suite (or the fast part),
# then "python -m lucy.doctor" (shown, but a doctor FAIL does not fail the check).
param([switch]$Fast)
$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location $Root
$candidates = @($env:LUCY_PYTHON, (Join-Path $Root '.venv\Scripts\python.exe'),
                (Join-Path $env:USERPROFILE 'venvs\agents-harness\Scripts\python.exe')) |
              Where-Object { $_ -and (Test-Path $_) }
if ($candidates) { $py = @($candidates)[0] } else { $py = 'python' }
$env:PYTHONPATH = Join-Path $Root 'src'
$failed = @()

Write-Host "== 1/4 compile" -ForegroundColor Cyan
& $py -m compileall -q src tools tests | Out-Host
if ($LASTEXITCODE -ne 0) { $failed += 'compile' }

Write-Host "== 2/4 secret scan of tracked files" -ForegroundColor Cyan
$scan = @'
import subprocess, sys, fnmatch
sys.path.insert(0, "src")
from lucy import secret_scan
sys.path.insert(0, "tools")
import precommit
bad = []
for p in subprocess.run(["git", "ls-files"], capture_output=True, text=True).stdout.splitlines():
    if precommit._matches(p, precommit.BLOCKED):
        bad.append(f"{p}: should not be in git"); continue
    if precommit._matches(p, precommit.SCAN_SKIP):
        continue
    kinds = secret_scan.file_secrets(p)
    if kinds:
        bad.append(f"{p}: {', '.join(kinds)}")
print("\n".join(bad) or "clean")
sys.exit(1 if bad else 0)
'@
$scan | & $py - | Out-Host
if ($LASTEXITCODE -ne 0) { $failed += 'secret scan' }

Write-Host "== 3/4 tests" -ForegroundColor Cyan
if ($Fast) { & $py -m pytest -q -p no:cacheprovider tests/test_repo_hygiene.py tests/test_route_auth.py tests/test_pages.py tests/test_netguard.py | Out-Host }
else { & $py -m pytest -q -p no:cacheprovider | Out-Host }
if ($LASTEXITCODE -ne 0) { $failed += 'tests' }

Write-Host "== 4/4 lucy doctor (information)" -ForegroundColor Cyan
& $py -m lucy.doctor | Out-Host

if ($failed.Count) { Write-Host "FAILED: $($failed -join ', ')" -ForegroundColor Red; exit 1 }
Write-Host "All checks passed." -ForegroundColor Green
exit 0
