"""V8 B: Lucy Link, the Settings > General > "Phone link" block (a wrapper around the user's own Tailscale).

  GET  /api/link         {"installed", "signed_in", "https_certs", "serve_on", "funnel_on", "address", "next_step", ...}
  POST /api/link/serve   {"enabled": bool}  switch Tailscale Serve for Lucy on or off (409 with a plain message if not possible)

Both need the key or a signed-in browser. Serve is changed only here, by the Settings button: there is no model tool
for it (tests/test_tailscale_link.py checks that). The https address carries no key and no login.
Import lucy.server.api first, never this module alone (same rule as the other routes_* modules).
"""
import asyncio

from fastapi import APIRouter, Depends, HTTPException, Request

from lucy import tailscale_link as _link
from lucy.server import api as _api

router = APIRouter()


@router.get("/api/link")
async def link_state(_: bool = Depends(_api.verify_api_key)):
    return await asyncio.to_thread(_link.get_state)


@router.post("/api/link/serve")
async def link_serve(request: Request, _: bool = Depends(_api.verify_api_key)):
    try:
        body = await request.json()
    except ValueError:
        body = None
    if not isinstance(body, dict) or not isinstance(body.get("enabled"), bool):
        raise HTTPException(status_code=422, detail='Send {"enabled": true} or {"enabled": false}')
    result = await asyncio.to_thread(_link.set_serve, body["enabled"])
    if not result["ok"]:
        raise HTTPException(status_code=409, detail={"message": result["message"], "state": result["state"]})
    return result
