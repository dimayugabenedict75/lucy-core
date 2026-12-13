"""Real facts about the PC Lucy runs on (plan V7 B2): no guessing.

The old `skills/hardware-stats.md` told her to run Linux commands (lscpu, free -h, nvidia-smi) on Windows; they
failed and she filled the gap with guesses. Here the harness reads the facts itself:

  static (cached for the session)  CPU, RAM modules, GPUs, Windows version, physical drives
                                   - one read-only PowerShell call (CIM / WMI), no shell command from the model
  live (fresh every call)          CPU / RAM / per-volume use (psutil), GPU load (Windows' "GPU Engine" counter),
                                   VRAM total / free (llama-server --list-devices, the numbers the model loader uses),
                                   GPU temperature (the D3DKMT adapter performance data Task Manager shows),
                                   drive temperature (Get-StorageReliabilityCounter, when Windows gives it without admin)

The user's decisions (session 9): temperatures only where Windows already has them (no sensor app, no driver);
CPU / RAM temperature: "no sensor", never a number. The facts are NOT in every prompt: she calls hardware_info.
Everything that could not be read is listed as "not measured" - the reply may not fill it in.
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from typing import Callable, Optional

_NOWIN = 0x08000000 if sys.platform == "win32" else 0

STATIC_PS = (
    "$ErrorActionPreference='SilentlyContinue';"
    "$o=[ordered]@{};"
    "$o.cpu=@(Get-CimInstance Win32_Processor | Select-Object Name,NumberOfCores,NumberOfLogicalProcessors,MaxClockSpeed);"
    "$o.ram=@(Get-CimInstance Win32_PhysicalMemory | Select-Object Capacity,Speed,ConfiguredClockSpeed,Manufacturer,PartNumber);"
    "$o.gpu=@(Get-CimInstance Win32_VideoController | Select-Object Name,DriverVersion,AdapterRAM,VideoProcessor);"
    "$o.os=@(Get-CimInstance Win32_OperatingSystem | Select-Object Caption,Version,BuildNumber);"
    "$o.drives=@(Get-PhysicalDisk | Select-Object FriendlyName,MediaType,BusType,Size,HealthStatus);"
    "$o | ConvertTo-Json -Depth 3 -Compress")
LIVE_PS = (
    "$ErrorActionPreference='SilentlyContinue';"
    "$o=[ordered]@{};"
    "$e=(Get-Counter '\\GPU Engine(*engtype_3D)\\Utilization Percentage').CounterSamples;"
    "$o.gpu_load=[math]::Round((($e | Measure-Object CookedValue -Sum).Sum),1);"
    "$o.disk_temps=@(Get-PhysicalDisk | ForEach-Object { $r = $_ | Get-StorageReliabilityCounter;"
    " [ordered]@{name=$_.FriendlyName; temp=$r.Temperature; wear=$r.Wear} });"
    "$o | ConvertTo-Json -Depth 3 -Compress")


def _ps(script: str, timeout: float = 25.0) -> dict:
    if sys.platform != "win32":
        return {}
    try:
        p = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script], capture_output=True,
                           text=True, timeout=timeout, creationflags=_NOWIN)
        return json.loads(p.stdout.strip() or "{}")
    except Exception:                                           # noqa: BLE001 - "not measured", never a guess
        return {}


def _list(v) -> list:
    if v is None:
        return []
    return v if isinstance(v, list) else [v]


def _gb(b) -> Optional[float]:
    try:
        return round(float(b) / 1024 ** 3, 1)
    except (TypeError, ValueError):
        return None


# ------------------------------------------------------------------------------------------- GPU temperature (D3DKMT)
def gpu_temperature_c() -> Optional[float]:
    """GPU temperature in deg C as Task Manager shows it (D3DKMT_ADAPTER_PERFDATA.Temperature, deci-Celsius). None if
    Windows does not report one (older Windows / driver, a non-WDDM 2.6 GPU) or on any error."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class LUID(ctypes.Structure):
            _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]

        class ADAPTERINFO(ctypes.Structure):
            _fields_ = [("hAdapter", wintypes.UINT), ("AdapterLuid", LUID), ("NumOfSources", wintypes.ULONG),
                        ("bPrecisePresentRegionsPreferred", wintypes.BOOL)]

        class ENUMADAPTERS2(ctypes.Structure):
            _fields_ = [("NumAdapters", wintypes.ULONG), ("pAdapters", ctypes.POINTER(ADAPTERINFO))]

        class PERFDATA(ctypes.Structure):
            _fields_ = [("PhysicalAdapterIndex", ctypes.c_uint32), ("MemoryFrequency", ctypes.c_uint64),
                        ("MaxMemoryFrequency", ctypes.c_uint64), ("MaxMemoryFrequencyOC", ctypes.c_uint64),
                        ("MemoryBandwidth", ctypes.c_uint64), ("PCIEBandwidth", ctypes.c_uint64),
                        ("FanRPM", wintypes.ULONG), ("Power", wintypes.ULONG), ("Temperature", wintypes.ULONG),
                        ("PowerStateOverride", ctypes.c_ubyte)]

        class QUERYADAPTERINFO(ctypes.Structure):
            _fields_ = [("hAdapter", wintypes.UINT), ("Type", ctypes.c_int), ("pPrivateDriverData", ctypes.c_void_p),
                        ("PrivateDriverDataSize", wintypes.UINT)]

        class CLOSEADAPTER(ctypes.Structure):
            _fields_ = [("hAdapter", wintypes.UINT)]

        gdi = ctypes.WinDLL("gdi32")
        e = ENUMADAPTERS2(0, None)
        if gdi.D3DKMTEnumAdapters2(ctypes.byref(e)) != 0 or not e.NumAdapters:
            return None
        arr = (ADAPTERINFO * e.NumAdapters)()
        e.pAdapters = ctypes.cast(arr, ctypes.POINTER(ADAPTERINFO))
        if gdi.D3DKMTEnumAdapters2(ctypes.byref(e)) != 0:
            return None
        best = None
        for a in arr[: e.NumAdapters]:
            pd = PERFDATA()
            pd.PhysicalAdapterIndex = 0
            q = QUERYADAPTERINFO(a.hAdapter, 62, ctypes.cast(ctypes.byref(pd), ctypes.c_void_p), ctypes.sizeof(pd))
            if gdi.D3DKMTQueryAdapterInfo(ctypes.byref(q)) == 0 and 0 < pd.Temperature < 1500:
                t = pd.Temperature / 10.0
                best = t if best is None else max(best, t)
            gdi.D3DKMTCloseAdapter(ctypes.byref(CLOSEADAPTER(a.hAdapter)))
        return best
    except Exception:                                           # noqa: BLE001
        return None


# ------------------------------------------------------------------------------------------- collecting
_STATIC: dict = {}


def static_facts(reader: Callable[[str], dict] = _ps, *, refresh: bool = False) -> dict:
    """CPU, RAM, GPUs, Windows, drives. Read once per session (they do not change while Lucy runs)."""
    if _STATIC and not refresh:
        return _STATIC
    raw = reader(STATIC_PS) or {}
    out = {"cpu": [{"name": str(c.get("Name") or "").strip(), "cores": c.get("NumberOfCores"),
                    "threads": c.get("NumberOfLogicalProcessors"), "max_mhz": c.get("MaxClockSpeed")}
                   for c in _list(raw.get("cpu"))],
           "ram_modules": [{"gb": _gb(m.get("Capacity")), "mhz": m.get("ConfiguredClockSpeed") or m.get("Speed"),
                            "maker": str(m.get("Manufacturer") or "").strip(), "part": str(m.get("PartNumber") or "").strip()}
                           for m in _list(raw.get("ram"))],
           "gpus": [{"name": str(g.get("Name") or "").strip(), "driver": g.get("DriverVersion")}
                    for g in _list(raw.get("gpu"))],
           "windows": " ".join(str(x) for x in ((_list(raw.get("os")) or [{}])[0].get("Caption"),
                                                (_list(raw.get("os")) or [{}])[0].get("BuildNumber")) if x),
           "drives": [{"name": str(d.get("FriendlyName") or "").strip(), "type": d.get("MediaType"),
                       "bus": d.get("BusType"), "gb": _gb(d.get("Size")), "health": d.get("HealthStatus")}
                      for d in _list(raw.get("drives"))],
           "read_at": time.strftime("%Y-%m-%d %H:%M")}
    out["ram_total_gb"] = round(sum(m["gb"] or 0 for m in out["ram_modules"]), 1) or None
    if out["cpu"] or out["gpus"]:
        _STATIC.clear()
        _STATIC.update(out)
    return out


def live_facts(reader: Callable[[str], dict] = _ps, *, psutil_mod=None, vram: Optional[Callable] = None,
               gpu_temp: Optional[Callable] = None) -> dict:
    out: dict = {"read_at": time.strftime("%Y-%m-%d %H:%M:%S")}
    try:
        ps = psutil_mod
        if ps is None:
            import psutil as ps                                       # noqa: N813
        vm = ps.virtual_memory()
        out["cpu_percent"] = ps.cpu_percent(interval=0.4)
        out["ram"] = {"used_gb": _gb(vm.total - vm.available), "total_gb": _gb(vm.total), "percent": vm.percent}
        vols = []
        for p in ps.disk_partitions(all=False):
            if "cdrom" in (p.opts or "") or not p.fstype:
                continue
            try:
                u = ps.disk_usage(p.mountpoint)
            except OSError:
                continue
            vols.append({"drive": p.mountpoint.rstrip("\\/"), "free_gb": _gb(u.free), "total_gb": _gb(u.total),
                         "percent": u.percent})
        out["volumes"] = vols
    except Exception:                                                  # noqa: BLE001
        pass
    raw = reader(LIVE_PS) or {}
    if raw.get("gpu_load") is not None:
        out["gpu_load_percent"] = raw.get("gpu_load")
    temps = [{"drive": str(d.get("name") or "").strip(), "temp_c": d.get("temp"), "wear_percent": d.get("wear")}
             for d in _list(raw.get("disk_temps")) if d.get("temp")]
    if temps:
        out["drive_temps"] = temps
    try:
        if vram is None:
            from lucy.gpu_usage import device_memory as vram
        dm = vram()
        if dm:
            out["vram"] = {"gpu": dm.get("name"), "total_gb": round(dm["total_mib"] / 1024, 1),
                           "free_gb": round(dm["free_mib"] / 1024, 1)}
    except Exception:                                                  # noqa: BLE001
        pass
    t = (gpu_temp or gpu_temperature_c)()
    if t is not None:
        out["gpu_temp_c"] = round(float(t), 1)
    return out


NEVER = ("CPU temperature and RAM temperature: Windows has no sensor reading for them on this PC (do not estimate).",)


def report(part: str = "all", *, static: Optional[dict] = None, live: Optional[dict] = None) -> str:
    """The tool's answer: compact lines, a time stamp, and what was NOT measured (so she cannot fill it in)."""
    part = (part or "all").lower()
    s = static if static is not None else static_facts()
    lv = live if live is not None else live_facts()
    lines, missing = [f"Measured on this PC at {lv.get('read_at') or time.strftime('%H:%M')} (static facts read "
                      f"{s.get('read_at', '?')}):"], []
    if part in ("all", "cpu"):
        for c in s.get("cpu") or []:
            lines.append(f"CPU: {c['name']} - {c['cores']} cores / {c['threads']} threads, up to {c['max_mhz']} MHz")
        if not s.get("cpu"):
            missing.append("CPU model")
        if lv.get("cpu_percent") is not None:
            lines.append(f"CPU load now: {lv['cpu_percent']}%")
    if part in ("all", "ram", "memory"):
        if s.get("ram_total_gb"):
            mods = s.get("ram_modules") or []
            lines.append(f"RAM: {s['ram_total_gb']} GB installed ({len(mods)} module(s)" +
                         (f", {mods[0]['mhz']} MHz" if mods and mods[0].get("mhz") else "") + ")")
        if lv.get("ram"):
            r = lv["ram"]
            lines.append(f"RAM in use now: {r['used_gb']} of {r['total_gb']} GB ({r['percent']}%)")
        if not s.get("ram_total_gb") and not lv.get("ram"):
            missing.append("RAM")
    if part in ("all", "gpu", "vram"):
        for g in s.get("gpus") or []:
            lines.append(f"GPU: {g['name']} (driver {g['driver']})")
        if not s.get("gpus"):
            missing.append("GPU model")
        if lv.get("vram"):
            v = lv["vram"]
            lines.append(f"VRAM: {v['total_gb']} GB total, {v['free_gb']} GB free now ({v['gpu']})")
        else:
            missing.append("VRAM numbers")
        if lv.get("gpu_load_percent") is not None:
            lines.append(f"GPU load now (3D engine): {lv['gpu_load_percent']}%")
        if lv.get("gpu_temp_c") is not None:
            lines.append(f"GPU temperature now: {lv['gpu_temp_c']} C")
        else:
            missing.append("GPU temperature (Windows did not report one)")
    if part in ("all", "disk", "disks", "storage"):
        for d in s.get("drives") or []:
            lines.append(f"Drive: {d['name']} - {d['gb']} GB {d['type'] or ''} {d['bus'] or ''}, health {d['health']}")
        for v in lv.get("volumes") or []:
            lines.append(f"Volume {v['drive']} {v['free_gb']} GB free of {v['total_gb']} GB ({v['percent']}% used)")
        for t in lv.get("drive_temps") or []:
            lines.append(f"Drive temperature: {t['drive']} {t['temp_c']} C")
        if not lv.get("drive_temps"):
            missing.append("drive temperatures (Windows did not report them without admin rights)")
    if part == "all" and s.get("windows"):
        lines.append(f"Windows: {s['windows']}")
    lines.append("Not measured: " + "; ".join(missing + list(NEVER)) + " Say 'not measured' for these, never a guess.")
    return "\n".join(lines)
