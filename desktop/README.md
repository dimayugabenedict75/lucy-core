# Lucy desktop app (Electron)

Setup once: run `setup_desktop.bat` (needs Node 18+). Then use the **Lucy** shortcut.
Manual launch without the shortcut: `start_lucy_desktop.bat`.

Behaviour
- Launch starts Lucy Core (port 47820 and everything it starts). Browser / Tailscale access is unchanged.
- If Lucy Core is already running, the app attaches to it instead of starting a second one.
- Closing the window only closes the window. Tray icon (Windows "hidden icons") reopens it.
- Stop: chat UI Stop button, or tray > "Stop Lucy Core (exit)". Closes window, ports, processes, and the app.
- Restart: chat UI Restart button, or tray > "Restart Lucy Core". Closes the window, restarts the server, reopens the window.
- Stop/Restart from the web UI on a phone behave the same (the server exits with code 0 / 75 and the app follows).
- Python is picked in this order: LUCY_PYTHON env, desktop/desktop.config.json {"python": "..."}, .venv, agents-harness venv,
  `uv run --no-project python` (as start_lucy_core.bat), `py -3.11`, `python`.
- Server output: runtime/logs/desktop_server.log

Paths come from the Lucy_Core folder (parent of desktop/), so `models/` and `lucy_audio/` are found where they already live.
Keep this `desktop/` folder inside the real Lucy_Core install. Do not copy those folders into it.
