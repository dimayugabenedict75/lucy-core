"""
Voice control endpoints for the Lucy Audio Server (port 47824, lucy/ports.py).

These back the Voice toggle in the chat UI (chat.html). The browser can't
launch a Windows .exe itself, so Lucy Core's own process does it here,
using subprocess in place of what run_lucy_core.bat used to do.

WIRING INSTRUCTIONS
|--------------------
In lucy/server/api.py:

    from lucy.server.voice_control import router as voice_router
    app.include_router(voice_router)

(Adjust the import path to wherever you drop this file inside your
lucy.server package, e.g. lucy/server/voice_control.py.)

If your api.py already has its own API-key auth dependency, apply it to
this router the same way you do for your other /api/* routes, e.g.:

    app.include_router(voice_router, dependencies=[Depends(verify_api_key)])

or add `dependencies=[Depends(verify_api_key)]` directly to the
APIRouter(...) call below.
"""

import os
import subprocess
import threading
import time
from pathlib import Path

import httpx
from fastapi import APIRouter

router = APIRouter(prefix="/api/voice", tags=["voice"])

# lucy_audio is baked into Lucy_Core's own folder, so its location is
# derived from this file's path — no more external path dependencies.
# Override with environment variables if needed:
#   LUCY_AUDIO_DIR     folder containing build/ and server.json
#   LUCY_AUDIO_EXE     full path to lucy_audio_server.exe
#   LUCY_AUDIO_CONFIG  full path to server.json
_LUCY_CORE = Path(__file__).resolve().parents[3]  # src/lucy/server/voice_control.py -> Lucy_Core/
LUCY_AUDIO_DIR = Path(os.environ.get("LUCY_AUDIO_DIR", _LUCY_CORE / "lucy_audio"))
LUCY_AUDIO_EXE = os.environ.get("LUCY_AUDIO_EXE") or str(
    LUCY_AUDIO_DIR / "build" / "windows-vulkan-release" / "bin" / "lucy_audio_server.exe"
)
LUCY_AUDIO_CONFIG = os.environ.get("LUCY_AUDIO_CONFIG") or str(LUCY_AUDIO_DIR / "server.json")
LUCY_AUDIO_HOST = "127.0.0.1"
from lucy import ports as _ports                          # noqa: E402
LUCY_AUDIO_PORT = _ports.AUDIO
LUCY_AUDIO_HEALTH_URL = f"http://{LUCY_AUDIO_HOST}:{LUCY_AUDIO_PORT}/health"

LUCY_AUDIO_ARGS = [
    LUCY_AUDIO_EXE,
    "--config", LUCY_AUDIO_CONFIG,
    "--port", str(LUCY_AUDIO_PORT),
    "--host", LUCY_AUDIO_HOST,
    "--backend", "vulkan",
    "--device", "0",
    "--threads", "8",
    # Keep the voice model loaded while the voice server runs (it was unloaded after 5 idle minutes, so the next
    # reply waited for a full reload). Turning voice mode off ends the server and frees the GPU memory anyway.
    # LUCY_TTS_IDLE_UNLOAD_MS=300000 brings the old behaviour back.
    "--idle-unload-ms", str(int(os.environ.get("LUCY_TTS_IDLE_UNLOAD_MS", "0") or 0)),
    "--no-ui",
]

# Guards access to _process from concurrent /start /stop /status calls.
_lock = threading.Lock()
_process: subprocess.Popen | None = None


def _is_alive() -> bool:
    return _process is not None and _process.poll() is None


def _wait_healthy(timeout_s: float = 30.0) -> bool:
    """Poll /health until it responds or times out."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if not _is_alive():
            return False  # process died before becoming healthy
        try:
            r = httpx.get(LUCY_AUDIO_HEALTH_URL, timeout=1.0)
            if r.status_code < 500:
                return True
        except httpx.RequestError:
            pass
        time.sleep(1.0)
    return False


_warm = {"state": "idle", "seconds": None, "error": ""}


def _warm_up() -> None:
    """Load the voice model NOW (the server loads it lazily on the first request) by speaking one short word into
    nothing, so the first real reply does not wait for the model to load. LUCY_TTS_WARMUP=0 turns it off."""
    import time
    import httpx
    t0 = time.monotonic()
    _warm.update(state="warming", seconds=None, error="")
    body = {"model": os.environ.get("LUCY_AUDIO_MODEL", "cielvox26"), "input": "Okay.", "response_format": "pcm",
            "stream_format": "sse", "sample_rate": 24000}
    try:
        with httpx.Client(timeout=600.0) as c:
            with c.stream("POST", f"http://127.0.0.1:{LUCY_AUDIO_PORT}/v1/audio/speech", json=body,
                          headers={"Accept": "text/event-stream"}) as r:
                for _ in r.iter_bytes():                  # read and throw away; the point is the load
                    pass
        _warm.update(state="ready", seconds=round(time.monotonic() - t0, 1))
        _warm["fillers"] = _make_fillers(body)             # V6 C2: the short "Hmm." clips, if not cached yet
    except Exception as e:                                # noqa: BLE001 - warm-up is a nicety, never an error
        _warm.update(state="failed", error=str(e)[:200])


def _make_fillers(body: dict) -> int:
    """V6 C2: speak the fillers (phrase_cache.FILLERS) with the same stream options as real replies and keep their
    audio, so a voice turn can play one at once while the model is still reading. Returns how many were made."""
    try:
        from lucy.server import phrase_cache as P
        if not P.fillers_enabled():
            return 0
        import httpx
        from lucy.server import api as _api                       # loaded by now (it includes this router)
        opts = dict(_api._TTS_STREAM_OPTIONS or {})
        if _api._TTS_FIRST_REFUSED.get("refused"):
            opts.pop("stream_first_frames_per_event", None)

        def synth(text):
            req = {**body, "input": text, **({"options": opts} if opts else {})}
            with httpx.Client(timeout=120.0) as c:
                with c.stream("POST", f"http://127.0.0.1:{LUCY_AUDIO_PORT}/v1/audio/speech", json=req,
                              headers={"Accept": "text/event-stream"}) as r:
                    if r.status_code != 200:
                        return None
                    return P.parse_sse_audio(r.iter_lines())
        return P.warm_fillers(_api._PHRASES, _api._voice_signature(), synth)
    except Exception:                                     # noqa: BLE001 - fillers are a nicety
        return 0


def _start_warm_up() -> None:
    if os.environ.get("LUCY_TTS_WARMUP", "1").strip().lower() in ("0", "off", "false", "no"):
        return
    threading.Thread(target=_warm_up, daemon=True, name="lucy-tts-warmup").start()


@router.post("/start")
def start_voice():
    global _process
    with _lock:
        if _is_alive():
            return {"running": True, "already_running": True}

        # Fail with a readable message instead of an opaque 500 if a path is wrong.
        for label, p in (("executable", LUCY_AUDIO_EXE), ("config", LUCY_AUDIO_CONFIG)):
            if not Path(p).exists():
                return {
                    "running": False,
                    "error": f"Lucy Audio {label} not found: {p} "
                             f"(set LUCY_AUDIO_DIR / LUCY_AUDIO_EXE / LUCY_AUDIO_CONFIG)",
                }

        from lucy.server.speech_pipeline import audio_env
        _process = subprocess.Popen(
            LUCY_AUDIO_ARGS,
            env=audio_env(),          # V5 A3: GGML_VK_QUEUE_PRIORITY=high (voice ahead of the chat model on the GPU)
            cwd=str(LUCY_AUDIO_DIR),  # ensures server.json relative paths resolve
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,  # Windows-only flag
        )

    healthy = _wait_healthy()
    if not healthy:
        # Didn't come up in time / crashed — clean up and report failure.
        stop_voice()
        return {"running": False, "error": "lucy_audio_server did not become healthy"}
    _start_warm_up()                                      # load the voice model while you type
    return {"running": True, "warming": True}


@router.post("/stop")
def stop_voice():
    global _process
    with _lock:
        if not _is_alive():
            _process = None
            return {"running": False}

        _process.terminate()
        try:
            _process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            _process.kill()
            _process.wait(timeout=5)
        _process = None

    return {"running": False}


@router.get("/status")
def voice_status():
    return {"running": _is_alive(), "warmup": dict(_warm)}


LUCY_AUDIO_IMAGE_NAME = "lucy_audio_server.exe"


def _external_lucy_audio_running() -> bool:
    """True if a lucy_audio_server.exe process exists on this machine,
    regardless of who launched it (e.g. an old run_lucy_core.bat)."""
    try:
        out = subprocess.run(
            ["tasklist", "/FI", f"IMAGENAME eq {LUCY_AUDIO_IMAGE_NAME}", "/NH"],
            capture_output=True, text=True, timeout=10,
            creationflags=subprocess.CREATE_NO_WINDOW,
        ).stdout
        return LUCY_AUDIO_IMAGE_NAME.lower() in out.lower()
    except Exception:
        return False


def stop_all() -> bool:
    """Stop the Lucy Audio Server ONLY if it is running.

    1. If Lucy Core spawned it (the Voice toggle), terminate that process.
    2. If a copy is still running that Lucy Core did not spawn, stop it by its
       dedicated image name. This name is specific to Lucy Audio, so unlike
       `taskkill /IM python.exe` it cannot hit unrelated programs.

    Returns True if something was running and got stopped.
    """
    was_running = _is_alive()
    if was_running:
        stop_voice()
    if _external_lucy_audio_running():
        was_running = True
        subprocess.run(
            ["taskkill", "/F", "/IM", LUCY_AUDIO_IMAGE_NAME],
            capture_output=True, timeout=15,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    return was_running
