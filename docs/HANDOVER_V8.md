# Lucy Core: handover notes (end of session 9 / V7, 2026-12-13)

Read this first, then `CLAUDE.md` (code rules), then `docs/LUCY_PLAN_V7.md` (V7's plan and the full session log; search
it when something is unclear). The V8 plan does not exist yet: write it with the user at the start of V8.

## What Lucy is
Lucy Core: the user's local AI harness on a Windows PC (Ryzen, RX 9060 XT 16 GB, Vulkan, a 3440x1440 ultrawide used as
two screens). Python FastAPI server (`src/lucy/server/`, port 47820), web UI (`ui/`), Electron desktop app
(`desktop/`), a WebView2 shell prototype (`desktop_shell/`, wry + tao), two chat models in llama.cpp (Lucy 12B on
47821, Lucy 4B = Gemma E4B on 47822), embeddings 47823, ASR 47826, the voice server `lucy_audio/` (C++, by the user's
friend Xenna, 47824), the avatar `lucy_avatar/` (Rust + Live2D, 47825). Phone: the web UI over Tailscale.

## Where we are (V7 done)
- Tests: 1825 passed on the user's PC after batch 4; the last batch (F + G + H + I) is in Claude's zip of session 9.
- V7 built: honest Full auto (G7), log-stream leak (G1), untrusted PC text (I1), compaction with a "Context compacted"
  line (A), hardware_info + no-guess nudges + tool-creation approval (B), side-thoughts + Thoughts panel (D), load
  levels / short answers under load (F4), time / room tone / stuck nudge (E), drag and drop, live sync between screens,
  Luxury theme, phone avatar bottom sheet (C), "why" / mood / dispute checks (F1-F3), streaming render throttle (G2),
  db lock timing (G4), dead settings (G5), share-zip (G6), doctor checks (I3), backups cover the new stores (I2).
- The user's real context is `-c 32768` now (a test value; normal is 64K): everything reads the real value.

## Open (carry into V8 or later)
- **Migration 6** still fails on the user's DB ("table messages_v6 has more than one primary key"): the old `messages`
  table declares a PRIMARY KEY on some column. Ask for its CREATE statement (cmd one-liner in the V7 log) and fix
  `db_migrate._m6_message_ids` for that shape. Ids work via rowid meanwhile (compaction uses rowid).
- **Themes**: the user does not like Oilslick / Luxury yet; handed to a Sonnet chat with `docs/SONNET_THEMES_TASK.md`.
  Check what came back before touching themes.css.
- **C2 shell**: works like Electron; the next step (tray, splash, start / stop, avatar window, installer) only if the
  user wants it. Mic in Electron AND the shell "not working properly" (fine in the desktop browser) -> V8 mic work.
- **B3 habit** (propose a tool after repeats): not built on purpose (no recurring job in the data). **B4** narration
  tuning: needs a week of `.\lucy.ps1 speed` "Honesty and narration" numbers. **A2** anchors: only if early facts get
  lost after compaction. **G3** (91 silent `except: pass`): only a few looked at (routes_chat's are request-parsing
  fallbacks); do it file by file when touching them. **H2** (split big files) and **H3** (polls -> events for tasks /
  awareness) not done. **I5** eval baseline + **I7** package / llama.cpp refresh: the user runs them (below).
- Remind once per session: revoke the old Google credentials (docs/SECRETS.md).

## V8 (the user's list, after his January finetune of both models)
Mic + ASR, live mode, mic input for Lucy Avatar, avatar chats saved as real sessions (not temporary), a dedicated mobile
app ("something like Tauri but for mobile": Tauri 2 can build Android / iOS apps from the same web UI; Capacitor is the
other common choice; explain both simply and do a risk analysis first).

## How the user likes to work (unchanged, follow it)
- Casual, short, lazy man's terms, an analogy when explaining; details in files. Tappable choices (2-4 options, max 3
  questions). "Answer first" = answer and wait. Risk analysis before risky builds.
- One zip per finished group of phases; a reported bug gets a small zip at once. Every zip: a table of every file and
  where it goes, a delete list, the steps (restart, seal.bat for sealed files, `.\lucy.ps1 test`, avatar / audio build),
  the updated plan attached, status table + session log updated.
- Honest about what could not be checked (FastAPI, Windows, GPU, audio, Electron, Rust builds, real hardware) and
  plain about own bugs. UI: look at screenshots before shipping; the user reviews with notes drawn on screenshots.
- Speed work starts by measuring; features by the plan's questions. Every feature gets a test named after it; break
  the code once on purpose to prove the test catches it. He types in cmd: say "type powershell first" when needed.

## Lessons from session 9 (the expensive ones)
- An endless stream route in the smoke test hung `.\lucy.ps1 test` for hours. Every SSE route goes into its SKIP list
  (a guard test checks it now).
- The first reading of a background sampler must not return "unknown" forever: wait for the first sample once.
- Read the user's real data before designing (A0: the "no compaction" assumption was wrong; one 85K reply in the
  protected tail was the real cause). Ask for the numbers, then build.
- A test that counts its own counter proves nothing: count the real work (G2 counts every markdown parse).
- Python docstrings with Windows paths: no `\ ` (backslash-space) or other bad escapes; compile with -W error.
- The sandbox has no FastAPI / pytest / httpx / Rust: the stand-ins (pytest shim, httpx over urllib, fastapi import
  stubs) worked; compare every test file on the user's original tree and on the changed tree, only new failures count.

## Useful commands on the user's PC
`.\lucy.ps1 test | doctor | evals [--only ID] | speed [--last N] | share-zip | backup | disk | room | voice-bench |
llama fetch|bench|use|rollback | avatar build|timeline|textures | audio build`

## For the user before V8 (a short list, no rush)
1. `.\lucy.ps1 evals` once with the 4B and once with the 12B (I5 baseline; the long-chat case is slow, run it alone:
   `.\lucy.ps1 evals --only long-chat-keeps-early-fact`). Paste the summary lines to Claude in V8.
2. Phone mic: `docs/PHONE_HTTPS.md` (Tailscale serve, 3 commands).
3. Migration 6: the CREATE statement (one-liner in the V7 log).
4. Monthly: `.\lucy.ps1 llama fetch` + `bench` (I7).
