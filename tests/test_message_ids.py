"""V5 B1: permanent message ids. Database migration 6 rebuilds `messages` with `id INTEGER PRIMARY KEY` equal to the
old rowid, so VACUUM (dbcare --fix) can no longer renumber messages and break what points at them (library refs, desk
edits / checkpoints, search links, the chat search index). SQLite only promises stable rowids for tables WITH an
INTEGER PRIMARY KEY (whether a given VACUUM renumbers depends on the version), so the test checks the guarantee."""
import sqlite3
import threading

from lucy.server import db_migrate as M

OLD_SCHEMA = """CREATE TABLE messages (
        session_id  TEXT NOT NULL,
        role        TEXT NOT NULL,
        content     TEXT NOT NULL,
        created_at  TEXT DEFAULT (strftime('%Y-%m-%d %H:%M:%S', 'now', 'localtime'))
    )"""


def _old_db(path):
    c = sqlite3.connect(str(path))
    c.execute(OLD_SCHEMA)
    c.execute("ALTER TABLE messages ADD COLUMN attachments TEXT")
    c.execute("CREATE INDEX idx_messages_session ON messages(session_id)")
    c.execute("CREATE TABLE sessions (session_id TEXT PRIMARY KEY, title TEXT)")
    c.execute("CREATE TABLE notes (n INTEGER)")
    c.execute("CREATE TRIGGER count_msgs AFTER INSERT ON messages BEGIN INSERT INTO notes VALUES (new.rowid); END")
    for i in range(1, 41):
        c.execute("INSERT INTO messages (session_id, role, content, attachments) VALUES (?, 'user', ?, ?)",
                  (f"s{i % 3}", f"message number {i} about graphics drivers" if i % 5 == 0 else f"message number {i}",
                   '[{"sha": "abc"}]' if i == 33 else None))
    c.execute("DELETE FROM messages WHERE rowid BETWEEN 5 AND 25")      # gaps: what VACUUM would close up
    M.create_chat_fts(c)
    c.execute("PRAGMA user_version = 5")
    c.commit()
    return c


def _by_content(c):
    return {r[1]: r[0] for r in c.execute("SELECT rowid, content FROM messages")}


def test_migration_keeps_every_number_and_survives_vacuum(tmp_path):
    c = _old_db(tmp_path / "chat.sqlite")
    before = _by_content(c)
    rep = M.run(c, threading.Lock(), migrations=M.MIGRATIONS, dest_dir=tmp_path / "bak")
    assert rep["error"] is None and rep["to"] == 6 and rep["backup"]           # copied first
    assert M.messages_have_ids(c)
    assert _by_content(c) == before                                            # id = the old rowid
    assert c.execute("SELECT attachments FROM messages WHERE id = 33").fetchone()[0] == '[{"sha": "abc"}]'
    names = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE tbl_name = 'messages'")}
    assert {"idx_messages_session", "count_msgs", "chat_fts_ai", "chat_fts_ad", "chat_fts_au"} <= names
    # the default (PC time) and the other trigger still work; a new message gets the next number
    c.execute("INSERT INTO messages (session_id, role, content) VALUES ('s1', 'user', 'brand new graphics drivers')")
    new_id = c.execute("SELECT id, created_at FROM messages WHERE content = 'brand new graphics drivers'").fetchone()
    assert new_id[0] == 41 and new_id[1]
    assert c.execute("SELECT MAX(n) FROM notes").fetchone()[0] == 41
    # chat search finds the right rows, deleting a message keeps the index in step
    hits = {r[0] for r in c.execute("SELECT rowid FROM chat_fts WHERE chat_fts MATCH 'drivers'")}
    assert hits == {30, 35, 40, 41}
    c.execute("DELETE FROM messages WHERE id = 30")
    c.commit()
    c.execute("VACUUM")                                                        # what dbcare --fix may do
    assert {k: v for k, v in _by_content(c).items()} == {**{k: v for k, v in before.items() if v != 30},
                                                         "brand new graphics drivers": 41}
    hits = {r[0] for r in c.execute("SELECT rowid FROM chat_fts WHERE chat_fts MATCH 'drivers'")}
    assert hits == {35, 40, 41}
    assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    c.close()


def test_migration_is_a_no_op_on_a_new_database(tmp_path):
    c = sqlite3.connect(str(tmp_path / "new.sqlite"))
    c.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY, session_id TEXT NOT NULL, role TEXT NOT NULL, "
              "content TEXT NOT NULL, created_at TEXT, attachments TEXT)")
    c.execute("INSERT INTO messages (session_id, role, content) VALUES ('s', 'user', 'hi')")
    sql_before = c.execute("SELECT sql FROM sqlite_master WHERE name = 'messages'").fetchone()[0]
    M._m6_message_ids(c)
    assert c.execute("SELECT sql FROM sqlite_master WHERE name = 'messages'").fetchone()[0] == sql_before
    c.close()


def test_new_databases_get_the_id_column_from_the_start():
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "src/lucy/server/api.py").read_text(encoding="utf-8")
    assert "id          INTEGER PRIMARY KEY," in src
