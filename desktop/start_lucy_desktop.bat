@echo off
rem Starts Lucy Core + the desktop window (no console window stays open).
start "" "%~dp0node_modules\electron\dist\electron.exe" "%~dp0."
