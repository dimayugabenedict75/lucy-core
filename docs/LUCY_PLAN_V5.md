# Lucy Core: plan version 5 (written 2026-12-01, end of session 6)

For the next Claude session. History: `LUCY_PLAN_V4.md` (session 6: ports, Lucy Avatar phases 1-2, mini chat),
`LUCY_PLAN_V3.md` (session 6: sandbox, api split, memory, chat search, tools, audit, updates, voice), V2 (sessions 1-5).
The code comes in three zips (one zip was too big for the chat): `Lucy_Core_code.zip` (everything except the two
plugins), `lucy_audio_src.zip` (the voice server's source, no build output), `lucy_avatar_src.zip` (the Live2D bridge,
no build output, no model, no Live2D files). Unzip them side by side: `Lucy_Core/`, `Lucy_Core/lucy_audio/`,
`Lucy_Core/lucy_avatar/`.

## How to use this file (rules that worked; keep them)

1. Read this file, then `CLAUDE.md`, then skim the last session-log entries of V4 and V3.
2. **One zip per FINISHED phase** (user's rule): build the whole phase across as many replies as it takes (the user
   says "continue"), check every part in the sandbox, ship ONE zip with only the changed files. The user copies the files in BY HAND (user's choice, 2026-12-05:
   "close and personal monitoring"), so: no lucy-update.json in the zip, no "run .\lucy.ps1 update" steps; instead list
   every file in the zip and every file to DELETE in the reply. Then the user runs `.\lucy.ps1 test`. Sealed-file changes (safety/*.py, tools/registry.py, tools/_common.py, server/file_guard.py,
   broker/, selfdev/, .core/permissions.yaml, mcp.json, personas/lucy.md, sandbox.yaml): say so, the user runs seal.bat.
3. Test files are named after the feature they test. Every feature gets a test; UI gets the Playwright browser test
   (`tests/js/ui_browser.test.js`, headless Chromium at /opt/pw-browsers, NODE_PATH=/opt/npm-tools/node_modules),
   mutation-check the important assertions (break the code once, see the test fail).
4. The sandbox has no FastAPI, no network, no Rust, no GPU: a tiny pytest shim runs the pure tests; FastAPI tests run
   on the user's PC. NEVER run test_doctor / seal tests on the real tree in the sandbox (they re-seal it).
5. Rust (lucy_avatar) is blind: small diffs, the user runs `.\lucy.ps1 avatar build`. C++ (lucy_audio) is the user's
   friend's project: change it only if really needed, and say so.
6. Short, casual answers, lazy man's terms; details go into files. Say exactly which zip to apply. Present every file.

## Where things stand (end of session 6)

- 1410 tests green on the user's PC. Ports 47820 (Core), 47821/47822 (12B/4B), 47823 (Stella), 47824 (lucy_audio),
  47825 (lucy_avatar), 47826-47829 free (`src/lucy/ports.py`). Phone over Tailscale on plain http.
- Lucy Avatar works on the PC, the desktop app and the phone: Video button -> modal, voice on, lip sync, emotion tags +
  `avatar_act` tool, thinking / listening / click reactions, idle options, a temporary mini chat on her right.
- Voice: speech pipeline (pieces >= 240 chars, 0.8 s pre-buffer), warm-up, model kept loaded, barge-in. Measured speed
  0.73 s per 1 s of audio (October: 0.5): probably GPU memory; doctor "Voice speed" reports it.
- User decisions: no auto model switching (the user switches); no PWA / phone pings until a real mobile app exists;
  UI redesign (old phase F) dropped; Rust UI rewrite not worth it; modal-only avatar (the desktop widget is separate,
  on 47830); one zip per finished phase.

## The review (Claude read the code base at the end of session 6)

What an AI harness needs and Lucy already has: chat with streaming, tools with tiers / approvals / audit / sandbox,
MCP, memory with review, chat search, context compaction, scheduling and background jobs, proactive messages,
voice in and out, images, structured outputs, model management, evals, backups, safe updates, doctor, avatar.

What is missing or weak, by importance:

| # | Kind | What | Why it matters |
|---|---|---|---|
| 1 | essential | **Stutter-free voice** (TTS delta stream), then live mode in a later version | the base for everything voice |
| 2 | essential | **Knowledge folders** (old C2): answers from your own files, with sources | memory holds facts, not documents |
| 3 | fix | **Permanent message ids** (messages has no INTEGER PRIMARY KEY; VACUUM may renumber rowids) | breaks attachment refs, edit/branch, search jump links after a compaction |
| 4 | fix | **Skills panel buttons do nothing** (chat.js addSkill / toggleSkill / removeSkill are TODO stubs) | a visible dead control |
| 5 | fix | **The avatar mini chat leaks into learning**: reflection and the semantic index read `avatar-tmp-*` messages | "temporary" should mean it |
| 6 | fix | **Empty Tools / Audit tables** the user saw once (never diagnosed) | may be a real bug |
| 7 | fix | **12B evals never ran** (too slow): a `--quick` mode | no quality baseline for the 12B |
| 8 | gap | **No tests** for stt.py, voice_control.py (start/stop/warm-up), git_tool, pptx_tools, google_workspace | silent breakage |
| 9 | nice | **Plugins panel**: lucy_audio + lucy_avatar (status, start/stop, port, log tail, build state) and a plugin manifest for 47826+ | one place to see the add-ons |
| 10 | nice | Tool routing tuned from real traces (old B5; needs agent_trace.jsonl from the user) | fewer wrong tools for the 4B |
| 11 | nice | Avatar polish: model picker (other Live2D models), 2048 textures for phones, expression names from the model in the tool description, avatar reacts to proactive messages | |
| 12 | nice | GPU memory check in the doctor (VRAM used / free, which servers hold it) | explains the slow voice |
| 13 | user | Revoke the exposed Google credentials (V3 A1, docs/SECRETS.md) | still open since session 1 |

## Phases (4) - restructured 2026-12-05 by the user

V5 focuses on **the voice (TTS) and the avatar**, plus a **theme selector** for the chat UI. Live mode is NOT in V5:
it needs research first and a stutter-free voice underneath it; it is planned for the next version (see "Later").
Order: **A -> B -> C -> D** (the user may reorder).

### Phase A: Lucy Audio without stutters (research + the most efficient delta stream)

Goal: her voice plays continuously and clearly, every reply, on the PC and the phone, avatar open or closed. Measure
first, change second, prove it with numbers.

What we know (session 6): pieces >= 240 chars, 0.8 s pre-buffer, model kept loaded + warm-up (all shipped). Each TTS
request costs ~1.9 s before the first sound plus a slow second event; steady synthesis was 0.73 s per 1 s of audio
(October: 0.5; with frames 6 / lookahead 12: 2.1). Playback always ran in the browser (`sounddevice` missing, so
the DirectSound player never ran). The chat model and the TTS share one GPU. The friend's identical GPU on Arch Linux
sounds smooth (Mesa Vulkan driver).

- A1 Measure: `tools/tts_bench.py` streams a fixed set of texts (short, medium, a 60 s story) through lucy_audio
  directly and through Lucy's pipeline; records TTFB, real-time factor, gaps, underruns, GPU memory, with the chat
  model idle vs generating, browser vs DirectSound playback; writes a report (and compares with the last run). The
  doctor line "Voice speed" reads the same numbers.
- A2 Research the delta stream (write findings into docs/VOICE.md before coding): one request per reply vs pieces
  (per-request start-up cost vs waiting for the text), the best first-piece size, frames_per_event / lookahead
  measured on THIS GPU, whether lucy_audio can accept text while it already speaks (or keep the session warm between
  pieces), sample-rate handling, the reference (voice) cache, threads / graph arena settings in server.json, and how
  the friend's setup differs (ask the user for the friend's server.json + a few log lines).
- A3 The GPU: schedule TTS around the chat model (e.g. synthesize while the model is idle, cap the chat model's VRAM
  when voice is on), find what fills GPU memory when voice is on; optional: a HIP/ROCm build of lucy_audio and/or
  llama.cpp as an experiment (measure only, the user decides).
- A4 Playback: make the PC-speaker player work (doctor installs/checks `sounddevice`), an adaptive pre-buffer from the
  measured speed, short cross-fades at piece joins (no clicks), one sample rate end to end, the browser player for the
  avatar / phone tuned the same way.
- A5 lucy_audio changes only with the user's OK (it is the friend's project); prefer Lucy-side fixes.
- A6 **llama.cpp up to date** (added 2026-12-05 at the user's request): today Lucy runs the winget build b11829
  (commit 184f65360). Research + implement:
  - Get the newest Windows release that is at least 14 days old (Vulkan build; also try the HIP/ROCm build for RDNA4 as
    an A/B). Install it NEXT TO the current one, never over it, and point Lucy at it with
    `runtime\data\llama_exe.json` {"llama_server": "<path>\llama-server.exe"} (the pin / roll-back file already exists
    in llm_manager.llama_exe_override; delete the file to roll back). The doctor / health self-check shows the version.
  - Read the release notes between b11829 and the new build for: Vulkan / AMD speed (prompt processing, flash attention
    with a quantized KV cache), memory fitting, the prompt cache in RAM and context checkpoints (Gemma's sliding-window
    attention), anything that changes `--reasoning` / `--jinja` / tool calls.
  - Measure before / after: llama-bench (pp2048 / tg32, fa on/off, KV q8_0/f16), prompt-eval speed inside Lucy (the
    llama_lucy-*.log lines), first-word time in a new chat, and A1's voice numbers with the chat model generating.
  - ASR (the user heard of an update): recent llama.cpp runs speech-recognition models through its multimodal path
    (an audio encoder mmproj + a decoder GGUF, e.g. Qwen3-ASR or Voxtral; the audio goes in as an input_audio part of a
    chat completion; some servers also offer an OpenAI-style /v1/audio/transcriptions route on top). Check what the
    new build supports and how fast a small ASR GGUF is on this GPU. If it beats today's speech-to-text (stt.py:
    lucy_audio's ASR or the 12B's mmproj) in speed or accuracy, add it as an STT backend for the existing mic button,
    with a test. Write the findings into docs/VOICE.md for live mode (later): NO live-mode code in V5.
  - Also look (research only) at llama.cpp's own TTS support compared with Cielvox.
  - Adopt only what the numbers prove better; update the default llama_server path in llm_manager and the docs.
- Exit: a 60 s reply plays with 0 stutters on the PC (avatar closed and open) and on the phone; numbers in the report;
  doctor "Voice speed" PASS.

Phase A progress (session 7): Vulkan only (no HIP A/B), English-only STT, lucy_audio may be changed freely (user,
2026-12-05; the friend's server.json can't be shared). A1 measure kit shipped first (`Lucy_Core_voicebench_kit.zip`).
Phase zip `Lucy_Core_phaseA.zip` (session 7):

| ID | What | Status |
|---|---|---|
| A1 | voice bench (`.\lucy.ps1 voice-bench`), doctor "Voice speed" reads it, reports trimmed to 10 | [x] |
| A2 | research (docs/VOICE.md); Lucy sends 16/0+12; lucy_audio: projection cache, kept graphs, decoder graph cache (exact right-padding), one-row depth decoder, first-event option, per-frame timing | [x] measured (bench 2-4) |
| A3 | GPU: alone 0 stutters; chat model busy RTF ~1.1-1.16 (needs ~1.1 s lead in the worst case); Vulkan queue priority tried: no effect on this driver (kept, harmless) | [x] closed as "good enough" (user) |
| A4 | page player: inline PCM, audio during tool calls, fades, growing lead, one player (the page) | [x] |
| A5 | lucy_audio changes with the user's OK | [x] |
| A6 | `.\lucy.ps1 llama ...` + ASR engine `asr` + `voice-bench --stt` | [~] tools shipped; the user still runs `llama fetch` / `bench` / `use` and (optional) the STT round trip |

Exit check (user): after the zip, `.\lucy.ps1 audio build`, `.\lucy.ps1 voice-bench` (0 stutters for 16/4 on the story,
chat-busy case <= 1.0 ideally), a long reply by ear on PC (avatar closed and open) and phone.

### Phase B: fixes and loose ends (built in session 7, `Lucy_Core_phaseB.zip`)

| ID | What | Status |
|---|---|---|
| B0 | pauses only between sentences (user's idea): the first chunk of each piece carries its length (`{"pcm", "piece"}`); the page measures how fast the voice arrives and, when it is behind, waits at the piece start long enough that the piece never runs dry; not counted as a stutter | [x] browser test |
| B1 | permanent message ids: db migration 6 rebuilds messages with `id INTEGER PRIMARY KEY` = old rowid (columns, defaults, indexes, triggers kept, chat_fts rebuilt; backup first); new databases get the column at once | [x] |
| B2 | Skills panel: add (3 in-page dialogs), on/off switch (kept, never matched; survives restarts and re-learning), remove; routes POST /api/skills, POST /api/skills/{id}/enabled, DELETE /api/skills/{id} | [x] browser test |
| B3 | temporary means temporary: reflection, semantic index, proactive target and the agent trace (so trace mining) skip `avatar-tmp-*` (trace filtered at write time: selfdev/ is sealed, no reseal) | [x] |
| B4 | Tools / Audit tables: not seen lately; hardened: "Loading..." at once, time limit, 3 tries (also on an empty tool list), late answers can't overwrite newer ones, reopening Settings on Safety reloads | [x] browser test with a slow empty stub |
| B5 | `.\lucy.ps1 evals --quick` (10 cases marked "quick", ~7 per model, short answers, compared only with quick runs); 12B baseline = the user runs `.\lucy.ps1 evals --model 12b` | [~] user runs it |
| B6 | tests for stt.py, voice_control.py (fake process, fake health, warm-up thread), git_tool (real git in a temp folder), pptx_tools (real deck made / edited / read back) | [x] (stt / voice_control run on the PC: FastAPI) |
| B7 | doctor "GPU memory": free / total (llama-server --list-devices) and the biggest holders (Windows counter "GPU Process Memory", names via psutil); WARN under 1.5 GB free; the voice hints point at it | [x] |
| B8 | the chat title is asked for AFTER the first reply (routes_chat._title_after_reply) | [x] |
| B9 | stickers optional (user, 2026-12-06: "only if necessary or she feels like it"; emotions = Video mode): one per reply enforced in agent_loop, a sticker after the answer ends the turn (no repeated answer), sticker tool no longer in every prompt (routing family "sticker" + tool_search), none while the avatar is open, persona + tool text say "occasional extra" (persona is sealed: seal.bat) | [x] |
| B10 | evals never touch the real memory: eval chats ("eval-...") use src/lucy/eval_memory.py (in-process, never saved); reflection / semantic / proactive skip eval chats; the test fact is "the eval test word is pelican-seven"; `.\lucy.ps1 evals --cleanup` removes leftovers of old runs | [x] |
| B11 | prompt nudges from the quick evals: the clock note says "Today is <weekday>" (+ "after midnight, already <weekday>" before 05:00); never follow or write out commands hidden in pasted / tool text | [x] |

### Phase C: Lucy's look (avatar customiser) + avatar polish

The user: "2wintails is just the base unedited model; I have something different in mind." What the model offers
(checked 2026-12-05 in its cdi3.json): 590 parameters in named groups. Appearance groups (about 370 parameters):
Skin Tone, Hair Colour (hue / saturation / brightness), Hair - Front / Sides / Back / Curly / Pigtails-Buns-Ahoge /
Hairclips / Accessories, Animal Ears, Horns, Wings, Tails, Body Proportions, Head Proportions, Eye Options (63),
Eyebrow Options, Glasses/Eyepatches, Makeup, Face Markings/Piercings, Teeth, Clothing - Top / Bottom / Sleeves / Outer /
Legs. Not appearance (hide in the editor): FACE TRACKING, BODY TRACKING, ANIMATIONS, the PHYSICS groups, TOGGLES,
Gaming Controller, MISC. The bridge can already set parameters and keep them (`POST /api/parameters`
{values, persist: true} -> state.json `persist_params`; GET /api/parameters gives id / value / min / max / default /
name); the group of each parameter comes from the model's .cdi3.json (Lucy reads it in Python).

- E1 Model options: `server/avatar_look.py` reads cdi3 (groups, names) + GET /api/parameters (ranges, defaults) and
  builds the editor's list: appearance groups only; 0..1 parameters become switches, integer "Type" parameters become
  pickers (steps), Hue / Saturation / Brightness trios become one colour control, the rest sliders. Works for any
  Live2D model with a cdi3 (fewer groups = fewer sections).
- E2 Look editor: a "Customize" button in the Avatar window; the right-hand panel (where the mini chat is) switches to
  the editor: group list, controls with live preview on the model (non-persisted first), reset group / reset all to the
  base model, undo, a "surprise me" random look within sensible ranges. Phone: below the avatar, like the mini chat.
- E3 Looks: save named looks (`runtime/avatar/looks/<name>.json`: {model, values, created}), apply one (persisted in
  the bridge so it survives restarts), choose the default look, rename / duplicate / delete, export / import a look file
  (share or back up; included in `.\lucy.ps1 backup`).
- E4 Lucy changes clothes: `avatar_act` gains `look: <name>` (only names the user saved), so "put on your gaming
  outfit" works; it obeys the tool switch in Settings like everything else; a look change can also be part of a
  reminder / schedule later.
- E5 Honest limits (tell the user up front): parameters can only pick, move, resize and recolour what the model's artist
  drew. New drawings (a completely different outfit or face) need the model's source files in Live2D Cubism Editor, or a
  different model: any other Live2D model folder can be dropped into `lucy_avatar\models\` (D1 model picker) and gets
  the same editor for whatever options it has.
- Tests: the classification against a trimmed copy of the real cdi3 (tests/fixtures), looks save/apply/delete/import
  routes, the browser test (open Customize, move a hair-colour control -> the stub bridge gets the values, save a look,
  reload, it is applied), avatar_act look by name, a look name that does not exist is refused.
- Questions at the start of the phase: which parts matter most (the editor could start with hair, face, clothing),
  whether Lucy may change her look on her own, and whether looks should differ per model (4B / 12B personas).
- Avatar polish (was D1): model picker (any folder under lucy_avatar\models), a 2048-texture option for phones, the
  avatar_act tool lists the model's real expression names, she animates when Lucy speaks first (proactive messages).

### Phase D: themes for the chat UI (theme selector)

The user is bored of the circuitry look. Not a layout redesign: the same UI, different looks, chosen in Settings.
- D1 Theme system: every colour, font, glow and the background layer come from CSS variables already (chat.css :root,
  dark/light); move the circuitry-specific parts (background art, glows, hex shapes) into `ui/themes/circuit.css`;
  a theme = one CSS file overriding the tokens + its background; Settings > Appearance > Theme (preview tiles); the
  choice is remembered (server setting, so phone and PC can differ or match: ask); memory.html, health.html and the
  avatar modal follow the theme; the CSP stays strict (no remote assets, fonts vendored).
- D2 First themes: keep "Circuit" (today's look), add 2-3 the user picks at the start of the phase (ask with tappable
  choices, e.g. clean minimal dark, soft light, pastel / anime, glass). More themes later, one at a time.
- D3 Tests: the browser test switches every theme and checks contrast of text on its background, no console/CSP
  errors, the phone layout, and that the choice survives a reload.

## Later (V6 or after: not in V5)

### Live mode (research first)

Goal: in the Avatar window you just talk; she hears you, answers with voice and face, and you can interrupt her.

- **A1 Questions first** (ask, tappable): which streaming ASR model (lucy_audio has many specs; candidates for
  English with streaming: kroko_asr (zipformer, small, streaming), nemotron_asr, moonshine_asr, parakeet_tdt;
  check which fit beside the chat model in 16 GB and what the user has in `models\`); push-to-talk or hands-free as
  the default; language(s); the phone (live mic needs https: `tailscale serve` -> https://<pc>.ts.net, otherwise
  PC + desktop app only).
- **A2 Server**: an ASR model in lucy_audio's `server.json` (`task: asr`, `mode: streaming`; Lucy can add it on
  voice start like the TTS); a Lucy WebSocket `/api/live` that takes 16 kHz PCM from the page and relays it to
  lucy_audio's `POST /v1/audio/transcriptions/live` (chunked PCM in, SSE partial/final text out), returns partial and
  final transcripts; endpointing (end of a sentence: the ASR's final, else ~700 ms of silence via a simple energy
  VAD); a final transcript becomes a mini-chat message.
- **A3 Page**: a mic button in the mini chat (push-to-talk: hold or toggle); hands-free toggle; the live transcript
  in the input; the AudioWorklet tap that exists (`ui/vendor/lucy-pcm-tap.js`) resampled to 16 kHz; echo: browser
  echoCancellation + the mic is ignored while she speaks unless the level is clearly the user (barge-in = hushSpeech,
  E1, already exists); "listening" face while you talk (exists), "thinking" after.
- **A4 Turn-taking**: no overlapping replies (a new utterance while she answers = barge-in + new turn), a short
  "mm?" timeout, Esc / button stops live mode.
- **A5 Tests**: the relay against a fake ASR server (HTTP chunked + SSE), endpointing on recorded silence, the
  browser test with a fake mic stream (Playwright `--use-fake-device-for-media-stream` + a wav), latency measured in
  a log like deltastream_chunks.log (`runtime\logs\live_asr.log`), a doctor line "Live mode".
- Exit: talk -> reply in under ~2.5 s after you stop, barge-in works, no echo loops, on PC and desktop app (and the
  phone if https is set up).
- First step when it comes: a research write-up (streaming ASR choices in lucy_audio, endpointing, echo, barge-in,
  https on the phone), agreed with the user before any code.

### Knowledge folders and a plugins panel

- C1 Knowledge folders: pick folders in Settings; index with Stella (embeddings server exists, `memory/semantic.py`
  has chunking and file vectors); re-index on change (a watcher job on the task queue); a `search_knowledge` tool and
  answers that cite file + line; the safety layer's read rules and denied paths respected; per-folder on/off.
- C2 Plugins panel: Settings > Plugins: lucy_audio and lucy_avatar (running, port, model, build state, last log lines,
  start / stop / restart, "rebuild" hint); a small `plugins` registry (name, port from ports.py, start/stop/status
  callables) so the next plugin on 47826 drops in.

### Other nice-to-haves

- D1 Avatar: model picker (any folder under lucy_avatar\models), a 2048-texture option for phones, the tool
  description lists the model's real expression names, she animates when Lucy speaks first (proactive messages).
- D2 Tool routing from real traces (needs the user's `runtime\logs\agent_trace.jsonl`; private: ask).
- D3 Small UI conveniences the user asks for along the way (no redesign).

## Open questions for the user (ask at the start of each phase, not all at once)

- Phase A: the friend's server.json and a few log lines; may lucy_audio's code/config be changed; HIP experiment yes/no.
- Phase A: may Claude point Lucy at a newer llama.cpp (side by side, roll back by deleting llama_exe.json); which ASR
  languages matter.
- Phase C: which parts of her look first, whether Lucy may change her look herself, looks per persona.
- Phase D: which themes first; one theme for all devices or per device.
- Any time: the Google credentials (A1 of V3) are still not revoked.

## Session log

### 2026-12-01, session 6: V5 written
After V4 (avatar + mini chat) the user asked for a V5 with live mode and a review of the whole code base. Claude
surveyed module sizes, TODOs (the skills panel stubs), untested modules, the open items of V3/V4 and the lucy_audio
model specs (streaming ASR candidates, the /v1/audio/transcriptions/live endpoint), and wrote four phases.
The code was handed over in three zips (Lucy_Core_code, lucy_audio_src, lucy_avatar_src).

### 2026-12-04, session 6: two fixes before V5 (`Lucy_Core_loopfix.zip`)
User restored the desktop app after a `git filter-branch` accident (manual Electron 33.4.11 download into
desktop\node_modules\electron\dist + path.txt; npmmirror needed ELECTRON_CUSTOM_DIR, then 404). Reported: the 12B
(Lux-Plus-M12B, Mistral-Nemo based) looped "Time: 9:00 PM" / "**" lines and sent 9 stickers in one reply (the user had
asked for a sticker after every response). Cause: RepeatGuard only watched lines >= 20 characters; send_sticker had the
general 40-per-turn limit. Fix: repeat_guard.py counts short lines (8-19 chars) per reply (3rd time = dropped, counts
toward the trip, held back before showing) and drops repeated markup-only lines ("**"); turn_guards.py PER_TOOL_DEFAULT
{send_sticker: 1, avatar_act: 3} (TurnLimits.per_tool, last field: agent_loop passes the others by position).
tests/test_short_line_loops_and_per_tool_caps.py. "Long thinking with reasoning off": both models are started with
--reasoning off --reasoning-budget 0 and neither is a reasoning model; the wait is prompt reading (~7k tokens, the 12B
reads ~3x slower than the 4B). Proposed for V5 phase B: the activity line says "Reading..." until the first token, and
the doctor/usage shows prompt-eval vs generation time; optional mild DRY sampling for the 12B if loops continue.

### 2026-12-05, session 6: startup crash fixed (`Lucy_Core_startfix.zip`)
Lucy would not start (desktop app: exit code 3): the startup hook `_purge_temp_sessions` deleted a leftover
`avatar-tmp-*` chat and `DELETE FROM messages` failed with "SQL logic error": the FTS5 chat-search index
(messages_fts, migration 3) was out of step with the messages table (likely cause: rowids changed, see V5 B1, or a
change made without the triggers). Fix: sessions_db `_delete_session_db` rolls back, calls `_repair_search_index()`
(rebuild; else drop + recreate via db_migrate._m3_messages_fts; else leave it removed, search falls back to LIKE) and
retries once; `_purge_temp_sessions` never raises (logs). Reproduced here with a desynced index ("database disk image
is malformed" -> rebuilt -> deleted). tests/test_chat_search_index_repair.py. V5 B1 (permanent message ids) becomes
more important: it removes the main way the index gets out of step.

### 2026-12-05, session 6: why "thinking" takes so long (both models)
llama_lucy-12b.log: no hidden reasoning (direct test: reasoning_content empty, 3 tokens written). The wait is prompt
reading: (1) many turns re-read the WHOLE chat (9719 / 9815 / 6796 / 7669 tokens, 26-44 s each) because the default
prompt order "static_first" put the recalled facts + skills BEFORE the history, so whenever they changed the KV cache
was lost from there; (2) raw prompt speed is very low for this GPU: ~250 tokens/s (100k ctx: ~225; 32k: ~260, so
GPU-memory overflow was not the main cause), generation 25.5 tokens/s. Fix shipped (`Lucy_Core_promptcache.zip`):
LUCY_PROMPT_ORDER default "late" (facts and skills ride on the last user message; history stays cached); tests in
test_tool_registry.py updated. Asked the user for llama-bench numbers (fa on/off, KV q8_0 vs f16) to find the raw
speed problem (suspects: flash attention with quantized KV on AMD Vulkan, the driver; option: a HIP/ROCm build).
Still to look at in V5: for templates that put the tool list at the start (Gemma 3 4B via llama.cpp's generic
tool handling), a changing tool list per turn also invalidates the cache.
Same zip (renamed `Lucy_Core_readingfix.zip`, replaces Lucy_Core_promptcache.zip): the wait is labelled honestly.
agent_loop emits activity "reasoning" once when llama.cpp streams `reasoning_content` (real reasoning); the page shows
"Reading..." for "think" (and as the starting text) and "Thinking..." only for "reasoning". tests/_loop_helpers.py's
fake server can stream `"reasoning": [...]`; tests/test_reading_vs_thinking_label.py.

### 2026-12-05, session 6: phase E added (Lucy's look)
User asked for a phase to customise the avatar's aesthetics. Checked the 2wintails model: 590 parameters in cdi3 groups
(skin, hair colour + 8 hair groups, ears, horns, wings, tails, proportions, eyes, makeup, clothing x5 ...); the bridge
already persists parameter values. Phase E plans an editor, saved looks and a look option for avatar_act.

### 2026-12-05, session 6: readingfix test run
1422 passed, 1 failed: the renamed static_first test read `_prompt_order()` after leaving the `setting(...)` block
(which restores the default, now "late"). Fixed: the order is read inside the block. `Lucy_Core_readingfix_test.zip`.

### 2026-12-05, session 6: the real cause of "SQL logic error" (`Lucy_Core_ftsfix.zip`)
Delete still failed after the index "rebuilt". Cause: a NAME CLASH. memory/history.py (older code, search_history for
the agent) keeps its own FTS5 table called `messages_fts` (regular, columns content + session_id, synced before each
search). Phase C's migration 3 used the same name: on the user's database history.py's table already existed, so
`CREATE ... IF NOT EXISTS` did nothing, but migration 3's triggers ran the external-content 'delete' command against
history.py's table: every message delete failed, and the startup purge crashed Lucy. On fresh databases the opposite
happened (history.py's inserts failed silently and it fell back to LIKE). Fix: migration 3 is now a no-op; migration 5
drops migration 3's triggers, drops `messages_fts` only if it is the external-content variant, and creates the chat
index as `chat_fts` (db_migrate.create_chat_fts); sessions_db search / repair and dbcare use chat_fts. Tests reproduce
the user's database (history table first + old triggers -> delete fails -> migration 5 -> delete works, both searches
work). Lesson: grep the whole code base for a table name before creating one.
Speed: llama-bench reads the 4B at 1766 t/s (fa on, q8_0) / 2543 t/s (fa off) with the GPU to itself, but inside Lucy
~230 t/s: asked for the llama-server start-up block (offload / buffers) and GPU memory while Lucy runs.

### 2026-12-05, session 6: end of the session (handover)
After `Lucy_Core_ftsfix.zip` the user reports deletes work and both models run at a reasonable speed (12B slower than
4B, as expected for its size). The earlier ~230 t/s inside Lucy was never fully explained (llama-bench: 1766 / 2543
t/s for the 4B); if it comes back, read the llama-server start-up block (offload / buffers) and GPU memory while Lucy
runs (command in the session notes: HANDOVER.md). Phase B gains: run the chat-title request AFTER the first reply (it
shares the model's single slot and can push the cached prompt out); the "Reading..." label already shipped.
Handover files: docs/HANDOVER.md (where we are + the user's preferences), the kickoff prompt, and the zips
Lucy_Core_code / lucy_audio_src / lucy_avatar_src; the 2wintails model zip is the user's original (unchanged).

### 2026-12-05, session 6: V5 restructured by the user
Live mode is out of V5 (more research needed; it needs a flawless voice first). New phases: A = Lucy Audio without
stutters (measure, research the delta stream, GPU, playback), B = fixes, C = Lucy's look + avatar polish, D = a theme
selector with new themes (bored of the circuitry look). Knowledge folders, plugins panel, tool routing moved to "Later".

### 2026-12-05, session 6: llama.cpp update added to phase A (A6)
User asked to include researching and adopting the latest llama.cpp in phase A, noting an ASR update. A quick web
search confirmed that recent llama.cpp builds run ASR models (e.g. Qwen3-ASR, Voxtral) through the multimodal path;
details of the newest release were not verified in this session: the next session reads the release notes first.

### 2026-12-05, session 7: phase A started, measure kit (`Lucy_Core_voicebench_kit.zip`)
Answers: lucy_audio may be changed (all of it), Vulkan only, English only. Read Lucy's voice path and the Cielvox C++
engine. Suspects (docs/VOICE.md): hidden 16/12 stream defaults (the spec's 8/8 is never applied), decoder graph
rebuilt for every new chunk size, backbone/depth graphs released after each request, ~49 GPU waits per frame
(16 cacheable embedding projections), browser chunks as files + one GET each and held back until the text loop
yields. Shipped the bench first (src/lucy/voice_bench.py, `.\lucy.ps1 voice-bench [--quick|--attach]`,
tests/test_voice_bench.py: 15 tests incl. a fake SSE server; mutation-checked the stutter counter). Tested here only
against a fake voice server: no GPU, no real engine.

### 2026-12-05, session 7: phase A built (`Lucy_Core_phaseA.zip`)
Bench (before): idle RTF 0.72-0.77, first event 0.32 s then a 1.3 s gap (engine-default 16/12), chat model busy RTF
1.15-1.25 (the real stutter cause), 8/x 1.6 (slow, cause unknown), 16/4 best (0 stutters, 450 ms lead), frames ~90 % of
the time with only ~1/6 in the backbone (the depth decoder's 15 small GPU jobs per frame), decoder graph rebuilds
0.35-0.58 s. Built: Lucy sends 16/4; lucy_audio projection cache + kept graphs + decoder graph cache with right-padding
(causal decoder, exact) + session default 16/4, each switchable (LUCY_AUDIO_*); voice inline in the chat SSE
(`{"pcm"}`), idle ticks so audio flows during tools (speech_pipeline.with_idle_ticks), page always plays the voice,
fades + growing restart lead; doctor reads the bench; `.\lucy.ps1 audio build`; `.\lucy.ps1 llama ...` (llama.cpp
v1.0.0 Nov 13 is the newest stable; nightlies b126xx; the tool picks the newest 14+ days old); STT engine `asr`
(lucy/asr_server.py, port 47826, runtime/data/asr.json) + `voice-bench --stt` (round trip, WER). Tests: test_voice_bench,
test_voice_streaming, test_llama_update, test_asr_engine, test_audio_build; browser test (inline pcm + stutter lead,
mutation-checked). Not checked here: the C++ build (syntax only), GPU, real audio, Windows, FastAPI tests.

### 2026-12-05, session 7: audio build fix (`Lucy_Core_audiobuild_fix.zip`)
`.\lucy.ps1 audio build` failed: lucy_audio\build\windows-vulkan-release was copied from the friend's PC
(CMakeCache.txt made for D:/AI/stelnet_audio_final), so CMake refused it. audio_setup now spots a cache made for another
folder, renames the build folder to `windows-vulkan-release.old-<time>` (its exe kept as a fallback) and builds clean
(first build compiles everything). tests/test_audio_build.py (+2, mutation-checked).

### 2026-12-05, session 7: bench 2 + round 2 (`Lucy_Core_phaseA_round2.zip`)
Bench 2 after the build: 16/4 needs 150-200 ms lead (was 450-1100), whole reply 200 ms (was 600-950), 8/x 31 -> 4
stutters (decoder graph rebuilds were the cause), projection cache: no gain (GPU-wait theory wrong), chat busy still
RTF 1.36. Round 2: per-part frame timing (lucy.* timing lines, bench prints per-frame ms), one-row depth decoder without
CFG (LUCY_AUDIO_DEPTH_SINGLE), first event 10 frames (stream_first_frames_per_event; Lucy 16/2+10, retry without it on
an old build), bench compares off / on-with-pair / on incl. the chat-busy case. Syntax-checked only; needs audio build.

### 2026-12-05, session 7: bench 3 + round 3 (`Lucy_Core_phaseA_round3.zip`)
Bench 3: per frame backbone 10.6 / depth steps 32.7 / depth start 5.1 / heads 3.8 / sampling 0.5 / projection 0.3 ms;
one-row depth 0.885 -> 0.839; all off vs on 1.66 -> 0.84; 16/2+10 needed 700-1050 ms lead -> Lucy sends 16/0+12; busy
case not measured (no model loaded). Round 3: Vulkan queue priority (ggml-vulkan, GGML_VK_QUEUE_PRIORITY=high set by
voice_control / bench via speech_pipeline.audio_env, falls back to normal), bench variants off / on-normal-priority /
on, a note when no chat model is loaded, report trimming (keep 10). Header status line is live (user request):
statusFromLlm + pollStatus in chat.js (/api/llm/status every 5 s, 1 s while loading; Connecting / Disconnected /
Loading X / X ready / X unloaded / Model error / X offline; restart and stop hold their text); browser test,
mutation-checked. ggml-vulkan.cpp could not be compiled here (no Vulkan headers).

### 2026-12-06, session 7: bench 4, phase A closed
Bench 4: alone 0 stutters for 16/0+12, first sound 1.3-1.6 s (~0.25 s sooner); chat model busy RTF 1.09-1.16 (safe lead
1.1-1.75 s in the bench's non-stop chat load); GPU priority high vs normal: 1.164 vs 1.175 (no effect). The user heard no
stutters in real use (a poem) and closed phase A as good enough. Left for later (not needed now): the depth decoder on
the CPU or a newer ggml in lucy_audio (the busy case), a bigger first-piece lead while the model is still writing (only
if stutters show up). A6 user steps still open: llama fetch / bench / use, optional STT round trip.

### 2026-12-06, session 7: phase B built (`Lucy_Core_phaseB.zip`)
B0-B8 as in the table. Tests: test_message_ids, test_chat_title, test_skills_panel, test_gpu_usage, test_git_tool,
test_pptx_tools, test_stt, test_voice_control (new); test_voice_streaming, test_avatar_mini_chat, test_memory, test_evals,
browser test (B0 holds, B2 panel, B4 slow tables) extended; mutation-checked B0, B1, B2 (UI + db), B3, B4, B7. One old
test (test_chat_search) inserted rows by position and broke on the new id column: test bug, fixed. Not run here:
FastAPI tests (stt routes, skills routes, mini chat), real GPU / Windows counters.

### 2026-12-06, session 7: phase B test fix (`Lucy_Core_phaseB_fix1.zip`)
1536 passed, 1 failed: the B0 browser check wanted a wait above 1.0 s; on the user's PC it was 0.98 s (how much of
piece 1 is still queued depends on machine speed). Test bug: now "clearly waits" (0.5-2.5 s). The G2 guard notes were
Lucy herself running during the tests (auth_sessions, jobs WAL), not the tests.

### 2026-12-06, session 7: quick evals + B9-B11 (`Lucy_Core_phaseB_fix2.zip`)
Quick evals: 4B 6/8 (17x23 wrong, quoted an injected command), 12B 3/9 (answers repeated after each sticker:
"Jasmine. Jasmine. Jasmine.", up to 3 stickers, 200 s / timeouts from the extra rounds, "Saturday" at 02:55 Sunday).
The memory cases had written "favourite tea is jasmine" into the real memory (the user deleted it by hand).
Fixed as B9 (stickers), B10 (eval memory), B11 (prompt nudges). Persona .core/personas/lucy.md changed: seal.bat.

### 2026-12-06, session 7: phase C built (`Lucy_Core_phaseC.zip`)
Answers: editor sections Hair, Face & eyes, Clothing, Body & extras; outfit changes only when the user asks; one default
look per chat model (same face, other clothes / hair colour). Built: src/lucy/avatar_look.py (cdi3 + bridge ranges ->
sections / controls; Looks store with defaults per chat model), avatar_control (apply_look clears the old persisted
look first; apply_default_look on avatar start and when the chat model changes; model picker list/choose/find; real
expression names into the avatar_act tool), routes_avatar (options, preview, looks CRUD, default, import/export,
models), avatar_act outfit=<saved look>, proactive greet (wave / bounce), the Customize panel in chat.js (tabs, switch /
picker / colour / slider, live preview, undo, reset group / all, surprise me, save as, wear, rename, duplicate, delete,
export, import, per-model defaults, model picker). Eval follow-ups: read-config expects :47821 (test bug: old 8080),
an approval card no longer hangs an eval (declined, reported), sticker cooldown per chat (none if one of her last 3
replies had one). Tests: test_avatar_look (fixture: trimmed 2wintails cdi3), test_avatar_looks_routes (FastAPI, PC),
test_avatar_polish, test_sticker_rules (+2), browser test (Customize: preview, undo, save, default per model;
mutation-checked). Not done: the 2048 phone texture option (docs/AVATAR.md says why).

### 2026-12-06, session 7: phase C test fixes (`Lucy_Core_phaseC_fix1.zip`)
1567 passed, 2 failed. /api/avatar/look/options answered 503 "Open Lucy Avatar first"; the smoke test wants the usual
"not running" wording: now "Lucy Avatar is not running: open it first" (code). test_default_look_per_chat_model: setting
the default for lucy-12b already applied it (lucy-12b is the loaded model in the test), so the next call correctly did
nothing: test bug, the test now starts from "nothing applied".

### 2026-12-06, session 7: phase C round 2 (`Lucy_Core_phaseC_round2.zip`)
User feedback (screenshots): Customize as a collapsible LEFT panel, the avatar in the middle, the chat a collapsible
RIGHT panel (both like the main sidebar: rail when collapsed, drawers over her on a phone, remembered); the avatar's
behaviour settings and model picker moved into Customize (Avatar tab); the panel reorganized (tabs + Looks / Avatar
tabs, a list of looks with Wear and a ⋯ menu, "Each model starts in", a one-line footer: wearing / unsaved + Save as);
panning (renderer.js, embedded mode: drag = pan, wheel / pinch = zoom at the pointer, double-click = reset; needs
`.\lucy.ps1 avatar build`); the default look now comes back on reopen (the page calls /api/avatar/looks/wear-default
once the model is on screen: at start it was too early); clothing colours (the user asked): a multiply colour per
named clothing piece (cdi3 Parts grouped, 67 on 2wintails; renderer resolves "part:<id>" to its meshes; saved in
looks as "tints", applied after clearing old colours); a typed-out sticker becomes a face, mini chat renders markdown.
Test fix: git_remote's hints found "401" inside a temp-folder timestamp and blamed the token for a rejected push
(real bug: status codes now whole numbers only, "behind the remote" checked first).

### 2026-12-06, session 7: phase C round 3, the item-card Customize (`Lucy_Core_phaseC_round3.zip`)
User: colours missed collars / ties / shoes / horns / wings; wanted MMO-style item cards instead of sliders, and each
item's colour in its own row. Confirmed first: only the UI changes, the 2wintails model is never modified (cards set the
artist's own parameters; colours are live multiply tints; Lucy's files live in runtime). Built: renderer.js
wardrobeRow (per picker: the meshes whose visibility changes with its value = the item = its exact colour target, skin
parts excluded; a cropped picture per variant; values restored) + partMeshIds (round 2 colours -> meshes);
src/lucy/avatar_wardrobe.py (runtime/avatar/wardrobe/<model>/rows.json + PNGs, safe names, skin_parts, item_name);
routes: /api/avatar/wardrobe/row | picture/{name} | clear, options carry item / options (pictures) / meshes per picker,
/api/avatar/look/tint takes meshes; apply clears every wardrobe mesh first; the panel: rows of cards with the colour
icon in the row head, colour sets as round buttons with their sliders, "Adjust (n)" folds, a "Make item pictures"
banner and a progress cover, round 2 colours migrate onto the rows. Tests: test_avatar_wardrobe (+ node test running
the REAL wardrobeRow on a fake model: meshes, skin excluded, restore, crop maths), routes, browser (banner -> pictures ->
cards -> row colour -> save), mutation-checked (pictures, row colour, skin exclusion). Needs `.\lucy.ps1 avatar build`.

### 2026-12-07, session 7: phase C round 4, cards done right (`Lucy_Core_phaseC_round4.zip`)
User (screenshots): repeated / blended cards, Shirt / Collar / Shoe / Stockings / Horns still sliders, shirt not
colourable. Cause (my logic, nothing left out on purpose): round 3 made a card per whole number (the artist's variants
sit at points like 0 / 10 / 20, in between are blends) and only number-shaped "Type" settings became cards. Answers:
cards for items, switches for "Hide ...", scan everything (20-60 s is fine), "None" first. Built: renderer wardrobeRow
reads the real variant points (Core parameters.keyValues; fallback: whole numbers or 41 samples with blends dropped),
keeps one card per distinct look (the crispest value), "None" first, swaps:false for settings that only bend;
avatar_wardrobe: scannable (191 of 342 settings on 2wintails; the 151 left out are positions / lengths / sizes /
colour values, checked by name), HIDE_SETTING, rows carry "swaps"; routes: every scannable setting gets scan/item,
cards only for swapping rows, round 3 rows count as "make again"; panel: cards from the scan, surprise picks a card;
colour sets accept "Pupil (Hue)" names (10 real colour controls now). Tests: the node test runs the real renderer
code on a fake model with variant points 0/10/20/30, blends and a repeated look (one card per look, none first, no
blends in sampled mode, a bending setting is not a row; mutation-checked: dedupe off fails), wardrobe, routes (round 3
file -> not ready), look (bracketed colour names), browser (scan without fixed values, one card per look).

### 2026-12-07, session 7: phase C round 5 (`Lucy_Core_phaseC_round5.zip`)
User review: no "None" on ~25 rows, cardigan / Demon horns / head wings not cards, shoe / thighband / tail cards mapped
wrong (overlaps), mode tabs misaligned only in the desktop app. Causes: (1, 3) the model hides bits of other clothes when
an item goes on (hoodie -> shirt sleeves, boots -> stocking feet); the scan counted them as the item, so the bare state
was never empty (no None), colours and pictures included other clothes, cards differing only by covered bits looked
like repeats or the wrong item. (2) the scan ran on her current outfit, which hid the cardigan; Demon A/B/C and Head Wing
A-E are separate switches. (4) the desktop app's Chromium does not stretch a <button>'s content. Built: renderer finds
the item's folder (deepest common part of the pieces only one variant shows) and drops changing pieces outside it;
scans on the model's default outfit (base values), retries on hers; a scan report per row (values, bare, item,
covered, looks) kept in rows.json; avatar_wardrobe.combine_exclusive (letter sets -> one combo row, None first, one
colour; per-letter sliders -> one "multi" slider); the panel handles combos (a card sets every member) and multi
sliders; mode-face min-height. Tests: node fakes for hoodie/sleeve (None, colour = hoodie only), shoes without a bare
variant (no fake None, feet not in the colour), cardigan under a hoodie (base outfit), mutation-checked (covered logic
off -> exactly the reported symptoms); combine tests (Demon, Head Wing, single letters left alone); browser: combo row
(found and fixed a real bug: letter cards never showed as selected), mode tabs level. The alignment test cannot
reproduce the desktop app's older Chromium: the user confirms.

### 2026-12-07, session 7: phase D built (`Lucy_Core_phaseD.zip`)
Answers: themes Glass, Soft light, Clean minimal dark + Oilslick (user's idea: oil on black, slowly animated); Circuit
and Oilslick are the premium (animated) ones; the theme is kept in Lucy (same on phone and PC); Light / Dark is
replaced completely (Circuit keeps the dark look, Light is dropped; old values map dark -> circuit, light -> paper).
Built: ui/themes.css (4 token sets + Oilslick layer .fx-oil with slow drifting conic sheens with dark gaps and a
shimmering name, Glass backdrop blur, the tile previews, reduced-motion stop), chat.css loses the Light block,
src/lucy/ui_settings.py + GET/POST /api/ui/settings + GET /themes.css (public, like chat.css), chat.html paints the
cached theme before first paint, Settings tiles (chat.js THEMES / chooseTheme / loadThemeFromLucy), health.html and
memory.html follow the theme. Checked by eye on screenshots of all five (fixed: Oilslick too foggy, Glass button
contrast). Tests: test_themes (storage, migration, every theme sets every token, pages, reduced motion, routes),
browser (each theme: contrast text >= 7, muted >= 4.5, accent button >= 4.5, right art layer, no errors, phone has no
sideways scroll, the choice comes back from Lucy after a reload, the other pages follow; mutation-checked).
Known small follow-up: demon-horn colour target (user sends rows.json).
