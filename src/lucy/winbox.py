"""winbox: a Windows Job Object around every program Lucy's code tools start (plan V3 item A2, batch 1).

Think of a Job Object as a box that Windows itself keeps closed. A process started inside the box, and everything that
process starts, stays inside it. Lucy can then:
  * stop the whole box at once (Stop button, timeout) - no orphan children left behind (old plan item K4);
  * cap memory and the number of processes in the box (the python tool may not start any program at all);
  * kill whatever is still in the box when the main program ends (python tool, run_tests), so a test run cannot leave
    a server or a stuck child behind;
  * block "log off / shut down", desktop switching and display/system-setting changes from inside (python, tests).

Step 2 (integrity): kinds with `integrity: low` start with a LOW-integrity token (set on the suspended process before
its first instruction). Windows then refuses every write to normal ("medium") files and folders, whatever the code
tries; only the scratch folder under %USERPROFILE%/AppData/LocalLow/Lucy/sandbox (low by default) is writable, and
TEMP/TMP point there. If the token cannot be lowered the program is killed (fail closed). The network stays open:
see docs/SANDBOX.md.

Settings: built-in DEFAULTS below, optionally overridden by `.core/sandbox.yaml` (an ask-first folder, so Lucy cannot
loosen them without asking), and `LUCY_SANDBOX=off` in the launcher's environment switches the box off completely.
On Linux/macOS (the test sandbox) every box is a no-op `Box` with active=False.

Kinds: "shell" (run_shell_command, git_remote), "python" (python tool), "tests" (run_tests), "tools" (self-written
user tools, selfdev/sandbox.py), "laneb" (self-development test suite, selfdev/lane_b.py).
"""
from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading
from typing import Any, Dict, List, Optional

log = logging.getLogger("lucy.winbox")

_WIN = os.name == "nt"
CREATE_SUSPENDED = 0x00000004

# leftovers: "kill" = when the main program ends, everything it left running in the box is killed;
#            "keep" = leftovers keep running (shell: "start notepad" must keep Notepad open). Stop/timeout always kill.
# memory_mb / max_processes / cpu_seconds: 0 = no limit. memory_mb counts the whole box (committed memory).
# ui_limits: block log off/shut down (ExitWindows), desktop switching, display and system-parameter changes.
# integrity: low = Windows refuses writes outside the scratch folder; medium = normal (writes follow the usual rules).
DEFAULTS: Dict[str, Any] = {
    "enabled": True,
    "shell":  {"memory_mb": 0,    "max_processes": 0,   "cpu_seconds": 0, "leftovers": "keep", "ui_limits": False,
               "integrity": "medium"},
    "python": {"memory_mb": 4096, "max_processes": 1,   "cpu_seconds": 0, "leftovers": "kill", "ui_limits": True,
               "integrity": "low"},
    "tests":  {"memory_mb": 8192, "max_processes": 128, "cpu_seconds": 0, "leftovers": "kill", "ui_limits": True,
               "integrity": "medium"},
    "tools":  {"memory_mb": 2048, "max_processes": 1,   "cpu_seconds": 0, "leftovers": "kill", "ui_limits": True,
               "integrity": "low"},
    "laneb":  {"memory_mb": 8192, "max_processes": 128, "cpu_seconds": 0, "leftovers": "kill", "ui_limits": True,
               "integrity": "medium"},
}
KINDS = ("shell", "python", "tests", "tools", "laneb")
CHOICES = {"leftovers": ("kill", "keep"), "integrity": ("low", "medium")}
_RID = {"low": 0x1000, "medium": 0x2000}                       # S-1-16-<rid>

# Job Object constants (winnt.h)
_JobObjectBasicAccountingInformation = 1
_JobObjectBasicUIRestrictions = 4
_JobObjectExtendedLimitInformation = 9
_LIMIT_JOB_TIME = 0x00000004
_LIMIT_ACTIVE_PROCESS = 0x00000008
_LIMIT_JOB_MEMORY = 0x00000200
_LIMIT_DIE_ON_UNHANDLED_EXCEPTION = 0x00000400
_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
_UILIMIT_SYSTEMPARAMETERS = 0x00000008
_UILIMIT_DISPLAYSETTINGS = 0x00000010
_UILIMIT_DESKTOP = 0x00000040
_UILIMIT_EXITWINDOWS = 0x00000080
UI_FLAGS = _UILIMIT_SYSTEMPARAMETERS | _UILIMIT_DISPLAYSETTINGS | _UILIMIT_DESKTOP | _UILIMIT_EXITWINDOWS
EXIT_CODE_KILLED = 0xC0DE   # exit code of processes stopped by Box.kill() (easy to spot in logs)


# --------------------------------------------------------------------------------------------------------- settings
_settings_cache: Optional[Dict[str, Any]] = None
_settings_lock = threading.Lock()


def _read_yaml() -> Dict[str, Any]:
    try:
        from lucy import paths
        p = paths.ROOT / ".core" / "sandbox.yaml"
        if not p.is_file():
            return {}
        import yaml
        data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        return data if isinstance(data, dict) else {}
    except Exception as e:                                         # noqa: BLE001 - a broken file never disables the box
        log.warning("winbox: .core/sandbox.yaml ignored (%s)", e)
        return {}


def merge(defaults: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    """DEFAULTS + the yaml file. Unknown keys and wrong types are ignored; the override can never add a new kind."""
    out = {"enabled": bool(defaults.get("enabled", True))}
    if isinstance(override.get("enabled"), bool):
        out["enabled"] = override["enabled"]
    for kind in KINDS:
        base = dict(defaults[kind])
        o = override.get(kind) if isinstance(override.get(kind), dict) else {}
        for key, val in base.items():
            new = o.get(key, val)
            if isinstance(val, bool):
                base[key] = new if isinstance(new, bool) else val
            elif isinstance(val, int):
                base[key] = max(0, int(new)) if isinstance(new, int) and not isinstance(new, bool) else val
            elif key in CHOICES:
                base[key] = new if new in CHOICES[key] else val
        out[kind] = base
    return out


def settings(reload: bool = False) -> Dict[str, Any]:
    """Read once per process (a change in .core/sandbox.yaml takes effect after a restart)."""
    global _settings_cache
    with _settings_lock:
        if _settings_cache is None or reload:
            s = merge(DEFAULTS, _read_yaml())
            if os.environ.get("LUCY_SANDBOX", "").strip().lower() in ("0", "off", "false", "no"):
                s["enabled"] = False
            _settings_cache = s
        return _settings_cache


def scratch_root():
    """The low-integrity scratch area. LocalLow is labelled low by Windows itself, so nothing needs relabelling."""
    from pathlib import Path
    override = os.environ.get("LUCY_SANDBOX_SCRATCH", "").strip()
    if override:
        return Path(override)
    home = Path(os.environ.get("USERPROFILE") or Path.home())
    return home / "AppData" / "LocalLow" / "Lucy" / "sandbox"


def scratch_dir(name: str = "tmp"):
    d = scratch_root() / name
    d.mkdir(parents=True, exist_ok=True)
    return d


def _inside(path: str, root) -> bool:
    a = os.path.normcase(os.path.abspath(str(path)))
    b = os.path.normcase(os.path.abspath(str(root)))
    return a == b or a.startswith(b.rstrip("\\/") + os.sep)


def wants_low(kind: str, integrity: Optional[str] = None) -> bool:
    """Will a program of this kind run at low integrity here (Windows, box enabled, setting low)?"""
    s = settings()
    k = kind if kind in KINDS else "shell"
    level = integrity if integrity in CHOICES["integrity"] else s[k].get("integrity", "medium")
    return bool(_WIN and s["enabled"] and level == "low")


def temp_parent(kind: str, integrity: Optional[str] = None):
    """Where a caller should create its temp folder for a program of this kind (None = the normal temp folder)."""
    return scratch_dir(kind) if wants_low(kind, integrity) else None


# ------------------------------------------------------------------------------------------------------ Win32 layer
class _Win32:
    """The real Windows calls (ctypes). Created only on Windows; everything else talks to it through Box."""

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes as W
        self.ctypes = ctypes

        class IO(ctypes.Structure):
            _fields_ = [(n, ctypes.c_ulonglong) for n in ("ReadOperationCount", "WriteOperationCount",
                                                          "OtherOperationCount", "ReadTransferCount",
                                                          "WriteTransferCount", "OtherTransferCount")]

        class BASIC(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                        ("LimitFlags", W.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", W.DWORD),
                        ("Affinity", ctypes.c_size_t), ("PriorityClass", W.DWORD), ("SchedulingClass", W.DWORD)]

        class EXT(ctypes.Structure):
            _fields_ = [("BasicLimitInformation", BASIC), ("IoInfo", IO), ("ProcessMemoryLimit", ctypes.c_size_t),
                        ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                        ("PeakJobMemoryUsed", ctypes.c_size_t)]

        class UI(ctypes.Structure):
            _fields_ = [("UIRestrictionsClass", W.DWORD)]

        class ACCT(ctypes.Structure):
            _fields_ = [("TotalUserTime", ctypes.c_int64), ("TotalKernelTime", ctypes.c_int64),
                        ("ThisPeriodTotalUserTime", ctypes.c_int64), ("ThisPeriodTotalKernelTime", ctypes.c_int64),
                        ("TotalPageFaultCount", W.DWORD), ("TotalProcesses", W.DWORD),
                        ("ActiveProcesses", W.DWORD), ("TotalTerminatedProcesses", W.DWORD)]

        class SIDATTR(ctypes.Structure):
            _fields_ = [("Sid", ctypes.c_void_p), ("Attributes", W.DWORD)]

        class TML(ctypes.Structure):
            _fields_ = [("Label", SIDATTR)]

        self.EXT, self.UI, self.ACCT, self.TML = EXT, UI, ACCT, TML
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
        k.CreateJobObjectW.restype = W.HANDLE
        k.SetInformationJobObject.argtypes = [W.HANDLE, ctypes.c_int, ctypes.c_void_p, W.DWORD]
        k.SetInformationJobObject.restype = W.BOOL
        k.QueryInformationJobObject.argtypes = [W.HANDLE, ctypes.c_int, ctypes.c_void_p, W.DWORD,
                                                ctypes.POINTER(W.DWORD)]
        k.QueryInformationJobObject.restype = W.BOOL
        k.AssignProcessToJobObject.argtypes = [W.HANDLE, W.HANDLE]
        k.AssignProcessToJobObject.restype = W.BOOL
        k.TerminateJobObject.argtypes = [W.HANDLE, W.UINT]
        k.TerminateJobObject.restype = W.BOOL
        k.CloseHandle.argtypes = [W.HANDLE]
        k.CloseHandle.restype = W.BOOL
        k.LocalFree.argtypes = [ctypes.c_void_p]
        k.LocalFree.restype = ctypes.c_void_p
        a = ctypes.WinDLL("advapi32", use_last_error=True)
        a.OpenProcessToken.argtypes = [W.HANDLE, W.DWORD, ctypes.POINTER(W.HANDLE)]
        a.OpenProcessToken.restype = W.BOOL
        a.ConvertStringSidToSidW.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_void_p)]
        a.ConvertStringSidToSidW.restype = W.BOOL
        a.SetTokenInformation.argtypes = [W.HANDLE, ctypes.c_int, ctypes.c_void_p, W.DWORD]
        a.SetTokenInformation.restype = W.BOOL
        a.GetTokenInformation.argtypes = [W.HANDLE, ctypes.c_int, ctypes.c_void_p, W.DWORD, ctypes.POINTER(W.DWORD)]
        a.GetTokenInformation.restype = W.BOOL
        a.GetLengthSid.argtypes = [ctypes.c_void_p]
        a.GetLengthSid.restype = W.DWORD
        a.GetSidSubAuthorityCount.argtypes = [ctypes.c_void_p]
        a.GetSidSubAuthorityCount.restype = ctypes.POINTER(ctypes.c_ubyte)
        a.GetSidSubAuthority.argtypes = [ctypes.c_void_p, W.DWORD]
        a.GetSidSubAuthority.restype = ctypes.POINTER(W.DWORD)
        self.a = a
        nt = ctypes.WinDLL("ntdll")
        nt.NtResumeProcess.argtypes = [W.HANDLE]
        nt.NtResumeProcess.restype = ctypes.c_long
        self.k, self.nt = k, nt

    def _err(self, what: str) -> OSError:
        code = self.ctypes.get_last_error()
        return OSError(code, f"{what} failed (Windows error {code})")

    def create(self, limits: Dict[str, Any]) -> int:
        h = self.k.CreateJobObjectW(None, None)
        if not h:
            raise self._err("CreateJobObject")
        try:
            info = self.EXT()
            b = info.BasicLimitInformation
            flags = _LIMIT_DIE_ON_UNHANDLED_EXCEPTION                 # no "program has stopped working" dialog waiting
            if limits.get("leftovers") == "kill":
                flags |= _LIMIT_KILL_ON_JOB_CLOSE
            if limits.get("memory_mb"):
                flags |= _LIMIT_JOB_MEMORY
                info.JobMemoryLimit = int(limits["memory_mb"]) * 1024 * 1024
            if limits.get("max_processes"):
                flags |= _LIMIT_ACTIVE_PROCESS
                b.ActiveProcessLimit = int(limits["max_processes"])
            if limits.get("cpu_seconds"):
                flags |= _LIMIT_JOB_TIME
                b.PerJobUserTimeLimit = int(limits["cpu_seconds"]) * 10_000_000   # 100 ns units
            b.LimitFlags = flags
            if not self.k.SetInformationJobObject(h, _JobObjectExtendedLimitInformation, self.ctypes.byref(info),
                                                  self.ctypes.sizeof(info)):
                raise self._err("SetInformationJobObject(limits)")
            if limits.get("ui_limits"):
                ui = self.UI(UI_FLAGS)
                if not self.k.SetInformationJobObject(h, _JobObjectBasicUIRestrictions, self.ctypes.byref(ui),
                                                      self.ctypes.sizeof(ui)):
                    raise self._err("SetInformationJobObject(ui)")
        except Exception:
            self.k.CloseHandle(h)
            raise
        return int(h)

    def assign(self, job: int, proc_handle: int) -> None:
        if not self.k.AssignProcessToJobObject(job, proc_handle):
            raise self._err("AssignProcessToJobObject")

    def resume(self, proc_handle: int) -> None:
        status = self.nt.NtResumeProcess(proc_handle)
        if status != 0:
            raise OSError(status, f"NtResumeProcess failed (status {status & 0xFFFFFFFF:#x})")

    def terminate(self, job: int, code: int) -> None:
        self.k.TerminateJobObject(job, code)

    def close(self, job: int) -> None:
        self.k.CloseHandle(job)

    def _token(self, proc_handle: int, access: int) -> int:
        from ctypes import wintypes as W
        tok = W.HANDLE()
        if not self.a.OpenProcessToken(proc_handle, access, self.ctypes.byref(tok)):
            raise self._err("OpenProcessToken")
        return tok.value

    def set_integrity(self, proc_handle: int, rid: int) -> None:
        """Lower the (still suspended) process's own token. Lowering needs no privilege; raising would."""
        c = self.ctypes
        tok = self._token(proc_handle, 0x0080 | 0x0008)          # TOKEN_ADJUST_DEFAULT | TOKEN_QUERY
        sid = c.c_void_p()
        try:
            if not self.a.ConvertStringSidToSidW(f"S-1-16-{rid}", c.byref(sid)):
                raise self._err("ConvertStringSidToSid")
            tml = self.TML()
            tml.Label.Sid = sid.value
            tml.Label.Attributes = 0x20                          # SE_GROUP_INTEGRITY
            size = c.sizeof(tml) + self.a.GetLengthSid(sid)
            if not self.a.SetTokenInformation(tok, 25, c.byref(tml), size):     # TokenIntegrityLevel
                raise self._err("SetTokenInformation(integrity)")
        finally:
            if sid.value:
                self.k.LocalFree(sid)
            self.k.CloseHandle(tok)

    def integrity_of(self, proc_handle: int) -> int:
        c = self.ctypes
        from ctypes import wintypes as W
        tok = self._token(proc_handle, 0x0008)                    # TOKEN_QUERY
        try:
            need = W.DWORD()
            self.a.GetTokenInformation(tok, 25, None, 0, c.byref(need))
            buf = c.create_string_buffer(max(int(need.value), c.sizeof(self.TML)))
            if not self.a.GetTokenInformation(tok, 25, buf, len(buf), c.byref(need)):
                raise self._err("GetTokenInformation(integrity)")
            sid = c.cast(buf, c.POINTER(self.TML)).contents.Label.Sid
            n = self.a.GetSidSubAuthorityCount(sid)[0]
            return int(self.a.GetSidSubAuthority(sid, n - 1)[0])
        finally:
            self.k.CloseHandle(tok)

    def active_processes(self, job: int) -> int:
        a = self.ACCT()
        if not self.k.QueryInformationJobObject(job, _JobObjectBasicAccountingInformation, self.ctypes.byref(a),
                                                self.ctypes.sizeof(a), None):
            raise self._err("QueryInformationJobObject")
        return int(a.ActiveProcesses)


_api_cache: Optional[Any] = None
_api_error = ""


def _default_api() -> Optional[Any]:
    global _api_cache, _api_error
    if not _WIN:
        return None
    if _api_cache is None and not _api_error:
        try:
            _api_cache = _Win32()
        except Exception as e:                                     # noqa: BLE001
            _api_error = f"{type(e).__name__}: {e}"
            log.warning("winbox: Job Objects unavailable (%s)", _api_error)
    return _api_cache


def venv_launcher() -> bool:
    """True when sys.executable is a Windows venv's python.exe: that file is a small launcher that starts the real
    python.exe as a CHILD, so a box needs room for one more process (else the python tool could not start at all)."""
    return _WIN and sys.prefix != sys.base_prefix


# ------------------------------------------------------------------------------------------------------------- Box
class Box:
    """One Job Object for one started program. active=False means "no box" (not Windows, switched off, or failed):
    every method is then a harmless no-op and callers fall back to their old behaviour (taskkill /T)."""

    def __init__(self, kind: str, limits: Optional[Dict[str, Any]] = None, api: Any = None,
                 enabled: Optional[bool] = None, integrity: Optional[str] = None,
                 overrides: Optional[Dict[str, Any]] = None) -> None:
        s = settings()
        self.kind = kind if kind in KINDS else "shell"
        self.limits = dict(limits if limits is not None else s[self.kind])
        self.limits.update({k: v for k, v in (overrides or {}).items() if k in self.limits})
        if integrity in CHOICES["integrity"]:
            self.limits["integrity"] = integrity
        self.limits.setdefault("integrity", "medium")
        self.api = api if api is not None else _default_api()
        on = s["enabled"] if enabled is None else enabled
        self.handle: Optional[int] = None
        self.active = False
        self.reason = ""
        self._lock = threading.Lock()
        # Low integrity is independent of the Job Object: wanted whenever the box is on and the api exists.
        self.low = bool(on and self.api is not None and self.limits["integrity"] == "low")
        self.lowered = False
        if not on:
            self.reason = "switched off (LUCY_SANDBOX=off or .core/sandbox.yaml)"
        elif self.api is None:
            self.reason = "not Windows" if not _WIN else f"Job Objects unavailable ({_api_error})"
        else:
            eff = dict(self.limits)
            if eff.get("max_processes") and venv_launcher():
                eff["max_processes"] = int(eff["max_processes"]) + 1
            try:
                self.handle = self.api.create(eff)
                self.active = True
            except Exception as e:                                 # noqa: BLE001
                self.reason = f"could not create the box ({e})"
                log.warning("winbox: %s box not created: %s", self.kind, e)

    @property
    def suspend_flag(self) -> int:
        """Creation flag for Popen: start suspended so not even the first instruction runs outside the box."""
        real = _WIN and self.api is not None and self.api is _api_cache
        return CREATE_SUSPENDED if (real and (self.active or self.low)) else 0

    def attach(self, proc: subprocess.Popen, resume: bool = False) -> None:
        """Put a just-started process in the box (then resume it if it was started suspended)."""
        proc._lucy_box = self                                       # kill_tree() looks for this
        handle = int(getattr(proc, "_handle", 0) or proc.pid)
        err: Optional[Exception] = None
        if self.active:
            try:
                self.api.assign(self.handle, handle)
            except Exception as e:                                 # noqa: BLE001
                err = e
        if self.low:
            try:
                self.api.set_integrity(handle, _RID["low"])
                self.lowered = True
            except Exception as e:
                # Fail CLOSED: this kind must not run with normal write rights.
                log.warning("winbox: could not lower %s process %s: %s - killed", self.kind, proc.pid, e)
                try:
                    proc.kill()
                finally:
                    self.close()
                raise OSError(f"the {self.kind} sandbox could not lower the program's rights ({e}); it was not run. "
                              "See docs/SANDBOX.md (set integrity: medium for this kind to run it anyway).") from e
        if resume:
            try:
                self.api.resume(handle)
            except Exception:
                try:
                    proc.kill()
                finally:
                    self.close()
                raise
        if err is not None:
            # Fail open: the program still runs, but without the box. Logged and reported by `lucy doctor`.
            self.reason = f"could not put the process in the box ({err})"
            log.warning("winbox: %s process %s runs WITHOUT a box: %s", self.kind, proc.pid, err)
            self._release()

    def kill(self) -> bool:
        """Stop every process in the box. True if the box did it (False: caller must fall back to taskkill)."""
        with self._lock:
            if not (self.active and self.handle):
                return False
            try:
                self.api.terminate(self.handle, EXIT_CODE_KILLED)
                return True
            except Exception as e:                                 # noqa: BLE001
                log.warning("winbox: terminate failed: %s", e)
                return False

    def active_processes(self) -> Optional[int]:
        with self._lock:
            if not (self.active and self.handle):
                return None
            try:
                return self.api.active_processes(self.handle)
            except Exception:                                      # noqa: BLE001
                return None

    def _release(self) -> None:
        with self._lock:
            h, self.handle, self.active = self.handle, None, False
        if h:
            try:
                self.api.close(h)
            except Exception:                                      # noqa: BLE001
                pass

    def close(self) -> None:
        """Done with the main program. With leftovers=kill, Windows now kills whatever is still in the box."""
        self._release()

    def describe(self) -> str:
        if not self.active:
            return f"no box: {self.reason}" + (", low integrity" if self.lowered else "")
        parts = []
        if self.lowered or self.low:
            parts.append("low integrity")
        if self.limits.get("memory_mb"):
            parts.append(f"memory {self.limits['memory_mb']} MB")
        if self.limits.get("max_processes"):
            parts.append(f"max {self.limits['max_processes']} process(es)")
        if self.limits.get("cpu_seconds"):
            parts.append(f"CPU {self.limits['cpu_seconds']} s")
        parts.append("leftovers killed" if self.limits.get("leftovers") == "kill" else "leftovers kept")
        return "box: " + ", ".join(parts)


def popen(argv: List[str], kind: str, *, integrity: Optional[str] = None, overrides: Optional[Dict[str, Any]] = None,
          **kwargs: Any) -> subprocess.Popen:
    """subprocess.Popen inside a new Box. Same arguments as Popen; the box is at `proc._lucy_box`.
    integrity / overrides change this one box (e.g. a user tool that needs files runs at medium)."""
    box = Box(kind, integrity=integrity, overrides=overrides)
    if box.low:
        env = dict(kwargs.get("env") if kwargs.get("env") is not None else os.environ)
        root = scratch_root()
        if not _inside(env.get("TEMP") or env.get("TMP") or "", root):   # caller's own temp under the scratch area stays
            tmp = str(scratch_dir(box.kind))
            env.update({"TEMP": tmp, "TMP": tmp, "TMPDIR": tmp})
        kwargs["env"] = env
    flag = box.suspend_flag
    if flag:
        kwargs["creationflags"] = int(kwargs.get("creationflags", 0)) | flag
    try:
        proc = subprocess.Popen(argv, **kwargs)
    except Exception:
        box.close()
        raise
    box.attach(proc, resume=bool(flag))
    return proc


def run(argv: List[str], kind: str, *, input: Optional[Any] = None, timeout: Optional[float] = None,
        integrity: Optional[str] = None, overrides: Optional[Dict[str, Any]] = None,
        **kwargs: Any) -> subprocess.CompletedProcess:
    """Like subprocess.run(capture_output=True) inside a Box. On timeout the whole box is killed, then
    subprocess.TimeoutExpired is raised (as subprocess.run does)."""
    kwargs.setdefault("stdout", subprocess.PIPE)
    kwargs.setdefault("stderr", subprocess.PIPE)
    kwargs["stdin"] = subprocess.PIPE if input is not None else kwargs.get("stdin", subprocess.DEVNULL)
    proc = popen(argv, kind, integrity=integrity, overrides=overrides, **kwargs)
    box = box_of(proc)
    try:
        try:
            out, err = proc.communicate(input, timeout)
        except subprocess.TimeoutExpired:
            if not (box and box.kill()):
                proc.kill()
            try:
                proc.communicate(timeout=10)
            except Exception:                                      # noqa: BLE001
                pass
            raise
        return subprocess.CompletedProcess(argv, proc.returncode, out, err)
    finally:
        if box:
            box.close()


def box_of(proc: Any) -> Optional[Box]:
    b = getattr(proc, "_lucy_box", None)
    return b if isinstance(b, Box) else None


def self_test(timeout: float = 10.0) -> Dict[str, Any]:
    """Used by `lucy doctor`: start a tiny program in a python-kind box and check Windows really holds it there."""
    if not _WIN:
        return {"ok": False, "detail": "not Windows"}
    if not settings()["enabled"]:
        return {"ok": False, "detail": "switched off (LUCY_SANDBOX=off or .core/sandbox.yaml)"}
    try:
        proc = popen([sys.executable, "-c", "import time; time.sleep(30)"], "python",
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception as e:                                         # noqa: BLE001
        return {"ok": False, "detail": f"could not start the test program: {e}"}
    box = box_of(proc)
    try:
        if box is None or not box.active:
            return {"ok": False, "detail": box.reason if box else "no box"}
        n = box.active_processes()
        if n not in (1, 2):                                        # 2 = venv launcher + the real python.exe
            return {"ok": False, "detail": f"box reports {n} processes, expected 1 or 2"}
        if box.low:
            rid = box.api.integrity_of(int(proc._handle))
            if rid != _RID["low"]:
                return {"ok": False, "detail": f"python box runs at integrity {rid:#x}, expected low (0x1000)"}
        box.kill()
        try:
            proc.wait(timeout)
        except subprocess.TimeoutExpired:
            return {"ok": False, "detail": "the box did not stop the test program"}
        detail = "Job Objects work: " + box.describe()
        if box.low:
            w = write_test(timeout)
            if not w["ok"]:
                return w
            detail += "; " + w["detail"]
        return {"ok": True, "detail": detail}
    finally:
        try:
            proc.kill()
        except Exception:                                          # noqa: BLE001
            pass
        if box:
            box.close()


_WRITE_TEST = (
    "import sys\n"
    "open(sys.argv[1], 'w').write('x')\n"
    "try:\n"
    "    open(sys.argv[2], 'w').write('x')\n"
    "    print('MEDIUM-WRITE-OK')\n"
    "except OSError:\n"
    "    print('MEDIUM-WRITE-REFUSED')\n")


def write_test(timeout: float = 20.0) -> Dict[str, Any]:
    """A low-integrity python must be able to write in the scratch folder and must be REFUSED in the normal temp."""
    import tempfile
    from pathlib import Path
    ok_file = scratch_dir("selftest") / f"ok-{os.getpid()}.txt"
    bad_file = Path(tempfile.gettempdir()) / f"lucy-lowtest-{os.getpid()}.txt"
    try:
        r = run([sys.executable, "-c", _WRITE_TEST, str(ok_file), str(bad_file)], "python", timeout=timeout, text=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        out = (r.stdout or "") + (r.stderr or "")
        if "MEDIUM-WRITE-REFUSED" in out and ok_file.exists():
            return {"ok": True, "detail": "low integrity works (scratch writable, normal folders refused)"}
        if "MEDIUM-WRITE-OK" in out:
            return {"ok": False, "detail": "a low-integrity program could write to a normal folder"}
        return {"ok": False, "detail": "the low-integrity write test failed: " + out.strip()[-300:]}
    except Exception as e:                                         # noqa: BLE001
        return {"ok": False, "detail": f"the low-integrity write test could not run: {e}"}
    finally:
        for f in (ok_file, bad_file):
            try:
                f.unlink()
            except OSError:
                pass
