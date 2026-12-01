# Live2D Bridge on Arch Linux

Same code as the Windows version. It builds natively on Linux with WebKitGTK instead of WebView2.
The API, config options, emotions and everything in `GUIDE.md` work the same, with the differences listed in
section 6.

## 1. Install what it needs

```bash
sudo pacman -S --needed base-devel rust nodejs npm curl unzip pkgconf \
  webkit2gtk-4.1 gtk3 libayatana-appindicator xdotool zenity
```

- `webkit2gtk-4.1` draws the model, `gtk3` makes the window.
- `libayatana-appindicator` shows the tray icon. `xdotool` is needed by the tray menu library.
- `zenity` gives the Yes/No popups (`kdialog` works too on KDE). It's optional.
- If you use `rustup` instead of the `rust` package, that's fine too.

## 2. Build

**Option A: makepkg (installs it system-wide)**
```bash
cd live2d-bridge/packaging/arch
makepkg -si
```
This installs `/usr/bin/live2d-bridge`, a menu entry, a systemd user service and the docs.

**Option B: by hand**
```bash
cd live2d-bridge
./fetch_vendor.sh          # downloads Cubism Core + Framework, bundles the renderer
cargo build --release      # first build takes 5-10 minutes
install -Dm755 target/release/live2d-bridge ~/.local/bin/live2d-bridge
```

## 3. First run

```bash
live2d-bridge --model ~/Models/2wintails_Customisable_ver_1.3/2wintails_Customisable_ver_1.3
```

The first start creates `~/.config/live2d-bridge/bridge.toml`. Set `model_path` there to skip `--model`:
```toml
model_path = '/home/you/Models/2wintails_Customisable_ver_1.3/2wintails_Customisable_ver_1.3'
```

Files on Linux:

| Windows | Linux |
|---|---|
| `%APPDATA%\Live2DBridge\bridge.toml` | `~/.config/live2d-bridge/bridge.toml` |
| `%APPDATA%\Live2DBridge\bridge.log` | `~/.config/live2d-bridge/bridge.log` |
| `%APPDATA%\Live2DBridge\state.json` | `~/.config/live2d-bridge/state.json` |

Watch the log live: `tail -f ~/.config/live2d-bridge/bridge.log`

Quick test:
```bash
curl -s http://127.0.0.1:8092/api/status
curl -s -X POST http://127.0.0.1:8092/api/emotion -H 'Content-Type: application/json' -d '{"name":"love","duration_ms":3000}'
curl -s -X POST http://127.0.0.1:8092/api/lipsync/audio -H 'Content-Type: audio/wav' --data-binary @reply.wav
```

## 4. Start with your session

Pick one of these:

- **systemd user service.** If you used makepkg, it's already installed:
  ```bash
  systemctl --user enable --now live2d-bridge
  ```
  If you built by hand:
  ```bash
  mkdir -p ~/.config/systemd/user && cp packaging/live2d-bridge.service ~/.config/systemd/user/
  systemctl --user daemon-reload && systemctl --user enable --now live2d-bridge
  ```
- **Desktop autostart (GNOME, KDE, XFCE):**
  ```bash
  mkdir -p ~/.config/autostart && cp packaging/live2d-bridge.desktop ~/.config/autostart/
  ```
- **Hyprland:** add `exec-once = live2d-bridge` to `hyprland.conf`. **Sway:** add `exec live2d-bridge`.

## 5. Window rules for tiling compositors

On Wayland, apps can't place themselves or force "always on top". Your compositor decides. The window title is
`Live2D Bridge`.

**Hyprland** (`hyprland.conf`):
```
windowrulev2 = float, title:^(Live2D Bridge)$
windowrulev2 = pin, title:^(Live2D Bridge)$
windowrulev2 = noborder, title:^(Live2D Bridge)$
windowrulev2 = noshadow, title:^(Live2D Bridge)$
windowrulev2 = noblur, title:^(Live2D Bridge)$
windowrulev2 = nofocus, title:^(Live2D Bridge)$
windowrulev2 = size 450 750, title:^(Live2D Bridge)$
windowrulev2 = move 100%-470 100%-790, title:^(Live2D Bridge)$
```
Remove `nofocus` if you want to drag her or use the mouse wheel.

**Sway** (`~/.config/sway/config`):
```
for_window [title="^Live2D Bridge$"] floating enable, sticky enable, border none, resize set 450 750, move position 100 ppt 100 ppt, move left 470 px, move up 790 px
```

**KDE Plasma:** right-click the window title in the task manager → More → Keep Above Others. Or use
System Settings → Window Rules.

**GNOME:** transparent windows work, but "always on top" needs an extension, or press Super and right-click → Always on Top.

You need a compositor that supports transparency. All Wayland compositors do. On X11, run picom (or similar),
otherwise the background shows black.

## 6. What's different from Windows

| Feature | Linux |
|---|---|
| Eyes follow the mouse | Only while the mouse is over the widget window. Wayland doesn't let apps read the cursor elsewhere. Away from the window she looks around by herself (`look_around`) |
| `click_through = "smart"` | Not available (it needs the global cursor). It falls back to `off` automatically. `full` works where your compositor supports input passthrough |
| Window position, size, always on top from `/api/window` | Works on X11. On Wayland the compositor decides, so use the rules above |
| Microphone lip sync (`/api/lipsync/mic`) | WebKitGTK usually blocks the microphone. Use `/api/lipsync/audio` or visemes instead |
| Yes/No popup for VTS plugins | Needs `zenity` or `kdialog`. Without them requests are denied, unless you set `vts_auto_approve = true` |
| Tray icon | Needs `libayatana-appindicator`. On GNOME also install the "AppIndicator and KStatusNotifierItem Support" extension |
| File names | Models made on Windows sometimes reference files with the wrong upper/lower case. The widget finds them anyway |

## 7. Troubleshooting

| Problem | Fix |
|---|---|
| Window is blank or black (often NVIDIA) | Start with `WEBKIT_DISABLE_DMABUF_RENDERER=1 live2d-bridge` (or uncomment the line in the service file). Also try `WEBKIT_DISABLE_COMPOSITING_MODE=1` |
| Black background instead of transparent | X11 without a compositor. Start picom. On Wayland, check your blur/opacity rules |
| `error while loading shared libraries: libwebkit2gtk-4.1` | `sudo pacman -S webkit2gtk-4.1` |
| Build fails on `xdo` | `sudo pacman -S xdotool` |
| Build fails on `ayatana-appindicator` or `gtk` | `sudo pacman -S libayatana-appindicator gtk3 pkgconf` |
| No tray icon | Install the AppIndicator extension (GNOME), or use a bar with a tray (waybar `tray` module) |
| `port 8092 is busy` | It's already running: `pkill live2d-bridge` or `systemctl --user stop live2d-bridge` |
| Model doesn't load | `tail ~/.config/live2d-bridge/bridge.log`. `model_path` must be the folder that contains the `.model3.json` |
| Page errors | Look for `page:` lines in the log. Or set `devtools = true` and use the tray menu "Open devtools" |

## 8. Rebuilding

```bash
./fetch_vendor.sh            # only after changing renderer/src/engine.ts (or: cd renderer && npm run build)
cargo build --release        # after any change in src/ or web/
```
If you installed with makepkg, run `makepkg -sif` in `packaging/arch` again.
