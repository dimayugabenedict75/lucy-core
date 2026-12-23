"""V8 H: "Show her". One camera frame to the vision model, never saved.

  POST /api/vision/glance   {"image": "data:image/jpeg;base64,...", "question": "optional"}  ->  {"reply": "...", "saved": false}

Needs the key or a signed-in browser. The picture is held in memory for this one request: it is not written to a file, the
Library, a chat or the logs (src/lucy/glance.py has no such access; tests/test_glance.py checks it). Nothing here is a model tool:
the model can not look through the camera by itself, only the Settings button sends a frame.
Import lucy.server.api first, never this module alone (same rule as the other routes_* modules).
"""
import asyncio
import re

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request

from lucy import glance as _glance
from lucy.server import api as _api

router = APIRouter()
_busy = asyncio.Lock()
_LONG_BASE64 = re.compile(r"[A-Za-z0-9+/=]{60,}")


async def _ask_model(messages: list) -> dict:
    """One plain request to the loaded model (no tools, no stream). Returns {"ok", "text", "why"}."""
    from lucy.server import speed_probe as _speed
    payload = {"model": _api.llm.model_name, "messages": messages, "temperature": _api.llm.temperature,
               "max_tokens": 500, "stream": False, **_api.llm.request_extras()}
    _speed.side_call("glance")                       # it may push the chat out of llama's cache, like a chat title does
    try:
        async with httpx.AsyncClient(timeout=120.0) as client:
            resp = await client.post(f"{_api.llm.api_url}/chat/completions", json=payload)
    except httpx.HTTPError as e:
        return {"ok": False, "text": "", "why": f"Lucy's model did not answer ({type(e).__name__})."}
    if resp.status_code != 200:
        # llama-server answers 500 with a short reason when the model has no image part loaded; never echo the request
        body = _LONG_BASE64.sub("...", resp.text or "")[:200].replace("\n", " ")        # an error body must never carry the picture back
        hint = " The model may have been started without its image part (mmproj)." if resp.status_code in (400, 500) else ""
        return {"ok": False, "text": "", "why": f"The model could not read the picture (HTTP {resp.status_code}).{hint} {body}".strip()}
    text = _glance.reply_text(resp.json())
    if not text:
        return {"ok": False, "text": "", "why": "The model answered with nothing. Try again."}
    return {"ok": True, "text": text, "why": ""}


@router.post("/api/vision/glance")
async def vision_glance(request: Request, _: bool = Depends(_api.verify_api_key)):
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > _glance.MAX_DATA_URL_CHARS + 2000:
        raise HTTPException(status_code=413, detail="The picture is too big. Camera frames are scaled down before they are sent; try again.")
    try:
        body = await request.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise HTTPException(status_code=422, detail='Send {"image": "data:image/jpeg;base64,...", "question": "..."}')
    try:
        data_url = _glance.check_image(body.get("image"))
    except _glance.BadImage as e:
        raise HTTPException(status_code=422, detail=str(e)) from None
    question = _glance.clean_question(body.get("question"))
    if _busy.locked():
        raise HTTPException(status_code=409, detail="Lucy is already looking at a picture. Wait for her answer.")
    async with _busy:
        try:
            await _api.llm.wake()
        except Exception:                                            # noqa: BLE001
            raise HTTPException(status_code=503, detail="Lucy's model is not running. Start it from the header, then try again.") from None
        messages = _glance.build_messages(_api._persona_text(), question, data_url)
        data_url = None                                              # the only other copy is inside `messages`
        result = await _ask_model(messages)
        messages = None
    _api.logger.info("glance: one frame answered" if result["ok"] else "glance: one frame failed")      # never the picture
    if not result["ok"]:
        raise HTTPException(status_code=502, detail=result["why"])
    return {"reply": result["text"], "saved": False}
