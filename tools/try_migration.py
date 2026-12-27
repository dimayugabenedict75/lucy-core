"""Run the database upgrade on a throwaway COPY of the chat database and say what happened (plan V8 D2)."""
import sqlite3
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
from lucy.server import db_migrate  # noqa: E402

with tempfile.TemporaryDirectory() as tmp:
    src = sqlite3.connect((ROOT / "runtime" / "sessions.sqlite").as_uri() + "?mode=ro", uri=True)
    conn = sqlite3.connect(Path(tmp) / "copy.sqlite", isolation_level=None)
    src.backup(conn)
    src.close()
    count = conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
    report = db_migrate.run(conn, threading.Lock(), dest_dir=Path(tmp))
    print("version", report["from"], "->", report["to"], "| error:", report["error"])
    print("messages", count, "->", conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0])
    print("permanent ids:", db_migrate.messages_have_ids(conn))
    conn.close()
