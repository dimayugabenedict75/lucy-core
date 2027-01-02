"""The journal: every message ever said, read in one place (plan V9 J). It is the chat database itself; no copy."""
from typing import Optional


def read(conn, role: Optional[str] = None, session_id: Optional[str] = None, since: Optional[str] = None,
         limit: int = 200) -> list:
    """Newest `limit` messages that match, oldest first. `since` is a 'YYYY-MM-DD[ HH:MM:SS]' string."""
    where, args = [], []
    for clause, value in (("role = ?", role), ("session_id = ?", session_id), ("created_at >= ?", since)):
        if value is not None:
            where.append(clause)
            args.append(value)
    sql = ("SELECT id, session_id, role, content, created_at FROM messages"
           + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY id DESC LIMIT ?")
    rows = conn.execute(sql, (*args, max(1, int(limit)))).fetchall()
    keys = ("id", "session_id", "role", "content", "created_at")
    return [dict(zip(keys, tuple(r))) for r in reversed(rows)]
