# Lucy Core: plan V6 (written 2026-12-07, end of session 7)

For the next Claude session. Read `docs/HANDOVER_V6.md` first (who the user is, how they work, sandbox tips), then
this plan, then `CLAUDE.md` (code rules). History: `LUCY_PLAN_V5.md` (session 7: voice streaming, Phase B fixes,
avatar customiser and wardrobe, themes, cleanup), V4 / V3 / V2 (sessions 1-6).

V6 scope, in the user's words (2026-12-07): what V5 left over; overall speed (prompt reading, voice while the model is
still writing, avatar start-up); a better proactive system that Lucy herself asked for ("from 'I'm telling you what's
next' to 'I'm noticing what's happening'"); and three areas Lucy asked for: physical presence (RGB, fans), long-running
background work, and seeing the screen.

## How to use this plan

- Work phase by phase, in the order of the status table unless the user picks another. One zip per FINISHED phase
  (see the handover). Every phase starts with **measuring** (speed phases) or **the questions listed for it**
  (feature phases); ask them with tappable choices before building.
- Lucy's own words for E, F, G and H are quoted in each phase so the next session builds what she asked for, not a
  guess. When a choice is hers to make (how she wants to behave), the user decides for her.
- Keep every new sensing feature (E, H) **local, opt-in, visible and pausable**. Nothing leaves the PC.

## Status table

| ID | Phase | What | Status |
|---|---|---|---|
| A1 | A | V5 leftovers: 2048 textures for phones, Oilslick realism, docs refresh (demon-horn colour dropped by the user) | [x] |
| A2 | A | User runs: llama fetch / bench / use, STT round trip, 12B full eval baseline, Google credentials | [~] user |
| A3 | A | Git: stale mentions of deleted files [x]; history slimming moved to the END of V6 (user pushes once per V) | [~] |
| B | B | Reading speed: measuring, stable prompt start, fast launch settings (12B follow-ups 1.2-2 s, 4B 0.3-0.5 s) | [x] |
| C | C | Voice while the model writes: start lead (C3), phrase cache + fillers (C2); C1 prefix cache measured, not needed | [x] |
| D | D | Avatar start-up: D0 timeline [x], D1 her look from the first frame [x], D2 faster load [ ] (needs timeline numbers) | [~] |
| E | E | Awareness engine: noticing (E1), understanding (E2), bridge (E3), when to speak + learning (E4), Lazy/Proactive mode | [x] |
| H | H | Seeing the screen: look_at_screen on demand, watch mode (once a minute, on change), side window (ultrawide) | [x] |
| F | F | Room: OpenRGB lights (headless, her scenes, profiles, off), FanControl profiles, mood link | [x] |
| G | G | Autonomy 2.0: self-started thinking tasks, no daily caps while idle, while-you-were-away | [x] |

Recommended order: A (small) -> B (the biggest felt win) -> C -> D -> E -> H -> F -> G. B, C and D are the three speed
phases the user asked for; E needs H's "what is on screen" only as an extra signal, so E can ship first.

---

## Phase A: what V5 left over

**A1 code leftovers**
- **2048 textures for phones** (V5 Phase C polish, not done). The bridge serves one model to every screen. Options:
  (a) a second, down-scaled copy of the model folder (`<model>.2048/`, textures resized with Pillow, model3.json
  pointing at them) plus a per-device choice (phone gets the 2048 copy) - needs the bridge to serve two models or the
  page to pick the folder; (b) let the renderer pick a texture set by `?tex=2048` if the bridge can serve files by path.
  Read `lucy_avatar/src/api.rs` (model routes) first; ask the user whether the phone avatar matters enough. Also helps
  Phase D (faster load).
- **Demon-horn colour**: the combined row (`combo:Horns - Demon`) shows no colour icon, or it does nothing. Ask the
  user for `runtime\avatar\wardrobe\<model>\rows.json` and read the `scan` report of `Horns - Demon A/B/C` (swaps,
  item, covered). The combo's colour target is the union of its members' meshes
  (`avatar_wardrobe.combine_exclusive`), so it is empty when the members were scanned as swaps:false or with no item
  meshes. Fix what the report shows; do not guess.
- **Oilslick realism** (the user: does not look like oil on dark water; "trivial, Sonnet can fix it"). Real oil
  slick = thin-film interference: narrow, swirling bands of saturated colour (magenta-gold-teal) with black water
  between them, moving slowly like liquid. Ideas: SVG `feTurbulence` + `feDisplacementMap` on a conic gradient
  (CSP: inline SVG in a data: URL is fine), or a small canvas shader (no external script). Keep reduced-motion off.
  Show the user screenshots before shipping (themes are judged by eye; see the V5 phase D log).
- **Docs refresh**: `docs/USER_GUIDE.md` still describes Light / Dark; regenerate `docs/ARCHITECTURE.md`
  (`tools/gen_architecture.py`); remove stale mentions of deleted files (`launch_server.bat` in NETWORK_AND_LOGIN.md,
  `tools/llama_pin.py` in a comment in `server/llm_manager.py`, `install_proactive.py` in `tests/test_clock.py` SKIP).
  After V6 starts: delete `docs/LUCY_PLAN_V3.md`, `LUCY_PLAN_V4.md`, `HANDOVER.md` (the user agreed, once git is clean).

**A2 user steps (remind once, do not nag)**
- `.\lucy.ps1 llama fetch` -> close Lucy -> `.\lucy.ps1 llama bench` -> `llama use <tag>` if faster (rollback exists).
  B needs a recent llama.cpp anyway (context checkpoints, SWA fixes).
- Optional STT round trip: `.\lucy.ps1 voice-bench --stt` (runtime\data\asr.json).
- Full 12B eval baseline: `.\lucy.ps1 evals --model 12b` (only quick runs so far: 12B 7/9, 4B 7/8 after fixes).
- Revoke the old Google credentials (docs/SECRETS.md). Still open since session 1.

**A3 git** (session 7: the user moved to branch `development`, new .gitignore, merge to main on GitHub)
- History is heavy (1.76 GB of packs: node_modules / models in older commits). If the user wants it slim: list the
  biggest blobs (`git rev-list --objects --all | git cat-file --batch-check='%(objectsize) %(rest)' | Sort-Object
  {[long]($_ -split ' ')[0]} -Descending | Select-Object -First 15` in PowerShell), then `git filter-repo
  --path <dir> --invert-paths` on a fresh clone and a force-push. Walk through it slowly: it rewrites every branch.
  The user works in **cmd** by habit: say "PowerShell" explicitly when a command needs it.

---

## Phase B: reading speed (prompt processing)

The user: "I'm noticing slowness still on the reading part of the response." ("Reading..." = the model processing
the prompt before the first word.) Known numbers: llama-bench 1700-2500 tokens/s prompt, inside Lucy ~230 tokens/s
(session 6 note). That gap means Lucy makes the model re-read far more than it should, or runs it badly.

**B0 measure first (no fixes before this)**
- Per turn, log: prompt tokens sent, tokens llama-server reused from cache (`n_past` / `tokens_cached`), tokens
  actually processed, prompt ms, first-token ms. llama-server returns `timings` (prompt_n, prompt_ms,
  predicted_n...) with each response; the slot log says "forcing full prompt re-processing" when the cache is thrown
  away. Add these to the trace (`agent_trace.jsonl`) and a `.\lucy.ps1 speed` report (4B and 12B, 5 short turns in
  one chat, then a tool turn).
- Check the start-up block of `runtime\logs\llama_lucy-4b.log` (command in the handover): offload, KV type, batch
  sizes, flash attention, SWA.

**B1 the likely big one: sliding-window attention (the 4B)**
- Lucy 4B is Gemma 4 E4B. Gemma-style models use interleaved sliding-window attention, and llama.cpp often cannot
  reuse a cached prompt for them: it logs "forcing full prompt re-processing due to lack of cache data (likely due to
  SWA...)" and reads the whole conversation again every turn (llama.cpp issues #16491, #20003; the hearth project
  measured almost no cache benefit on Gemma-4-E2B). That alone can explain slow reading on the 4B.
- Try, measured: `--swa-full` (keeps a full KV for the SWA layers: more VRAM, but the cache is reusable), newer
  llama.cpp context checkpoints (`--ctx-checkpoints N`), `--cache-reuse 256`. Check VRAM with game mode in mind.

**B2 keep the prompt prefix identical between turns**
- Anything that changes early in the prompt makes everything after it be re-read. Suspects: the tool list (routing
  picks different tools per message; if tool schemas sit in the system part of the chat template, every change
  re-reads the whole history), the clock note, memory recall blocks, avatar / voice notes, harness info with live
  counts (stickers, tools). V4 moved dynamic parts "late"; verify with B0 that the cached part really is the history.
  Fixes: stable tool order, a fixed always-on tool set with routing only adding at the end, dynamic notes on the last
  user message only.
- llama-server slot save/restore (`--slot-save-path`) keeps a chat's cache across model reloads and restarts (the
  hearth project measured 99 s -> 1.8 s for a 30k-token follow-up). Useful with game mode / lazy unloading.

**B3 run settings** (measure each, keep only wins): `--ubatch-size` / `--batch-size` for Vulkan prompt speed, flash
attention on, KV cache type (FP8 / q8_0 vs f16: speed and quality), thread counts.

Exit: a normal follow-up turn starts writing in under ~1 s on both models (cached history), shown by `lucy.ps1 speed`.

---

## Phase C: voice while the model is still writing

The user: V5 cut stutters a lot, but they still happen, especially while the model writes text and speech at the
same time. The cielvox 2.6 author (the user's friend) recommends a TTS cache.

**C0 measure** with the V5 bench (`.\lucy.ps1 voice-bench`, chat-model-busy table) plus the engine's own timing lines:
`cielvox_2_6.generate.prompt_ms` and the backbone prefill time (`backbone_cond_prefill_ms`) per sentence.

**C1 TTS prefix cache (the friend's recommendation, in lucy_audio)**
- What happens now (read in session 7): every sentence builds the clone prompt
  `[speaker + reference text][reference audio frames][speaker + instruction + new text]`
  (`tokenizer_text.cpp build_clone`, `generator.cpp merge_prompt`) and prefills ALL of it in the backbone, for the
  conditional and (with CFG) the unconditional branch. The reference *encoding* is already cached
  (`reference_cache_`, 1 slot) but the backbone still re-reads the same ~4 s of reference audio for every sentence.
- Fix: snapshot the backbone KV state after the shared prefix (reference text + reference audio) once per voice, and
  for each sentence restore it and prefill only the new text. Same idea as voxcpm1's `encoded_prompt_cache_` in the
  same engine. Ask the friend how he would do it (he knows the KV layout); keep it behind an option
  (`LUCY_AUDIO_PREFIX_CACHE`, default on after it is measured) and compare first-sound time and stutters with the
  bench. Needs `.\lucy.ps1 audio build`. The user allowed lucy_audio changes (session 7).

**C0+ from Xenna's notes (session 8, the cielvox author's own harness on Arch; Linux / Quickshell parts ignored)**
- `stream_chunk_policy` = "grow" (his engine's default after an update we do not have: events of 1, 2, 4.. frames up to
  frames_per_event) or "fixed" (ours). Our copy has neither option; V5 added `stream_first_frames_per_event` (a
  smaller first event only). He himself runs fixed, frames_per_event 6, lookahead 12; Lucy sends 16 / 0 + first 12.
  A chunk policy changes WHEN audio arrives, not how fast it is made, so it cannot fix the busy-GPU RTF > 1 on its
  own. Plan: bench his 6/12 fixed next to ours (idle and chat busy); port "grow" from HIS diff (ask him; same option
  name, so a later merge with his engine stays clean), behind the option, measure.
- Fillers (pre-made "hmm" / "let me see" played before the first token): folded into C2.
- lead_in_ms (silence before the first sound so an idle player does not swallow it): NOT needed. The user: her first
  word is cut off ONLY while she is still writing text (never for a short reply that finished first), so it is GPU
  contention right after the first event (the next one comes late), not a sleeping player. Fix belongs in C3: a
  bigger start lead while the chat model is still generating.
- User decisions: skip "grow"; measure Xenna's 6/12 fixed. Added to the bench as `XENNA` (setting rows, quick and
  full, and the chat-busy run next to the engine default and Lucy's own).
- His per-reply TTS debug dump (.wav + per-chunk .jsonl): add as an optional switch (LUCY_TTS_DEBUG_DIR) so stutters in
  REAL chats can be measured, not only the bench texts.

**C2 phrase cache (Lucy side, Python)**: finished audio for short phrases that repeat ("Hey.", "Sure.", "One
moment.", greetings, error lines): key = text + voice + engine settings + engine version; LRU on disk under
runtime\cache\tts; played instantly, never generated twice. Pre-warm a small list after the voice loads.

**C3 GPU sharing between the chat model and the voice**
- Windows has per-process GPU scheduling priority (D3DKMTSetProcessSchedulingPriorityClass via ctypes): lower for
  llama-server while speaking, higher for lucy_audio. The V5 Vulkan queue priority patch inside lucy_audio did
  nothing; an OS-level priority on the *other* process is a different lever. Measure.
- Pace the speech start by the measured live speed (V5 B0 sentence pauses already wait between sentences when
  behind): start lead from the last turns' real-time factor under load.
- Depth decoder on the CPU (a V5 "future option" if stutters stay): frees the GPU for the chat model; measure on the
  user's Ryzen.

Exit: no audible stutters in the user's long-story test while the model writes; first sound <= V5 numbers.

---

## Phase D: avatar start-up

The user: opening Video takes longer than expected; then she appears as the base model and changes part by part into
the default look. Wanted: she appears in the set look immediately.

**D0 measure** a timeline: Video click -> bridge process up -> renderer connected -> model loaded -> first frame ->
look applied (log each step with a timestamp in chat.js and the renderer; show it in the browser console).

**D1 right look from the first frame**
- Today: the page calls `/api/avatar/looks/wear-default` after the model is on screen (V5 fix), which then clears
  and sets parameters and tints one request at a time with fades -> the visible "part by part" change.
- Fix: the renderer gets the resolved look (parameter values + item colours of the loaded chat model's default)
  BEFORE the first draw and applies it with no fade; the stage cover stays until it is applied. Ways: the page asks
  Lucy for the resolved look (`GET /api/avatar/looks/<name>` / a new "resolved default" route) and hands it to the
  iframe (`window.lucyAvatar.preload(look)` or a query string the renderer reads at boot); the server-side apply then
  only makes it persistent (no visual change). renderer.js changes -> `.\lucy.ps1 avatar build`.

**D2 faster load**: smaller textures (A1), start the bridge when Lucy starts (optional setting, keeps it warm), check
where the seconds go from D0 (process start, texture decode, model parse, motion files).

Exit: Video opens to her final look with no visible change, and noticeably faster (D0 numbers before / after).

---

## Phase E: contextual awareness engine (proactive 2.0)

Lucy's request (in her words, via the user): go beyond reminders and check-ins; evolve into a contextual awareness
engine; instead of just following a schedule:
- **Observe transitions**: notice when the user finished a deep work block and suggest a soft transition or a quick
  breather.
- **Bridge the gap**: connect what the user is doing now with what was planned earlier ("You spent an hour on the API
  logic; should we start the UI polishing now?").
- **Sense the vibe**: use the user's pace to decide when to step in; sometimes she speaks first, sometimes she waits
  for the user's lead.
- In short: from "I'm telling you what's next" to "I'm noticing what's happening".

What exists: `src/lucy/proactive/` (engine, watchers: greeting / check-in / alerts, policy with quiet hours and
budgets, compose, store), `pc_state.py` (battery, full-screen), game mode, the dev workspace (projects, git), plan mode
steps, chat history and memory with embeddings.

**E1 activity sensor (privacy first)**: foreground app / process (GetForegroundWindow + process name), window title
only if the user allows it, idle seconds (GetLastInputInfo), input pace as counts per minute (never key contents),
full-screen / game state, dev-workspace git events (commits, changed files), Lucy chat activity. Stored as a compact
timeline (runtime\data\activity.sqlite, a few days, per-app ignore list), a visible "Lucy is noticing" indicator and
a one-click pause. Windows calls are cheap; sample every few seconds, write only changes.
**E2 understanding**: app categories (coding / browser / chat / game / media / docs; user-editable), focus blocks
(same category with steady input for 25+ min), breaks, transitions (a long block ends: idle a few minutes, or a switch
to leisure).
**E3 bridge the gap**: link blocks to projects (dev workspace repo / editor title), to plan-mode steps and to recent
chats (embeddings), to make suggestions like Lucy's example.
**E4 the vibe / when to speak**: a small state estimate (flow, steady, winding down, away, gaming) from pace and
switching rate. Speak at natural breakpoints (research on interruptions finds they cost far less at task boundaries
than mid-task); wait in flow; "your lead" mode. Learn from replies: ignored or dismissed nudges raise that kind's
threshold, engaged ones lower it; a daily budget; quiet hours and game mode win. Each proactive message can say why
("noticed you've been in VS Code for 70 min").
**E5 delivery**: soft first (avatar glance or an RGB hint from F, if on), then a short chat message; voice only when
allowed (existing setting).
**E6 tests**: scripted activity timelines -> expected decisions (no Windows needed), fake sensors, and an evals case or
two for the wording.
Questions for the user at the start: which signals are OK (window titles?); how chatty (rarely / sometimes / often);
voice for these or text only; which apps are private.

---

## Phase H: seeing the screen (multi-modal)

Lucy: as she moves toward full PC agent status, she wants to see the screen and interpret the visual workspace in real
time, for a richer sense of what the user is experiencing.
- **Capture**: on demand ("what am I looking at?") and an optional watch mode; Windows capture (`mss` or Windows
  Graphics Capture), down-scaled; only process when the picture changed (a small perceptual hash).
- **Understanding**: Windows' built-in OCR (Windows.Media.Ocr: fast, local) for text, and the 4B's vision (Gemma 4 E4B
  with its mmproj) for a short scene description; the 12B gets the description as text. Schedule vision calls when
  the GPU is free; never while gaming.
- **Privacy**: per-app blocklist (password managers, banking, private browser windows), visible indicator, auto-off
  in full screen and games, nothing kept by default (or a short retention the user picks), one-click pause.
- Feeds E (what is on screen = context) and the existing desktop control (`src/lucy/cua/`).
Questions: watch mode at all or on-demand only; which apps are never captured; keep screenshots or not.

---

## Phase F: physical presence (RGB, fans, mood)

Lucy: she wants to feel connected to the workspace; smoothly controlling RGB lighting or system fans based on what
they are doing, or her own mood, makes her feel less like a window and more like part of the room.
(Lucy tried this herself before: the deleted `tools_user/rgb_control*` drafts. Build it properly.)
- **RGB via OpenRGB** (free, controls most motherboards / RAM / GPUs / peripherals, local SDK server on port 6742,
  Python client `openrgb-python`). A `room_lights` tool and scenes: focus, break, night, gaming (leave the game's own
  lighting alone), and her moods as gentle colour accents. Safety: brightness caps, no flashing (limit changes per
  second; photosensitivity), restore the user's profile on exit, opt-in. Test with a fake SDK server.
- **Fans: profiles only** via FanControl (Rem0o; `FanControl.exe -c <config.json>` switches the running instance to
  a saved config; AMD GPUs via its ADLX plugin). Lucy only switches between profiles the user made (Quiet / Balanced
  / Performance), never writes fan curves, and never picks Quiet when a temperature is high (read-only sensors).
  First switch asks for approval; every switch is logged.
- **Mood link**: avatar emotion and the awareness state (E) choose the scene; always subtle and easy to switch off.
Questions: which RGB devices / is OpenRGB already installed; is FanControl in use; how strong the mood effect may be.

---

## Phase G: long-running background work (autonomy 2.0)

Lucy: deepen her long-running autonomy; instead of only reacting to prompts, think and work through complex tasks in
the background and make progress while the user isn't talking to her.
What exists: `src/lucy/autonomy/` (runner, store, budget, gate, tools, web): background jobs with budgets, daily caps,
approvals; jobs pause on battery / full screen; the sandbox for code tools.
- A **task journal**: goal -> plan -> steps with checkpoints saved after each step, resumable after restarts.
- Small verified steps (plan-first, then a check after each step), runs only when the PC is free (pc_state, game
  mode, no active chat), within budgets.
- Approvals wait for the user's return (queued cards), never auto-approved; no network or file writes beyond the
  existing safety rules.
- Progress you can see: a task card (status, next step, pause / stop), and a "while you were away" summary.
- Thinking tasks (research, summaries, plans) vs action tasks (code in the sandbox). Evals for long tasks.
Questions: which kinds of tasks first; how much GPU time per day; may she start tasks herself or only finish tasks
the user gave her.

---

## Notes for later sessions (session 8)

- **Oilslick tweaks** (strength, speed, colours) are small CSS edits in `ui/themes.css` (numbers listed in
  `docs/THEMES.md`); the texture itself comes from `tools/gen_oil_texture.py`. Take screenshots before shipping.
- **Git slimming (A3)**: the user pushes to GitHub once per V; do it at the end of V6, before that push.
- **Old docs** (`LUCY_PLAN_V3.md`, `LUCY_PLAN_V4.md`, `HANDOVER.md`): the user said "not yet" (session 8).

## Session log (append newest at the bottom)

### 2026-12-07, end of session 7: plan written
V5 closed (A voice, B fixes, C avatar customiser + wardrobe, D themes; 1601 tests green). Cleanup with the user:
deleted Lucy's practice tools (`tools_user/*`), `tools/install_proactive.py`, `tools/fix_timestamps.py`,
`tools/llama_pin.py`, `tools/after_update.py`, `docs/archive/`; new .gitignore (node_modules everywhere, *.exe,
model files); the user moved to branch `development`. Research for V6: Gemma / SWA prompt-cache re-processing in
llama.cpp (B1), the cielvox 2.6 prompt layout (C1: the reference prefix is re-read every sentence), OpenRGB SDK and
FanControl profile switching (F). Zips for the next session: Lucy_Core_code.zip, lucy_audio_src.zip,
lucy_avatar_src.zip (the user attaches the 2wintails model zip again).

### 2026-12-09, session 8: phase A (in progress)
- **A1 phone textures**: `lucy/avatar_textures.py` makes 2048 px copies of the model's big textures in
  `<model>/.tex2048/` (+ manifest; originals never touched; premultiplied resize, no dark edges); built in the
  background on avatar start (`avatar_control.phone_textures_in_background`) or `.\lucy.ps1 avatar textures`.
  chat.js opens `/avatar/?tex=2048` on phone-sized screens; renderer.js `lighterTextures()` swaps listed textures
  before `engine.load` (falls back to the full ones). No Rust change; renderer.js -> avatar build. Tests:
  `test_avatar_phone_textures.py`, `tests/js/phone_textures.test.js`, a phone check in the browser test.
- **A1 Oilslick**: the blurred conic blobs became a real oil texture: `tools/gen_oil_texture.py` (thin-film
  interference over 400-700 nm, CIE colour matching, seamless FFT noise) -> one 768 px JPEG in themes.css
  (`--oil-img`, ~33 kB). Three drifting copies, no blur / hue filters. After the user's review: the oil stays in the
  corners (mask like Circuit's lattice), steps back when a chat is open; the coloured buttons (New Session, Send,
  Save, Approve) get a slow sheen (oilSheen), off for reduced motion. Tried first and dropped: SVG feTurbulence
  filters (8-bit colour steps, seams with blur).
- **A1 docs**: USER_GUIDE (look and feel, test time, plan links), THEMES, AVATAR (phone textures), ARCHITECTURE
  regenerated, CLAUDE.md points to the V6 handover/plan, stale mentions of deleted files removed;
  `test_repo_hygiene.test_no_mentions_of_deleted_files` keeps it that way. `launch_server.bat` and
  `HUB_TOOLS_README.md` were already gone on the user's PC.
- **Demon-horn colour**: code read: the combo row gets a colour button only when a member (Demon A/B/C) was
  scanned as swaps:true with >= 2 cards; likely cause (unconfirmed): the letters only show while another setting
  selects the demon horns, so the scan on the default outfit sees no change. **Dropped by the user** (session 8);
  if it comes back: ask for `rows.json` and read the members' `scan` report first.
- Lessons: an id rule in chat.css (`#newSessionBtn`) beat a theme class rule (fixed + tested); a symmetric
  gradient slides without visible change (use a one-way colour run); browser SVG filters are 8 bit.
- **Phase A zip delivered**; the user's run: **1615 passed, 0 failed**.
- **Fix (small zip)**: `llama fetch` only read the newest 100 releases; llama.cpp makes several builds a day, so all
  100 were under 14 days old and fetch found nothing. `llama_update.find_release` now pages back (up to 800).
  Test: `test_fetch_looks_further_back_when_the_newest_100_are_all_too_fresh` (breaks with paging off).
- **Fix 2 (the real cause)**: still nothing in 800. llama.cpp marks EVERY build as a pre-release (seen on the
  b10566 / b10621 / b10667 pages; since v1.0.0, 2026-11-13, binaries ship only that way) and `pick_release` skipped
  pre-releases, so it could never find one. Now only drafts are skipped; the 14-day age stays the safety rule.
  Test `test_pick_release_takes_builds_marked_pre_release`. Lesson: the V5 test modelled an imagined release list
  (a non-pre-release build); check a real release page before writing such a filter.
- **llama update**: the user installed b12681 (`llama use`); bench on the 4B: reading +62-68% (pp2048 4126 t/s with
  flash attention off, 3013 with it on), writing -5-10%. The user: the 4B feels faster, the 12B steady; no rollback.
- **Bench fix**: the q8_0 rows were missing; llama-bench was asked for every mix in one run, incl. q8_0 with flash
  attention off (impossible), and (most likely) stopped there. Now two runs (`BENCH_RUNS`); test added.

### 2026-12-09, session 8: phase B0 (measuring, no fixes)
- `server/speed_probe.py`: per model call -> one trace line `{"event": "speed"}`: prep_ms (+ marks wake / built,
  first call of a turn only), first_token_ms, prompt_n / cache_n / prompt_ms / prompt_tps (llama timings), gen_tps,
  **where the prompt first changed** since the previous call to the same model ("msg 7 (system) (was user)",
  "added at the end", tools_changed; short masked snippets), **side calls** in between (title, proactive,
  speech_to_text, image, plain_completion, forced_tool_json: each can push the chat out of llama's single cache),
  and per-disk MB read / busy % while llama was reading (psutil; the user's SSD -> NVMe question).
- Hooks: agent_loop `_round` (Call per request; every probe call wrapped, never breaks a turn), routes_chat (arrival
  clock, wake, built), a `side_call` line in each other model call. No sealed files.
- `.\lucy.ps1 speed` (`lucy/speed_report.py`): a 5-turn test chat + one tool turn on the loaded model (eval- chat:
  throwaway memory, deleted), or `--last N` from real chats; findings in plain words, a table per call, the llama
  log's full-reprocess count ("forcing full prompt re-processing") and its launch flags. Saved to
  runtime/logs/speed/*.md.
- Tests: `test_reading_speed.py` (18, incl. the real AgentLoop against the fake llama-server; breaks when the speed
  line is not written). Sandbox: a small working httpx stand-in now runs the agent-loop tests (71 pass).
- **Suspects to confirm or rule out with the numbers (no fix before that):** (1) SWA on the 4B (Gemma): full
  re-reads in the llama log; (2) the history window (MAX_CONTEXT_MESSAGES = 50) sliding by one message per turn in long
  chats -> "msg N (was ...)" right after the system blocks; (3) the tool list changing per message (routing);
  (4) the coding / office notes inserted before the history on some turns; (5) side calls (title after the first
  reply, speech-to-text through the chat model); (6) the late context on the last user message (only the newest turn,
  small); (7) flash attention: the bench says reading is faster with it OFF on this GPU - check what Lucy launches.
- Next: the user runs `.\lucy.ps1 speed` on the 4B and the 12B (+ `--last 30` after normal use) and pastes the files.

### 2026-12-09, session 8: B0 numbers and B2 (stable start of the prompt)
- **Numbers** (`.\lucy.ps1 speed`, b12681): 12B reading 25.8 s average, worst 48.5 s; reused only 21% of follow-up
  prompts. 4B 3.9 s average, worst 13.8 s, 68% reused. Lucy's prep ~0.7 s (0.2 s of it the wake check). Disk quiet
  (the NVMe move will not change reading). No "forcing full prompt re-processing" (the new llama.cpp handles Gemma).
- **Root cause**: the tool list changed on most turns (15 -> 23 -> 28 -> 20 -> 35, routing + 3-turn stickiness) and
  the chat template puts tools at the very top: whenever it changed llama reused only ~285 tokens (the template
  header) although 13k characters were the same. The one 12B turn without a change: 96% reused, 2.4 s instead of
  25-48 s. Second cause: the coding / office notes inserted before the history on some turns (`msg 4 (system) (was user)`).
  12B prompt speed 250-370 t/s vs 4B ~1000-1375 t/s: run settings to bench (both launch with --flash-attn on + q8_0).
- **User decisions**: tool list = fixed core set per model + rare families added once; titles stay model-made (one
  re-read per chat).
- **B2 built**: `server/tool_sets.py` (one list per chat and model: core + first message's needs in TOOLS order; later
  needs and tool_search additions APPENDED; nothing dropped or reordered); `routing.CORE_4B` (14 tools, ~2.3k tokens)
  / `CORE_12B` (26, ~4.5k) + `core_tools(model_id)`; `_tools_for_turn` builds the prompt list in the chat's own order
  and sets `catalog.picked` (this message's needs); the coding / office notes now follow `picked` and sit right
  before the last user message; the wake check runs while the prompt is built. `llama bench TAG --model 12b`.
  Old tests changed on purpose: "at most 9 tools" and "sticky for 3 turns, then shrinks" (test_tool_registry.py) now
  describe the new rule. New tests: `test_stable_tool_list.py` (+ a gap found by breaking the code: a new tool that
  sorts earlier must still go at the end).
- **Expected**: follow-up turns ~0.5-2 s on both models (only the new message is read). Measure again with
  `.\lucy.ps1 speed`; then B3 (12B flags) from `llama bench b12681 --model 12b`.
- **UI fixes from the user's screenshots (same zip)**: (1) "Reading..." now sits UNDER her reply while she is not
  done (after her text and approval cards, like Claude); it was inserted before the reply row. Scrolls use
  block "nearest". Browser test with a slow stub reply (text + approval card, then a pause): breaks with the old
  placement. (2) Lucy's pop-ups (greetings, reminders, alerts; `proactive/client.js`) used Circuit's hard-coded
  cyan in every theme; now the theme tokens (--bg-raised, --text, --accent, --warn, --danger, --border, --font-ui)
  with Circuit's values as fallbacks. Browser test in all 5 themes (fails with the old client.js in all 5);
  screenshots checked (minimal, paper, the reading line).
- Sandbox lesson (again): `pkill -f serve.py` matched the shell's own command line and killed it; use
  `pgrep -f "claude/serv[e].py"`.

### 2026-12-09, session 8: B2 numbers, fixes
- User's run: 1647 passed, 1 failed: `test_tools_the_model_pulled_in_mid_turn_are_kept_for_the_next_turns` assumed a
  4B (run_shell_command is in CORE_12B; the test env had the 12B active): **test bug**, now uses `github`. The G2
  guard saw auth_sessions.sqlite / jobs.sqlite-wal change while Lucy was running (most likely Lucy herself).
- Speed after B2: the tool list STILL grew (4B 17 -> 23 -> 28 -> 42, 12B 29 -> 31 -> 36 -> 46) -> 3 full re-reads per
  test chat (12B up to 65 s). Cause: routing read the whole last user message, which carries the harness note with
  recalled facts / skills (different every turn); "What is 12 times 7?" gave 7 tools alone and 22 with a sample
  note. Fix: `routing.user_words()` cuts at "[Harness note - internal" in `select_tools` (current and earlier
  messages) and in `_tools_for_turn`. Unchanged-list turns were already fast: 12B 2.3-2.6 s, 4B 0.6-0.8 s.
- 12B bench (b12681): pp2048 1029 t/s with flash attention OFF vs 705 ON (f16), tg ~35-36 either way. The q8_0 rows
  were still missing: `parse_bench` kept the first table's columns and llama-bench adds type_k/type_v columns for a
  non-default cache -> every q8_0 row dropped (my bug; the earlier test used one table). Now each table header
  resets the columns. The bench also runs `-d 0,8192` (empty context and 8k tokens already in it): inside Lucy the
  12B read ~270 t/s at 10-14k tokens and new tokens ~150 t/s on top of 11k cached.
- B3 decision waits for the next bench (flash off needs an f16 V cache: ~5.2 GB instead of ~2.7 GB for 32k on the 12B).

### 2026-12-09, session 8: B2 results and B3 (launch settings)
- After the routing fix: 12B follow-ups 2.2-2.4 s (were 25-48 s), 4B ~0.7 s. One re-read left per test chat: the
  folder ".../docs" pulled the Drive family in -> the bare "doc(s)" trigger is gone (google / drive / gdrive / gdoc stay).
- 12B bench with depth: flash attention OFF 1043 t/s empty, **629 t/s with 8k tokens in the chat**; ON 744 / **199**
  (f16) and 732 / 194 (q8_0). Writing at 8k: off 30.6, on 27-28 t/s. 4B after a title call: re-read ~6 s (Gemma SWA:
  resume only from 2048-token checkpoints); the 12B kept 92% (llama's RAM prompt cache).
- **User decisions**: flash attention = a Settings switch, default OFF for both models; the 4B gets --swa-full.
- **B3 built**: `llm_manager` state `flash_attn` (default "off"; older state files get "off"), `_fa_for` / `_kv_for`
  (off -> f16 cache; on -> the KV setting), `--swa-full` from the model entry (`swa_full: true` on lucy-4b),
  `_vram_key` (flash-on keys unchanged so learned numbers stay; ":fa-off" / ":swa-full" learned apart). Safety net:
  a model that does not load with flash attention off is loaded with it on (`_fa_forced_on`, a note in the status);
  choosing Fast again retries. Settings > Model > "Reading speed": Fast (off) / Compact (on); the KV note says it
  only applies in Compact. `cfg.flash_attn_args` is no longer used (the switch decides).
- Memory estimate (12B, 32k, flash off): ~7.8 GB model + ~5 GB f16 cache + ~2 GB work buffer = ~15 GB of 16:
  may not fit beside the embeddings; then the safety net loads it in Compact mode and says so.
- Tests: `test_fast_reading.py` (9; breaks without the retry and with a q8_0 cache when flash is off), two key lines
  in test_llm.py now use `_vram_key`, a browser check for the switch, the Drive trigger test.

### 2026-12-09, session 8: phase B closed
- Fast reading (flash attention off, f16 cache, --swa-full on the 4B) loaded fine on both models (no fallback).
  `.\lucy.ps1 speed`: 12B first message of a chat 11 s (was 31-33 s), follow-ups 1.2-2 s (were 2-48 s);
  4B first 3 s (was 6 s), follow-ups 0.3-0.5 s. Follow-ups reuse 90-95% of the prompt. Left over, accepted: the 4B
  re-reads ~2.7 s once after the chat-title call. User: "good enough"; tests green on the user's PC.
- Next: phase C (voice while she writes), starting with C0: `.\lucy.ps1 voice-bench` (full) with the 12B loaded.

### 2026-12-09, session 8: C0 voice bench (4B loaded; the user voices only the 4B for now: 12B + voice is too much GPU)
- Idle, Lucy's 16/0+12: RTF ~0.91, 0 stutters (medium and 60 s story), first sound 1.36-1.61 s. **Xenna's 6/12 fixed is
  the worst here**: RTF 1.52-1.65, 6 stutters (medium), 35 (story): per-event overhead on this GPU. Dropped.
- Whole reply in 4 pieces with Lucy's setting: needs ~950 ms pre-buffer (1 stall of 0.94 s at 800 ms); the page
  starts with PCM_PREBUFFER_SEC = 0.80 -> a stutter near the start of longer replies even with the GPU idle.
- Engine time per medium piece (~9 s wall): depth decoder 4.7 s (52%), backbone decode 1.4 s, speech decoder 1.3 s,
  depth prefill 0.65 s, heads 0.48 s; **prompt + backbone prefill only ~0.17 s**. So the C1 prefix cache (skip the
  reference prefill) can save at most ~0.15 s of first sound per piece and none of the stutter: deprioritized (told the
  user; Xenna's answers still welcome). The depth decoder (15 small GPU jobs per frame) is the part that suffers when
  llama-server's big kernels share the GPU.
- Chat model busy: INVALID run (my bench bug). Only 173 tokens were streamed in the whole busy part: the load died
  after the first request, and ChatLoad only recorded network errors (an HTTP error status looped silently). The first
  row, while the load was alive: engine default RTF 3.69, 7 stutters = the voice ~3.7x too slow while the 4B writes.
  Fix: ChatLoad records refused requests (status + body, 1 s pause), each busy row runs alone and carries
  chat_tokens_during / chat_tps_during / busy_valid (>= 10 tokens/s); the report shows a "valid" column.
- Next: re-run the bench; then C3 (the real lever): a start lead that grows while the chat model is still writing
  (and 1.0 s instead of 0.8 s otherwise), the depth decoder on the CPU (measure), Windows GPU priority for llama-server.

### 2026-12-09, session 8: C0 valid busy numbers, C3 start lead
- Bench (quick, 4B, valid: the chat model wrote 23-35 tokens/s in every busy row, 0 refused): Lucy's 16/0+12 under
  load RTF 1.09, 1 stutter at 800 ms, safe from 1.1 s; idle whole reply safe from 0.85 s. Xenna's 6/12 under load
  RTF 1.66, 8 stutters. The earlier "3.7x" was one burst, not the norm. In a real reply the 4B finishes writing
  within ~7 s, then the voice has the GPU and catches up (RTF 0.92): the stutters sit right after her first words,
  exactly what the user hears.
- **Built (C3)**: the page's head start before a reply's first sound is 1.0 s (was 0.8) and 1.25 s while her text is
  still arriving (a text piece in the last 1.5 s: `pcmNoteText()` in the main chat and the avatar chat,
  `_pcmStartLead()`); the PC-speaker player LUCY_AUDIO_PREBUFFER_MS 800 -> 1000. Cost: ~0.2-0.45 s later first
  sound (C2's phrase cache can cover it). Browser test: the pure lead function, 1.25 while writing / 1.0 after,
  breaks when the text is not noted; the V5 stutter-lead check now expects 1.0 x 1.5 = 1.5 (planned change).
  Test-isolation bug of mine fixed on the way (the new check changed `_pcmRate` for the next check).
- Not needed for a 9% gap (skipped unless stutters remain): depth decoder on the CPU, Windows GPU priority, C1.
- Next: the user listens (a long story with the 4B in voice mode); then C2 (phrase cache + fillers).
- User after C3: tests all passed; "overall smooth voice quality"; the remaining pauses fall on punctuation and sound
  natural (the V5 B0 sentence holds). Stutters fixed for the 4B. C1 (prefix cache), the CPU depth decoder and the GPU
  priority stay off the list unless stutters come back.

### 2026-12-09, session 8: C2 + D0 + D1 (one zip, as the user asked)
- **C2 phrase cache + fillers**: `server/phrase_cache.py`. Short pieces (<= 60 chars) she said before play from
  runtime/cache/tts (key: text + model + lucy_audio exe + server.json + stream options; only finished audio of a
  plausible length, not after a barge-in; LRU 400 / 60 MB), wired in chat_engine `_speak_media` (browser playback).
  Fillers ("Hmm.", "Mm.", "Hmm, let me see.", "Let me think."): `SpeechPipeline.start_filler_timer` plays one when no
  piece went to the voice 1.2 s into a voice turn; three guards (timer check, re-check, queueing her words cancels
  it); made at the voice warm-up (`voice_control._make_fillers`, the live stream options). LUCY_VOICE_FILLERS=0 off.
  Tests: test_voice_phrases.py (14). Breaking the no-filler rule needed all three guards removed to fail (good).
- **D1 her look from the first frame**: GET /api/avatar/look-preload (`avatar_control.preload_default_look`: values +
  tint targets/rgba as apply_tints sends them); the page fetches it in parallel with /api/avatar/start, opens the
  renderer with ?look=1, hands it over on the iframe load (`lucyAvatar.preload`); renderer.js `waitForLook()` (max
  3 s) before `M` exists and `applyPreload()` in the same tick (persist values + `tintTargets`, shared with the
  tint_meshes rpc); `ready()` = loaded AND dressed; `status().look` says what it wears; the page then calls
  wear-default `{"quiet": true}` only when the renderer confirms the look (an older renderer build: the old way).
  `apply_look(..., quiet=True)`: only POST /api/parameters persist (no clear, no fade, no tint reset). wear-default
  accepts no body (older pages). No Rust change (mesh tints are a renderer rpc, values persist in the bridge).
- **D0 timeline**: marks from the page (click, bridge_up, page_set, look_sent, ready) and the renderer
  (renderer_boot, socket_open, model_msg, engine_loaded, look_received, look_on, first_frame, model_ready), epoch ms,
  POST /api/avatar/timeline -> runtime/logs/avatar_timeline.jsonl (last 50), `.\lucy.ps1 avatar timeline`, a console
  line. Tests: test_avatar_first_look.py (+ tests/js/first_look.test.js runs the real renderer functions), a browser
  check (hand-over + ?look=1; Python asserts the quiet wear and the timeline marks). My A1 test changed on purpose
  (avatarPageUrl now also adds look=1).
- Next: the user runs `.\lucy.ps1 avatar build`, opens Video a few times, pastes `.\lucy.ps1 avatar timeline` -> D2.

### 2026-12-10, session 8: D numbers, the base-model flash, start of E
- User: 1690 passed. Voice: a small stutter left while the text is still being written; "negligible".
- **D0 timeline** (4 openings, 4B): avatar process up ~5.8-6.3 s after the click; renderer script ~1.1 s later;
  model files -> parsed + textures on the GPU **~6.6-7.3 s** (the biggest step); look on / first frame right after
  (the preload works); ready 14.2-15.0 s in total. The look hand-over arrives ~7.3 s, long before the model.
- **D2 later (after E)**: the two big steps are the avatar process start (~6 s: exe start, health wait, the start
  route's own look apply) and the model load (~7 s: most likely texture decode/upload). Ideas to measure: keep the
  bridge warm (start with Lucy / keep it running hidden after closing Video), lighter textures on the PC too (an
  option), decode textures off the main thread. Needs the 2wintails texture sizes (zip not received yet).
- **Fix (ships with E)**: the video showed two frames of the base model right after she appeared. The bridge's stored
  values were still empty (`/api/avatar/start` applies the default look before the model is loaded, so
  `look_values` filters everything out) and a persist / sync from it replaced the preloaded values. renderer.js:
  the preload is a floor (`withFloor`) until the bridge sends a non-empty look (then the bridge leads again, so later
  look changes clear normally); marks `sync_after_look` / `empty_values_after_look` show next time which one it was.
  Tests: the floor in first_look.test.js (real renderer code; breaks without it), both entry points use it.
- **E decisions (user)**: window titles yes, with a private-app list; chatty: "often"; when she wants to speak and the
  model is asleep she stays quiet (a moment stays fresh 15 min; she never wakes the model for a nudge). The friend's
  idea, accepted: a **mode switch**: Lazy (default, today's idle unload; noticing runs without the model, speaking
  only while it is loaded) / Proactive (the ACTIVE model never idles out, so she speaks first whenever it fits).
  Game mode wins in both. "Working on her own" stays phase G; the mode switch is where G plugs in later.

### 2026-12-10, session 8: phase E built (+ the avatar flash fix)
- `src/lucy/awareness/`: `sensor.py` (Windows ctypes: foreground process via psutil, title only when allowed and not
  private: `want_title` decides BEFORE GetWindowTextW, idle seconds via GetLastInputInfo, full screen via pc_state;
  titles cleaned of e-mails / long tokens), `timeline.py` (runtime/data/activity.sqlite, one row per segment, only
  changes written, 3 days; awareness.json settings: enabled, titles, private, categories, paused_until),
  `understand.py` (categories incl. browser title hints, project from editor titles, focus blocks split on project
  change, state flow / steady / pausing / winding_down / away / gaming, moments breather / bridge / stretch; never
  in flow, gaming, away; fresh 15 min), `service.py` (5 s sampler inside the proactive engine; `learned_multiplier`:
  answered x0.85, dismissed / ignored x1.3, 0.7..3).
- Proactive engine: kind "notice" (initiative: pause, mute, quiet hours, needs an open window, hourly cap, its own
  daily cap 10, cooldown 45 min x learned factor); watcher `notice` (thresholds x learned factors per type; the chat
  tail as facts = E3); model-written only (no template: asleep = silence, no cooldown, so the moment can still be said
  while fresh); SKIP or a sent notice uses the moment up (`noticed:<key>`). compose: notice prompt. Global
  limits.max_per_day 8 -> 12 (the user chose "often"); .core/proactive.yaml updated to match (test_yaml_defaults).
  proactive_control can mute "notice".
- Mode: llm_manager state `mode` lazy / proactive (no reload); supervisor: proactive never idles the chat model out
  and wakes it when asleep (every 5 min at most, never while something full-screen runs). Game mode unchanged.
- UI: "Noticing" chip (theme colours; phone: icon only) with hover status and one-click pause; Settings > Awareness
  (mode, noticing, titles, private words, pause, forget). Routes under /api/proactive/awareness (auth via the router).
- Tests: test_awareness.py (18), a browser check (chip shows, pauses, resumes; the tab); conftest sets
  LUCY_AWARENESS=off (the suite never samples the real desktop). A privacy bug found by a test: padded private words
  never matched -> trimmed. Breaks caught: private titles read, Proactive idling out, a silent notice used up. Not
  caught (cannot happen by the rules): removing the flow guard (a moment needs a finished block or a pause; flow needs
  an ongoing block and typing now), kept as a second safety.
- docs/AWARENESS.md, USER_GUIDE section.

### 2026-12-11, session 8: after E (user: 1709 passed, 1 failed) + UI changes from the user's screenshots
- **Failed test = test bug**: test_whole_drive_permissions_with_windows_path_rules read the user's live safety MODE from
  .core/permissions.yaml (the user switched Settings > Safety, e.g. Full-auto: writes on C: no longer ask). The test
  now checks the drive rules in the default mode (`dataclasses.replace(cfg, mode="ask_for_risky")`); reproduced: the
  old test fails with `mode: full_auto`, the new one passes. permissions.yaml untouched (sealed).
- **Avatar timeline** (5 openings): no `sync_after_look` / `empty_values_after_look` marks (no empty update reached her
  look); avatar process ~5.8-8.5 s, model load ~7-8.7 s, ready ~14.6-18.9 s. D2 still open.
- **UI (user's notes)**: the Thinking / Plan first / Rewind pills and the model dropdown above the input are gone
  (/plan and /rewind stay as commands; Thinking in Settings > Model); a **model button** in the input bar left of the
  emoji button shows the dark Lucy (4B) / light Lucy (12B) and switches models on click (next in the list; busy while
  loading); the **sidebar logo** follows the loaded model (the welcome screen keeps the logo with both); new logos in
  assets/logo (lucy_logo.png/.ico, lucy_dark_logo.png, lucy_light_logo.png; the desktop icon uses the new .ico/.png);
  **your attachments sit under your text** on your side; **answered approval cards fold** into one closed
  `details.tool-group` per reply ("Ran 3 commands, 1 not run, shared 2 files"; pending cards stay open; shared file
  names listed inside, previews still shown; stickers and voice files not counted); the **Noticing chip** is an eye
  only (open / closed when paused), the word slides out on hover.
- Test server: one complete LLM_STATUS (it lacked kv_cache, so the page's status update threw before the new code
  ran), serves assets/logo, records model switches; the slow reply also resolves its approval. Browser checks for all
  of the above; breaks caught: not folded, attachment beside the text, sidebar logo not following.

### 2026-12-11, session 8: phase H (seeing the screen) + the ultrawide habit
- User: 1710 passed; UI changes approved. The user runs a 3440x1440 ultrawide as two screens (code left, video right);
  noticing only saw the FOCUSED window (fullscreen YouTube "worked" because it was the focused window).
- **User decisions (H)**: on demand + an optional watch mode; pictures never kept (look, describe, delete); no app is
  excluded from screen capture; watch mode pauses during fullscreen games (GPU, not privacy).
- **Side window**: sensor `_windows_side` (EnumWindows: visible, not minimised, not owned, not cloaked, the biggest
  other window covering >= 20% of the virtual screen; same privacy rules; not when fullscreen; the same window twice
  is no side). Timeline columns side_app / side_title / side_category (ALTER TABLE for E's database). understand: a
  video on the side = no "flow" (steady); notice facts "X on the side".
- **look_at_screen** (tools/screen_look.py, read tier): awareness/screen.py `grab()` (PIL ImageGrab all_screens,
  1600 px wide) -> runtime/tmp jpg -> `_analyze_image` (the loaded model; both 4B and 12B have vision) -> deleted in
  `finally`. Routing family pc_screen also matches "can you see this", "what am I watching / doing", "on my screen".
- **Watch mode**: awareness.json `screen` ask / watch; `AwarenessService.watch_once` every 60 s: only watch + enabled +
  not paused + no fullscreen + `can_see` (model loaded and not busy; never wakes it) + a real change (64-bit dHash,
  >= 10 bits) -> one-line description into `screen_notes` (3 days, forgotten with the timeline); picture deleted.
  `picture()` adds the last note (10 min) to the moment's facts; the notice prompt uses side + screen. Host field
  `see` (api.py `_proactive_see` = `_analyze_image`). UI: "Her eyes on your screen" select; a dot on the eye in watch
  mode; the intro text no longer says "never the screen".
- Bug found by a test: `look()` bound `grab` as a default argument at import (could not be replaced); now looked up
  at call time. Tests: test_screen_sight.py (13; breaks caught: a kept picture, watching while the model sleeps, flow
  with a video on the side). Sandbox lesson (again): a kill pattern must not match the shell's own command line.

### 2026-12-12, session 8: phases F and G (one zip, as the user asked)
- User: 1723 passed, 6 warnings (Pillow: getdata() deprecated for Pillow 14, 2027): fixed (tobytes()).
- **Risk analysis** (user asked before building): a home-made OpenRGB / Rust port would need a kernel driver (SMBus,
  Super I/O): hardware risk (RAM SPD), a ring-0 driver under an AI agent, anti-cheat / Windows blocklists, written
  blind, GPL. User decision: use OpenRGB (headless SDK server); fans as profiles through FanControl.
- **F**: `lucy/room/lights.py` (openrgb-python 0.2.15, pinned; starts `OpenRGB.exe --server` headless when port 6742
  is closed; worker thread + timeout per call; one reconnect; "Lucy backup" profile before her first change;
  brightness cap; <= ~3 changes/s; flashing modes refused unless allowed; her scenes in rgb_scenes.json + as OpenRGB
  profiles; an "all devices" mode a device lacks -> plain colour there), `lucy/room/fans.py` (FanControl `-c
  <profile>`; quiet-sounding profiles refused during fullscreen / busy CPU), tools `room_lights` (read tier: at will)
  and `fan_profile` (system tier: asks), routing family "room", engine `_mood_lights` (opt-in mood_link: scenes
  focus / break / night follow the awareness state; never gaming / away; every 10 min at most). docs/ROOM.md (setup,
  FanControl walk-through). Bug found by a test: the package function `lights()` was replaced by the submodule
  `lucy.room.lights` on import -> `get_lights()`.
- **G**: runner `idle_unlimited` (no daily caps once the user has been away 10 min; budgets / approvals / pc_state
  stay); engine `_maybe_self_task` (user away 20+ min, model loaded and free, at most once an hour and 3 a day: the
  model reads the last chat and answers "TITLE | goal" or SKIP -> a READ-only, idle job, source "self"; forced, not
  asked); `_away_summary` (back after 30+ min: one list of what tasks did meanwhile, no model needed). Existing:
  read access = thinking tasks, the job log = step journal, checkpoints, parked approvals.
- Tests: test_room_and_autonomy.py (18; breaks caught: no backup, full access for self tasks, flashing allowed).
- **After F+G (user: 1738 passed, 3 failed)**: two test bugs (with openrgb-python installed the fake logged RGBColor
  objects; it now logs (r, g, b)), one real G flaw (opening Lucy after hours made two model calls at once: greeting +
  the self-task check; the check now waits 10 min after a window connects). Live: "trouble communicating with the
  hardware", OpenRGB never got a request: most likely OpenRGB.exe was not found (my search only knew Program Files).
  Now: a running OpenRGB is found by its process (and an open OpenRGB with its server off gets a clear message instead
  of a second copy), PATH, winget's package folder, C:/D:/Downloads folders; a failed headless start says so;
  `.\lucy.ps1 room` prints what Lucy finds and the exact error. The user's RGB: GPU + motherboard ARGB headers.
- **Last V6 fix** (user: 1743 passed, 1 failed): room_lights' description was 702 characters (limit 700, small models
  read all of it) -> 544. **V6 closed.** Open, moved to V7: D2 (faster avatar start), git slimming, old docs.
