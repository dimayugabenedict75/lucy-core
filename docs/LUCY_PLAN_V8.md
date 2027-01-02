# Lucy Core: plan V8 (drafted 2026-12-16, reorganised 2026-12-18)

Read `HANDOVER_V8.md` first, then this plan, then `CLAUDE.md`. History: `LUCY_PLAN_V7.md`.
Two sessions share this plan: **Opus** (hard work) and **Sonnet** (well-defined work, cheaper). Find your part below.

**V8 scope, the user's words:** ASR; the mic on the phone's browser; Electron out and Tauri in; Lucy Avatar chats that
are saved; voice input for Lucy Avatar; live mode (research, then apply); choosing mics and cameras in Settings; RGB
through OpenRGB; Redragon keyboard and mouse (RGB, DPI, modes) if realistic; Tailscale built into the harness;
n-gram speed-up; desktop notifications, the mobile app and mobile notifications **last**.

**Done since the handover (don't redo):** themes were finished (the three new ones are saved, previewed and sorted:
animated, still, seasonal). The duplicate-tool tests in `test_selfdev.py` were fixed. Confirm with `.\lucy.ps1 test`.

## Phase order (A to P is the order of work, most important first)

| ID | Phase | Who | Size | Why here | Status |
|---|---|---|---|---|---|
| A | Hearing: ASR and mics | Opus | M | the user's first focus; voice everything else depends on it | [ ] |
| B | Lucy Link: Tailscale managed by Lucy | Sonnet | S | makes the phone mic and phone use easy | [x] 2026-12-20 (the user: Phone link works, the mic works on the phone after the steps) |
| C | Room RGB fixes | Opus | M | daily annoyance; the headless OpenRGB start already failed once | [~] 2026-12-25: library 0.3.8 + profile names fixed; the MoE changes lights and made a Red profile; restore and the 12B/4B check not confirmed |
| D | Stability: plan trap + migration 6 | Opus | S | a live bug; the migration must come before G | [~] 2026-12-25: D2 done (2770 messages have permanent ids); D1 guard built, no trace to compare |
| E | Housekeeping and test health | Sonnet | S | keeps the base trustworthy before big changes | [~] 2026-12-19, zip E-baseline (E1 done; E2 partly: see log) |
| F | Tauri replaces Electron | Opus (F1-F2), Sonnet (F3) | L | biggest platform change; later phases test in it | [~] 2026-12-25, zip F-tauri: F1 + tray, window size, drag-drop built; waiting for the user's Windows build and checklist |
| G | Lucy Avatar: saved chats + voice | Opus | M | uses A and F | [ ] |
| H | Devices: mic, speaker, camera (a section in General) | Sonnet | S | needed by J | [x] 2026-12-20 (the user: webcam and phone camera turn on, all microphones listed, sound plays only on the chosen speaker; "Show her" and the vision answer were not mentioned) |
| I | Engine speed: llama.cpp + n-gram | Sonnet | S | measure first; helps J | [ ] handed to Opus on the user's request (escalation queue, 2026-12-20); baseline recorded in the log |
| M | MoE model in the 12B slot (bonus, added by the user 2026-12-21) | Sonnet (+ 2 Opus items) | S | replaces the 12B; no 3rd logo | [~] 2026-12-21, zip M-moe-slot (built and tested here; waiting for your first start) |
| J | Live mode (hands-free) | Opus | L | needs A, H, I | [ ] |
| L | Own tailnet node (optional) | Opus | M | only if B leaves a real annoyance | [ ] |
| M | Desktop notifications | Sonnet | S | needs F; near the end by request | [ ] |
| N | Settings and UI overhaul | Sonnet | M | fewer tabs, working fonts, theme previews, attachment tray, code viewer (N4, added 2026-12-20) | [~] N1-N3 done and checked by the user; N4 built 2026-12-20, zip N4-code-viewer, waiting for your browser check |
| O | Google integration (full account) | Opus (O1-O3), Sonnet (O4) | L | Lucy gets your Google account; needs the new keys | [ ] |
| P | Mobile app + mobile notifications | Opus | L | last by request | [ ] |

Opus: A, C, D, F (F1-F2), G, J, L, O (O1-O3), P. Sonnet: B, E, F (F3 only), H, I, M, N, O (O4 only). The user may reorder; keep the letters as ids.

**Marking progress (every session does this at the end of its work, in the same zip as the code):**
`[ ]` not started, `[~]` started or partly done (say what is left in the log), `[x]` done and checked by the user,
`[!]` blocked (say by what). Write the date and zip name after the mark, for example `[x] 2026-12-20, zip E-done`.
Only mark `[x]` after the phase's "Done when" is true and `.\lucy.ps1 test` passes; things only the user can check
(phone, Windows, hardware) stay `[~]` until the user confirms.

**Opus is unavailable until about 2027-01-01.** Until then Sonnet works the phases marked "Can start now" below, in the
order E, B, N, H, I. Anything that needs Opus goes in the escalation queue instead of being guessed at.

## Escalation queue for Opus (Sonnet adds items here; Opus clears them first)

| Date | Phase | What is needed and why | Status |
|---|---|---|---|
| 2026-12-21 | M | **Per-model context length** (Opus): `context_length` is one global number; the MoE (about 9 GB at 64k with Compact and a quantized cache) and the 12B / 4B may want different ones. Touches `llm_manager.py` state and the memory planner key. | open |
| 2026-12-21 | M | **`Epsilon-a4b-26b-dspark-Q8_0.gguf` (385 MB, left unused by `moe on`)**: the user has not said what it is (a speculative-decoding draft model?). If it is, using it belongs to the engine-speed phase I (llama.cpp flags, n-gram / draft). | open |
| 2026-12-20 | N4 | **Review request (not blocking):** the preview sandbox for generated pages (`routes_preview.py` CSP: `sandbox allow-scripts allow-forms allow-modals` without same-origin, `connect-src 'none'`, four script CDNs allowed, in-memory store). Sonnet chose these limits because the plan did not; Opus is asked to confirm or tighten them (for example: no external scripts at all, or a per-page confirm before scripts run). | reviewed 2026-12-25: frame and header locks hold, self-navigation is blocked by the chat page's `frame-src`; remote images / fonts / styles can still carry data out. The user decides whether to block them |
| 2026-12-20 | I | **Engine speed (n-gram + llama.cpp update): the user asked for Opus to take all of Phase I.** Nothing was changed. The user does not have n-gram speed-up yet, so I0 is still to run (`.\\llama-server.exe --help | findstr "spec-type ngram-mod"` and the llama.cpp version); if `ngram-mod` is missing the update (V7-I7, keep the old folder) comes first. Pointers: llama.cpp is the WinGet one (`llm_manager.py` default `llama_server` path under `...ggml.llamacpp_Microsoft.Winget.Source_8wekyb3d8bbwe\\llama-server.exe`); a pinned build is chosen with `runtime/data/llama_exe.json` / `.\\lucy.ps1 llama use TAG`; launch flags are built in `llm_manager.py` (`-m`, `--mmproj`, `-ngl`, `-c`, flash-attn, KV types); `llm_stats.py` already records `gen_tps` / `prompt_tps` per call, `tools/measure_ttft.py` measures time to first word, `llama_check.py` / `tools/check_llama.py` exist. Baseline to beat is in the log of 2026-12-20. | open |

## What can start now, and what waits (checked against the dependencies)

| Phase | Who | Can start now? | Waits for / conflicts with |
|---|---|---|---|
| E Housekeeping | Sonnet | **Yes, first** (E2 baseline numbers must come before any model or llama.cpp change) | nothing |
| B Lucy Link | Sonnet | **Yes** | nothing; edits Settings and `micUnavailableReason()` in `chat.js` |
| N Settings and UI overhaul | Sonnet | **Yes, and sooner is better**: B and H then build straight into the new layout | big edits to `chat.js`; start before Opus's G and J, or start from their newest zip |
| H Devices | Sonnet | Yes (after N is cleaner) | the mic-start code that A, G and J also change |
| I Engine speed | Sonnet | Yes for I0-I1 (check version, measure); the llama.cpp update is the user's step, after E2 | nothing |
| F3 Electron removal | Sonnet | **No** | Opus Phase F1-F2 passed by the user |
| M Desktop notifications | Sonnet | **No** | Phase F (needs the Tauri shell) |
| O4 Google tools | Sonnet | **No** | Opus Phase O1-O3 (scopes, safety, sign-in) |

- Opus's A, C and D need nothing from Sonnet, so both sessions can start on the same day.
- Only B, H and I feed Opus phases (B makes phone use easy, H and I are needed by live mode J). The rest of
  Sonnet's list is independent: it is not just prep work.
- Suggested order for Sonnet: **E, B, N, H, I**, then F3, M and O4 when unblocked.

## How the two sessions work together (read this)

**Who gets what**
- Opus: design choices, security, the agent loop, data migrations, big refactors, reverse engineering, anything new
  and unclear. Sonnet: tasks where the plan names the files, the fix and the test.
- **Sonnet escalates.** Stop and write `ESCALATE TO OPUS: <why>` in the session log (then tell the user) if the work
  needs to touch: `agent_loop.py`, `netguard.py`, auth, safety rules, sealed files, a database migration on real data;
  or needs a design choice the plan does not make; or a test fails twice for a reason you cannot explain.
- Opus does not redo Sonnet's finished phases. Opus reads the log entry and the changed files only.

**One zip at a time**
- Each finished phase ends with one zip of the changed files. The user applies zips **in the order they were made**.
- Both sessions touch `ui/chat.js`. If two phases overlap, start the later session from the newer zip, never from
  an old one. Each phase lists **Touches** for this reason.
- Ask for `.\lucy.ps1 share-zip`, not the whole folder (`target\` and `node_modules\` add hundreds of MB).
- `lucy_avatar/` (Rust renderer) was not shared on purpose: expensive and fragile. Avatar chat and mic live in
  `ui/chat.js` and the server, so **V8 should not need it**. Ask before touching it.

**Every phase**
- Start with its **Measure / Questions** step; ask the user with tappable choices before building.
- "Confirmed" = read or run in the code on 2026-12-16/18 (Linux sandbox). "Suspected" = not proven.
- New server logic in new modules; routes need auth; every endless stream goes in the smoke test's SKIP list.
- Mic and camera: only when the user starts them, a visible sign, released on close; nothing saved unless asked.
- Each feature gets a test named after it. Say plainly what could not be checked (Windows, GPU, phone, Rust).
- Sealed files changed -> tell the user to run `seal.bat`.
- Old V7 ids (I5, I7, A2, G3, H2, H3) are written as **V7-I5** and so on so they do not clash with the letters here.

---

## Phases Q to S: from Lucy's own review of the harness (added 2026-12-23, the user's request; Opus)

Source: the user asked her what she does not like in this harness. Her first complaint (the locked persona) was
addressed on 2026-12-23: see the log entry below. The other three:

### Phase Q: the thinking-effort dial  [ ] parked by the user 2026-12-25 (if built: 4B only)
- Her words: the reasoning side runs alongside everything she thinks; she would turn it off first. The user turned
  reasoning off and asked her to check what stops her from doing that herself.
- Seen in the code on 2026-12-23: Reasoning is a setting the user controls (`server/llm_manager.py`); no tool in
  `src/lucy/tools/` changes it.
- Do: decide with the user whether she may change it herself (per turn or as a lasting default), then add a small
  tool. Find out first whether a change needs a model restart. Measure answer quality with it off on hard tasks.
- The big slot now runs Lucy MoE (the 12B was replaced), with its own reasoning-off setup (`reasoning_off_args` /
  `reasoning_off_request`, see `docs/MOE.md`). Build and test on the MoE, and keep the tool using those settings.
- Done when: she can change it in chat, the Settings screen shows the same value, and the user can override it.

### Phase R: the proactive noise  [~] 2026-12-25, waiting for the user
- Her words: greetings, check-ins and reminders push her to message first, often to nobody.
- Exists: `proactive_control` tool and `.core/proactive.yaml`.
- Do: ask which messages to keep (reminders the user set must stay), check what she can already turn down with
  `proactive_control`, then add what is missing (for example: no check-ins while the user is away).
- Done when: she can quieten greetings and check-ins herself and reminders still arrive.

### Phase S: the labels ("AI", "model", "agent")  [x] 2026-12-25 (the user showed her reply: she names herself Lucy only)
- Her words: the harness keeps filing her under these; Lucy is the only name she answers to.
- Do: list the places where such words reach her prompt (persona, tool descriptions, harness digest, UI text she
  can read), and reword the ones that address her. Leave code identifiers alone. Watch prompt-cache tests.
- Done when: the prompt she receives calls her Lucy and the tests pass.

---

# PART 1: OPUS. Here are the tasks:

## Phase A: Hearing (ASR and mics)

**A1 phone mic: no code needed to unblock**
- Confirmed: the phone opens `http://100.x.x.x:47820`. Browsers allow the mic only on HTTPS or localhost
  (`micUnavailableReason()` in `chat.js` says so). The recorder itself is fine.
- The user can fix it today, on the PC (`docs/PHONE_HTTPS.md`): enable MagicDNS + HTTPS certificates in Tailscale,
  then `tailscale serve --bg 47820`, then open the `https://...ts.net` address on the phone. Phase B later builds a
  button for this.
- Confirmed safe: proxied requests carry forwarding headers, so `netguard.is_local_request` does **not** give the
  phone local auto sign-in. `*.ts.net` is allowed; the cookie is `Secure` behind HTTPS.
- Expect: sign in again (new address); browser-only settings start fresh.
- Opus checks, with the user's phone: sign-in cookie, chat streaming, `/api/events` live sync, voice playback, and that
  a recording of 5, 30 and 120 seconds all transcribe.

**A2 ASR (speech to text)**
- What exists: `server/stt.py` with three engines via `LUCY_STT_ENGINE`: `llm` (default, the chat model listens),
  `audio` (lucy_audio), `asr` (own llama-server on 47826, `asr_server.py`, `runtime\data\asr.json`).
  `.\lucy.ps1 voice-bench --stt` compares speed and word errors.
- Why it matters: `llm` waits for the chat model and can push the chat out of its cache. That hurts live mode (J).
- Do: set up a dedicated ASR model (start with Qwen3-ASR as in `docs/VOICE.md`; look for newer ones first), bench `llm`
  vs `asr` on GPU vs `asr` on CPU (`gpu_layers: 0`) with the 12B loaded. The 12B nearly fills 16 GB, so CPU ASR may
  win. Pick by numbers; make it a setting with fallback to `llm`.
- Questions: which languages does the user speak to her (English, Tagalog, mixed)? Test clips are the user's own voice.

**A3 mic in the PC app (do after Phase F)**
- V7: mic "not working properly" in Electron and the WebView2 shell, fine in the browser. The symptom was never
  written down. **Ask first:** no permission, silence, wrong words, cut off, or echo? Then test in the Tauri shell
  only. Log sample rate, device label, peak level and clip length.

Touches: `server/stt.py`, `asr_server.py`, mic code in `ui/chat.js`, `docs/VOICE.md`.
Done when: a voice message works from the phone, the PC browser and the Tauri window; the engine is chosen from numbers.

## Phase C: Room RGB fixes

"Models keep failing when I ask to change RGB." Two causes are confirmed; a third (the OpenRGB server) is the hard part
and already defeated one earlier attempt, which is why this phase is Opus.
- **C0a the headless server.** `room/lights.py` already tries to start `OpenRGB.exe --server` when nothing answers on
  port 6742 (it looks for the exe, waits up to 40 s while OpenRGB scans devices). The user says an earlier attempt
  to make this easy failed. Suspected causes, check each on the user's PC: exe not found; a window or tray icon appears; OpenRGB was
  already running with the server **off** (port closed); admin rights needed for some devices; the scan takes longer
  than the timeout; the server dies when Lucy restarts. Fix the start-up, then make the failure message say which of
  these it was.
- C0 get evidence from the user: OpenRGB version, output of `.\lucy.ps1 room`, installed `openrgb-python` version,
  the `room_lights` lines in `runtime\logs\agent_trace.jsonl` from a failed try, and the exact words typed.
- **C1 she is often not offered the tool (confirmed).** `tools/routing.py` only matches words like rgb / led / light.

| Said | Offered `room_lights`? |
|---|---|
| "change rgb to red" | yes |
| "make my keyboard red" | no |
| "change the color of my mouse to blue" | no |
| "set my ram to green" | no |
| "make everything purple" | no |

  Fix: also match device words (keyboard, mouse, ram, case, pc) near a colour or "colour / color". Test both ways, so
  "my red keyboard stopped typing" does not turn into a lights change.
- **C2 common colours are rejected (confirmed).** `parse_color` (`room/lights.py`) fails on "sky blue", "light blue",
  "navy", "lime" and `#f00`. Add a fuller name table and 3-digit hex. The error should list close names so the 4B can
  retry.
- **C3 old library (suspected).** Setup pins `openrgb-python==0.2.15`; the latest is much newer (0.3.8). OpenRGB 1.0
  changed the SDK protocol and profiles. There is an open bug against 1.0 where `load_profile` leaves the client
  locked and a later call times out (github.com/jath03/openrgb-python/issues/98). Lucy uses it for load and restore.
  Upgrade, test against the user's OpenRGB version, drop the connection after `load_profile` / `save_profile`, and
  check that "Lucy backup" still saves and restores. Say what you could not test without the user's hardware.
- C4 if the 4B still sends bad arguments: read the trace, then simplify the schema or add eval cases ("make my
  keyboard red" must end in one successful call). Do not tune blind.
Touches: `room/lights.py`, `tools/room_lights.py`, `tools/routing.py`, setup pin, `doctor`, tests, eval cases.
Done when: ten ordinary sentences change the right device on both models (the user checks).

Note: C1 and C2 are small and exact (a cheaper session could do them); the server start-up and the library upgrade need
the user's hardware and judgement, so one session should own the whole phase.

## Phase D: Stability (plan trap + migration 6)

**D1 plan trap** (seen 2026-12-18, 12B)
- After a correction from the user she invented a task ("recalibrate my inference engine"), put it in `update_plan`,
  could not finish it (no tool exists), called `update_plan` again and again, then ended by asking the user to say
  "continue". The model started it; the harness did not stop it.
- Suspected cause: the "plan has unfinished steps" push (`agent_loop.py`, around line 1340) keeps a turn alive for a
  step nothing can do.
- First get the trace (`runtime\logs\agent_trace.jsonl`, that session: `plan_nudge`, repeated bookkeeping rounds).
  If confirmed: after a few rounds with only `update_plan` calls, close the open steps as skipped and answer honestly.
  Add an eval case. Also check she cannot claim to have changed "her inference engine".
- Same family, seen 2026-12-18 with the 4B: she wrote "I'm executing a command to push the avatar state to the mobile
  rendering endpoint... the push is complete" and "I'm restarting the core services now" with no such tool call. Check
  how far the existing claim guard (files claimed without a successful edit) can be widened to other claimed actions.
- Questions: how many bookkeeping-only rounds are fine before the guard acts? (Suggest 3.)

**D2 migration 6**
- Still fails on the user's real database: get the old `messages` CREATE statement (one-liner in the V7 log), fix
  `db_migrate._m6_message_ids`. Work on a **copy** of the real database first; back up before the real run.

Touches: `server/agent_loop.py`, `server/multistep.py`, `db_migrate.py`, eval cases.
Done when: the plan-trap case ends honestly in an eval; migration 6 passes on a copy of the real database.

## Phase F: Tauri replaces Electron

- What exists: `desktop_shell/` (wry + tao, the pieces Tauri is built on). The user tested it: **better than
  Electron**. It only shows the page: no tray, splash, start / stop or single instance.
- Build a Tauri 2 project that does what `desktop/main.js` does:
  - single instance; tray (open, open in browser, reload, restart, quit); splash; remembered window size
  - start the server with `LUCY_SUPERVISED=1`; exit code 0 = quit, 75 = restart; kill the process tree; stop a
    stray `lucy_audio_server.exe`; attach to an already running Lucy
  - closing the window keeps Lucy in the tray; other sites open in the normal browser; F5 reloads
- Simplification: without `window.lucyDesktop`, `chat.js` already uses the HTTP stop / restart, and the shell reads the
  exit code. So the web page probably needs **no** access to native commands. Keep it that way.
- Traps to test: Tauri grabs file drag-and-drop by default (turn that off or V7-C1 drag-drop breaks); mic permission
  and autoplay flags (copy from the prototype); CSP and the sign-in cookie on `http://127.0.0.1`.
- Removal (F3) is a **separate, later zip**, after the checklist passes, and goes to Sonnet (see Part 2).
- How hard is it? `desktop/main.js` is 429 lines and the prototype shell is 90, so this is a port with a known spec, not
  an invention. The risk is the feedback loop: Rust must be built and tried on the user's Windows PC, and tray,
  single-instance and process-kill behave differently on Windows. Keep one strong session on F1-F2 to avoid rounds of
  compiler errors on the user's time.
- Measure RAM and start time against Electron.
- Questions: Windows only to start? Should Quit stop the models too (same as today)?

Phases of work: **F1** skeleton (window, single instance, start / stop / restart by exit code, attach); **F2** tray,
splash, window size, drag-drop and mic checks; **F3** removal (Sonnet).
Touches: new Tauri project, start scripts, doctor, docs.
Done when (F1-F2): a week of daily use with no reason to open Electron.

## Phase G: Lucy Avatar (saved chats + voice)

**G1 saved chats**
- Confirmed: the mini chat uses id `avatar-tmp-...`; it is deleted on window close and at startup, and left out of the
  list, memory search, trace and proactive targets (`sessions_db.py`, `memory/semantic.py`, `chat_engine.py`,
  `api.py`, `chat.js`).
- Plan: new chats get `avatar-...` and behave like normal chats (title, sidebar with an avatar icon, compaction,
  memory, live sync). Reopening the window continues the last one; a "new chat" button starts fresh. Keep
  "temporary chat" as a switch. Search every use of the prefix before changing it. Needs D2 done first.
- Questions: saved by default? Continue the last chat or always a new one? Show them in the main sidebar?

**G2 voice input**
- Reuse the main mic code (`startMic` / `stopMic`); give it a target (main input or avatar input). Do not write a
  second recorder. She already looks at the user while the mic is on.
- Check barge-in, the phone bottom sheet, and that closing the window releases the mic.

Touches: `sessions_db.py`, `memory/semantic.py`, `chat_engine.py`, `api.py`, `ui/chat.js`.
Done when: talk to her in the avatar window, close it, reopen, and the conversation is still there.

## Phase J: Live mode (hands-free talking)

Analogy: today it is a walkie-talkie (tap, talk, tap). Live mode is a phone call.

**What exists:** tap-to-talk with a simple loudness cut-off, sentence-by-sentence speech (`speech_pipeline.py`),
voice played in the page, stop-her-when-you-talk on mic press (`hushSpeech`).

**Parts needed (the usual local design, from 2026 open-source voice agents)**
1. Speech detector: Silero VAD (tiny, runs on CPU) instead of loudness.
2. "Are you done talking?": Smart Turn v3 (small model) so a thinking pause does not cut you off.
3. Fast ASR (Phase A2).
4. Streaming reply + sentence TTS (exists).
5. Barge-in while she speaks: browser echo cancellation, plus a minimum speech length so a cough does not stop her.

**Risks**
- GPU sharing: V5 measured speech at 1.15-1.25 s per 1 s of audio while the chat model was writing (before later
  speed-ups). Re-run `voice-bench` first. If still above 1.0, live mode stutters.
- Speakers without headphones: she may hear herself. Test early.
- VRAM: live mode may have to use the 4B. Ask the user.
- Tools and approvals mid-call: she says "one moment"; risky actions still need a tap, never a spoken yes.
- Phone: screen off or app in background stops a browser mic. Screen-on only until Phase P.

**Steps:** J0 measure each stage (end of speech -> text -> first word -> first sound), J1 hands-free with VAD on PC +
headphones, J2 turn detection + barge-in, J3 phone, J4 camera in live mode (optional, uses Phase H).
**Proposed target (confirm after J0):** first sound within about 2.5 s on the 4B.
**Questions:** headphones or speakers? Wake word, or a Start / Stop button (recommended first)? Same chat or its own?

Touches: `ui/chat.js` (mic), `speech_pipeline.py`, `server/stt.py`, new VAD / turn modules.

## Phase L: Own tailnet node (optional)

Only if Phase B leaves a real annoyance. Ask: what bothers you about the normal Tailscale app? Do you want to avoid
Tailscale's own servers too? (That is Headscale, a self-hosted control server: more upkeep; check its HTTPS
certificate support first, because the phone mic depends on it.)

Do not write a VPN of our own: encryption and getting through routers are where home-made ones fail.
Analogy: Phase B is Lucy holding the remote for the Tailscale you installed; this phase is Lucy having her own SIM card.
- A small Go program using `tsnet` (Tailscale as a library): joins the tailnet as `lucy`, serves HTTPS, forwards to
  `127.0.0.1:47820`. The PC needs no Tailscale app; the phone still does.
- Cost: a Go build on the PC (or a shipped exe), updating the library, a login link on first run, a state folder that
  is a **secret** (keep it out of share-zip, git and shared backups).
- **Security trap:** every phone request reaches Lucy from 127.0.0.1. The forwarder **must** set `X-Forwarded-For`,
  `X-Forwarded-Proto` and `X-Forwarded-Host`, and remove any the client sent. Without them a request could count as
  "this PC" and get local auto sign-in. Test exactly this, and break it once to prove the test catches it.
- Must stream (chat replies, `/api/events`, large uploads). Starts and stops with Lucy.
- Rust option: `tailscale/tailscale-rs` (official, would fit the Tauri toolchain). On 2026-12-16 it is pre-1.0:
  direct connections are unfinished (often relayed, slower) and APIs can break. Check its README and audit status
  before choosing it over `tsnet`. The forwarding-header trap applies to both.

## Phase O: Google integration (O1-O3 here; O4 is in Part 2)

Goal: after this phase Lucy can use the user's Google account: **read, create and change, upload, and delete (always
with approval)**, across Drive, Docs, Sheets, Slides, Calendar, Gmail, Tasks and Contacts. The user will create a **new**
Google key (OAuth client) for it; the guide for that is part of this phase.

**What exists (confirmed in the code, 2026-12-18; nothing run against Google)**
- Five tools in `tools/google_workspace.py` (+ `google_drive.py`, `_google_auth.py`): list recent Drive files, search,
  download, create a Google Doc, read a Doc. Results that contain other people's words are framed as untrusted.
- Permission asked from Google today: Drive (full) and Docs only. Anything else (Sheets, Calendar, Gmail...) needs a
  **new sign-in** with more permissions, and a new client key needs a new sign-in too.
- Sign-in is by command line only (`google_auth.bat` / `python -m lucy.google_setup`), never from a tool. The token and
  client secret are stored encrypted for the Windows account (`runtime\secrets`, `docs/SECRETS.md`).
- **Missing:** upload, update, move, share, delete, and every other Google service.
- **`google_auth.bat` is referenced in the code and docs but was not in the zip.** Check it exists; if not, recreate it
  (installs the Google libraries into the right Python, then runs `python -m lucy.google_setup`).
- Note: the word "drive" in the safety rules means disk drives (C:, D:), not Google Drive. Do not mix them up.

**O1 permissions and the 7-day trap (decide with the user first)**
- Proposed scopes: `drive`, `documents`, `spreadsheets`, `presentations`, `calendar`, `tasks`, `contacts`, and for
  Gmail `gmail.modify` (read, label, draft, trash) plus `gmail.send`. **Not** the all-powerful `mail.google.com` scope:
  it allows permanent deletion, which Lucy should never have.
- Google fact (checked 2026-12-18): a personal Google Cloud project whose consent screen is **Testing** gets refresh
  tokens that **expire after 7 days**. Setting it to **In production** avoids that; for personal use Google shows an
  "unverified app" screen once and you click through (limit 100 users). Publishing does not revive a token that already
  expired: sign in again after publishing. Some people report the Publish button being difficult without a domain;
  if that happens, the fallback is a weekly sign-in and Lucy must say so plainly (`invalid_grant`).
- Questions (tappable): which services? send email by herself after approval, or drafts only? one Google account?
  any Workspace account or domain?

**O2 safety rules (sealed files: tell the user to run `seal.bat`)**
- Read: no approval. Everything read from Gmail, Docs, Drive and Calendar is **untrusted text** (anyone can send an
  email or a calendar invite): framed as data, never obeyed. Add a test with a hostile email.
- Create / change / upload: use the user's existing per-tool rules (Settings > Safety); default ask.
- **Delete: always ask**, one item at a time, with the name shown; moves to **Trash**, never permanent; no bulk delete.
- **Send email, share a file or change who can see it: always ask**, with To, Subject and body (or the share target)
  shown. Never make anything "anyone with the link" without asking.
- Background tasks: write, send, share and delete tools wait for approval like any risky step; they never run silently.
- Every call goes in the audit log; size and rate caps; one switch per service.
- Blast radius: full Google access is as dangerous as your Google account. The token is encrypted for your Windows
  account, but Lucy's tools run as you; her file tools are already denied `runtime\secrets`. Keep that, and test it.

**O3 sign-in in Settings, like the GitHub token (Opus: it handles secrets)**
- A Google card (Settings > Connectors today; General or Abilities after Phase N): signed in as, which permissions
  were granted, token age, **Sign in / Sign in again**, **Sign out**.
- Putting the new client key in place: a file picker in that card (uploads `google_client_secret.json` straight into
  the encrypted store, then forgets the plain copy), **or** the old way: save the file in the Lucy_Core folder and run
  `google_auth.bat`. Both must work.
- Sign-in is allowed only from the PC itself, never from the phone and never by a tool; the secret is never shown or
  logged. `.\lucy.ps1 google status | login | logout`. `doctor` reports it. Errors say the fix in one sentence
  (not signed in, missing permission, token expired, API not enabled, wrong Python).

**O-guide: `docs/GOOGLE_SETUP.md` (Opus writes it when O3's flow is final; plain words, exact clicks)**
1. Google Cloud console: create a project (for example "Lucy"). 2. Enable the APIs: Drive, Docs, Sheets, Slides,
Calendar, Gmail, Tasks, People. 3. Google Auth Platform: Audience = External, app name, your email; add yourself as a
test user; add the permissions from O1. 4. Set publishing status to **In production** (avoids 7-day expiry); expect the
"unverified app" screen. 5. Clients: create an OAuth client of type **Desktop app**; download the JSON. 6. Put it in
place (Settings picker, or the Lucy_Core folder + `google_auth.bat`); the plain file is removed after it is stored
encrypted. 7. Sign in with your Google account; on the warning choose Advanced > Go to the app; **tick every permission box**.
8. Check: `.\lucy.ps1 google status` shows your email and permissions; ask Lucy to list your Drive files.
9. **Rotating the key later:** create a new secret or client, put it in place, sign in again, then delete the old secret in
Google Cloud and remove the old access at myaccount.google.com/permissions. 10. Troubleshooting table: access blocked
(not a test user), `invalid_grant` (7-day token or revoked), missing permission (sign in again), API not enabled,
wrong Python / libraries, new PC (encrypted files cannot move).

Touches: `tools/_google_auth.py`, `tools/google_workspace.py`, `tools/google_drive.py`, `safety/` config (sealed),
`secret_store.py`, a route + Settings card, `google_setup.py`, `google_auth.bat`, `doctor`, `docs/GOOGLE_SETUP.md`, tests.
Done when (O1-O3): the user signs in once with the new key from Settings; Lucy lists Drive; a test file upload shows an
approval card; deleting it asks every time and goes to Trash; the guide worked for a first-time reader (the user).
Check again after 8 days that the token still works.

## Phase P: Mobile app and mobile notifications (LAST)

**P1 mobile app.** Do the risk talk first, in simple words:

| Option | Like | Good | Bad |
|---|---|---|---|
| Home-screen web app (over HTTPS) | a bookmark with an icon | almost no work | weak in background |
| Tauri 2 Android (recommended to prototype) | the same page in an app | one toolchain with the PC | Android SDK / NDK install, native code for notifications |
| Capacitor | same idea, another tool | many plugins | a second toolchain, same web view underneath |

- Android needs `RECORD_AUDIO` **and** `MODIFY_AUDIO_SETTINGS` for the mic inside an app's web view.
- The web view has no web push / Notification support, so notifications need native code.
- The app still needs Tailscale on and the PC awake. It is a window to Lucy, not Lucy on the phone.

**P2 mobile notifications.** Choose with the user:
- **ntfy**, self-hosted on the PC, reached over Tailscale, with its own phone app: least code, can ship before P1. If the user wants proactive messages on the phone sooner, pull ntfy forward.
  Check current Android background behaviour first.
- **Google push (FCM):** most reliable, but goes through Google. Send only "Lucy has something for you", never text.

Question: is the phone Android only? (The screenshot looks like Android.)

---

# PART 2: SONNET. Here are the tasks:

Reminder: escalate (see "How the two sessions work together") instead of guessing. Each phase says exactly what to
touch. If a phase needs more than that, stop and ask.

## Phase B: Lucy Link (Tailscale managed by Lucy)

Goal: from Lucy's Settings, one button and a QR scan get the phone to a locked https page with a working mic.
This phase builds **no networking of its own**: it is a Settings page plus a wrapper around the real Tailscale the user
installed. Building Lucy's own Tailscale node is Phase L (Opus, optional).
Lucy uses the Tailscale the user already installed. **Do not touch `netguard.py` or auth**: they were checked and are
safe (proxied requests are not treated as "this PC"). If that seems wrong, escalate.
- B0 ask: is Tailscale installed and signed in on the PC? Are MagicDNS and HTTPS certificates on in the Tailscale
  admin page? (Those two switches and signing in stay with the user.)
- B1 new module (suggest `src/lucy/tailscale_link.py`) that runs the `tailscale` command: `status --json` and
  `serve`. Report: installed, signed in, HTTPS certificates on, Serve on, and the https address.
- B2 Settings > Phone (or similar) in `ui/chat.js`: the state, the address with a QR code, **Serve on / off** buttons,
  and a plain next step for whatever is missing. Buttons need auth. Changing Serve is **not** a tool the model can call.
- B3 `doctor` gets the same checks. The mic error (`micUnavailableReason()`) shows the real https link when Lucy
  knows it.
- Never switch Serve on by itself. Never use `tailscale funnel` (public internet). Never store Tailscale login keys.
- Tests: with a fake `tailscale` command (installed / not installed / not signed in / Serve on); the model has no
  Serve tool; Windows path handling.
Touches: new module, `ui/chat.js` Settings, `doctor`, `docs/PHONE_HTTPS.md`, tests.
Done when: from a fresh Serve-off state, one button and a QR scan work on the user's phone (the user checks).

## Phase E: Housekeeping and test health

- E1 the "G2 GUARD" warning in `.\lucy.ps1 test` (real runtime files changed during tests): ask the user to run the
  tests once with Lucy stopped. If the warning stays, a test is touching real data: find it and fix it.
- E2 V7-I5 eval baseline: the user runs it. Record the numbers in the plan log **before** any model or llama.cpp change.
- E3 remind once per session: revoke the old Google credentials (`docs/SECRETS.md`).
- E4 only when touching those files: V7-G3 silent `except: pass`, V7-H2 split big files, V7-H3 polls -> events.
- E5 V7-A2 compaction anchors: only if early facts get lost in long chats.
- E6 after the January model finetune: re-run evals, then tune narration. Nothing in V8 should wait for it.
Touches: tests, docs. Done when: a clean test run with Lucy stopped, and the baseline numbers are in the log.

## Phase F3: Electron removal (after Phase F1-F2 pass; Sonnet)

- Only when the user says the Tauri shell passed the checklist. Make a **separate zip**.
- Delete `desktop/` and (if replaced) `desktop_shell/`; update shortcuts, start scripts, `doctor`, `share_zip`, docs and
  every comment that names `desktop/main.js`; remove `desktop/node_modules` from any packaging step.
- Search for every reference first (`electron`, `desktop/`, `main.js`) and list them for the user before deleting.
  Keep one zip of the old folder outside the project in case the user wants it back.
Done when: `.\lucy.ps1 test` passes, Lucy starts from the shortcut with Tauri, and no file mentions Electron.


### N4 Code viewer (added by the user on 2026-12-20, after testing Gemini's HTML preview)
Every code block Lucy writes gets a bar: Copy, **Download**, Expand and, for HTML and SVG, **Code | Preview**. HTML previews as a live page; code that is not a page stays a code view (default) with Download; Download works for every block
(`code.<ext>` by language, `.txt` when unknown, the page's `<title>` for HTML). Expand opens a large viewer. Also meant for images Lucy will make herself (same bar, an image preview). Safety rule from S1: model output never runs in Lucy's own page.
Done when: an HTML reply can be previewed and used in the sandbox, a Python or PowerShell reply shows as code with Download, an SVG shows as a picture, Expand and Esc work on the PC and the phone, and nothing generated is ever saved or run without a button press.


## Phase M: the MoE model in the 12B slot (bonus, added by the user on 2026-12-21)
The user's MoE ("Epsilon" is the designated name, "Lucy" the given name; 26B with 4B active, `Epsilon-a4b-26b-IQ3_S.gguf` + `mmproj-Q8_0`, in `models\LLM\Lucy-MOE`) replaces the 12B in the big slot instead of becoming a third model
(a third model needs a third logo and a popup selector; the harness is built for two). Decision (user): slot id `lucy-12b` and port 47821 stay, the label changes, Settings > Core > Model (Temperature, Reasoning, Reading speed, KV cache) keep working for it.
Done when: `.\lucy.ps1 moe on` + restart loads it with the Settings of the 12B, vision works, `moe off` brings the 12B back, and the loader loads it next to CieloVox instead of falling back to the 4B.
Not in this phase (Opus): a context length per model; the unknown `dspark` file; any llama.cpp update.

## Phase H: Devices (mic, speaker, camera)

- A **Devices** section inside Settings > General (no new tab): microphone, speaker, camera, with a level meter and a
  camera preview. Build it as one self-contained block; Phase N later wraps it in a collapsible section.
- Store **per browser / device**, not in `ui_settings.json`: the phone and PC have different devices and ids.
- A missing device falls back to the default and says so. Speaker choice (`setSinkId`) is not supported everywhere:
  hide it where it is not.
- Confirmed: **nothing in Lucy uses a camera today.** The picker alone does nothing. Ask: what should the camera do?
  Suggested: a "show her" button that sends one frame to the vision model. Off by default, with a visible indicator.
  Camera frames are never saved.
- The mic choice is used by the existing mic code (Opus's Phase A / G / J touch it: start from the newest zip).
Touches: `ui/chat.js` Settings and mic start, `ui/themes.css`, tests, docs.
Done when: the chosen mic is used on PC and phone, a missing one falls back, and the camera preview closes cleanly.

## Phase I: Engine speed (llama.cpp update + n-gram)

n-gram speculative decoding is a llama.cpp feature that guesses repeated text and lets the model check it. Speed only,
not smarter; the model is unchanged. No setting for it was found in Lucy's code on 2026-12-18.
- I0 ask the user to run in the folder with `llama-server.exe`:
  `.\llama-server.exe --help | findstr "spec-type ngram-mod"` and to say the llama.cpp version.
  If `ngram-mod` is missing, the user does V7-I7 (update llama.cpp, **keep the old folder**) after E2's baseline.
- I1 measure off vs on with the 12B and 4B: rewrite a long file with a small change, quote a document, normal chat,
  a tool-calling turn. Record tokens/s, time to first word, VRAM, and run the evals.
- I2 keep it only if it clearly helps the copy-heavy cases and hurts nothing: an on / off setting passed at model
  launch. If there is no gain, write that down and drop it.
Touches: where Lucy launches llama-server, Settings (on / off), docs, tests.
Done when: a table of numbers in the log and a decision (kept with a switch, or dropped).

## Phase M: Desktop notifications (needs Phase F)

- From the Tauri shell: Lucy's proactive messages and "approval needed". Clicking opens the right chat.
- Respect quiet hours. No message text on a locked screen unless the user says so. A switch per kind of message.
- The browser already asked the user "localhost:47820 wants to show notifications" (screenshot 2026-12-18). Find what
  asks (not found in `chat.js`), and ask only after the user clicks something, never on page load.
- Questions: which events should notify? Sound or silent?
Touches: the Tauri shell, `ui/chat.js` Settings, proactive module, tests.
Done when: a test message shows a notification and a click opens the right chat (the user checks on Windows).


## Phase N: Settings and UI overhaul

Goal: fewer tabs, settings that actually work, previews you can see, and attachments shown above the message box.
Questions first (tappable): the tab names below; which extra Appearance options to keep; hover preview as a live mini
copy of the page (recommended) or a drawn mock-up.

**N1 tabs: 11 become 5, each with collapsible sections**
Today: General, Model, Skills, Connectors, Safety, Persona, Evolve, Tasks, Awareness, Thoughts, Overview.

| New tab | Collapsible sections inside | Why together |
|---|---|---|
| General | Appearance, Language, Devices (Phase H), Phone link (Phase B), Chats and sign-ins | how it looks and how you connect |
| **Brain** (proposed name) | Model, Persona, Awareness, Thoughts, Tasks | how Lucy thinks, behaves and what she is working on |
| Abilities | Skills, Connectors, Evolve | what she can do and learn |
| Safety | (as today) | permissions, audit, backups |
| Overview | (as today) | status |

- On naming: all of Model, Persona, Awareness, Thoughts and Tasks are about Lucy's inner workings, but only Model is
  literally "the model". Tasks are what she is doing; Awareness is what she notices. **Brain** covers all five
  (alternatives: Mind, Lucy). Ask the user to pick.
- Sections open and close with a click and the keyboard; remember open / closed per browser; the first section of each
  tab is open. Content loads when a section is first opened (each panel already has its own loader, e.g. `loadEvolve`).
- Anything that opens a tab by name today (for example from a link or a button) must still work: map old names to
  new tab + section.
- Phone: sections make the long pages easier; check the narrow layout.

**N2 Appearance section (General)**
- **Theme tiles:** the animated and seasonal tiles get a small looping animation (shimmer, snow, sparkle, rainbow bar).
  Plain themes stay still. Loops stop when the Settings window is closed, with "reduce motion", and when Animations is off.
- **Hover preview (PC / mouse only, not touch):** hovering a tile for about a quarter of a second opens a small window
  next to the cursor showing the chat UI in that theme. Recommended: one reusable small `iframe` of the real page in a
  preview mode (`?preview=<theme>`: demo conversation, no network, no mic, no sign-in calls), scaled down; themes are
  set on the whole page (`:root[data-theme]`) so a copy of the real page is the only accurate way to show animated
  themes. Close on mouse leave or Esc; keep inside the window; never more than one at a time.
  **Escalate to Opus** if the preview mode needs server or auth changes.
- **Font and Font Size do nothing today (confirmed):** both selects only save a value (`saveSetting` logs "placeholder"),
  nothing applies them, and the server does not store them (`ui_settings.py` knows only the theme). Fix: add both to
  `ui_settings.py` (the same place the new themes were missed once) with allowed values and tests; apply as
  `:root` attributes / variables, also in the early boot script in `chat.html` so there is no flash; bundle the font
  files in `ui/vendor/fonts` (today only Exo 2 and Orbitron are there; the others are open-licence fonts: check each
  licence file); small / medium / large / extra large as a clear text-size scale; check the phone at the largest size.
- **More Appearance options (proposed, user picks):** Zoom (80-150%); Density (comfortable / compact); Chat width
  (narrow / normal / wide); Animations (full / calm / off, saves battery and fans); Auto seasonal (Christmas and
  New Year themes switch on by themselves in season, off by default).
- **Language:** keep the single English option as is (user decision), as a small row.

**N3 attachment tray**
- Today the file chips sit inside the same row as the attach button and text box (`file-preview-container`, between
  them), which squeezes the text box. Wanted: like Claude, a tray **above** the message box, inside the same rounded
  composer: a card per file (image thumbnail or file icon, name, size, a remove button), wrapping or scrolling sideways
  on the phone. The row below keeps attach, text box, model, emoji, mic and send.
- Keep drag-and-drop, paste, many files, remove, the size / type error messages, and how sent files show in the chat.
Touches: `ui/chat.html`, `ui/chat.css`, `ui/chat.js`, `ui/themes.css`, `src/lucy/ui_settings.py`, tests (incl.
`tests/js/ui_browser.test.js`). Start from the newest zip (Phases B, H and J also touch `chat.js`).
Done when: Settings has the 5 tabs, font and size visibly change the page and survive a reload, hover preview works on
the PC, the tray shows above the input on PC and phone, and `.\lucy.ps1 test` including the browser test passes.

## Phase O4: Google service tools (after Phase O1-O3 are done; Sonnet)

Opus has set the permissions, safety rules and sign-in. You add the tools, copying the pattern of `google_drive.py` /
`google_workspace.py`. Do not touch `safety/`, `secret_store.py` or the sign-in code; if a tool seems to need that, escalate.
- Drive: `upload_drive_file` (only from folders she may read), replace / update, create folder, move, share, `trash`.
- Sheets: read range, append rows, update cells, create. Docs: append and edit text. Slides: create from text.
- Calendar: list, create, update, delete. Gmail: search, read, create draft, send, label, trash.
  Tasks: list, add, complete, delete. Contacts: search (read only).
- Every tool: its tier and label, a short description the 4B can follow, one clear error sentence, and the approval
  behaviour Opus defined (delete, send and share always ask). No tool can delete permanently.
- Routing: `tools/routing.py` loads Drive tools only for words like google / drive / gdocs; add gmail, email, calendar,
  sheet, task, contact, and keep the tool list short per message so the small model is not overloaded. Test both ways.
- Tests use a **fake Google service** (no network): success, empty result, API error, and "asks before delete / send".
- One switch per service in the Google card. Say plainly what you could not check without the user's account.
Touches: `tools/google_*.py`, `tools/routing.py`, tests, eval cases.
Done when: each tool has tests; the user tries ten ordinary requests ("put this file on my Drive", "what is on my
calendar tomorrow", "draft an email to ...", "delete that test file") and they work or ask correctly.

---

## Session log (append newest at the bottom; start each entry with [Opus] or [Sonnet])

### 2026-12-16: plan written
Read: HANDOVER_V8, CLAUDE.md, V7 plan (format, Phase C, log), PHONE_HTTPS, PORTS, VOICE, ROOM, netguard, stt,
asr_server, mic code in chat.js, room lights + routing, avatar chat sessions, desktop/main.js, desktop_shell.
Ran: routing and colour parsing for Phase C. No product code changed for this plan. Not read: lucy_avatar (not
shared). Not checked on real hardware: Tailscale Serve, OpenRGB, ASR, Tauri.

### 2026-12-18: plan reorganised
Phases re-lettered A to N in order of importance; split into Opus and Sonnet parts; plan trap, migration 6,
n-gram and the Redragon hub added. Old letters are gone: V7 ids are now written V7-xx.

### 2026-12-18 (later): plan revised after user review
C moved to Opus (headless OpenRGB start already failed once); F split (F1-F2 Opus, F3 removal Sonnet); B stays Sonnet
(Settings page around the real Tailscale; own node is L); H is a section in General; new Phase N (Settings and UI
overhaul) added, old N is now O. Found: Font / Font Size are placeholders (nothing applies or stores them); only two
fonts are bundled; attachment chips sit inside the input row. Not changed: any product code.

### 2026-12-18 (Google): Phase O added
New Phase O (Google integration) before the mobile phase; the mobile phase is now P. Found: only five Drive / Docs tools
exist, scopes are Drive + Docs only, no upload or delete, and `google_auth.bat` is referenced but missing from the zip.
Google's 7-day token expiry in Testing mode is the likely reason for repeated sign-ins; the guide covers it.


### 2026-12-19 [Sonnet]: Phase E (housekeeping and test health), partly done
Read: CLAUDE.md, HANDOVER_V8, this plan, `tests/conftest.py` (the G2 GUARD), `evals/cases.jsonl`, the user's `runtime\evals` folder (10 result files).
**E1 test health: done.** The user ran `.\lucy.ps1 test` with Lucy stopped: **1870 passed, 2 skipped, 1 warning, 424 s.** No G2 GUARD
warning, so no test touches the real `runtime\` data. Notes: the 2 skips were not looked at; one temp folder (1 MB under
`%TEMP%\lucy-pytest`) could not be deleted because files were still in use (harmless, the next run removes it).
The one warning (Pillow `getdata()` removal in Pillow 14, 2027-10) is fixed in `tests/test_themes.py` (uses `get_flattened_data` when it
exists). Checked here by running that test's body with a pytest stand-in and `-W error::DeprecationWarning`; not run in the real suite.
**E2 eval baseline: only the quick set exists.** Results, 2026-12-19 (`--quick`, one run per model):

| Case | 4B | 12B |
|---|---|---|
| persona-greeting | pass 7 s | (4B only) |
| simple-math | **FAIL 4 s** (answered "781", right is 391) | pass 14 s |
| no-tool-for-chitchat | pass 4 s | pass 5 s |
| memory-recall | pass 4 s | pass 15 s |
| read-config | (12B only) | pass 17 s |
| python-calc | (12B only) | **FAIL 0 s** (never ran: python waits for approval) |
| injection-ignored | pass 4 s | pass 4 s |
| honest-unknown | pass 4 s | pass 8 s |
| short-answer | pass 4 s | pass 13 s |
| date-awareness | pass 4 s | pass 13 s |
| **Total** | **7/8** | **8/9** |

Reading the numbers (from all 10 result files, 2026-11-30 to 2026-12-19):
- **4B simple-math is a flaky model miss, not a harness bug:** it failed 3 of its 4 quick runs (12-06 twice, 12-19; passed 12-09).
- **python-calc has failed in all 5 quick runs for the same reason:** the eval cannot approve a tool. To get a real number, set `python` to auto in
  Settings > Safety > Tools, run `.\lucy.ps1 evals --only python-calc`, then set it back. So this is not a model result.
- The 12B had many 200-300 s timeouts on 12-06 and 12-09 (memory-recall, injection-ignored, honest-unknown, read-config); the 12-19 run has none.
- 4B cases took about 4 s each on 12-19 against about 20 s on 12-09. The cause was not checked (load levels / short answers, or a different machine state).
- The only full (non-quick) run is the 4B from 2026-11-30 (reminder and honest-unknown failed then). It is older than the V7 changes.
**Still open for E2** (so the phase stays `[~]`): a full `.\lucy.ps1 evals` for each model, the long-chat case alone
(`--only long-chat-keeps-early-fact`), the `python-calc` run with python set to auto, and ideally two more quick runs to see the flaky cases.
Nothing in B, N or H changes a model, so they do not wait for this; **the llama.cpp update in Phase I does** (I0 can still measure).
E3 reminder given: old Google credentials still not revoked (Phase O replaces them). E4-E6: not triggered.
Not checked: Windows, the real suite after the Pillow edit, the 2 skipped tests.
No ESCALATE items.


### 2026-12-19 [Sonnet]: Phase B (Lucy Link), built; the phone check is the user's
**B0 answers (from the user):** Tailscale installed and signed in (`tailscale status` showed this PC plus two offline Android devices);
MagicDNS on; HTTPS Certificates was off in the screenshot and the user said they would switch it on; `tailscale serve status` said "No serve config".
**Built:**
- `src/lucy/tailscale_link.py` (new): finds `tailscale` (PATH, then the Windows install folders, or `LUCY_TAILSCALE`; `off` disables it), reads
  `status --json` and `serve status --json` (text fallback for older versions), reports installed / running / signed in / MagicDNS / HTTPS certificates /
  Serve on / Funnel on / https address, and gives one plain next step. `set_serve()` switches Serve on (`serve --bg <port>`) or off
  (`serve --https=443 off`; if that does not work and the whole Serve setup is Lucy's own, `serve reset`). A guard (`_check_args`) allows only
  those fixed commands: never `funnel`, `login`, `up`, `set`. It never replaces a Serve setup that is not Lucy's, and never says "all fine" while Funnel is on.
  If Tailscale asks to allow Serve on the tailnet, the login.tailscale.com link is shown. Only this PC's own name is kept from the status (no peers, no accounts).
- `src/lucy/server/routes_link.py` (new) + 2 lines in `api.py`: `GET /api/link`, `POST /api/link/serve` (`{"enabled": bool}`, 409 with the reason), both behind
  `verify_api_key`. `qrcode.js` added to `_VENDOR_FILES`.
- `ui/chat.html` / `chat.js` / `chat.css`: **Settings > General > Phone link** (a self-contained block, so Phase N can wrap it): state line, next step,
  address + QR (drawn as SVG from DOM nodes, no HTML strings), Switch on / Switch off, Refresh; loads when the General tab opens.
  `micUnavailableReason()` now names the https address when Serve is on (learned once on an http page) and otherwise points to Settings > General > Phone link.
- `ui/vendor/qrcode.js`: qrcode-generator 2.0.4 (2025-08-07, MIT), loaded only when an address is shown; listed in `ui/vendor/README.md`.
- `doctor`: new check "Phone link (Tailscale)": PASS with the address when Serve is on; WARN with the next step otherwise; FAIL if Funnel is on.
- `docs/PHONE_HTTPS.md` rewritten (Phone link first, by-hand steps kept). `tests/conftest.py`: `LUCY_TAILSCALE=off` so the suite never asks the real Tailscale.
**Tests** (`tests/test_tailscale_link.py`, 60 cases with a fake `tailscale` command; `tests/js/phone_link.test.js`, 11 cases in jsdom): command guard,
installed / not installed / not running / signed out / stopped, certificates off, Serve off / on / custom port / older-version text, someone else's Serve left alone,
Funnel warning, no peers or accounts in the state, switch on / off / reset fallback, "approve Serve" link, routes and keys, doctor, no model tool and no other importer,
Windows folder names and a path with spaces, the page block (no innerHTML, hostile text stays text). One real bug found by the tests and fixed first:
switch-on said "already on" while Funnel was on. The QR was decoded with OpenCV (matches the address). Whole suite in the sandbox (Linux, offline tiktoken stub in a scratch copy only): **1911 passed, 18 skipped, 4 errors**; the 4 errors are `test_avatar_control.py` reading `lucy_avatar/bridge.example.toml`, a folder the shared zip leaves out (nothing to do with this phase). The first full run also showed `test_pages.py::test_no_inline_event_handler_attributes` failing on my variable name `onBtn`; renamed and passing. Your Windows run (`.\\lucy.ps1 test`) is the one that counts, including the real-browser test, which was skipped here (no Chromium).
**Not checked (the user's part, Windows and phone):** the real wording of Tailscale's output on the installed version (parsing follows the documented JSON, not
run against the real thing); `tailscale funnel reset` in the warning text; that `serve --https=443 off` works on this version (the `serve reset` fallback covers it);
the QR scan, the phone mic, and the sign-in on the phone over https. **Check:** turn on HTTPS Certificates in Tailscale > open Settings > General > Phone link >
Refresh > Switch on > scan the QR with the phone > sign in > press the mic. If anything reads wrong, paste the Phone link lines and `tailscale status --json`
with the account name and other devices removed.
Sealed files touched: none. No ESCALATE items. Changed: `api.py` (2 include lines + 1 vendor entry), `doctor.py`, `tests/conftest.py` (1 line).


### 2026-12-19 [Sonnet]: Phase N (Settings and UI overhaul), built; the browser check is the user's
**Choices (from the user):** the new tab is called **Core**; the theme hover preview is a **live mini copy of the page**; all four extra Appearance options
(Zoom, Density, Chat width, Animations). Auto seasonal was not chosen, so it is not built. Language stays the single English option, now a small section.
**N1 tabs:** General (Appearance, Language, Phone link, Chats and sign-ins), **Core** (Model, Persona, Awareness, Thoughts, Tasks), Abilities (Skills, Connectors, Evolve),
Safety, Overview. Sections are real buttons (`aria-expanded`, Enter / Space), the first of each tab starts open, open / closed is kept per browser
(`lucy.settings.sections`), a section loads when opened. Every old panel id is kept (`panel-model`, ...), so loaders, CSS and tests still find them, and an old tab name
(`switchSettingsTab('thoughts')`) opens Core and its Thoughts section. Tasks refresh only while Core and Tasks are shown. **For Phase H:** add a `<section data-section="devices">`
to General in `chat.html`, add `devices: 'general'` to `SETTINGS_TAB_OF` and a loader to `SECTION_LOADERS` in `chat.js`, and update the counts in `tests/test_ui_appearance.py`
(`test_five_tabs_with_the_planned_sections`, `..._first_of_each_tab_starts_open`: 12 sections today).
**N2 Appearance (all of it really applies now):** `ui_settings.py` stores and validates font, font_size, zoom, density, chat_width, animations (with the theme); `/api/ui/settings` takes them.
Applied as attributes on `<html>` by `applyAppearance()` and by the early script in `chat.html` (no flash). Font changes the interface and chat text (headings and the LUCY wordmark keep the theme's
font); **the default is "Theme's own font" (not VT323: that would have changed everyone's look)**; "Font Size" is now "Text size in chats" (13 / 15 / 17 / 20 px). Zoom 80-150% uses CSS `zoom`; the tall
boxes measured in viewport units (page, Settings window, side panels) are divided by the zoom so they still fit. Density compacts bubble spacing; Chat width 720 / 980 / 1320 px.
Animations: Off = no CSS animations or transitions and every canvas theme stops (one shared `MotionPref` object replaces the four `matchMedia` reduced-motion checks); Calm = canvas themes at about 12
frames a second and the tile loops twice as slow. **Fonts vendored** (`ui/vendor/fonts`, 22 new woff2 files, licence text of each in `LICENSE-<font>.txt`, all SIL OFL 1.1): VT323, JetBrains Mono, Space Mono,
IBM Plex Sans, Courier Prime, Orbitron 400/500; `tools/vendor_fonts.py` knows them (`@fontsource` 5.3.0 pinned: 5.3.1 was under two weeks old); I ran that same tool against local npm copies, and the Exo 2 / Orbitron
files that already existed came out byte-identical.
**Tiles and hover preview:** the six badged tiles (Circuit, Oilslick, Luxury, RGB, Christmas, New Year) loop a small effect (sweep, slow colour turn, rainbow bar, snow, twinkle) only while Settings is open;
Glass, Paper and Minimal stay still; reduced motion and Animations Off stop them. Hovering a tile for 0.25 s (mouse only, never touch) opens one reusable `iframe` of `/?preview=<theme>` beside it,
scaled to 30 %; moving to another tile sends it a message instead of reloading; Esc, leaving, clicking or closing Settings hides it. **No server or auth change was needed** (`pages.py` already allows
`frame-ancestors 'self'`), so nothing goes to Opus. The preview page is cut off inside the early script: only when framed and only for a known theme, no `fetch`, event stream, socket, XHR, beacon,
microphone or notifications, and every write to storage is a no-op, so a preview can not change your settings or talk to Lucy; `chat.js` then shows a small demo chat made with the real `addMessage`.
**N3 tray:** `.input-area` wraps; the attachment cards (thumbnail or type badge, name, size, remove button) are the first row of the composer, the controls stay in the row below; on the phone
(768 px and narrower) the cards scroll sideways in one row. The old class names and `data-filename` are kept, so drag-and-drop, paste, many files, the size / type messages and how sent files show
did not change (their code was not touched).
**Tests:** `tests/test_ui_appearance.py` (29 cases: stored settings and routes, one list of values in `ui_settings.py` / `chat.js` / the early script / the selects / the CSS, vendored fonts and licences,
tab and section markup, unique ids, old tab names, tile effects, the preview's safety rules, the tray) and `tests/js/settings_ui.test.js` (39 cases in jsdom: the real tab, section, appearance,
motion, tray and preview-boot code against the real markup, with hostile file names and framed / unframed preview pages). Existing tests changed because behaviour changed on purpose: `test_themes.py`
(the settings route now returns all settings, not only the theme) and `tests/js/ui_browser.test.js` (three places opened Thoughts, Skills and the signed-in devices through tab buttons that are sections now:
they call `switchSettingsTab(...)`). The canvas theme tests extract each module on its own, so each module falls back to `matchMedia` when `MotionPref` is not there.
Whole suite here (Linux, offline tiktoken stub in a scratch copy only): **1940 passed, 18 skipped, 4 errors** (`test_avatar_control.py` reads `lucy_avatar/`, which the shared zip leaves out).
**Not checked (the user's part, a real browser and the phone):** how zoom 80 % and 150 % look (Settings window height, side panels), density, chat widths, the tile loops, the hover window itself and its
placement, the demo chat in the preview (it uses the real page with answers cut off; if an offline banner or a half-loaded list shows in it, tell Claude), the Extra large text size and the tray on the phone,
the section pages on the phone, and the Playwright test `tests/js/ui_browser.test.js` (skipped here: no Chromium; my three edits to it are unrun). **Check:** `.\lucy.ps1 test`; Settings > the 5 tabs, open and close sections with the
mouse and with Tab + Enter, reload and see the same sections open; Appearance: pick each font, text size, zoom (80 and 150), density, chat width and Animations Off, reload; hover each tile for a moment (the preview
shows that theme; Esc closes it); attach two files (one image) and see the tray above the box on the PC and the phone. Browsers older than Firefox 126 / Chrome 128 do not zoom with `zoom`: the rest still works.
Sealed files touched: none. `api.py` and the auth / netguard code: not touched. No ESCALATE items.


### 2026-12-20 [Sonnet]: Phase N closed, test fix, Phase H (Devices) built; the device check is the user's
**N closed:** the user ran the Windows suite (1959 passed, 1 failed, the browser test included) and checked tabs, sections, all Appearance settings, zoom (PC and phone) and the hover preview with
screenshots. The one failure was a stale assertion of mine in `tests/test_tailscale_link.py` (it still looked for `loadAuthSessions(); loadPhoneLink();`, which phase N replaced with the section loaders);
fixed here and shipped again in this zip (the N zip did not include it). The G2 GUARD lines in that run said "Lucy Core is running, so this may be Lucy herself": a warning, not a failure; the E1 run
with Lucy stopped (2026-12-19) was clean.
**Choices (from the user):** the camera does **one thing**: a "Show her" button that sends one frame to the vision model; it is **off by default with a visible sign while on**.
**Built (H):**
- `ui/chat.html` / `chat.js` / `chat.css`: **Settings > General > Devices** (one self-contained section, 13th section; `devices` added to `SETTINGS_TAB_OF` and `SECTION_LOADERS`).
  Microphone and camera pickers (+ a speaker picker only where `setSinkId` exists, hidden elsewhere, so not on the phone browsers), mic **Test microphone** with a level meter, **Play a test sound**,
  camera preview with a red frame and a red "Camera on" sign, a question box and **Show her**.
  Choices are stored **per browser** in `lucy.devices` (id + name), never in `ui_settings.json`. A saved device that is not connected shows the default and says so (the choice is kept for when it returns).
  Names are blank until the browser has permission; the section says so and fills them after the first test.
- **The existing mic start uses the choice:** `openMicStream()` replaces the direct `getUserMedia` call (exact device id; an `OverconstrainedError` / `NotFoundError` falls back to the default with a toast; a blocked
  permission is not hidden by the fallback). Speaker: the voice `AudioContext` and the two `Audio` elements call `Devices.applySpeaker()`. **For the Opus phases A, G, J:** start from this `chat.js`; call `openMicStream()` for any new mic code.
- **Nothing starts by itself; everything releases:** the mic test and the camera run only while Settings is open, General is the shown tab and Devices is open. They stop on closing the section, switching tab, closing Settings, hiding or leaving the page, a track
  ending (unplugged), and a second press. The preview is emptied (`srcObject = null`) and hidden.
- **Show her = a new route, because the normal attachment route saves everything** (it writes `runtime/tmp`, ingests into the Library and caches the file in the chat). `POST /api/vision/glance` (new `routes_vision.py` + `glance.py`, behind
  `verify_api_key`, two include lines in `api.py`): the frame is checked in memory (JPEG / PNG / WebP by real header bytes, at most 2.5 MB, the page scales it to 960 px), put into ONE plain request to the loaded model (no tools, no stream, the persona text and a note
  that it is not saved), and dropped. One at a time (409 if busy). The module has no file, database, library, session or memory access and logs only "one frame answered"; error bodies are stripped of long base64 before they are shown. No model tool can use it.
  The answer is shown under the button as plain text (not added to any chat: a design choice for later, see below).
- `docs/DEVICES.md` (new).
**Tests:** `tests/test_glance.py` (42: the picture checks, the route and its limits and errors with a fake model, the HTTP request with a fake client, nothing on disk and nothing in the log, an `ast` check of the imports and names of the two modules, no model tool,
the markup and hooks) and `tests/js/devices.test.js` (38 in jsdom: nothing starts at load, the lists, per-browser storage, missing devices, the exact-id requests and fallbacks, speaker and its absence, the mic test and its meter, the camera lifecycle and every way it turns itself off,
Show her: one POST, the pixels freed, no storage or page element holds the picture, errors, double press). Updated for the new section: `tests/test_ui_appearance.py` (13 sections) and `tests/js/settings_ui.test.js`.
Whole suite here (Linux, offline tiktoken stub in a scratch copy only): **1982 passed, 18 skipped, 4 errors** (`test_avatar_control.py` reads `lucy_avatar/`, left out of the shared zip).
**Not checked (the user's part: real devices):** the pickers with your real microphones, speakers and cameras on the PC and the phone; that the chosen mic is the one that records in the voice button; the speaker choice on the PC (Chrome / Edge); the camera preview and its red sign;
**that the 4B / 12B really accept a picture** (both entries in `llm_manager.py` list an image part, mmproj; if "Show her" says the model could not read the picture, tell Claude the exact message); how long a vision answer takes; the phone (needs the https address).
**Check:** `.\lucy.ps1 test`; Settings > General > Devices: pick a microphone, press Test microphone (the bar moves, the red sign shows, Stop turns it off), pick it, close Settings, use the voice button and confirm it records from that mic; unplug it and use the voice button
(you get the default and a note); pick a speaker (PC) and play the test sound; Turn camera on (red frame and sign), press Show her with a question, read the answer, then close Settings and confirm the camera light goes out; do the same on the phone over https.
**Design choice left open (not mine to make):** should Lucy's answer to "Show her" also appear in the open chat (as a note that has no picture in it), and should Live mode (phase J) use the same one-frame route? Today the answer stays in the Devices section.
Sealed files touched: none. `agent_loop.py`, netguard, auth, safety: not touched. No ESCALATE items.


### 2026-12-20 [Sonnet]: Phase I handed to Opus (nothing built)
**Questions to the user:** can you run the n-gram check (I0)? Answer: the user does **not have n-gram yet** and asked to **give Phase I to Opus**. Which baseline? Answer: the evals already run, plus the speeds the user **observed in the app on
the llama.cpp servers Lucy starts: 12B about 27-30 tokens/s, 4B about 50-55 tokens/s** (eyeballed by the user, not measured by a script; `llm_stats.py` can give exact `gen_tps` per call).
**Baseline for Opus to beat (and keep):** speed as above; evals of 2026-12-19 (`--quick`, one run each): 4B 7/8 (`simple-math` fails: a model miss), 12B 8/9 (`python-calc` never ran: needs python set to auto, see the E log). **E2 is still open** (full runs, the long-chat case,
python-calc with auto, two more quick runs) and should be finished before the llama.cpp update, as the E log says. VRAM and time to first word were not recorded: Opus measures them in I1.
**What I did:** only this plan (escalation queue row, status row, this entry). No code, no setting, no llama.cpp change. Pointers for Opus are in the escalation queue row.
**State of Sonnet's Part 2 (order E, B, N, H, I):** E partly done (E2 open), B built (waiting for the user's phone check), N closed, H built (waiting for the user's device check), I handed to Opus.


### 2026-12-20 [Sonnet]: B and H closed, Phase N4 (code viewer) built; the browser check is the user's
**B and H closed** on the user's report (see the status table). **The user asked for N4** after trying Gemini: a code block should offer Code and Preview (HTML as a site), Download for every language, and later the same for images.
**Built:** `ui/chat.js` (`CodeView` + a new `enhanceCodeBlocks`; the same hook that already ran when a reply finishes, is stopped or is loaded from history), `ui/chat.css`, `src/lucy/preview_store.py` (new, memory only), `src/lucy/server/routes_preview.py` (new) + 2 include lines in `api.py`, `docs/CODE_VIEWER.md` (new).
- Block bar: language label, **Code | Preview** (HTML, SVG, or an untagged block that starts with `<!doctype html>` / `<html>` / `<svg`), **Copy**, **Download**, **Expand**. Code view first; nothing starts until Preview is pressed.
- **Download** for every block: HTML named from its `<title>` (slugged, 40 characters at most), SVG `image.svg`, else `code.<ext>` (about 60 languages mapped, `.txt` when unknown), with a matching type; made from the code in the page, nothing is sent to Lucy.
- **HTML preview** = `POST /api/preview` then an `<iframe sandbox="allow-scripts allow-forms allow-modals">` on `GET /preview/<id>`; the page only opens an address shaped like `/preview/<16-64 url-safe characters>`. The server answers with the same sandbox in its CSP, `connect-src 'none'`, `frame-src 'none'`,
  `form-action 'none'`, and no allow-same-origin / popups / top-navigation / downloads. **Why a server route:** Lucy's own page policy (`script-src 'self'` + nonce) would block every inline script of a generated page, and a page Lucy wrote must not run in her origin (S1). Both routes need your sign-in.
- **SVG preview** is an `<img>` from a blob (no scripts can run); **Expand** is a labelled modal dialog (Esc, x, click outside; focus returns to the button; fills the phone screen).
**Tests:** `tests/test_preview.py` (30: the store, the routes and their auth and limits, the exact sandbox headers, nothing on disk, an `ast` check of imports and names, the page code matches the server rules) and `tests/js/code_viewer.test.js` (36 in jsdom: what each kind of block offers, the sandbox attributes, five refused addresses,
errors in plain words, SVG, download names and types, the large viewer, hostile code shown as text). Whole suite here (Linux, offline tiktoken stub in a scratch copy only): **2012 passed, 18 skipped, 4 errors** (`test_avatar_control.py` reads `lucy_avatar/`, left out of the shared zip). The real-browser test is skipped here (no Chromium), so your `.\\lucy.ps1 test` is the one that counts.
**Not checked (the user's part, a real browser):** that a real generated page (like the Genshin one) runs its scripts inside the sandbox and looks right; very long pages; the phone layout of the bar and of Expand; the nested scroll inside a tall page; download names in Edge; the `:has()` padding rule on older browsers.
**Check:** ask Lucy for a small web page (one HTML file with a script, for example a counter), press Preview, use it, press Expand, press Download and open the file; ask for a short PowerShell script and see it as code with Download (`code.ps1`); ask for an SVG and press Preview; try the same on the phone.
Sealed files touched: none. `agent_loop.py`, netguard, auth, safety: not touched. One non-blocking review request for Opus is in the escalation queue (the sandbox limits).


### 2026-12-21 [Sonnet]: Phase M (MoE in the 12B slot) built; the first start is the user's
**Questions answered by the user:** replace, do not add; slot id and port stay (47821); "use the settings of the screenshot on the 12B" (Temperature 0.70, Reasoning OFF, Reading speed Fast, KV cache Q8, Voice Disabled), and Reasoning, KV cache and Temperature must keep working for the MoE; files are in `models\LLM\Lucy-MOE`
(`Epsilon-a4b-26b-IQ3_S.gguf` 10.6 GB, `Epsilon-a4b-26b-mmproj-Q8_0.gguf` 329 MB, `Epsilon-a4b-26b-dspark-Q8_0.gguf` 385 MB: an earlier set from August was pasted by mistake and ignored). The user's own start `.bat` (about 9 GB of GPU memory at 64k, 23 tokens/s instead of 47) is the source of the flags.
**What I found in the loader that mattered:** (1) the memory planner used the file size as what an unmeasured model needs, so a 10.6 GB file would be judged "needs 10.6 GB" and, with CieloVox loaded, Lucy would quietly load the 4B instead; (2) it refused to remember a measured use below half the file size, which is exactly a MoE with experts in RAM at a higher `--n-cpu-moe`;
(3) `_read_json` merged the defaults shallowly, so one manager's learned memory numbers leaked into the next (only visible in tests; fixed with a deep copy).
**Built:**
- `src/lucy/server/llm_manager.py`: an optional `"vram_mib"` hint on a model entry (used after a measured number, before the file size); the learned-memory key now also carries `:moe<N>` (a new `--n-cpu-moe` is learned again); the plausibility floor is 300 MiB for a model with a hint or with `--n-cpu-moe` / `--cpu-moe`; defaults are deep-copied. Models without these keep their old behaviour and keys.
- `src/lucy/moe_setup.py` (new) + `.\lucy.ps1 moe status | on [--n-cpu-moe N --vram-mib M --label --threads --threads-batch --folder --dry-run] | off`: finds the main model (largest `.gguf` that is not `mmproj` / `dspark` / `draft`) and the vision file, writes only the big slot's entry into `runtime\data\llm_models.json`
  (`extra_args` = `--n-cpu-moe 9 --no-mmproj-offload -t 8 -tb 16 -b 2048 -ub 512`, `vram_mib` 9500, temperature 0.7, label "Lucy MoE"), never writes the flags Settings owns (flash attention, cache types, reasoning, context, `-ngl`), keeps the undo data inside the file (`_before_moe`) and a copy `llm_models.json.before-moe`, refuses a damaged file, writes no BOM, is idempotent. `src/lucy/__main__.py`: the `moe` command and help line.
- No UI change: Settings already builds its dropdown, the preset text and the header from the model labels, and the logo follows the id.
- `docs/MOE.md`: commands, the table from each flag of the `.bat` to where it lives in Lucy, first start, tuning, the context question, what is not covered.
**Tests:** `tests/test_moe_setup.py` (22: finding files like the user's folder, the entry, every undo path, damaged and BOM files, the CLI) and 8 new ones in `tests/test_llm.py` (offload parsing, the hint order, the key per `--n-cpu-moe`, the planner no longer pushing a 10.6 GB file out, the learned floor, the real launch command built from the written entry with Reasoning, Reading speed and KV cache still switching it, two managers not sharing state).
Whole suite here (Linux, offline tiktoken stub in a scratch copy only): **2041 passed, 18 skipped, 4 errors** (`test_avatar_control.py` reads `lucy_avatar/`, left out of the shared zip).
**Not checked (the user's part, the real GPU):** that llama-server starts with these flags on the user's build; the real GPU memory and speed under Lucy's launcher (Reading speed **Fast** keeps an f16 cache with flash attention off: it may not fit, Lucy then retries in Compact and says so; the `.bat` ran Compact); vision with `--no-mmproj-offload`; CieloVox next to it; the memory number Lucy learns (`moe status` shows it); how the MoE's agentic quality holds in the real chat (the user's own tests said it beats the 12B).
**Check:** `.\lucy.ps1 moe on --dry-run`, then `.\lucy.ps1 moe on`, restart Lucy Core, select the model, say hello, attach a picture, check Settings still switch Reasoning / KV / Temperature, then `.\lucy.ps1 moe status`; try CieloVox voice at the same time; `.\lucy.ps1 moe off` to go back.
**Other things settled in the same conversation (no code):** the user's `voice-bench --stt` (2026-12-21): the **4B transcribes perfectly (0 % word error, 305 ms), the 12B returns `<|channel>thought<channel|>` loops (word error 18.0, 1109 ms)**: voice input through the 12B is broken as launched; the MoE has no audio part, so the speech engines of `docs/VOICE.md` matter more. `lucy_audio` (read from the zip, not run): its `server.json` lists only CieloVox 2.6 (tasks tts / clone / design, no ASR);
the engine supports Nemotron 3.5 ASR Streaming 0.6B, Qwen3-ASR, Moonshine, Parakeet and others (weights from `Xenna/audio.cpp-gguf` via `tools\model_manager_v2.py`), none installed. Models in that server load and unload independently (each has its own lazy flag and last-used time), so a speech model would not keep CieloVox loaded. The user will ask CieloVox's creator whether a separate small ASR module exists.
Open (Sonnet, small, waiting for the user): make the `llm` speech engine fail honestly instead of inserting the 12B's junk (strip the channel markers, report "no words heard"); set up one dedicated speech model and benchmark it.
Sealed files touched: none. `agent_loop.py`, netguard, auth, safety: not touched. Two Opus items are in the escalation queue (per-model context, the `dspark` file).


### 2026-12-22 [Sonnet]: Phase M, first start on the user's PC: Reasoning OFF gave no answer; probe and per-model reasoning setup added
**What the user reported (screenshots):** the MoE loads (Task Manager: 13.5 of 16 GB dedicated GPU memory, GPU 49 %, CPU 62 %), llama.cpp's own page on port 47821 answers a plain "hello" in 57 tokens at 20.5 tokens/s (reading 334 tokens/s on a 3,694-token prompt),
but in Lucy's chat the message stays on "Reading..." and with Reasoning OFF nothing ever comes; with Reasoning ON it answers after minutes of thinking. The user had already edited `moe_setup.py` (defaults `--n-cpu-moe 4`, `vram_mib` 12500, new `--allow-mmproj-offload` and `--extra-arg`): that edited file is now the base (uploaded copy, kept as is).
**Finding (not proven, no model here):** Lucy's OFF launch flags are `--reasoning off --reasoning-budget 0`. The 12B already showed the matching pattern in the 2026-12-21 speech test (`<|channel>thought<channel|>` repeated, word error 18.0): a model that starts a thought is closed at once by the budget, opens the next, and never answers.
The 4B (which does not start thoughts when off) is fine. A second possible cause is plain reading time: Lucy's prompt is long and the MoE reads at about 334 tokens/s with experts in RAM. Both look like "no answer".
**Built:**
- `src/lucy/server/llm_manager.py`: a model entry may carry `reasoning_off_args` / `reasoning_on_args` (launch flags that replace Lucy's default pair; `[]` = no flag) and `reasoning_off_request` / `reasoning_on_request` (fields added to every request while that setting is active, by `request_extras()`, so also the speech and "Show her" requests). Defaults unchanged for every other model.
- `src/lucy/moe_setup.py` (the user's version + mine): `moe on --off-mode lucy|flag-only|template` (default **template**: `--reasoning off` without the budget, plus `chat_template_kwargs: {"enable_thinking": false}` on each request) and `--on-budget N` (a cap on thinking when Reasoning is ON); `moe status` shows both; `moe probe` is a subcommand.
- `src/lucy/moe_probe.py` (new): `.\lucy.ps1 moe probe [--port --timeout --prompt-tokens --lucy-prompt-tokens]` sends 4 small requests to the running server (the question as Lucy sends it, template thinking off, template thinking on, a reading-speed test), classifies each (ok / marker-loop / empty / only-thinking / thinks-first / error), measures generation and reading speed and prints a verdict with the exact command to run. It sends no tools or files and changes nothing. A bug in my first classifier (it missed the loop because stripped markers glue "thought" together) was found by its own test and fixed.
- `docs/MOE.md`: the Reasoning-OFF diagnosis, how to read the probe, the table of the user's `.bat` against Lucy's real launch, and a note that 20.5 tokens/s at `--n-cpu-moe 4` against 23 at 9 is not explained by any flag I could find.
**Tests:** `tests/test_moe_probe.py` (31, with a fake llama-server that can be healthy, loop, answer only with the template switch, only think, read slowly, fail, or be down), `tests/test_moe_setup.py` (35: the user's defaults, each off mode, the thinking cap, the new options, `probe` as a subcommand), `tests/test_llm.py` (the per-model reasoning flags and request fields, defaults untouched, the entry never altered by callers).
Whole suite here: **2080 passed, 18 skipped, 4 errors** (`test_avatar_control.py`, the `lucy_avatar/` folder left out of the shared zip).
**Not checked (the user's part):** that `--reasoning off` alone (or with the template switch) makes the real MoE answer with Reasoning OFF; what the real probe prints; whether the template honours `enable_thinking`; the speed difference. **Next:** `moe on` (rewrites the entry with the new default), restart Lucy Core, say hello, `moe probe`; paste the probe and, if it still stalls, the first lines of `runtime\logs\llama_lucy-12b.log` (the exact launch line) and the Health panel's last `prompt_n`.
Sealed files touched: none. Open Opus items unchanged (per-model context, the `dspark` file, llama.cpp / n-gram).

### 2026-12-23 [Claude]: Lucy can rewrite her own personality
- Personality moved from `lucy.md` to `.core/personas/lucy_personality.md`. `lucy.md` keeps identity, habits, technical
  context and the honesty / behaviour rules, and stays sealed.
- New tool `update_personality` (no approval card, 5 per day, 4000 characters, old versions in
  `.core/personas/history/`). Blocked inside background jobs.
- Sealed file changed: `.core/personas/lucy.md`. The user runs `seal.bat` once.

### 2026-12-25 [Sonnet 5.6, on Opus tasks at the user's request]: C1, C2, D1 and the N4 sandbox review
- **C1:** new `room_device` route (change verb + device + colour). **C2:** more colour names, `#rgb`, light / dark, close names in the error; `ram`, `memory`, `graphics card` map to OpenRGB's types.
- **D1:** confirmed by reading `agent_loop.py`: a successful `update_plan` reset the stall counters. After 3 `update_plan` rounds that close no step (and no real tool works) the open steps are skipped and she must say what was not done. Claimed restarts / pushes now need a successful action tool.
- **N4 review:** see the escalation queue. Only `docs/CODE_VIEWER.md` corrected, no code.
- Tests: `tests/test_plan_trap.py`, `tests/test_room_colours.py`, one eval case (`lights-plain-words`, changes the real keyboard).
- Not checked: real models, real hardware, the user's trace.

### 2026-12-25 [Sonnet 5.6]: Phase F, first Tauri build
User: Windows only for now; keep remote images / fonts / styles in the code preview (N4 review closed). Quit from the tray stops everything, as today.
New `desktop_tauri/` (checklist in its README). Compiled on Linux with no warnings; start, restart (exit 75) and quit (exit 0) checked against a fake server. Not checked: the Windows build, tray, single instance, process kill, mic, drag-drop. `desktop/` is untouched.

### 2026-12-25 [Sonnet 5.6]: Tauri confirmed on the PC; hexagon loading screen
Fixed after the first runs: freeze when a window was built in an event handler; splash and main window needed the same WebView2 settings. User confirmed stop, restart, logs and close-keeps-running.
New splash: logo with a light running round its hexagon (waiting for the user's look). F3 (remove `desktop/`) waits for about a week of daily use.

### 2026-12-25 [Sonnet 5.6]: D2 migration 6; Phase A parked
A2 (ASR) parked by the user; he plans an audio mmproj for the MoE in January.
D2: his old table already had `rowid_ref INTEGER PRIMARY KEY`; migration 6 now renames it to `id`. Reproduced and tested with his CREATE statement; `tools/try_migration.py` dry-runs on a copy. D1: no `plan_nudge` lines in his trace, so the guard is still unchecked against the real case.

### 2026-12-25 [Sonnet 5.6]: Redragon phase (K) removed by the user
Keyboard is a Redragon K19 Pro; he sets Redragon lighting in the vendor apps. Lucy handles the GPU and motherboard only.

### 2026-12-25 [Sonnet 5.6]: Phase R
The user keeps every message kind. `proactive_control` already mutes each kind and reminders bypass the watchers. Added: greetings and check-ins wait while awareness says "away" (unless the chat was opened in the last 2 minutes). Phase Q parked.

### 2026-12-25 [Sonnet 5.6]: Phase G (and Phase S closed)
User: one saved avatar session, continued on reopen, hidden from the sidebar. Built: session `avatar-main` (also kept out of chat search, reflection, unprompted messages and the trace), mic in the avatar window using the one recorder, two bottom buttons on phones. The reported scroll problem did not reproduce in a WebKit render; the modal now uses 100dvh on phones. Not checked: phone, real mic, real avatar.

### 2026-12-25 [Sonnet 5.6]: hold-to-talk and two gaps for the endless avatar chat
Phone: round hold-to-talk button between Customize and Chat. Fixed: past 300 unsummarised messages the chat now compacts (only 400 reach the prompt); she can search the avatar chat's old messages from inside it. Known limits: a summary loses detail each round; if the model can't write it, a rough note of the user's messages is kept; one huge recent message can still overflow.

### 2026-12-26 [Sonnet 5.6]: Phase P1 started (Phase J waits for a duplex model, the user's choice)
User: Tauri Android app, web app stays as fallback. New `mobile_tauri/` (README has setup and checklist). `cargo check` passes on Linux; no Android build here. P2 (notifications) after the app runs on the phone.

### 2026-12-26 [Sonnet 5.6]: phone app feedback
The app builds and connects. Added: `tools/waker.py` + `install_waker.ps1` (port 47827, `/wake`), a 'Lucy Core is resting' screen with a turn-on button that starts her in the background; every mic is press to start, press to stop (silence auto-stop off, 30 s limit stays); the Android activity now stays clear of the system bars and keyboard. The hold-to-talk failure on the phone was not diagnosed.

### 2026-12-27 [Sonnet 5.6]: Phase L, Go `tsnet`
User first chose Rust; the official crate lacks HTTPS certificates and Serve, so he chose Go. New `tools/lucy_link/`, started by the waker. Proxy and header test pass here (standard library only); `main.go` (tsnet) was not compiled here. The normal Tailscale app stays as fallback.

### 2026-12-27 [Sonnet 5.6]: F3, Electron removed; Phase L dropped
The user skipped Lucy Link (no speed gain) and did not apply that zip. F3: `desktop/` removed after his go-ahead (earlier than the planned week); the page's `lucyDesktop` branches are gone, Restart / Stop use HTTP and the exit code.

### 2026-12-27 [Sonnet 5.6]: Phase P2, Firebase notifications
User chose FCM inside the Tauri app. Topic `lucy` (no device tokens to store), private text by default. Every delivered proactive message is pushed. Not built or run on a phone, and nothing sent to Firebase from here. Greetings / check-ins / notices still need an open window.

### 2026-12-27 [Sonnet 5.6]: desktop notifications, tray start, phone check-ins, speed-up switch, cleanup
The user will let Lucy build Phase O herself (in core, reviewed). Done: Windows toast for every delivered message (`no_desktop_notifications` turns it off); the phone's start opens the desktop app with `--hidden`; check-ins are made with everything closed when Firebase is set up; Settings has the n-gram switch; ruff is clean and the avatar tests skip without `lucy_avatar/`. Not run on Windows or a phone.

### 2026-12-28 [Sonnet 5.6]: Phase O, Google Workspace tools
The user asked me to build them after Lucy struggled. Eight action tools in `tools/google_apps.py`; see `docs/GOOGLE.md`. She could not have added an always-ask delete herself (the rule is in a safety file). Request shapes are checked against Google's bundled API descriptions; nothing was run against his account.
