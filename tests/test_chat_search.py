"""Search every chat message by exact words (plan V3 C3): db migration 5 (FTS5 index chat_fts), sessions_db._search_messages,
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
    return [r[0] for r in c.execute("SELECT rowid FROM chat_fts WHERE chat_fts MATCH ?", (q,))]


def test_migration_indexes_old_and_new_messages_and_follows_edits(tmp_path):
    c = _db(tmp_path / "s.sqlite")
    r = M.run(c, threading.RLock(), tmp_path / "s.sqlite", dest_dir=tmp_path / "b")
    assert r["error"] is None and r["to"] >= 5
    assert _hits(c, "drivers") == [1]                                    # rows from before the migration
    c.execute("INSERT INTO messages (session_id, role, content, created_at, attachments) "     # named: migration 6
              "VALUES ('s1', 'assistant', 'NVIDIA crashed again', '2026-01-02', NULL)")             # added an id column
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
    assert c.execute("INSERT INTO chat_fts(chat_fts, rank) VALUES ('integrity-check', 1)") is not None


# ---------------------------------------------------------------------------------------------- the name clash
_OLD_M3_TRIGGERS = (
    "CREATE TRIGGER messages_fts_ai AFTER INSERT ON messages BEGIN "
    "INSERT INTO messages_fts(rowid, content) VALUES (new.rowid, new.content); END",
    "CREATE TRIGGER messages_fts_ad AFTER DELETE ON messages BEGIN "
    "INSERT INTO messages_fts(messages_fts, rowid, content) VALUES ('delete', old.rowid, old.content); END",
)


def test_migration_5_untangles_history_search_and_chat_search(tmp_path):
    """The user's database (2026-12-05): memory/history.py had created its own `messages_fts` first, then the old
    migration 3 hung triggers on messages that wrote into it as if it were the chat index: every delete failed with
    "SQL logic error" (and Lucy would not start once a temporary avatar chat had to be removed)."""
    from lucy.memory import history
    p = tmp_path / "s.sqlite"
    c = _db(p)
    assert history._ensure_index(c)                                  # history.py's table, made first
    for sql in _OLD_M3_TRIGGERS:
        c.execute(sql)
    c.execute("INSERT INTO sessions VALUES ('s2', 'x', '')")
    c.execute("INSERT INTO messages VALUES ('s2', 'user', 'zebra crossing', '2026-01-03', NULL)")
    c.commit()
    with pytest.raises(sqlite3.OperationalError):
        c.execute("DELETE FROM messages WHERE session_id = 's2'")      # the bug, as the user saw it
    c.rollback()
    c.execute("PRAGMA user_version = 4")                             # migrations 1-4 had run
    c.commit()
    r = M.run(c, threading.RLock(), p, dest_dir=tmp_path / "b")
    assert r["error"] is None and r["to"] >= 5
    names = {row[0] for row in c.execute("SELECT name FROM sqlite_master")}
    assert "messages_fts_ad" not in names and "chat_fts" in names and "messages_fts" in names   # history's table kept
    c.execute("DELETE FROM messages WHERE session_id = 's2'")          # works again
    c.commit()
    assert _hits_chat(c, "drivers") == [1]
    assert history.search_history(c, threading.RLock(), "drivers")    # history search still works


def test_a_fresh_database_gets_chat_fts_and_history_keeps_its_own(tmp_path):
    from lucy.memory import history
    p = tmp_path / "s.sqlite"
    c = _db(p)
    assert M.run(c, threading.RLock(), p, dest_dir=tmp_path / "b")["error"] is None
    assert _hits_chat(c, "drivers") == [1]
    assert history._ensure_index(c)                                  # creates ITS messages_fts, no clash
    c.execute("DELETE FROM messages WHERE rowid = 1")
    c.commit()
    assert _hits_chat(c, "drivers") == []


def _hits_chat(c, q):
    return [r[0] for r in c.execute("SELECT rowid FROM chat_fts WHERE chat_fts MATCH ?", (q,))]
