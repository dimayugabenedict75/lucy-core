"""Search every chat message by exact words (plan V3 C3): db migration 3 (FTS5 index), sessions_db._search_messages,
/api/search/chats, and the index rebuild after VACUUM (dbcare)."""
import sqlite3
import threading

import pytest

from lucy import dbcare
from lucy.server import db_migrate as M


def _db(path):
    c = sqlite3.connect(str(path), check_same_thread=False)
    c.row_factory = sqlite3.Row
    c.execute("CREATE TABLE sessions (session_id TEXT PRIMARY KEY, title TEXT, updated_at TEXT)")
    c.execute("CREATE TABLE messages (session_id TEXT, role TEXT, content TEXT, created_at TEXT, attachments TEXT)")
    c.execute("INSERT INTO sessions VALUES ('s1', 'GPU talk', '')")
    c.execute("INSERT INTO messages VALUES ('s1', 'user', 'my old message about drivers', '2026-01-01', NULL)")
    c.commit()
    return c


def _hits(c, q):
    return [r[0] for r in c.execute("SELECT rowid FROM messages_fts WHERE messages_fts MATCH ?", (q,))]


def test_migration_indexes_old_and_new_messages_and_follows_edits(tmp_path):
    c = _db(tmp_path / "s.sqlite")
    r = M.run(c, threading.RLock(), tmp_path / "s.sqlite", dest_dir=tmp_path / "b")
    assert r["error"] is None and r["to"] >= 3
    assert _hits(c, "drivers") == [1]                                    # rows from before the migration
    c.execute("INSERT INTO messages VALUES ('s1', 'assistant', 'NVIDIA crashed again', '2026-01-02', NULL)")
    assert _hits(c, "nvidia") == [2]
    c.execute("UPDATE messages SET content = 'all fine now' WHERE rowid = 2")
    assert _hits(c, "nvidia") == [] and _hits(c, "fine") == [2]
    c.execute("DELETE FROM messages WHERE rowid = 1")
    assert _hits(c, "drivers") == []


def test_query_building():
    pytest.importorskip("fastapi")
    from lucy.server import sessions_db as S
    assert S._fts_query("nvidia driver") == '"nvidia"* AND "driver"*'
    assert S._fts_query('"drivers crashed" again') == '"drivers crashed" AND "again"*'
    assert S._fts_query("a ; DROP") == '"DROP"*'                       # punctuation never reaches FTS syntax


def test_search_through_the_api(monkeypatch):
    pytest.importorskip("fastapi")
    from lucy.server import api
    sid = "chat-search-test"
    try:
        api._append_message(sid, "user", "where did I put the zebra-striped mug?")
        api._append_message(sid, "assistant", "You said the zebra mug is on the top shelf.")
        r = api._search_messages("zebra mug")
        mine = [x for x in r["results"] if x["session_id"] == sid]
        assert r["mode"] in ("fts", "like") and len(mine) == 2
        assert mine[0]["role"] == "assistant" and "[[" in mine[0]["snippet"]          # newest first, hits marked
        assert all(isinstance(x["mid"], int) for x in mine)
        assert api._search_messages("x")["results"] == []                              # too short
        assert not [x for x in api._search_messages("zebra%")["results"] if x["session_id"] != sid]
    finally:
        api._delete_session_db(sid)
    assert not [x for x in api._search_messages("zebra mug")["results"] if x["session_id"] == sid]


def test_route_needs_sign_in_and_answers():
    pytest.importorskip("fastapi")
    from lucy.server import api
    from _net_helpers import local_client, remote_client
    assert remote_client(api.app).get("/api/search/chats", params={"q": "hello"}).status_code in (401, 403)
    r = local_client(api.app).get("/api/search/chats", params={"q": "hello"},
                                  headers={"X-API-Key": api.DEV_API_KEY})
    assert r.status_code == 200 and "results" in r.json()


def test_vacuum_rebuilds_the_index(tmp_path, monkeypatch):
    p = tmp_path / "s.sqlite"
    c = _db(p)
    M.run(c, threading.RLock(), p, dest_dir=tmp_path / "b")
    c.close()
    monkeypatch.setattr(dbcare, "MIN_VACUUM_BYTES", 0)
    done = dbcare.maintain(p, vacuum_ratio=0.0)
    assert done["vacuumed"], done
    c = sqlite3.connect(str(p))
    assert _hits(c, "drivers") == [1]
    assert c.execute("INSERT INTO messages_fts(messages_fts, rank) VALUES ('integrity-check', 1)") is not None
