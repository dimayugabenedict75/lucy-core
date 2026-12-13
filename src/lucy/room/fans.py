"""Fan profiles through FanControl (Rem0o) (plan V6 phase F). Lucy only SWITCHES between profiles the user made in
FanControl (Quiet / Balanced / Performance ...); she never writes fan curves. `FanControl.exe -c <profile.json>`
hands the profile to the running FanControl. A profile whose name sounds quiet is refused while a fullscreen game runs
or the CPU is busy (no temperature readings are needed for that rule). Setup: docs/ROOM.md."""
from __future__ import annotations

import logging
import os
import re
import subprocess
from pathlib import Path
from typing import Callable, Optional

log = logging.getLogger("lucy.core.room")
QUIET = re.compile(r"quiet|silent|low|eco|night", re.I)
EXE_GUESSES = (r"C:\Program Files (x86)\FanControl\FanControl.exe", r"C:\Program Files\FanControl\FanControl.exe",
               os.path.expandvars(r"%LOCALAPPDATA%\Programs\FanControl\FanControl.exe"),
               os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\WinGet\Links\FanControl.exe"))


def find_exe(configured: str = "") -> str:
    for p in ([configured] if configured else []) + list(EXE_GUESSES):
        if p and Path(p).is_file():
            return str(Path(p).resolve())
    return ""


def profiles(exe: str) -> dict:
    """{name: path} of the saved FanControl configurations (Configurations\\*.json next to the exe)."""
    if not exe:
        return {}
    d = Path(exe).parent / "Configurations"
    return {p.stem: str(p) for p in sorted(d.glob("*.json"))} if d.is_dir() else {}


def busy_reason(fullscreen: Callable[[], str], cpu: Callable[[], float]) -> str:
    try:
        if fullscreen():
            return "a fullscreen app or game is running"
    except Exception:                                                   # noqa: BLE001
        pass
    try:
        if cpu() >= 70:
            return "the CPU is busy"
    except Exception:                                                   # noqa: BLE001
        pass
    return ""


def switch(name: str, settings, *, run: Optional[Callable] = None, fullscreen: Optional[Callable] = None,
           cpu: Optional[Callable] = None) -> str:
    s = settings.load()
    if not s.get("fans", True):
        raise RuntimeError("fan control is switched off (runtime/data/room.json: fans)")
    exe = find_exe(s.get("fancontrol_exe", ""))
    if not exe:
        raise RuntimeError("FanControl was not found: install it first (docs/ROOM.md), or set fancontrol_exe in "
                           "runtime/data/room.json")
    profs = profiles(exe)
    key = next((k for k in profs if k.lower() == str(name).lower()), None)
    if not key:
        raise ValueError(f"no FanControl profile {name!r}; saved profiles: {', '.join(profs) or 'none yet'}")
    if QUIET.search(key):
        if fullscreen is None:
            from lucy import pc_state
            fullscreen = pc_state.fullscreen_state
        if cpu is None:
            import psutil
            cpu = lambda: psutil.cpu_percent(interval=0.5)             # noqa: E731
        why = busy_reason(fullscreen, cpu)
        if why:
            raise RuntimeError(f"not switching to '{key}' now: {why} (a quiet profile could let things run hot)")
    (run or _run)([exe, "-c", profs[key]])
    settings.save({"fan_profile": key})
    log.info("fans: switched to FanControl profile %s", key)
    return f"Fans: FanControl profile '{key}' is on."


def _run(argv: list) -> None:
    subprocess.Popen(argv, creationflags=0x08000000 if os.name == "nt" else 0,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
