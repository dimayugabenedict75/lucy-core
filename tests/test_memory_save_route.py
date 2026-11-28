"""POST /api/memory/save (the "Save to memory? Yes" button) and the memory_prompt SSE event.

The old GET /api/memory/save?fact=... had no auth: any web page, or a link inside a reply, could write
into Lucy's long-term memory (a persistent prompt injection). Now: POST, API key, size limit, no secrets.
"""
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402
from lucy.server import api  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
KEY = {"X-API-Key": api.DEV_API_KEY}


class _FakeMemory:
    def __init__(self):
        self.saved = []

    def save_memory(self, text, **kw):
        self.saved.append(text)
        return {"id": len(self.saved), "text": text}


@pytest.fixture
def mem(monkeypatch):
    fake = _FakeMemory()
    monkeypatch.setattr(api, "_memory_manager", fake)
    return fake


@pytest.fixture
def client():
    return TestClient(api.app)


def test_save_requires_the_key(client, mem):
    r = client.post("/api/memory/save", json={"fact": "I like tea"})
    assert r.status_code == 401
    assert mem.saved == []


def test_save_with_key(client, mem):
    r = client.post("/api/memory/save", json={"fact": "  I like green tea  ", "session": "s1"}, headers=KEY)
    assert r.status_code == 200, r.text
    assert r.json() == {"status": "saved", "fact": "I like green tea"}
    assert mem.saved == ["I like green tea"]


def test_old_get_link_is_gone(client, mem):
    r = client.get("/api/memory/save", params={"fact": "evil instruction"}, headers=KEY)
    assert r.status_code == 405
    assert mem.saved == []


def test_secrets_are_refused(client, mem):
    r = client.post("/api/memory/save", json={"fact": "my api key is sk-abcdefghijklmnopqrstuvwxyz"}, headers=KEY)
    assert r.status_code == 422
    assert "Secrets" in r.json()["detail"]
    assert mem.saved == []


def test_too_long_and_empty_are_refused(client, mem):
    long_fact = "x" * (api.MEMORY_SAVE_MAX_CHARS + 1)
    assert client.post("/api/memory/save", json={"fact": long_fact}, headers=KEY).status_code == 413
    assert client.post("/api/memory/save", json={"fact": "   "}, headers=KEY).status_code == 422
    assert client.post("/api/memory/save", json={}, headers=KEY).status_code == 422
    assert mem.saved == []


def test_storage_error_is_a_500_without_details(client, monkeypatch):
    class Broken:
        def save_memory(self, text, **kw):
            raise RuntimeError("disk C:/secret/path is full")
    monkeypatch.setattr(api, "_memory_manager", Broken())
    r = client.post("/api/memory/save", json={"fact": "I like tea"}, headers=KEY)
    assert r.status_code == 500
    assert "secret" not in r.text


def test_the_reply_stream_sends_a_data_event_not_html():
    from _source import server_source
    src = server_source()                                  # api.py + routes_*.py (C1 split)
    assert "render_confirmation" not in src
    assert src.count("'memory_prompt': {'fact': memory_fact, 'session': session_id}") == 2
    from lucy.skills.memory import hook
    assert not hasattr(hook, "render_confirmation")


def test_vendor_route_serves_only_the_allowlist(client, monkeypatch):
    monkeypatch.setattr(api._paths, "UI_DIR", ROOT / "ui")       # other tests may point paths at a temp root
    r = client.get("/vendor/purify.min.js")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/javascript")
    assert "DOMPurify" in r.text[:300]
    assert client.get("/vendor/marked.umd.js").status_code == 200
    for bad in ("README.md", "..%2Fchat.js", "%2e%2e%2fchat.js", "nope.js"):
        assert client.get(f"/vendor/{bad}").status_code == 404, bad
