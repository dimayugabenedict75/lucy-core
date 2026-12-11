"""What the PC is doing right now (plan V6 phase E1). One cheap sample every few seconds; privacy first.

A Sample has: the foreground app (process name, e.g. "Code.exe"), its window title (only when titles are allowed and
the app is not private), how many seconds since the last keyboard / mouse input, and whether a full-screen app or
game owns the screen. Never key contents, never screenshots, never what is typed.

Privacy rules (Settings > Awareness, runtime/data/awareness.json):
  * titles off -> no title is ever read;
  * a private app (password managers, banking, InPrivate / Incognito windows, plus the user's own list) -> its title
    is never read and it is stored as "private";
  * paused (the one-click pause) -> nothing is sampled at all.

The Windows calls are plain ctypes (user32 GetForegroundWindow / GetWindowTextW / GetWindowThreadProcessId /
GetLastInputInfo, psutil for the process name). Other systems and failures give an empty sample; tests pass a fake.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Callable, Optional

# never a title from these (matched against the process name and the title, case-insensitive)
PRIVATE_DEFAULT = ("keepass", "bitwarden", "1password", "lastpass", "dashlane", "enpass", "nordpass", "proton pass",
                   "inprivate", "incognito", "private browsing", "banking", "bank", "paypal", "wallet")


@dataclass
class Sample:
    t: float
    app: str = ""                     # process name ("Code.exe"), "private", or "" (nothing / unknown)
    title: str = ""                   # "" when titles are off or the app is private
    idle_s: float = 0.0               # seconds since the last keyboard / mouse input
    fullscreen: str = ""              # "" or what owns the screen (pc_state.fullscreen_state)
    side_app: str = ""                # V6 H: the biggest OTHER visible window (an ultrawide used as two screens)
    side_title: str = ""
    extra: dict = field(default_factory=dict)


def is_private(app: str, title: str, private: list) -> bool:
    hay = f"{app} {title}".lower()
    return any(p and p.lower() in hay for p in private)


def clean_title(title: str) -> str:
    """Titles are kept short and without anything that looks like a secret (an e-mail, a long token)."""
    t = " ".join(str(title or "").split())[:120]
    t = re.sub(r"[\w.+-]+@[\w-]+\.[\w.]+", "[email]", t)
    t = re.sub(r"\b[A-Za-z0-9_\-]{32,}\b", "[…]", t)
    return t


def make_sample(t: float, app: str, title: str, idle_s: float, fullscreen: str, *, titles: bool,
                private: list, side_app: str = "", side_title: str = "") -> Sample:
    """The privacy rules in one place (the Windows reader and the tests both go through here)."""
    app, side_app = str(app or ""), str(side_app or "")
    if side_app and is_private(side_app, side_title, private):
        side_app, side_title = "private", ""
    side_title = clean_title(side_title) if titles and side_app != "private" else ""
    if is_private(app, title, private):
        return Sample(t, "private", "", idle_s, fullscreen, side_app, side_title)
    return Sample(t, app, clean_title(title) if titles else "", float(idle_s), fullscreen, side_app, side_title)


# ----------------------------------------------------------------------------------------------- Windows
def _windows_raw(want_title: Callable[[str], bool] = lambda app: True) -> tuple:
    """(process name, window title, idle seconds) of the foreground window. The title is only read when
    want_title(process name) says so (titles allowed and the app not private)."""
    import ctypes
    from ctypes import wintypes
    user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32

    class LASTINPUTINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]
    lii = LASTINPUTINFO()
    lii.cbSize = ctypes.sizeof(LASTINPUTINFO)
    idle = 0.0
    if user32.GetLastInputInfo(ctypes.byref(lii)):
        idle = max(0.0, (kernel32.GetTickCount() - lii.dwTime) / 1000.0)
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return "", "", idle
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    name = ""
    try:
        import psutil
        name = psutil.Process(pid.value).name()
    except Exception:                                          # noqa: BLE001 - a process that just ended, no rights
        pass
    if not want_title(name):
        return name, "", idle
    n = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(min(n, 512) + 1)
    user32.GetWindowTextW(hwnd, buf, len(buf))
    return name, buf.value, idle


SIDE_MIN_SHARE = 0.2          # a side window must cover at least this much of the screen area to count


def _windows_side(fg_hwnd, want_title: Callable[[str], bool]) -> tuple:
    """V6 H: (process name, title) of the biggest OTHER visible window: an ultrawide used as two screens (code on the
    left, a video on the right). Only real, visible, not minimised, not cloaked app windows; at least SIDE_MIN_SHARE of
    the screen."""
    import ctypes
    from ctypes import wintypes
    user32, dwm = ctypes.windll.user32, ctypes.windll.dwmapi
    screen = max(1, user32.GetSystemMetrics(78) * user32.GetSystemMetrics(79))      # the virtual screen
    best = [0, None]

    def visit(hwnd, _):
        try:
            if hwnd == fg_hwnd or not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
                return True
            if user32.GetWindow(hwnd, 4):                     # GW_OWNER: dialogs, tool windows
                return True
            cloaked = ctypes.c_int(0)
            dwm.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked))   # DWMWA_CLOAKED
            if cloaked.value:
                return True
            r = wintypes.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(r))
            area = max(0, r.right - r.left) * max(0, r.bottom - r.top)
            if area > best[0] and user32.GetWindowTextLengthW(hwnd) > 0:
                best[0], best[1] = area, hwnd
        except Exception:                                     # noqa: BLE001
            pass
        return True
    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(visit)
    user32.EnumWindows(proc, 0)
    hwnd = best[1]
    if not hwnd or best[0] / screen < SIDE_MIN_SHARE:
        return "", ""
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    name = ""
    try:
        import psutil
        name = psutil.Process(pid.value).name()
    except Exception:                                         # noqa: BLE001
        return "", ""
    if not want_title(name):
        return name, ""
    buf = ctypes.create_unicode_buffer(min(user32.GetWindowTextLengthW(hwnd), 512) + 1)
    user32.GetWindowTextW(hwnd, buf, len(buf))
    return name, buf.value


def read_windows(now: float, *, titles: bool, private: list,
                 raw: Optional[Callable] = None, fullscreen: Optional[Callable[[], str]] = None,
                 side: Optional[Callable] = None) -> Sample:
    if raw is None and os.name != "nt":
        return Sample(now)

    def want_title(app: str) -> bool:                         # titles off / a private app: never read
        return titles and not is_private(app, "", private)
    try:
        app, title, idle = (raw or _windows_raw)(want_title)
    except Exception:                                          # noqa: BLE001
        return Sample(now)
    if fullscreen is None:
        from lucy import pc_state
        fullscreen = pc_state.fullscreen_state
    try:
        fs = fullscreen() or ""
    except Exception:                                          # noqa: BLE001
        fs = ""
    side_app = side_title = ""
    if not fs:                                                 # a fullscreen app has no side
        try:
            if side is not None:
                side_app, side_title = side(want_title)
            elif raw is None:
                import ctypes
                side_app, side_title = _windows_side(ctypes.windll.user32.GetForegroundWindow(), want_title)
        except Exception:                                      # noqa: BLE001
            side_app = side_title = ""
    if side_app and side_app == app and side_title == title:
        side_app = side_title = ""                             # the same window seen twice: no "side"
    return make_sample(now, app, title, idle, fs, titles=titles, private=private, side_app=side_app,
                       side_title=side_title)
