"""Chat routes: /api/chat (main chat, streaming, uploads, voice), /api/tts, /api/cua and /api/cli.

Moved out of api.py unchanged (plan V3 item A4, slice 3). api.py imports this module near its end and includes
`router`; shared names are looked up as `_api.<name>` at call time (tests patch api.<name>), and api.py re-exports
every route function under its old name. Import lucy.server.api first, never this module alone.
"""
from fastapi import APIRouter
from fastapi import Depends, Security
from fastapi import FastAPI, HTTPException, Request, UploadFile, File, Form
from fastapi.responses import StreamingResponse, HTMLResponse, FileResponse, JSONResponse, Response, RedirectResponse
from pathlib import Path
from typing import List, Dict, Optional, Any, Iterator, Iterable
import asyncio
import json
import os
import time

from lucy import eval_memory as _eval_mem
from lucy.memory import facts as _facts
from lucy.skills import author as _skill_author
from lucy.server import api as _api
from lucy.server import live_turns as _live
from lucy.server import speed_probe as _speed

router = APIRouter()


async def _title_after_reply(session_id: str, reply_done: asyncio.Event, timeout_s: float = 900.0) -> None:
    """V5 B8: wait until this turn's reply is finished (or gave up), then make the title."""
    try:
        await asyncio.wait_for(reply_done.wait(), timeout_s)
    except asyncio.TimeoutError:
        pass
    try:
        await _api._generate_session_title(session_id)
        _api._events.bus.publish("session_changed", session=session_id)      # V7 C3: other screens see the title
    except Exception as e:                                  # noqa: BLE001 - a title is never worth an error
        _api.logger.warning(f"session title skipped: {e}")


@router.post("/api/chat")
async def chat_endpoint(
    request: Request,
    message: Optional[str] = Form(None),
    session_id: Optional[str] = Form("default"),
    stream: Optional[bool] = Form(True),
    voice_mode: Optional[str] = Form(None),
    voice_playback: Optional[str] = Form(None),  # V4: "browser" = the page plays the voice (Lucy Avatar lip sync)
    avatar_open: Optional[str] = Form(None),     # V4 phase 2: "true" = Lucy Avatar is on screen (face tags + tool)
    mode: Optional[str] = Form(None),            # P9: "plan" | "research" | None
    reuse_shas: Optional[str] = Form(None),      # P9: JSON [{sha, name}] - attachments of a message being edited / regenerated
    files: Optional[List[UploadFile]] = File(None),
    _: bool = Depends(_api.verify_api_key),
):
    """Main chat endpoint — streams responses with tool-call support.

    Accepts multipart/form-data for file uploads, or JSON for plain text.
    """
    _t_arrived = _speed.clock()                   # V6 B0: "Reading..." starts here (Lucy's prep + llama's reading)
    _arrived = time.monotonic()
    # Try JSON first (backward compat with plain text requests)
    file_paths: list[str] = []
    if not files and not message:
        try:
            body = await request.json()
            message = body.get("message", "")
            session_id = body.get("session_id", "default")
            stream = body.get("stream", True)
            voice_mode = body.get("voice_mode", voice_mode)
            avatar_open = str(body.get("avatar_open", avatar_open or "")).lower() or None
            # Accept file paths as strings (for Discord gateway relay)
            file_paths = body.get("file_paths", []) or body.get("files", []) or []
            if isinstance(file_paths, str):
                file_paths = [file_paths]
        except Exception:
            pass

    # If still no message, try reading from form data (already parsed by FastAPI)
    if not message:
        try:
            form = await request.form()
            message = form.get("message", "")
            session_id = form.get("session_id") or session_id or "default"
            stream_str = form.get("stream")
            if stream_str is not None:
                stream = stream_str == "true" or stream_str is True
            # Re-extract files from form if not already parsed
            if files is None:
                files = form.getlist("files") if "files" in form else None
            # Also accept file_paths as a form field (JSON string or comma-separated)
            fp_field = form.get("file_paths")
            if fp_field:
                try:
                    file_paths = json.loads(fp_field) if isinstance(fp_field, str) else fp_field
                    if isinstance(file_paths, str):
                        file_paths = [file_paths]
                except Exception:
                    file_paths = [fp_field]
        except Exception:
            pass

    if message:
        # Browsers encode line breaks in form data as CRLF (Shift+Enter in the chat box): store plain \n
        message = message.replace("\r\n", "\n").replace("\r", "\n")

    # Allow empty message when files are attached (the model can reason about the image)
    if not message and not files and not file_paths:
        raise HTTPException(status_code=400, detail="No message provided")

    # Handle uploaded files — save them to a temp upload dir
    uploaded_file_paths = []
    image_paths = []
    upload_records: list[tuple[bytes, str]] = []     # (bytes, name) of what the user attached -> Library
    relay_paths: list[Path] = []                      # files passed by path (Discord relay) -> Library
    if files:
        upload_dir = _api._paths.RUNTIME / "tmp"
        upload_dir.mkdir(parents=True, exist_ok=True)
        for f in files:
            # Robust path traversal protection: extract basename only,
            # reject any path separators or parent-dir references
            safe_name = os.path.basename(f.filename.replace("\\", "/").strip())
            if not safe_name or safe_name in (".", ".."):
                safe_name = "uploaded_file"
            fpath = upload_dir / safe_name
            content = await f.read()
            fpath.write_bytes(content)
            upload_records.append((content, safe_name))
            uploaded_file_paths.append(str(fpath))
            # If this is an image, pass it for multimodal embedding
            if str(fpath).lower().endswith(('.png', '.jpg', '.jpeg', '.webp', '.gif', '.bmp')):
                image_paths.append(str(fpath))
            await f.seek(0)

    # Handle file paths passed as strings (e.g. from Discord gateway relay)
    if file_paths:
        for fp in file_paths:
            if not isinstance(fp, str):
                continue
            target = _api._resolve_path(fp)
            if target is None or not target.exists():
                _api.logger.warning(f"File path from relay not found or unsafe: {fp}")
                continue
            uploaded_file_paths.append(str(target))
            relay_paths.append(target)
            if str(target).lower().endswith(('.png', '.jpg', '.jpeg', '.webp', '.gif', '.bmp')):
                image_paths.append(str(target))

    # P9: edit / regenerate re-send the files the original message had (they are still in the Library)
    if reuse_shas:
        try:
            _reuse = json.loads(reuse_shas)
        except ValueError:
            _reuse = []
        upload_dir = _api._paths.RUNTIME / "tmp"
        for _r in (_reuse if isinstance(_reuse, list) else [])[:10]:
            _it = _api._library.get(str((_r or {}).get("sha") or ""))
            if not _it or not _it["path"].is_file():
                continue
            _nm = os.path.basename(str((_r or {}).get("name") or _it["name"]).replace("\\", "/")) or "file"
            upload_dir.mkdir(parents=True, exist_ok=True)
            fpath = upload_dir / _nm
            _bytes = _it["path"].read_bytes()
            fpath.write_bytes(_bytes)
            upload_records.append((_bytes, _nm))
            uploaded_file_paths.append(str(fpath))
            if str(fpath).lower().endswith(('.png', '.jpg', '.jpeg', '.webp', '.gif', '.bmp')):
                image_paths.append(str(fpath))
    _mode = (mode or "").strip().lower()
    _mode = _mode if _mode in ("plan", "research") else ""

    _speed.turn_started(session_id, _t_arrived)
    # If the user just stopped a reply in this session, let it finish saving first
    await _api._wait_for_previous_reply(session_id)
    # V9 N: a turn outlives its window, so another screen may still be in the middle of one here
    if stream and _live.get(session_id):
        raise HTTPException(status_code=409, detail="She is still working in this chat. Wait for her, or press Stop.")

    # Build messages (includes system persona, memory, skills, history, and new user message)
    # Image paths are embedded directly in the user message as multimodal content
    # unloaded for idle / games? start loading now. V6 B: the check runs WHILE the prompt is being built (it took
    # ~0.2 s of every "Reading..." when it ran first).
    _wake = asyncio.create_task(_api.llm.wake())
    # in a worker thread: the memory lookup may call the embed server and must never stall the event loop
    messages = await asyncio.to_thread(_api._build_messages, session_id, message, image_paths=image_paths if image_paths else None)
    _speed.mark(session_id, "built")
    await _wake
    _speed.mark(session_id, "wake")
    # If non-image files were uploaded, add a system note about them
    non_image_files = [p for p in uploaded_file_paths if p not in image_paths]
    if non_image_files:
        file_info = f"User uploaded {len(non_image_files)} file(s): " + ", ".join(non_image_files)
        messages.append({"role": "system", "content": file_info})
    elif image_paths:
        # Let the model know images were received (redundant but harmless)
        pass
    if message and "@" in message:                       # P9: @file mentions -> the real paths (inside the allowed folders only)
        try:
            _mention_note = await asyncio.to_thread(_api._desk.commands.expand, message, _api._desk_ctx.roots_for(session_id))
            if _mention_note:
                messages.append({"role": "system", "content": _mention_note})
        except Exception as _e:                          # noqa: BLE001
            _api.logger.warning(f"@mention expansion skipped: {_e}")
    # Store user message in session, with its files/images cached so they survive a page refresh.
    # (Stickers - "[sticker: N.png]" - are skipped: they already live in assets/stickers.)
    user_atts: list[dict] = []
    if not _api._STICKER_TEXT_RE.match(message or ""):
        for _data, _nm in upload_records:
            _a = await asyncio.to_thread(_api._library.ingest_bytes, _data, _nm, "user")
            if _a:
                user_atts.append(_a)
        for _rp in relay_paths:
            _a = await asyncio.to_thread(_api._library.ingest_path, _rp, "user")
            if _a:
                user_atts.append(_a)
    _user_rowid = _api._append_message(session_id, "user", message or "", user_atts)
    # V9 J: facts he states about himself are kept by rule, from his words only (a temporary chat keeps nothing)
    stated = []
    if not session_id.startswith(_api.TEMP_PREFIX) and not _eval_mem.is_eval_session(session_id):
        try:
            for fact in _facts.extract(message or ""):
                if not _api._SECRET_RE.search(fact["text"]):
                    _api._memory_manager.conductor.set_fact(fact["slot"], fact["text"], fact["importance"], session_id)
                    stated.append(fact)
        except Exception as e:                           # noqa: BLE001 - memory must never stop a reply
            _api.logger.warning(f"Could not keep a fact: {e}")
    if not _api._is_temp_session(session_id):            # V7 C3: other screens show the message / "she is replying"
        _api._events.bus.publish("message_added", session=session_id, message=_user_rowid, role="user")
    _cp_id = None
    try:                                                 # P9: a rewind point for this turn (files + chat)
        _cp_id = await asyncio.to_thread(_api._desk_ctx.checkpoints.begin, session_id, _user_rowid)
    except Exception as _e:                              # noqa: BLE001
        _api.logger.warning(f"Checkpoint skipped: {_e}")
    _api._proactive.touch(session_id)
    # Check for memory-worthy fact in the user message
    memory_fact = None if stated else _api.detect_memory_candidate(message)    # already kept: do not ask
    _api._agent_saved_turn.discard(session_id)
    reply_done = asyncio.Event()
    _api._session_inflight[session_id] = reply_done
    # Generate the session title from the first message if it is still "New Session", AFTER the first reply (V5 B8):
    # the title request shares the model's single slot, so asking first delayed her reply and could push the cached
    # prompt out. The page re-reads the session list 3 s and 9 s after a reply, so the title still shows up.
    if not _api._is_temp_session(session_id):              # the avatar's mini chat needs no title (no extra model call)
        asyncio.create_task(_title_after_reply(session_id, reply_done))

    async def event_stream():
        full_response = ""
        media_atts: list[dict] = []          # files Lucy delivered this turn (kept with her reply)
        steps: list[dict] = []               # the tools she used (folded in the page)

        def with_steps() -> list:
            return media_atts + ([{"kind": "steps", "items": steps}] if steps else [])
        # Parse voice_mode from form field (string "true" or "false")
        voice_mode_bool = voice_mode and voice_mode.lower() == "true"
        try:
            yield f"data: {json.dumps({'turn': {'user_id': _user_rowid, 'checkpoint': _cp_id}})}\n\n"
            if _live.stop_asked_since(session_id, _arrived):      # Stop came while she was still getting ready
                raise asyncio.CancelledError()
            _skill_author.begin(session_id)
            _gen = (_api._stream_research(message or "", session_id) if _mode == "research"
                    else _api._stream_response(messages, voice_mode=voice_mode_bool, session_id=session_id, plan_mode=(_mode == "plan"),
                                               voice_browser=(str(voice_playback or "").lower() == "browser"),
                                               avatar_open=(str(avatar_open or "").lower() == "true")))
            async for event_data in _gen:
                if event_data.startswith('data: {"pcm"'):          # V5 A2: voice audio, only for the page
                    yield event_data
                    continue
                if event_data.startswith("data: "):
                    chunk_data = event_data[6:]
                    try:
                        parsed = json.loads(chunk_data)
                        if "content" in parsed:
                            full_response += parsed["content"]
                        elif parsed.get("step"):
                            steps.append({"tools": parsed["step"].get("tools", [])})
                        elif parsed.get("attachment"):         # P9: a file already in the Library (the research report)
                            media_atts.append(parsed["attachment"])
                        elif parsed.get("media"):
                            att = await asyncio.to_thread(_api._ingest_generated_media, parsed["media"], bool(voice_mode_bool))
                            if att and not any((att.get("sha") and att.get("sha") == m.get("sha")) or
                                               (att.get("path") and att.get("path") == m.get("path")) for m in media_atts):
                                media_atts.append(att)
                    except json.JSONDecodeError:
                        pass
                yield event_data

            # Store assistant response in session history (including any media markers)
            if full_response.strip() or media_atts:
                _aid = _api._append_message(session_id, "assistant", full_response, with_steps())
                _api._events.bus.publish("message_added", session=session_id, message=_aid, role="assistant")
                yield f"data: {json.dumps({'turn_done': {'assistant_id': _aid}})}\n\n"
                if not _api._is_temp_session(session_id) and not _eval_mem.is_eval_session(session_id):
                    _suggest_skill(session_id, message or "")
                try:
                    await asyncio.to_thread(_api._library.enforce_cap)      # P9: keep the cache under its cap
                except Exception:                                      # noqa: BLE001
                    pass
                # Offer "Save to memory?" if a fact was detected. A data event, not HTML: the UI builds
                # the Yes/No buttons itself (renderMemoryPrompt in chat.js) and saves with POST /api/memory/save.
                if memory_fact and session_id not in _api._agent_saved_turn:
                    yield f"data: {json.dumps({'memory_prompt': {'fact': memory_fact, 'session': session_id}})}\n\n"

        except asyncio.CancelledError:
            # Client disconnected (e.g. the user pressed Stop) — must re-raise;
            # CancelledError is BaseException on 3.8+ and will NOT be caught by
            # except Exception, causing uvicorn worker crash.
            _api.logger.info("Client disconnected (CancelledError in event_stream)")
            # Save what was generated so far, marked as interrupted. Otherwise the
            # history ends with a user message that has no reply, and the next
            # message creates two user turns in a row, which some chat templates
            # (e.g. Mistral-style) reject.
            try:
                partial = full_response.strip()
                note = "[Response interrupted by the user.]"
                _api._append_message(session_id, "assistant", f"{partial}\n\n{note}" if partial else note, with_steps())
            except Exception as e:
                _api.logger.error(f"Failed to save interrupted reply: {e}")
            raise
        except Exception as e:
            _api.logger.error(f"Streaming error: {e}")
            yield f"data: {json.dumps({'error': str(e)})}\n\n"
        finally:
            reply_done.set()
            if not _api._is_temp_session(session_id):
                _api._events.bus.publish("turn_finished", session=session_id)
            _api._proactive.touch(session_id)
            if _api._session_inflight.get(session_id) is reply_done:
                _api._session_inflight.pop(session_id, None)

    if stream and session_id.startswith(_api.TEMP_PREFIX):     # temporary means temporary: it ends with its window
        return StreamingResponse(event_stream(), media_type="text/event-stream")
    if stream:
        # V9 N: the reply runs as its own task; this connection only watches it
        def _ended():
            reply_done.set()
            if _api._session_inflight.get(session_id) is reply_done:
                _api._session_inflight.pop(session_id, None)

        turn = _live.start(session_id, event_stream(), on_end=_ended)
        _api._events.bus.publish("turn_started", session=session_id)
        return StreamingResponse(turn.follow(owner=True), media_type="text/event-stream")
    # Non-streaming: collect the full response
    if not _api._is_temp_session(session_id):
        _api._events.bus.publish("turn_started", session=session_id)
    full_response = ""
    media_paths: list[str] = []
    async for event in event_stream():
        stripped = event.replace("data: ", "").strip()
        try:
            parsed = json.loads(stripped)
            if "content" in parsed:
                full_response += parsed["content"]
            if "media" in parsed:
                media_paths.append(parsed["media"])
        except json.JSONDecodeError:
            continue
    result: dict = {"response": full_response, "session_id": session_id}
    if media_paths:
        result["media"] = media_paths[0] if len(media_paths) == 1 else media_paths
    return result


_drafting: set = set()                       # keeps the background drafts referenced until they finish


def _suggest_skill(session_id: str, message: str) -> None:
    """V9 H: after a task with several steps, draft a skill in the background; it waits for his approval."""
    try:
        # only skills she learned count: the built-in ones match common words and are not hers to rewrite
        used = [s for s in _api._skills_manager.get_relevant_skills(message) if s.get("source") == "learned"]
        job = _skill_author.finished(session_id, message, used)
        if job is None or _api._reflector is None:
            return

        async def run():
            taken = {s["name"] for s in _api._skills_manager.list_skills()}
            if await _skill_author.draft(job, _api._reflector, _api._proactive_llm_complete, _api._proactive_llm_ready,
                                         taken, _api._SECRET_RE):
                _api._events.bus.publish("suggestion")

        task = asyncio.get_running_loop().create_task(run())
        _drafting.add(task)
        task.add_done_callback(_drafting.discard)
    except Exception as e:                           # noqa: BLE001
        _api.logger.warning(f"Skill suggestion failed: {e}")


@router.get("/api/live/{session_id}")
async def live_turn(session_id: str, _: bool = Depends(_api.verify_api_key)):
    """V9 N: watch the reply running in this chat, from its start. 204 when nothing is running."""
    turn = _live.get(session_id)
    if turn is None:
        return Response(status_code=204)
    return StreamingResponse(turn.follow(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


@router.post("/api/chat/stop")
async def chat_stop(request: Request, _: bool = Depends(_api.verify_api_key)):
    """V9 N: the Stop button, from any device. Returns once the partial reply is saved."""
    try:
        session_id = str((await request.json()).get("session_id") or "")
    except (ValueError, AttributeError):
        session_id = ""
    if not session_id:
        raise HTTPException(status_code=422, detail="session_id is needed")
    stopped = await _live.stop(session_id)
    last_id = None
    if stopped:                                     # the saved partial reply, so the page does not draw it twice
        with _api._db_lock:
            last_id = _api._conn.execute("SELECT MAX(rowid) FROM messages WHERE session_id = ?",
                                         (session_id,)).fetchone()[0]
    return {"stopped": stopped, "last_id": last_id}


@router.post("/api/tts/hush")
async def tts_hush(_ = Depends(_api.verify_api_key)):
    """E1 barge-in: stop what Lucy is saying now (and the rest of this reply's speech). Text keeps streaming."""
    _api._TTS_HUSH["seq"] += 1
    return {"ok": True, "seq": _api._TTS_HUSH["seq"]}


@router.post("/api/tts")
async def tts_endpoint(
    request: Request,
    text: str = Form(None),
    voice: str = Form("frieren"),
    _: bool = Depends(_api.verify_api_key),
):
    """Direct TTS endpoint — bypasses chat, goes straight to lucy audio server (lucy/ports.py AUDIO).

    Accepts JSON or form data. Returns a MEDIA: path to the generated WAV file.
    """
    if not text:
        try:
            body = await request.json()
            text = body.get("text", "")
            voice = body.get("voice", "frieren")
        except Exception:
            pass
    if not text:
        raise HTTPException(status_code=400, detail="No text provided")
    result = await _api.execute_tool_call("send_tts", {"text": text, "voice": voice})
    if result.startswith("MEDIA:"):
        media_path = result.split(" ", 1)[0].replace("MEDIA:", "")
        return {"media": media_path, "path": media_path}
    return {"error": result}


@router.post("/api/cua")
async def cua_endpoint(
    action: str = Form(..., description="Action to perform: cursor_get, cursor_move, mouse_click, mouse_drag, key_combo, type_text, minimize_all"),
    x: Optional[int] = Form(None),
    y: Optional[int] = Form(None),
    x1: Optional[int] = Form(None),
    y1: Optional[int] = Form(None),
    x2: Optional[int] = Form(None),
    y2: Optional[int] = Form(None),
    button: str = Form("left"),
    keys: Optional[str] = Form(None),
    text: Optional[str] = Form(None),
    _: bool = Depends(_api.verify_api_key),
):
    """Direct CUA (Computer Use) endpoint — Win32 API backend.
    
    Controls the real OS cursor, mouse, and keyboard via direct Win32 API calls
    (ctypes → user32.dll), bypassing cua-driver overlay/synthetic-event limitations.
    
    Available actions:
    - cursor_get: Get current cursor position → {'x': X, 'y': Y}
    - cursor_move: Requires x, y → Move real cursor to (x, y)
    - mouse_click: Requires x, y, optional button → Click at (x, y)
    - mouse_drag: Requires x1, y1, x2, y2 → Drag from (x1,y1) to (x2,y2)
    - key_combo: Requires keys (comma-separated e.g. 'win,d') → Press key combination
    - type_text: Requires text → Type a string
    - minimize_all: Win+D → Minimize all windows
    """
    import json as _json
    
    try:
        if action == "cursor_get":
            result = _api.get_cursor_pos()
        elif action == "cursor_move":
            if x is None or y is None:
                raise HTTPException(status_code=400, detail="x and y required for cursor_move")
            result = _api.set_cursor_pos(x, y)
        elif action == "mouse_click":
            if x is None or y is None:
                raise HTTPException(status_code=400, detail="x and y required for mouse_click")
            result = _api.mouse_click(x, y, button)
        elif action == "mouse_drag":
            if x1 is None or y1 is None or x2 is None or y2 is None:
                raise HTTPException(status_code=400, detail="x1, y1, x2, y2 required for mouse_drag")
            result = _api.mouse_drag(x1, y1, x2, y2)
        elif action == "key_combo":
            if not keys:
                raise HTTPException(status_code=400, detail="keys required for key_combo (comma-separated, e.g. 'win,d')")
            key_list = keys.split(",")
            result = _api.key_combo(key_list)
        elif action == "type_text":
            if not text:
                raise HTTPException(status_code=400, detail="text required for type_text")
            result = _api.type_text(text)
        elif action == "minimize_all":
            result = _api.minimize_all()
        else:
            raise HTTPException(status_code=400, detail=f"Unknown action: {action}. Available: cursor_get, cursor_move, mouse_click, mouse_drag, key_combo, type_text, minimize_all")
        
        return {"action": action, "result": result}
    except HTTPException:
        raise
    except Exception as e:
        _api.logger.error(f"CUA error on action={action}: {e}")
        return {"action": action, "error": str(e)}


@router.post("/api/cli")
async def cli_chat_endpoint(
    request: Request,
    message: str = Form(None),
    session_id: str = Form("cli-dev"),
    stream: bool = Form(True),
    voice_mode: Optional[str] = Form(None),
    _: bool = Depends(_api.verify_api_key),
):
    """CLI-focused chat endpoint — coding mode (temp=0.3, technical tone).

    Accepts JSON or form data. Mirrors /api/chat but with lower temperature
    and a dedicated CLI session namespace.
    """
    # Try JSON first (backward compat with plain text requests)
    if not message:
        try:
            body = await request.json()
            message = body.get("message", "")
            session_id = body.get("session_id", session_id)
            stream = body.get("stream", stream)
            voice_mode = body.get("voice_mode", voice_mode)
        except Exception:
            pass

    # If still no message, try reading from form data (already parsed by FastAPI)
    if not message:
        try:
            form = await request.form()
            message = form.get("message", "")
            session_id = form.get("session_id") or session_id
            stream_str = form.get("stream")
            if stream_str is not None:
                stream = stream_str == "true" or stream_str is True
            voice_mode = form.get("voice_mode", voice_mode)
        except Exception:
            pass

    if not message:
        raise HTTPException(status_code=400, detail="No message provided")

    session_id = f"cli-{session_id}" if not session_id.startswith("cli-") else session_id
    voice_mode_bool = voice_mode and voice_mode.lower() == "true"

    # Build messages (CLI mode — same as chat but with coding tone)
    await _api.llm.wake()
    messages = await asyncio.to_thread(_api._build_messages, session_id, message)

    # Store user message in CLI session
    _api._append_message(session_id, "user", message)
    _api._proactive.touch(session_id)
    memory_fact = _api.detect_memory_candidate(message)
    _api._agent_saved_turn.discard(session_id)
    if not _api._is_temp_session(session_id):              # the avatar's mini chat needs no title (no extra model call)
        asyncio.create_task(_api._generate_session_title(session_id))

    async def event_stream():
        full_response = ""
        try:
            async for event_data in _api._stream_response(messages, temperature=0.3, voice_mode=voice_mode_bool, session_id=session_id):
                if event_data.startswith("data: "):
                    chunk_data = event_data[6:]
                    try:
                        parsed = json.loads(chunk_data)
                        if "content" in parsed:
                            full_response += parsed["content"]
                    except json.JSONDecodeError:
                        pass
                # Pass through all SSE events (content, activity, media, [METRICS])
                yield event_data

            if full_response.strip():
                _api._append_message(session_id, "assistant", full_response)
                if memory_fact and session_id not in _api._agent_saved_turn:
                    yield f"data: {json.dumps({'memory_prompt': {'fact': memory_fact, 'session': session_id}})}\n\n"

        except asyncio.CancelledError:
            _api.logger.info("CLI client disconnected")
            raise
        except Exception as e:
            _api.logger.error(f"CLI streaming error: {e}")
            yield f"data: {json.dumps({'error': str(e)})}\n\n"

    if stream:
        return StreamingResponse(event_stream(), media_type="text/event-stream")
    full_response = ""
    media_paths: list[str] = []
    async for event in event_stream():
        stripped = event.replace("data: ", "").strip()
        try:
            parsed = json.loads(stripped)
            if "content" in parsed:
                full_response += parsed["content"]
            if "media" in parsed:
                media_paths.append(parsed["media"])
        except json.JSONDecodeError:
            continue
    result: dict = {"response": full_response, "session_id": session_id}
    if media_paths:
        result["media"] = media_paths[0] if len(media_paths) == 1 else media_paths
    return result
