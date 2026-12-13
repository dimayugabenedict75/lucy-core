# Voice mode: smooth streaming

## What was wrong (review of lucy_audio + Lucy's voice code, 2026-12-01)

1. **Slow start: the voice model was loaded on demand and thrown away after 5 minutes.** `server.json` has
   `lazy_load: true`, and Lucy started the server with `--idle-unload-ms 300000`, so the first reply (and every reply
   after 5 quiet minutes) waited for Cielvox to load onto the GPU again.
2. **Gaps between sentences: Lucy spoke each sentence inside the text loop.** While a sentence was synthesized the
   text stopped, the next sentence could only start after that, and every sentence paid the TTS start-up cost (text
   encoding + the first 8 + 8 frames, about 1.3 s of audio, before the first sound) while nothing was playing.
3. **Re-buffering after every sentence:** the player was told "end of speech" after each one, so it went silent
   and waited for a fresh 300 ms pre-buffer before the next.
4. Not a bug, but it matters: the server prints that it is tuned for CUDA; on the AMD card it runs on Vulkan, and the
   chat model (llama.cpp, also Vulkan) shares the same GPU.

## What changed

- **Model stays loaded** while the voice server runs (`LUCY_TTS_IDLE_UNLOAD_MS`, default 0). Turning voice mode off
  ends the server, which frees the GPU memory.
- **Warm-up:** right after voice mode is switched on, Lucy speaks one short word into nothing, so the model is
  loaded before your first message. `GET /api/voice/status` shows `warmup: ready / warming / failed`.
- **Speech beside the text** (`src/lucy/server/speech_pipeline.py`): text streams without waiting; ONE worker speaks
  the pieces in order and synthesizes the next while the current one plays; the first piece is the first sentence
  (talks quickly), later pieces gather sentences to about 120 characters (fewer start-ups, more natural melody);
  the player hears "end" once.
- Pre-buffer 300 -> 450 ms at the start of a reply (the voice now overlaps the model's text on the GPU).

## Knobs (environment variables for the launcher)

| Variable | Default | What it does |
|---|---|---|
| `LUCY_AUDIO_PREBUFFER_MS` | 1000 | sound queued before playback starts (PC-speaker player; the browser player uses 1.0 s, 1.25 s while her text is still arriving: V6 C3) |
| `LUCY_AUDIO_RESUME_MS` | 600 | sound queued again after the voice ran dry, before it continues |
| `LUCY_TTS_FRAMES_PER_EVENT` | 16 (V5) | codec frames per audio event (80 ms each); 8 measured 2x slower here |
| `LUCY_TTS_LOOKAHEAD` | 0 (V5) | frames held back before each event (the decoder is causal: more buys nothing) |
| `LUCY_TTS_FIRST_FRAMES` | 12 (V5) | frames in the FIRST event only (sooner first sound); 0 = same as the others |
| `LUCY_AUDIO_GPU_PRIORITY` | high | lucy_audio's GPU queue priority (Vulkan global priority): high / realtime / normal |
| `LUCY_AUDIO_DEPTH_SINGLE` | 1 | lucy_audio: depth decoder on one row when CFG is off (0 = the old duplicated pair) |
| `LUCY_AUDIO_PROJECTION_CACHE` | 1 | lucy_audio: cache the depth projection of each code (0 = old way, for comparing) |
| `LUCY_AUDIO_DECODER_GRAPH_CACHE` | 1 | lucy_audio: keep decoder graphs by size (0 = rebuild on every size change) |
| `LUCY_AUDIO_RELEASE_GRAPHS` | 0 | lucy_audio: 1 = free the backbone/depth graphs after every request (old way) |
| `LUCY_STT_ENGINE` | llm | mic button: `llm` (chat model's ears), `audio` (lucy_audio ASR), `asr` (own llama-server, V5) |
| `LUCY_TTS_IDLE_UNLOAD_MS` | 0 | unload the voice model after this much quiet (0 = never while voice is on) |
| `LUCY_TTS_WARMUP` | 1 | 0 = no warm-up when voice mode starts |

## If it is still choppy: send the log

Every sentence is measured in `runtime\logs\deltastream_chunks.log` (arrival gaps, how far ahead of real time the
stream is, underruns, time to first audio, real-time factor). Ten lines of it from a choppy reply tell exactly
whether the GPU is too slow (real-time factor above 1) or something else waits.

Later, optional: lucy_audio can be built with HIP/ROCm (`ENGINE_ENABLE_HIP`) instead of Vulkan; on an RX 9060 XT
that may be faster, but needs AMD's HIP SDK on Windows. Measure first.

## Measured 2026-12-01 (after the fixes)

Real-time factor 0.73 (the voice is made ~1.4x faster than it plays; October was 0.5), but every piece pays ~1.9 s
before its first sound and a slow second event. So: few, long pieces (first sentence alone, then ~240+ characters)
and 0.8 s of lead. Getting the speed back to October's 0.5 (GPU memory, sounddevice for the PC-speaker player) would
make the joins disappear completely.

## V5 phase A: research notes (session 7, 2026-12-05, from reading the code; numbers come from the bench)

Measure with `.\lucy.ps1 voice-bench` (voice mode off first; `--quick` for ~3 min, `--attach` to use a running voice
server). The report lands in `runtime\logs\tts_bench\<time>.md` and is compared with the previous run.

Suspects found in the code (each one to be confirmed or ruled out by the bench before it is changed):

1. **Hidden stream defaults.** `model_specs/cielvox_2_6.json` advertises frames_per_event 8 / lookahead 8, but the
   server never applies spec defaults: `CielVox2_6Session` uses its own 16 / 12 (`session.h`, and `reset()` sets them
   back after every request). With 16 / 12 the first event carries only 4 frames (0.32 s) and the next one needs
   16 more frames of work (~0.9 s at RTF 0.73): the player runs dry right after the first words.
2. **Decoder graph rebuilds.** `BreezeSpeechDecoderRuntime::decode_window_samples` caches ONE graph (Vulkan), keyed by
   chunk size = left context (grows 0 -> 25 frames) + emitted frames. The first 4-5 events of every piece and the final
   event all have different sizes, so the graph (and its GPU buffer) is rebuilt each time. The bench's engine breakdown
   shows this as spikes in "codec per event".
3. **Graphs released after every request.** `end_stream()` calls `release_runtime_graphs()` on the backbone and the
   depth decoder, so every piece rebuilds them: part of the ~1.9 s per-piece start-up.
4. **Many small GPU syncs per frame.** One 80 ms frame = backbone step + depth prefill + 15 x (head logits, embedding
   projection, depth step), each followed by `ggml_backend_synchronize` and a read-back: ~49 waits per frame. Driver
   overhead per wait is higher on Windows (AMD Vulkan) than on Linux (Mesa RADV), a likely reason the friend's identical
   GPU sounds smooth. The 16 embedding projections per frame (`project_single` on a host row) give the same result for
   the same row every time, so they can be cached: exact output, fewer waits.
5. **Lucy side (browser player).** Every delta is written to a .pcm file and fetched with its own HTTP request, and the
   media events only leave the server when the text loop yields (new text): during a tool call or a prompt re-read the
   audio waits on the server while the page runs dry.
6. **No text streaming into Cielvox.** The engine reports StreamingInputKind::None: the whole piece's text is encoded
   up front, so "speak while the text still arrives" stays a Lucy-side job (pieces). The per-piece start-up cost is
   what to shrink.

What the bench records: time to first sound, the size of the first event, the gap to the second event, speed (RTF),
stutters for pre-buffers 300-1200 ms and the smallest stutter-free pre-buffer, join quality vs the same speech decoded
in one go (SNR around the joins), a whole 60 s reply spoken as Lucy's pieces (stutters at joins vs inside pieces), the
same with the chat model writing, and an engine time breakdown (prompt, prefill, frames, codec per event).

## V5 phase A: what the numbers said and what changed (session 7)

### Measured before (voice bench 2026-12-05 20:05, RX 9060 XT, engine-default = 16 / 12)

- Alone on the GPU: 0.72-0.77 s of work per 1 s of audio; first sound ~1.5 s; the FIRST event carried only 0.32 s,
  the second came 1.25-1.4 s later: one stutter right after she starts (pre-buffer 800 ms was not enough; 950-1100 was).
- **With the chat model writing: 1.15-1.25 s per 1 s = she cannot keep up = stutters.** This is the real cause in use.
- 8 / x: 1.4-1.6 s per 1 s (much slower, cause not found; avoided). 16 / 4: 0 stutters on the 50 s story with 450 ms
  of lead. 24 / 32 frames: no stutters but 2.3-3.1 s to the first sound.
- Engine breakdown (medium text): frames 9.1 s of 10.1 s wall; the backbone only 1.6 s of it, so ~50 ms per 80 ms
  frame goes to the depth decoder's 15 steps, each a separate GPU job + wait + read-back. The codec decoder is ~10 %;
  its graph rebuilds showed as 0.35-0.58 s spikes (3-5 per piece).
- Join quality (SNR around joins vs one-go decoding) ~15-20 dB for every setting: the lookahead does not change it
  (the decoder is causal), so a small lookahead is free latency.

### Changed

- Lucy sends 16 / 4 with every piece (speech_pipeline.TTS_*; env override). lucy_audio's own default is 16 / 4 too.
- lucy_audio (C++, small diffs, each switchable for comparison):
  - the depth projection of each code is cached: 16 GPU round trips fewer per frame, exactly the same numbers;
  - backbone / depth graphs are kept between requests (decode capacity rounded up so the next piece fits);
  - decoder graphs are kept by size (rounded to 16 frames, up to 6) and a shorter window runs in a bigger graph
    with zero codes on the right: exact, because every decoder layer is causal;
  - graph contexts for the cached decoder graphs are sized from the node count instead of 1 GiB each.
- Lucy side: voice chunks go to the page INSIDE the chat stream (`{"pcm": base64}`; no file and no request per
  chunk); finished audio leaves the server while a tool runs (idle ticks); the page always plays the reply's voice
  (on the device you chat on: PC, desktop app, phone; with or without the avatar); 4 ms fades where sound stops or
  restarts (no clicks); after a stutter the restart lead grows (0.8 -> 1.2 -> 1.8 -> 2.5 s) for the rest of the reply.
- The PC-speaker player (sounddevice) is only used for spoken reminders now; the doctor no longer warns without it.
- Doctor "Voice speed" reads the newest bench report (Lucy's setting, idle and with the chat model busy).
- Rebuild after the C++ change: `.\lucy.ps1 audio build` (voice mode off). Prove it: `.\lucy.ps1 voice-bench`
  (its last section measures the speed-ups off vs on in the same run).

### Research answers (A2)

- One request per reply vs pieces: lucy_audio encodes the whole text before speaking (no text streaming into
  Cielvox), so a whole reply in one request would wait for all of the text; pieces stay. The per-piece start-up
  (prompt + prefill ~0.2 s, graph builds, the first 16 frames) is what the C++ changes shrink.
- First piece: the first sentence alone (talks quickly); later pieces >= 240 characters (unchanged, the bench showed
  0 stutters at piece joins with 16 / 4).
- Sample rate: 24 kHz end to end (Cielvox -> SSE -> Web Audio at 24 kHz); no resampling anywhere.
- Reference voice: cached by the engine (1 slot, hashed samples): no per-piece cost.
- Threads / graph arena: threads only affect CPU work (sampling); arena = host bookkeeping. Not the bottleneck.
- The friend's server.json could not be shared; the likely difference is the driver (Mesa RADV on Linux pays less
  per GPU wait than the Windows AMD driver), which matches ~50 small waits per frame being the cost here.
- Next candidate if the chat-busy case is still above 1.0 after this: compute the 15 depth-head logits on the CPU
  (multi-threaded, from a host copy of the weights) to remove 15 more waits per frame. Not done blind: on this PC it
  trades GPU waits for RAM reads (~126 MB of weights per frame in f32), so it needs a measurement first.

## Speech-to-text (V5 A6)

- Today's engine `llm`: the chat model hears the recording through its audio mmproj (the 4B, Gemma 4 E4B, has one).
- New optional engine `asr`: a dedicated speech-recognition GGUF in its own llama-server on port 47826, started on
  the first voice message, stopped with Lucy. Needs llama.cpp v1.0+ (`.\lucy.ps1 llama fetch` + `use`).
  Setup: download an ASR GGUF + its mmproj (e.g. Qwen3-ASR 1.7B from ggml-org on Hugging Face), write
  `runtime\data\asr.json` {"gguf": "...", "mmproj": "..."} (forward slashes), then compare:
  `.\lucy.ps1 voice-bench --stt` (Lucy speaks 6 known sentences, every engine writes them down: time + word error
  rate + the ASR server's GPU memory). Switch only if it wins: set `LUCY_STT_ENGINE=asr` for Lucy.
- For live mode later (not in V5): llama.cpp v1.0 also has a realtime transcription WebSocket (/v1/realtime) for
  models with a streaming audio encoder, and Gemma 4 streaming audio input; lucy_audio has its own streaming ASR
  route (/v1/audio/transcriptions/live). Compare those when live mode is planned.
- llama.cpp's own TTS (v1.0: /v1/audio/speech endpoint, a few TTS architectures): research only. Lucy's voice is a
  cloned voice (Cielvox with a reference clip); switching would mean a different model and voice. Not pursued in V5.

### Bench 2 (after the first C++ changes, 2026-12-05 21:57)

- 16/4 alone: 0 stutters, needs only 150-200 ms of lead (was 450-1100); the whole 60 s reply needs 200 ms (was 600-950).
- 8/x went from 31 to 4 stutters: the decoder graph rebuilds were what made small events slow.
- The projection cache changed nothing (RTF 0.781 off vs 0.784 on): the "many small GPU waits" theory was wrong;
  ~45 ms per frame is real work somewhere in the depth step.
- Chat model writing: still 1.36 s per 1 s of audio (stutters).

### Round 2

- Per-part frame timing in lucy_audio (backbone, depth start, depth steps, heads, sampling, projection), printed by
  the bench as "per 80 ms frame: ...", so the next change targets the real cost.
- One-row depth decoder when CFG is off (Lucy's case): the pair was the same row twice, so half the depth work was
  thrown away. The bench compares "on, depth pair" vs "on", idle AND with the chat model writing.
- First event of 10 frames, then 16 (lookahead 2): first sound ~0.4 s sooner. Lucy retries without the option once
  if an older lucy_audio refuses it.

### Bench 3 (2026-12-05 22:44) and round 3

- Per 80 ms frame: backbone 10.6 ms, **depth steps 32.7 ms** (15 steps of a 4-layer decoder, ~2.2 ms each),
  depth start 5.1, heads 3.8, sampling 0.5, projection 3.4 -> 0.3 with the cache. The depth steps are the cost: a tiny
  model run 15 times in a row, so per-step overhead (many small GPU jobs), not raw compute.
- One-row depth decoder: RTF 0.885 -> 0.839 (~5 %). Everything off vs on: 1.66 -> 0.84 (mostly the graph caches).
- 16/2+10 started 0.35 s sooner but its 0.64 s first chunk ran dry (700-1050 ms of lead needed): Lucy now sends
  16/0+12 (same 0.96 s first chunk as 16/4, ~0.25 s sooner).
- The chat-busy runs were skipped (no chat model loaded); the bench now says so at the top.
- Round 3: GPU queue priority. lucy_audio (ggml-vulkan) asks the driver for a HIGH priority queue when
  GGML_VK_QUEUE_PRIORITY=high (Lucy sets it; VK_KHR/EXT_global_priority), so the voice's small GPU jobs go ahead of the
  chat model's. If the driver refuses, it falls back to normal and says so on stderr. The bench compares normal vs high
  with the chat model writing: the number that decides the exit check.
- If the busy case still runs above 1.0: candidates are the depth decoder on the CPU (frees the GPU, no contention) or a
  newer ggml in lucy_audio (fewer, fused GPU jobs per step). Both bigger; decide on the numbers.
- Reports: the newest 10 bench and 10 speech-to-text reports are kept; engine_timing.log is deleted after reading.

### Bench 4 (2026-12-06 00:38): phase A closed

- Alone on the GPU: 0 stutters with Lucy's 16/0+12; first sound 1.3-1.6 s.
- Chat model writing non-stop: 1.09-1.16 s per 1 s of audio (safe lead 1.1-1.75 s); in real use the model finishes in a
  few seconds, and the user heard no stutters (a poem, 2026-12-06).
- GPU queue priority (GGML_VK_QUEUE_PRIORITY=high): no measurable effect on the Windows AMD driver (1.164 vs 1.175).
- If stutters come back while she is still writing: give the first chunk more lead while text is still arriving
  (page side, small), then the bigger options: the depth decoder on the CPU, or a newer ggml in lucy_audio.

## V6 C: voice while she writes (session 8)

- **Measured** (`.\lucy.ps1 voice-bench`, 4B): idle RTF ~0.91, while the 4B writes ~1.09. The stutter was right after
  her first words: the page's 0.8 s head start was one stutter short. Now 1.0 s, and 1.25 s while her text is still
  arriving (`PCM_WRITING_LEAD_SEC`). Xenna's 6/12 fixed chunks were the worst setting on this GPU.
- **Phrase cache**: a short piece (60 characters or less) she has said before plays at once from
  `runtime\cache\tts\` (server/phrase_cache.py). The key holds the text, the model, the lucy_audio build and its
  server.json (the voice) and the stream options: a new voice or a rebuild never plays old audio. Only finished audio
  of a plausible length is kept (not after a barge-in). LRU, 400 clips / 60 MB.
- **Fillers**: if nothing of hers was sent to the voice 1.2 s into a voice turn (she is still reading, a tool runs),
  one cached "Hmm." / "Mm." / "Hmm, let me see." / "Let me think." plays (never the same twice in a row). They are
  made once at the voice warm-up. `LUCY_VOICE_FILLERS=0` turns them off.
- The prefix cache idea (skip re-reading the reference voice) was measured first: only ~0.17 s of a ~9 s piece, so
  it was not built.

## V5 B0: pauses only between sentences

The user noticed that the early pauses (while she was still writing) fell on the ends of sentences and sounded
natural. Now that is the rule: the first chunk of each piece (a group of whole sentences) arrives as
`{"pcm": ..., "piece": <characters>}`. The page keeps a running estimate of how fast the voice arrives (wall seconds
per second of audio, from chunk gaps inside a piece). When that is above 1 (behind), it waits at the start of the piece
for `rate x (duration - first chunk) - duration + 0.15 s` (duration ~0.055 s per character, at most 2.5 s), so the piece
then plays to its end without running dry. Ahead of real time: no wait. These waits are counted as sentence pauses,
not stutters (window.__pcmStats).
