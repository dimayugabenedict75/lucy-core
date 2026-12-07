"""The wardrobe: item pictures and exact colour targets for the Customize panel (plan V5 phase C, round 3).

Every picker parameter of the model ("Shirt Type", "Shoe Type", "Horn Type") becomes a row of item cards. The avatar
renderer works out, for one picker at a time, which art meshes change when its value changes (that IS the item, so
it is also exactly what its colour should tint) and draws a small picture of each variant (lucy_avatar/web/renderer.js
wardrobeRow). The page sends each row here; it is kept per model in runtime/avatar/wardrobe/<model>/:
    rows.json         {param: {"meshes": [art mesh ids], "options": [{"value": 0, "empty": true} | {"value": 1, "file": "..."}]}}
    <param>_<n>.png   the pictures
Nothing in the model folder is changed: the cards set the artist's own parameters, colours are applied live.
No FastAPI here: tested anywhere (tests/test_avatar_wardrobe.py).
"""
from __future__ import annotations

import base64
import json
import re
import threading
from pathlib import Path
from typing import Optional

MAX_PNG = 300_000                     # one picture (a 96-256 px PNG is far smaller)
MAX_OPTIONS = 64
_SAFE = re.compile(r"[^\w.-]+")
_ID = re.compile(r"^[\w.-]{1,80}$")
# Parts that are bare skin: they show / hide when clothes change, but are never part of an item (or its colour).
# Only these exact kinds: folders like BODY, TORSO, ARMS, LEGS also hold the clothes.
SKIN_PART = re.compile(r"\bskin\b|^hands?$", re.I)
# Round 4: every appearance setting is scanned; these only bend / resize / move things, never swap items (sliders).
SHAPE_ONLY = re.compile(r"size|width|length|height|position|\bpos\b|angle|rotat|scale|thick|move|squish|bounce|curve|"
                        r"bend|offset|tilt|spread|lift|droop|puff|volume|physics|\b[xyz]\b|hue|saturation|brightness|tint|"
                        r"opacity|shine|blush intensity", re.I)
# On/off settings that HIDE something stay switches (the user, 2026-12-07); other item toggles become Off / On cards.
HIDE_SETTING = re.compile(r"^\s*hide\b", re.I)


def scannable(control: dict) -> bool:
    """Is this control worth scanning for item variants (swapping drawing pieces)?"""
    return control.get("kind") in ("picker", "slider", "switch") and not SHAPE_ONLY.search(control.get("name", ""))


def skin_parts(parts: list) -> list:
    """Part ids (cdi3 Parts [{id, name}]) to leave out of every item."""
    return [p["id"] for p in parts if p.get("id") and SKIN_PART.search(p.get("name", ""))]


def safe_model(name: str) -> str:
    name = _SAFE.sub("_", str(name or "")).strip("._")
    if not name:
        raise ValueError("no model name")
    return name[:120]


class Wardrobe:
    def __init__(self, root: Path):
        self.root = Path(root)
        self._lock = threading.Lock()

    def folder(self, model: str) -> Path:
        return self.root / safe_model(model)

    def rows(self, model: str) -> dict:
        try:
            d = json.loads((self.folder(model) / "rows.json").read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def save_row(self, model: str, param: str, meshes: list, options: list, swaps: bool = True,
                 debug: Optional[dict] = None) -> dict:
        """One picker's result from the renderer. Pictures arrive as data:image/png;base64,... and become files."""
        if not _ID.match(str(param or "")):
            raise ValueError("bad parameter id")
        meshes = [m for m in (meshes or []) if isinstance(m, str) and _ID.match(m)][:2000]
        folder = self.folder(model)
        folder.mkdir(parents=True, exist_ok=True)
        clean = []
        for n, o in enumerate((options or [])[:MAX_OPTIONS]):
            if not isinstance(o, dict):
                continue
            try:
                value = float(o.get("value"))
            except (TypeError, ValueError):
                continue
            entry = {"value": value}
            thumb = o.get("thumb")
            if o.get("empty") or not thumb:
                entry["empty"] = True
            else:
                png = decode_png(thumb)
                if png is None:
                    entry["empty"] = True
                else:
                    name = f"{_SAFE.sub('_', param)}_{n}.png"
                    (folder / name).write_bytes(png)
                    entry["file"] = name
            clean.append(entry)
        with self._lock:
            rows = self.rows(model)
            rows[param] = {"meshes": meshes if swaps else [], "options": clean if swaps else [], "swaps": bool(swaps)}
            if isinstance(debug, dict):                         # the scan's own numbers (values, bare, item, covered)
                rows[param]["scan"] = {k: debug[k] for k in ("values", "bare", "item", "covered", "looks") if k in debug}
            tmp = folder / "rows.json.tmp"
            tmp.write_text(json.dumps(rows, indent=1), encoding="utf-8")
            tmp.replace(folder / "rows.json")
        return rows[param]

    def picture(self, model: str, name: str) -> Optional[Path]:
        if not re.match(r"^[\w.-]{1,120}\.png$", str(name or "")):
            return None
        f = self.folder(model) / name
        return f if f.is_file() else None

    def clear(self, model: str) -> int:
        folder = self.folder(model)
        n = 0
        if folder.is_dir():
            for f in folder.iterdir():
                if f.suffix in (".png", ".json") or f.name.endswith(".tmp"):
                    f.unlink()
                    n += 1
        return n

    def all_meshes(self, model: str) -> list:
        """Every mesh any item colour can touch (to clear old colours before a look goes on)."""
        out, seen = [], set()
        for row in self.rows(model).values():
            for m in row.get("meshes", []):
                if m not in seen:
                    seen.add(m)
                    out.append(m)
        return out


def decode_png(data_url: str) -> Optional[bytes]:
    m = re.match(r"^data:image/png;base64,([A-Za-z0-9+/=\s]+)$", str(data_url or ""))
    if not m:
        return None
    try:
        raw = base64.b64decode(m.group(1), validate=False)
    except (ValueError, TypeError):
        return None
    if len(raw) > MAX_PNG or not raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return None
    return raw


def item_name(picker_name: str) -> str:
    """'Shirt Type' -> 'Shirt', 'Glove Type L' -> 'Glove L', 'Straps Type4 (Pentagram)' -> 'Straps 4 (Pentagram)'."""
    n = re.sub(r"\s*\btype(\d*)\b\s*", r" \1 ", str(picker_name or ""), flags=re.I)
    n = re.sub(r"\s+", " ", n).strip()
    return n or str(picker_name or "")


# ---------------------------------------------------------------------------------------------- round 5: combos
# Some items are a set of on / off switches where one should be chosen at a time: "Horns - Demon A / B / C",
# "Head Wing A ... E". They become ONE row (the user, 2026-12-07): None + one card per letter, one colour for all of
# them, and sliders that exist per letter ("Horn Size (Demon B)", "Horn Size (Demon C)") become one slider.
_LETTER = re.compile(r"^(.+?)\s+([A-H])$")


def _pretty(base: str) -> str:
    m = re.match(r"^(.+?)\s*-\s*(.+)$", base)
    return f"{m.group(2)} {m.group(1)}" if m else base            # "Horns - Demon" -> "Demon Horns"


def _on_off(c: dict) -> tuple:
    opts = c.get("options") or []
    off = next((o["value"] for o in opts if o.get("empty")), c.get("min", 0))
    on = next((o for o in opts if not o.get("empty")), None)
    return off, (on["value"] if on else c.get("max", 1)), (on.get("picture") if on else None)


def combine_exclusive(opts: dict) -> dict:
    """In place: letter switch sets -> one "combo" row each; their per-letter sliders -> one "multi" slider."""
    for sec in opts.get("sections", []):
        for g in sec.get("groups", []):
            controls = g.get("controls", [])
            sets: dict = {}
            for c in controls:
                m = _LETTER.match(c.get("name", ""))
                if m and c.get("kind") in ("switch", "slider", "picker") and "id" in c:
                    sets.setdefault(m.group(1).strip(), []).append((m.group(2), c))
            for base, members in sets.items():
                if len(members) < 2:
                    continue
                members.sort(key=lambda x: x[0])
                ids = [c["id"] for _, c in members]
                offs = {}
                options = [{"value": "none", "empty": True, "picture": None, "set": {}}]
                meshes: list = []
                params = {}
                for letter, c in members:
                    off, on, pic = _on_off(c)
                    offs[c["id"]] = off
                    params[c["id"]] = {k: c[k] for k in ("id", "name", "min", "max", "default", "value") if k in c}
                    for msh in c.get("meshes") or []:
                        if msh not in meshes:
                            meshes.append(msh)
                    options.append({"value": letter, "empty": False, "picture": pic, "set": {c["id"]: on}})
                for o in options:                                     # every card sets ALL members (one at a time)
                    o["set"] = {**offs, **o["set"]}
                combo = {"kind": "combo", "id": f"combo:{base}", "name": base, "item": _pretty(base), "members": ids,
                         "params": params, "options": options, "meshes": meshes,
                         "scan": [c["id"] for _, c in members if c.get("scan")]}   # the page scans the members
                first = controls.index(members[0][1])
                for _, c in members:
                    controls.remove(c)
                controls.insert(first, combo)
                # "<text> (<what> B)", "<text> (<what> C)" -> one slider "<text> (<pretty base>)"
                what = base.split("-")[-1].strip()                    # "Demon"
                per: dict = {}
                for c in list(controls):
                    mm = re.match(rf"^(.*?)\s*\(\s*{re.escape(what)}\s+([A-H])\s*\)\s*$", c.get("name", ""), re.I)
                    if mm and c.get("kind") == "slider":
                        per.setdefault(mm.group(1).strip(), []).append(c)
                for text, cs in per.items():
                    if len(cs) < 2:
                        continue
                    multi = {**{k: cs[0][k] for k in ("min", "max", "default", "value") if k in cs[0]},
                             "kind": "slider", "id": f"multi:{base}:{text}", "name": f"{text} ({_pretty(base)})",
                             "ids": [c["id"] for c in cs],
                             "params": {c["id"]: {k: c[k] for k in ("id", "name", "min", "max", "default", "value") if k in c}
                                        for c in cs}}
                    at = controls.index(cs[0])
                    for c in cs:
                        controls.remove(c)
                    controls.insert(at, multi)
    return opts
