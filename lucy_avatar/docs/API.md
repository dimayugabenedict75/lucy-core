# Live2D Bridge API

Base URL: `http://127.0.0.1:8092`. JSON in, JSON out (`{"ok": true, ...}` or `{"ok": false, "error": "..."}`).
If `api_token` is set in the config, send `X-API-Key: <token>` (or `Authorization: Bearer <token>`).
Requests from web pages (a foreign `Origin` header) and non-loopback `Host` names are refused.

Names are matched loosely: `"angry"` finds `Toggle - Angry.exp3.json`, `"heart"` finds `Toggle - Heart Eyes`.

## Two kinds of parameters

- **Input parameters** are VTube Studio's "tracking" values (`FaceAngleX`, `MouthOpen`, `EyeOpenLeft`, `MouthSmile`, ...).
  The model's `.vtube.json` maps them to Live2D parameters, with ranges and smoothing, exactly like VTS.
  Use these for natural movement.
- **Live2D parameters** are the model's own ids (`ParamAngleX`, `ParamBlush`, `ParamHairHue`, ...). Setting them
  directly overrides everything else. Use `persist: true` to save customisation (hair colour etc.) for good.

## Endpoints

| Method | Path | Body / notes |
|---|---|---|
| GET | `/api/status` | model, renderer state, fps, window, current emotion |
| GET | `/api/model` | package info (expressions, motions, hotkeys, mappings, counts) |
| POST | `/api/model/load` | `{"path": "C:\\Models\\Foo"}` folder, .model3.json or .vtube.json |
| POST | `/api/model/reload` | |
| GET | `/api/models` | sub-folders of `models_dir` |
| GET | `/api/parameters` | all Live2D parameters with value, min, max, default, display name |
| POST | `/api/parameters` | `{"values": {"ParamBlush": 5}, "weight": 1, "fade_ms": 300, "duration_ms": 0, "persist": false}` (duration 0 = hold) |
| POST | `/api/parameters/clear` | `{"persisted": false, "fade_ms": 300}` |
| GET | `/api/inputs` | input parameters with live value and neutral default |
| POST | `/api/inputs` | `{"values": {"FaceAngleX": 15}, "mode": "set"\|"add", "weight": 1, "duration_ms": 0}` |
| POST | `/api/inputs/clear` | drop all injected input values |
| POST | `/api/inputs/custom` | `{"name": "MyParam", "min": 0, "max": 1, "default": 0}` (map it with `/api/mappings`) |
| DELETE | `/api/inputs/custom/{name}` | |
| GET | `/api/mappings` | effective mappings + your custom ones |
| POST | `/api/mappings` | `{"input": "MyParam", "output": "ParamTailUp", "in_min": 0, "in_max": 1, "out_min": 0, "out_max": 30, "smoothing": 10}` replaces the mapping for that output |
| DELETE | `/api/mappings/{output}` | back to the model's own mapping |
| GET | `/api/expressions` | list with `active` |
| POST | `/api/expressions/{name}/activate` \| `deactivate` \| `toggle` | optional `{"fade_ms": 250}`; several can be active (stacked like VTS) |
| POST | `/api/expressions/clear` | |
| GET | `/api/hotkeys` | from the .vtube.json (or one per expression/motion) |
| POST | `/api/hotkeys/{id or name}/trigger` | ToggleExpression, TriggerAnimation, RemoveAllExpressions, ReloadModel |
| GET | `/api/emotions` | built-in + config emotions |
| POST | `/api/emotion` | `{"name": "happy", "intensity": 1, "duration_ms": 0, "fade_ms": 300}`; emotions crossfade and do not touch toggled expressions |
| POST | `/api/emotion/clear` | back to neutral |
| GET | `/api/motions` | |
| POST | `/api/motions/play` | `{"name": "Idle", "priority": "idle"\|"normal"\|"force", "loop": false}` |
| POST | `/api/motions/stop` | |
| POST | `/api/look` | `{"mode": "cursor"\|"point"\|"center"\|"off", "x": -1..1, "y": -1..1}` (x right, y up) |
| POST | `/api/head` | `{"x": 15, "y": 0, "z": 0, "duration_ms": 0, "fade_ms": 300}` degrees added to the head, x = viewer's right |
| POST | `/api/head/clear` | |
| GET | `/api/gestures` | nod, shake, tilt, bounce, jump, think, lookaway, wave |
| POST | `/api/gesture` | `{"name": "nod", "intensity": 1, "duration_ms": 0}` |
| POST | `/api/blink` | one blink now |
| GET/POST | `/api/idle` | `{"auto_blink", "breathing", "sway", "follow_cursor", "look_around", "play_idle_motion"}` (partial updates) |
| GET/POST | `/api/move` | model inside the window, VTS style: `{"x": -1..1, "y": -1..1, "rotation": deg, "size": -100..100, "time_ms": 500, "relative": false}` |
| GET/POST | `/api/window` | `{"x", "y", "width", "height", "always_on_top", "visible", "click_through": "off"\|"smart"\|"full", "reset": true}` (physical px) |
| POST | `/api/lipsync` | `{"value": 0..1, "duration_ms": 0}` manual mouth (0 = stop) |
| POST | `/api/lipsync/audio` | raw audio bytes (wav/mp3/ogg...), optional `?volume=0.8`; or JSON `{"path": "C:\\a.wav"}`. Plays it and moves the mouth. Returns `{id, duration}` |
| POST | `/api/lipsync/visemes` | `{"frames": [{"t": 0.0, "open": 0.2, "smile": 0.5}, ...], "audio_id": "<id from /audio>"}` timed mouth shapes, optional audio |
| POST | `/api/lipsync/stop` | |
| POST | `/api/lipsync/mic` | `{"enabled": true}` mouth follows the microphone |
| GET/POST | `/api/physics` | `{"enabled": true, "wind": 0.0}` |
| POST | `/api/tint` | `{"r": 1, "g": 0.8, "b": 0.8, "a": 1}` (0..1 or 0..255) or `{"reset": true}`; whole model. Add `"meshes": ["ArtMesh12"]` and/or `"contains": ["hair"]` to tint only those art meshes (returns `matched`) |
| GET | `/api/artmeshes` | art mesh ids |
| POST | `/api/reset` | clear injected inputs, overrides, emotion, head, gestures, audio (keeps toggles and persisted values) |
| POST | `/api/quit` | close the widget |
| WS | `/ws/events` | push events: `model_loaded`, `click` (`region`: head/body), `speak_start`, `speak_end`, `emotion`, `emotion_end`, `expression`, `hotkey`, `gesture`, `motion_start`, `motion_end` |

## Examples (PowerShell)

```powershell
$u = "http://127.0.0.1:8092"
irm "$u/api/emotion" -Method Post -ContentType application/json -Body '{"name":"happy","duration_ms":3000}'
irm "$u/api/expressions/heart/toggle" -Method Post
irm "$u/api/gesture" -Method Post -ContentType application/json -Body '{"name":"nod"}'
irm "$u/api/lipsync/audio" -Method Post -ContentType audio/wav -InFile C:\temp\hello.wav
irm "$u/api/parameters" -Method Post -ContentType application/json -Body '{"values":{"ParamHairHue":12},"persist":true}'
```

## VTube Studio API (port 8001)

Speaks the VTube Studio Public API JSON format, so VTS plugins and libraries work. A plugin asks for a token, you get a
Yes/No popup (or set `vts_auto_approve = true`), tokens are remembered.

Supported: `APIStateRequest`, `AuthenticationTokenRequest`, `AuthenticationRequest`, `StatisticsRequest`,
`VTSFolderInfoRequest`, `CurrentModelRequest`, `AvailableModelsRequest`, `ModelLoadRequest`, `MoveModelRequest`,
`HotkeysInCurrentModelRequest`, `HotkeyTriggerRequest`, `ExpressionStateRequest`, `ExpressionActivationRequest`,
`InputParameterListRequest`, `ParameterValueRequest`, `Live2DParameterListRequest`, `ParameterCreationRequest`,
`ParameterDeletionRequest`, `InjectParameterDataRequest` (values expire after 1 s like VTS), `FaceFoundRequest`,
`ArtMeshListRequest`, `ColorTintRequest` (tintAll, nameExact, nameContains, artMeshNumber), `GetCurrentModelPhysicsRequest`, `SetCurrentModelPhysicsRequest` (wind only).

Not supported: events subscription, items, scenes/backgrounds, NDI, art mesh tags and selection, physics strength,
Twitch triggers, hand gestures, webcam/iPhone tracking itself.
