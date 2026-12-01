# lucy_avatar (Lucy Core's built-in Live2D Bridge)

This folder is the Live2D Bridge (below) as Lucy Core uses it: Lucy starts it with `--embedded` (no window, no tray,
port 47825, no VTube Studio port), passes a per-launch API token and renderer secret in the environment
(`LIVE2D_BRIDGE_TOKEN`, `LIVE2D_BRIDGE_SECRET`, `LIVE2D_BRIDGE_DATA_DIR`), and shows the renderer page in its own
page through the `/avatar/` proxy. Setup and use: `docs/AVATAR.md` in Lucy Core (`.\lucy.ps1 avatar build`).
The binary is `target\release\lucy_avatar.exe`. Changes against the standalone bridge: `--embedded`
(src/main.rs `run_embedded`), the three environment variables (config.rs, state.rs, main.rs), and a base-path aware
renderer with the `window.lucyAvatar.mouth()` hook (web/renderer.js). Everything else is the standalone bridge.

---

# Live2D Bridge

A small always-on-top desktop widget for Windows that shows a Live2D model, plus a local remote control for it:

- a REST API (port 8092) for movement, gaze, head, gestures, emotions, expressions, motions, lip sync, parameters, physics, window;
- a **VTube Studio compatible** WebSocket API (port 8001), so VTS plugins and libraries (pyvts, vtubestudio-js, VBridger, ...) work;
- an event stream (`/ws/events`) for clicks, speech start/end, model loaded, and so on.

It reads VTube Studio model folders directly: the `.vtube.json` parameter mappings, hotkeys and idle animation are used
as VTS would use them, and several expressions can be active at once.

Full endpoint list: [docs/API.md](docs/API.md).

## How it is built

```
live2d-bridge.exe (Rust)
 ├─ window: transparent, frameless, always on top, tray icon, click-through   (tao, tray-icon)
 ├─ HTTP + WebSocket server on 127.0.0.1                                       (axum, tokio)
 └─ WebView2 page inside the window ── draws the model                         (wry)
      official Live2D Cubism 5 Core + official Cubism 5 Web Framework (WebGL)
      runs the per-frame pipeline: inputs → mappings → expressions → overrides → physics → pose
```

Why a WebView for the drawing: Live2D's engine only exists as the official C/JS Cubism Core plus its C++/TS
framework (physics, motions, masks). There is no Rust port, and rewriting it is months of work. So Rust does
everything else (window, tray, API, VTS protocol, files, persistence) and the page only renders. WebView2 is
already on Windows 10/11.

## Build

**Arch Linux:** see [docs/LINUX.md](docs/LINUX.md) (`makepkg -si` in `packaging/arch`). The steps below are for Windows.


1. Install Rust with the MSVC toolchain: https://rustup.rs (plus "Desktop development with C++" build tools).
2. Build the renderer (needs Node.js 18+). This downloads the Cubism 5 Core and the official
   Cubism 5 Web Framework (tag `5-r.1`) and bundles them with `renderer\src\engine.ts`:
   ```powershell
   powershell -ExecutionPolicy Bypass -File .\fetch_vendor.ps1
   ```
   The Core is Live2D's proprietary runtime and the Framework is under the Live2D Open Software License.
   Running the script means you accept both. A newer framework: `.\fetch_vendor.ps1 -FrameworkTag 5-r.x -Force`.
3. Build:
   ```powershell
   cargo build --release
   ```
   The exe is `target\release\live2d-bridge.exe`. The web files are embedded; nothing else is needed next to it.

## Run

First start creates `%APPDATA%\Live2DBridge\bridge.toml` (or put a `bridge.toml` next to the exe).
Set `model_path` to the model folder, for example:

```toml
model_path = 'C:\Users\you\Models\2wintails_Customisable_ver_1.3'
```

or start it with `live2d-bridge.exe --model "C:\path\to\model folder"`.

In the widget:
- drag the model to move the window; Ctrl + drag moves the model inside the window; mouse wheel resizes;
- clicks on empty areas go through to the desktop ("smart" click-through);
- tray icon: show/hide, always on top, click-through modes, reset position, reload model, devtools, quit.

Position, size, model placement, toggled expressions, persisted parameters, custom mappings and VTS tokens are
saved in `%APPDATA%\Live2DBridge\state.json`. Log: `bridge.log` in the same folder.

Quick test (PowerShell):

```powershell
irm http://127.0.0.1:8092/api/status
irm http://127.0.0.1:8092/api/emotion -Method Post -ContentType application/json -Body '{"name":"love","duration_ms":3000}'
irm http://127.0.0.1:8092/api/lipsync/audio -Method Post -ContentType audio/wav -InFile C:\temp\hello.wav
```

## Security

- Listens on 127.0.0.1 only. Any other `bind` needs an `api_token` of 24+ characters or it refuses to start.
- Web pages cannot drive it: requests with a foreign `Origin` or a non-loopback `Host` are refused (stops CSRF and DNS rebinding).
- The renderer page, model files and audio need a per-launch cookie that only the widget's own WebView gets.
- VTS plugins need your Yes on a popup before they get a token.
- `/api/lipsync/audio` with `{"path": ...}` reads local audio files (audio extensions only). Leave `api_token` empty only if you trust every program on your PC.

## Status and known limits

- **Not compiled or run yet.** It was written without a Rust toolchain, so expect a few small compile fixes
  (crate versions are pinned to tao 0.30, wry 0.47, tray-icon 0.19, axum 0.7; check them with `cargo build` first).
  The renderer pipeline was smoke-tested in Node with the real 2wintails files and a stubbed engine.
- Rendering uses Live2D's own Cubism 5 framework, so Cubism 5 models (moc3 v5, like 2wintails) are fully supported,
  including masks, multiply/screen colours and per-art-mesh tint. `engine.ts` targets framework `5-r.1`; newer tags
  may rename a function or two (the build then fails loudly in `npm run build` or the widget shows the error).
- Mask quality: masks render into a 1024 px buffer. Raise `setClippingMaskBufferSize` in `engine.ts` if edges look soft.
- Very large textures: 2wintails has 14 textures at 4096 px, so it needs about 1 GB of VRAM, the same as in VTS.
- Not included: webcam/iPhone face tracking (any tracker that talks the VTS API can feed it), items, scenes,
  NDI, Twitch triggers, art mesh tags, physics strength.
