"""Memory routes: list, view all, edit, archive/unarchive, explain recall, delete, "Save to memory? Yes", and semantic
search over past chats and files (plan item C1: moved out of api.py unchanged).

api.py imports this module after verify_api_key exists and includes `router`. Everything shared is looked up as
`_api.<name>` at call time (`_api._memory_manager`, `_api._semantic`, `_api._SECRET_RE`, `_api.logger`), so tests that
patch api.<name> keep working. Import lucy.server.api first, never this module alone (circular).
"""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from lucy.server import api as _api

router = APIRouter()

MEMORY_SAVE_MAX_CHARS = 2000


class MemorySaveRequest(BaseModel):
    fact: str
    session: str | None = None


@router.post("/api/memory/save")
async def save_memory(req: MemorySaveRequest, _ = Depends(_api.verify_api_key)):
    """Save a fact the user confirmed with "Save to memory? Yes" (renderMemoryPrompt in chat.js).

    POST with the API key only: the old GET link had no auth, so any web page (or a link in a reply)
    could write into Lucy's memory. Secrets are refused, like the agent's remember tool.
    """
    fact = (req.fact or "").strip()
    if not fact:
        raise HTTPException(status_code=422, detail="fact is empty")
    if len(fact) > MEMORY_SAVE_MAX_CHARS:
        raise HTTPException(status_code=413, detail=f"fact is longer than {MEMORY_SAVE_MAX_CHARS} characters")
    if _api._SECRET_RE.search(fact):
        raise HTTPException(status_code=422,
                            detail="That looks like a password/token/API key. Secrets are never stored in memory.")
    try:
        await asyncio.to_thread(_api._memory_manager.save_memory, fact)
    except Exception as e:                                       # noqa: BLE001
        _api.logger.error(f"memory save failed: {e}")
        raise HTTPException(status_code=500, detail="Could not save the memory")
    return {"status": "saved", "fact": fact}

@router.get("/api/memory/all")
async def memory_all(_ = Depends(_api.verify_api_key)):
    c = _api._memory_manager.conductor
    return {"active": c.all(), "archived": c.archived(), "vectors": c.vector_status()}


@router.post("/api/memory/{memory_id}/edit")
async def memory_edit(memory_id: int, request: Request, _ = Depends(_api.verify_api_key)):
    body = await request.json()
    res = _api._memory_manager.conductor.edit(memory_id, text=body.get("text"), category=body.get("category"),
                                         importance=body.get("importance"))
    if res["status"] != "updated":
        raise HTTPException(status_code=400, detail=res.get("error", "could not edit"))
    return res


@router.post("/api/memory/{memory_id}/archive")
async def memory_archive(memory_id: int, _ = Depends(_api.verify_api_key)):
    if not _api._memory_manager.conductor.archive(memory_id):
        raise HTTPException(status_code=404, detail="Memory not found")
    return {"status": "archived", "id": memory_id}


@router.post("/api/memory/{memory_id}/unarchive")
async def memory_unarchive(memory_id: int, _ = Depends(_api.verify_api_key)):
    if not _api._memory_manager.conductor.unarchive(memory_id):
        raise HTTPException(status_code=404, detail="Archived memory not found")
    return {"status": "restored", "id": memory_id}


@router.get("/api/memory/explain")
async def memory_explain(q: str, _ = Depends(_api.verify_api_key)):
    """Why would these memories be recalled for this message? (same ranking as the prompt; changes nothing)"""
    return await asyncio.to_thread(_api._memory_manager.conductor.explain, q)


@router.get("/api/search/semantic")
async def search_semantic(q: str, limit: int = 8, kinds: str = "msg,file,image", _ = Depends(_api.verify_api_key)):
    """Past chats / library files / pictures by meaning. Empty while Stella is off or the index is still filling."""
    ks = tuple(k for k in kinds.split(",") if k in ("msg", "file", "image")) or ("msg",)
    res = await asyncio.to_thread(_api._semantic.search, q, kinds=ks, limit=max(1, min(limit, 20)))
    return {"results": res, "indexed": _api._semantic.counts(), "stella": _api._semantic.neural is not None}

@router.get("/api/search/chats")
async def search_chats(q: str, limit: int = 20, _ = Depends(_api.verify_api_key)):
    """C3: exact words in any past chat (full-text index), newest first; each hit can be opened at that message."""
    return await asyncio.to_thread(_api._search_messages, q, limit)


# --- C1 review queue + C4 health (Memory page, "Review" tab) -------------------------------------------------------
class MemoryReviewRequest(BaseModel):
    action: str                                  # accept | edit | reject | merge
    text: str | None = None
    category: str | None = None
    importance: int | None = None
    merge_into: int | None = None


@router.get("/api/memory/review")
async def memory_review_queue(_ = Depends(_api.verify_api_key)):
    """Memories Lucy saved herself that you have not looked at yet (they are already in use)."""
    items = await asyncio.to_thread(_api._memory_manager.conductor.review_queue)
    return {"items": items, "count": len(items)}


@router.post("/api/memory/{memory_id}/review")
async def memory_review(memory_id: int, req: MemoryReviewRequest, _ = Depends(_api.verify_api_key)):
    if req.text is not None and _api._SECRET_RE.search(req.text):
        raise HTTPException(status_code=422, detail="That looks like a password/token/API key. Secrets are never stored.")
    res = await asyncio.to_thread(_api._memory_manager.conductor.review, memory_id, req.action, req.text,
                                  req.category, req.importance, req.merge_into)
    if res["status"] != "ok":
        raise HTTPException(status_code=400, detail=res.get("error", "could not review"))
    return res


@router.get("/api/memory/health")
async def memory_health(_ = Depends(_api.verify_api_key)):
    """C4: what needs a look (pending reviews, conflicts, stale memories) and what tonight's tidy-up would do."""
    return await asyncio.to_thread(_api._memory_manager.conductor.health)


@router.get("/api/memory")
async def list_memories(_ = Depends(_api.verify_api_key)):
    """Everything in persistent memory (agent-written and user-confirmed)."""
    return {"memories": _api._memory_manager.list_all()}


@router.delete("/api/memory/{memory_id}")
async def delete_memory(memory_id: int, _ = Depends(_api.verify_api_key)):
    if _api._memory_manager.forget(memory_id):
        return {"status": "forgotten", "id": memory_id}
    raise HTTPException(status_code=404, detail="Memory not found")
