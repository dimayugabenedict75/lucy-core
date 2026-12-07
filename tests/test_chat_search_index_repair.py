"""When the chat-search index (chat_fts) gets out of step with the messages table, deleting a chat used to fail
with "SQL logic error" / "database disk image is malformed", and the startup clean-up of temporary avatar chats then
stopped Lucy from starting at all (2026-12-05). Now the delete repairs the index and tries again, and the clean-up
never blocks the start."""
import pytest


@pytest.fixture
def api():
    pytest.importorskip("fastapi")
    from lucy.server import api as _api
    return _api


def _break_index(api):
    c = api._conn
    with api._db_lock:
        c.execute("DROP TRIGGER IF EXISTS chat_fts_au")
        c.execute("UPDATE messages SET content = content || ' (changed behind the index)' "
                  "WHERE session_id LIKE 'fts-repair-%' OR session_id LIKE ?", (api.TEMP_PREFIX + "fts%",))
        c.execute("CREATE TRIGGER chat_fts_au AFTER UPDATE OF content ON messages BEGIN "
                  "INSERT INTO chat_fts(chat_fts, rowid, content) VALUES ('delete', old.rowid, old.content); "
                  "INSERT INTO chat_fts(rowid, content) VALUES (new.rowid, new.content); END")
        c.commit()


def test_deleting_a_chat_repairs_a_broken_search_index(api):
    for i in range(3):
        api._append_message(f"fts-repair-{i}", "user", f"purple giraffe number {i}")
    _break_index(api)
    for i in range(3):
        assert api._delete_session_db(f"fts-repair-{i}") is True
        assert not api._session_exists(f"fts-repair-{i}")
    api._append_message("fts-repair-after", "user", "a brand new zebra message")
    try:
        hits = [r for r in api._search_messages("zebra")["results"] if r["session_id"] == "fts-repair-after"]
        assert hits                                               # search still works afterwards
    finally:
        api._delete_session_db("fts-repair-after")


def test_startup_clean_up_never_blocks_the_start(api, monkeypatch):
    sid = api.TEMP_PREFIX + "fts-left"
    api._append_message(sid, "user", "left behind by a closed browser")
    _break_index(api)
    assert api._purge_temp_sessions() >= 1 and not api._session_exists(sid)

    def boom(*a, **k):
        raise RuntimeError("disk on fire")
    monkeypatch.setattr(api._sessions_db, "_delete_session_db", boom)
    api._append_message(sid, "user", "again")
    try:
        assert api._purge_temp_sessions() == 0                    # logged, not raised
    finally:
        monkeypatch.undo()
        api._delete_session_db(sid)
