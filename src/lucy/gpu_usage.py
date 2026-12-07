"""GPU memory: how much is free and which programs hold it (plan V5 B7, for `.\\lucy.ps1 doctor`).

  total / free   llama-server --list-devices (the same numbers Lucy's model loader uses)
  per program    Windows' performance counter "GPU Process Memory(*)\\Dedicated Usage" (PowerShell Get-Counter),
                 instance names look like "pid_1234_luid_0x..._phys_0"; the process name comes from psutil

Nothing here needs FastAPI; the parsing is tested anywhere (tests/test_gpu_usage.py).
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from typing import Optional

_NOWIN = 0x08000000 if sys.platform == "win32" else 0
_PID = re.compile(r"pid_(\d+)_", re.I)

# Friendly names for Lucy's own programs (by exe name, lower case, without .exe)
FRIENDLY = {"llama-server": "llama-server (Lucy's chat model / embeddings)", "lucy_audio_server": "lucy_audio (voice)",
            "lucy_avatar": "lucy_avatar (Live2D)", "python": "python (Lucy Core)", "lucy desktop": "Lucy desktop app"}

COUNTER_PS = ("(Get-Counter '\\GPU Process Memory(*)\\Dedicated Usage' -ErrorAction SilentlyContinue).CounterSamples | "
              "ForEach-Object { $_.InstanceName + '=' + [int64]$_.CookedValue }")


def parse_counter(text: str) -> dict:
    """'pid_1234_luid_..._phys_0=123456789' lines -> {pid: bytes} (several adapters/instances of one pid add up)."""
    out: dict = {}
    for line in (text or "").splitlines():
        name, _, value = line.strip().rpartition("=")
        m = _PID.search(name)
        if not m:
            continue
        try:
            v = int(float(value))
        except ValueError:
            continue
        if v > 0:
            pid = int(m.group(1))
            out[pid] = out.get(pid, 0) + v
    return out


def name_of(pid: int, names: Optional[dict] = None) -> str:
    if names and pid in names:
        return names[pid]
    try:
        import psutil
        n = psutil.Process(pid).name()
    except Exception:                                           # noqa: BLE001 - gone, or no access
        return f"pid {pid}"
    return n


def friendly(exe_name: str) -> str:
    base = re.sub(r"\.exe$", "", (exe_name or "").strip(), flags=re.I).lower()
    return FRIENDLY.get(base, exe_name)


def holders(per_pid: dict, names: Optional[dict] = None, top: int = 5, min_mib: int = 64) -> list:
    """[{pid, name, mib}] biggest first, only programs using at least `min_mib`."""
    rows = [{"pid": pid, "name": friendly(name_of(pid, names)), "mib": round(b / 1048576)}
            for pid, b in per_pid.items() if b >= min_mib * 1048576]
    return sorted(rows, key=lambda r: -r["mib"])[:top]


def process_memory() -> dict:
    """{pid: bytes of dedicated GPU memory} on Windows; {} elsewhere or if the counter is missing."""
    if sys.platform != "win32":
        return {}
    try:
        p = subprocess.run(["powershell.exe", "-NoProfile", "-Command", COUNTER_PS], capture_output=True, text=True,
                           timeout=30, creationflags=_NOWIN)
        return parse_counter(p.stdout)
    except Exception:                                           # noqa: BLE001
        return {}


def device_memory() -> Optional[dict]:
    """The biggest GPU: {name, total_mib, free_mib}, from llama-server --list-devices; None if unknown."""
    try:
        from lucy.server import llama_check
        from lucy.llama_update import current_exe
        exe = current_exe()
        devs = llama_check.devices(str(exe), 0) if exe.is_file() else []
    except Exception:                                           # noqa: BLE001
        return None
    if not devs:
        return None
    d = max(devs, key=lambda x: x["total_mib"])
    return {"name": d["name"], "total_mib": d["total_mib"], "free_mib": d["free_mib"]}


def summary() -> dict:
    return {"device": device_memory(), "holders": holders(process_memory())}


if __name__ == "__main__":
    print(json.dumps(summary(), indent=1))
