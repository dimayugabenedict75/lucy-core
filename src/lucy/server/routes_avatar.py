"""Lucy Avatar routes (plan V4 phase 1).

    POST /api/avatar/start | /api/avatar/stop      start / stop lucy_avatar (the Video button and the modal)
    GET  /api/avatar/status                        running, model, what is missing (with the fix)
    GET  /api/avatar/look/options                  V5 C: the customiser's controls (cdi3 groups + bridge ranges)
    POST /api/avatar/look/preview | /clear         live preview while editing (not kept)
    GET  /api/avatar/looks                         saved looks + the default look per chat model
    POST /api/avatar/looks                         save {name, values}; .../{name}/apply | rename | duplicate
    DELETE /api/avatar/looks/{name}; POST /api/avatar/looks/default {chat_model, name}
    GET  /api/avatar/looks/{name}/export; POST /api/avatar/looks/import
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
from fastapi.responses import FileResponse, Response, StreamingResponse

from lucy.server import api as _api
from lucy.server import avatar_control as _ac
from lucy.server.avatar_control import avatar

router = APIRouter()

PREFIX = _ac.PREFIX


# ---------------------------------------------------------------------------------------------- control API
def _chat_model_id() -> str | None:
    try:
        return _api.llm.active["id"]
    except Exception:                                         # noqa: BLE001
        return None


@router.post("/api/avatar/start")
async def avatar_start(_=Depends(_api.verify_api_key)):
    out = await asyncio.to_thread(avatar.start)
    if isinstance(out, dict) and out.get("running", out.get("ok")):
        await _ac.apply_default_look(_chat_model_id(), force=True)     # V5 C: the active chat model's look
        await _ac.refresh_expression_names()                           # V5 C: the tool names her real toggles
    return out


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


# ---------------------------------------------------------------------------------------------- looks (V5 C)
async def _body(request: Request) -> dict:
    try:
        b = await request.json()
    except ValueError:
        b = None
    if not isinstance(b, dict):
        raise HTTPException(status_code=422, detail="send a JSON object")
    return b


def _look_error(e: Exception):
    from lucy.avatar_look import LookError
    if isinstance(e, LookError):
        raise HTTPException(status_code=400, detail=str(e))
    raise e


@router.get("/api/avatar/models")
async def avatar_models(_=Depends(_api.verify_api_key)):
    """V5 C: the model folders under lucy_avatar\\models and which one is loaded."""
    cur = _ac.find_model()
    return {"models": [{**m, "loaded": cur is not None and m["path"] == str(cur)} for m in _ac.list_models()]}


@router.post("/api/avatar/model")
async def avatar_model_pick(request: Request, _=Depends(_api.verify_api_key)):
    """{path}: load another model folder (remembered for the next start). Its own looks apply to it."""
    b = await _body(request)
    try:
        p = _ac.choose_model(str(b.get("path") or ""))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if avatar.running():
        r = await avatar.call("POST", "/api/model/load", {"path": str(p)})
        await _ac.refresh_expression_names()
        _ac._applied_for.update(chat_model=None, look=None)
        await _ac.apply_default_look(_chat_model_id(), force=True)
        return {"ok": bool(r.get("ok", True)), "model": p.name, "bridge": r}
    return {"ok": True, "model": p.name}


@router.get("/api/avatar/look/options")
async def look_options(_=Depends(_api.verify_api_key)):
    """The customiser's sections / groups / controls for the loaded Live2D model."""
    from lucy import avatar_look as L
    if not avatar.running():
        raise HTTPException(status_code=503, detail="Lucy Avatar is not running: open it first")
    model = _ac.find_model()
    cdi = L.cdi3_path(model) if model else None
    if not cdi:
        raise HTTPException(status_code=404, detail="This model has no .cdi3.json (no named options to edit)")
    from lucy import avatar_wardrobe as W
    parts = await asyncio.to_thread(L.read_parts, cdi)
    opts = L.options(await asyncio.to_thread(L.read_cdi3, cdi), await _ac.bridge_params())
    rows = _ac.wardrobe().rows(model.name)
    scan = done = 0
    for sec in opts["sections"]:                  # round 4: every setting that swaps items = a row of item cards
        for g in sec["groups"]:
            for c in g["controls"]:
                if not W.scannable(c):
                    continue
                scan += 1
                c["scan"] = True
                c["item"] = W.item_name(c["name"])
                row = rows.get(c["id"])
                if row is None or "swaps" not in row:            # never scanned, or by round 3 (every whole number)
                    continue
                done += 1
                if row["swaps"] and len(row.get("options", [])) >= 2 and not W.HIDE_SETTING.search(c["name"]):
                    c["meshes"] = row.get("meshes", [])
                    c["options"] = [{"value": o["value"], "empty": bool(o.get("empty")),
                                     "picture": (f"/api/avatar/wardrobe/picture/{o['file']}" if o.get("file") else None)}
                                    for o in row.get("options", [])]
    current = {}
    if _ac._applied_for.get("look"):
        try:
            current = _ac.looks_store().get(_ac._applied_for["look"]).get("tints", {})
        except Exception:                                     # noqa: BLE001
            current = {}
    W.combine_exclusive(opts)                     # round 5: Demon A/B/C, Head Wing A-E -> one row each
    return {"model": model.name, "tints": current, "skin_parts": W.skin_parts(parts),
            "wardrobe": {"scan": scan, "done": done, "ready": scan > 0 and done >= scan}, **opts}


@router.post("/api/avatar/look/preview")
async def look_preview(request: Request, _=Depends(_api.verify_api_key)):
    """{values}: shown right away, not kept (Save makes it a look)."""
    b = await _body(request)
    vals = {k: float(v) for k, v in (b.get("values") or {}).items()
            if isinstance(k, str) and isinstance(v, (int, float))}
    if not vals:
        raise HTTPException(status_code=422, detail="values is empty")
    return await avatar.call("POST", "/api/parameters", {"values": vals, "weight": 1.0, "fade_ms": 120,
                                                        "duration_ms": 0, "persist": False})


@router.post("/api/avatar/look/tint")
async def look_tint(request: Request, _=Depends(_api.verify_api_key)):
    """{parts: [part ids], rgb: [r, g, b] (0..1) | null}: colour one clothing piece now (Save keeps it in the look)."""
    b = await _body(request)
    meshes = [m for m in (b.get("meshes") or []) if isinstance(m, str)][:2000]
    parts = [p for p in (b.get("parts") or []) if isinstance(p, str)][:40]
    if not meshes and not parts:
        raise HTTPException(status_code=422, detail="meshes (or parts) is empty")
    rgb = b.get("rgb")
    body = {"meshes": meshes or [f"part:{p}" for p in parts]}
    if isinstance(rgb, (list, tuple)) and len(rgb) == 3:
        body.update(r=float(rgb[0]), g=float(rgb[1]), b=float(rgb[2]), a=1.0)
    else:
        body["reset"] = True
    return await avatar.call("POST", "/api/tint", body)


@router.post("/api/avatar/wardrobe/row")
async def wardrobe_row(request: Request, _=Depends(_api.verify_api_key)):
    """{param, meshes, options: [{value, empty} | {value, thumb: data:image/png;base64,...}]}: one picker's item
    pictures and exact colour target, worked out by the avatar renderer in the page (V5 C round 3)."""
    b = await _body(request)
    model = _ac.find_model()
    if not model:
        raise HTTPException(status_code=404, detail="no avatar model")
    try:
        row = await asyncio.to_thread(_ac.wardrobe().save_row, model.name, b.get("param"), b.get("meshes"), b.get("options"),
                                      b.get("swaps", True) is not False, b.get("debug"))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"ok": True, "options": len(row["options"]), "meshes": len(row["meshes"])}


@router.get("/api/avatar/wardrobe/picture/{name}")
async def wardrobe_picture(name: str, _=Depends(_api.verify_api_key)):
    model = _ac.find_model()
    f = _ac.wardrobe().picture(model.name, name) if model else None
    if not f:
        raise HTTPException(status_code=404, detail="no such picture")
    return FileResponse(str(f), media_type="image/png", headers={"Cache-Control": "private, max-age=86400"})


@router.post("/api/avatar/wardrobe/clear")
async def wardrobe_clear(_=Depends(_api.verify_api_key)):
    """Forget the item pictures (they are made again from the model)."""
    model = _ac.find_model()
    return {"ok": True, "removed": _ac.wardrobe().clear(model.name) if model else 0}


@router.post("/api/avatar/looks/rewear")
async def looks_rewear(_=Depends(_api.verify_api_key)):
    """Back to the look she wears (drops a preview's parameters AND clothing colours)."""
    name = _ac._applied_for.get("look")
    return await _ac.apply_look(name) if name else await _ac.apply_look(None, {})


@router.post("/api/avatar/look/preview/clear")
async def look_preview_clear(_=Depends(_api.verify_api_key)):
    """Drop the preview: back to the persisted look."""
    return await avatar.call("POST", "/api/parameters/clear", {"persisted": False, "fade_ms": 200})


@router.get("/api/avatar/looks")
async def looks_list(_=Depends(_api.verify_api_key)):
    st = _ac.looks_store()
    models = []
    try:
        models = [{"id": m["id"], "label": m.get("label", m["id"])} for m in _api.llm.models.values()]
    except Exception:                                         # noqa: BLE001
        pass
    return {"looks": st.list(), "defaults": st.defaults(), "chat_models": models, "active_chat_model": _chat_model_id(),
            "current": _ac._applied_for.get("look")}


@router.post("/api/avatar/looks")
async def looks_save(request: Request, _=Depends(_api.verify_api_key)):
    """{name, values, apply?}: save the editor's values as a named look (only real changes are kept)."""
    from lucy.avatar_look import look_values
    b = await _body(request)
    model = _ac.find_model()
    try:
        vals = look_values(b.get("values") or {}, await _ac.bridge_params())
        d = _ac.looks_store().save(b.get("name"), model.name if model else "", vals, b.get("tints"))
    except Exception as e:                                    # noqa: BLE001
        _look_error(e)
    if b.get("apply", True):
        await _ac.apply_look(d["name"])
    return {"ok": True, "look": {"name": d["name"], "count": len(d["values"])}}


@router.post("/api/avatar/looks/default")
async def looks_default(request: Request, _=Depends(_api.verify_api_key)):
    """{chat_model, name|null}: the look that chat model starts with."""
    b = await _body(request)
    try:
        d = _ac.looks_store().set_default(b.get("chat_model"), b.get("name") or None)
    except Exception as e:                                    # noqa: BLE001
        _look_error(e)
    if b.get("chat_model") == _chat_model_id():
        await _ac.apply_default_look(_chat_model_id(), force=True)
    return {"ok": True, "defaults": d}


@router.post("/api/avatar/looks/import")
async def looks_import(request: Request, _=Depends(_api.verify_api_key)):
    b = await _body(request)
    try:
        d = _ac.looks_store().import_look(b.get("look") if isinstance(b.get("look"), dict) else b, b.get("name"))
    except Exception as e:                                    # noqa: BLE001
        _look_error(e)
    return {"ok": True, "look": {"name": d["name"], "count": len(d["values"])}}


@router.post("/api/avatar/looks/wear-default")
async def looks_wear_default(request: Request, _=Depends(_api.verify_api_key)):
    """The page calls this once the model is on screen: wear the loaded chat model's default look (V5 C fix: applying
    it at start came too early, before the model was loaded). {"quiet": true} (V6 D1): the renderer already wears it
    from its first frame (preload): only store it in the bridge, no visible change."""
    try:                                                      # no body (older pages) = the normal way
        b = await request.json()
    except ValueError:
        b = None
    quiet = bool(b.get("quiet")) if isinstance(b, dict) else False
    out = await _ac.apply_default_look(_chat_model_id(), force=True, quiet=quiet)
    return out or {"ok": True, "look": None}


@router.get("/api/avatar/look-preload")
async def look_preload(_=Depends(_api.verify_api_key)):
    """V6 D1: the default look of the loaded chat model as the renderer puts it on before her first frame."""
    return _ac.preload_default_look(_chat_model_id())


@router.post("/api/avatar/timeline")
async def avatar_timeline(request: Request, _=Depends(_api.verify_api_key)):
    """V6 D0: when each step of opening Video happened (the page's and the renderer's marks, epoch ms)."""
    from lucy import paths as _p
    b = await _body(request)
    return {"ok": True, "row": _ac.save_timeline(b.get("marks") or {}, _p.RUNTIME / "logs" / "avatar_timeline.jsonl")}


@router.post("/api/avatar/looks/base")
async def looks_base(_=Depends(_api.verify_api_key)):
    """Back to the model as its artist made it (no look)."""
    return await _ac.apply_look(None, {})


@router.post("/api/avatar/looks/{name}/apply")
async def looks_apply(name: str, _=Depends(_api.verify_api_key)):
    try:
        return await _ac.apply_look(name)
    except Exception as e:                                    # noqa: BLE001
        _look_error(e)


@router.get("/api/avatar/looks/{name}")
async def looks_get(name: str, _=Depends(_api.verify_api_key)):
    try:
        return _ac.looks_store().get(name)
    except Exception as e:                                    # noqa: BLE001
        _look_error(e)


@router.get("/api/avatar/looks/{name}/export")
async def looks_export(name: str, _=Depends(_api.verify_api_key)):
    import json as _json
    try:
        d = _ac.looks_store().get(name)
    except Exception as e:                                    # noqa: BLE001
        _look_error(e)
    safe = "".join(ch if ch.isalnum() or ch in "-_ " else "_" for ch in d["name"]).strip() or "look"
    return Response(_json.dumps(d, indent=1), media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="lucy-look-{safe}.json"'})


@router.post("/api/avatar/looks/{name}/rename")
async def looks_rename(name: str, request: Request, _=Depends(_api.verify_api_key)):
    b = await _body(request)
    try:
        d = _ac.looks_store().rename(name, b.get("to"))
    except Exception as e:                                    # noqa: BLE001
        _look_error(e)
    return {"ok": True, "look": {"name": d["name"]}}


@router.post("/api/avatar/looks/{name}/duplicate")
async def looks_duplicate(name: str, request: Request, _=Depends(_api.verify_api_key)):
    b = await _body(request)
    try:
        d = _ac.looks_store().duplicate(name, b.get("to"))
    except Exception as e:                                    # noqa: BLE001
        _look_error(e)
    return {"ok": True, "look": {"name": d["name"]}}


@router.delete("/api/avatar/looks/{name}")
async def looks_delete(name: str, _=Depends(_api.verify_api_key)):
    try:
        _ac.looks_store().delete(name)
    except Exception as e:                                    # noqa: BLE001
        _look_error(e)
    return {"ok": True}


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
