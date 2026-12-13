"""Adaptive friction (plan V7 F4): her optional work follows the PC's load.

Lucy asked: "If the harness is under heavy load, I should automatically default to the most direct, low-overhead
response possible, no extra introspection. If the input is deep and the system is idle, then I unleash the monologue."
The user's rule (session 9): load decides only OPTIONAL work (side-thoughts, extra checks) and she may give SHORTER
answers under load; never how correct an answer is, never whether she uses or checks her tools.

  level() -> {"level": "low" | "normal" | "high", "why": [...]}
     high    a full-screen game / app is in front, the PC is on battery, OTHER programs keep the GPU busy (Lucy's own
             llama-server / audio / avatar are not counted: her own reply must not make her "busy"), or the CPU is busy
     low     nothing of the above and the GPU / CPU are nearly idle
  allows(feature) -> bool     "thoughts" (D2 rules) run unless high
  reply_note() -> str         under high load: one harness-note line asking for a short, direct answer

Thresholds live in runtime/data/friction.json (defaults below). The GPU number is sampled in the background at most
every SAMPLE_S seconds (one PowerShell counter read), so asking costs nothing. Every decision that skips something is
written to the trace by the caller ("friction").
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Callable, Optional

# gpu_other_high: measured on the user's PC (session 9): Genshin keeps the 3D engine at 68-78% (llama.cpp on Vulkan uses
# the COMPUTE engine, so her own replies barely show here); everyday desktop use is far lower. 50 leaves a margin.
DEFAULTS = {"gpu_other_high": 50.0, "cpu_high": 85.0, "gpu_other_low": 10.0, "cpu_low": 20.0,
            "fullscreen_is_high": True, "battery_is_high": True}
SAMPLE_S = 30.0
OPTIONAL_UNDER_HIGH = {"thoughts": False, "mood": False, "self_check": False}   # optional work only (V7 F4)
_OWN = ("llama-server", "lucy_audio", "lucy_avatar", "lucy core", "python")      # Lucy's own processes
_NOWIN = 0x08000000 if sys.platform == "win32" else 0
_PS = ("(Get-Counter '\\GPU Engine(*engtype_3D)\\Utilization Percentage' -ErrorAction SilentlyContinue).CounterSamples"
       " | ForEach-Object { $_.InstanceName + '=' + [math]::Round($_.CookedValue, 1) }")
_PID = re.compile(r"pid_(\d+)_", re.I)

_state = {"gpu_other": None, "at": 0.0, "sampling": False}
_lock = threading.Lock()


def settings() -> dict:
    try:
        from lucy import paths
        p = Path(paths.RUNTIME) / "data" / "friction.json"
        return {**DEFAULTS, **json.loads(p.read_text(encoding="utf-8"))}
    except Exception:                                          # noqa: BLE001 - no file / bad file: the defaults
        return dict(DEFAULTS)


def parse_gpu(text: str, name_of: Callable[[int], str]) -> float:
    """Sum of 3D-engine use by programs that are NOT Lucy's own (instance 'pid_1234_luid_..._engtype_3D=12.5')."""
    total = 0.0
    for line in (text or "").splitlines():
        name, _, val = line.strip().rpartition("=")
        m = _PID.search(name)
        try:
            v = float(val)
        except ValueError:
            continue
        if m and str(name_of(int(m.group(1))) or "").lower().startswith(_OWN):
            continue
        total += v
    return round(min(total, 100.0), 1)


def _name_of(pid: int) -> str:
    try:
        import psutil
        return psutil.Process(pid).name()
    except Exception:                                          # noqa: BLE001
        return ""


def _sample_gpu() -> None:
    try:
        if sys.platform == "win32":
            p = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", _PS],
                               capture_output=True, text=True, timeout=20, creationflags=_NOWIN)
            val = parse_gpu(p.stdout, _name_of)
        else:
            val = None
        with _lock:
            _state.update(gpu_other=val, at=time.monotonic())
    finally:
        with _lock:
            _state["sampling"] = False


def gpu_other() -> Optional[float]:
    """The last GPU sample (starts a new one in the background when it is old). None = not known yet."""
    with _lock:
        old = time.monotonic() - _state["at"] > SAMPLE_S
        start = old and not _state["sampling"] and os.environ.get("LUCY_PC_STATE", "").lower() not in ("off", "0")
        first = start and not _state["at"]           # never sampled yet: wait for this one (session 9 bug: the
        if start:                                    # first look was always "not high" because it returned None)
            _state["sampling"] = True
        val = _state["gpu_other"]
    if first:
        _sample_gpu()
        with _lock:
            return _state["gpu_other"]
    if start:
        threading.Thread(target=_sample_gpu, daemon=True, name="lucy-friction-gpu").start()
    return val


def decide(sig: dict, cfg: Optional[dict] = None) -> dict:
    """Pure rule: signals -> level. sig: fullscreen (str), battery (bool), gpu_other (% or None), cpu (% or None)."""
    c = {**DEFAULTS, **(cfg or {})}
    why = []
    if sig.get("fullscreen") and c["fullscreen_is_high"] and "game" in str(sig["fullscreen"]):
        why.append(f"{sig['fullscreen']} is running")
    if sig.get("battery") and c["battery_is_high"]:
        why.append("on battery")
    g, cpu = sig.get("gpu_other"), sig.get("cpu")
    if g is not None and g >= c["gpu_other_high"]:
        why.append(f"other programs use the GPU {g:.0f}%")
    if cpu is not None and cpu >= c["cpu_high"]:
        why.append(f"CPU {cpu:.0f}%")
    if why:
        return {"level": "high", "why": why}
    if (g is None or g <= c["gpu_other_low"]) and (cpu is None or cpu <= c["cpu_low"]):
        return {"level": "low", "why": ["the PC is nearly idle"]}
    return {"level": "normal", "why": []}


def signals() -> dict:
    if os.environ.get("LUCY_PC_STATE", "").strip().lower() in ("0", "off", "false", "no"):
        return {}                                              # tests / switched off: no real readings
    out: dict = {}
    try:
        from lucy import pc_state
        now = time.monotonic()
        out["fullscreen"] = pc_state._cached("fullscreen", pc_state.fullscreen_state, now)
        out["battery"] = pc_state._cached("battery", pc_state.on_battery, now)
    except Exception:                                          # noqa: BLE001
        pass
    try:
        import psutil
        out["cpu"] = psutil.cpu_percent(interval=None)
    except Exception:                                          # noqa: BLE001
        pass
    out["gpu_other"] = gpu_other()
    return out


_override: Optional[dict] = None                               # tests: a fixed level


def level() -> dict:
    if _override is not None:
        return dict(_override)
    return decide(signals(), settings())


def allows(feature: str) -> bool:
    return level()["level"] != "high" or OPTIONAL_UNDER_HIGH.get(feature, True)


def reply_note() -> str:
    lv = level()
    if lv["level"] != "high":
        return ""
    return ("The PC is under heavy load right now (" + ", ".join(lv["why"]) + "): keep this answer short and direct. "
            "Facts, tool use and checking results stay exactly as careful as always.")
