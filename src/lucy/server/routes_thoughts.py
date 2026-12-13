"""V7 D4: the Thoughts panel (Settings > Thoughts): her private side-thoughts, hidden unless opened.

  GET    /api/thoughts             {"paused", "level" (F4 load level), "items": [...]}
  DELETE /api/thoughts/{tid}       forget one
  DELETE /api/thoughts             forget all
  POST   /api/thoughts/pause       {"paused": bool}
  POST   /api/thoughts/mood        {"enabled"?: bool, "reset"?: bool}   (V7 F2)
Import lucy.server.api first, never this module alone (same rule as the other routes_* modules).
"""
from fastapi import APIRouter, Depends, HTTPException, Request

from lucy.server import api as _api

router = APIRouter()


@router.get("/api/thoughts")
async def thoughts_list(_: bool = Depends(_api.verify_api_key)):
    st = _api._thoughts.get()
    try:
        lv = _api._friction.level()
    except Exception:                                  # noqa: BLE001
        lv = {"level": "normal", "why": []}
    from lucy import consistency as _cons                # V7 F2: the mood guess, visible and switchable here
    latest = max(_cons.mood().last.values(), key=lambda g: g.get("at", 0), default=None)
    return {"paused": st.paused(), "level": lv, "items": st.list(),
            "mood": {"enabled": _cons.mood_enabled(), "latest": latest}}


@router.post("/api/thoughts/mood")
async def thoughts_mood(request: Request, _: bool = Depends(_api.verify_api_key)):
    """{enabled?: bool, reset?: bool} - the Benny metric (V7 F2)."""
    from lucy import consistency as _cons
    body = await request.json()
    if "enabled" in body:
        _cons.set_mood_enabled(bool(body["enabled"]))
    if body.get("reset"):
        _cons.mood().reset()
    return {"ok": True, "enabled": _cons.mood_enabled()}


@router.delete("/api/thoughts/{tid}")
async def thoughts_delete(tid: int, _: bool = Depends(_api.verify_api_key)):
    if not _api._thoughts.get().delete(tid):
        raise HTTPException(status_code=404, detail="No such thought")
    return {"ok": True}


@router.delete("/api/thoughts")
async def thoughts_clear(_: bool = Depends(_api.verify_api_key)):
    return {"ok": True, "deleted": _api._thoughts.get().clear()}


@router.post("/api/thoughts/pause")
async def thoughts_pause(request: Request, _: bool = Depends(_api.verify_api_key)):
    body = await request.json()
    _api._thoughts.get().set_paused(bool(body.get("paused")))
    return {"ok": True, "paused": _api._thoughts.get().paused()}
