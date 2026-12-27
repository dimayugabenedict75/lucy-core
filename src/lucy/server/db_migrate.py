"""Versioned SQLite upgrades with an automatic backup first, plus a rolling daily backup.

Why: `CREATE TABLE IF NOT EXISTS` never changes a table that already exists, so old databases silently keep old
column defaults (that is how messages ended up with UTC times). Real schema changes go in MIGRATIONS below instead:
numbered, run once, in order. The number lives in the database itself (PRAGMA user_version).

  run(conn, lock, path)          before applying anything: copy the database to runtime/backups/db/, then apply the
                                 pending migrations one by one (each in its own transaction). A failing migration
                                 is rolled back and logged, and the app keeps running on the old schema.
  daily_backup(path)             one copy per day of a database (keeps the newest `keep`), safe while it is in use.

To add a change: append (next_number, "what it does", function(conn)) to MIGRATIONS. Never edit or reorder old ones.
"""
from __future__ import annotations

import logging
import re
import sqlite3
import time
from pathlib import Path
from typing import Callable

from lucy.clock import now_str
from lucy.paths import RUNTIME

log = logging.getLogger("lucy.core.db")

BACKUP_DIR = RUNTIME / "backups" / "db"


def _m1_baseline(conn: sqlite3.Connection) -> None:
    """Marks the schema as it was before versioning existed. Nothing to change."""


def _m2_messages_created_index(conn: sqlite3.Connection) -> None:
    """History search by date ('last 7 days') used to scan every message."""
    conn.execute("CREATE INDEX IF NOT EXISTS idx_messages_created ON messages(created_at)")


def _m3_messages_fts(conn: sqlite3.Connection) -> None:
    """Superseded by migration 5. (It created the chat-search index as `messages_fts`, a name memory/history.py
    already used for its own search table: on databases that had that table first, the triggers broke every delete of
    a message with "SQL logic error", 2026-12-05.)"""
    return


CHAT_FTS = "chat_fts"                    # the chat-search index (C3); NOT messages_fts, which is memory/history.py's


def create_chat_fts(conn: sqlite3.Connection) -> None:
    """The full-text index over every chat message, kept in step by triggers (external content on messages.rowid)."""
    if "content" not in [r[1] for r in conn.execute("PRAGMA table_info(messages)")]:
        return                                              # not a chat database (tests use a bare table)
    conn.execute(f"CREATE VIRTUAL TABLE IF NOT EXISTS {CHAT_FTS} USING fts5(content, content='messages', "
                 "content_rowid='rowid', tokenize='unicode61 remove_diacritics 2')")
    conn.execute(f"CREATE TRIGGER IF NOT EXISTS {CHAT_FTS}_ai AFTER INSERT ON messages BEGIN "
                 f"INSERT INTO {CHAT_FTS}(rowid, content) VALUES (new.rowid, new.content); END")
    conn.execute(f"CREATE TRIGGER IF NOT EXISTS {CHAT_FTS}_ad AFTER DELETE ON messages BEGIN "
                 f"INSERT INTO {CHAT_FTS}({CHAT_FTS}, rowid, content) VALUES ('delete', old.rowid, old.content); END")
    conn.execute(f"CREATE TRIGGER IF NOT EXISTS {CHAT_FTS}_au AFTER UPDATE OF content ON messages BEGIN "
                 f"INSERT INTO {CHAT_FTS}({CHAT_FTS}, rowid, content) VALUES ('delete', old.rowid, old.content); "
                 f"INSERT INTO {CHAT_FTS}(rowid, content) VALUES (new.rowid, new.content); END")
    conn.execute(f"INSERT INTO {CHAT_FTS}({CHAT_FTS}) VALUES ('rebuild')")


def _m5_chat_fts(conn: sqlite3.Connection) -> None:
    """Move the chat-search index to its own name. Drops migration 3's triggers (they wrote into whichever
    `messages_fts` existed), drops migration 3's `messages_fts` only if it is the external-content one (history.py
    makes its own again when it next searches), keeps history.py's table, then creates chat_fts."""
    for t in ("messages_fts_ai", "messages_fts_ad", "messages_fts_au"):
        conn.execute(f"DROP TRIGGER IF EXISTS {t}")
    row = conn.execute("SELECT sql FROM sqlite_master WHERE name = 'messages_fts'").fetchone()
    if row and row[0] and "content='messages'" in row[0].replace('"', "'"):
        conn.execute("DROP TABLE messages_fts")
    create_chat_fts(conn)


def _m4_sessions_pinned(conn: sqlite3.Connection) -> None:
    """D1: pinned chats stay at the top of the sidebar."""
    cols = [r[1] for r in conn.execute("PRAGMA table_info(sessions)")]
    if cols and "pinned" not in cols:
        conn.execute("ALTER TABLE sessions ADD COLUMN pinned INTEGER NOT NULL DEFAULT 0")


def messages_have_ids(conn: sqlite3.Connection) -> bool:
    """True when messages has its own `id INTEGER PRIMARY KEY` (an alias of rowid that VACUUM never renumbers)."""
    return any(r[1] == "id" and r[5] == 1 and str(r[2]).upper() == "INTEGER"
               for r in conn.execute("PRAGMA table_info(messages)"))


def _m6_message_ids(conn: sqlite3.Connection) -> None:
    """V5 B1: permanent message ids. messages had no INTEGER PRIMARY KEY, so VACUUM (dbcare --fix) could renumber its
    rowids, and everything that points at a message by number (library refs, desk edits / checkpoints, search links,
    the chat search index) would then point at the wrong one. Rebuild the table with `id INTEGER PRIMARY KEY` = the old
    rowid (so every existing number stays valid), keep every column, default, index and trigger, and rebuild the chat
    search index. The database was copied to runtime/backups/db/ before this runs (run())."""
    row = conn.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'messages'").fetchone()
    if not row or messages_have_ids(conn):
        return
    # an old table may already have a permanent id under another name (rowid_ref): rename it, nothing to rebuild
    old = [r[1] for r in conn.execute("PRAGMA table_info(messages)") if r[5] == 1 and str(r[2]).upper() == "INTEGER"]
    if old:
        conn.execute(f'ALTER TABLE messages RENAME COLUMN "{old[0]}" TO id')
        return
    sql = row[0]
    m = re.match(r"\s*CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?[\"'`\[]?messages[\"'`\]]?\s*\(", sql, re.I)
    if not m:
        raise RuntimeError("messages table definition not understood; left as it is")
    new_sql = "CREATE TABLE messages_v6 (id INTEGER PRIMARY KEY, " + sql[m.end():]
    cols = [r[1] for r in conn.execute("PRAGMA table_info(messages)")]
    keep = ", ".join(f'"{c}"' for c in cols)
    others = conn.execute("SELECT type, name, sql FROM sqlite_master WHERE tbl_name = 'messages' "
                          "AND type IN ('index', 'trigger') AND sql IS NOT NULL").fetchall()
    for kind, name, _ in others:
        conn.execute(f'DROP {kind.upper()} IF EXISTS "{name}"')
    conn.execute(new_sql)
    conn.execute(f"INSERT INTO messages_v6 (id, {keep}) SELECT rowid, {keep} FROM messages ORDER BY rowid")
    n_old = conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
    n_new = conn.execute("SELECT COUNT(*) FROM messages_v6").fetchone()[0]
    if n_old != n_new:
        raise RuntimeError(f"copied {n_new} of {n_old} messages; left as it is")
    conn.execute("DROP TABLE messages")
    conn.execute("ALTER TABLE messages_v6 RENAME TO messages")
    for kind, name, ddl in others:
        if name.startswith(CHAT_FTS + "_"):
            continue                                          # create_chat_fts makes these again below
        conn.execute(ddl)
    if conn.execute(f"SELECT 1 FROM sqlite_master WHERE name = '{CHAT_FTS}'").fetchone():
        create_chat_fts(conn)                                 # triggers + 'rebuild' (same rowids, but be sure)


MIGRATIONS: list[tuple[int, str, Callable[[sqlite3.Connection], None]]] = [
    (1, "baseline", _m1_baseline),
    (2, "index messages(created_at)", _m2_messages_created_index),
    (3, "full-text index over messages (chat search)", _m3_messages_fts),
    (4, "sessions.pinned (pin a chat to the top)", _m4_sessions_pinned),
    (5, "chat-search index renamed to chat_fts (fixes 'SQL logic error' on delete)", _m5_chat_fts),
    (6, "permanent message ids (messages.id INTEGER PRIMARY KEY = the old rowid; VACUUM-safe)", _m6_message_ids),
]


def version(conn: sqlite3.Connection) -> int:
    return int(conn.execute("PRAGMA user_version").fetchone()[0])


def _stamp() -> str:
    return re.sub(r"[^0-9]", "", now_str())[:14]


def backup(conn_or_path, label: str, keep: int = 5, dest_dir: Path | None = None) -> Path | None:
    """Copy a database with SQLite's online backup API (consistent even while it is being written)."""
    dest_dir = dest_dir or BACKUP_DIR
    try:
        dest_dir.mkdir(parents=True, exist_ok=True)
        if isinstance(conn_or_path, sqlite3.Connection):
            src, name, close = conn_or_path, "db", False
            row = conn_or_path.execute("PRAGMA database_list").fetchone()
            if row and row[2]:
                name = Path(row[2]).stem
        else:
            p = Path(conn_or_path)
            if not p.is_file():
                return None
            src, name, close = sqlite3.connect(str(p)), p.stem, True
        out = dest_dir / f"{name}.{label}.{_stamp()}.sqlite"
        dst = sqlite3.connect(str(out))
        try:
            src.backup(dst)
        finally:
            dst.close()
            if close:
                src.close()
        _prune(dest_dir, name, label.split("-")[0], keep)
        return out
    except Exception as e:                                   # a failed backup must never stop the app
        log.warning(f"database backup failed ({label}): {e}")
        return None


def _prune(dest_dir: Path, name: str, kind: str, keep: int) -> None:
    files = sorted(dest_dir.glob(f"{name}.{kind}*.sqlite"))
    for f in files[:-keep] if keep > 0 else []:
        try:
            f.unlink()
        except OSError:
            pass


def _has_rows(conn: sqlite3.Connection) -> bool:
    for (t,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall():
        try:
            if conn.execute(f'SELECT 1 FROM "{t}" LIMIT 1').fetchone():
                return True
        except sqlite3.DatabaseError:
            continue                                          # virtual tables etc.: not worth failing over
    return False


def run(conn: sqlite3.Connection, lock, path: str | Path | None = None,
        migrations=None, dest_dir: Path | None = None) -> dict:
    """Apply pending migrations (backup first). Returns {'from': n, 'to': m, 'applied': [...], 'backup': path|None, 'error': str|None}."""
    migrations = MIGRATIONS if migrations is None else migrations
    with lock:
        cur = version(conn)
        pending = [m for m in migrations if m[0] > cur]
        report = {"from": cur, "to": cur, "applied": [], "backup": None, "error": None}
        if not pending:
            return report
        if _has_rows(conn):                                   # a brand-new empty database has nothing worth saving
            b = backup(conn, f"premigrate-v{cur}", keep=5, dest_dir=dest_dir)
            report["backup"] = str(b) if b else None
        for num, title, fn in pending:
            try:
                conn.execute("BEGIN")
                fn(conn)
                conn.execute(f"PRAGMA user_version = {int(num)}")
                conn.commit()
                report["applied"].append(f"{num}: {title}")
                report["to"] = num
                log.info(f"database migration {num} applied: {title}")
            except Exception as e:
                conn.rollback()
                report["error"] = f"migration {num} ({title}) failed: {e}"
                log.error(report["error"] + " - staying on the old schema")
                break
    return report


def daily_backup(path: str | Path, keep: int = 7, dest_dir: Path | None = None) -> Path | None:
    """One backup per calendar day (the PC's date), newest `keep` kept. Returns the file, or None if today's exists."""
    dest_dir = dest_dir or BACKUP_DIR
    p = Path(path)
    today = time.strftime("%Y%m%d")
    if any(dest_dir.glob(f"{p.stem}.daily.{today}*.sqlite")):
        return None
    return backup(p, "daily", keep=keep, dest_dir=dest_dir)
