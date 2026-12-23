"""V8 N4: previews of generated web pages in the chat (the Preview tab of a code block).

  POST /api/preview   {"html": "<!doctype html>..."}  ->  {"id", "url": "/preview/<id>", "expires_in"}
  GET  /preview/{id}  the page itself, served inside a sandbox

Both need the key or a signed-in browser. The page is held in memory only (lucy.preview_store). It is served with a Content-Security-Policy whose
`sandbox` directive has NO allow-same-origin: the page runs with an opaque origin, so it can not read Lucy's cookies, storage or pages, can not call
Lucy's API (connect-src 'none': no fetch, XHR or sockets at all), can not open windows or navigate the chat, and can not submit forms. It may run
its own scripts and load https images, fonts, styles and the usual script CDNs, because that is what generated pages do. The chat also puts it in an
<iframe sandbox> with the same limits; two locks, so a mistake in one is not enough.
Import lucy.server.api first, never this module alone (same rule as the other routes_* modules).
"""
import re

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import PlainTextResponse, Response

from lucy import preview_store as _store
from lucy.server import api as _api

router = APIRouter()
_ID = re.compile(r"^[A-Za-z0-9_-]{16,64}$")

PREVIEW_CSP = "; ".join([
    "sandbox allow-scripts allow-forms allow-modals",            # no allow-same-origin, allow-popups, allow-top-navigation, allow-downloads
    "default-src 'none'",
    "script-src 'unsafe-inline' 'unsafe-eval' https://cdnjs.cloudflare.com https://cdn.jsdelivr.net https://unpkg.com https://cdn.tailwindcss.com",
    "style-src 'unsafe-inline' https:",
    "img-src data: blob: https:",
    "font-src data: https:",
    "media-src data: blob: https:",
    "connect-src 'none'",
    "frame-src 'none'",
    "object-src 'none'",
    "base-uri 'none'",
    "form-action 'none'",
    "frame-ancestors 'self'",
])
PREVIEW_HEADERS = {
    "Content-Security-Policy": PREVIEW_CSP,
    "X-Frame-Options": "SAMEORIGIN",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}


@router.post("/api/preview")
async def preview_create(request: Request, _: bool = Depends(_api.verify_api_key)):
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > _store.MAX_BYTES * 2 + 2000:
        raise HTTPException(status_code=413, detail="The page is too big to preview.")
    try:
        body = await request.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise HTTPException(status_code=422, detail='Send {"html": "<!doctype html>..."}')
    try:
        pid = _store.default.put(body.get("html"))
    except _store.BadPreview as e:
        raise HTTPException(status_code=413 if "too big" in str(e) else 422, detail=str(e)) from None
    return {"id": pid, "url": f"/preview/{pid}", "expires_in": _store.TTL_SECONDS}


@router.get("/preview/{pid}")
async def preview_show(pid: str, _: bool = Depends(_api.verify_api_key)):
    data = _store.default.get(pid) if _ID.match(pid) else None
    if data is None:
        return PlainTextResponse("This preview is gone (they last an hour and are forgotten when Lucy restarts). Press Preview again.",
                                 status_code=404, headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})
    return Response(content=data, media_type="text/html; charset=utf-8", headers=PREVIEW_HEADERS)
