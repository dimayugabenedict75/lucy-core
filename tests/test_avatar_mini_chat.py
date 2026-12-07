"""The Avatar window's mini chat is temporary (V4): its "avatar-tmp-..." session is never listed in the sidebar,
never gets a generated title (no extra model call), and is removed at Lucy's start if a browser left it behind."""
import asyncio

import pytest


@pytest.fixture
def api():
    pytest.importorskip("fastapi")
    from lucy.server import api as _api
    return _api


def test_temp_sessions_are_hidden_and_purged(api):
    sid = api.TEMP_PREFIX + "testhidden"
    api._append_message(sid, "user", "hi Lucy")
    api._append_message("normal-session-mini", "user", "hello")
    try:
        listed = api._list_sessions_db()
        assert sid not in listed and "normal-session-mini" in listed
        assert api._is_temp_session(sid) and not api._is_temp_session("normal-session-mini")
        assert api._purge_temp_sessions() >= 1
        assert not api._session_exists(sid) and api._session_exists("normal-session-mini")
    finally:
        api._delete_session_db(sid)
        api._delete_session_db("normal-session-mini")


def test_no_title_is_generated_for_the_mini_chat(api, monkeypatch):
    from fastapi.testclient import TestClient
    from _loop_helpers import ANS, Brain, start_server
    srv = start_server()
    monkeypatch.setattr(api, "_BRAIN", Brain(srv.server_address[1]))
    called = []

    async def fake_title(session_id):
        called.append(session_id)
    monkeypatch.setattr(api, "_generate_session_title", fake_title)
    sid = api.TEMP_PREFIX + "notitle"
    try:
        srv.script = [ANS("Hi!"), ANS("spare")]
        with TestClient(api.app).stream("POST", "/api/chat", headers={"X-API-Key": api.DEV_API_KEY},
                                        json={"message": "hello", "session_id": sid, "stream": True}) as r:
            for _ in r.iter_lines():
                pass
        assert sid not in called
        srv.script = [ANS("Hi again!"), ANS("spare")]
        with TestClient(api.app).stream("POST", "/api/chat", headers={"X-API-Key": api.DEV_API_KEY},
                                        json={"message": "hello", "session_id": "titled-session", "stream": True}) as r:
            for _ in r.iter_lines():
                pass
        import time as _t
        for _ in range(40):                                                # V5 B8: the title comes AFTER the reply
            if "titled-session" in called:
                break
            _t.sleep(0.05)
        assert "titled-session" in called                                  # normal chats still get a title
    finally:
        srv.shutdown()
        api._delete_session_db(sid)
        api._delete_session_db("titled-session")


# -- V5 B3: temporary means temporary ----------------------------------------------------------------------------
def test_reflection_never_reads_the_mini_chat(api):
    sid = api.TEMP_PREFIX + "b3reflect"
    api._append_message(sid, "user", "a secret line typed in the avatar window")
    api._append_message("b3-normal", "user", "a normal chat line")
    try:
        rows = api._reflect_fetch(0, 10_000)
        assert not any(r["session_id"] == sid for r in rows)
        assert any(r["session_id"] == "b3-normal" for r in rows)
    finally:
        api._delete_session_db(sid)
        api._delete_session_db("b3-normal")


def test_proactive_messages_never_go_to_the_mini_chat(api):
    normal = "b3-proactive-normal"
    api._append_message(normal, "user", "hello")
    sid = api.TEMP_PREFIX + "b3pick"
    api._append_message(sid, "user", "newest, but temporary")        # updated last
    try:
        assert api._proactive_pick_session() != sid
    finally:
        api._delete_session_db(sid)
        api._delete_session_db(normal)


def test_the_mini_chat_leaves_no_agent_trace(api, monkeypatch, tmp_path):
    trace = tmp_path / "agent_trace.jsonl"
    monkeypatch.setattr(api, "_AGENT_TRACE_PATH", trace)
    api._agent_trace({"session": api.TEMP_PREFIX + "x", "event": "tool_call"})
    assert not trace.exists()
    api._agent_trace({"session": "normal", "event": "tool_call"})
    assert trace.read_text(encoding="utf-8").count("tool_call") == 1
