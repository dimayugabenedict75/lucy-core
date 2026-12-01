# Live2D Bridge: user and LLM guide

Live2D Bridge is a small always-on-top window that shows your Live2D model, plus a local "remote control" for it.
You (or your local LLM, or Lucy) send simple HTTP requests to make her change expression, move her head, gesture,
look somewhere, or talk with a moving mouth.

- REST API: `http://127.0.0.1:8092` (this guide)
- VTube Studio compatible API: `ws://127.0.0.1:8001` (for existing VTS plugins and tools)
- Event stream: `ws://127.0.0.1:8092/ws/events` (clicks, speech start/end, ...)

Everything is local to your PC. Nothing is sent anywhere.

> **Arch Linux:** everything here works the same. Paths become `~/.config/live2d-bridge/...` and the binary is
> `live2d-bridge` (no `.exe`). Install, window rules and the few differences are in **docs/LINUX.md**.

---

## 1. Daily use

### Start and stop

```powershell
cd C:\Users\dimay\Lucy\live2d-bridge
.\target\release\live2d-bridge.exe
```

- **Stop:** right-click the tray icon (near the clock, maybe under `^`) → **Quit**. Or `POST /api/quit`.
- **Start with Windows:** Win+R → `shell:startup` → put a shortcut to the exe there.
- Only one copy can run at a time (port 8092). "Port is busy" means it's already running.

### Mouse controls

| Action | What it does |
|---|---|
| Drag the model | Moves the window |
| Ctrl + drag | Moves the model inside the window |
| Mouse wheel on the model | Makes her bigger or smaller |
| Click on the model | Sends a `click` event (head or body) to `/ws/events` |

### Tray menu

Visible, Always on top, Click-through empty areas, Click-through everything, Reset position and size,
Reload model, Open devtools (needs `devtools = true`), Quit.

"Click-through everything" makes the window ignore the mouse completely. Turn it off from the tray.

### Files

| File | What it is |
|---|---|
| `%APPDATA%\Live2DBridge\bridge.toml` | Your settings (edit with `notepad $env:APPDATA\Live2DBridge\bridge.toml`, then restart) |
| `%APPDATA%\Live2DBridge\bridge.log` | Log. First place to look when something is wrong |
| `%APPDATA%\Live2DBridge\state.json` | Remembered window position, toggled expressions, saved parameters, VTS tokens. Delete it to reset |

---

## 2. Settings (`bridge.toml`)

```toml
model_path = 'C:\Users\dimay\Lucy\2wintails_Customisable_ver_1.3\2wintails_Customisable_ver_1.3'
models_dir = ""          # optional folder of model folders (for /api/models)

bind = "127.0.0.1"
port = 8092
vts_port = 8001          # 0 = VTS-compatible API off (also off automatically if VTube Studio is running)
api_token = ""           # set this to require  X-API-Key: <token>  on every API call
vts_auto_approve = false # true = VTS plugins connect without the Yes/No popup

[window]
width = 450
height = 750
always_on_top = true
click_through = "smart"  # off | smart (clicks pass through empty areas) | full
show_in_taskbar = false
devtools = false

[idle]
auto_blink = true
breathing = true
sway = 0.3               # gentle idle head movement, 0 = off
follow_cursor = true     # eyes and head follow your mouse anywhere on screen
look_around = true       # random glances when the mouse is idle
play_idle_motion = true  # her idle motion (tail wag, waving arm, tears all depend on it)

[lipsync]
inputs = [["MouthOpen", 1.0]]  # which input the voice drives
gain = 7.0                     # louder = mouth opens more
gate = 0.01                    # ignore very quiet audio
attack = 0.6                   # how fast the mouth opens (0..1)
release = 0.25                 # how fast it closes (0..1)
volume = 1.0

[input_defaults]               # her resting face
# MouthSmile = 0.3             # higher = smilier mouth, but eyes squint more
# EyeOpenLeft = 0.6            # higher = wider eyes (about 0.57 is normal for her)
# EyeOpenRight = 0.6

# Your own emotions (added to the built-in ones, see section 5)
# [emotions.sleepy]
# expressions = []
# inputs = { EyeOpenLeft = 0.25, EyeOpenRight = 0.25 }
# gesture = "tilt"
```

Keep `model_path` in single quotes so the backslashes work.

---

## 3. API basics

- Base URL: `http://127.0.0.1:8092`
- Send JSON with `Content-Type: application/json`. Replies are JSON: `{"ok": true, ...}` or `{"ok": false, "error": "..."}`.
- If you set `api_token`, add the header `X-API-Key: <token>` to every call.
- Names are matched loosely: `angry`, `Angry` and `Toggle - Angry` all find the same expression.
- Paths in JSON: use forward slashes (`C:/Users/...`) or double backslashes (`C:\\Users\\...`).
- Requests from web pages are refused. Scripts and programs on your PC are fine.

### Calling it

PowerShell:
```powershell
irm http://127.0.0.1:8092/api/emotion -Method Post -ContentType application/json -Body '{"name":"happy","duration_ms":3000}'
```

curl (Command Prompt or Git Bash):
```bash
curl -X POST http://127.0.0.1:8092/api/emotion -H "Content-Type: application/json" -d "{\"name\":\"happy\",\"duration_ms\":3000}"
```

Python (no extra packages; this is `examples/widget_client.py` in the project):
```python
from widget_client import Widget
w = Widget()                 # Widget(token="...") if api_token is set
w.emotion("happy", duration_ms=3000)
w.expression("heart", "toggle")
w.gesture("nod")
w.speak_wav(open("reply.wav", "rb").read())
```

---

## 4. Endpoint reference

### Status and model

| Method | Path | Body / notes |
|---|---|---|
| GET | `/api/status` | Model name, `model_ready`, renderer connected, fps, window, current emotion |
| GET | `/api/model` | Everything the model has: expressions, motions, hotkeys, mappings, counts |
| POST | `/api/model/load` | `{"path": "C:/Models/Foo"}` (folder, `.model3.json` or `.vtube.json`) |
| POST | `/api/model/reload` | Reload the current model |
| GET | `/api/models` | Models found in `models_dir` |

### Expressions (toggles, like VTS hotkeys)

Several can be on at once, and they stay on (and are remembered) until you turn them off.

| Method | Path | Body / notes |
|---|---|---|
| GET | `/api/expressions` | List with `active: true/false` |
| POST | `/api/expressions/{name}/activate` | Turn on. Optional `{"fade_ms": 250}` |
| POST | `/api/expressions/{name}/deactivate` | Turn off |
| POST | `/api/expressions/{name}/toggle` | Flip |
| POST | `/api/expressions/clear` | Turn all off |

```powershell
irm "http://127.0.0.1:8092/api/expressions/heart eyes/activate" -Method Post
irm http://127.0.0.1:8092/api/expressions/clear -Method Post
```

### Emotions (best for an LLM)

An emotion is a ready-made combination of expression, face shape and an optional gesture. Emotions fade in,
crossfade into each other, and never touch your toggled expressions.

| Method | Path | Body / notes |
|---|---|---|
| GET | `/api/emotions` | All emotions and the current one |
| POST | `/api/emotion` | `{"name": "happy", "intensity": 1.0, "duration_ms": 3000, "fade_ms": 300}`. `duration_ms` 0 = stays until changed |
| POST | `/api/emotion/clear` | Back to neutral (same as name `neutral`) |

### Hotkeys (from her VTube Studio setup)

| Method | Path | Body / notes |
|---|---|---|
| GET | `/api/hotkeys` | Her VTS hotkeys with id, name, action |
| POST | `/api/hotkeys/{id or name}/trigger` | Runs it (toggle expression, play animation, remove all expressions) |

### Head, eyes, gestures, blink

| Method | Path | Body / notes |
|---|---|---|
| POST | `/api/look` | `{"mode": "point", "x": 0.5, "y": 0.2}`. x: -1 left … 1 right, y: -1 down … 1 up. Modes: `cursor` (follow mouse), `point`, `center`, `off` |
| POST | `/api/head` | `{"x": 15, "y": 0, "z": 0, "duration_ms": 2000, "fade_ms": 300}` degrees. x = turn (+ viewer's right), y = up/down, z = tilt. `duration_ms` 0 = hold |
| POST | `/api/head/clear` | Release the head |
| GET | `/api/gestures` | `nod`, `shake`, `tilt`, `bounce`, `jump`, `think`, `lookaway`, `wave` |
| POST | `/api/gesture` | `{"name": "nod", "intensity": 1.0, "duration_ms": 0}` (0 = default length) |
| POST | `/api/blink` | One blink now |
| GET / POST | `/api/idle` | `{"auto_blink": true, "breathing": true, "sway": 0.3, "follow_cursor": true, "look_around": true, "play_idle_motion": true}` (send only what you change) |

### Talking (lip sync)

| Method | Path | Body / notes |
|---|---|---|
| POST | `/api/lipsync/audio` | Raw audio bytes (wav, mp3, ogg…) as the body with any audio Content-Type. Optional `?volume=0.8`. Plays it in the widget and moves the mouth. Returns `{"id", "duration"}` |
| POST | `/api/lipsync/audio` | Or JSON `{"path": "C:/temp/reply.wav", "volume": 1.0}` to play a local file |
| POST | `/api/lipsync/visemes` | `{"frames": [{"t": 0.0, "open": 0.0}, {"t": 0.12, "open": 0.8, "smile": 0.5}], "audio_id": "<id>"}` exact mouth timing from a TTS engine. `audio_id` (optional) replays audio uploaded earlier |
| POST | `/api/lipsync` | `{"value": 0.7, "duration_ms": 500}` set the mouth by hand (0 = stop) |
| POST | `/api/lipsync/stop` | Stop audio and mouth |
| POST | `/api/lipsync/mic` | `{"enabled": true}` mouth follows the microphone |

```powershell
irm http://127.0.0.1:8092/api/lipsync/audio -Method Post -ContentType audio/wav -InFile C:\temp\reply.wav
```

### Motions

| Method | Path | Body / notes |
|---|---|---|
| GET | `/api/motions` | Motion files (2wintails has only `Idle`) |
| POST | `/api/motions/play` | `{"name": "Idle", "priority": "normal", "loop": false}` priority: `idle`, `normal`, `force` |
| POST | `/api/motions/stop` | |

### Position, size, window

| Method | Path | Body / notes |
|---|---|---|
| GET / POST | `/api/move` | Model inside the window: `{"x": 0, "y": 0, "rotation": 0, "size": 0, "time_ms": 500, "relative": false}`. x/y -1…1, size -100…100 |
| GET / POST | `/api/window` | `{"x": 1400, "y": 300, "width": 450, "height": 750, "always_on_top": true, "visible": true, "click_through": "smart"}` (screen pixels), or `{"reset": true}` |

### Low-level parameters (advanced)

Two kinds:
- **Input parameters** are VTube Studio's tracking values (`FaceAngleX`, `MouthSmile`, `EyeOpenLeft`, `MouthOpen`…). Her `.vtube.json` maps them to the model, exactly like VTS. Best for natural movement.
- **Live2D parameters** are the model's own ids (`ParamBlush`, `ParamAngry`…). Setting them overrides everything.

| Method | Path | Body / notes |
|---|---|---|
| GET | `/api/inputs` | Input parameters with live value and resting value |
| POST | `/api/inputs` | `{"values": {"MouthSmile": 0.8}, "mode": "set", "weight": 1, "duration_ms": 0}` (`add` mode adds; 0 = hold) |
| POST | `/api/inputs/clear` | Drop all values you set |
| POST | `/api/inputs/custom` | `{"name": "MyParam", "min": 0, "max": 1, "default": 0}` create your own input |
| DELETE | `/api/inputs/custom/{name}` | |
| GET | `/api/mappings` | Input → Live2D mappings |
| POST | `/api/mappings` | `{"input": "MyParam", "output": "ParamBlush", "in_min": 0, "in_max": 1, "out_min": 0, "out_max": 10, "smoothing": 10}` |
| DELETE | `/api/mappings/{output}` | Back to the model's own mapping |
| GET | `/api/parameters` | Every Live2D parameter: id, display name, value, min, max, default |
| POST | `/api/parameters` | `{"values": {"ParamBlush": 5}, "weight": 1, "fade_ms": 300, "duration_ms": 0, "persist": false}` |
| POST | `/api/parameters/clear` | `{"persisted": false}` (`true` also removes saved values) |

`"persist": true` saves the value for good. Use it for her **customisation** sliders (hair, colours, accessories).
Find their ids with:
```powershell
(irm http://127.0.0.1:8092/api/parameters).parameters | ft id,name,value,min,max -AutoSize
```

### Physics, colour, misc

| Method | Path | Body / notes |
|---|---|---|
| GET / POST | `/api/physics` | `{"enabled": true, "wind": 0.5}` |
| POST | `/api/tint` | `{"r": 1, "g": 0.85, "b": 0.85, "a": 1}` whole model, `{"reset": true}` to undo. Add `"contains": ["hair"]` or `"meshes": ["ArtMesh12"]` to colour only those parts |
| GET | `/api/artmeshes` | Art mesh ids (for tint) |
| POST | `/api/reset` | Clears emotion, head, gestures, set inputs and parameters, audio. Keeps toggles and saved values |
| POST | `/api/quit` | Closes the widget |

### Events (`ws://127.0.0.1:8092/ws/events`)

Every message: `{"event": "...", "data": {...}, "ts": 1795790000000}`

| Event | Data |
|---|---|
| `click` | `{"x": -1..1, "y": -1..1, "region": "head" or "body"}` |
| `speak_start` / `speak_end` | `{"id", "duration"}` |
| `emotion` / `emotion_end` | `{"name", "intensity"}` |
| `expression` | `{"file", "active"}` |
| `gesture`, `hotkey`, `motion_start`, `motion_end`, `model_loaded` | |

Python (needs `pip install websockets`):
```python
import asyncio, json, websockets

async def main():
    async with websockets.connect("ws://127.0.0.1:8092/ws/events") as ws:
        async for msg in ws:
            e = json.loads(msg)
            if e["event"] == "click" and e["data"]["region"] == "head":
                print("headpat!")   # e.g. tell the LLM: "the user patted your head"

asyncio.run(main())
```

---

## 5. Her expressions and emotions (2wintails)

### Expression toggles

| Name to send | What it is |
|---|---|
| `angry` | Angry face |
| `blush` | Blush |
| `cheek puff` | Puffed cheeks (pout) |
| `crying` | Tears |
| `dizzy` | Dizzy eyes |
| `heart` | Heart eyes |
| `surprised` | Surprised |
| `tongue` | Tongue out |
| `xd` | XD eyes |
| `5head` | Big forehead (joke toggle) |
| `waving` | Waving arm |
| `gaming` | Gaming pose |
| `default arms` | Default arm pose |
| `tail up` / `tail down` | Tail position |
| `tail mode - slow wag` / `tail mode - faster wag` / `tail mode - tracked` | Tail wagging style |
| `hide body`, `hide neck and body`, `reverse body x`, `reverse body z`, `hide body and show pinning layer` | Layout helpers from VTS (mostly not needed) |

### Built-in emotions

| Emotion | Uses |
|---|---|
| `neutral` | Back to normal |
| `happy` | Smile |
| `joy` | Smile + bounce |
| `laugh` | XD eyes, open smile, bounce |
| `sad` | Low smile, sad brows |
| `cry` | Crying |
| `angry` | Angry |
| `surprised` | Surprised, wide eyes, small jump |
| `shy` | Blush, smile, looks away |
| `love` | Heart eyes, smile |
| `dizzy` | Dizzy eyes, head tilt |
| `playful` | Tongue out |
| `pout` | Cheek puff |
| `smug` | Smirk with half-closed eyes, tilt |
| `thinking` | Thinking pose (looks up, tilts) |

Add your own in `bridge.toml` under `[emotions.<name>]`.

---

## 6. Using it from your local LLM

There are two ways. Use tool calling if your model supports it well (Qwen, Llama 3.1+, Mistral, Gemma 3 with
llama.cpp `--jinja`). Use tags if it doesn't, or if you want zero extra latency.

### Option A: tags in the reply (works with any model)

Tell the model to put short tags in its reply. Your app strips them before showing the text or sending it to TTS,
and sends them to the widget.

System prompt addition:
```
You have an animated avatar. You can control it by adding tags anywhere in your reply:
  [emotion:NAME]   one of: neutral happy joy laugh sad cry angry surprised shy love dizzy playful pout smug thinking
  [gesture:NAME]   one of: nod shake tilt bounce jump think lookaway wave
  [look:left] [look:right] [look:up] [look:down] [look:user]
Use at most one emotion and one gesture per reply, and only when it fits. The tags are not spoken or shown.
```

Python handler:
```python
import re
from widget_client import Widget

w = Widget()
TAG = re.compile(r"\[(emotion|gesture|look):([a-z ]+)\]", re.I)
LOOK = {"left": (-0.8, 0), "right": (0.8, 0), "up": (0, 0.7), "down": (0, -0.6), "user": (0, 0)}

def handle_reply(text: str) -> str:
    for kind, value in TAG.findall(text):
        kind, value = kind.lower(), value.strip().lower()
        try:
            if kind == "emotion":
                w.emotion(value, duration_ms=6000)
            elif kind == "gesture":
                w.gesture(value)
            elif kind == "look" and value in LOOK:
                x, y = LOOK[value]
                w.look(x, y)   # holds until the next look; send mode "cursor" to follow the mouse again
        except Exception as e:
            print("avatar:", e)          # never let the avatar break the chat
    return TAG.sub("", text).strip()     # clean text for display and TTS
```

`look` holds until changed. To follow the mouse again: `w.look(mode="cursor")`, or `POST /api/look {"mode": "cursor"}`.

### Option B: tool calling

Tool definitions (OpenAI / llama.cpp format):
```json
[
  {"type": "function", "function": {
    "name": "avatar_emotion",
    "description": "Show an emotion on your avatar for a few seconds.",
    "parameters": {"type": "object", "properties": {
      "name": {"type": "string", "enum": ["neutral","happy","joy","laugh","sad","cry","angry","surprised","shy","love","dizzy","playful","pout","smug","thinking"]},
      "intensity": {"type": "number", "minimum": 0, "maximum": 1}
    }, "required": ["name"]}}},
  {"type": "function", "function": {
    "name": "avatar_gesture",
    "description": "Make your avatar do a short gesture.",
    "parameters": {"type": "object", "properties": {
      "name": {"type": "string", "enum": ["nod","shake","tilt","bounce","jump","think","lookaway","wave"]}
    }, "required": ["name"]}}},
  {"type": "function", "function": {
    "name": "avatar_toggle",
    "description": "Turn an avatar toggle on or off (e.g. heart eyes, blush, tail up, waving).",
    "parameters": {"type": "object", "properties": {
      "name": {"type": "string"},
      "on": {"type": "boolean"}
    }, "required": ["name", "on"]}}},
  {"type": "function", "function": {
    "name": "avatar_look",
    "description": "Make your avatar look somewhere. x: -1 left to 1 right, y: -1 down to 1 up.",
    "parameters": {"type": "object", "properties": {
      "x": {"type": "number"}, "y": {"type": "number"}
    }, "required": ["x", "y"]}}}
]
```

Dispatcher:
```python
def run_avatar_tool(name: str, args: dict) -> str:
    try:
        if name == "avatar_emotion":
            w.emotion(args["name"], intensity=args.get("intensity", 1.0), duration_ms=6000)
        elif name == "avatar_gesture":
            w.gesture(args["name"])
        elif name == "avatar_toggle":
            w.expression(args["name"], "activate" if args["on"] else "deactivate")
        elif name == "avatar_look":
            w.look(args["x"], args["y"])
        return "done"
    except Exception as e:
        return f"avatar error: {e}"
```

Tip: small models (4B) often call avatar tools instead of answering. If that happens, use Option A instead.

### Making her talk

The best mouth sync comes from playing the TTS audio **in the widget** instead of your own speakers:

```python
wav = my_tts(text)                 # bytes from your TTS server (e.g. Lucy's TTS on port 8091)
info = w.speak_wav(wav)            # plays it and moves the mouth
print("speaking for", info["duration"], "seconds")
```

If your TTS gives phoneme or word timings, send them with `/api/lipsync/visemes` for exact mouth shapes.
If you must play audio yourself, use `/api/lipsync/mic` (follows the microphone) or drive the mouth with
`/api/lipsync {"value": ...}`.

### A full turn, end to end

```python
reply = llm.chat(messages)              # 1. ask the LLM (with the tag prompt)
clean = handle_reply(reply)             # 2. emotions/gestures go to the avatar
print(clean)                            # 3. show the text
w.speak_wav(my_tts(clean))              # 4. she says it, mouth moving
```

### Lucy

Lucy already has an approval-gated tool system. The simplest hookup is Option A inside her reply post-processing,
plus `speak_wav` in her TTS step. If you add these as Lucy tools, put them in the low-risk tier: they only change
the avatar and cannot touch files or the network.

---

## 7. VTube Studio plugins

Tools that speak the VTS API (pyvts, vtubestudio-js, VBridger, many Twitch integrations) can connect to
`ws://127.0.0.1:8001`. The first time, a Yes/No popup asks you to allow the plugin.

Supported: authentication, model info and loading, move model, hotkeys, expression state and activation,
input/Live2D parameter lists and values, custom parameters, parameter injection (face tracking data), face found,
art mesh list, colour tint (all or by name), physics wind.

Not supported: event subscriptions, items, scenes, NDI, art mesh tags, physics strength, Twitch triggers.

If real VTube Studio is open, it already uses port 8001, so this part turns itself off. The REST API still works.

---

## 8. Troubleshooting

Start with the log:
```powershell
Get-Content $env:APPDATA\Live2DBridge\bridge.log -Tail 20
```

| Problem | Fix |
|---|---|
| `no .model3.json found` | `model_path` must be the folder that contains the `.model3.json` (for 2wintails, the inner folder) |
| `port 8092 is busy` | It's already running. Quit from the tray, or end `live2d-bridge.exe` in Task Manager |
| Window empty, no `renderer connected` in the log | Look for `page:` lines in the log. Then quit, end leftover `msedgewebview2.exe`, delete `target\release\live2d-bridge.exe.WebView2`, start again |
| `page: cubism: ...` lines | Engine warnings, often about masks. Send them for a fix |
| Her face looks wrong (doubled eyelids, red patches) | Clipping masks. Check you have the latest `engine.ts` (4 mask buffers) and rebuilt |
| Resting face too smiley or eyes too narrow | `[input_defaults]` in `bridge.toml` (`MouthSmile`, `EyeOpenLeft`, `EyeOpenRight`) |
| API says `Failed to parse ... invalid escape` | Use `/` in paths inside JSON, or `\\` |
| She's off-screen | Tray → Reset position and size |
| No sound or mouth when speaking | Check `volume`, and that `/api/lipsync/audio` returned a `duration` |

---

## 9. Rebuilding after changes

| You changed | Run |
|---|---|
| `renderer\src\engine.ts` | `cd renderer; npm run build; cd ..` then `cargo build --release` |
| `web\*` (renderer.js, index.html, boot.js) | `cargo build --release` |
| `src\*.rs` | `cargo build --release` |
| `bridge.toml` | Nothing, just restart the widget |

Quit the widget from the tray before rebuilding, otherwise Windows won't let cargo replace the exe.
If cargo says "Finished" instantly after a web file change, run `(Get-Item src\api.rs).LastWriteTime = Get-Date` and build again.
