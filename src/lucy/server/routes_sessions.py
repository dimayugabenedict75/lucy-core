"""Chat sessions: list, create, open, delete.

Moved out of api.py unchanged (plan item C1). api.py imports this module near its end and includes `router`;
shared names are looked up as `_api.<name>` at call time, so tests that patch api.<name> keep working, and
api.py re-exports every route function under its old name. Import lucy.server.api first, never this module alone.
"""
from fastapi import Depends
from fastapi import HTTPException
from fastapi import Request
from fastapi.responses import JSONResponse
from fastapi.responses import Response
import time
import zlib

from fastapi import APIRouter

from lucy.server import api as _api
from lucy.server import live_turns as _live

router = APIRouter()


@router.get("/api/sessions")
async def list_sessions(messages: int = 0, _: bool = Depends(_api.verify_api_key)):
    """Returns the sessions for the sidebar (metadata only; ?messages=1 adds every message).

    Sessions without any message are not listed: a "New Session" only exists once you write in it."""
    return {"sessions": _api._list_sessions_db(include_messages=bool(messages), hide_empty=True)}


@router.post("/api/sessions")
async def create_session(_: bool = Depends(_api.verify_api_key)):
    """Creates a new empty session and returns its ID."""
    import uuid
    session_id = str(uuid.uuid4())
    _api._ensure_session(session_id)
    # Set updated_at immediately so the session sorts to the top of the list
    with _api._db_lock:
        row = _api._conn.execute("SELECT strftime('%Y-%m-%d %H:%M:%S', 'now', ?) AS now", (_api._get_tz_modifier(),)).fetchone()
    now = row["now"] if row else time.strftime('%Y-%m-%d %H:%M:%S')
    with _api._db_lock:
        _api._conn.execute(
            "UPDATE sessions SET updated_at = ? WHERE session_id = ?",
            (now, session_id),
        )
        _api._conn.commit()
    _api._events.bus.publish("session_created", session=session_id)            # V7 C3
    return {"session_id": session_id, "title": "New Session", "message_count": 0, "updated_at": now}


IMPORT_MAX_BYTES = 20 * 1024 * 1024


@router.post("/api/sessions/import")
async def import_session(request: Request, _: bool = Depends(_api.verify_api_key)):
    """D1: upload a chat exported as JSON (Export -> JSON); it becomes a new chat."""
    import json as _json
    raw = await request.body()
    if len(raw) > IMPORT_MAX_BYTES:
        raise HTTPException(status_code=413, detail="file is larger than 20 MB")
    try:
        data = _json.loads(raw.decode("utf-8-sig"))
        out = _api._import_session(data)
        _api._events.bus.publish("session_created", session=(out or {}).get("session_id"))   # V7 C3
        return out
    except (ValueError, UnicodeDecodeError) as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.patch("/api/sessions/{session_id}")
async def update_session(session_id: str, request: Request, _: bool = Depends(_api.verify_api_key)):
    """D1: {title?, pinned?} - rename and pin/unpin a chat."""
    body = await request.json()
    title = body.get("title")
    pinned = body.get("pinned")
    if title is not None and not isinstance(title, str):
        raise HTTPException(status_code=422, detail="title must be text")
    if pinned is not None and not isinstance(pinned, bool):
        raise HTTPException(status_code=422, detail="pinned must be true or false")
    try:
        ok = _api._update_session(session_id, title=title, pinned=pinned)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    if not ok:
        raise HTTPException(status_code=404, detail="Session not found")
    _api._events.bus.publish("session_changed", session=session_id)            # V7 C3
    return {"ok": True, "session_id": session_id}


@router.get("/api/sessions/{session_id}")
async def get_session(session_id: str, request: Request, _: bool = Depends(_api.verify_api_key)):
    """Full message history (with attachments) of one session.

    Sent with an ETag, so reopening a session you already loaded costs a tiny "304 Not Modified"."""
    if not _api._session_exists(session_id):
        return {"session_id": session_id, "title": "New Session", "messages": []}
    with _api._db_lock:
        meta = _api._conn.execute(
            "SELECT s.title AS title, COUNT(m.rowid) AS n, COALESCE(MAX(m.rowid), 0) AS last "
            "FROM sessions s LEFT JOIN messages m ON m.session_id = s.session_id WHERE s.session_id = ?",
            (session_id,)).fetchone()
    etag = 'W/"%d-%d-%d-%08x"' % (meta["n"], meta["last"], _api._library.rev, zlib.crc32((meta["title"] or "").encode("utf-8")))
    headers = {"ETag": etag, "Cache-Control": "private, no-cache"}      # no-cache = always revalidate (cheap)
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers=headers)
    try:                                         # V7 A: where the chat was compacted (the UI draws a line there)
        comp = [{k: c[k] for k in ("at_rid", "messages", "summary", "mechanical", "created_at")}
                for c in _api._compaction.history(_api._conn, _api._db_lock, session_id)]
    except Exception:                            # noqa: BLE001 - a missing summary table never hides the chat
        comp = []
    return JSONResponse({"session_id": session_id, "title": meta["title"], "messages": _api._get_messages_full(session_id),
                         "compactions": comp}, headers=headers)


@router.delete("/api/sessions/{session_id}")
async def delete_session(session_id: str, _: bool = Depends(_api.verify_api_key)):
    """Deletes a session."""
    await _live.stop(session_id)                    # V9 N: a reply still running would write the chat back
    if _api._delete_session_db(session_id):
        _api._events.bus.publish("session_deleted", session=session_id)        # V7 C3
        return {"status": "deleted", "session_id": session_id}
    raise HTTPException(status_code=404, detail="Session not found")
