# Sets up the helper that lets the phone app turn Lucy on: starts it now and at every Windows login, and adds
# https://<your-pc>.ts.net/wake to Tailscale. Run from anywhere; run again after moving the folder.
$root = Split-Path $PSScriptRoot -Parent
$py = @("$root\.venv\Scripts\pythonw.exe", "$env:USERPROFILE\venvs\agents-harness\Scripts\pythonw.exe") |
    Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $py) { Write-Host "No Python environment found."; exit 1 }
$ws = New-Object -ComObject WScript.Shell
$lnk = $ws.CreateShortcut((Join-Path ([Environment]::GetFolderPath('Startup')) 'Lucy waker.lnk'))
$lnk.TargetPath = $py
$lnk.Arguments = "`"$root\tools\waker.py`""
$lnk.WorkingDirectory = $root
$lnk.Save()
Start-Process $py -ArgumentList "`"$root\tools\waker.py`"" -WorkingDirectory $root
tailscale serve --bg --set-path /wake http://127.0.0.1:47827
tailscale serve status
