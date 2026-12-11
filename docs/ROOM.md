# Lucy in the room: lights and fans (V6 phase F)

## Room lights (OpenRGB)

Lucy controls your RGB through OpenRGB's SDK server, like the OpenRGB app: every device and zone, colours, modes
(Static, Breathing, Rainbow Wave...), her OWN scenes, your OpenRGB profiles, and all off. Ask her ("make the room
cozy", "lights off", "save this as Focus") or let her pick a scene when it fits her mood.

Setup (once, type `powershell` first):

1. `.venv\Scripts\python -m pip install openrgb-python==0.2.15`
2. Nothing else: when nothing answers on port 6742 Lucy starts OpenRGB **headless** (`OpenRGB.exe --server`, no
   window) and waits while it scans your devices. If you keep the OpenRGB window open yourself, switch on
   SDK Server > Start Server in it instead.
3. Check: `.\lucy.ps1 room` prints which OpenRGB.exe Lucy finds, whether OpenRGB runs, whether its SDK port answers,
   then the devices, or the exact error. OpenRGB open with its server off: click SDK Server > Start Server in it (or
   close it and Lucy starts it headless). Not found: put the full path as `openrgb_exe` in `runtime\data\room.json`.
4. A device that misbehaves: switch it off in OpenRGB (Settings > Supported Devices), Lucy then never sees it.

What keeps it reliable: one connection that reconnects by itself, every call with a timeout (a hung OpenRGB never
freezes a reply), and before her first change she saves your lighting as the OpenRGB profile **"Lucy backup"**, so
"restore" (or "put my lights back") always works.

Her scenes live in `runtime\data\rgb_scenes.json` and are also saved as OpenRGB profiles with the same name. Scenes
named **focus**, **break** and **night** can follow what you are doing (the mood link, off by default): flow / steady
-> focus, a pause / winding down -> break, quiet hours -> night; at most every 10 minutes, never while a fullscreen
game runs (the game keeps its own lighting).

Settings, `runtime\data\room.json` (made on first use):

| key | default | meaning |
|---|---|---|
| `lights` | true | Lucy may control the lights |
| `openrgb_exe` | "" | path to OpenRGB.exe if it is not in a usual place |
| `max_brightness` | 100 | cap, 5-100 % |
| `allow_flashing` | false | strobe / flash modes (off for photosensitivity) |
| `mood_link` | false | her focus / break / night scenes follow what you do |
| `user_profile` | "" | your own profile for "restore" (empty = "Lucy backup") |

## Fans (FanControl)

Lucy never writes fan curves. She only **switches between profiles you made** in FanControl (a free fan app). A
profile with a quiet-sounding name (quiet, silent, eco, night, low) is refused while a fullscreen game runs or the
CPU is busy. The first switch in a chat asks for your OK (the safety layer), and every switch is logged.

Setup together (type `powershell` first):

1. Install: `winget install Rem0o.FanControl` (or the installer from getfancontrol.com).
2. Start FanControl. It finds your fans and temperature sensors (it may ask to install its own small driver; that is
   FanControl's normal setup, Lucy never loads a driver herself).
3. Make your curves (link each fan to a temperature), then **File > Save as** three times in its Configurations
   folder: `Quiet`, `Balanced`, `Performance` (any names work; Lucy lists what is there).
4. FanControl > Settings: start with Windows, start minimized.
5. Tell Lucy "switch the fans to Balanced". FanControl installed somewhere unusual: set `fancontrol_exe` in
   `runtime\data\room.json`.
