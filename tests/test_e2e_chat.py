"""X1: a whole chat turn through POST /api/chat with a fake model server (no GPU, no llama.cpp): streaming, saving
to the chat database, a tool call whose result goes back to the model, and the "Save to memory?" prompt.
The fake OpenAI-style server and Brain adapter are the ones the agent-loop tests use (tests/_loop_helpers.py)."""
import json

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402
from lucy.server import api  # noqa: E402
from _loop_helpers import ANS, CALL, Brain, start_server  # noqa: E402

KEY = {"X-API-Key": api.DEV_API_KEY}


@pytest.fixture
def fake_model(monkeypatch):
    srv = start_server()
    monkeypatch.setattr(api, "_BRAIN", Brain(srv.server_address[1]))
    yield srv
    srv.shutdown()


def _chat(message, session):
    events = []
    with TestClient(api.app).stream("POST", "/api/chat", json={"message": message, "session_id": session,
                                                               "stream": True}, headers=KEY) as r:
        assert r.status_code == 200, r.read()
        for line in r.iter_lines():
            if line.startswith("data: ") and line[6:] != "[DONE]":
                try:
                    events.append(json.loads(line[6:]))
                except ValueError:
                    pass
    return events


def _text(events):
    return "".join(e["content"] for e in events if isinstance(e, dict) and isinstance(e.get("content"), str))


def _rows(session):
    return api._conn.execute("SELECT role, content FROM messages WHERE session_id = ? ORDER BY rowid",
                             (session,)).fetchall()


def test_plain_turn_streams_finishes_and_is_saved(fake_model):
    fake_model.script = [ANS("Hello from the fake model."), ANS("spare"), ANS("spare")]
    ev = _chat("hello there", "e2e-plain")
    assert "Hello from the fake model." in _text(ev)
    assert any(isinstance(e, dict) and "turn_done" in e for e in ev)
    first = fake_model.requests[0]["messages"]
    assert first[0]["role"] == "system" and any("hello there" in str(m.get("content")) for m in first)
    rows = _rows("e2e-plain")
    assert [r[0] for r in rows][:2] == ["user", "assistant"] and "Hello from the fake model." in rows[1][1]


def test_tool_call_result_goes_back_to_the_model(fake_model):
    target = api._paths.ROOT / "config.yaml"                            # inside the test mirror
    fake_model.script = [CALL("read_local_file", {"file_path": str(target)}), ANS("I read it."), ANS("spare")]
    ev = _chat("read config.yaml please", "e2e-tool")
    assert "I read it." in _text(ev)
    assert len(fake_model.requests) >= 2
    later = fake_model.requests[1]["messages"]
    assert any(m["role"] == "tool" for m in later), "the tool result never reached the model"


def test_memory_prompt_is_offered_as_an_event(fake_model):
    fake_model.script = [ANS("Noted."), ANS("spare")]
    ev = _chat("I prefer tea over coffee", "e2e-memory")
    prompts = [e["memory_prompt"] for e in ev if isinstance(e, dict) and "memory_prompt" in e]
    assert prompts and "tea" in prompts[0]["fact"] and prompts[0]["session"] == "e2e-memory"
    assert "<button" not in _text(ev)                                  # no HTML in the reply text (slice A)


def test_a_fact_kept_by_rule_is_not_asked_about(fake_model):
    fake_model.script = [ANS("Nice to meet you, Alice!"), ANS("spare")]
    ev = _chat("my name is Alice", "e2e-memory-fact")                   # V9 J: already saved
    assert not any(isinstance(e, dict) and "memory_prompt" in e for e in ev)
    kept = [d for d in api._memory_manager.list_all() if d.get("slot") == "name"]
    assert [d["text"] for d in kept] == ["The user's name is Alice."]
    api._memory_manager.forget(kept[0]["id"])


def test_chat_needs_the_key(fake_model):
    r = TestClient(api.app).post("/api/chat", json={"message": "hi", "session_id": "e2e-nokey"})
    assert r.status_code == 401 and fake_model.requests == []
