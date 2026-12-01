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
| `LUCY_AUDIO_PREBUFFER_MS` | 800 | sound queued before playback starts (PC-speaker player; the browser player uses 0.8 s too) |
| `LUCY_AUDIO_RESUME_MS` | 600 | sound queued again after the voice ran dry, before it continues |
| `LUCY_TTS_FRAMES_PER_EVENT` | model default (8) | codec frames per audio event (80 ms each) |
| `LUCY_TTS_LOOKAHEAD` | model default (8) | frames held back to smooth the joins (6 / 12 measured 3x slower here) |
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
