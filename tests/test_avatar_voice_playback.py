"""While Lucy Avatar is open her voice plays in the page (V4 phase 1): chat sends voice_playback=browser, the TTS
stream then yields MEDIA chunks for the page instead of feeding the PC-speaker player, so the avatar's mouth follows
exactly the audio the user hears."""
import asyncio
import base64
import json
import sys
import types

import pytest


class _Player:
    def __init__(self):
        self.fed = []

    def open(self):
        pass

    def feed(self, b):
        self.fed.append(b)

    def end_of_stream(self):
        pass


def _fake_client(n):
    class Resp:
        status_code = 200

        async def aiter_text(self):
            for _ in range(n):
                ev = {"type": "speech.audio.delta", "audio": base64.b64encode(b"\x00\x01" * 8).decode()}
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


@pytest.fixture
def api(monkeypatch):
    pytest.importorskip("fastapi")
    from lucy.server import api as _api

    class _Log:
        def __init__(self, *a, **k):
            pass

        def __getattr__(self, name):
            return lambda *a, **k: None
    monkeypatch.setitem(sys.modules, "lucy_player", types.SimpleNamespace(ChunkLog=_Log))
    return _api


def test_browser_playback_skips_the_pc_speaker_player(api, monkeypatch, tmp_path):
    import httpx
    player = _Player()
    monkeypatch.setattr(api, "_get_native_player", lambda: player)
    monkeypatch.setattr(httpx, "AsyncClient", _fake_client(3))
    monkeypatch.setattr(api._paths, "HERMES_HOME", tmp_path)

    async def go(browser):
        return [x async for x in api._stream_tts_to_sse("Hello there.", browser=browser)]
    media = asyncio.run(go(True))
    assert len(media) == 3 and all(m.startswith("PCM:") for m in media) and player.fed == []   # V5 A2: inline
    assert asyncio.run(go(False)) == [] and len(player.fed) == 3          # without the avatar: PC speakers


def test_chat_route_takes_voice_playback():
    pytest.importorskip("fastapi")
    from lucy.server import api
    spec = api.app.openapi()
    ref = json.dumps(spec["paths"]["/api/chat"]["post"].get("requestBody", {}))
    name = ref.split("#/components/schemas/")[1].split('"')[0] if "#/components/schemas/" in ref else ""
    fields = spec.get("components", {}).get("schemas", {}).get(name, {}).get("properties", {})
    assert "voice_playback" in fields, list(fields)
