"""Is the PC busy with something else right now? (plan V3 item E4, the rest of old O5)

  block_reason(cfg) -> "" | "on battery" | "a full-screen app or game is running"

Background work (task-queue jobs, reflection, the weekly trace review) waits while this says so; chat, reminders and
anything you start yourself ("Run now") are never held back. Settings in .core/proactive.yaml under `jobs:`
  pause_on_battery: true        a laptop running on battery
  pause_on_fullscreen: true     a full-screen game, video or presentation (Windows "do not disturb" states)
Both are cheap Windows calls, cached for CACHE_SECONDS. On other systems (and when a check fails) nothing is held back.
LUCY_PC_STATE=off switches the checks off (the test suite does that).
"""
from __future__ import annotations

import os
import threading
import time

CACHE_SECONDS = 15.0
_FULLSCREEN_STATES = {2: "busy", 3: "a full-screen game", 4: "a presentation"}   # SHQueryUserNotificationState
_cache: dict = {}
_lock = threading.Lock()


def on_battery() -> bool:
    try:
        import psutil
        b = psutil.sensors_battery()
    except Exception:                                              # noqa: BLE001 - no battery info: assume mains
        return False
    return bool(b is not None and b.power_plugged is False)


def fullscreen_state() -> str:
    """'' or what Windows says is taking the screen (game, presentation, a full-screen app)."""
    if os.name != "nt":
        return ""
    try:
        import ctypes
        state = ctypes.c_int(0)
        if ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state)) != 0:
            return ""
        return _FULLSCREEN_STATES.get(state.value, "")
    except Exception:                                              # noqa: BLE001
        return ""


def _cached(name: str, fn, now: float):
    with _lock:
        hit = _cache.get(name)
        if hit and now - hit[1] < CACHE_SECONDS:
            return hit[0]
    val = fn()
    with _lock:
        _cache[name] = (val, now)
    return val


def block_reason(cfg: dict | None = None, now: float | None = None) -> str:
    if os.environ.get("LUCY_PC_STATE", "").strip().lower() in ("0", "off", "false", "no"):
        return ""                                  # switched off (tests; or set it in the launcher)
    cfg = cfg or {}
    now = time.monotonic() if now is None else now
    if cfg.get("pause_on_battery", True) and _cached("battery", on_battery, now):
        return "on battery"
    if cfg.get("pause_on_fullscreen", True):
        fs = _cached("fullscreen", fullscreen_state, now)
        if fs:
            return f"{fs} is running" if fs != "busy" else "a full-screen app is running"
    return ""
