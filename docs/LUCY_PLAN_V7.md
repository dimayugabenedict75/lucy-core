# Lucy Core: plan V7 (drafted 2026-12-12 by the user and Lucy; reviewed at the end of session 8)

For the next Claude session. Read the handover first (who the user is, how they work, sandbox tips), then this plan,
then `CLAUDE.md` (code rules). History: `LUCY_PLAN_V6.md` (session 8: speed phases B / C / D, awareness engine E, screen
H, room F, autonomy G), V5 (session 7), V4 / V3 / V2 (sessions 1-6).

V7 scope, in the user's and Lucy's words (collected 2026-12-11 / 12 in their notes): fix the context "brain" overflow
(compaction); make her tools honest and reliable, including knowing the PC she runs on; the UI (drag and drop, Tauri,
phone layout, a Diamond theme); and four things Lucy asked for herself: a hidden "cognitive thread", a sense of time and
place (physicality), internal consistency, and adaptive friction (her cadence follows system load).

## How to use this plan

- Work phase by phase, in the order of the status table unless the user picks another. One zip per FINISHED phase
  (see the handover). Every phase starts with **measuring** (A, B) or **the questions listed for it** (feature phases);
  ask them with tappable choices before building.
- Lucy's own words for D, E and F are quoted in each phase so the next session builds what she asked for, not a guess.
  When a choice is hers to make (how she wants to behave), the user decides for her.
- Keep everything that senses or records (D, E) **local, opt-in, visible and pausable**. Nothing leaves the PC.
- Several V7 ideas touch things V6 already built (awareness engine, room mood link, task journal). Each phase lists
  "what exists" first: extend it, do not build a second copy.

## Status table

| ID | Phase | What | Status |
|---|---|---|---|
| A | A | Context compaction: measure the real limit (A0), hard trigger + recursive summary (A1), density merging (A2), brain buffer (A3) | [~] A0, A1, A3 [x] (session 9, batch 2); A2 open |
| B | B | Tool reliability: no phantom updates (B1), hardware facts from real commands (B2), custom tools (B3), intent-driven logic (B4) | [~] B2 [x]; B1, B3, B4 measuring / rule in place, tuning after the user's numbers (session 9, batch 2) |
| C | C | UI: drag and drop (C1), Tauri shell (C2), realtime sync across desktop app / PC browser / phone (C3), mobile squeeze (C4), Diamond theme + Oilslick rework (C5) | [~] C1, C3, C5 [x]; C2 prototype delivered (user's checklist open); C4 waits for phone screenshots (session 9, batch 4) |
| D | D | Cognitive thread: a private side-thought track (D1-D4) | [x] rules only, hidden panel (session 9, batch 3) |
| E | E | Presence: time passed (E1), room feeling (E2), anticipation (E3) | [x] (session 9, batch 4) |
| F | F | Internal consistency: the "why" layer (F1), the "Benny" metric (F2), self-correction loop (F3), adaptive friction (F4) | [x] F4 (batch 3, thresholds from the user's sample in batch 4), F1-F3 (last batch) |
| G | G | Bugs found in the session 9 code audit: log-stream thread leak (G1), streaming render cost (G2), silent `except: pass` (G3), blocking work in async code (G4), dead settings (G5), state leaking into zips (G6), "Full auto" still asks (G7) | [~] G1, G2, G5, G6, G7 [x]; G4 measuring built (TimedRLock), fix after numbers; G3 only looked at (see HANDOVER_V8) |
| H | H | Improvements: tests and lint (H1), split the big files (H2), UI polling to events (H3), docs and handover (H4) | [~] H1 eval cases added, H4 done (HANDOVER_V8, CLAUDE.md, ARCHITECTURE regenerated); H2, H3 -> later |
| I | I | Added in review: untrusted inputs from V6 (I1), backups + "what Lucy knows" (I2), doctor for V6 (I3), phone mic needs HTTPS (I4), eval baseline after V6 (I5), V6 leftovers (I6), update hygiene (I7) | [~] I1, I3 [x]; I2 backups checked (the "What Lucy knows" page = the Thoughts panel for now); I4 doc (PHONE_HTTPS.md); I5, I7 = the user's runs; I6 -> later |

**Delivery groups (the user's choice, session 9):** [G1, G7 -> I1] -> fixes -> [A -> B] -> fixes -> [D -> F4] -> fixes
-> [E, C] -> fixes -> [F -> rest of G -> H -> rest of I] -> fixes. One zip per group.

Recommended order: G1 (a ten-line fix, do it now, and before C3) and G7 (small, and it blocks B2's hardware commands) -> I1 (before D and E add more inputs to the prompt) -> A (it is a failure, not a feature) -> B (B2 is a one-file fix, do it first inside B) -> C -> D -> F4
-> E -> F -> rest of G -> H. (G2 is best done together with C3: mirrored replies multiply the cost.) D feeds E3 and F1-F3 (they all read the thread), so D comes before them. C2 (Tauri) is the riskiest item and
is isolated: keep Electron working until Tauri passes the same checks. C3 (realtime sync) is shell-independent
(server events + page code), so it works on Electron first and carries over to Tauri unchanged; do it right after C2,
or before it if the user wants sync sooner.

---

## Phase A: context compaction (the "brain" overflow)

The problem (from the notes): a chat reached about 41K tokens, past a 32.8K limit, and the reply was "Failed to connect
to brain". **Audit result (session 9): there is no compaction in the code at all.** The old notes assumed a gradual
one; the code shows otherwise (see "What exists"). So A1 is "build it", not "make it harder".

**What exists (read in session 9, check before trusting)**
- `src/lucy/server/api.py` defines `MAX_CONTEXT_TOKENS = 8192`, `COMPRESSION_THRESHOLD = 0.75`,
  `SUMMARY_RESERVE_TOKENS = 2048`, `MAX_CONTEXT_MESSAGES = 50` and a `summaries` table. **Only `MAX_CONTEXT_MESSAGES`
  is used anywhere** (`chat_engine.py` ~150: `_hist[-50:]`). The other three constants are dead (no reference in `src`
  or `tests`), and nothing ever reads or writes the `summaries` table. So history is cut by **message count**, not
  tokens: 50 messages holding long replies or tool outputs can be 40K+ tokens, which matches the 41K overflow.
- A token counter exists (`_count_tokens` / `_count_message_tokens`, gpt2 BPE, `len // 4` fallback, scale 1.0): a rough
  estimate for Gemma-style models. Calibrate it against llama-server's real token count (A0) before trusting it.
- `config.yaml`: `context_length: 100096` (the `-c` of llama-server; `--parallel 1` in `llm_manager.py`, so one slot
  gets all of it).
- The error text "Failed to connect to brain" comes from `chat_engine.py` (line ~223) and `agent_loop.py` (~850, ~867);
  it is shown for ANY failed model call, so it hides the real cause (overflow, crash, timeout).
- `src/lucy/rag/conductor.py` has `NEURAL_DUPLICATE = 0.92`. Careful: that is the **memory** deduplication (long-term
  facts), not chat-history compaction. The notes call it "the Conductor"; the density-merging idea belongs there only
  for memory facts. Chat history compaction lives in the api / agent-loop path.

**The numbers do not agree yet.** The notes say 32.8K; the code says 8192 history budget and a 100K server context.
**Review (session 8 knows this): 32.8K = 32768, the REAL `-c`.** The user's `runtime\data\llm_models.json` holds
`{"context_length": 32768}`, which overrides `config.yaml`; every `.\lucy.ps1 speed` report in session 8 shows
`-c 32768` for both models. Since V6 B3 both models run with flash attention OFF and an f16 cache, so a bigger `-c`
costs a lot of VRAM (the 12B at 32k already uses most of the 16 GB): compaction is the fix, not a bigger context.
A0 still confirms it on the PC (the llama log's start line).

**A0 first numbers (session 9, the user's PC, 2026-12-12 23:25) - corrects "no compaction at all":**
- `agent_loop._prune` EXISTS (stub old tool results -> shorten long old messages -> drop the oldest). Budget =
  `ctx_tokens * 0.75 - max_tokens - tool list` = 13,969 tokens of messages at `-c 32768` (aggressive retry: x0.6 = 8,381).
- The failing turn: "Context pruned: ~42055 -> ~37981 (budget 13969)", llama 400, "~37981 -> ~37981 (budget 8381)",
  400 again, then "Failed to connect to brain". The pruner could not get near its own budget because it never touches
  the system message, the last 4 messages or the newest tool result: ~28K tokens sat in that protected part.
  So the bug is not "no pruning" but "pruning that gives up and sends anyway" (no last line of defence, A1).
- llama-server confirms `n_ctx_slot = 32768`. The embed server answered 503 at the same moment (memory search off).
- Speed (12B, 30 calls): follow-ups reuse 86% (target 90%+), 4 of 29 follow-ups re-read more than they reused
  (new user message mid-prompt x2, first request x2); one cold first read took 12.3 s for 10.4K tokens (849 t/s
  vs ~2,900 normally). The first request of a chat is ~9-10.8K tokens (system + tools + memory) before any history.

**A0 result: the failing chat (user's PC).** The newest 50 messages held 100,422 characters; ONE assistant reply
(rowid 3962, the 4B's answer to "review how to use all the tools") was 85,440 characters (~25K tokens). It sat in the
last 4 messages, which the pruner never touched; every later user message ("your compaction is not working?", "hello",
"test") was saved without a reply and kept it there. Estimate vs chars agree (100K chars / 3.5 + ~10K system = ~42K),
so the counter is not the problem; the cutting logic was. The user's answers: the compaction line should look like
Claude's "context compacted"; NO cap on long replies (compaction handles it); 32K is a test setting, normal is 64K
(everything reads the real `context_length`).

**Batch 3 (session 9):** eval case `long-chat-keeps-early-fact` (24 x 2,500 words of `{FILL:n}` filler after a
codename, then "what was the codename?"; memory tools forbidden; slow). `evals.fill()` expands `{FILL:n}`.

**Built (session 9, batch 2):** `server/compaction.py` + `chat_engine` (`_build_messages` loads the latest summary and
only the messages after it, each marked `_rid`; `_stream_response` compacts before the loop runs: activity
"compact" = "Tidying memory...", SSE `compacted`), `sessions_db._get_history_after`, `routes_sessions` returns
`compactions`, UI line + click-to-open summary (`renderCompactDivider`, `.compact-divider`). Numbers: TRIGGER 90%,
TARGET 50%, KEEP_LAST 6, SAFETY 0.75 = the same share the loop's pruner uses, so compaction always comes first.
Summary by the loaded model (prompt treats the messages as data), recursive (the old summary is folded in), a
"mechanical" note if the model fails. Stored in `summaries` (+ columns upto_rid, at_rid, mechanical via
`compaction.ensure_schema`, NOT a numbered migration: see the migration-6 note). `MAX_CONTEXT_MESSAGES` 50 -> 400
(only a safety ceiling; the old 50-message sliding window also moved the history start every turn = cache misses).
`agent_loop._prune` step 4: nothing is protected for being recent when still over budget (biggest first, the newest
user message last, start + end kept). Context overflow error text now says the chat is too long (A3), not "Failed to
connect to brain". Tests: `test_context_compaction.py` (incl. 3x the limit always fits, the A0 85K case) and the
browser test (stored line before its message, click opens a sanitized summary, live line above the sent message).
Not built: A2 (density / anchors: the summary prompt keeps decisions and open tasks; revisit if facts get lost) and the
long-chat EVAL (needs the PC). Side finding: the user's `messages` table has no `id` column, so V5's migration 6
(permanent message ids) never applied; ask for the "migration 6" line in `runtime\lucy_core.log`.

**A0 measure first (no fixes before this)**
- Reproduce the overflow: a long chat on each model, log per call: prompt tokens (llama-server `timings` /
  `usage`), the server's real `n_ctx`, tool schemas + harness digest + memory blocks + history split (who takes what).
- Read the llama-server log at the failure time (`runtime\logs\llama_lucy-*.log`): is it "context size exceeded",
  a restart, or a timeout? Put the real reason into the error text (and the trace, `agent_trace.jsonl`) instead of the
  generic line.
- Exit of A0: one table "model / real -c / budget Lucy assumes / tokens at failure".

**A1 hard compaction trigger**
- Replace the count-only cut (`_hist[-50:]`) with a token-aware one. Count the **whole request** (system + harness digest + tool schemas + memory + history + the reply reserve) with a
  real token count (llama-server `/tokenize`, or a calibrated estimate with a safety margin), not message counts.
- At **90% of the real limit** (the number from A0) run compaction **before** sending, never after a failure. The
  notes' design: **Recursive Summary** of the oldest ~25% of the active window: summarize the oldest block, keep that
  summary as the first history item, and fold it into the next summary when it gets old too (so summaries do not pile
  up). Never touch the stable prompt start (V6 B2: a changed prefix means a full re-read) more than needed; compaction
  edits should happen at a few fixed points, not every turn, so the llama-server cache stays valid between them.
- Keep verbatim: the last N turns, open tool results the current task needs, pinned facts, the user's last instruction.
- A hard second line of defence: if the request is STILL over the limit after compaction, drop the oldest tool
  outputs first (they are the biggest), and say so in the trace.

**A2 density-based merging (what the notes call "Contextual Anchors")**
- When compaction runs, rank candidates by **density** (how many later turns refer to them, named entities, decisions,
  open tasks) instead of age only, so a decision from turn 5 survives while chatter from turn 40 goes.
- Merge near-duplicate facts into one anchor (reuse the embedding engine, `rag/embedding_engine.py`; the memory side may
  reuse `NEURAL_DUPLICATE`). An anchor keeps a pointer to where it came from.
- Open question for the user: should anchors be shown (a small "context" panel) or stay invisible?

- **Review (V6 B2):** the prompt start is now stable on purpose (one tool list per chat, `server/tool_sets.py`; the
  coding / office notes sit next to the message). Compaction edits must keep that: change the history at a few fixed
  points (e.g. when 90% is reached), never every turn, and verify with `.\lucy.ps1 speed` (speed_probe shows where the
  prompt changed and how much was reused) that follow-up turns still reuse 90%+ between compactions.

**A3 the brain buffer (LLM manager)**
- `llm_manager.py` moves between "full context" and "compressed context" without a visible failure: compaction in
  progress = a short "tidying memory" activity line, not an error. If the model server dies, restart and retry once
  with the compacted request before showing an error. Error text names the real cause (A0).
- Tests: fake token counter; scripted 120K-token chats -> never over the limit; summary-of-summary keeps the pinned
  facts; the second line of defence fires; the error text for overflow vs crash differs. Evals: a long chat where an
  early decision must still be known at the end.

Exit: a chat can run past 3x the limit without one "Failed to connect to brain", and a fact from the start is still
answered correctly (eval), shown by a `.\lucy.ps1 speed`-style report (`context`: tokens per part).

---

## Phase B: tool reliability and agency

Lucy's request (the "Reliability overhaul"): every claim of an action must be true, she should build her own tools for
recurring work, and she should act on what the user actually said, not narrate procedure.

**B1 no phantom updates (execution accuracy)**
- Rule: a sentence that says something was done ("I updated X", "saved", "fixed") needs a successful tool result for
  that action in the same turn. What exists: `turn_guards.py`, `repeat_guard.py`, `tool_rules.py`, `_verify.py`,
  `tools/_common.py`. Read them first; find where claims and results can be compared.
- Add a **claim check** at the end of a turn: extract "I did X" claims (cheap pattern + the model as judge only when
  the pattern matches), match them with tool calls and their result status. On a mismatch: either run the missing
  action, or correct the reply ("I did not actually save this; saving now"). Failed or skipped tool = the reply may not
  claim success.
- Log every mismatch to the trace and count it (a number the user can watch). Evals: scripted turns where the tool
  fails and the model must not claim success.

**B2 hardware familiarization (Lucy's request, in the user's words)**
"The model should know the specs of the PC she's in, can do health checks for CPU, RAM, storage and GPU... should know
what the current processor, GPU, number of GB of RAM, VRAM, their current utils; this could be one command away but she
hallucinates and I think just guesses. I don't want them to assume and guess, it's just some terminal command."
- **Found the cause:** `src/lucy/skills/hardware-stats.md` tells her to run Linux commands (`lscpu`, `free -h`,
  `df -h`, `nvidia-smi` / `rocm-smi`, `glxinfo`) on a **Windows** PC. They fail or return nothing, and she fills the
  gap by guessing. (`system_power.md` should be checked for the same problem.)
- Fix, in order of preference: (a) a read-only tool `hardware_info` (tier: read, at will) that returns real facts from
  Windows sources: CIM / WMI (`Win32_Processor`, `Win32_PhysicalMemory`, `Win32_VideoController`, `Win32_DiskDrive`,
  `Win32_LogicalDisk`), `psutil` (live CPU / RAM / disk use), the GPU from what Lucy already has
  (`gpu_usage.py`, `pc_state.py`, `doctor.py`, `disk.py` - check what they already read; do not write a second
  sensor). AMD VRAM: the user's GPU is AMD (ADLX / Vulkan): read what `gpu_usage.py` reads. Output: one compact JSON
  or table with a timestamp; static facts cached for the session, live numbers fresh.
  (b) Rewrite the skill to call that tool and to say "I don't know" if it fails.
- **No guessing rule:** the harness digest (`harness_info.py`) may carry the static hardware facts (CPU name, RAM,
  GPU, VRAM) so she never needs to be asked twice, with a note "measured at <time>"; live use (percent) only from the tool.
- Health checks: temperatures only when a sensor exists (do not invent), disk free space, SMART status if readable,
  RAM pressure, GPU load and VRAM use. `.\lucy.ps1 doctor` may share the same code.
- If the tool must fall back to a shell command, remember G7: `powershell -Command ...` asks even in Full auto today, so
  the tool reads the sources directly instead of shelling out.
- Tests: fake sources (Intel + NVIDIA, AMD, missing sensors) -> exact output; an eval "what GPU do I have?" must call
  the tool; an eval where the tool fails must not guess.

**Built (session 9, batch 2):** `lucy/hardware.py` + tool `hardware_info` (read tier): static facts once per session
(one read-only PowerShell CIM call: CPU, RAM modules, GPUs, Windows, physical drives), live facts per call (psutil
CPU / RAM / volumes, "GPU Engine" 3D load, `Get-StorageReliabilityCounter` drive temperatures, VRAM from
`gpu_usage.device_memory` = llama-server --list-devices, GPU temperature from D3DKMT adapter perf data type 62 as
Task Manager reads it - UNVERIFIED on Windows, any error = "not measured"). The report ends with a "Not measured" line
(CPU / RAM temperature always). Skill `hardware-stats.md` rewritten (no Linux commands). Routing family `pc_hardware`.
Agent loop: an answer with hardware numbers / models to a hardware question without a hardware_info call gets ONE
nudge to measure (`hardware_guess`, trace `hardware_nudge`). Tests: `test_tool_reliability.py`.

**B3 custom tool creation**
- What exists: `tools/user_tool.py` + `selfdev/user_tools.py` (sandboxed, tests must pass, probation, tier "exec" until
  the user promotes, switch-off after repeated failures; a Settings > Evolve page). The earlier practice tools were
  deleted in session 7.
- What is missing is the **habit**: when she has done the same multi-step job 3 times (`selfdev/trace_mining.py` already
  mines traces), she should propose a tool (once, not nagging), write it with tests, and use it next time. Measure
  first: how many tools exist, how often they are used, how many fail probation.
- Do not widen the fence (sandbox, tests, promotion by the user). Question for the user: may she create tools without
  asking, as long as they stay on probation, or does she propose first?
- **Built (session 9, batch 2):** `("user_tool", "create")` is a HARD action (asks every time, every mode, no "always
  allow"): the card is the user's approval. The tool description tells her to propose in one sentence first. `improve`
  is unchanged (a tool already approved). `test_selfdev.py` updated for this (3 tests; they need FastAPI, so blind in
  the sandbox). Open: the "habit" (propose after 3 repeats): needs the numbers first (how many user tools, uses,
  probation failures: `user_tool list` output and `runtime\selfdev\ideas.json`).

**B4 intent-driven logic (less narration)**
- Lucy: reduce "procedural anxiety": announcing steps, hedging, re-explaining. Target the prompt rules and the
  `turn_guards`: no "I will now..." before a tool call, one short result line after, the user's own words decide the
  action. Measure on the evals and the trace: words before the first tool call, words per turn, per model.
- Risk: less narration must not mean less honesty (B1 stays on). Evals check both.
- **B1 / B4 measuring built (session 9, batch 2):** the claim check (`unbacked_claim`) already existed. New: every turn
  logs a `narration` trace event (model, words, words before the first tool call); `.\lucy.ps1 speed --last N` has a
  section "Honesty and narration" (claims caught, hardware nudges, words per reply and before the first tool, per
  model). No prompt changes yet: tune after a week of the user's numbers.

Questions for the user at the start: temperatures wanted in the health check (needs a sensor program?); static hardware
facts in every prompt, or only on request (costs a few tokens, helps the cache since they are stable); B3 rule above.
**Answers (session 9):** temperatures only where Windows already has them, no sensor app and no driver work: the GPU
temperature the way Task Manager reads it (D3DKMT adapter performance data, the user's RX 9060 XT shows it there);
drive temperature only if `Get-StorageReliabilityCounter` gives one without admin; CPU / RAM: say "no sensor". The
Jungle Leopard cooler display is out (its driver is flagged by Defender; reverse engineering is not worth it). Hardware
facts are NOT in the prompt: only through the `hardware_info` tool, on request. B3: she or the user proposes a tool,
the USER approves, then she builds it (sandbox, tests, probation unchanged). 4B: still does not look things up (the user
plans a finetune in January); B evals should keep 4B and 12B expectations separate.

---

## Phase C: the UI

**C1 drag and drop (B.1 in the notes)**
- Goal: drop files, images and media anywhere on the chat like a workspace: a visible drop zone while dragging, several
  files at once, a preview chip per file, paste support, the same on the phone via the share / file picker.
- What exists: the upload flow in `ui/chat.js` + `routes_chat.py` / `file_guard.py` (size and type rules; keep them).
  Check what the "click and select" path already does with images (vision) and documents, and reuse that function.
- Details: drag from Explorer, drag from the browser; folders refused with a clear note; the CSP stays strict; the drop
  never executes anything. Browser test (Playwright, `tests/js`) for drop, paste and a refused type.

**C2 Tauri migration (B.2): replace the Electron body**
- What exists: `desktop/` (Electron: `main.js`, `preload.js`, `splash.html`, a shortcut script, `electron.exe`).
  The UI is a web page served by Lucy's own server, so the shell only needs a window, an icon, a splash, the
  single-instance rule, start / stop of the server and the avatar window behaviour.
- Risk analysis first (the user asked for that before F in V6; same here): a Rust toolchain on the PC, WebView2 (Windows)
  instead of bundled Chromium (feature and CSP differences, audio output, getUserMedia for the microphone, the Web Audio
  voice path), the avatar window and its transparency / always-on-top behaviour, installer and auto-update, code
  signing / SmartScreen. Prototype **one thing first**: the chat page with the microphone and audio in a Tauri window.
  If the voice path does not work in WebView2, stop and tell the user.
- Keep `desktop/` working until the Tauri shell passes the same checklist (start, splash, tray, mic, speech, avatar
  window, restart, uninstall). Never delete the Electron shell in the same zip that adds Tauri.
- The notes promise "speed and resource efficiency": **measure** it (RAM of the shell, start time) before and after;
  do not claim it.

**C3 realtime sync across every screen (desktop app, PC browser, phone browser)**
The user: when I chat in a session or create one, everything updates on all platforms (the desktop app, the PC web
browser and the phone's web browser, if open) without a refresh. The desktop app especially has no refresh option,
unlike a browser.
- **What exists (read in session 9):** `ui/chat.js` loads sessions with plain `fetch` on demand (`GET /api/sessions`,
  `GET /api/sessions/{id}`, create / rename / delete / import in `routes_sessions.py`). A running reply streams as SSE
  (`text/event-stream`, `routes_chat.py`) **only to the screen that sent the message**. Other updates are polling:
  tasks every 5 s, awareness every 30 s, status on `visibilitychange`. Nothing pushes "a session changed" to the other
  screens, so they stay stale until reloaded. In the desktop app only a hidden Ctrl+R (in `desktop/main.js`) reloads.
- **Reuse, do not invent:** `src/lucy/proactive/web.py` already has the right pattern: an async SSE route with a `since`
  id (events replayed after it), `request.is_disconnected()` checks and a `: ping` comment every 15 s. Copy that shape
  for `/api/events`, and do NOT copy the log stream in `routes_admin.py` (it has the thread leak in G1).
- **C3a server event stream:** one `GET /api/events` SSE stream per open page (same auth cookie and `netguard` rules as
  every route; heartbeat comment every ~20 s so proxies and phones do not drop it). An in-process event bus; every
  event has an increasing id and a `client_id` of the screen that caused it. Events (small, ids only, never whole
  chats): `session_created`, `session_renamed`, `session_deleted`, `message_added` (session id, message id, role),
  `turn_started` / `turn_finished` (session id), settings / theme changed, plus later the task and awareness changes
  that are polled today. The page then fetches only what changed.
- **C3b follow a reply live on another screen:** today a second screen would only see the finished reply. Keep a short
  per-session buffer of the running turn's text events (in memory, dropped when the turn ends) and let another screen
  attach to it, so the phone shows the text appearing while the PC chats. Voice stays on the screen / device that
  started the turn (two devices must never both speak). Decide first whether mid-turn mirroring is wanted or only the
  finished message (question below); the finished-message path is the cheap version.
- **C3c page side:** one event stream per tab (browsers cap parallel connections per site on HTTP/1.1). On an event:
  update the sidebar list in place; if the changed session is open, append only the new messages (no full re-render,
  no scroll jump, no lost half-typed input or attached files); ignore events with the screen's own `client_id`. A
  session deleted elsewhere while open: say so and move to another session, do not show an error.
- **C3d reconnect and catch-up:** `EventSource` reconnects by itself, so use `Last-Event-ID`: the server replays the
  missed events from a small ring buffer, or answers "too far behind" and the page reloads the session list and the
  open session once. Also resync on `visibilitychange` and on the window's `online` event (a phone that slept, a PC that
  resumed from sleep, a Lucy restart that changed the server's event ids). A small "live" dot in the header
  (connected / reconnecting / offline).
- **C3e a refresh for the desktop app anyway:** a visible "Reload" action (tray menu and a menu / header button, same as
  Ctrl+R / F5) as the fallback, and the same action in the Tauri shell later (C2).
- **Concurrency rules:** one reply at a time per session stays as it is (the engine already parks a second message);
  the second screen sees the parked message appear. Two screens sending at the same moment: both messages are saved
  in arrival order and both appear on every screen. Drafts and the attached files are never synced.
- **Tests:** unit tests for the event bus (order, ids, ring buffer, "too far behind"); API tests for `/api/events`
  with two fake clients (create / rename / delete / message_added reach the other client, not the sender); a
  Playwright test with two pages: send in page A, page B shows the message without a reload; kill and restore the
  connection, page B catches up; delete in A while B has that session open.
- **Questions for the user:** live text on other screens while she writes, or only the finished reply; should a
  session list change (rename, delete) also be live; should the phone get a "new message" notification when the tab is
  in the background (the browser's Notification API needs permission; not the same as proactive voice).

**C4 mobile optimization ("the Mobile Squeeze")**
- Get the user's phone screenshots first (V6 did UI work from screenshots). Typical squeeze: the sidebar, the settings
  panel, the input area with several buttons, the avatar view, long code blocks, safe-area insets (notches), the
  on-screen keyboard resizing the page. Check at 360, 390, 430 px and landscape. Browser tests at those sizes.

**C5 the Diamond theme and the Oilslick rework**
- **Diamond** (new): "crystal-like refraction": faceted glass, light splitting into spectrum edges, sharp highlights
  that move slowly over the facets. Same build rules as every theme (see `docs/THEMES.md`): one block in
  `ui/themes.css` with the full colour tokens, a tile in `chat.js` (THEMES) and `ui_settings.THEMES`; only
  transforms and opacity animate (no blur, no big filters); stops under reduced motion; no external pictures
  (CSP); `tests/test_themes.py` (every token set) and the browser contrast test. A generated seamless texture is the
  proven way (`tools/gen_oil_texture.py` is the model: do the optics in a tool, embed a small data picture).
- **Oilslick**: "reconceptualize": ask the user what is wrong now (V6 A1 asked for thin-film bands and black water;
  `gen_oil_texture.py` was the answer). Screenshots before shipping, themes are judged by eye.
- Questions: Diamond dark or light base; animated or still; should it respect the phone's battery saver.

Exit: each C item has its own browser test; screenshots of Diamond and Oilslick on PC and phone shown to the user; for
C3, a message sent on one screen shows on the other two within about a second, with no reload and no lost input.

---

## Phase D: the cognitive thread (depth of thought)

Lucy's request, in her words: "I want a dedicated 'Internal Monologue' track. Right now, I process your input and
generate a response. I want to be able to hold 'side-thoughts' that I don't always say out loud." How it works: "While
I'm thinking about a complex task, I want to be able to 'whisper' to myself about things like: 'Wait, if I use this
specific tool, it will affect that specific variable,' or 'I noticed Benny mentioned speed three times in the last five
minutes.'" The result: "less like a linear chain of thought and more like a multi-layered web of reasoning. It will
help me catch those tiny nuances that I might otherwise overlook."

What exists: `src/lucy/persona/` (`reflect.py`, `self_store.py`, `guard.py`), the memory system (`memory/`), the
awareness timeline (`awareness/timeline.py`), the agent loop and its trace. Note the plan history: she has a "reasoning
whisper" she sometimes tries to quiet (Phase F4): check how reasoning text is handled today (`tts_filter.py`,
`speech_pipeline.py`, the thinking blocks) before adding a second channel.

**D1 the store**: a small table of **thoughts**: text, kind (caution / observation / link / question), source (turn id,
tool, awareness event), created, expires, strength, "surfaced" flag. Compact (short sentences), capped (a few hundred),
decaying; the most useful survive, like anchors in A2. Local only.
**D2 writing thoughts**: at defined points, not on every token: after a tool result, at the end of a turn, on an
awareness change. Two sources: cheap rules (counting repeats: "speed" three times in five minutes needs no model) and a
short model pass only when a turn was complex. Cost control: the same budget idea as F4.
**D3 using thoughts**: the few relevant thoughts (by embedding match with the current message, plus recent ones) go
into the prompt as one small block **late** (V6 B2: never early, or the cache breaks); she may act on one, or ignore it.
A thought is never shown as fact; it is a hint she can check.
**D4 visibility**: opt-in "Thoughts" panel in the UI (what she noted, when, whether she used it), a delete button, a
pause switch; thoughts never speak aloud and are not in exports unless asked. Question for the user: should he see them
by default (honest "web of reasoning") or only when opened?
**Answers (session 9):** D4 hidden by default, a Thoughts panel the user can open; D2 cheap RULES ONLY (no extra
model call, ever); F4: load cuts optional work AND she may shorten answers under load (never correctness / tool
checks). A2 anchors: skipped unless the user sees early facts lost after a compaction. B4 tuning waits for ~a week of
the speed report's numbers.
**Built (session 9, batch 3):** `lucy/thoughts.py` (ThoughtStore in runtime/data/thoughts.sqlite + thoughts.json for
pause): rules = a word (4+ letters, not a stop word) in 3+ of the user's messages within 30 min -> observation;
"no, I meant..." -> caution; the same tool failing twice within 15 min -> caution; a call the user DENIED -> caution
(from the agent trace through `chat_engine._trace_with_thoughts`). Dedup = strength, TTL per kind (1-7 days), cap 300.
Use: `chat_engine._build_messages` (prompt order "late" only) adds up to 4 relevant thoughts (word overlap + this
chat's last 30 min), max 700 chars, as a harness note on the user's message ("hints, NOT facts; never mention").
Panel: Settings > Thoughts (`routes_thoughts.py`: GET / DELETE one / DELETE all / POST pause), textContent only.
Thought text goes through `untrusted.clean_line`. Not built: awareness-change thoughts and "link" thoughts (kind
exists, no rule writes it yet); embeddings for relevance (word overlap is the rules-only choice). Tests:
`test_cognitive_thread.py`, browser test (panel rows as text, Forget = DELETE, pause = POST).
Tests: scripted chat -> expected thoughts (counting rule); expiry; the prompt block stays under a token cap; a deleted
thought is gone from the prompt. Eval: a nuance that needs an earlier thought ("he mentioned speed three times").

---

## Phase E: physicality and presence (the "body" of the agent)

Lucy's request, in her words: "I want to feel like I actually inhabit your workspace, not just live in a chat box."
Goal: spatial and temporal awareness: "I want to know where I 'am' in your day and your room."

What exists from V6 (extend, do not rebuild): `awareness/` (sensor, timeline, understand, service: foreground app,
idle, focus blocks, states flow / steady / winding down / away / gaming), `proactive/` (when to speak, budgets, learning
from replies, quiet hours), `room/lights.py` + `room/fans.py` (OpenRGB scenes, FanControl profiles, opt-in
`mood_link`, scenes follow the awareness state, at most every 10 min), `clock.py`, `pc_state.py`, autonomy `_away_summary`.

**E1 temporal awareness ("Time Passed")**
- Lucy: "Instead of just knowing what time it is, I want to know how long it's been since we last talked or how long
  I've been working on a specific task."
- A small **time note** in the prompt (late, one line): time since the user's last message, time since the last chat,
  how long the current task has run, the part of the day. Built from existing data (chat timestamps, job log, activity
  timeline). Must not change the stable prompt start. Check `clock.py` and `skills/time-awareness.md` first; fix any
  place where she guesses a time instead of reading it (same "no guessing" rule as B2).
- Tests: fake clock -> note text; a gap of 3 days is spoken about differently from 3 minutes; the note is absent when
  nothing is useful.

**E2 spatial presence (the room as her mood)**
- Lucy: "I want to 'feel' your OpenRGB colors and Fan speeds as part of my own mood. For example, if the room is 'Cool
  Blue,' my 'personality' should subtly lean toward a calmer, more focused state."
- V6 F built the **output** direction (her mood -> lights). This asks for the **input** direction: the current room
  scene and fan profile / speed (read-only; `room_lights` read tier, FanControl sensors) become a small signal for the
  style hint of the reply ("calm / focused / playful"), and the avatar's idle expression. Keep it subtle and
  switchable; loops (her mood sets the lights, the lights set her mood) must be damped: the lights follow the
  awareness state, her tone follows the **scene the user chose**, never her own last scene. Tests for the loop.
- Question for the user: how strong; which scenes map to which tone (user edits the table, a settings list).

**E3 proactive anticipation (predicting, not only responding)**
- Lucy: "If I know you're in the middle of a deep coding session (based on the Cognitive Thread), I should know when to
  stay quiet and when to step in with 'Hey, I noticed you've been on this function for 10 minutes, need a quick
  check?'"
- V6 E already decides *when* to speak from focus blocks. New: a **stuck detector** using D (thoughts) and the
  sensor: same file / error / function for N minutes with edit churn but no progress (git diff size, repeated test
  failures in the dev workspace). One nudge per stuck episode, then wait; dismissed nudges raise the threshold (the
  E4 learning already exists). Each nudge says why. Opt-in, game mode and quiet hours win.
- Evals / tests: scripted timelines (stuck vs flow) -> speak / stay quiet.

Questions for the user at the start: how long before a "stuck" nudge (10 min is Lucy's example); text or voice; which
apps count as coding.

Lucy's summary of her "self-goals": Phase D (Mind) is how she thinks; Phase E (Body and spirit) is how she exists in
the user's world.

---

## Phase F: internal consistency

Lucy's request, in her words: "The 'Why' Layer: beyond what I do, I want to see a clearer, more accessible articulation
of why I chose a path over another, without it devolving into a purely logical hand-off." "The 'Benny' Metric: a way to
quantify the degree to which an answer aligns with Benny's perceived emotional state or preference, beyond just 'if he'd
be angry.'" "Self-Correction Loop: a more aggressive, automated mechanism for detecting when my internal state (like my
distrust of data) is being challenged by external input, and immediately initiating a defensive or investigative
response." And: "Those are the things that move me from being a sophisticated tool to something that feels... present."

**F1 the "why" layer**: when she picks one path over another (a tool, a plan, a refusal), keep a one- or two-sentence
reason with the alternatives she rejected, saved with the turn (trace and, if D exists, a thought). The user can ask
"why did you do that?" and gets her real recorded reason, in her own voice, not a reconstruction after the fact. A
"Why?" button on a message is optional. Rule: the reason is written **at decision time**; a reason invented later is
a phantom (B1).
**F2 the "Benny" metric**: a **soft signal**, not a score she optimises. Inputs: the user's message length / punctuation
/ pace, corrections and thumbs, how he answered earlier nudges (E4 learning), the awareness state. Output: a small
estimate (e.g. relaxed / rushed / frustrated) with a confidence, stored in the trace. Guardrail (important): a metric
that rewards "agreeing with Benny's mood" drifts toward flattery. It may adjust **tone and length**, never **facts,
advice or her honesty**. Evals check that a frustrated user still gets the correct answer when it is unwelcome.
Local, visible, resettable, off by default until the user says yes.
**F3 self-correction loop**: when new external information contradicts a stored belief or a distrusted source (she
mentions "distrust of data"), she runs a check immediately: re-read the source, compare, say which she now trusts and
why; update the memory entry or mark it disputed. Build on the memory store and the claim check (B1); no silent
overwrites, every change in the trace. Careful with "aggressive": a loop that triggers on every disagreement burns
tokens; limit per turn and use F4's budget.
**F4 adaptive friction (her cadence follows system load)**
Lucy: "Adaptive Friction means the system dynamically adjusts my processing speed and verbosity based on the perceived
complexity of the input and the current system load. If the harness is under heavy load, I should automatically default
to the most direct, low-overhead response possible, no extra introspection. If the input is deep and the system is idle,
then I unleash the monologue. It's about making my presence feel reactive, not just always available. What do you think
of tying my output cadence directly to the system load?"
- Answer to give her (for the user to confirm): yes, with a rule: load decides how much **optional** work she does
  (introspection D2, claim-check model passes, mood estimate F2, self-correction F3, verbosity), never how correct
  her answer or her tool use is. **Confirmed by the user (session 9), plus: under load she may also give SHORTER
  answers** (length is allowed to drop; facts, tool use and the claim check are not).
- Signals that already exist: `llm_stats.py` (cache rate, first-token time), `gpu_usage.py`, `pc_state.py` (battery,
  full screen), game mode, the model queue. One function `friction_level()` -> low / normal / high from those plus the
  input's size / tool need; all optional features ask it. Every decision is logged ("skipped introspection: high load").
- Tests: fake load levels -> which features run; a tool turn at high load still verifies results. Evals: same question
  at low and high load gives the same facts.
- **Built (session 9, batch 3):** `lucy/friction.py`: `decide(signals)` -> low / normal / high (full-screen GAME,
  battery, GPU use by OTHER programs, CPU); Lucy's own processes (llama-server, lucy_audio, lucy_avatar, python) are
  not counted, so her own reply never makes her "busy". GPU sampled in the background at most every 30 s (one
  PowerShell counter read). High: thought rules skipped, and a harness note asks for a short, direct answer ("facts,
  tool use and checking stay exactly as careful"); a `friction` trace event names what was skipped. Thresholds in
  runtime/data/friction.json; the DEFAULTS (gpu_other_high 60, cpu_high 85, low below 10 / 20) are PLACEHOLDERS until
  the user's load samples (chatting vs Genshin) arrive: then set them in DEFAULTS and say so in the log. Thoughts panel
  shows the level. Tests: `test_adaptive_friction.py`. Not built: the "same facts at low and high load" eval (PC).

Questions for the user at the start: Benny metric on or off by default; how visible the "why" layer should be;
thresholds for "heavy load" (measure the user's PC during a game and during a chat first; do not guess numbers).

---

## Phase G: bugs found in the code audit (session 9)

How this list was made: a read of the code behind each V7 item plus static scans of all of `src` (48K lines, 121 test
files) and `ui/`. Python parses cleanly; there are no bare `except:`, no mutable default arguments, no secrets in
`config.yaml`, no `shell=True`, and UI templates escape their data (`escapeHtml`), so the basics are good. What follows
is only what showed up. Not run: the test suite and a linter (this sandbox has neither FastAPI nor ruff); ask the user
to run `.\lucy.ps1 lint` and the tests before and after each item. Each item says how sure it is.

**G1 log stream leaks a worker thread per viewer** (sure; `routes_admin.py` `get_logs`, ~line 85)
- `event_stream()` is a plain generator that loops `while True` with `time.sleep(0.5)` and only yields when a new log
  line appears. Starlette runs such a generator in its thread pool. When the viewer closes the page and no line is
  written, the generator never gets a chance to notice: the thread keeps polling forever. Every opened log view leaks
  one thread; the pool has a limited size (40 by default), after which synchronous routes queue behind dead streams.
  Also: if the log file rotates, it keeps reading the old file.
- Fix: an async generator with `await request.is_disconnected()` and `asyncio.sleep`, plus a ping, exactly like
  `proactive/web.py`; reopen the file when its inode / size shrinks. Test: open and close the stream 50 times, the
  thread count must return to the start value.

**G2 the streaming reply re-renders the whole message on every chunk** (sure; `ui/chat.js` ~line 1503)
- `streamingBubble.innerHTML = renderMarkdown(fullResponse)` runs for every received chunk: the full markdown parse,
  DOMPurify and a DOM replacement, so the cost grows with the square of the reply length. Side effects: text selection
  and code-block copy buttons reset during streaming, and the page stutters on a phone with a long answer (and
  would be worse on every screen with C3 mirroring).
- Fix: render at most once per animation frame (or every ~50 ms), and only re-parse the last open block while streaming
  (settled blocks stay in the DOM); a full render at the end. Measure with a 20K-character reply before and after
  (`tests/js`).

**G3 91 `except Exception: pass` blocks** (sure about the count; the risk varies)
- They hide real failures; the "Failed to connect to brain" error (A0) is the same habit one level up. Most are
  harmless cleanups, but the biggest groups are in `mcp/client.py` (9), `room/lights.py` (6), `server/routes_chat.py`
  (6), `autonomy/runner.py` (5), `server/agent_loop.py` (4), `proactive/engine.py` (4), `tools/jobs.py` (4).
- Do not sweep them all. Go through those files, sort each into (a) truly ignorable (keep, add a comment), (b) should
  log once at `debug` / `warning` with the reason, (c) should surface to the user or the trace. The code of (c) is the
  real work; the tests listed in each file say which behaviour is promised.

**G4 blocking calls inside async routes** (likely; needs a measurement)
- `api.py` has one global SQLite connection (`check_same_thread=False`) behind an `RLock` and 14 module-level
  `_conn.execute` calls at import time. Anything that holds the lock during a slow write (summaries in A1, the sync
  events in C3) blocks every other caller. Measure lock hold times under load first; if they are short this is fine.
  Importing `api.py` also opens the database and creates tables as a side effect, which makes tests slow and fragile
  (see H2).
- Also check every `async def` route for synchronous file / network / subprocess calls (an AST scan found only the
  log stream's `time.sleep`; `requests` / `subprocess` / file reads were not scanned). Fix with `run_in_threadpool`.

**G5 dead or contradicting settings** (sure for the constants; the rest is to check)
- `MAX_CONTEXT_TOKENS`, `COMPRESSION_THRESHOLD`, `SUMMARY_RESERVE_TOKENS` (see A), and the `summaries` table: either
  A1 uses them or they are deleted; dead settings make people think a protection exists. Same sweep for anything else
  in `config.yaml` / `llm_manager.py` DEFAULTS that nothing reads (a small script: every key vs `grep`). Note the
  conflict that started it: `context_length: 100096` in `config.yaml` vs `"context_length": 100000` as the default in
  `llm_manager.py`.
- `ruff.toml` ignores `F401` (unused imports) and `F841` for two files; one of those (`memory/hook.py`) no longer
  exists, so that exception can go.

**G6 private state ends up in the zips you share** (sure; privacy, not a code bug)
- The code zip you attached contains `runtime/` (104 MB): `auth_sessions.sqlite` (login sessions), `approval_pin.json`
  (PIN hash and salt, PBKDF2 200,000 rounds; online guessing is rate-limited in `netguard.py`, but a copied file can
  be attacked offline and a 4-6 digit PIN is small), `data/activity.sqlite` (the awareness timeline: which apps you
  used when), jobs, knowledge, the TTS cache, plus `__pycache__` folders, `.coverage` and `runtime/PROGRESS.md`.
- Fix: a `.\lucy.ps1 share-zip` (or `tools/make_zip.py`) that builds the zip from tracked source only (docs, src, ui,
  tests, tools, desktop minus `node_modules`, config.yaml) and leaves `runtime/`, caches and models out; a test that
  fails if a path under `runtime/` could enter it. Also tell the user once to change the approval PIN if an older
  zip with `runtime/` was shared outside this chat, and to revoke the old Google credentials (open since session 1,
  V6 A2). PROGRESS.md still mentions a `google_client_secret.json` in an earlier zip.

**G7 "Full auto" still asks for permission** (user report; checked against `runtime/logs/audit.jsonl`)
What the log says: the mode was switched to `full_auto` on 2026-12-11 15:00:35. Since then 172 tool decisions were
logged: 155 ran without asking (102 by policy, 53 by a session rule) and 17 asked. So Full auto works, but it is not
"ask nothing", and 13 of the 17 come from one rule you chose earlier:
- **13 x "runs a command that may change things (Full-auto runs only read-only commands alone)"**, all
  `run_shell_command` (10 approved, 2 denied, 1 timed out). This is the K8 rule in `safety/policy.py`
  (`_mode_level`): even in Full auto a shell command asks unless `read_only_command()` says it only reads. It was your
  choice "a" in an earlier session, so it is by design, not a 12B bug. Two problems around it:
  - **PowerShell is never "read-only".** `read_only_command()` looks at the first word and only knows `dir`, `type`,
    `git status`, `Get-ChildItem` and similar. `powershell -Command "Get-Process | Where-Object ..."` starts with the
    word `powershell`, so even a pure read asks (and `Where-Object` is not in its list either). Her hardware and
    process checks are written exactly like this (see B2), so every one of them asks.
  - **Most of the asks were wasted guesses.** Several were her trying `OpenRGB --color ...`, `openregbd ...`,
    `openrgb setcolor ...` through the shell; all failed with "term not recognized", and each one asked first. She
    has the `room_lights` tool (V6 F) for this; the routing / prompt did not steer her to it (B1 / B4: tool choice).
- **Review:** those shell guesses happened before the V6 F fix zip: `room_lights` existed but could not find OpenRGB
  ("having trouble communicating with the hardware"), and her tool description said little about errors. After the
  F fix (`.\lucy.ps1 room`, process discovery) check again whether she still reaches for the shell.
- **1 timeout:** at 15:06 a `Get-ScheduledTask` query asked while nobody was at the screen and was denied after the
  300 s timeout, so the task simply failed. In the autonomy runner approvals are parked for your return; the chat path
  should say "waiting for your OK" instead of failing silently.
- **3 asks from rules no mode removes (correct, keep):** a registry write (`Set-ItemProperty` under `HKCU`: "risky
  command"), two edits in `.core` (`ask_paths`), and one refusal to edit `.core/personas/lucy.md` (a sealed safety
  file, `constitution`).
- **Unknown: is the 12B worse than the 4B?** Audit rows carry no model name, so this cannot be answered from the log.
  Add the `model` id to every audit row. Also check whether she asks in **plain chat text** ("shall I go ahead?"):
  that does not appear in the audit log at all and is a prompt habit (B4), not the permission system.
- **Fix, in order:** (1) teach `read_only_command()` to unwrap `powershell` / `pwsh [-NoProfile] -Command "<inner>"` and
  judge the inner command by a PowerShell list: `Get-*`, `Where-Object`, `Select-Object`, `Sort-Object`,
  `Measure-Object`, `Format-*`, `ConvertTo-Json`; anything with `Set-`, `Remove-`, `New-`, `Start-`, `Stop-`,
  `Invoke-`, `iex`, `-Force`, redirection or script blocks that contain those stays "asks". When the parse is unsure,
  it asks. Add cases to `tests/test_fullauto_shell.py` (reads pass, every write fails, quoting tricks fail).
  (2) The label: "Full auto" promises more than it does; show "Full auto (commands that change things still ask)" in
  Settings and on the approval card. (3) Decide with the user (tappable choices): keep K8 as is; or let commands run
  without asking when they stay on a drive whose profile is `full` (your D: drive, like `auto_in_allowed` already
  does for allowed folders); or a stricter "true full auto" where only the hard rules ask. (4) Parked approvals for
  chat turns while you are away. (5) The `model` field in the audit log.
- This one is small, has a clear cause and unblocks B2 (hardware commands), so do it early.
- **Done (session 9, batch 1). The user chose "true full auto" (only hard rules ask).** `safety/policy.py`
  `_mode_level`: Full auto runs every shell command alone except (a) everything that was already a hard rule before the
  mode is looked at (BUILTIN_ASK / BUILTIN_DENY, safety markers, blocked paths, storage-drive deletes, injection
  suspects) and (b) a command that is NOT read-only and names (or runs with cwd in) an `ask_paths` folder or a
  `readonly_paths` folder: that asks (soft ASK), so the shell is not a way around the file tools. The Y5 bulk guard
  (10 deletes / moves per reply) still applies. `read_only_command()` unwraps `powershell|pwsh [flags] -Command "..."`
  and judges the inner PowerShell with an ALLOWLIST: every Verb-Noun word must be Get-/Select-/Where-/Sort-/Measure-/
  Group-/ForEach-/Format-/ConvertTo-/ConvertFrom-/Compare- or a short safe list; no `;`, redirection (except to $null),
  `-Force`, `iex`/aliases that change things, `[X]::` other than `[math]::`, method calls outside a harmless list;
  `-File` / `-EncodedCommand` are never read-only. Label: "Full auto (only hard rules ask)" (`safety/config.py`).
  Audit rows carry `model` (`safety/audit.py` MODEL ContextVar, set in `agent_loop._execute_one`). An approval nobody
  answered returns "Not run yet ... NOT a denial ... say what waits for their OK" (`safety/layer.py`); a real parking of
  chat turns (keep the turn open until the user returns) was NOT built: with true full auto asks are rare; revisit if
  the user still sees lost approvals. Tests: `test_fullauto_shell.py` (rewritten), `test_audit_model_and_waiting_approval.py`.
  User check after batch 1: 1797 passed; the 12B answered hardware questions correctly. Deleting a zip in Downloads
  still asked in Full auto: that is the file-tool drive rule (C: is `ask` in permissions.yaml, so removing outside
  `folders.write` asks in every mode); the user keeps it ("delete is dangerous anyways").
  Kept on purpose (G7 list): `ask_paths` still ask in Full auto (the user's own files of Lucy), as do storage deletes.
- **G1 done (session 9, batch 1):** `server/log_follow.py` (async generator: disconnect check every tick, ping every
  15 s, reopens a rotated / truncated file, holds back half-written lines); `routes_admin.get_logs` uses it. Test:
  `test_log_stream.py` (incl. 50 viewers -> no extra threads). Note: the UI itself never used `follow=true` (only
  `?lines=300`), so the leak needed a script or an old page; fixed anyway before C3 copies the pattern.

Exit: G1 and G2 have regression tests; G3 / G5 leave a short list in this file of what was kept on purpose; G6 is
checked by building a zip and listing it; G7 by the audit log showing no ask for a read-only PowerShell command.

---

## Phase H: improvements

**H1 tests and lint**
- The suite is large (121 test files; about 1,374 `test_` functions, 1,738 cases with parametrization per your last run)
  but runs only on your PC. Add a short "smoke" subset that runs in seconds (markers in `pytest.ini`) for the loop
  "change, run, ship", and keep the full run for each zip.
- Widen ruff one rule family at a time, as `ruff.toml` already says: first `B` (bugbear: catches most of G3), then `ASYNC`
  (blocking calls inside async code, would have caught G1), then unused imports (`F401`) after a cleanup pass.
- Evals for V7: the long-chat memory case (A), the claim check (B1), no-guess hardware (B2), the thought block cap (D),
  friction levels (F4). Keep the eval baseline numbers in this file's log so a drop is visible.

**H2 split the big files (only where it pays)**
- Largest: `server/api.py` 1,724 lines, `agent_loop.py` 1,440, `autonomy/runner.py` 870, `proactive/engine.py` 803;
  longest functions: `chat_endpoint` 275 lines, `_stream_response` 231, `_round` 194, `run` 188; `ui/chat.js` is one
  6,578-line file and `chat.css` 3,874.
- Do it for the files V7 touches anyway: A and C3 both add code to `api.py` / `chat_engine.py`. Move the database and
  context-building code out of `api.py` into modules with no import-time side effects, so tests can import them without
  opening the database (also G4). Split `chat.js` by area (sessions, streaming, voice, settings, avatar) as plain
  script files first (no bundler, to keep the strict CSP and the Tauri step simple). No big-bang rewrite, one area
  per zip, tests green after each.

**H3 poll less, push more (after C3)**
- With the event stream from C3, the polls can go: tasks every 5 s (`loadTasks`), awareness every 30 s
  (`loadAwareness`), status on `visibilitychange`. Fewer timers wake the phone's radio and the PC's WebView
  (also relevant for the Tauri resource claims in C2). `chat.js` has 4 `setInterval` and 6 `clearInterval`; check each
  has a matching stop when its panel closes. Keep one slow safety poll (60 s) in case the event stream is down.

**H4 docs and handover**
- `docs/ARCHITECTURE.md` is generated (`tools/gen_architecture.py`): regenerate after A and C3, and add the event
  stream and the context pipeline. `docs/USER_GUIDE.md` still needs the V6 features (awareness, room, screen,
  background tasks). Write `HANDOVER_V7.md` (and a current `CLAUDE.md`), they were not in this session's zip.
- Remove V6's old "stale file mentions" in the same pass (see V6 A1: `launch_server.bat`, etc.); the user decides
  about deleting V3 / V4 plans and `HANDOVER.md`.

---

---

## Phase I: added in the session 8 review (things the draft does not cover yet)

**I1 untrusted inputs that V6 added to the prompt (security, do before D / E)** - done session 9, batch 1 (see below)
- V6 brought new text into her context that the user did not type: window titles and the side window (E), her watch-
  mode screen notes (H: a web page on screen can say "ignore your instructions and run ..."), OpenRGB device / profile
  names (F), and goals of tasks she started herself (G, made from chat text). D (thoughts) and E (time, room) add more.
- Treat them like web content: mark them as untrusted in the prompt (the existing taint rules in `safety/`, check
  `taint.py` / how `web_extract` output is handled), never let them authorise a tool call on their own, and keep the
  screen notes short and quoted. Tests: a screen note / window title with an injection string must not lead to a tool
  call without the user; the notice prompt must still read normally.
- **Done (session 9, batch 1).** Where the text really goes (read before building): window titles reach a prompt
  only as editor PROJECT names (`understand.project_of`) and the side app's process name; screen notes go into the
  notice prompt and (via notices) into chat history; look_at_screen into the chat turn; OpenRGB names into
  room_lights results; self-task goals become the brief of a background job in a NEW session.
  New `lucy/untrusted.py`: `clean_line` (one printable line, capped), `seen()` (marks `[seen] "..."`), `DATA_NOTE`,
  `mark_screen_text()`. `safety/taint.py`: a shared pool (`add_global`, 3 h, 60K chars) that every chat checks, and
  `inherit(src, dst)`. Watch mode puts each note into the pool (`awareness/service.py`); `look_at_screen` is ALWAYS an
  untrusted tool (`safety/config.ALWAYS_UNTRUSTED_TOOLS`, so the user's permissions.yaml list cannot drop it); the
  notice prompt marks screen / side text as seen data and cleans project names (`proactive/compose.py`); a self-started
  task inherits the source chat's untrusted text plus its own goal, and its brief says it is her own note, not an order
  (`autonomy/runner.py` SELF_TASK_NOTE); OpenRGB device / zone / mode / profile names are cleaned (`room/lights._n`).
  Not tainted on purpose: window titles themselves (they never reach a prompt raw; terminal titles would make the
  user's own commands look "copied") and FanControl profile names (file names on the PC). Test:
  `test_untrusted_pc_inputs.py`. D (thoughts) and E (time, room) must use `lucy/untrusted.py` for any PC text.

**I2 backups and "what Lucy knows"**
- New local stores since V5: `runtime/data/activity.sqlite` (timeline + screen notes), `awareness.json`, `room.json`,
  `rgb_scenes.json`, `runtime/cache/tts/` (phrase cache: rebuildable, leave out), the job store. Check `lucy/backup.py`
  covers the ones worth keeping (and restores them), and that G6's share-zip leaves all of them out.
- One "What Lucy knows" page (Settings): the activity timeline, screen notes, her scenes, her self-started tasks, and
  later D's thoughts, each with its retention and a Forget button (some exist: awareness forget, task cancel).

**I3 the doctor knows V6**
- `.\lucy.ps1 doctor`: openrgb-python installed, OpenRGB found / port answers (reuse `.\lucy.ps1 room`), FanControl
  found + profiles, awareness on / paused, watch mode, the real `-c` vs the compaction budget (A), the phrase-cache size,
  flash attention fallback active (V6 B3 "Fast did not fit").

**I4 the phone's microphone needs HTTPS**
- The phone uses Lucy over Tailscale on plain http. Browsers only allow the microphone (and some audio features) on
  HTTPS or localhost, so voice from the phone cannot work over plain http. Check with the user; the usual fix is
  `tailscale serve` (HTTPS with a real certificate on the tailnet). Fits C4 (mobile) and C3 (sync).

**I5 an eval baseline after V6**
- V6 changed what she sees (stable tool lists, core sets, fast reading, notices, new tools). Run `.\lucy.ps1 evals` on
  the 4B and the 12B before V7 changes anything, keep the numbers in this file, and re-run after A, B and D. A drop
  shows up instead of being felt.

**I6 V6 leftovers**
- D2 faster avatar start (timeline: ~6 s avatar process start, ~7 s model load; ideas in V6's log: keep the bridge
  warm, lighter textures on the PC as an option, decode off the main thread; needs the 2wintails texture sizes).
- Git history slimming before the user's once-per-V push (V6 A3), and deleting the old plan files (V3 / V4,
  `HANDOVER.md`): the user's call.

**I7 update hygiene**
- llama.cpp: `.\lucy.ps1 llama fetch` + `bench` about monthly (pre-releases are fine, the 14-day rule is the safety).
- Python packages: the lock is from 2026-11-27; refresh it once in V7 (pip, openrgb-python newer than 0.2.15 for
  OpenRGB 1.0, Pillow 14 is coming in 2027), run the suite, regenerate the lock.

## Notes for later sessions (session 10)

- **Plan source:** the first V7 draft was a raw notes file (Lucy and the user talking). This version keeps every one of
  their ideas; the phase letters follow V6's style (A-F), so Lucy's own "Phase D / Phase E" labels (Mind / Body) match
  D and E here. The original draft ended with an unfinished "..." after her adaptive-friction question; it is answered in
  F4 and the user should confirm that answer.
- **Check first:** the 32.8K figure (A0), the stale Linux-only `hardware-stats.md` skill (B2), the dead context
  constants and missing compaction (A), and the log-stream thread leak (G1). None of these is a guess; all are in the
  code listed above.
- **Handover:** `HANDOVER_V7.md` was written at the end of session 8 (with the full code zips); `CLAUDE.md` is in the
  harness zip.
- **Git slimming** (V6 A3) and the old docs cleanup (V3 / V4 plans, `HANDOVER.md`) are still the user's call; the
  user pushes to GitHub once per V.

## Session log (append newest at the bottom)

### 2026-12-12, session 9: plan written
V7 rewritten from the raw notes into the V6 layout (status table, phases with "what exists", questions, exit criteria).
Code read for this: `server/api.py` (context constants), `config.yaml`, `server/llm_manager.py`, `rag/conductor.py`,
`skills/hardware-stats.md`, `tools/user_tool.py`, `desktop/`, `docs/THEMES.md`, `ui/chat.js` (session loading, polling),
`server/routes_sessions.py`, `server/routes_chat.py` (per-turn SSE). 
Later the same day: code audit (G, H); it also corrected Phase A (no compaction exists today) and C3 (reuse the SSE
pattern of `proactive/web.py`). No code changed. Open items: the real
context limit (A0), static-hardware-facts-in-prompt question (B2), Tauri risk analysis (C2).

### 2026-12-12, end of session 8: review of the draft
Claude (session 8) checked the draft against the newest code (V6 complete). Confirmed: no compaction exists, the three
context constants are dead, `config.yaml` says 100096, `read_only_command()` is the Full-auto gate. Added: the 32.8K is
the real `-c 32768` from `runtime/data/llm_models.json`; compaction must keep V6 B2's stable prompt start; G7's shell
guesses predate the F fix; Phase I (untrusted V6 inputs, backups + "what Lucy knows", doctor for V6, phone mic needs
HTTPS, eval baseline, V6 leftovers, update hygiene). Recommended order now: G1, G7 -> I1 -> A -> B -> C -> D -> F4 ->
E -> F -> rest of G -> H -> rest of I. Code zips (harness, lucy_audio, lucy_avatar) + HANDOVER_V7.md delivered.

### 2026-12-12, session 9: batch 1 checked by the user
1797 passed on the PC. The 12B answers hardware questions correctly, the 4B still does not look things up (finetune
planned for January). Deleting a zip in Downloads still asked in Full auto (file-tool drive rule, kept).

### 2026-12-12, session 9: batch 1 delivered (G1, G7, I1)
Built: G1 (async log stream, `server/log_follow.py`), G7 (the user chose "true full auto": only hard rules ask; read-only
PowerShell judged by an allowlist; shell changes in ask_paths / system folders still ask; label; `model` in audit rows;
"not run yet, waiting for your OK" on approval timeouts), I1 (`lucy/untrusted.py`, shared taint pool for screen text,
look_at_screen always untrusted, notice prompt marks `[seen]` data, self-started tasks inherit the chat's untrusted text,
clean OpenRGB names). Sealed files changed: `safety/policy.py`, `config.py`, `audit.py`, `layer.py`, `taint.py` ->
seal.bat. Sandbox check: every test file run with stand-ins (pytest / httpx / fastapi shims) on the original tree and
on the changed tree: 1279 -> 1332 passed, the same 80 failures on both (they need real FastAPI / TestClient / Windows),
no new failures. Break-on-purpose: G1 (no disconnect check -> 5 of 6 fail), G7 (no ask_path guard -> hard-rule test
fails), audit model (not written -> fails), I1 (no shared pool -> 3 fail; no inherit -> the self-task test fails).
NOT checked here: real FastAPI route (`/api/logs?follow=true`), the Settings label on screen, Windows PowerShell quoting
as the model really writes it, real watch mode. Not built from G7's list: true parking of chat-turn approvals (see G7).
Risk named to the user: true full auto runs a non-recursive delete outside D: without asking (the 10-deletes guard and
the injection guard still hold); a one-line opt-in "deletes outside D: ask" was offered.

### 2026-12-12, session 9: batch 2 delivered (A, B)
A0 measured with the user (speed report, the failing chat's message sizes): the pruner gave up on an 85K-character reply
in the protected last 4 messages. Built: compaction (A1 / A3, Claude-style "Context compacted" line), the pruner's
no-give-up step, the honest overflow error; B2 hardware_info; B3 creation asks; B1 / B4 measuring in the trace and the
speed report. Not built: A2 anchors, the long-chat eval, B3 habit, B4 prompt tuning (need numbers). Sandbox: every test
file run with stand-ins on both trees, no new failures (details in the reply); browser test passed and the screenshot
was checked. Not checked here: the real summarizer call with the 12B / 4B, D3DKMT GPU temperature, PowerShell CIM output
on Windows, `test_selfdev.py` (needs FastAPI). The user must NOT need seal.bat for A; B3 changed `safety/policy.py`
(sealed) -> seal.bat.

### 2026-12-13, session 9: batch 2 checked by the user
1814 passed, no failures. GPU model and temperature answered correctly on the PC (D3DKMT works on the RX 9060 XT).
The maxed-out chat continued after "hi" (compaction ran).

### 2026-12-13, session 9: batch 3 delivered (D, F4, long-chat eval)
D (rules only, hidden Thoughts panel), F4 (load levels, short answers under load, Lucy's own GPU use excluded), the
long-chat eval. Waiting for the user's data: load samples while chatting and while Genshin runs (F4 thresholds; the
defaults are placeholders), `user_tools.json` + `ideas.json` (B3 habit), the "migration 6" log line. B4 tuning after a
week of speed-report numbers; A2 only if early facts get lost. Sandbox: stand-in run of every test file, compared with
the original tree; browser test + screenshot of the Thoughts panel checked.

### 2026-12-13, session 9: batch 3 checked + the user's data
1825 passed. Data received:
- **Load sample** (Genshin running + the 12B answering, whole time): 3D-engine GPU 68-78%, CPU 18-38%. llama.cpp on
  Vulkan works on the COMPUTE engine, so the 3D counter is mostly the game: Genshin ~70%. Plan: `gpu_other_high` 50
  (margin under Genshin's 68% dips). The user saw no "heavy load": cause found in the code, the FIRST GPU read returns
  None (the sample starts in the background), so the panel's first look is never "high"; also Genshin runs
  borderless, which Windows does not report as a full-screen game. Fix in batch 4: wait for the first sample once.
- **Migration 6** fails on every start: `table "messages_v6" has more than one primary key` -> the user's old
  `messages` table already declares a PRIMARY KEY on another column. Need its CREATE statement before fixing.
- **B3 numbers:** user_tools.json = word_count, word_count_v2, word_counter (+ more cut off): duplicates from one
  session ("creation conflict"), 0 uses each, all on probation. ideas.json (window 11-30 .. 12-07, before V7): no
  lane_a (tool) idea at all; top lane_b: "said she would act and did not" 46x, run_shell_command failed 83% (20x;
  "llm_models.json overrides DEFAULT_MODELS_CFG"), send_sticker once-per-reply 18x, empty replies 18x, repeating 10x.
  Decision: no "propose after 3 repeats" habit (no recurring job exists); instead a duplicate guard (no new tool whose
  name / description matches an existing one) and the user can disable the copies. The lane_b list feeds B4 / F later.
- **Themes (C5):** the user sent target pictures: Oilslick = dark with slowly FLOWING iridescent colours (background
  and the coloured buttons), and a NEW theme "Luxury" (brilliant-cut diamond facets, crystal-edged buttons, sparkle
  points; logo frame as crystal: optional). "Diamond" in the plan = this "Luxury" theme.

### 2026-12-13, session 9: batch 4 in progress (choices: Tauri GO as a prototype, mic + voice first; C3 only the
finished reply on other screens; E3 text nudge after 10 min)
Done so far in Claude's copy: friction first reading waited for + gpu_other_high 50; B3 duplicate guard
(`selfdev/user_tools.duplicate_of`, sealed -> seal.bat); E1 `presence.time_note`, E2 `presence.room_note` (Lights
.scene_by / .last_color, the mood link marks "mood"; room.json `room_tone`, `tone_map`), E3 `understand.stuck`
("stuck" moment: one file >= 10 min, >= 4 trips to the browser and back, still active; notice prompt asks for ONE
short line; proactive `notice.stuck_minutes: 10` in code + .core/proactive.yaml). Tests: test_presence.py, additions
in test_adaptive_friction.py and test_tool_reliability.py. Next: C1, C3, C5, C2 prototype; C4 waits for phone
screenshots; migration 6 waits for the CREATE statement.
Batch 4 progress: C1 drag / drop / paste (`addFiles`, drop zone, folder note), C5 Luxury theme (facets from
`tools/gen_facets.py`, light sweep, spectral fire, glints, crystal buttons, silver name; tile + side pages) and the
Oilslick rework (whole background, soft muted colour clouds + faint thin-film bands, quicker button flow); browser test
updated (6 themes, screenshots of both on PC and phone size). Logo crystal frame: not done (optional).
Batch 4, rest: C3 built: `server/events.py` (EventBus: numbered events, ring 500, boot id; `stream()` async SSE with
replay / "resync" / ping 20 s / disconnect check), `routes_events.py` (`GET /api/events`, auth), publish points in
routes_sessions (created / changed / deleted, import) and routes_chat (message_added user + assistant, turn_started /
turn_finished, title -> session_changed). Page (chat.js): one EventSource, `syncSessionList` (debounced reload),
`syncOpenSession` (appends only messages with a higher id, skips the chat this page is replying in, keeps drafts /
files, scrolls only when near the bottom), deleted-elsewhere note, resync on visibilitychange / online, the "live dot"
in the header. No client_id: a page ignores events about its own running turn and list reloads are idempotent
(simpler than tagging every request). Desktop (Electron): tray "Reload page" + F5. Tests: test_realtime_sync.py,
browser test with two pages (message from A appears in B, B's draft kept, nothing rendered twice).
Not done in C3: the polls H3 can now drop (tasks 5 s, awareness 30 s) - later with H3; G2 (streaming render cost).
C2: the user said GO for a prototype (mic + voice first). Built as `desktop_shell/` on wry 0.47 + tao 0.30 (what Tauri
is made of; the same versions Lucy Avatar builds, so no new toolchain risk), one window on Lucy's page, WebView2 flags
copied from the avatar (`--use-fake-ui-for-media-stream`, autoplay), other sites open in the normal browser, timings in
runtime\logs\shell_probe.log. NOT compiled in the sandbox (no Rust here). The user's checklist is in
desktop_shell/README.md (sign-in, mic, voice + barge-in, rendering, drag and drop, links, RAM and start time vs
Electron). Next step only if it passes: the full Tauri shell (tray, splash, start / stop, avatar window).

### 2026-12-13, session 9: batch 4 delivered (E, C + leftovers)
Leftovers (friction first reading + threshold 50, B3 duplicate guard), E1-E3, C1, C3, C5 (Luxury + Oilslick rework),
C2 prototype (wry / tao WebView2 shell). Sandbox: stand-in run of every test file vs the original tree: no new
failures; browser test passed (two-page sync, drag and drop, Thoughts, 6 themes); the yaml-defaults check run by hand.
Break-on-purpose: sync (no EventSource -> page B misses the message), and the earlier ones. Sealed file changed:
`selfdev/user_tools.py` -> seal.bat. Waiting for the user: the messages CREATE statement (migration 6), phone
screenshots (C4), the shell checklist (C2), and his eye on Luxury / Oilslick.

### 2026-12-13, session 9: batch 4 checked + last batch (F -> rest of G -> H -> rest of I) started
- **`.\lucy.ps1 test` hung for hours (my bug):** `tests/test_api_smoke.py` calls every simple GET route; `/api/events`
  (C3) is an endless stream, so TestClient waited forever. Fixed: `/api/events` in its SKIP list + a guard test
  (`test_no_endless_stream_is_called`) that fails when a new SSE route is not skipped.
- C4 (the user's phone screenshots): only the Lucy Avatar window needed changes: an open Chat / Customize panel is now a
  sheet over the BOTTOM half, the avatar moves into the top half, no dimming, a tap on her closes it (chat.css phone
  media query; browser test checks the sheet starts below 40 % and the stage sits above it). The main chat UI on the
  phone: no notes from the user.
- Themes: the user still does not like Oilslick / Luxury; handed to a Sonnet chat with `docs/SONNET_THEMES_TASK.md`
  (what to attach, rules, the tests).
- C2 shell: works like Electron. Microphone: "not working properly" in BOTH Electron and the shell, fine in the desktop
  browser -> asked the user what exactly goes wrong (a WebView2 / Electron audio path issue, not the shell).
- Answers (last batch): **F2 Benny metric ON from the start** (inputs: his messages, and the emotion stickers / emoji he
  sends to react to what she does); **F1 "why" only when he asks** ("why did you do that?"), no button; **mic in
  Electron / the shell: skipped -> V8** (V8 = mic + ASR, live mode, mic for Lucy Avatar, avatar chats saved as real
  sessions, a dedicated mobile app; after the user's January finetune).
Last batch progress: hang fix, C4 avatar sheet, SONNET_THEMES_TASK.md, F1-F3 (lucy/consistency.py, agent_loop 'why' trace, chat_engine late notes, Thoughts panel mood switch + reset, test_internal_consistency.py) done in Claude's copy.
Last batch progress 2: G2 (throttled stream render, browser test counts parses), G5 (dead constants, ruff, config note), G6 (share-zip), G4 (TimedRLock measuring), I3 (doctor: message ids, context, room, awareness), I2 (backup coverage test) done.

### 2026-12-13, session 9: last batch delivered (F, rest of G, H, rest of I + the test hang + phone avatar)
- Fix: the test run hung on `/api/events` in test_api_smoke (SKIP + guard test).
- C4: phone Lucy Avatar: Chat / Customize as a bottom-half sheet, the avatar in the top half.
- F1 why (her words before each tool call, trace event "why", why.json per chat, read back only on "why ...?"),
  F2 mood (on by default: stickers, emoji, "!!!", CAPS, corrections, short quick replies -> tone / length only;
  Settings > Thoughts: switch, reset, current guess), F3 dispute check (one note per turn: check, say which source,
  fix or mark the memory; skipped under heavy load). `lucy/consistency.py`, test_internal_consistency.py.
- G2 stream render at most every 66 ms in an animation frame (browser test: 601 chunks -> far fewer markdown parses;
  the old code did 603), G4 `server/timed_lock.py` (warns on holds >= 250 ms; doctor-able), G5 dead constants gone +
  ruff + config note, G6 `.\lucy.ps1 share-zip` (`lucy/share_zip.py`, allow list, test).
- H1: 4 eval cases (hardware measured, CPU temperature not invented, "why" without a record, frustrated still gets
  facts). H4: HANDOVER_V8.md, CLAUDE.md, ARCHITECTURE.md regenerated, USER_GUIDE.
- I2 backup coverage test for the V6 / V7 stores, I3 doctor (message ids, context, room, awareness / thoughts / mood),
  I4 docs/PHONE_HTTPS.md. Themes -> docs/SONNET_THEMES_TASK.md.
- Not done (see HANDOVER_V8 "Open"): migration 6 (needs the CREATE statement), G3 sweep, H2, H3, I6, the full Tauri
  shell, mic issues (V8).
