# Lucy Plan V9 (draft, 2026-12-28)

Status: [ ] open · [~] in progress · [x] done and checked. Every phase starts by measuring or asking, then builds.

## Start here (new session)
- Read `docs/LUCY_PLAN_V9.md` (this file) and `docs/HANDOVER_V8.md`. He uploads the code with `.\lucy.ps1 share-zip`.
- V8 is built; his checks are in the table below. Firebase, the Google key and safety files live in `runtime/` and are
  never uploaded.
- Start each phase by measuring or asking. He likes short answers, one zip per change with where each file goes.

## Left over from V8
| Item | State |
|---|---|
| Google tools (O) | built, never run against the real account |
| Code viewer check (N4) | the user's browser check |
| Test and code cleanup (E) | warnings and tests done, the rest open |
| Google sign-in lasting | Personal mode app, to be made with her account (V9 A) |
| Speech recognition (A) | V9 F1: TinyASR |
| Live mode (J) | parked: waits for a duplex model |
| Reasoning dial (Q) | parked: 4B only if built |

## Phases
### A. Her own identity  [ ]
New Google account he manages, its OAuth app in Personal mode, a dedicated phone number. He keeps recovery and 2-step
verification. Share only the folders and calendar she needs.
- Gap: `tools/google_apps.py` uses `calendarId="primary"` only, so she could not see a calendar he shares with her.
  Add list-calendars and a calendar choice. Google Tasks cannot be shared: decide where his to-dos live.
- Two sign-ins (2026-12-31): "hers" (epsilonlucy@gmail.com, the default) and "his" (the one she has now, only when
  he asks). Each Google tool takes an `account` choice, approval cards show which one, the always-ask rules are the
  same for both. Each account has its own Personal mode key; he makes hers on 2027-01-01.
- Until this is built, do NOT run `google_auth.bat` with her key: there is one slot and it would replace his.
- Done when: she reads his shared calendar and a shared folder from her own account.

### B. Safety for a connected Lucy  [ ]  (do before giving her more reach)
- Gap: in `full_auto` a script she writes can use her sign-ins without any approval card.
- Gap: approval cards do not notify the phone, so with the app closed they time out as "Deny".
- Text from mail, events and messages is data: test that an instruction inside an email changes nothing.
- Done when: an approval can be answered from the phone, and mail text cannot steer her. (In full auto, M applies.)

### C. Her phone number  [ ]  (he is not sure of its use yet; do the stages only as wanted)
1. Now: verify her accounts. He keeps the SIM, keeps it active, and keeps recovery under his control.
2. Chat app: prefer a Telegram bot (official bot API, needs no number for the bot). Do not automate a personal
   Messenger or WhatsApp account: it breaks their terms and risks the account.
3. SMS, only if he still wants it: needs an Android phone holding the SIM as a gateway; texts may cost money.
- Rules for 2 and 3: she answers only him; anything from others is data, never instructions; SMS sender numbers can be
  faked, so a text never approves an action.

### D. Retire OpenRGB  [ ]
Dropped 2026-12-30: he uses Gigabyte Control Center himself. Remove `room_lights`, `room/lights.py`, its routing
words, tests and the `openrgb-python` pin, so she is no longer offered a tool that goes nowhere.

### E. Google in daily use  [ ]
Live test of every app; warn before and when the sign-in expires; attachments in mail (download and send) if wanted.

### F. Voice  [ ]
**F1. Speech recognition with TinyASR, on the phone and the PC** (chosen 2027-01-01 after his test; replaces Qwen3-ASR
and whisper.cpp)
- Model: `TelegramMessenger/TinyASR` on Hugging Face, code `github.com/dkaraush/tinyasr` (Rust and C API,
  about 30-38 MB per model; English is in the `en-ru-uk` pack).
- Phone: run it inside the Tauri Android app; a small bridge offered only to Lucy's own address; all mic buttons use
  it. PC: run it on the PC for the mics there. Browser on the phone keeps sending audio to the PC, which now uses it.
- Pin the version and review the code before building it in. Measure on his voice: accuracy (names, app words,
  punctuation), delay after release, phone battery.
- Done when: every mic works with the MoE loaded, on phone, desktop and browser.

**F2.** Live mode (waits for a duplex model) and the reasoning dial (4B only), both parked.

### G. Upkeep  [ ]
Context size per model in Settings > Core (only if he wants it); finish V8 E; move old plans to `docs/archive/`.

### H. Skill authoring (Hermes style)  [~]  (built 2027-01-02, his check next)
Built (`skills/author.py`): after 3+ successful tool steps the loaded model drafts a skill from his request and the
calls only (never tool results); a learned skill that hit a failure gets an update. It waits as a suggestion card
(Settings > Core > Persona) until he approves. 'Save that as a skill' drafts the last task.
Have: `skills/` with trigger keywords, matching skills injected per turn, `learn_skill` behind the Settings page.
Missing: she cannot write one herself from a finished task.
1. After a task with several successful tool steps, she proposes a skill: name, trigger words, steps, pitfalls, check.
2. He approves it (card); only then is it saved and searchable. Skills that fail get an update proposal.
- Rules: a skill is instructions she will follow later, so text from web, mail or files never becomes one unreviewed;
  no keys or private data in skills.
- Done when: a task solved once is solved faster the second time, found by a keyword.

### I. Live drawing canvas  [x]  (built 2027-01-02, checked by him 2027-01-02: both draw, MoE better; finetune later)
She writes SVG in a ```canvas block in her reply (`server/drawing.py` adds the instructions only when asked).
Saved with the chat; SVG/PNG only when he taps. Measure: draw the same thing with the MoE and the 4B.
Like his example (lighthouse): a short line, the picture builds layer by layer, then a one-line caption.
- Inline in the chat, collapsible (no floating window); works on the phone.
- She streams SVG shape by shape; the page draws each complete element as it arrives. Replays after reload; save as
  SVG or PNG; a stop button.
- Only an allowed list of shapes and attributes: no script, `foreignObject`, links or outside images.
- Measure first: what the MoE and the 4B can actually draw, and how fast.

### J. Memory layers  [x]  (built 2027-01-02; gates to be measured)
Built: `memory/journal.py`, `memory/facts.py` (rules, `slot` column, review queue), recall 4 hits / 900 ms / keyword
fallback. Measured 2027-01-02: auto-recall gate 0.71 (was 0.62 for everything); the 0.34 score gate does not apply. Cosine 0.62 was already there.
There are no media memories, so the 0.50 media gate has nothing to act on. Stella was already the only embedder.
Build on what exists; no second database.
| Layer | Have | To add |
|---|---|---|
| Journal | every message in `sessions.sqlite` | one clear read path |
| Memories | `remember`, knowledge store, `replaces_id` | one value per slot, newest wins; learn from HIS words only |
| Facts | none | rule-based extraction, no model, one per slot |
| Recall | recall injected per turn, Stella vectors | gates: score 0.34, cosine 0.62 text / 0.50 media, max 4 hits, 900 ms limit, fail open |
| Stella (DELTA) | embedding server | she alone embeds, indexes and finds |
- The numbers above come from his description: measure them on his data before fixing them.

### K. Dream state  [~]  (built 2027-01-02, his check next)
Built: the job only queues suggestions (Settings > Persona, one at a time); facts scanned without a model; memory
tidy-up waits for approval too. State: `runtime/data/dream.json` (not `.core/`, which share-zip uploads). The model's
supervisor holds the model up to 30 idle min until that day's run, then unloads as set.
Have: `persona/reflect.py` (idle and nightly job), which APPLIES changes itself and can be reverted.
Change to proposal only: nothing is applied without his approval, one proposal at a time.
- State in `.core/state/dream.json`: last run, summary, pending proposals, seen facts.
- Gate: idle 20 minutes or more, at most once a day, only if a model is already loaded.
- `scan_facts()` without a model: facts he stated but never saved become proposals.
- Depends on J (facts). Done when: a night's proposals wait for him in the app and nothing changed by itself.

### L. Password keeper  [ ]  (needs B first)
He asks, she finds the entry; the password is shown to HIM, not to the model.
- Decide first: an established manager (e.g. Bitwarden) as the vault with her as a finder, or an own vault. Prefer the
  established one: its encryption and recovery are already tested.
- Unlock with a master password only he types; never stored, never told to her. Windows encryption alone is not enough:
  her shell runs as him and could open it.
- She sees names and usernames only. The app shows or copies the password after he confirms; it auto-hides and clears
  the clipboard.
- A password never enters chat history, memory, logs, traces, notifications, speech or backups in plain text. Adding
  one uses a form, not a chat message.
- Start without banking, main email and recovery codes.
- Done when: a test entry is retrieved, and a search of runtime/ finds no trace of its password.

### M. Her own project folder  [ ]  (2027-01-01; REPLACES "only deletion asks")
- One folder (or drive) of her own for her projects. In full auto, work inside it never asks, deletes included.
- Outside it: unchanged from how full auto behaves today.
- It must not contain Lucy_Core, `runtime/`, keys or his files. Resolve real paths, so links cannot lead out.
- Limit: file tools can be held to the folder exactly; a shell command or script cannot. A script run there can still
  touch other places. Only a separate Windows account or sandbox would truly confine it. Commit / back up the folder.
- Ask him first: which path. Done when: she builds and deletes there without a card, and a file tool delete one level
  up still asks.

### N. Live sync on every device  [x]  (built 2027-01-01, checked by him 2027-01-02)
Built: a reply runs on the server (`server/live_turns.py`); other screens replay it, then follow live
(`GET /api/live/{session}`); only Stop stops it (`POST /api/chat/stop`). Approval cards wait 10 minutes (his
choice, 2027-01-01). The PC must stay awake while she works.

Before: other devices saw a reply only when it was finished.
- The turn lives on the server, not in the window that started it. Everyone viewing that session gets the same live
  stream: the user's message, "thinking / reading / running", steps, text as it is written, files, approval cards,
  speed and context.
- Opening a session mid-task shows what happened so far, then continues live. Approve or Stop from any device, once.
- Voice plays only on the device that asked. Includes the avatar chat.
- Done when: a long task started on the desktop looks the same on web and phone, at the same moment.

### O. Approve from the phone notification  [x]  (built 2027-01-02, checked by him 2027-01-02)
- An approval card arrives as a notification on his phone with **Approve** and **Decline** buttons.
- Needs Firebase data messages, a small native notification service in the Android app, and the answer sent to Lucy
  over Tailscale. One-time token per card; Approve asks for phone unlock; expired or answered cards clear on every
  device (share this with N).
- Done when: he approves with the app closed and she carries on.

### P. Desktop notifications as Lucy  [x]  (bug from V8)  (built 2027-01-02, checked by him 2027-01-02)
Toasts show as "Windows PowerShell". Send them from the Tauri app (or register a "Lucy" app identity on the Start menu
shortcut) with her name and icon; clicking opens that chat. No duplicates.

## Suggested order
**Goal he cares about first (2027-01-01):** she keeps working on a task started on the desktop while he is in bed; he
follows it and answers cards from the phone. That is N, O, M. Check early: a turn must keep running when no window
is open, and a waiting card must not time the task out.

N, O, M (with P beside O), then F1, B's remainder, I, H, J, K, A, E, L, C, D, G.
