"""Chat sessions in the database: create, list, read, append, delete, and the automatic session title.

Moved out of api.py unchanged (plan V3 item A4, slice 1). The connection, lock and schema still live in api.py (they
are created at import time); every shared name is looked up as `_api.<name>` at call time, so tests that patch
api.<name> keep working. api.py imports this module where the functions used to be and re-exports them under their
old names (api._append_message ...). Import lucy.server.api first, never this module alone.
"""
from __future__ import annotations
from typing import Optional
import httpx
import json

from lucy.server import api as _api


def _session_exists(session_id: str) -> bool:
    with _api._db_lock:
        row = _api._conn.execute("SELECT 1 FROM sessions WHERE session_id = ?", (session_id,)).fetchone()
    return row is not None


def _ensure_session(session_id: str):
    with _api._db_lock:
        _api._conn.execute(
            "INSERT OR IGNORE INTO sessions (session_id, title, updated_at) VALUES (?, 'New Session', strftime('%Y-%m-%d %H:%M:%S', 'now', 'localtime'))",
            (session_id,),
        )
        _api._conn.commit()


def _fallback_session_title(content: str) -> str:
    """Fast fallback: summarize the first message to <=10 words.

    Takes the first sentence or first ~10 words, whichever is shorter.
    This is a heuristic summary, not a raw prompt dump.
    """
    text = content.strip()
    # Try to find first sentence boundary (period, exclamation, question mark)
    truncated = text
    for sep in ['. ', '! ', '? ']:
        idx = text.find(sep)
        if idx > 0:
            truncated = text[:idx]
            break
    # Then trim to 10 words
    words = truncated.strip().split()[:10]
    return ' '.join(words).rstrip('.,;:!?')


async def _generate_session_title(session_id: str):
    """Generate a session title from the first user message if title is 'New Session'.

    Uses the local llama.cpp model to produce a concise Claude-style summary
    (e.g. 'Build a web scraper with Python') instead of raw truncation.
    Falls back to truncation if the LLM is unavailable. Never blocks the chat.
    """
    with _api._db_lock:
        row = _api._conn.execute(
            "SELECT title FROM sessions WHERE session_id = ?", (session_id,)
        ).fetchone()
        if not row or row["title"] != "New Session":
            return

        first_msg = _api._conn.execute(
            "SELECT content FROM messages WHERE session_id = ? AND role = 'user' ORDER BY rowid ASC LIMIT 1",
            (session_id,),
        ).fetchone()
        if not first_msg:
            return

        content = first_msg["content"]

    # Try LLM-based title generation (fast, non-blocking)
    title = await _api._llm_title_from_query(content)

    if not title:
        title = _api._fallback_session_title(content)

    with _api._db_lock:
        _api._conn.execute(
            "UPDATE sessions SET title = ? WHERE session_id = ?",
            (title, session_id),
        )
        _api._conn.commit()


async def _llm_title_from_query(content: str) -> Optional[str]:
    """Ask the local llama.cpp model for a concise session title.

    Returns the title string, or None if the request fails.
    Uses a short timeout so it never blocks the chat pipeline.
    Maximum 10 words — Claude-style concise summary, not a prompt dump.
    """
    prompt = (
        "You are a title-generation assistant. Summarize the user's message "
        "as a concise session title: lowercase, 4-7 words max, "
        "no quotes, no punctuation. Just the title.\n\n"
        f"User message: {content.strip()}\n"
        "Title:"
    )
    payload = {
        "model": _api.llm.model_name,
        "messages": [
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.3,
        "max_tokens": 32,
        "stream": False,
    }
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            from lucy.server import speed_probe as _speed
            _speed.side_call("title")                       # V6 B0: may push the chat out of llama's cache
            resp = await client.post(
                f"{_api.llm.api_url}/chat/completions", json=payload
            )
            if resp.status_code != 200:
                _api.logger.warning(
                    f"Title generation failed (HTTP {resp.status_code})"
                )
                return None
            data = resp.json()
            title = data.get("choices", [{}])[0].get("message", {}).get("content", "")
            title = title.strip()
            # Clean up any stray punctuation/quotes the model added
            title = title.strip('"\'').strip()
            title = title.rstrip(".,;:!?")
            # Enforce max 10 words — reject if over
            if not title or len(title.split()) > 10 or len(title) > 80:
                return None
            return title
    except Exception as e:
        _api.logger.debug(f"Title generation error: {e}")
        return None


def _get_messages(session_id: str) -> list[dict]:
    _api._ensure_session(session_id)
    with _api._db_lock:
        rows = _api._conn.execute(
            "SELECT role, content, created_at FROM messages WHERE session_id = ? ORDER BY rowid ASC",
            (session_id,),
        ).fetchall()
    return [{"role": r["role"], "content": r["content"], "timestamp": r["created_at"]} for r in rows]


def _get_history_after(session_id: str, after_rid: int = 0) -> list[dict]:
    """The chat history for the prompt (V7 A): messages after the last compaction, each marked with its row id
    (`_rid`) so compaction knows what it folds."""
    _api._ensure_session(session_id)
    with _api._db_lock:
        rows = _api._conn.execute(
            "SELECT rowid AS rid, role, content, created_at FROM messages WHERE session_id = ? AND rowid > ? "
            "ORDER BY rowid ASC", (session_id, int(after_rid or 0))).fetchall()
    return [{"role": r["role"], "content": r["content"], "timestamp": r["created_at"], "_rid": r["rid"]} for r in rows]


def _get_messages_full(session_id: str) -> list[dict]:
    """Messages for the web UI: like _get_messages, plus each message's attachments (files, images, stickers)."""
    with _api._db_lock:
        rows = _api._conn.execute(
            "SELECT rowid AS rid, role, content, created_at, attachments FROM messages WHERE session_id = ? ORDER BY rowid ASC",
            (session_id,),
        ).fetchall()
    out, all_shas = [], set()
    for r in rows:
        atts = []
        if r["attachments"]:
            try:
                atts = json.loads(r["attachments"])
            except (ValueError, TypeError):
                atts = []
        all_shas.update(a.get("sha") for a in atts if a.get("sha"))
        out.append({"id": r["rid"], "role": r["role"], "content": r["content"], "timestamp": r["created_at"], "attachments": atts})
    alive = _api._library.existing_shas(all_shas)
    for m in out:
        for a in m["attachments"]:
            if a.get("sha"):
                a["missing"] = a["sha"] not in alive
    return out


def _append_message(session_id: str, role: str, content: str, attachments: list | None = None) -> int:
    """Store one message. `attachments` = records from the Library (or sticker references). Returns its rowid."""
    _api._ensure_session(session_id)
    atts = [a for a in (attachments or []) if a]
    with _api._db_lock:
        cur = _api._conn.execute(
            # created_at is written explicitly (PC local clock): an older database keeps its old column DEFAULT,
            # which was UTC, and CREATE TABLE IF NOT EXISTS never rewrites it
            "INSERT INTO messages (session_id, role, content, created_at, attachments) VALUES (?, ?, ?, ?, ?)",
            (session_id, role, content, _api._now_str(), json.dumps(atts, ensure_ascii=False) if atts else None),
        )
        rowid = cur.lastrowid
        _api._conn.execute(
            f"UPDATE sessions SET updated_at = strftime('%Y-%m-%d %H:%M:%S', 'now', '{_api._get_tz_modifier()}') WHERE session_id = ?",
            (session_id,),
        )
        _api._conn.commit()
    if atts:
        _api._library.add_refs(session_id, rowid, "user" if role == "user" else "assistant", atts)
    return rowid


# V8 G1: the Lucy Avatar window has ONE saved session (AVATAR_SESSION), private to that window: not in the sidebar,
# not titled, not searched, not reflected on, no unprompted messages, no trace. Older "avatar-tmp-..." leftovers are
# still removed at Lucy's start.
AVATAR_SESSION = "avatar-main"
HIDDEN_PREFIX = "avatar-"
TEMP_PREFIX = "avatar-tmp-"


def _is_temp_session(session_id) -> bool:
    return str(session_id or "").startswith(HIDDEN_PREFIX)


def _purge_temp_sessions() -> int:
    """Startup clean-up. Never stops Lucy from starting (2026-12-05: a broken search index made this crash startup)."""
    try:
        with _api._db_lock:
            ids = [r[0] for r in _api._conn.execute("SELECT session_id FROM sessions WHERE session_id LIKE ?",
                                                    (TEMP_PREFIX + "%",)).fetchall()]
        for sid in ids:
            _delete_session_db(sid)
        return len(ids)
    except Exception as e:                                          # noqa: BLE001
        _api.logger.warning(f"temporary avatar chats not cleaned up: {e}")
        return 0


def _repair_search_index() -> str:
    """The full-text index (chat_fts, db migration 5) can get out of step with the messages table (then every
    delete or edit of a message fails with "SQL logic error"). Rebuild it from the table; if even that fails, drop it
    and create it again from scratch. Chat search falls back to a slower scan while it is missing.
    Call with _api._db_lock held. Returns "rebuilt" | "recreated" | "removed"."""
    import sqlite3 as _sq
    c = _api._conn
    try:
        c.rollback()
    except _sq.Error:
        pass
    try:
        c.execute("INSERT INTO chat_fts(chat_fts) VALUES('rebuild')")
        c.commit()
        return "rebuilt"
    except _sq.Error:
        c.rollback()
    for stmt in ("DROP TRIGGER IF EXISTS messages_fts_ai", "DROP TRIGGER IF EXISTS messages_fts_ad",
                 "DROP TRIGGER IF EXISTS messages_fts_au",          # migration 3's, should they still be there
                 "DROP TRIGGER IF EXISTS chat_fts_ai", "DROP TRIGGER IF EXISTS chat_fts_ad",
                 "DROP TRIGGER IF EXISTS chat_fts_au", "DROP TABLE IF EXISTS chat_fts"):
        try:
            c.execute(stmt)
        except _sq.Error:
            pass
    c.commit()
    try:
        from lucy.server import db_migrate
        db_migrate.create_chat_fts(c)
        c.commit()
        return "recreated"
    except _sq.Error:
        c.rollback()
        return "removed"


def _list_sessions_db(include_messages: bool = False, hide_empty: bool = False) -> dict:
    """Session list for the sidebar. Messages are NOT loaded unless asked (the UI fetches them per session)."""
    with _api._db_lock:
        has_pin = "pinned" in [c[1] for c in _api._conn.execute("PRAGMA table_info(sessions)")]
        rows = _api._conn.execute(
            "SELECT s.session_id, s.title, COUNT(m.rowid) AS message_count, s.updated_at, "
            + ("s.pinned" if has_pin else "0 AS pinned") + " FROM sessions s "
            "LEFT JOIN messages m ON s.session_id = m.session_id GROUP BY s.session_id ORDER BY s.updated_at DESC"
        ).fetchall()
    out = {}
    for r in rows:
        if _is_temp_session(r["session_id"]):
            continue                      # the avatar's temporary mini chat is not a conversation in the list
        if hide_empty and not r["message_count"]:
            continue                      # an unused "New Session" is not a conversation yet
        entry = {"title": r["title"], "message_count": r["message_count"], "updated_at": r["updated_at"],
                 "pinned": bool(r["pinned"])}
        if include_messages:
            entry["messages"] = _api._get_messages(r["session_id"])
        out[r["session_id"]] = entry
    return out


def _delete_session_db(session_id: str) -> bool:
    import sqlite3 as _sq
    with _api._db_lock:
        for attempt in (1, 2):
            try:
                cur = _api._conn.execute("DELETE FROM sessions WHERE session_id = ?", (session_id,))
                _api._conn.execute("DELETE FROM messages WHERE session_id = ?", (session_id,))
                _api._conn.commit()
                break
            except _sq.DatabaseError as e:                         # the search index is out of step: repair, retry once
                try:
                    _api._conn.rollback()
                except _sq.Error:
                    pass
                if attempt == 2:
                    raise
                how = _repair_search_index()
                _api.logger.warning(f"deleting a chat failed ({e}); chat search index {how}, trying again")
        deleted = cur.rowcount > 0
    _api._library.delete_session(session_id)       # drop cached files that only this session used
    return deleted


_SEARCH_MAX = 50


def _fts_query(text: str) -> str:
    """User words -> an FTS5 query: every word must appear (prefix match), quotes keep a phrase together."""
    import re as _re
    phrases = _re.findall(r'"([^"]+)"', text)
    rest = _re.sub(r'"[^"]*"', " ", text)
    parts = ['"' + p.replace('"', "") + '"' for p in phrases if p.strip()]
    parts += ['"' + w + '"*' for w in _re.findall(r"\w+", rest) if len(w) > 1][:12]
    return " AND ".join(parts)


def _search_messages(query: str, limit: int = 20) -> dict:
    """C3: exact-word search over every chat message, newest first. Uses the FTS5 index (db migration 3) and falls
    back to a LIKE scan when it is missing. Results: session, title, message id (for jumping to it), role, date and a
    short snippet with the hits between [[ and ]]."""
    q = " ".join(str(query or "").split())[:200]
    limit = max(1, min(_SEARCH_MAX, int(limit or 20)))
    if len(q) < 2:
        return {"query": q, "mode": "none", "results": []}
    match = _fts_query(q)
    rows, mode = [], "fts"
    with _api._db_lock:
        try:
            if not match:
                raise ValueError("no searchable words")
            rows = _api._conn.execute(
                "SELECT m.rowid AS mid, m.session_id, m.role, m.created_at, s.title, "
                "snippet(chat_fts, 0, '[[', ']]', ' ... ', 14) AS snippet "
                "FROM chat_fts JOIN messages m ON m.rowid = chat_fts.rowid "
                "JOIN sessions s ON s.session_id = m.session_id "
                "WHERE chat_fts MATCH ? AND m.session_id NOT LIKE 'avatar-%' ORDER BY m.rowid DESC LIMIT ?", (match, limit)).fetchall()
        except Exception:                                              # no FTS5 table / odd query: plain scan
            mode = "like"
            like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            rows = _api._conn.execute(
                "SELECT m.rowid AS mid, m.session_id, m.role, m.created_at, s.title, m.content AS snippet "
                "FROM messages m JOIN sessions s ON s.session_id = m.session_id "
                "WHERE m.content LIKE ? ESCAPE '\\' AND m.session_id NOT LIKE 'avatar-%' ORDER BY m.rowid DESC LIMIT ?", (like, limit)).fetchall()
    out = []
    for r in rows:
        snip = str(r["snippet"] or "")
        if mode == "like":                                             # cut a window around the first hit
            i = snip.lower().find(q.lower())
            start = max(0, i - 60)
            snip = ("... " if start else "") + snip[start:i] + "[[" + snip[i:i + len(q)] + "]]" + \
                snip[i + len(q):i + len(q) + 80] + (" ..." if i + len(q) + 80 < len(snip) else "")
        out.append({"session_id": r["session_id"], "title": r["title"], "mid": r["mid"], "role": r["role"],
                    "date": r["created_at"], "snippet": " ".join(snip.split())})
    return {"query": q, "mode": mode, "results": out}


TITLE_MAX = 120


def _update_session(session_id: str, title: Optional[str] = None, pinned: Optional[bool] = None) -> bool:
    """D1: rename (a renamed chat is never re-titled automatically: the title is no longer 'New Session') and pin."""
    sets, args = [], []
    if title is not None:
        t = " ".join(str(title).split())[:TITLE_MAX]
        if not t:
            raise ValueError("title is empty")
        sets.append("title = ?"); args.append(t)
    if pinned is not None:
        sets.append("pinned = ?"); args.append(1 if pinned else 0)
    if not sets:
        return _session_exists(session_id)
    with _api._db_lock:
        cur = _api._conn.execute(f"UPDATE sessions SET {', '.join(sets)} WHERE session_id = ?", (*args, session_id))
        _api._conn.commit()
        return cur.rowcount > 0


IMPORT_MAX_MESSAGES = 5000
IMPORT_MAX_CHARS = 200_000


def _import_session(data: dict) -> dict:
    """D1: a chat exported as JSON (Export -> JSON) becomes a NEW chat. Only user/assistant text is taken (no
    attachments, no tool calls); the original times are kept in the text order. Returns {"session_id", "title", "count"}."""
    import uuid
    if not isinstance(data, dict) or not isinstance(data.get("messages"), list):
        raise ValueError("not a Lucy chat export (needs a 'messages' list)")
    msgs = [m for m in data["messages"] if isinstance(m, dict) and m.get("role") in ("user", "assistant")
            and isinstance(m.get("content"), str) and m["content"].strip()]
    if not msgs:
        raise ValueError("the file has no messages")
    if len(msgs) > IMPORT_MAX_MESSAGES:
        raise ValueError(f"too many messages ({len(msgs)}; at most {IMPORT_MAX_MESSAGES})")
    title = " ".join(str(data.get("title") or "Imported chat").split())[:TITLE_MAX - 11] + " (imported)"
    sid = str(uuid.uuid4())
    with _api._db_lock:
        _api._conn.execute("INSERT INTO sessions (session_id, title) VALUES (?, ?)", (sid, title))
        for m in msgs:
            ts = m.get("timestamp")
            if isinstance(ts, str) and ts.strip():
                _api._conn.execute("INSERT INTO messages (session_id, role, content, created_at) VALUES (?, ?, ?, ?)",
                                   (sid, m["role"], m["content"][:IMPORT_MAX_CHARS], ts.strip()[:19]))
            else:
                _api._conn.execute("INSERT INTO messages (session_id, role, content) VALUES (?, ?, ?)",
                                   (sid, m["role"], m["content"][:IMPORT_MAX_CHARS]))
        _api._conn.commit()
    return {"session_id": sid, "title": title, "count": len(msgs)}
