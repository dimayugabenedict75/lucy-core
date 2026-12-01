"""Barge-in (plan V3 E1): pressing the mic while Lucy talks stops her voice. POST /api/tts/hush bumps a counter;
speech already streaming stops feeding the player and drops its queue, and the rest of that reply is not spoken.
The browser side (hushSpeech in chat.js) is checked in tests/js/ui_browser.test.js."""
import asyncio
import base64
import json

import pytest


def _api():
    pytest.importorskip("fastapi")
    from lucy.server import api
    return api


class _ChunkLog:                                  # stand-in for lucy_audio/lucy_player.ChunkLog (not in the test copy)
    def __init__(self, *a, **k):
        pass

    def __getattr__(self, name):
        return lambda *a, **k: None


@pytest.fixture(autouse=True)
def _fake_lucy_player(monkeypatch):
    import sys
    import types
    monkeypatch.setitem(sys.modules, "lucy_player", types.SimpleNamespace(ChunkLog=_ChunkLog))


class _Player:
    def __init__(self):
        self.fed, self.stopped, self.ended = [], False, False

    def open(self):
        pass

    def feed(self, b):
        self.fed.append(b)

    def stop(self):
        self.stopped = True

    def end_of_stream(self):
        self.ended = True


def _fake_stream(api, n_chunks, hush_after):
    class Resp:
        status_code = 200

        async def aiter_text(self):
            for i in range(n_chunks):
                if i == hush_after:
                    api._TTS_HUSH["seq"] += 1                         # the user pressed the mic here
                ev = {"type": "speech.audio.delta", "audio": base64.b64encode(b"\x00\x01" * 10).decode()}
                yield f"data: {json.dumps(ev)}\n\n"
            yield "data: [DONE]\n\n"

    class Stream:
        async def __aenter__(self):
            return Resp()

        async def __aexit__(self, *a):
            return False

    class Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        def stream(self, *a, **k):
            return Stream()
    return Client


def test_hush_route_bumps_the_counter():
    api = _api()
    from _net_helpers import local_client
    c = local_client(api.app, headers={"X-API-Key": api.DEV_API_KEY})
    before = api._TTS_HUSH["seq"]
    r = c.post("/api/tts/hush")
    assert r.status_code == 200 and api._TTS_HUSH["seq"] == before + 1


def test_streaming_speech_stops_and_the_queue_is_dropped(monkeypatch):
    api = _api()
    import httpx
    player = _Player()
    monkeypatch.setattr(api, "_get_native_player", lambda: player)
    monkeypatch.setattr(httpx, "AsyncClient", _fake_stream(api, n_chunks=10, hush_after=3))

    async def go():
        return [x async for x in api._stream_tts_to_sse("Hello there, this is a long sentence.")]
    asyncio.run(go())
    assert len(player.fed) == 3 and player.stopped and player.ended


def test_without_a_hush_everything_plays(monkeypatch):
    api = _api()
    import httpx
    player = _Player()
    monkeypatch.setattr(api, "_get_native_player", lambda: player)
    monkeypatch.setattr(httpx, "AsyncClient", _fake_stream(api, n_chunks=5, hush_after=-1))

    async def go():
        return [x async for x in api._stream_tts_to_sse("Hi.")]
    asyncio.run(go())
    assert len(player.fed) == 5 and not player.stopped and player.ended
