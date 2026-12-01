"""Lucy Avatar routes (plan V4 phase 1).

    POST /api/avatar/start | /api/avatar/stop      start / stop lucy_avatar (the Video button and the modal)
    GET  /api/avatar/status                        running, model, what is missing (with the fix)
    GET  /avatar/...                               the renderer page and its files, proxied to lucy_avatar
    WS   /avatar/ws/renderer                       the renderer's command socket, proxied

Why a proxy: the phone cannot reach the PC's 127.0.0.1, lucy_avatar refuses web pages, and Lucy already has the
sign-in, the Host/Origin guard and one origin for the iframe. The proxy forwards ONLY the renderer's own paths
(never the bridge's /api/*), adds the per-launch renderer cookie itself (the browser never sees it), drops the
browser's Origin/Cookie headers, and rewrites the renderer page's absolute URLs to /avatar/....

Import lucy.server.api first, never this module alone (it reads `_api.<name>` at call time).
"""
from __future__ import annotations

import asyncio
import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, WebSocket
from fastapi.responses import Response, StreamingResponse

from lucy.server import api as _api
from lucy.server import avatar_control as _ac
from lucy.server.avatar_control import avatar

router = APIRouter()

PREFIX = _ac.PREFIX


# ---------------------------------------------------------------------------------------------- control API
@router.post("/api/avatar/start")
async def avatar_start(_=Depends(_api.verify_api_key)):
    return await asyncio.to_thread(avatar.start)


@router.post("/api/avatar/stop")
async def avatar_stop(_=Depends(_api.verify_api_key)):
    return await asyncio.to_thread(avatar.stop)


@router.post("/api/avatar/act")
async def avatar_act(request: Request, _=Depends(_api.verify_api_key)):
    """V4 phase 2: {emotion, intensity, seconds, gesture, expression, expression_action, look, reset}: the page sends
    the reply's face tags here when that part is heard, and its own reactions (thinking, listening, clicks)."""
    try:
        body = await request.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise HTTPException(status_code=422, detail="send a JSON object")
    return await _ac.act(body)


_IDLE_KEYS = ("follow_cursor", "look_around", "play_idle_motion", "auto_blink", "breathing")


@router.get("/api/avatar/idle")
async def avatar_idle_get(_=Depends(_api.verify_api_key)):
    """Her idle behaviour (eyes follow the mouse, looking around, the idle motion, blinking, breathing)."""
    return await avatar.call("GET", "/api/idle")


@router.post("/api/avatar/idle")
async def avatar_idle_set(request: Request, _=Depends(_api.verify_api_key)):
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(status_code=422, detail="send a JSON object")
    clean = {k: bool(v) for k, v in body.items() if k in _IDLE_KEYS}
    if not clean:
        raise HTTPException(status_code=422, detail=f"nothing to change ({', '.join(_IDLE_KEYS)})")
    return await avatar.call("POST", "/api/idle", clean)


@router.get("/api/avatar/status")
async def avatar_status(_=Depends(_api.verify_api_key)):
    return await asyncio.to_thread(avatar.status)


# ---------------------------------------------------------------------------------------------- HTTP proxy
@router.get(PREFIX + "/{path:path}")
async def avatar_proxy(path: str, request: Request, _=Depends(_api.verify_api_key)):
    if not _ac.path_allowed(path):
        raise HTTPException(status_code=404, detail="not an avatar file")
    if not avatar.running():
        raise HTTPException(status_code=503, detail="Lucy Avatar is not running")
    url = f"{avatar.base}/{path}"
    if path == "":
        url += "?r=" + avatar.secret                       # the bridge only hands the page to the renderer secret
        async with httpx.AsyncClient(timeout=10.0) as c:
            r = await c.get(url, headers=avatar.headers())
        if r.status_code != 200:
            raise HTTPException(status_code=502, detail=f"lucy_avatar answered {r.status_code}")
        body = _ac.rewrite_index(r.text, request.headers.get("host", ""))
        return Response(content=body, media_type="text/html; charset=utf-8",
                        headers={"Cache-Control": "no-store", "X-Frame-Options": "SAMEORIGIN",
                                 "X-Content-Type-Options": "nosniff"})
    client = httpx.AsyncClient(timeout=httpx.Timeout(30.0, read=60.0))
    try:
        req = client.build_request("GET", url, headers=avatar.headers())
        r = await client.send(req, stream=True)
    except httpx.HTTPError as e:
        await client.aclose()
        raise HTTPException(status_code=502, detail=f"lucy_avatar did not answer: {e}")

    async def body():
        try:
            async for chunk in r.aiter_bytes():
                yield chunk
        finally:
            await r.aclose()
            await client.aclose()
    keep = {k: v for k, v in r.headers.items() if k.lower() in ("content-type", "content-length", "cache-control")}
    keep["X-Content-Type-Options"] = "nosniff"
    return StreamingResponse(body(), status_code=r.status_code, headers=keep)


# ---------------------------------------------------------------------------------------------- WebSocket proxy
def _ws_allowed(ws: WebSocket) -> bool:
    """Same rule as verify_api_key: a signed-in browser (lucy_session cookie) or a script's X-API-Key header.
    (HostOriginGuard has already refused cross-site sockets.)"""
    if _api._header_key_ok(ws.headers.get("x-api-key")):
        return True
    return bool(_api._browser_session(ws))


@router.websocket(PREFIX + "/ws/renderer")
async def avatar_ws(ws: WebSocket):
    if not _ws_allowed(ws):
        await ws.close(code=4401)
        return
    if not avatar.running():
        await ws.close(code=4503)
        return
    try:
        import websockets
    except ImportError:
        await ws.close(code=4500, reason="pip install websockets")
        return
    await ws.accept()
    target = f"ws://127.0.0.1:{avatar.base.rsplit(':', 1)[1]}/ws/renderer"
    hdrs = {"Cookie": f"lb_r={avatar.secret}"}
    try:
        try:                                                  # websockets >= 14
            upstream = await websockets.connect(target, additional_headers=hdrs, max_size=64 << 20,
                                                open_timeout=10)
        except TypeError:                                     # older releases call it extra_headers
            upstream = await websockets.connect(target, extra_headers=hdrs, max_size=64 << 20, open_timeout=10)
    except Exception as e:                                    # noqa: BLE001
        await ws.close(code=1011, reason=f"lucy_avatar: {e}"[:120])
        return

    async def down():                                         # bridge -> browser
        async for msg in upstream:
            if isinstance(msg, bytes):
                await ws.send_bytes(msg)
            else:
                await ws.send_text(msg)

    async def up():                                           # browser -> bridge
        while True:
            m = await ws.receive()
            if m.get("type") == "websocket.disconnect":
                return
            if m.get("text") is not None:
                await upstream.send(m["text"])
            elif m.get("bytes") is not None:
                await upstream.send(m["bytes"])

    tasks = [asyncio.ensure_future(down()), asyncio.ensure_future(up())]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for t in tasks:
            t.cancel()
        try:
            await upstream.close()
        except Exception:                                     # noqa: BLE001
            pass
        try:
            await ws.close()
        except Exception:                                     # noqa: BLE001
            pass
