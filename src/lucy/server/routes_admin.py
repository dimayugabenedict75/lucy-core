"""Server control, logs, health, model status/settings/sleep/wake, metrics, doctor, speed stats, disk.

Moved out of api.py unchanged (plan item C1). api.py imports this module near its end and includes `router`;
shared names are looked up as `_api.<name>` at call time, so tests that patch api.<name> keep working, and
api.py re-exports every route function under its old name. Import lucy.server.api first, never this module alone.
"""
from fastapi import Depends
from fastapi import HTTPException
from fastapi import Request
from fastapi.responses import StreamingResponse
from pathlib import Path
import asyncio
import json
import time

from fastapi import APIRouter

from lucy.server import api as _api

router = APIRouter()


@router.post("/api/server/restart")
async def server_restart(
    _: bool = Depends(_api.verify_api_key),
):
    """Restart Lucy Core (plan item R2: the ONE restart mechanism).

    Restart = a clean stop with exit code 75. Whoever started Lucy with LUCY_SUPERVISED=1 starts her again:
    the desktop app (desktop/main.js) or start_lucy.ps1. Started any other way (old .bat files, plain uvicorn),
    nothing would bring her back, so the request is refused with 409 and a hint instead of silently doing nothing.
    It does NOT restart the llama servers (47821/47822) or the audio server (47824).
    """
    if not _api.SUPERVISED:
        raise HTTPException(status_code=409, detail="Restart needs a supervisor: start Lucy with the desktop app or "
                                                    "start_lucy.ps1 (LUCY_SUPERVISED=1). Stop and start her by hand now.")
    import threading
    threading.Thread(target=_api._shutdown_lucy_core_sequence, args=(_api.RESTART_EXIT_CODE,), daemon=True).start()
    return {"status": "restart_triggered", "method": "exit code 75 (supervisor restarts it)",
            "message": "Lucy Core is restarting."}


@router.post("/api/server/stop")
async def server_stop(
    _: bool = Depends(_api.verify_api_key),
):
    """Stops Lucy Core, and the Lucy Audio Server if it is running.

    Does NOT kill other python.exe processes and does NOT touch llama-server
    (port 47821). Responds immediately, then shuts down ~1 second later.
    """
    import threading
    try:
        from lucy.server import voice_control
        voice_running = voice_control._is_alive() or voice_control._external_lucy_audio_running()
    except Exception:
        voice_running = False

    threading.Thread(target=_api._shutdown_lucy_core_sequence, daemon=True).start()
    return {"status": "stopping", "lucy_audio_was_running": voice_running}


@router.get("/api/logs")
async def get_logs(
    lines: int = 100,
    follow: bool = False,
    _: bool = Depends(_api.verify_api_key),
):
    """Returns the last N log lines from runtime/lucy_core.log.

    If follow=true, streams new log entries as Server-Sent Events (SSE).
    """
    log_path = Path(_api.LOG_PATH)

    if not follow:
        if not log_path.exists():
            return {"logs": []}
        from collections import deque
        with open(log_path, "r", encoding="utf-8", errors="replace") as f:
            # deque(maxlen=N) keeps only the last N lines instead of loading
            # the whole file — the UI polls this every few seconds.
            recent = deque(f, maxlen=lines) if lines > 0 else list(f)
        return {"logs": [line.rstrip("\n") for line in recent]}

    def event_stream():
        if not log_path.exists():
            log_path.parent.mkdir(parents=True, exist_ok=True)
            log_path.touch()
        with open(log_path, "r", encoding="utf-8", errors="replace") as f:
            f.seek(0, 2)
            while True:
                line = f.readline()
                if line:
                    payload = json.dumps({"log": line.rstrip()})
                    yield f"data: {payload}\n\n"
                else:
                    time.sleep(0.5)

    return StreamingResponse(event_stream(), media_type="text/event-stream")


@router.post("/api/health/fast")
async def fast_health_check(request: Request):
    """Fast-path health check — bypasses agent stack entirely.

    Proxies directly to llama-server /v1/chat/completions with tools=[]
    for a sub-50ms response when the user just wants a simple status ping.
    F7: no key needed from this PC (launchers); from anywhere else it needs the key or a session, because every
    call runs the model once.
    """
    if not _api._netguard.scope_is_local(request.scope):
        if not (_api._header_key_ok(request.headers.get("x-api-key")) or _api._browser_session(request)):
            raise HTTPException(status_code=401, detail="Invalid or missing API key")
    import json as _json
    payload = {
        "model": _api.llm.model_name,
        "messages": [{"role": "user", "content": "OK"}],
        "max_tokens": 1,
        "tools": [],
        "stream": False,
    }
    try:
        async with _api.httpx.AsyncClient(timeout=3.0) as client:
            resp = await client.post(
                f"{_api.llm.api_url}/chat/completions",
                json=payload,
            )
            if resp.status_code == 200:
                data = resp.json()
                usage = data.get("usage", {})
                return {
                    "status": "healthy",
                    "llama_server": "online",
                    "model": data.get("model", _api.llm.model_name),
                    "tokens_generated": usage.get("completion_tokens", 0),
                    "tokens_per_second": round(
                        usage.get("completion_tokens", 0) / max(usage.get("total_duration_ms", 1) / 1000, 0.001),
                        1,
                    ) if usage.get("total_duration_ms") else 0,
                }
            else:
                return {"status": "degraded", "llama_server": "error", "http_status": resp.status_code}
    except Exception as e:
        return {"status": "offline", "llama_server": "offline", "error": str(e)}


@router.get("/api/metrics/model")
async def model_metrics(_: bool = Depends(_api.verify_api_key)):
    """Returns model specification details from llama-server."""
    try:
        async with _api.httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(f"{_api.llm.api_url}/models")
            if resp.status_code == 200:
                data = resp.json()
                if data.get("data"):
                    m = data["data"][0]
                    meta = m.get("meta", {})
                    return {
                        "name": m.get("id", m.get("name", "unknown")),
                        "n_params": meta.get("n_params", 0),
                        "n_ctx": meta.get("n_ctx", 0),
                        "quantization": meta.get("ftype", "unknown"),
                        "size_bytes": meta.get("size", 0),
                        "format": meta.get("format", "unknown"),
                        "backend": "llama-server",
                        "base_url": _api.llm.api_url,
                    }
    except Exception as e:
        _api.logger.warning(f"Failed to get model metrics: {e}")
    return {"error": "Could not retrieve model metrics", "llama_server": _api.llm.api_url}


@router.get("/api/metrics/session")
async def session_metrics(_: bool = Depends(_api.verify_api_key)):
    """Returns session storage statistics for diagnostics."""
    sessions = _api._list_sessions_db(include_messages=False)
    return {
        "active_sessions": len(sessions),
        "total_messages": sum(s["message_count"] for s in sessions.values()),
        "sessions": {sid: s["message_count"] for sid, s in sessions.items()},
    }


@router.get("/api/health/full")
async def health_full(_ = Depends(_api.verify_api_key)):
    """Everything the health panel shows: servers, GPU memory, llama.cpp build + self-check, supervisor, memory, warnings."""
    return await _api._health.snapshot(
        llm=_api.llm, embed=_api.embed_server, supervisor=_api._supervisor, memory=_api._memory_manager, semantic=_api._semantic,
        started_at=_api._STARTED_AT,
        db={"sessions_version": _api._db_migrate.version(_api._conn), "migration": _api._MIGRATION_REPORT, "backups": _api._backup_list()})


@router.post("/api/health/recheck")
async def health_recheck(_ = Depends(_api.verify_api_key)):
    """Re-run the llama.cpp flag self-check (after you updated llama.cpp)."""
    return await asyncio.to_thread(_api._health.run_startup_check, _api.llm, _api.embed_server)


@router.post("/api/llm/sleep")
async def llm_sleep(_ = Depends(_api.verify_api_key)):
    """Unload the chat model and the embed server now (e.g. before a game). The next message loads them again."""
    ok = await _api.llm.sleep_now("you asked")
    try:
        await asyncio.to_thread(_api.embed_server.stop)
    except Exception as e:                                  # noqa: BLE001
        _api.logger.warning(f"embed stop failed: {e}")
    if not ok:
        raise HTTPException(status_code=409, detail="The model is loading or unloading right now; try again in a moment.")
    return await _api.llm.status()


@router.post("/api/llm/wake")
async def llm_wake(_ = Depends(_api.verify_api_key)):
    await _api.llm.wake()
    return await _api.llm.status()


@router.post("/api/embed/restart")
async def embed_restart(_ = Depends(_api.verify_api_key)):
    await asyncio.to_thread(_api.embed_server.restart)
    return {"status": "restarting"}


@router.get("/api/llm/status")
async def llm_status(_ = Depends(_api.verify_api_key)):
    """Active model, temperature, reasoning, KV cache and per-model readiness (UI polls this while loading)."""
    return await _api.llm.status()


@router.get("/api/ui/settings")
async def ui_settings_get(_=Depends(_api.verify_api_key)):
    """V5 D: settings of the page that are the same on every device (the theme)."""
    from lucy import paths, ui_settings
    return ui_settings.load(paths.RUNTIME)


@router.post("/api/ui/settings")
async def ui_settings_post(request: Request, _=Depends(_api.verify_api_key)):
    """{theme}: circuit | oilslick | glass | paper | minimal."""
    from lucy import paths, ui_settings
    try:
        body = await request.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise HTTPException(status_code=422, detail="send a JSON object")
    try:
        return ui_settings.save(paths.RUNTIME, body)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/api/llm/settings")
async def llm_settings(request: Request, _ = Depends(_api.verify_api_key)):
    """Partial update: {model, temperature, reasoning, kv_cache, flash_attn}.

    model     -> unloads the other llama-server, loads this one (background; poll /api/llm/status).
                 Temperature resets to the model's preset (12B 0.7 / 4B 0.5).
    kv_cache / reasoning / flash_attn (V6 B3: "off" = fast reading, f16 cache) -> restart the active model with the
                 new launch flags.
    temperature applies to the next message with no reload.
    """
    body = await request.json()
    try:
        todo = _api.llm.update(body)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    _api.llm.schedule(todo)
    if todo:
        _api.llm.phase, _api.llm.message = "loading", "Switching..." if "switch" in todo else "Reloading with new settings..."
    return await _api.llm.status()


@router.get("/api/doctor")
async def doctor_report(_ = Depends(_api.verify_api_key)):
    """O1: the `python -m lucy.doctor` checks as JSON (PASS / WARN / FAIL with a hint each). Changes nothing."""
    from lucy import doctor as _doctor
    return {"checks": await asyncio.to_thread(_doctor.run_all)}


@router.get("/api/llm/stats")
async def llm_stats_route(_ = Depends(_api.verify_api_key)):
    """V1: model speed and prompt-cache hit rate over the last calls (server/llm_stats.py)."""
    from lucy.server import llm_stats as _llm_stats
    return _llm_stats.STATS.summary()


@router.get("/api/disk")
async def disk_report(_ = Depends(_api.verify_api_key)):
    """O2/G6/V5: what takes space in runtime/ and the state of every database (read-only)."""
    from lucy import dbcare as _dbcare, disk as _disk

    def build():
        return {"disk": _disk.report(_api._paths.RUNTIME), "databases": _dbcare.check_all(_api._paths.RUNTIME)}
    return await asyncio.to_thread(build)


@router.get("/api/usage")
async def usage_route(_: bool = Depends(_api.verify_api_key)):
    """O6: tool calls, success rate and time per tool since Lucy started (server/usage_stats.py)."""
    from lucy.server import usage_stats as _usage
    return _usage.STATS.summary()
