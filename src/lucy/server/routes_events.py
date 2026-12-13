"""V7 C3: GET /api/events - one Server-Sent-Events stream per open page (see server/events.py).
Import lucy.server.api first, never this module alone."""
from typing import Optional

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse

from lucy.server import api as _api

router = APIRouter()


@router.get("/api/events")
async def events_stream(request: Request, since: Optional[str] = None, _: bool = Depends(_api.verify_api_key)):
    last = request.headers.get("last-event-id") or since
    return StreamingResponse(_api._events.stream(request.is_disconnected, last), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
