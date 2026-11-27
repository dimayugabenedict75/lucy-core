# Creates "Lucy.lnk" on the Desktop and in the Start menu, using assets\logo\lucy_logo.ico as its icon.
$desktopDir = $PSScriptRoot
$root = Split-Path $desktopDir -Parent
$exe  = Join-Path $desktopDir 'node_modules\electron\dist\electron.exe'
$ico  = Join-Path $root 'assets\logo\lucy_logo.ico'
if (-not (Test-Path $exe)) { Write-Host "electron.exe not found - run npm install first."; exit 1 }
if (-not (Test-Path $ico)) { Write-Host "lucy_logo.ico not found - run 'npm run icon' first."; exit 1 }
$ws = New-Object -ComObject WScript.Shell
$targets = @([Environment]::GetFolderPath('Desktop'), (Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs'))
foreach ($dir in $targets) {
  $lnk = $ws.CreateShortcut((Join-Path $dir 'Lucy.lnk'))
  $lnk.TargetPath       = $exe
  $lnk.Arguments        = '"' + $desktopDir + '"'
  $lnk.WorkingDirectory = $root
  $lnk.IconLocation     = "$ico,0"
  $lnk.Description      = 'Lucy Core'
  $lnk.Save()
  Write-Host "Shortcut created in $dir"
}
