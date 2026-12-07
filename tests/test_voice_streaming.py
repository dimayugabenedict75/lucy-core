"""Stutter-free voice streaming, Lucy's side (V5 A2): the stream settings sent to lucy_audio, voice chunks inline in
the chat's event stream, and audio that keeps flowing while a tool runs (idle ticks)."""
import asyncio
import json
from pathlib import Path

import pytest

from lucy.server import speech_pipeline as S

ROOT = Path(__file__).resolve().parents[1]


# -- the settings sent with every piece -------------------------------------------------------------------------
def test_stream_options_default_to_the_measured_setting():
    assert S.tts_stream_options({}) == {"stream_frames_per_event": 16, "stream_lookahead_margin": 0,
                                        "stream_first_frames_per_event": 12}
    # NOT the engine's hidden 16 / 12 (a 0.32 s first chunk, then a gap), not 8 / x (slower than real time), not
    # 16/2+10 (a 0.64 s first chunk that ran dry: 700-1050 ms of lead needed, bench 3)
    assert (S.TTS_FRAMES_PER_EVENT, S.TTS_LOOKAHEAD, S.TTS_FIRST_FRAMES) == (16, 0, 12)


def test_stream_options_env_overrides_and_bad_values():
    env = {"LUCY_TTS_FRAMES_PER_EVENT": "24", "LUCY_TTS_LOOKAHEAD": "0", "LUCY_TTS_FIRST_FRAMES": "0"}
    assert S.tts_stream_options(env) == {"stream_frames_per_event": 24, "stream_lookahead_margin": 0}   # 0 = not sent
    bad = {"LUCY_TTS_FRAMES_PER_EVENT": "0", "LUCY_TTS_LOOKAHEAD": "x"}
    assert S.tts_stream_options(bad) == {"stream_frames_per_event": 16, "stream_lookahead_margin": 0,
                                         "stream_first_frames_per_event": 12}


def test_an_old_lucy_audio_that_refuses_the_first_event_option_still_speaks():
    src = (ROOT / "src/lucy/server/api.py").read_text(encoding="utf-8")
    assert '_TTS_FIRST_REFUSED = {"refused": False}' in src
    assert 'request_body["options"].pop("stream_first_frames_per_event", None)' in src
    assert "async for media in _stream_tts_to_sse(text, voice, end=end, browser=browser):" in src


def test_lucy_audio_knows_the_first_event_option():
    cpp = ROOT / "lucy_audio/src/models/cielvox_2_6/session.cpp"
    if not cpp.is_file():                         # the plugin is copied in separately
        return
    src = cpp.read_text(encoding="utf-8")
    assert '"stream_first_frames_per_event"' in src and "stream_first_frames_per_event_ > 0" in src
    gen = (ROOT / "lucy_audio/src/models/cielvox_2_6/generator.cpp").read_text(encoding="utf-8")
    assert 'lucy_env_flag("LUCY_AUDIO_DEPTH_SINGLE", true)' in gen
    assert "depth_pair->decode_embeddings_batched(depth_next_embed_staging_, 1)" in gen
    assert '"cielvox_2_6.lucy.depth_decode_ms"' in gen


# -- voice chunks inline ----------------------------------------------------------------------------------------
def test_media_line_inline_pcm_and_paths():
    line = S.media_line("PCM:AAEC")
    assert line == 'data: {"pcm": "AAEC"}\n\n'
    assert json.loads(S.media_line("C:/x/sticker.png")[6:]) == {"media": "C:/x/sticker.png"}


def test_chat_route_passes_pcm_without_parsing_or_saving_it():
    src = (ROOT / "src/lucy/server/routes_chat.py").read_text(encoding="utf-8")
    assert "if event_data.startswith('data: {\"pcm\"'):" in src
    # the voice event goes out before the code that records content / media for the history
    assert src.index("data: {\"pcm\"") < src.index("full_response += parsed[\"content\"]")


# -- audio keeps flowing while nothing else happens --------------------------------------------------------------
async def _slow_source(items, delay):
    for it in items:
        await asyncio.sleep(delay)
        yield it


def test_idle_ticks_while_the_source_is_quiet_and_order_is_kept():
    async def go():
        out = []
        async for x in S.with_idle_ticks(_slow_source(["a", "b"], 0.12), interval=0.02):
            out.append(x)
        return out
    out = asyncio.run(go())
    assert [x for x in out if x is not None] == ["a", "b"]
    assert out.count(None) >= 4                  # ticks came while the source was busy (a tool running)


def test_idle_ticks_pass_errors_through():
    async def boom():
        yield 1
        raise RuntimeError("model died")

    async def go():
        got = []
        with pytest.raises(RuntimeError):
            async for x in S.with_idle_ticks(boom(), interval=0.01):
                got.append(x)
        return got
    assert 1 in asyncio.run(go())


def test_idle_ticks_stop_the_source_when_the_caller_stops():
    closed = []

    async def endless():
        try:
            n = 0
            while True:
                await asyncio.sleep(0.01)
                n += 1
                yield n
        finally:
            closed.append(True)

    async def go():
        gen = S.with_idle_ticks(endless(), interval=0.005)
        async for x in gen:
            if x == 3:
                break
        await gen.aclose()
        await asyncio.sleep(0.05)
    asyncio.run(go())
    assert closed == [True]


def test_speech_reaches_the_page_during_a_long_tool_call():
    """End to end with the real pipeline: the voice for text said before a tool call comes out WHILE the tool runs
    (the old loop only handed it out when the next text arrived, after the tool)."""
    async def synth(text):
        for i in range(3):
            await asyncio.sleep(0.02)
            yield f"PCM:{text[:3]}{i}"

    async def agent():
        yield "content"
        await asyncio.sleep(0.5)                 # a tool call: no events for half a second
        yield "after"

    async def go():
        p = S.SpeechPipeline(synth, min_chars=5)
        p.feed("Hello there. ")
        p.flush()
        seen_during_tool = []
        phase = "before"
        async for ev in S.with_idle_ticks(agent(), interval=0.02):
            if ev == "content":
                phase = "tool"
            elif ev == "after":
                phase = "after"
            if ev is None and phase == "tool":
                seen_during_tool += p.pending()
        rest = [m async for m in p.finish()]
        return seen_during_tool, rest
    during, rest = asyncio.run(go())
    assert during == ["PCM:Hel0", "PCM:Hel1", "PCM:Hel2"] and rest == []


def test_chat_engine_uses_idle_ticks_and_inline_lines():
    src = (ROOT / "src/lucy/server/chat_engine.py").read_text(encoding="utf-8")
    assert "_with_idle_ticks(agent.run(messages)) if _speech is not None else agent.run(messages)" in src
    assert "if ev is None:" in src and "_media_line(m)" in src
    assert 'if media_event.startswith("PCM:"):' in src


def test_page_plays_inline_pcm_and_always_asks_for_browser_playback():
    js = (ROOT / "ui/chat.js").read_text(encoding="utf-8")
    assert js.count("playPcmBase64(data.pcm, 24000") == 2           # main chat + the avatar's mini chat
    assert "if (voiceMode) formData.append('voice_playback', 'browser');" in js
    assert "PCM_FADE_SEC" in js and "PCM_RESUME_MAX_SEC" in js


def test_api_sends_the_options_and_yields_inline_pcm():
    src = (ROOT / "src/lucy/server/api.py").read_text(encoding="utf-8")
    assert "_TTS_STREAM_OPTIONS = _tts_stream_options()" in src
    assert 'yield f"PCM:{audio_b64}"' in src and "pcm_{_uuid" not in src      # no more file per chunk


def test_lucy_audio_runs_with_high_gpu_priority_unless_told_otherwise():
    assert S.audio_gpu_priority({}) == "high"
    assert S.audio_gpu_priority({"LUCY_AUDIO_GPU_PRIORITY": "normal"}) == ""
    assert S.audio_gpu_priority({"LUCY_AUDIO_GPU_PRIORITY": "Realtime"}) == "realtime"
    env = S.audio_env({"PATH": "x", "GGML_VK_QUEUE_PRIORITY": "stale"})
    assert env["GGML_VK_QUEUE_PRIORITY"] == "high" and env["PATH"] == "x"
    vc = (ROOT / "src/lucy/server/voice_control.py").read_text(encoding="utf-8")
    assert "env=audio_env()," in vc


def test_ggml_vulkan_asks_for_the_queue_priority_and_falls_back():
    f = ROOT / "lucy_audio/external/ggml/src/ggml-vulkan/ggml-vulkan.cpp"
    if not f.is_file():                           # the plugin is copied in separately
        return
    src = f.read_text(encoding="utf-8", errors="replace")
    assert 'getenv("GGML_VK_QUEUE_PRIORITY")' in src and "VK_QUEUE_GLOBAL_PRIORITY_HIGH_EXT" in src
    assert "queue priority refused" in src                     # the driver may say no: normal priority, not a crash


# -- B0: pauses only between sentences ---------------------------------------------------------------------------
def test_the_first_chunk_of_a_piece_carries_its_length():
    line = S.media_line("PCMS:240:AAEC")
    assert line.startswith('data: {"pcm"')                     # routes_chat's fast path still sees it
    assert json.loads(line[6:]) == {"pcm": "AAEC", "piece": 240}
    assert json.loads(S.media_line("PCMS:x:AAEC")[6:]) == {"pcm": "AAEC", "piece": 0}


def test_chat_engine_marks_where_each_piece_starts():
    src = (ROOT / "src/lucy/server/chat_engine.py").read_text(encoding="utf-8")
    assert 'yield f"PCMS:{len(clean)}:{media_event[4:]}"' in src


def test_page_passes_the_piece_length_to_the_player():
    js = (ROOT / "ui/chat.js").read_text(encoding="utf-8")
    assert js.count("playPcmBase64(data.pcm, 24000, data.piece || 0)") == 2
    assert "function _pcmPieceHold(pieceChars, firstChunkSec, rate)" in js
