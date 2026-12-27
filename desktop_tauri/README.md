# Lucy desktop app, Tauri (Windows only for now)

Closing the window keeps Lucy in the tray (the icons next to the clock). Tray "Stop Lucy Core (exit)" stops
everything, models too. For a Desktop and Start menu shortcut run `create_shortcut.ps1` after building.

## Build (type `powershell` first)
```
rustup update
cd desktop_tauri
cargo build --release
```
Stop Lucy from the tray first, then start `desktop_tauri\target\release\lucy_desktop.exe`.
It finds Python through LUCY_PYTHON, `.venv`, or `%USERPROFILE%\venvs\agents-harness`.

## Checklist (note every NO)
1. Splash, then the chat page, signed in.
2. Close the window: Lucy keeps running; a tray click reopens it at the same size and place.
3. Start the exe again: no second copy, the window comes forward.
4. Restart from the page, then from the tray: both come back.
5. Stop from the page, then (start again) from the tray: app, port 47820 and models are all gone (Task Manager).
6. Start Lucy with `start_lucy_core.bat` first, then the app: it attaches.
7. Mic and her voice work; dragging a file onto the window works.
8. A web link opens in your browser; F5 reloads; Ctrl + / - zooms; F12 opens dev tools.
