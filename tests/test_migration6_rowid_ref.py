"""D2: the user's real messages table already had a permanent id, named rowid_ref, so migration 6 failed with
"table has more than one primary key". The statement below is copied from his database."""
import sqlite3
import threading

from lucy.server import db_migrate as m

REAL = """CREATE TABLE "messages" (
    session_id  TEXT NOT NULL,
    role        TEXT NOT NULL,
    content     TEXT NOT NULL,
    created_at  TEXT DEFAULT (strftime('%Y-%m-%d %H:%M:%S', 'now', 'localtime')),
    rowid_ref   INTEGER PRIMARY KEY AUTOINCREMENT
, attachments TEXT)"""


def test_the_old_id_column_is_renamed_and_every_number_stays(tmp_path):
    conn = sqlite3.connect(tmp_path / "s.sqlite", isolation_level=None)
    conn.execute(REAL)
    for text in ("apple", "banana", "cherry"):
        conn.execute("INSERT INTO messages (session_id, role, content) VALUES ('a', 'user', ?)", (text,))
    conn.execute("DELETE FROM messages WHERE rowid = 2")
    m.create_chat_fts(conn)
    conn.execute("PRAGMA user_version = 5")

    report = m.run(conn, threading.Lock(), dest_dir=tmp_path / "backups")

    assert report["error"] is None and report["to"] == 6 and report["backup"]
    assert m.messages_have_ids(conn)
    conn.execute("VACUUM")
    assert conn.execute("SELECT id, content FROM messages ORDER BY id").fetchall() == [(1, "apple"), (3, "cherry")]
    conn.execute("INSERT INTO messages (session_id, role, content) VALUES ('a', 'user', 'durian')")
    assert conn.execute("SELECT rowid FROM chat_fts WHERE chat_fts MATCH 'durian'").fetchall() == [(4,)]
