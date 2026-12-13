# Lucy Core: user guide

The short version of how to run, use and look after Lucy. Details live in the other docs (linked below).

## Starting and stopping

- **Desktop app**: opens Lucy and signs you in by itself. Settings > Restart / Stop.
- **Without the app**: `start_lucy.ps1` (keeps Lucy running, restarts her after a crash or a Restart click). To start
  at log on, see `docs/NETWORK_AND_LOGIN.md`, "Start automatically".
- **Phone**: open the Tailscale address (use the `https` one for the mic), sign in once with your key, and the browser
  remembers you for 14 days. Settings > General > Signed-in devices lists every device; "Sign out" removes one.

## The two models

- **Lucy 4B**: chatty, human-like, good for conversation, reminders, quick questions and simple tools.
- **Lucy 12B**: the careful one for coding and multi-step work (reading code, editing files, running tests).
- Switch with the Lucy button in the input bar (dark Lucy = 4B, light Lucy = 12B; the sidebar logo shows which one
  is loaded) or in Settings > Model. When a game fills the graphics card while the 12B is loaded, Lucy switches to
  the 4B and back later (game mode); after a while without chatting both models unload by themselves.

## Long chats and honest answers (V7)

- **Long chats**: when a chat gets near the model's context limit, Lucy folds the oldest messages into one running
  summary. A line "Context compacted · N earlier messages summarized" shows where; click it to read the summary she now
  works from. The full messages stay in the database. If the model is busy, a short plain note is kept instead (marked).
- **Hardware questions** ("what GPU do I have?", "check my temps") are measured with the `hardware_info` tool: CPU, RAM,
  GPU, VRAM, drives, load, the GPU temperature as Task Manager shows it. What Windows does not report (CPU / RAM
  temperature) is said to be "not measured", never guessed.
- **Her own tools**: creating a new one always shows you an approval card (you approve, she builds; tests and
  probation as before).
- `.\lucy.ps1 speed --last 30` also shows "Honesty and narration": claims caught without a tool result, hardware
  answers sent back to measure, and how many words she says before her first tool call.

## Why, mood and checking (V7 F)

- **"Why did you do that?"**: she answers from the reason she gave AT THE TIME (the words she said right before the
  step). No recorded reason = she says so, instead of making one up.
- **Mood guess** (on): from your messages, the emotion stickers and emoji you send, "!!!", CAPS, short quick replies.
  It changes her tone and length only, never facts or advice. Settings > Thoughts: switch it off, reset it, see the
  current guess.
- **"That's wrong / outdated"**: she checks the source again, says which she trusts and why, and fixes or marks the
  memory (never silently).

## Maintenance (V7)

- `.\lucy.ps1 share-zip`: the code zip for Claude, source only (no `runtime\`, no secrets, no models).
- `.\lucy.ps1 doctor` also checks: message ids (database step 6), how much chat fits before compaction, OpenRGB /
  FanControl, awareness / thoughts / mood.
- Phone microphone: needs HTTPS, see `docs/PHONE_HTTPS.md` (Tailscale serve).

## Presence, screens and files (V7)

- **Time**: after a real gap (45+ minutes in a chat, hours since you last talked) she knows how long it was.
- **Room**: the lights / fan profile YOU chose colour her tone a little (cool blue = calm and focused). Her own mood
  scenes never feed back. Off: `"room_tone": false` in `runtime\data\room.json`; your own words for scenes:
  `"tone_map": {"gremlin": "mischievous"}`.
- **Stuck nudge**: 10+ minutes on one file, hopping to the browser and back: one short "need a quick look?" text
  (never in flow, gaming or away; `notice.stuck_minutes` in `.core/proactive.yaml`).
- **Every screen in sync**: a chat you create, rename, delete or write in shows up on the desktop app, the PC browser
  and the phone without a refresh (her reply appears there when it is finished). The small dot left of the status
  shows the sync (green = in sync). The desktop app also has **Reload page** in the tray menu and F5.
- **Drag and drop**: drop files anywhere on the window (folders are refused with a note); paste images with Ctrl+V.
- **Themes**: new **Luxury** (diamond facets, crystal buttons); **Oilslick** now flows over the whole background.

## Her side-thoughts and the PC's load (V7)

- **Settings > Thoughts**: short private notes simple rules make while you chat (a topic you keep returning to, a
  correction, a tool that keeps failing, something you declined). She sees the few that fit your next message as hints.
  Never spoken or exported; Forget one, Forget all, or Pause.
- **Heavy load** (a full-screen game, battery, other programs keeping the GPU busy): no new thoughts and shorter
  answers; facts and tool checks stay the same. Her own model does not count as load.

## Safety modes (Settings > Safety)

- **Ask for risky** (default): reading is free; changes on drive C:, risky commands and Lucy's own files ask first.
- **Full auto (only hard rules ask)**: everything runs by itself, shell commands included. Still asking: the risky list
  (registry, accounts, services, shutdown, download-and-run, recursive delete, force-push), changes to Lucy's own files
  and settings (also through the shell), deletes on a storage drive like E:, and anything copied from a web page or from
  what she saw on your screen. Wipe-the-disk commands and secrets are always refused. Every tool call is in the audit log
  (`runtime\logs\audit.jsonl`) with the model that made it.
- **Approval PIN**: if you set one (`.\lucy.ps1 pin set`), approving a request, changing the mode, resuming and sealing
  ask for it. Deny and Pause never do.
- **Seal**: if you change Lucy's safety files yourself, Lucy refuses tools until you seal (`seal.bat` or Settings >
  Safety > Seal). If you did NOT change anything and Lucy asks you to seal, something else did: do not seal, ask.
- After 10 deletes or moves in one reply Lucy stops and asks before changing more.

## Everyday commands (PowerShell, in the Lucy_Core folder)

| Command | What it does |
|---|---|
| `.\lucy.ps1 doctor` | checks the whole setup; every line says PASS, WARN or FAIL with a fix |
| `.\lucy.ps1 backup` | a backup right now (`.\lucy.ps1 backup list`, `backup restore latest`) |
| `.\lucy.ps1 secrets` | the encrypted store for the Google sign-in and connector tokens |
| `.\lucy.ps1 skills` | changes to skills and self-written tools since you last approved them |
| `.\lucy.ps1 db` / `db --fix` | database health / tidy up (fix: with Lucy stopped) |
| `.\lucy.ps1 disk` | what takes space in `runtime\` |
| `.\lucy.ps1 evals` | behaviour tests against the running Lucy (switch the model first) |
| `.\lucy.ps1 speed` | how long "Reading..." takes and why (prep, llama, cache, disk); paste the saved file to Claude |
| `.\lucy.ps1 test` | the full test suite (about 7 minutes) |
| `.\lucy.ps1 help` | everything else |

## Speed

- **Settings > Model > Reading speed**: Fast (default) reads long chats about 3x faster but needs more GPU memory;
  Compact uses less. If Fast does not fit, Lucy loads the model in Compact mode and says so in Settings.
- `.\lucy.ps1 speed` measures how long "Reading..." takes and why.

## Lucy notices (Settings > Awareness)

She can notice what you do on this PC (the app in front, how long, short pauses; never what you type) and speak at
natural breaks. **Lazy** (default): the model still sleeps when idle and she only speaks while it is awake;
**Proactive**: the model stays awake so she can speak first. The **Noticing** chip in the header pauses it with one
click. Details: `docs/AWARENESS.md`.

## Look and feel

- **Themes**: Settings > General > Theme: Circuit, Oilslick (both slowly animated), Glass, Soft light, Clean minimal
  dark. The choice is kept in Lucy, so the phone and the PC match (`docs/THEMES.md`).
- **Her avatar**: the Video button opens her Live2D avatar with voice on; Customize changes her outfit and colours,
  and each chat model has its own default look (`docs/AVATAR.md`). Phones get lighter textures automatically.

## Looking after her

- **Backups**: daily at 03:00 once the task is set up (`docs/BACKUP.md`). Restore needs Lucy stopped.
- **Health panel** (the heartbeat icon): servers, graphics memory, setup check, disk, model speed, tool success rates.
- **Alerts**: Lucy tells you in chat when a model fails, the disk runs low, backups stop, a database is damaged, the
  audit log was edited, safety files or skills changed.
- **Keys and secrets**: the API key is the `DEV_API_KEY` Windows setting (it does not rotate by itself; how to change
  it: `docs/NETWORK_AND_LOGIN.md`). Google sign-in and tokens: `docs/SECRETS.md`. Never paste keys into chats.
- **Sharing code**: use `tools\phase1_finish.ps1` (step 4) to make a clean zip; never share `runtime\`, `.venv\`,
  `google_client_secret.json`.

## More

`docs/NETWORK_AND_LOGIN.md` (sign-in, phone, PIN), `docs/SECRETS.md`, `docs/BACKUP.md`, `docs/TESTING.md`,
`docs/ARCHITECTURE.md` (how the code fits together), `CLAUDE.md` (rules for changing code),
`docs/HANDOVER_V6.md` and `docs/LUCY_PLAN_V6.md` (where things stand, what comes next).
