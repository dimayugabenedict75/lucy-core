"""MCP servers, persona (reflection, changelog, revert), self-development (proposals, tools, rollback, trace mining).

Moved out of api.py unchanged (plan item C1). api.py imports this module near its end and includes `router`;
shared names are looked up as `_api.<name>` at call time, so tests that patch api.<name> keep working, and
api.py re-exports every route function under its old name. Import lucy.server.api first, never this module alone.
"""
from fastapi import Depends
from fastapi import HTTPException
from fastapi import Request
import asyncio
import os

from fastapi import APIRouter

from lucy.server import api as _api

router = APIRouter()


@router.get("/api/mcp/status")
async def mcp_status(_ = Depends(_api.verify_api_key)):
    return _api._mcp.get().status()


@router.post("/api/mcp/{key}/enabled")
async def mcp_enabled(key: str, request: Request, _ = Depends(_api.verify_api_key)):
    """{enabled: bool}. Switching on reads the tool list in the background when it is not cached yet."""
    body = await request.json()
    m, on = _api._mcp.get(), bool(body.get("enabled", True))
    try:
        m.set_enabled(key, on)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"no MCP server called {key}")
    if on and key not in m._raw_tools:
        asyncio.get_running_loop().run_in_executor(None, m._safe_refresh, key)
    return m.status()


@router.post("/api/mcp/{key}/refresh")
async def mcp_refresh(key: str, _ = Depends(_api.verify_api_key)):
    """Start the server (if needed) and re-read its tool list now."""
    m = _api._mcp.get()
    if key not in m.servers:
        raise HTTPException(status_code=404, detail=f"no MCP server called {key}")
    try:
        await asyncio.to_thread(m.refresh, key)
    except _api._mcp.McpError as e:
        raise HTTPException(status_code=502, detail=str(e))
    return m.status()


@router.post("/api/mcp/{key}/stop")
async def mcp_stop(key: str, _ = Depends(_api.verify_api_key)):
    await asyncio.to_thread(_api._mcp.get().stop, key)
    return _api._mcp.get().status()


@router.get("/api/persona")
async def persona_status(_ = Depends(_api.verify_api_key)):
    """SELF sections + size/limits, the reflection job's state, how many memories are flagged as conflicting."""
    st = await asyncio.to_thread(_api._persona_mod.get_store().stats)
    state = _api._reflector.state() if _api._reflector else {}
    st["reflection"] = {"enabled": os.environ.get("LUCY_REFLECT", "1") != "0", "running": bool(_api._reflector and _api._reflector.running),
                        "last_run": state.get("last_run_ts"), "last_reason": state.get("last_reason"),
                        "last_status": state.get("last_status"), "last_summary": state.get("last_summary")}
    st["flagged_memories"] = len(_api._memory_manager.flagged())
    st["core_chars"] = len(_api._persona.core())
    return st


@router.get("/api/persona/changelog")
async def persona_changelog(limit: int = 40, _ = Depends(_api.verify_api_key)):
    return {"entries": await asyncio.to_thread(_api._persona_mod.get_store().changelog, limit)}


@router.post("/api/persona/revert")
async def persona_revert(request: Request, _ = Depends(_api.verify_api_key)):
    """{id}: undo one logged SELF change (the user's button; the agent has no tool for this)."""
    body = await request.json()
    try:
        entry_id = int(body.get("id"))
    except (TypeError, ValueError, AttributeError):
        raise HTTPException(status_code=400, detail="give the change number as id")
    try:                                                   # (SelfError is a ValueError: it must not share the clause above)
        entry = await asyncio.to_thread(_api._persona_mod.get_store().revert, entry_id)
    except _api._persona_mod.SelfError as e:
        raise HTTPException(status_code=409, detail=str(e))
    return {"status": "reverted", "entry": {k: v for k, v in entry.items() if k not in ("before_text", "after_text")}}


@router.post("/api/persona/reflect")
async def persona_reflect(_ = Depends(_api.verify_api_key)):
    """Run the reflection now (needs the model running). Returns what changed; the daily note gets it too."""
    if _api._reflector is None:
        raise HTTPException(status_code=503, detail="reflection is not available")
    res = await _api._reflector.run_once(reason="manual", force=True)
    return res


@router.get("/api/persona/dream")
async def dream_status(_ = Depends(_api.verify_api_key)):
    """V9 K: the oldest suggestion waiting for him, and how many there are."""
    waiting = _api._reflector.pending() if _api._reflector else []
    return {"pending": len(waiting), "next": waiting[0] if waiting else None}


@router.post("/api/persona/dream/{number}")
async def dream_decide(number: int, request: Request, _ = Depends(_api.verify_api_key)):
    """{decision: approve | decline}. Only he can answer: she has no tool for this."""
    body = await request.json()
    decision = str(body.get("decision", "")) if isinstance(body, dict) else ""
    if decision not in ("approve", "decline"):
        raise HTTPException(status_code=400, detail="decision must be approve or decline")
    if _api._reflector is None:
        raise HTTPException(status_code=503, detail="not available")
    res = _api._reflector.decide(number, decision)
    if res["status"] == "gone":
        raise HTTPException(status_code=404, detail="already answered")
    if res["status"] == "error":
        raise HTTPException(status_code=409, detail=res["why"])
    return res


@router.get("/api/persona/notes")
async def persona_notes(days: int = 7, _ = Depends(_api.verify_api_key)):
    return {"notes": _api._reflector.notes(days) if _api._reflector else []}


@router.get("/api/selfdev/status")
async def selfdev_status(_ = Depends(_api.verify_api_key)):
    lb, ut, mn = _api._selfdev.get_lane_b(), _api._selfdev.get_tools(), _api._selfdev.get_miner()
    return {"root": str(_api._paths.ROOT), "canary": os.environ.get("LUCY_CANARY") == "1",
            "tools": await asyncio.to_thread(ut.list), "proposals": await asyncio.to_thread(lb.list),
            "releases": await asyncio.to_thread(lb.releases), "ideas": await asyncio.to_thread(mn.load)}


@router.get("/api/selfdev/proposals/{pid}")
async def selfdev_proposal(pid: str, _ = Depends(_api.verify_api_key)):
    try:
        rec = await asyncio.to_thread(_api._selfdev.get_lane_b().get, pid)
    except _api._LaneBError as e:
        raise HTTPException(status_code=404, detail=str(e))
    rec.pop("base", None)
    return rec


@router.post("/api/selfdev/proposals/{pid}/{action}")
async def selfdev_decide(pid: str, action: str, _ = Depends(_api.verify_api_key)):
    lb = _api._selfdev.get_lane_b()
    try:
        if action == "approve":
            rec = await asyncio.to_thread(lb.approve, pid, "user")
        elif action == "reject":
            rec = await asyncio.to_thread(lb.discard, pid, "user")
        else:
            raise HTTPException(status_code=400, detail="action must be approve or reject")
    except _api._LaneBError as e:
        raise HTTPException(status_code=409, detail=str(e))
    _api._safety.get().audit.write(event="lane_b_" + action, by="user", proposal=pid, release=rec.get("release"))
    rec.pop("base", None)
    rec.pop("diff", None)
    return rec


@router.post("/api/selfdev/rollback")
async def selfdev_rollback(request: Request, _ = Depends(_api.verify_api_key)):
    rid = (await _api._json_body(request)).get("id") or None
    try:
        m = await asyncio.to_thread(_api._selfdev.get_lane_b().rollback, rid, "user")
    except _api._LaneBError as e:
        raise HTTPException(status_code=409, detail=str(e))
    _api._safety.get().audit.write(event="lane_b_rollback", by="user", release=m.get("id"))
    return m


@router.post("/api/selfdev/tools/{name}/{action}")
async def selfdev_tool(name: str, action: str, request: Request, _ = Depends(_api.verify_api_key)):
    ut = _api._selfdev.get_tools()
    body = await _api._json_body(request)
    try:
        if action == "enable":
            t = await asyncio.to_thread(ut.enable, name)
        elif action == "disable":
            t = await asyncio.to_thread(ut.disable, name, "switched off by the user", "user")
        elif action == "tier":
            t = await asyncio.to_thread(ut.set_tier, name, str(body.get("tier") or ""))
        elif action == "revert":
            t = await asyncio.to_thread(ut.revert, name)
        elif action == "delete":
            await asyncio.to_thread(ut.delete, name)
            t = {"name": name, "deleted": True}
        else:
            raise HTTPException(status_code=400, detail="action must be enable, disable, tier, revert or delete")
    except _api._UserToolError as e:
        raise HTTPException(status_code=409, detail=str(e))
    _api._safety.get().audit.write(event="user_tool_" + action, by="user", tool=name, tier=body.get("tier"))
    return {k: v for k, v in t.items() if k != "history"}


@router.get("/api/selfdev/log")
async def selfdev_log(limit: int = 60, _ = Depends(_api.verify_api_key)):
    return {"entries": await asyncio.to_thread(_api._selfdev.get_tools().log, limit)}


@router.post("/api/selfdev/mine")
async def selfdev_mine(_ = Depends(_api.verify_api_key)):
    return await asyncio.to_thread(_api._selfdev.get_miner().run, "manual")
