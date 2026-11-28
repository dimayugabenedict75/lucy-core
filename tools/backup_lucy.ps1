# tools/backup_lucy.ps1 - one backup of Lucy's data (python -m lucy.backup run). Safe while Lucy is running.
# Used by the "Lucy Backup" scheduled task (docs/BACKUP.md). Log: runtime\logs\backup.log
#
#   powershell -NoProfile -ExecutionPolicy Bypass -File C:\Users\dimay\Lucy\Lucy_Core\tools\backup_lucy.ps1
#   ... -File ...\backup_lucy.ps1 list | verify latest | restore latest     (other commands pass through)

$Root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$LogDir = Join-Path $Root 'runtime\logs'
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
$Log = Join-Path $LogDir 'backup.log'
function Rotate-Log([string]$path, [int]$maxMB = 5) {          # G6: keep one old copy, start fresh past maxMB
    if ((Test-Path $path) -and ((Get-Item $path).Length -gt $maxMB * 1MB)) {
        Move-Item -Force $path ($path + '.1')
    }
}
Rotate-Log $Log

$candidates = @($env:LUCY_PYTHON, (Join-Path $Root '.venv\Scripts\python.exe'),
                (Join-Path $env:USERPROFILE 'venvs\agents-harness\Scripts\python.exe')) |
              Where-Object { $_ -and (Test-Path $_) }
if ($candidates) { $py = @($candidates)[0] } else { $py = 'py' }
$env:PYTHONPATH = Join-Path $Root 'src'
$env:LUCY_ROOT = $Root
$env:PYTHONIOENCODING = 'utf-8'
if (-not $env:LUCY_BACKUP_DIR) {
    $d = [Environment]::GetEnvironmentVariable('LUCY_BACKUP_DIR', 'User')
    if ($d) { $env:LUCY_BACKUP_DIR = $d }
}

# Always an array: in PowerShell 5.1 `if` unrolls @('run') to the string 'run', and splatting a string passes
# its letters ('r' 'u' 'n') -> "invalid choice: 'r'" (2026-11-28).
$cmd = @('run')
if ($args.Count -gt 0) { $cmd = @($args) }
$stamp = Get-Date -Format 'yyyy-MM-dd HH:mm:ss'
$out = & $py -m lucy.backup @cmd 2>&1 | ForEach-Object { "$_" }
$code = $LASTEXITCODE
Add-Content -Path $Log -Encoding UTF8 -Value ("$stamp  backup $($cmd -join ' ')  exit $code")
$out | ForEach-Object { Add-Content -Path $Log -Encoding UTF8 -Value "    $_" }
$out | ForEach-Object { Write-Host $_ }
exit $code
