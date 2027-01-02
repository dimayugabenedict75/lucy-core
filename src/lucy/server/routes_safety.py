"""Safety layer routes: status, approvals, mode, seal, pause, broker, backups, audit (plan item C1: moved out of
api.py unchanged). These routes are for the USER (the UI); the agent has no tool that calls them, its shell gets no
API key, and any shell command mentioning them always asks first.

api.py imports this module after verify_api_key and _require_pin exist, and includes `router`. Everything shared is
looked up as `_api.<name>` at call time, so tests that patch api.<name> keep working.
"""
from __future__ import annotations

import asyncio
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request

from lucy import safety as _safety
from lucy.server import api as _api      # import lucy.server.api first (it includes this router), never this module alone
from lucy.server import netguard as _netguard
from lucy.server import phone_cards as _phone_cards
from lucy.server import tool_rules as _tool_rules
import json as _json

router = APIRouter()
_phone_cards.install()


@router.get("/api/safety/status")
async def safety_status(session_id: Optional[str] = None, _ = Depends(_api.verify_api_key)):
    """Mode, pause flag, halted reason, pending approvals (for this chat), config problems, pin_required."""
    st = _safety.get().status(session_id)
    if isinstance(st, dict):
        st = {**st, "pin_required": _netguard.pin_is_set()}
    return st


@router.post("/api/safety/approvals/{approval_id}")
async def safety_approve(approval_id: str, request: Request, _ = Depends(_api.verify_api_key)):
    """{decision: approve | deny | always}. Resumes the waiting agent turn. Approve/always need the PIN if one is set."""
    body = await request.json()
    if str(body.get("decision", "")) in ("approve", "always"):
        await _api._require_pin(request)
    try:
        ok = _safety.get().broker.resolve(approval_id, str(body.get("decision", "")), body.get("session_id"))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if not ok:
        raise HTTPException(status_code=404, detail="no such pending approval (already answered, timed out or stopped)")
    return {"ok": True}


@router.get("/api/safety/phone/{approval_id}")
async def phone_card(approval_id: str, request: Request, _ = Depends(_api.verify_api_key)):
    """V9 O: what the phone's notification shows. Needs the sign-in and the card's token."""
    payload = _phone_cards.payload_for(approval_id, request.headers.get("x-card-token"))
    if payload is None:
        raise HTTPException(status_code=404, detail="no such card (answered, expired or stopped)")
    text, complete = _phone_cards.card_text(payload)
    return {"text": text, "complete": complete, "pin_required": _netguard.pin_is_set(),
            "seconds": int(_safety.get().cfg.approval_timeout_s)}


@router.post("/api/safety/phone/{approval_id}")
async def phone_answer(approval_id: str, request: Request, _ = Depends(_api.verify_api_key)):
    """V9 O: {decision: approve | deny} from the notification. Never "always"."""
    decision = str((await request.json()).get("decision", ""))
    if decision not in ("approve", "deny"):
        raise HTTPException(status_code=400, detail="decision must be approve or deny")
    if decision == "approve":
        await _api._require_pin(request)
    payload = _phone_cards.payload_for(approval_id, request.headers.get("x-card-token"))
    if payload is not None and decision == "approve" and not _phone_cards.card_text(payload)[1]:
        raise HTTPException(status_code=409, detail="too long to approve from a notification; open Lucy")
    if payload is None or not _safety.get().broker.resolve(approval_id, decision):
        raise HTTPException(status_code=404, detail="no such card (answered, expired or stopped)")
    return {"ok": True}


@router.post("/api/safety/mode")
async def safety_mode(request: Request, _ = Depends(_api.verify_api_key)):
    await _api._require_pin(request)
    body = await request.json()
    try:
        _safety.get().set_mode(str(body.get("mode", "")), by="user (settings)")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except PermissionError as e:
        raise HTTPException(status_code=409, detail=str(e))
    return _safety.get().status(body.get("session_id"))


@router.get("/api/safety/seal")
async def safety_seal_pending(_ = Depends(_api.verify_api_key)):
    """Safety files that differ from the lock = what the Seal button would accept (same list as `seal.bat status`)."""
    c = _safety.get().constitution
    diff = c.diff() if c.lock.exists() else ["constitution.lock is missing or unreadable"]
    return {"pending": diff, "needs_restart": any(d.split(":", 1)[0].endswith(".py") for d in diff)}


@router.post("/api/safety/seal")
async def safety_seal(request: Request, _ = Depends(_api.verify_api_key)):
    """{confirm: "SEAL"}. User accepts changes THEY made to the safety files (same as `seal.bat`). A shell command that
    mentions /api/safety always raises an approval card (policy.SAFETY_MARKERS), so the agent cannot call this quietly."""
    await _api._require_pin(request)
    body = await request.json()
    if str(body.get("confirm", "")).strip() != "SEAL":
        raise HTTPException(status_code=400, detail='type SEAL to confirm')
    layer = _safety.get()
    c = layer.constitution
    diff = c.diff() if c.lock.exists() else ["constitution.lock is missing or unreadable"]
    if not diff:
        return {"ok": True, "sealed": False, "pending": [], "needs_restart": False}
    c.seal(by="user (settings)")
    layer.audit.write(event="seal", by="user (settings)", files=diff)
    return {"ok": True, "sealed": True, "pending": [],
            "needs_restart": any(d.split(":", 1)[0].endswith(".py") for d in diff), "files": diff}


@router.post("/api/safety/pause")
async def safety_pause(request: Request, _ = Depends(_api.verify_api_key)):
    """{paused: bool, kill_jobs: bool=true}. Paused = no tool runs anywhere (chat, background tasks, proactive)."""
    body = await request.json()
    paused = bool(body.get("paused", True))
    if not paused:                                      # pausing is always allowed; resuming needs the PIN
        await _api._require_pin(request)
    _safety.get().set_paused(paused, by="user (settings)")
    killed = 0
    if paused and body.get("kill_jobs", True):
        from lucy.tools import jobs as _jobs
        for j in _jobs.default.all():
            if j.running:
                j.kill()
                killed += 1
        try:                                                # P5: also stop the elevated admin helper (restarts on demand)
            from lucy.tools import _pc
            if _pc._client is not None:
                _pc.get_client().stop()
        except Exception:                                   # noqa: BLE001
            pass
    return {**_safety.get().status(body.get("session_id")), "killed_jobs": killed}


@router.get("/api/safety/broker")
async def safety_broker(_ = Depends(_api.verify_api_key)):
    """P5: whether the elevated admin helper is running right now (it starts on demand and exits when idle)."""
    try:
        from lucy.tools import _pc
        if _pc._client is None:
            return {"running": False, "started": False}
        return {"started": True, **_pc.get_client().status()}
    except Exception as e:                                   # noqa: BLE001
        return {"running": False, "error": str(e)}


@router.get("/api/safety/backups")
async def safety_backups(limit: int = 30, _ = Depends(_api.verify_api_key)):
    return {"backups": _safety.get().backups.list(limit=max(1, min(limit, 200)))}


@router.post("/api/safety/backups/{backup_id}/restore")
async def safety_restore(backup_id: str, request: Request, _ = Depends(_api.verify_api_key)):
    await _api._require_pin(request)
    msg = await asyncio.to_thread(_safety.get().backups.restore, backup_id, session=None, by="user (settings)")
    _safety.get().audit.write(event="restore", by="user (settings)", backup_id=backup_id, result=msg[:200])
    return {"ok": not msg.startswith(("Error", "Refused")), "message": msg}


@router.get("/api/safety/audit")
async def safety_audit(n: int = 50, q: str = "", event: str = "", _ = Depends(_api.verify_api_key)):
    """D4: the newest audit entries (n up to 2000), optionally only those whose text contains q and/or whose event is
    `event`; plus the hash-chain check (an edited or deleted line breaks the chain)."""
    from lucy.safety import audit as _audit_mod
    layer = _safety.get()

    def build():
        rows = layer.audit.tail(5000 if (q or event) else max(1, min(n, 2000)))
        kind = lambda r: str(r.get("event") or ("tool_call" if r.get("tool") else ""))   # noqa: E731
        if event:
            rows = [r for r in rows if kind(r) == event]
        if q:
            needle = q.lower()
            rows = [r for r in rows if needle in _json.dumps(r, ensure_ascii=False).lower()]
        rows = rows[-max(1, min(n, 2000)):]
        events = sorted({kind(r) for r in layer.audit.tail(2000)} - {""})
        return {"entries": rows, "events": events, "chain": _audit_mod.verify(layer.audit.path)}
    return await asyncio.to_thread(build)


@router.get("/api/safety/audit/export")
async def safety_audit_export(_ = Depends(_api.verify_api_key)):
    """D4: the whole audit log as a download (JSON lines, exactly as stored, so the hash chain can be checked)."""
    from fastapi.responses import Response
    layer = _safety.get()
    try:
        body = await asyncio.to_thread(layer.audit.path.read_bytes)
    except OSError:
        body = b""
    return Response(content=body, media_type="application/x-ndjson",
                    headers={"Content-Disposition": 'attachment; filename="lucy-audit.jsonl"'})


# --- D3: per-tool rules (Settings > Safety > Tools) ------------------------------------------------------------
@router.get("/api/safety/tools")
async def safety_tools(_ = Depends(_api.verify_api_key)):
    """Every built-in and self-written tool: its built-in tier, your rule (auto | ask | deny | default) and how it
    has done since Lucy started (calls, success rate)."""
    from lucy.server import usage_stats as _usage
    from lucy.tools import registry as _reg
    layer = _safety.get()
    layer._reload()
    overrides = dict(layer.cfg.tool_overrides)
    usage = {t["tool"]: t for t in (_usage.STATS.summary(top=1000).get("tools") or [])}
    rows = []
    for spec in sorted(_reg.default.all_specs(), key=lambda s: s.name):
        u = usage.get(spec.name, {})
        rows.append({"name": spec.name, "label": spec.label if isinstance(spec.label, str) else "",
                     "tier": spec.tier if isinstance(spec.tier, str) else "varies",
                     "rule": overrides.get(spec.name, "default"), "calls": u.get("calls", 0),
                     "success_rate": u.get("success_rate"), "last_error": u.get("last_error", "")})
    return {"tools": rows, "rules": list(_tool_rules.RULES)}


@router.post("/api/safety/tools")
async def safety_tool_rule(request: Request, _ = Depends(_api.verify_api_key)):
    """{tool, rule}: set one tool's rule in .core/permissions.yaml and re-seal that file (approval PIN)."""
    await _api._require_pin(request)
    body = await request.json()
    tool, rule = str(body.get("tool", "")), str(body.get("rule", ""))
    if rule not in _tool_rules.RULES or not _tool_rules.valid_name(tool):
        raise HTTPException(status_code=400, detail=f"rule must be one of {_tool_rules.RULES}")
    layer = _safety.get()
    if layer.enforce and not layer.constitution.recheck():
        raise HTTPException(status_code=409, detail="the safety files have unsealed changes; seal or restore them first")
    try:
        _tool_rules.write_rule(layer.config_path, tool, rule)
    except (ValueError, OSError) as e:
        raise HTTPException(status_code=400, detail=str(e))
    layer.constitution.seal(only=[layer.config_path], by="user (settings: tool rule)")
    layer._reload(force=True)
    layer.audit.write(event="tool_rule", tool=tool, rule=rule, by="user (settings)")
    return {"ok": True, "tool": tool, "rule": rule}
