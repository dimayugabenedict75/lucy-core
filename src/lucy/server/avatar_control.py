"""Lucy Avatar (plan V4 phase 1): start, stop and talk to `lucy_avatar`, the Live2D Bridge built into Lucy Core.

lucy_avatar runs in embedded mode: no window, no tray; just its HTTP/WS server on 127.0.0.1 (ports.AVATAR). Lucy's
page shows the model in an iframe at /avatar/ (routes_avatar.py proxies it, so the phone works too). Per launch Lucy
makes a fresh API token and renderer secret and hands them over in the environment (never written to a file):

    LIVE2D_BRIDGE_TOKEN      required on /api/* of the bridge (Lucy's server-side calls send it)
    LIVE2D_BRIDGE_SECRET     the renderer cookie (lb_r); Lucy's proxy adds it, the browser never sees it
    LIVE2D_BRIDGE_DATA_DIR   runtime/avatar: the bridge's state.json and bridge.log, apart from the standalone widget

Files (paths relative to the project):
    lucy_avatar/target/release/lucy_avatar(.exe)   built with `.\\lucy.ps1 avatar build` (cargo)
    lucy_avatar/web/vendor/*.js                    Cubism 5 Core + Framework, fetched by fetch_vendor.ps1
    lucy_avatar/models/<model folder>/             2wintails (copied by the user; not in git, not in zips)
    runtime/avatar/bridge.toml                     written on first start; edit it for idle / lip-sync settings
"""
from __future__ import annotations

import logging
import os
import re
import secrets
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Optional

import httpx

from lucy import paths, ports

log = logging.getLogger("lucy.core.avatar")

AVATAR_DIR = Path(os.environ.get("LUCY_AVATAR_DIR") or (paths.ROOT / "lucy_avatar"))
EXE_NAME = "lucy_avatar.exe" if os.name == "nt" else "lucy_avatar"
DATA_DIR = paths.RUNTIME / "avatar"
CONFIG_PATH = DATA_DIR / "bridge.toml"
HEALTH_TIMEOUT_S = 30.0


def exe_path() -> Path:
    env = os.environ.get("LUCY_AVATAR_EXE")
    return Path(env) if env else AVATAR_DIR / "target" / "release" / EXE_NAME


def vendor_ok() -> bool:
    v = AVATAR_DIR / "web" / "vendor"
    return (v / "live2dcubismcore.min.js").is_file() and (v / "live2d-engine.js").is_file()


def _choice_file() -> Path:
    from lucy import paths
    return Path(paths.RUNTIME) / "avatar" / "model.json"


def list_models() -> list:
    """Every model folder under lucy_avatar/models (one with a .model3.json): [{name, path}] (V5 C model picker)."""
    root = AVATAR_DIR / "models"
    if not root.is_dir():
        return []
    seen, out = set(), []
    for m3 in sorted(root.rglob("*.model3.json")):
        if m3.parent not in seen:
            seen.add(m3.parent)
            out.append({"name": m3.parent.name, "path": str(m3.parent)})
    return out


def choose_model(path: str) -> Path:
    """Remember the picked model (only one from list_models), so the next start loads it."""
    import json as _json
    p = Path(path)
    if str(p) not in {m["path"] for m in list_models()}:
        raise ValueError("not a model folder under lucy_avatar\\models")
    f = _choice_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(_json.dumps({"path": str(p)}), encoding="utf-8")
    return p


def find_model() -> Optional[Path]:
    """The model folder: LUCY_AVATAR_MODEL, else the one picked in the avatar window (V5 C), else the first folder
    under lucy_avatar/models/ with a .model3.json."""
    env = os.environ.get("LUCY_AVATAR_MODEL")
    if env:
        return Path(env)
    try:
        import json as _json
        picked = Path(_json.loads(_choice_file().read_text(encoding="utf-8")).get("path", ""))
        if picked.is_dir() and any(picked.glob("*.model3.json")):
            return picked
    except (OSError, ValueError, TypeError):
        pass
    root = AVATAR_DIR / "models"
    if not root.is_dir():
        return None
    hits = sorted(root.rglob("*.model3.json"))
    return hits[0].parent if hits else None


TIMELINE_KEEP = 50


def save_timeline(marks: dict, path: Path) -> dict:
    """V6 D0: one Video opening's steps (epoch ms from the page and the renderer) -> one line in
    runtime/logs/avatar_timeline.jsonl, as ms since the click (the last TIMELINE_KEEP openings are kept)."""
    import json
    clean = {str(k)[:40]: int(v) for k, v in (marks or {}).items() if isinstance(v, (int, float)) and v > 0}
    if not clean:
        return {}
    t0 = clean.get("click", min(clean.values()))
    row = {"at": time.strftime("%Y-%m-%d %H:%M:%S"),
           "ms": dict(sorted(((k, v - t0) for k, v in clean.items()), key=lambda x: x[1]))}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
        lines = (lines + [json.dumps(row)])[-TIMELINE_KEEP:]
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    except OSError:
        pass
    return row


_tex_thread: Optional[threading.Thread] = None


def phone_textures_in_background(model: Optional[Path]) -> Optional[threading.Thread]:
    """V6 A1: build the 2048 px texture copies for phones (lucy/avatar_textures.py) without slowing the start; the
    phone uses the full textures until they exist. Never more than one build at a time."""
    global _tex_thread
    if not model or (_tex_thread and _tex_thread.is_alive()):
        return None

    def run():
        try:
            from lucy import avatar_textures
            avatar_textures.ensure(model)
        except Exception:                                     # noqa: BLE001 - phones just keep the full textures
            pass
    _tex_thread = threading.Thread(target=run, name="avatar-phone-textures", daemon=True)
    _tex_thread.start()
    return _tex_thread


def problems() -> list[str]:
    """What is missing before the avatar can start, each with the fix."""
    out = []
    if not exe_path().is_file():
        out.append(f"lucy_avatar is not built ({exe_path()}): run  .\\lucy.ps1 avatar build")
    if not vendor_ok():
        out.append("the Live2D Cubism files are missing (lucy_avatar\\web\\vendor): run  .\\lucy.ps1 avatar build")
    if find_model() is None:
        out.append("no model: copy the 2wintails folder into lucy_avatar\\models\\ (it holds the .model3.json)")
    return out


# ---------------------------------------------------------------------------------------------- the proxy rules
PREFIX = "/avatar"
# the renderer's own files: page, scripts, the Cubism files, the model's files, uploaded lip-sync audio
_ALLOWED = re.compile(r"^(|renderer\.js|boot\.js|vendor/[\w.\-]+|model/\d+/.+|audio/[\w\-]+)$")


def path_allowed(path: str) -> bool:
    """Only the renderer's own paths go through /avatar/ (never the bridge's /api/*)."""
    return bool(_ALLOWED.match(path or "")) and ".." not in path and "\\" not in path


def rewrite_index(html: str, host: str) -> str:
    """The renderer page as served behind /avatar/: script URLs get the prefix, and the page may open its socket
    back to THIS host (the phone's address, not 127.0.0.1)."""
    html = html.replace('src="/', f'src="{PREFIX}/')
    safe_host = re.sub(r"[^\w.\-:\[\]]", "", host or "")
    if safe_host:
        html = html.replace("connect-src 'self'", f"connect-src 'self' ws://{safe_host} wss://{safe_host}", 1)
    return html


# ---------------------------------------------------------------------------------------------- the config file
_FORCED = {"bind": '"127.0.0.1"', "port": None, "vts_port": "0", "embedded": "true"}


def _toml_str(s: str) -> str:
    return "'" + s.replace("'", "") + "'"                    # literal string: backslashes stay as they are


def write_config(model: Path, path: Path = CONFIG_PATH) -> Path:
    """Create runtime/avatar/bridge.toml from the bridge's example on first start; on every start force the keys
    Lucy depends on (loopback, the avatar port, no VTS port, embedded, the model) and keep the user's other edits."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file():
        text = path.read_text(encoding="utf-8")
    else:
        example = AVATAR_DIR / "bridge.example.toml"
        text = example.read_text(encoding="utf-8") if example.is_file() else ""
    forced = dict(_FORCED, port=str(ports.AVATAR), model_path=_toml_str(str(model)))
    lines = text.splitlines()
    # top-level keys live before the first [table]
    first_table = next((i for i, ln in enumerate(lines) if re.match(r"^\s*\[", ln)), len(lines))
    seen = set()
    for i in range(first_table):
        m = re.match(r"^\s*([A-Za-z_]+)\s*=", lines[i])
        if m and m.group(1) in forced:
            key = m.group(1)
            lines[i] = f"{key} = {forced[key]}"
            seen.add(key)
    missing = [f"{k} = {v}" for k, v in forced.items() if k not in seen]
    lines = missing + lines if missing else lines
    path.write_text("\n".join(lines).rstrip("\n") + "\n", encoding="utf-8")
    return path


# ---------------------------------------------------------------------------------------------- the process
class Avatar:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.proc: Optional[subprocess.Popen] = None
        self.token = ""
        self.secret = ""
        self.error = ""

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{ports.AVATAR}"

    def headers(self) -> dict:
        return {"X-API-Key": self.token, "Cookie": f"lb_r={self.secret}"}

    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def start(self) -> dict:
        with self._lock:
            if self.running():
                return {"running": True, "already_running": True}
            missing = problems()
            if missing:
                self.error = missing[0]
                return {"running": False, "error": self.error, "problems": missing}
            model = find_model()
            phone_textures_in_background(model)               # V6 A1: lighter copies for phones (no-op when current)
            cfg = write_config(model)
            self.token, self.secret = secrets.token_hex(24), secrets.token_hex(24)
            env = {**os.environ, "LIVE2D_BRIDGE_TOKEN": self.token, "LIVE2D_BRIDGE_SECRET": self.secret,
                   "LIVE2D_BRIDGE_DATA_DIR": str(DATA_DIR)}
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            try:
                self.proc = subprocess.Popen([str(exe_path()), "--embedded", "--config", str(cfg)],
                                             cwd=str(AVATAR_DIR), env=env, stdin=subprocess.DEVNULL,
                                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                             creationflags=flags)
            except OSError as e:
                self.error = f"could not start lucy_avatar: {e}"
                return {"running": False, "error": self.error}
            try:                                              # dies with Lucy Core (Windows job object)
                from lucy.server.llm_manager import _bind_to_lucy_core
                _bind_to_lucy_core(self.proc.pid)
            except Exception:                                 # noqa: BLE001
                pass
        if not self._wait_healthy():
            err = self._log_tail() or "lucy_avatar did not answer"
            self.stop()
            self.error = err
            return {"running": False, "error": err}
        self.error = ""
        return {"running": True}

    def _wait_healthy(self, timeout: float = HEALTH_TIMEOUT_S) -> bool:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if not self.running():
                return False
            try:
                r = httpx.get(self.base + "/api/status", headers=self.headers(), timeout=1.0)
                if r.status_code == 200:
                    return True
            except httpx.HTTPError:
                pass
            time.sleep(0.25)
        return False

    def _log_tail(self) -> str:
        try:
            lines = (DATA_DIR / "bridge.log").read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return ""
        bad = [ln for ln in lines[-40:] if "fatal" in ln or "failed" in ln or "error" in ln.lower()]
        return (bad[-1] if bad else "")[-300:]

    def stop(self) -> dict:
        with self._lock:
            proc, self.proc = self.proc, None
        if proc is None or proc.poll() is not None:
            return {"running": False}
        try:
            httpx.post(self.base + "/api/quit", headers=self.headers(), timeout=2.0)
            proc.wait(timeout=5)
        except Exception:                                     # noqa: BLE001
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
        return {"running": False}

    def status(self) -> dict:
        out = {"running": self.running(), "port": ports.AVATAR, "error": self.error, "problems": problems(),
               "model": str(find_model() or "")}
        if out["running"]:
            try:
                r = httpx.get(self.base + "/api/status", headers=self.headers(), timeout=1.5)
                out["bridge"] = r.json()
            except Exception as e:                            # noqa: BLE001
                out["bridge_error"] = str(e)[:200]
        return out

    async def call(self, method: str, path: str, json: Optional[dict] = None, timeout: float = 5.0) -> dict:
        """One call to the bridge's own API (emotion, gesture, expression ...: phase 2 uses this)."""
        if not self.running():
            return {"ok": False, "error": "Lucy Avatar is not running"}
        async with httpx.AsyncClient(timeout=timeout) as c:
            r = await c.request(method, self.base + path, json=json, headers=self.headers())
        try:
            return r.json()
        except ValueError:
            return {"ok": r.status_code < 400, "status": r.status_code}


avatar = Avatar()


# ---------------------------------------------------------------------------------------------- looks (V5 phase C)
def looks_store():
    from lucy import paths
    from lucy.avatar_look import Looks
    return Looks(Path(paths.RUNTIME) / "avatar" / "looks")


async def bridge_params() -> list:
    """[{id, value, min, max, default, name}] from the bridge, [] when it is not running."""
    r = await avatar.call("GET", "/api/parameters")
    return r.get("parameters", []) if isinstance(r, dict) else []


_applied_for = {"chat_model": None, "look": None}


def clothing_parts() -> list:
    """Every part id that can carry a clothing colour on the loaded model (to clear old colours)."""
    from lucy import avatar_look as L
    model = find_model()
    cdi = L.cdi3_path(model) if model else None
    if not cdi:
        return []
    try:
        return [pid for t in L.clothing_tints(L.read_parts(cdi)) for pid in t["parts"]]
    except (OSError, ValueError):
        return []


def wardrobe():
    from lucy import paths
    from lucy.avatar_wardrobe import Wardrobe
    return Wardrobe(Path(paths.RUNTIME) / "avatar" / "wardrobe")


def _tint_targets(t: dict) -> list:
    return list(t["meshes"]) if t.get("meshes") else [f"part:{p}" for p in t.get("parts", [])]


async def apply_tints(tints: dict, clear_first: bool = True) -> int:
    """Item colours (V5 C): {key: {"meshes" | "parts", "rgb"}} as multiply colours. Old colours go first: every mesh
    an item colour can touch (the wardrobe) and every clothing part (round 2)."""
    from lucy.avatar_look import clean_tints
    if clear_first:
        model = find_model()
        every = ([f"part:{p}" for p in clothing_parts()] + (wardrobe().all_meshes(model.name) if model else []))
        for i in range(0, len(every), 400):                   # in slices: a request stays small
            await avatar.call("POST", "/api/tint", {"reset": True, "meshes": every[i:i + 400]})
    n = 0
    for t in clean_tints(tints).values():
        r, g, b = t["rgb"]
        res = await avatar.call("POST", "/api/tint", {"r": r, "g": g, "b": b, "a": 1.0, "meshes": _tint_targets(t)})
        n += int(res.get("matched") or 0) if isinstance(res, dict) else 0
    return n


def preload_look(name: str | None) -> dict:
    """V6 D1: a saved look as the renderer puts it on before her first frame: {name, values, tints: [{targets, rgba}]}
    (targets = art mesh ids or "part:<id>", the same as apply_tints sends). {"name": None} when there is none."""
    from lucy.avatar_look import clean_tints
    if not name:
        return {"name": None}
    d = looks_store().get(name)
    tints = [{"targets": _tint_targets(t), "rgba": [*t["rgb"], 1.0]} for t in clean_tints(d.get("tints", {})).values()]
    vals = {k: float(v) for k, v in (d.get("values") or {}).items() if isinstance(v, (int, float))}
    return {"name": d.get("name", name), "values": vals, "tints": tints}


def preload_default_look(chat_model: str | None) -> dict:
    """The preload of the chat model's default look (what Video opens with)."""
    if not chat_model:
        return {"name": None}
    try:
        return preload_look(looks_store().default_for(chat_model))
    except Exception as e:                                    # noqa: BLE001 - she then opens in the base look
        log.warning("default look preload for %s failed: %s", chat_model, e)
        return {"name": None}


async def apply_look(name: str | None, values: dict | None = None, tints: dict | None = None,
                     quiet: bool = False) -> dict:
    """Make a saved look (or the base model when name is None and values empty) her persisted look: the old persisted
    values and clothing colours are cleared first, so nothing from the previous look is left behind.
    quiet (V6 D1): the renderer already wears this look from its first frame (preload) and the bridge was just
    started (nothing persisted yet): only store the values in the bridge, no clear, no fade, no colour reset."""
    from lucy.avatar_look import look_values
    if not avatar.running():
        return {"ok": False, "error": "Lucy Avatar is not running"}
    if name:
        d = looks_store().get(name)
        values, tints = d.get("values", {}), d.get("tints", {})
    clean = look_values(values or {}, await bridge_params())
    if quiet:
        if clean:
            r = await avatar.call("POST", "/api/parameters", {"values": clean, "persist": True})
            if not r.get("ok", True):
                return {"ok": False, "error": r.get("error", "the bridge refused the look")}
        _applied_for["look"] = name
        return {"ok": True, "look": name, "values": len(clean), "tinted_meshes": 0, "quiet": True}
    await avatar.call("POST", "/api/parameters/clear", {"persisted": True, "fade_ms": 250})
    if clean:
        r = await avatar.call("POST", "/api/parameters", {"values": clean, "persist": True})
        if not r.get("ok", True):
            return {"ok": False, "error": r.get("error", "the bridge refused the look")}
    meshes = await apply_tints(tints or {})
    _applied_for["look"] = name
    return {"ok": True, "look": name, "values": len(clean), "tinted_meshes": meshes}


async def apply_default_look(chat_model: str | None, force: bool = False, quiet: bool = False) -> dict | None:
    """The look the active chat model starts with (4B and 12B can differ: same face, other clothes / hair colour).
    Only does something when the chat model changed since the last time (or force)."""
    if not chat_model or not avatar.running():
        return None
    if not force and _applied_for["chat_model"] == chat_model:
        return None
    _applied_for["chat_model"] = chat_model
    name = looks_store().default_for(chat_model)
    if not name:
        return None
    try:
        return await apply_look(name, quiet=quiet)
    except Exception as e:                                    # noqa: BLE001 - a look never blocks a reply
        log.warning("default look %s not applied: %s", name, e)
        return None

_LOOK = {"left": (-0.7, 0.0), "right": (0.7, 0.0), "up": (0.0, 0.6), "down": (0.0, -0.6), "user": (0.0, 0.0)}


async def act(a: dict) -> dict:
    """One face action for the bridge (tags, the avatar_act tool, the page's own reactions). Keys, all optional:
    emotion + intensity + seconds (0 = until changed) | gesture | expression + expression_action (on/off/toggle)
    | look (left/right/up/down/user/cursor) | reset. Returns what the bridge said per part."""
    from lucy.server import avatar_tags as T
    if not avatar.running():
        return {"ok": False, "error": "Lucy Avatar is not open"}
    done: dict = {}
    if a.get("reset"):
        done["reset"] = await avatar.call("POST", "/api/reset", {})
    if a.get("emotion"):
        name = T.normalize("emotion", str(a["emotion"]))
        if not name:
            done["emotion"] = {"ok": False, "error": f"unknown emotion {a['emotion']!r}; one of {', '.join(T.EMOTIONS)}"}
        else:
            try:
                secs = max(0.0, min(600.0, float(a.get("seconds", 6))))
                inten = max(0.0, min(1.5, float(a.get("intensity", 1.0))))
            except (TypeError, ValueError):
                secs, inten = 6.0, 1.0
            done["emotion"] = await avatar.call("POST", "/api/emotion", {"name": name, "intensity": inten,
                                                                          "duration_ms": secs * 1000})
    if a.get("gesture"):
        name = T.normalize("gesture", str(a["gesture"]))
        done["gesture"] = (await avatar.call("POST", "/api/gesture", {"name": name}) if name else
                           {"ok": False, "error": f"unknown gesture {a['gesture']!r}; one of {', '.join(T.GESTURES)}"})
    if a.get("expression"):
        how = str(a.get("expression_action") or "toggle").lower()
        how = {"on": "activate", "off": "deactivate"}.get(how, how)
        if how not in ("activate", "deactivate", "toggle"):
            how = "toggle"
        from urllib.parse import quote
        done["expression"] = await avatar.call("POST", f"/api/expressions/{quote(str(a['expression']), safe='')}/{how}", {})
    if a.get("look"):
        where = str(a["look"]).lower()
        if where in ("cursor", "mouse", "follow"):
            body = {"mode": "cursor"}
        elif where in ("center", "centre"):
            body = {"mode": "center"}
        else:
            x, y = _LOOK.get(where, (0.0, 0.0))
            body = {"mode": "point", "x": x, "y": y}
        done["look"] = await avatar.call("POST", "/api/look", body)
    ok = bool(done) and all(isinstance(v, dict) and v.get("ok", True) is not False for v in done.values())
    return {"ok": ok, **done}


async def refresh_expression_names() -> list:
    """V5 C polish: the avatar_act tool lists the loaded model's REAL expression toggles (not just examples)."""
    names = await expressions()
    if names:
        try:
            from lucy.tools import avatar as _tool
            _tool.set_expression_names(names)
        except Exception as e:                                # noqa: BLE001
            log.debug("expression names not set: %s", e)
    return names


async def expressions() -> list:
    """Names of the model's expression toggles (for the tool's description of what exists)."""
    r = await avatar.call("GET", "/api/expressions")
    items = r.get("expressions") if isinstance(r, dict) else None
    return [str(e.get("name")) for e in items or [] if isinstance(e, dict) and e.get("name")]


def shutdown() -> None:
    try:
        avatar.stop()
    except Exception:                                         # noqa: BLE001
        pass


if sys.platform != "win32":                                   # Windows: the job object; elsewhere: at exit
    import atexit
    atexit.register(shutdown)
