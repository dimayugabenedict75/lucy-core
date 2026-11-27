@echo off
rem One-time setup for the Lucy desktop app: installs Electron, builds the .ico from assets\logo\lucy_logo.png,
rem and puts a "Lucy" shortcut (with the logo) on your Desktop and in the Start menu.
cd /d "%~dp0"
where npm >nul 2>nul
if errorlevel 1 (
  echo Node.js / npm was not found. Install Node 18+ from https://nodejs.org and run this again.
  pause
  exit /b 1
)

call npm install --no-audit --no-fund
if errorlevel 1 ( echo npm install failed. & pause & exit /b 1 )

rem Newer npm blocks install scripts, which is how Electron downloads its program file. Run that step directly.
if not exist "node_modules\electron\dist\electron.exe" (
  echo Downloading Electron...
  node node_modules\electron\install.js
)
if not exist "node_modules\electron\dist\electron.exe" (
  echo.
  echo Electron did not download. Check your internet connection / antivirus and run this again.
  pause
  exit /b 1
)

call npm run icon
if not exist "..\assets\logo\lucy_logo.ico" ( echo Icon build failed. & pause & exit /b 1 )

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0create_shortcut.ps1"
if errorlevel 1 ( echo Shortcut creation failed. & pause & exit /b 1 )

echo.
echo Done. Launch Lucy from the new Desktop shortcut.
pause