@echo off
rem Connect Lucy to your Google account (one time). Installs the Google libraries into the right Python if missing,
rem then opens the browser to approve access. Also: google_auth.bat --status   (check the connection without signing in)
set "PY=python"
if exist "%~dp0.venv\Scripts\python.exe" set "PY=%~dp0.venv\Scripts\python.exe"
"%PY%" -c "import googleapiclient, google_auth_oauthlib, google_auth_httplib2" 2>nul
if errorlevel 1 goto install
:run
cd /d "%~dp0src"
"%PY%" -m lucy.google_setup %*
cd /d "%~dp0"
pause
goto :eof
:install
echo Installing the Google libraries into: %PY%
"%PY%" -m pip install -r "%~dp0requirements.txt"
if errorlevel 1 goto failed
goto run
:failed
echo.
echo pip failed. If this Python was made by uv, run:  uv pip install --python "%PY%" -r requirements.txt
pause
