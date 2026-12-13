# Lucy desktop shell: WebView2 prototype (plan V7 C2)

**What this is:** the first step of moving the desktop app off Electron. Lucy's chat page in a WebView2 window
(the browser engine already in Windows), built on **wry + tao**: the window and webview libraries Tauri itself is made
of, at the same versions Lucy Avatar already builds on this PC. A full Tauri app (tray, splash, start / stop of Lucy,
installer) comes only after this prototype passes the checks below. **Electron (`desktop\`) stays the real app** until
then; nothing here changes it.

## Build and run (type `powershell` first)

```
cd desktop_shell
cargo build --release
```
Start Lucy as usual first (the desktop app or `start_lucy.ps1`), then run
`desktop_shell\target\release\lucy_shell.exe`. Timings go to `runtime\logs\shell_probe.log`.

## The checklist (stop at the first NO and tell Claude)

1. The chat page opens and you are signed in (local auto sign-in works as in Electron).
2. **Microphone**: Voice tab, speak: she hears you (no permission popup, or one that remembers).
3. **Her voice** plays (a voice reply), and stops when you talk over her (barge-in).
4. Streaming replies, code blocks, the Luxury / Oilslick animations look the same as in Electron.
5. Drag a file from Explorer onto the window: the drop zone and the chip appear.
6. A link to a web page opens in your normal browser, not inside the shell.
7. **Measure** (Task Manager, Details tab, after 1 minute idle on the chat page):
   - Electron: the `Lucy Core.exe` / `electron.exe` processes added up
   - Shell: `lucy_shell.exe` + its `msedgewebview2.exe` processes added up
   - start time: the line "page loaded N ms after start" in `runtime\logs\shell_probe.log` vs Electron's window
     appearing (a stopwatch is fine)

Not in the prototype yet: tray icon, splash, starting / restarting Lucy, the avatar window, single instance, installer,
code signing (an unsigned exe can show a SmartScreen warning).
