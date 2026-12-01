# Lucy Avatar

Click **Video** (next to Voice) and Lucy appears in a window inside the page: the Live2D model, idle, blinking,
breathing, eyes following your cursor, and her mouth moving with her voice. Opening it switches voice mode on;
closing it (X, Esc, or a click outside) switches the avatar and voice mode off. It works on the PC, in the desktop
app and on the phone (her voice then plays on the phone too, so the lips match what you hear).

Under the hood: `lucy_avatar/` is the Live2D Bridge (Rust, Cubism 5) built into Lucy Core. Lucy starts it without a
window on port 47825 and shows its renderer page through her own address (`/avatar/`), behind your sign-in.
Your standalone desktop widget is separate and keeps working (give it port 47830; see docs/PORTS.md).

## One-time setup (PowerShell, in the Lucy_Core folder)

1. The WebSocket package (the avatar page talks to the bridge through Lucy):
   `.\.venv\Scripts\python.exe -m pip install websockets`
2. The model (copied once; it stays on your PC, never in git or a zip):
   `.\lucy.ps1 avatar model "C:\path\to\2wintails_Customisable_ver_1.3\2wintails_Customisable_ver_1.3"`
   (the folder that holds `2wintails_Customisable_ver_1.3.model3.json`)
3. Build it (needs Node.js 18+ and Rust with the MSVC toolchain, the same as the standalone bridge):
   `.\lucy.ps1 avatar build`
   This fetches Live2D's Cubism 5 Core and Framework (running it means you accept Live2D's licences) and runs
   `cargo build --release`. Run it again whenever an update changes `lucy_avatar\`.
4. Check: `.\lucy.ps1 avatar status` (or `.\lucy.ps1 doctor`, line "Lucy Avatar"). Restart Lucy, click Video.

## Settings and files

| File | What |
|---|---|
| `runtime\avatar\bridge.toml` | idle behaviour, lip-sync and resting-face settings (Lucy keeps the port / embedded / model lines) |
| `runtime\avatar\bridge.log` | the avatar's log: first place to look when she does not show |
| `runtime\avatar\state.json` | remembered toggles and saved parameters (delete it to reset) |
| `lucy_avatar\models\` | the model folder (another model: copy it in; set LUCY_AVATAR_MODEL to pick one) |

The lip sync reads the voice that is playing in the page: `LIP.gain` / `LIP.gate` in `ui/chat.js` (7.0 / 0.01, the
bridge's defaults) decide how far her mouth opens.

## Troubleshooting

- "lucy_avatar is not built" / "the Live2D Cubism files are missing": step 3.
- "no model": step 2.
- She shows but the status stays on "Loading her model...": `runtime\avatar\bridge.log`, and F12 in the page.
- Black or empty frame on the phone: the 4096 textures are heavy for some phones; a 2048 texture set helps.
- No mouth movement: voice must play in the page (it does automatically while the avatar is open); check that
  the voice server runs (Voice switch on).

## Talking to her: the mini chat

The Avatar window has a small chat on her right (below her on a phone). It is temporary: its session
(`avatar-tmp-...`) is never listed in the sidebar, gets no title, and is deleted when you close the window (and at
Lucy's start, if a browser was closed with it open). Her replies speak, move her lips and change her face. Things she
saves on purpose (memories, files) stay, like in any chat. A microphone here is planned together with a "live" mode.

## Her face while she talks (phase 2)

While the avatar is open Lucy is told she can be seen, and she shows feelings with short tags in her replies:
`[emotion:happy]`, `[gesture:nod]` (emotions: neutral happy joy laugh sad cry angry surprised shy love dizzy playful
pout smug thinking; gestures: nod shake tilt bounce jump think lookaway wave). The tags are never shown and never
spoken; each one fires when the words after it are actually heard. Lucy 4B is told to be livelier (most replies
can carry one), Lucy 12B to use them when the moment has a feeling in it; the 12B's emotions are a little softer.

For what tags cannot do she has the `avatar_act` tool (only while the avatar is open): an expression that stays on
(Crying, Blush, Heart Eyes, Gaming Toggle, Waving Toggle ...), an emotion held longer, looking somewhere, back to
normal. You can switch it to Ask / Off like any tool (Settings > Safety > Tools).

On her own: a thinking face while she works, she looks at you while you talk into the mic, and she reacts when you
click her head or body. At the bottom of the window: eyes follow the mouse, looks around, idle motion.

The renderer page changed (click hook): after this update run `.\lucy.ps1 avatar build` once more.
