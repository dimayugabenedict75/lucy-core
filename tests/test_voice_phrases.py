"""V6 C2: short phrases she said before play from a disk cache at once, and a cached "Hmm." fills the silence while
she is still reading (made at the voice warm-up, never live)."""
import asyncio
import base64
import json
import random
from pathlib import Path

import pytest

from lucy.server import phrase_cache as P
from lucy.server.speech_pipeline import SpeechPipeline

ROOT = Path(__file__).resolve().parents[1]


def _audio(seconds: float, parts: int = 2) -> list:
    raw = b"\x01\x00" * int(P.RATE * seconds)
    step = max(1, len(raw) // parts)
    return [base64.b64encode(raw[i:i + step]).decode() for i in range(0, len(raw), step)]


# --------------------------------------------------------------------------------------------- the cache
def test_a_phrase_comes_back_only_for_the_same_voice_build(tmp_path):
    c = P.PhraseCache(tmp_path)
    sig_a = P.signature("", "cielvox26", None, None, {"x": 1})
    sig_b = P.signature("", "cielvox26", None, None, {"x": 2})
    assert c.get("Sure!", sig_a) is None
    assert c.put("Sure!", sig_a, _audio(0.6)) is True
    assert c.get("Sure!", sig_a) == _audio(0.6) and c.get("  Sure!  ", sig_a)    # spacing does not matter
    assert c.get("Sure!", sig_b) is None                       # other engine settings / build: never old audio
    assert c.get("Sure.", sig_a) is None


def test_the_signature_follows_the_engine_build_and_its_config(tmp_path):
    exe, cfg = tmp_path / "lucy_audio_server.exe", tmp_path / "server.json"
    exe.write_bytes(b"v1")
    cfg.write_text('{"voice": "a"}', encoding="utf-8")
    s1 = P.signature("", "cielvox26", exe, cfg)
    cfg.write_text('{"voice": "another one"}', encoding="utf-8")   # a new voice
    assert P.signature("", "cielvox26", exe, cfg) != s1


def test_cut_off_or_long_audio_is_never_kept(tmp_path):
    c = P.PhraseCache(tmp_path)
    sig = "s"
    assert c.put("Hello there, how are you doing today?", sig, _audio(0.1)) is False   # far too short: cut off
    assert c.put("x" * (P.CACHEABLE_MAX_CHARS + 1), sig, _audio(5)) is False      # a long sentence
    assert c.put("Okay.", sig, []) is False
    assert not list(tmp_path.glob("*.json"))


def test_the_cache_drops_the_least_recently_used(tmp_path):
    import os
    import time
    c = P.PhraseCache(tmp_path, max_items=3)
    for i, t in enumerate(("One.", "Two.", "Three.")):
        c.put(t, "s", _audio(0.5))
        f = c._path(t, "s")
        os.utime(f, (time.time() - 100 + i, time.time() - 100 + i))
    c.get("One.", "s")                                         # used again: now the newest
    c.put("Four.", "s", _audio(0.5))
    assert c.get("Two.", "s") is None and c.get("One.", "s") and c.get("Four.", "s")


def test_the_sse_parser_keeps_only_finished_streams():
    ok = ['data: {"type": "speech.audio.delta", "audio": "AAA="}', "",
          'data: {"type": "speech.audio.delta", "audio": "BBB="}',
          'data: {"type": "speech.audio.done"}']
    assert P.parse_sse_audio(ok) == ["AAA=", "BBB="]
    assert P.parse_sse_audio(ok[:3]) is None                   # no "done": cut off
    assert P.parse_sse_audio(['data: {"type": "error", "error": "x"}']) is None
    assert P.parse_sse_audio(['data: {"type": "speech.audio.delta", "audio": "AAA="}', "data: [DONE]"]) == ["AAA="]


# --------------------------------------------------------------------------------------------- fillers
def test_fillers_are_made_once_and_never_repeat_back_to_back(tmp_path):
    c = P.PhraseCache(tmp_path)
    assert P.pick_filler(c, "s") is None                       # nothing made yet: no filler, no error
    made = []
    assert P.warm_fillers(c, "s", lambda t: made.append(t) or _audio(0.7)) == len(P.FILLERS)
    assert P.warm_fillers(c, "s", lambda t: made.append(t) or _audio(0.7)) == 0   # already there
    assert made == list(P.FILLERS)
    rng = random.Random(3)
    picks = [P.pick_filler(c, "s", rng)[0] for _ in range(20)]
    assert all(a != b for a, b in zip(picks, picks[1:]))
    assert set(picks) <= set(P.FILLERS)


def test_fillers_can_be_switched_off():
    assert P.fillers_enabled({}) and not P.fillers_enabled({"LUCY_VOICE_FILLERS": "0"})


def test_a_filler_plays_while_she_is_still_reading():
    async def go():
        async def synth(text):
            yield f"PCMS:{len(text)}:{text}"
        sp = SpeechPipeline(synth)
        sp.start_filler_timer(lambda: ("Hmm.", ["PCMS:4:hmm", "PCM:hmm2"]), 0.05)
        await asyncio.sleep(0.12)                              # the model is still reading: nothing said yet
        early = sp.pending()
        sp.feed("Octopuses have three hearts. ")
        out = [m async for m in sp.finish()]
        return early, out, sp.filler_played
    early, out, played = asyncio.run(go())
    assert early == ["PCMS:4:hmm", "PCM:hmm2"] and played == "Hmm."
    assert out and out[0].startswith("PCMS:") and "Octopuses" in out[0]           # her words after the filler


def test_no_filler_when_her_words_are_already_on_the_way():
    async def go():
        async def synth(text):
            yield f"PCM:{text}"
        sp = SpeechPipeline(synth)
        sp.start_filler_timer(lambda: ("Hmm.", ["PCMS:4:hmm"]), 0.05)
        sp.feed("Sure! ")                                       # a piece went to the voice first
        await asyncio.sleep(0.12)
        out = [m async for m in sp.finish()]
        return out, sp.filler_played
    out, played = asyncio.run(go())
    assert played is None and "PCMS:4:hmm" not in out


def test_no_filler_after_a_barge_in_or_without_any_cached():
    async def go(hushed, filler):
        async def synth(text):
            yield f"PCM:{text}"
        sp = SpeechPipeline(synth, is_hushed=lambda: hushed)
        sp.start_filler_timer(lambda: filler, 0.03)
        await asyncio.sleep(0.08)
        return sp.pending(), sp.filler_played
    assert asyncio.run(go(True, ("Hmm.", ["PCMS:4:hmm"]))) == ([], None)
    assert asyncio.run(go(False, None)) == ([], None)


def test_a_reply_with_no_spoken_words_still_sends_the_filler_out():
    async def go():
        async def synth(text):
            yield f"PCM:{text}"
        sp = SpeechPipeline(synth)
        sp.start_filler_timer(lambda: ("Mm.", ["PCMS:3:mm"]), 0.02)
        await asyncio.sleep(0.06)
        return [m async for m in sp.finish()]
    assert asyncio.run(go()) == ["PCMS:3:mm"]


# --------------------------------------------------------------------------------------------- wiring
def test_the_chat_uses_the_cache_for_short_pieces_in_browser_playback():
    src = (ROOT / "src/lucy/server/chat_engine.py").read_text(encoding="utf-8")
    body = src[src.index("async def _speak_media("):src.index("_speech = _SpeechPipeline(")]
    assert "voice_browser and _api._phrase_cache.cacheable(clean)" in body
    assert "_api._PHRASES.get(clean, sig)" in body
    assert body.index('yield f"PCMS:{len(clean)}:{cached[0]}"') < body.index("_api._stream_tts_to_sse(")
    keep = body[body.index("if got and"):]
    assert '_api._TTS_HUSH["seq"] == _hush0' in keep and "_api._PHRASES.put(clean, sig, got)" in keep
    after = src[src.index("_speech = _SpeechPipeline("):src.index("_speech_announced = False")]
    assert "voice_browser and _api._phrase_cache.fillers_enabled()" in after
    assert "_speech.start_filler_timer(_filler, _api._phrase_cache.FILLER_AFTER_S)" in after


def test_the_warm_up_makes_the_fillers():
    src = (ROOT / "src/lucy/server/voice_control.py").read_text(encoding="utf-8")
    warm = src[src.index("def _warm_up("):src.index("def _make_fillers(")]
    assert '_warm["fillers"] = _make_fillers(body)' in warm
    mk = src[src.index("def _make_fillers("):src.index("def _start_warm_up(")]
    assert "P.warm_fillers(_api._PHRASES, _api._voice_signature(), synth)" in mk
    assert '"options": opts' in mk                             # the same stream options as real replies


def test_the_real_warm_up_fills_the_cache(tmp_path, monkeypatch):
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    import http.server
    import threading
    from lucy.server import api, voice_control as V

    class Speech(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            req = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
            n = 0.2 + 0.06 * len(req.get("input", ""))
            raw = base64.b64encode(b"\x01\x00" * int(24000 * n)).decode()
            body = (f'data: {json.dumps({"type": "speech.audio.delta", "audio": raw})}\n\n'
                    'data: {"type": "speech.audio.done"}\n\n').encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Speech)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        monkeypatch.setattr(V, "LUCY_AUDIO_PORT", srv.server_address[1])
        monkeypatch.setattr(api, "_PHRASES", P.PhraseCache(tmp_path))
        V._warm_up()
        assert V._warm["state"] == "ready" and V._warm["fillers"] == len(P.FILLERS)
        assert P.pick_filler(api._PHRASES, api._voice_signature())
    finally:
        srv.shutdown()
