# lucy.ps1 - shortcut for Lucy's maintenance commands. Examples:
#   .\lucy.ps1 doctor        .\lucy.ps1 secrets        .\lucy.ps1 backup        .\lucy.ps1 db --fix
#   .\lucy.ps1 pin set       .\lucy.ps1 test           .\lucy.ps1 coverage      .\lucy.ps1 help
# All logic is in Python (src/lucy/__main__.py); this only finds the venv and sets PYTHONPATH.
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$candidates = @($env:LUCY_PYTHON, (Join-Path $Root '.venv\Scripts\python.exe'),
                (Join-Path $env:USERPROFILE 'venvs\agents-harness\Scripts\python.exe')) |
              Where-Object { $_ -and (Test-Path $_) }
if ($candidates) { $py = @($candidates)[0] } else { $py = 'python' }
$env:PYTHONPATH = Join-Path $Root 'src'
$env:LUCY_ROOT = $Root
$env:PYTHONIOENCODING = 'utf-8'
$cmdArgs = @($args)                      # always an array (PowerShell 5.1 would split a lone string into letters)
Push-Location $Root
try { & $py -m lucy @cmdArgs; $code = $LASTEXITCODE } finally { Pop-Location }
exit $code
