# Points the "Lucy" shortcut (Desktop and Start menu) at the Tauri app.
$root = Split-Path $PSScriptRoot -Parent
$exe  = Join-Path $PSScriptRoot 'target\release\lucy_desktop.exe'
$ico  = Join-Path $root 'assets\logo\lucy_logo.ico'
if (-not (Test-Path $exe)) { Write-Host "lucy_desktop.exe not found - run cargo build --release first."; exit 1 }
$ws = New-Object -ComObject WScript.Shell
$targets = @([Environment]::GetFolderPath('Desktop'), (Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs'))
foreach ($dir in $targets) {
  $lnk = $ws.CreateShortcut((Join-Path $dir 'Lucy.lnk'))
  $lnk.TargetPath       = $exe
  $lnk.Arguments        = ''
  $lnk.WorkingDirectory = $root
  $lnk.IconLocation     = "$ico,0"
  $lnk.Description      = 'Lucy Core'
  $lnk.Save()
  Write-Host "Shortcut created in $dir"
}
