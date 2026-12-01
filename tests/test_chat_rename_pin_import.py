"""Rename, pin and import chats (plan V3 D1): db migration 4 (sessions.pinned), sessions_db._update_session /
_import_session, PATCH /api/sessions/{id} and POST /api/sessions/import."""
import json
import sqlite3
import threading

import pytest

from lucy.server import db_migrate as M


def test_migration_adds_pinned_and_skips_a_db_without_sessions(tmp_path):
    c = sqlite3.connect(str(tmp_path / "a.sqlite"))
    c.execute("CREATE TABLE sessions (session_id TEXT PRIMARY KEY, title TEXT, updated_at TEXT)")
    c.execute("CREATE TABLE messages (session_id TEXT, role TEXT, content TEXT, created_at TEXT)")
    c.execute("INSERT INTO sessions VALUES ('s', 't', '')")
    c.commit()
    assert M.run(c, threading.RLock(), tmp_path / "a.sqlite", dest_dir=tmp_path / "b")["error"] is None
    assert c.execute("SELECT pinned FROM sessions").fetchone()[0] == 0
    bare = sqlite3.connect(str(tmp_path / "b.sqlite"))
    bare.execute("CREATE TABLE messages (a, created_at)")
    assert M.run(bare, threading.RLock(), tmp_path / "b.sqlite", dest_dir=tmp_path / "b")["error"] is None


def _api():
    pytest.importorskip("fastapi")
    from lucy.server import api
    from _net_helpers import local_client
    return api, local_client(api.app, headers={"X-API-Key": api.DEV_API_KEY})


def test_rename_and_pin():
    api, c = _api()
    sid = "rename-pin-test"
    api._append_message(sid, "user", "hello")
    try:
        assert c.patch(f"/api/sessions/{sid}", json={"title": "  My   chat "}).status_code == 200
        assert c.patch(f"/api/sessions/{sid}", json={"pinned": True}).status_code == 200
        entry = api._list_sessions_db()[sid]
        assert entry["title"] == "My chat" and entry["pinned"] is True
        assert c.patch(f"/api/sessions/{sid}", json={"title": "   "}).status_code == 422
        assert c.patch(f"/api/sessions/{sid}", json={"pinned": "yes"}).status_code == 422
        assert c.patch("/api/sessions/does-not-exist", json={"title": "x"}).status_code == 404
    finally:
        api._delete_session_db(sid)


def test_a_renamed_chat_is_not_retitled_automatically():
    api, _ = _api()
    import asyncio
    sid = "rename-keep-test"
    api._append_message(sid, "user", "tell me about volcanoes")
    try:
        api._update_session(sid, title="Mine")
        asyncio.run(api._generate_session_title(sid))
        assert api._list_sessions_db()[sid]["title"] == "Mine"
    finally:
        api._delete_session_db(sid)


def test_import_an_export():
    api, c = _api()
    export = {"session_id": "old", "title": "Trip ideas", "messages": [
        {"role": "user", "content": "Where should I go?", "timestamp": "2026-10-01 09:00:00", "attachments": []},
        {"role": "assistant", "content": "Try Kyoto.", "timestamp": "2026-10-01 09:00:05"},
        {"role": "tool", "content": "ignored"}, {"role": "user", "content": "   "}]}
    r = c.post("/api/sessions/import", content=json.dumps(export).encode())
    assert r.status_code == 200, r.text
    d = r.json()
    try:
        assert d["count"] == 2 and d["title"] == "Trip ideas (imported)" and d["session_id"] != "old"
        msgs = api._get_messages(d["session_id"])
        assert [m["content"] for m in msgs] == ["Where should I go?", "Try Kyoto."]
    finally:
        api._delete_session_db(d["session_id"])
    assert c.post("/api/sessions/import", content=b"not json").status_code == 422
    assert c.post("/api/sessions/import", content=b'{"messages": []}').status_code == 422
