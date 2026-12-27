"""Room lights through OpenRGB (plan V6 phase F). Lucy controls the RGB like the OpenRGB app does: every device and
zone, colours, modes, her OWN scenes (saved in Lucy and as OpenRGB profiles), the user's OpenRGB profiles, all off.

How it stays reliable (the user's earlier try with another agent was flaky):
  * the proven `openrgb-python` client speaks the SDK protocol (port 6742); nothing is hand-rolled;
  * if nothing answers, Lucy starts OpenRGB HEADLESS (`OpenRGB.exe --server`, no window) and waits for it;
  * every call runs in a worker thread with a timeout; a broken connection is dropped and rebuilt on the next call;
  * before her first change in a session she saves the current lights as the OpenRGB profile "Lucy backup", so
    "restore" always brings back the user's own lighting;
  * safety: brightness cap, at most a few changes per second, modes that flash / strobe are refused unless allowed
    (photosensitivity), and the mood link never touches the lights while a fullscreen game runs.

Settings: runtime/data/room.json  {"lights": true, "openrgb_exe": "", "host": "127.0.0.1", "port": 6742,
"max_brightness": 100, "allow_flashing": false, "mood_link": false, "user_profile": ""}.
"""
from __future__ import annotations

import difflib
import json
import logging
import os
import re
import socket
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable, Optional

log = logging.getLogger("lucy.core.room")

DEFAULTS = {"lights": True, "openrgb_exe": "", "host": "127.0.0.1", "port": 6742, "max_brightness": 100,
            "allow_flashing": False, "mood_link": False, "user_profile": "",
            "fans": True, "fancontrol_exe": "", "fan_profile": "",
            "room_tone": True, "tone_map": {}}       # V7 E2: the room the user chose colours her tone a little
BACKUP_PROFILE = "Lucy backup"
FLASHING = re.compile(r"strobe|flash|blink|police|lightning|stroboscop", re.I)
MIN_CHANGE_S = 0.3                         # no more than ~3 light changes a second (photosensitivity)
CALL_TIMEOUT_S = 10.0
START_WAIT_S = 25.0                        # OpenRGB scans the devices when it starts
EXE_GUESSES = (r"C:\Program Files\OpenRGB\OpenRGB.exe", r"C:\Program Files (x86)\OpenRGB\OpenRGB.exe",
               os.path.expandvars(r"%LOCALAPPDATA%\Programs\OpenRGB\OpenRGB.exe"),
               os.path.expandvars(r"%USERPROFILE%\OpenRGB\OpenRGB.exe"))
NAMED = {"red": "ff0000", "green": "00ff00", "blue": "0000ff", "white": "ffffff", "black": "000000", "off": "000000",
         "purple": "8000ff", "violet": "8a2be2", "pink": "ff4fa3", "magenta": "ff00ff", "cyan": "00ffff",
         "teal": "00a0a0", "orange": "ff7a00", "amber": "ffb000", "yellow": "ffff00", "gold": "ffc400",
         "warm white": "ffd8a8", "cool white": "dfefff",
         # everyday names (V8 C2)
         "lime": "32ff00", "navy": "000080", "sky blue": "50b4ff", "baby blue": "89cff0", "royal blue": "2850ff",
         "turquoise": "30d5c8", "aqua": "00ffff", "mint": "3dffa0", "emerald": "00c957", "olive": "808000",
         "maroon": "800000", "crimson": "dc143c", "scarlet": "ff2400", "coral": "ff7f50", "salmon": "fa8072",
         "peach": "ffb07c", "hot pink": "ff1493", "rose": "ff007f", "lavender": "b57edc", "indigo": "4b0082",
         "lilac": "c8a2c8", "plum": "8e4585", "brown": "8b4513", "beige": "f5deb3", "silver": "c0c0c0",
         "gray": "808080", "grey": "808080", "ice blue": "99ffff", "blood red": "8a0303"}


class RoomSettings:
    def __init__(self, path: Path):
        self.path = Path(path)

    def load(self) -> dict:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            d = d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            d = {}
        out = {**DEFAULTS, **{k: v for k, v in d.items() if k in DEFAULTS}}
        out["max_brightness"] = max(5, min(100, int(out.get("max_brightness") or 100)))
        out["port"] = int(out.get("port") or 6742)
        return out

    def save(self, changes: dict) -> dict:
        cur = self.load()
        cur.update({k: v for k, v in (changes or {}).items() if k in DEFAULTS})
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(cur, indent=1), encoding="utf-8")
        tmp.replace(self.path)
        return self.load()


def _n(name) -> str:
    """I1: a device / zone / mode / profile name from OpenRGB, as one short clean line (it lands in her prompt)."""
    from lucy.untrusted import clean_line
    return clean_line(name, 60)


def _to_hex(s: str) -> str:
    """A name, #rgb, #rrggbb, or "light ..." / "dark ..." of a name -> rrggbb (else the text unchanged)."""
    if re.fullmatch(r"#[0-9a-f]{3}", s):
        return "".join(c * 2 for c in s[1:])
    name = " ".join(re.sub(r"[-_]", " ", s).split())
    if name in NAMED:
        return NAMED[name]
    shade, _, base = name.partition(" ")
    if shade in ("light", "dark") and base in NAMED:
        channels = (int(NAMED[base][i:i + 2], 16) for i in (0, 2, 4))
        return "".join(f"{(c + 255) // 2 if shade == 'light' else c // 2:02x}" for c in channels)
    return s.lstrip("#")


def parse_color(value, max_brightness: int = 100) -> tuple:
    """'#ff8800' / 'ff8800' / 'warm white' / [r, g, b] -> (r, g, b), scaled down to the brightness cap."""
    if isinstance(value, (list, tuple)) and len(value) == 3:
        r, g, b = (max(0, min(255, int(x))) for x in value)
    else:
        s = str(value or "").strip().lower()
        s = _to_hex(s)
        if not re.fullmatch(r"[0-9a-f]{6}", s):
            close = difflib.get_close_matches(str(value).lower(), list(NAMED), n=4, cutoff=0.4)
            near = ", ".join(close) if close else "red, blue, green, purple, warm white"
            raise ValueError(f"not a colour: {value!r} (use #rrggbb, or a name such as: {near})")
        r, g, b = int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)
    k = max(5, min(100, int(max_brightness))) / 100
    return round(r * k), round(g * k), round(b * k)


def running_openrgb() -> str:
    """The exe path of a running OpenRGB (the window you opened, or the headless server), else ""."""
    try:
        import psutil
        for p in psutil.process_iter(["name", "exe"]):
            if str(p.info.get("name") or "").lower() == "openrgb.exe":
                return p.info.get("exe") or "running"
    except Exception:                                              # noqa: BLE001
        pass
    return ""


def find_exe(configured: str = "") -> str:
    """OpenRGB.exe: the setting, a running OpenRGB, PATH, winget's package folder, the usual install folders."""
    import glob
    import shutil
    cands = [configured] if configured else []
    run = running_openrgb()
    if run and run != "running":
        cands.append(run)
    cands.append(shutil.which("OpenRGB") or "")
    cands += list(EXE_GUESSES)
    for pattern in (r"%LOCALAPPDATA%\Microsoft\WinGet\Packages\*OpenRGB*\**\OpenRGB.exe",
                    r"%ProgramFiles%\*OpenRGB*\**\OpenRGB.exe", r"%USERPROFILE%\Downloads\*OpenRGB*\**\OpenRGB.exe",
                    r"C:\*OpenRGB*\**\OpenRGB.exe", r"D:\*OpenRGB*\**\OpenRGB.exe"):
        try:
            cands += sorted(glob.glob(os.path.expandvars(pattern), recursive=True))[:3]
        except OSError:
            pass
    for p in cands:
        if p and Path(p).is_file():
            return str(p)
    return ""


class Lights:
    """One OpenRGB connection with reconnects, timeouts and Lucy's scenes."""

    def __init__(self, runtime: Path, *, client_factory: Optional[Callable] = None,
                 starter: Optional[Callable] = None, clock: Callable[[], float] = time.monotonic):
        self.data = Path(runtime) / "data"
        self.settings = RoomSettings(self.data / "room.json")
        self.scenes_path = self.data / "rgb_scenes.json"
        self._factory = client_factory           # tests pass a fake; None = openrgb-python
        self._starter = starter                  # tests pass a fake; None = start OpenRGB.exe --server
        self.clock = clock
        self._client = None
        self._lock = threading.RLock()
        self._last_change = 0.0
        self._backed_up = False
        self.current_scene = ""
        self.scene_by = ""                       # V7 E2: "user" (asked / chat) or "mood" (the mood link, her own choice)
        self.last_color = ""                     # V7 E2: the last colour set on ALL devices

    # ------------------------------------------------------------------------------------------ connection
    def _make_client(self, s: dict):
        if self._factory is not None:
            return self._factory(s["host"], s["port"])
        try:
            from openrgb import OpenRGBClient
        except ImportError as e:
            raise RuntimeError("openrgb-python is not installed: run  .venv\\Scripts\\python -m pip install "
                               "openrgb-python==0.3.8") from e
        return OpenRGBClient(s["host"], s["port"], "Lucy")

    def _port_open(self, s: dict) -> bool:
        try:
            with socket.create_connection((s["host"], s["port"]), timeout=1.0):
                return True
        except OSError:
            return False

    def _start_openrgb(self, s: dict) -> None:
        if self._starter is not None:
            self._starter(s)
            return
        if running_openrgb():
            raise RuntimeError(f"OpenRGB is open but its SDK server is off (nothing answers on port {s['port']}): in "
                               "OpenRGB open the SDK Server tab and click Start Server, or close OpenRGB and Lucy "
                               "starts it headless")
        exe = find_exe(s.get("openrgb_exe", ""))
        if not exe:
            raise RuntimeError("OpenRGB.exe was not found: set its full path as openrgb_exe in runtime/data/room.json "
                               "(.\\lucy.ps1 room shows what Lucy finds)")
        flags = 0x08000000 if os.name == "nt" else 0              # CREATE_NO_WINDOW: headless, no console
        subprocess.Popen([exe, "--server", "--server-port", str(s["port"])], cwd=str(Path(exe).parent),
                         creationflags=flags, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        log.info("lights: started OpenRGB headless: %s --server --server-port %s", exe, s["port"])
        end = time.monotonic() + START_WAIT_S
        while time.monotonic() < end and not self._port_open(s):
            time.sleep(0.5)
        if not self._port_open(s):
            raise RuntimeError(f"started {exe} --server, but nothing answers on port {s['port']} after "
                               f"{int(START_WAIT_S)} s (another program holding the port? a firewall prompt?)")

    def client(self):
        """A working client (connects, and starts OpenRGB headless if nothing answers)."""
        with self._lock:
            if self._client is not None:
                return self._client
            s = self.settings.load()
            if not s.get("lights", True):
                raise RuntimeError("room lights are switched off (Settings > Awareness > Room)")
            if self._factory is None and not self._port_open(s):
                self._start_openrgb(s)
            self._client = self._make_client(s)
            return self._client

    def drop(self) -> None:
        with self._lock:
            c, self._client = self._client, None
        try:
            if c is not None:
                c.disconnect()
        except Exception:                                          # noqa: BLE001
            pass

    def _call(self, fn: Callable, change: bool = False):
        """fn(client) with one reconnect on a broken connection."""
        for attempt in (1, 2):
            try:
                c = self.client()
                if change:
                    self._before_change(c)
                    c = self.client()              # a fresh one if the backup save closed it (V8 C3)
                return fn(c)
            except (OSError, ConnectionError, BrokenPipeError, TimeoutError) as e:
                self.drop()
                if attempt == 2:
                    raise RuntimeError(f"OpenRGB connection failed: {e}") from e

    def _before_change(self, c) -> None:
        wait = MIN_CHANGE_S - (self.clock() - self._last_change)
        if wait > 0:
            time.sleep(wait)
        self._last_change = self.clock()
        if not self._backed_up:                                    # the user's lighting, kept for "restore"
            try:
                c.save_profile(BACKUP_PROFILE)
                self.drop()                            # V8 C3: a profile call can leave the connection stuck
            except Exception as e:                                 # noqa: BLE001 - an old OpenRGB without profiles
                log.warning("lights: could not save the backup profile: %s", e)
            self._backed_up = True

    # ------------------------------------------------------------------------------------------ reading
    def status(self) -> dict:
        def read(c):
            try:
                c.update()
            except Exception:                                      # noqa: BLE001
                pass
            devs = []
            for i, d in enumerate(c.devices):
                devs.append({"index": i, "name": _n(d.name), "type": _n(getattr(d.type, "name", d.type)),
                             "modes": [_n(m.name) for m in d.modes][:24],
                             "mode": _n(d.modes[d.active_mode].name) if d.modes else "",
                             "zones": [_n(z.name) for z in d.zones], "leds": len(d.leds)})
            try:
                profiles = list(dict.fromkeys(_plain(_n(p.name)) for p in c.profiles))
            except Exception:                                      # noqa: BLE001
                profiles = []
            return {"devices": devs, "openrgb_profiles": profiles}
        out = self._call(read)
        out["scenes"] = sorted(self.scenes())
        out["current_scene"] = self.current_scene
        return out

    # ------------------------------------------------------------------------------------------ changing
    def _devices(self, c, device: str = ""):
        devs = list(c.devices)
        if not device:
            return devs
        want = device.lower()
        want = {"ram": "dram", "memory": "dram", "graphics card": "gpu", "video card": "gpu"}.get(want, want)
        hit = [d for d in devs if want in d.name.lower() or want == str(getattr(d.type, "name", d.type)).lower()]
        if not hit:
            raise ValueError(f"no device like {device!r}; devices: " + ", ".join(d.name for d in devs))
        return hit

    def set(self, color=None, device: str = "", zone: str = "", mode: str = "", brightness: Optional[int] = None,
            speed: Optional[int] = None) -> str:
        s = self.settings.load()
        cap = min(s["max_brightness"], int(brightness) if brightness is not None else 100)
        rgb = parse_color(color, cap) if color is not None else None
        if mode and FLASHING.search(mode) and not s.get("allow_flashing"):
            raise ValueError(f"mode {mode!r} flashes; it is off for photosensitivity (allow_flashing in room.json)")

        skipped = []

        def apply(c):
            from_lib = _color_cls()
            done = []
            for d in self._devices(c, device):
                m = next((x for x in d.modes if x.name.lower() == mode.lower()), None) if mode else None
                if mode and m is None:
                    if device:                             # she named this device: tell her what it can do
                        modes = ", ".join(x.name for x in d.modes)
                        raise ValueError(f"{d.name} has no mode {mode!r}; it has: {modes}")
                    skipped.append(d.name)                 # "all devices": this one just gets the colour
                if m is not None:
                    if speed is not None and hasattr(m, "speed"):
                        try:
                            m.speed = int(speed)
                        except Exception:                          # noqa: BLE001
                            pass
                    d.set_mode(m)
                elif rgb is not None or mode:
                    _set_direct(d)
                if rgb is not None:
                    col = from_lib(*rgb)
                    zs = [z for z in d.zones if zone.lower() in z.name.lower()] if zone else None
                    if zone and not zs:
                        zones = ", ".join(z.name for z in d.zones)
                        raise ValueError(f"{d.name} has no zone like {zone!r}; zones: {zones}")
                    for target in (zs or [d]):
                        target.set_color(col)
                done.append(d.name)
            return done
        names = self._call(apply, change=True)
        self.current_scene, self.scene_by = "", "user"
        if color is not None and not device and not zone:
            self.last_color = str(color)
        what = f"#{rgb[0]:02x}{rgb[1]:02x}{rgb[2]:02x}" if rgb is not None else ""
        note = f" ({', '.join(skipped)} cannot do {mode}: plain colour there)" if skipped else ""
        return f"Lights: {(mode + ' ') if mode else ''}{what} on {', '.join(names)}".strip() + note

    def off(self, device: str = "") -> str:
        def apply(c):
            if device:
                col = _color_cls()(0, 0, 0)
                for d in self._devices(c, device):
                    _set_direct(d)
                    d.set_color(col)
            else:
                c.clear()
            return True
        self._call(apply, change=True)
        self.current_scene, self.scene_by, self.last_color = "off", "user", ""
        return "Lights off" + (f" on {device}" if device else "") + "."

    # ------------------------------------------------------------------------------------------ scenes / profiles
    def scenes(self) -> dict:
        try:
            d = json.loads(self.scenes_path.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def save_scene(self, name: str, spec: dict, also_openrgb: bool = True) -> str:
        """spec: {"all": colour, "mode": mode?} or {"devices": {"<device>": {"color": .., "mode": .., "zones":
        {"<zone>": colour}}}}. It is applied now, kept in Lucy and (also_openrgb) saved as an OpenRGB profile."""
        name = " ".join(str(name or "").split())[:40]
        if not name or name == BACKUP_PROFILE:
            raise ValueError("give the scene a name")
        self.apply_spec(spec)
        all_ = self.scenes()
        all_[name] = {"spec": spec, "made": int(time.time())}
        self.data.mkdir(parents=True, exist_ok=True)
        self.scenes_path.write_text(json.dumps(all_, indent=1), encoding="utf-8")
        if also_openrgb:
            try:
                self._call(lambda c: c.save_profile(name))
                self.drop()
            except Exception as e:                                 # noqa: BLE001
                log.warning("lights: scene kept in Lucy, OpenRGB profile not saved: %s", e)
        self.current_scene, self.scene_by = name, "user"
        return f"Scene '{name}' saved and on."

    def apply_spec(self, spec: dict) -> None:
        if not isinstance(spec, dict) or not spec:
            raise ValueError("a scene needs colours: {\"all\": \"#ff8800\"} or {\"devices\": {...}}")
        if spec.get("off"):
            self.off()
            return
        if "all" in spec or "mode" in spec:
            self.set(color=spec.get("all"), mode=spec.get("mode", ""), brightness=spec.get("brightness"))
        for dev, d in (spec.get("devices") or {}).items():
            d = d if isinstance(d, dict) else {"color": d}
            if d.get("color") is not None or d.get("mode"):
                self.set(color=d.get("color"), device=dev, mode=d.get("mode", ""), brightness=d.get("brightness"))
            for zone, col in (d.get("zones") or {}).items():
                self.set(color=col, device=dev, zone=zone, brightness=d.get("brightness"))

    def load(self, name: str) -> str:
        """One of her scenes, else an OpenRGB profile (the user's own or hers) by that name."""
        sc = self.scenes()
        key = next((k for k in sc if k.lower() == str(name).lower()), None)
        if key:
            self.apply_spec(sc[key]["spec"])
            self.current_scene, self.scene_by = key, "user"
            return f"Scene '{key}' on."

        def load_profile(c):
            names = sorted({_plain(p.name) for p in c.profiles})
            hit = _profile(c, name)
            if not hit:
                raise ValueError(f"no scene or OpenRGB profile {name!r}; scenes: {', '.join(sc) or '-'}; "
                                 f"profiles: {', '.join(names) or '-'}")
            c.load_profile(hit)
            return hit
        hit = self._call(load_profile, change=True)
        self.drop()                                    # V8 C3 (openrgb-python issue 98)
        self.current_scene, self.scene_by = hit, "user"
        return f"OpenRGB profile '{hit}' on."

    def delete(self, name: str) -> str:
        sc = self.scenes()
        key = next((k for k in sc if k.lower() == str(name).lower()), None)
        if not key:
            raise ValueError(f"no scene {name!r} (she can only delete her own scenes)")
        del sc[key]
        self.scenes_path.write_text(json.dumps(sc, indent=1), encoding="utf-8")
        try:
            self._call(lambda c: c.delete_profile(_profile(c, key) or key))
        except Exception:                                          # noqa: BLE001
            pass
        return f"Scene '{key}' deleted."

    def restore(self) -> str:
        """The user's own lighting: their chosen profile, else the backup taken before her first change."""
        s = self.settings.load()
        target = s.get("user_profile") or BACKUP_PROFILE
        try:
            self._call(lambda c: c.load_profile(_profile(c, target) or target))
            self.drop()
        except Exception as e:                                     # noqa: BLE001
            raise RuntimeError(f"could not restore '{target}': {e}") from e
        self.current_scene = ""
        return f"Your lighting is back ('{target}')."


def _plain(name: str) -> str:
    """OpenRGB 1.x lists older profiles with their file ending ("Purple.orp")."""
    return name[:-4] if name.lower().endswith(".orp") else name


def _profile(c, name: str) -> str:
    """The server's own name for the profile `name` (an exact match first), else ""."""
    names = [p.name for p in c.profiles]
    want = str(name).lower()
    return (next((n for n in names if n.lower() == want), "")
            or next((n for n in names if _plain(n).lower() == _plain(want)), ""))


def _color_cls():
    try:
        from openrgb.utils import RGBColor
        return RGBColor
    except ImportError:                                            # tests: a plain tuple stands in
        return lambda r, g, b: (r, g, b)


def _set_direct(d) -> None:
    """Static colours need a mode that shows them: "Direct" (or "Static") when the device has it."""
    for name in ("direct", "static", "custom"):
        m = next((x for x in d.modes if x.name.lower() == name), None)
        if m is not None:
            try:
                if d.modes[d.active_mode].name.lower() != name:
                    d.set_mode(m)
            except Exception:                                      # noqa: BLE001
                pass
            return
