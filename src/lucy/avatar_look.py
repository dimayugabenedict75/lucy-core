"""Lucy's look: the avatar customiser's options and the saved looks (plan V5 phase C, E1 + E3).

Options. A Live2D model's .cdi3.json names every parameter and its group ("Hair Colour", "Eye Options", "Clothing -
Top", "HAIR PHYSICS", ...). The bridge (GET /api/parameters) gives each parameter's min / max / default / value. This
module keeps the APPEARANCE groups only (tracking, physics, animation, toggles and helper groups are left out), sorts
them into the editor's sections, and picks a control per parameter:
    switch   0..1 with a 0 or 1 default ("Freckles", "Glasses (Round)")
    picker   whole-number steps ("Shirt Type", "Eyebrow Type": the artist's drawn variants)
    colour   a Hue / Saturation / Brightness trio in one group ("Hair Hue", "Hair Saturation", "Hair Brightness")
    slider   everything else (sizes, positions, lengths)
It works for any Live2D model with a cdi3: fewer groups = fewer sections.

Looks. runtime/avatar/looks/<name>.json = {"name", "model", "values": {param: value}, "created", "updated"}; only
values that differ from the model's defaults are kept. _defaults.json maps a chat model ("lucy-4b" / "lucy-12b") to
the look it starts with (same face, different clothes / hair colour: the user, 2026-12-06).

Honest limit: parameters only pick, move, resize and recolour what the model's artist drew. A new outfit or face needs
the model's source in Live2D Cubism Editor, or another model (any folder under lucy_avatar\\models\\).

No FastAPI here: tested anywhere (tests/test_avatar_look.py).
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Optional

# The editor's sections, in order (the user picked all four, 2026-12-06), and which cdi3 groups go where.
SECTIONS = ("Hair", "Face & eyes", "Clothing", "Body & extras", "More")
_SECTION_RULES = (
    ("Hair", re.compile(r"^hair\b", re.I)),
    ("Face & eyes", re.compile(r"\b(eye|eyebrow|brow|makeup|face|teeth|tooth|glasses|eyepatch|head|skin|mouth|lip)", re.I)),
    ("Clothing", re.compile(r"\b(cloth|outfit|shirt|top|bottom|skirt|sleeve|outer|legs?|shoe|sock|dress|jacket)", re.I)),
    ("Body & extras", re.compile(r"\b(body|ear|horn|wing|tail|halo|proportion)", re.I)),
)
# Groups that are not the look: animation, tracking, physics, helpers.
_SKIP_GROUP = re.compile(r"physics|tracking|animation|toggle|controller|misc|^\(none\)$", re.I)
# Parameters that are not for people to set, even inside a look group.
_SKIP_PARAM = re.compile(r"do not edit|\(physics\)|\(tracking\)|\bctrl\b|divider|^\+ ?tip|slide me|-{3,}", re.I)
_COLOUR = re.compile(r"^(.*?)\s*\(?(hue|saturation|brightness)\)?$", re.I)   # "Hair Hue" and "Pupil (Hue)"

LOOK_NAME = re.compile(r"^[\w][\w .'-]{0,39}$")


# ------------------------------------------------------------------------------------------------- the options
def cdi3_path(model_dir: Path) -> Optional[Path]:
    """The model's .cdi3.json: named in model3.json (FileReferences.DisplayInfo), else the first one in the folder."""
    model_dir = Path(model_dir)
    for m3 in sorted(model_dir.glob("*.model3.json")):
        try:
            ref = json.loads(m3.read_text(encoding="utf-8-sig")).get("FileReferences", {}).get("DisplayInfo")
        except (OSError, ValueError):
            ref = None
        if ref and (model_dir / ref).is_file():
            return model_dir / ref
    hits = sorted(model_dir.glob("*.cdi3.json"))
    return hits[0] if hits else None


def read_cdi3(path: Path) -> list:
    """[{id, name, group}] in the file's order."""
    d = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    groups = {g.get("Id"): g.get("Name", "") for g in d.get("ParameterGroups", [])}
    return [{"id": p.get("Id", ""), "name": (p.get("Name") or p.get("Id", "")).strip(),
             "group": groups.get(p.get("GroupId", ""), "(none)") or "(none)"} for p in d.get("Parameters", [])]


# ------------------------------------------------------------------------------------------------- clothing colours
# The model's parts (cdi3 "Parts") are named by its artist: "HOODIE", "JEANPANTS", "IDOL SKIRT", "BOOTS" ... Most
# clothes have no colour parameter, but every part can be tinted (a multiply colour on all its art meshes: white
# turns into the colour, black stays black). Parts that belong together ("HOODIE", "HOODIE BACK", "Waving HOODIE
# SLEEVE 2") are grouped by their cleaned name.
_CLOTH_WORD = re.compile(r"\b(t?shirts?|tops?|jackets?|hoodies?|hoods?|cardigans?|skirts?|overskirts?|pants|jeanpants|jeans?|"
                         r"sleeves?|socks?|shoes?|boots?|sandals?|dress(?:es)?|leotards?|warmers?|gloves?|belts?|jeanbelts?|"
                         r"chokers?|bows?|straps?|hats?|berets?|caps?|elbows?|ribbons?)\b", re.I)
_CLOTH_SKIP = re.compile(r"shadow|skin|ear|panties|body|neck|hair|eye|mouth|face|horn|wing|tail", re.I)
_CLOTH_NOISE = re.compile(r"\b(back|waving|pull|mesh|pit|rib|boob|front|left|right|[lr])\b|\d+|_", re.I)


_WORD_LABEL = {"jeanpant": "Jeans", "jean": "Jeans", "pant": "Pants", "tshirt": "T-shirt", "maryjane": "Mary Jane",
               "boot": "Boots", "sock": "Socks", "shoe": "Shoes", "glove": "Gloves"}


def read_parts(path: Path) -> list:
    """[{id, name}] of the model's parts (cdi3 "Parts")."""
    d = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    return [{"id": p.get("Id", ""), "name": (p.get("Name") or p.get("Id", "")).strip()} for p in d.get("Parts", [])]


def _cloth_key(name: str) -> str:
    words = [w for w in _CLOTH_NOISE.sub(" ", name.lower()).split() if w]
    words = [w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith(("ss", "us")) else w for w in words]
    return " ".join(words)


def clothing_tints(parts: list) -> list:
    """[{"name": "Hoodie", "parts": [part ids]}] sorted by name: the clothing pieces that can be coloured."""
    groups: dict = {}
    for p in parts:
        n = p["name"]
        if not _CLOTH_WORD.search(n) or _CLOTH_SKIP.search(n):
            continue
        key = _cloth_key(n)
        if not key:
            continue
        g = groups.setdefault(key, {"names": [], "parts": []})
        g["names"].append(n)
        if p["id"] and p["id"] not in g["parts"]:
            g["parts"].append(p["id"])
    out = []
    for key, g in groups.items():
        label = " ".join(_WORD_LABEL.get(w, w.capitalize()) for w in key.split())
        out.append({"name": label, "parts": g["parts"]})
    return sorted(out, key=lambda x: x["name"])


def clean_tints(tints) -> dict:
    """{key: {"meshes": [art mesh ids] | "parts": [part ids], "rgb": [r, g, b] (0..1)}}: only well-formed entries.
    Round 3 keys are picker ids ("ParamShirtType") with the exact meshes of that item; round 2 looks have labels with
    part ids, still applied until the editor moves them over."""
    out = {}
    if not isinstance(tints, dict):
        return out
    ok = re.compile(r"^[\w.-]{1,80}$")
    for label, t in list(tints.items())[:200]:
        if not isinstance(label, str) or not isinstance(t, dict):
            continue
        meshes = [x for x in (t.get("meshes") or []) if isinstance(x, str) and ok.match(x)][:2000]
        parts = [x for x in (t.get("parts") or []) if isinstance(x, str) and ok.match(x)][:40]
        rgb = t.get("rgb")
        if not (meshes or parts) or not isinstance(rgb, (list, tuple)) or len(rgb) != 3:
            continue
        try:
            rgb = [round(max(0.0, min(1.0, float(v))), 4) for v in rgb]
        except (TypeError, ValueError):
            continue
        entry = {"meshes": meshes} if meshes else {"parts": parts}
        entry["rgb"] = rgb
        out[label[:80]] = entry
    return out


def section_of(group: str) -> Optional[str]:
    if _SKIP_GROUP.search(group or "") or not group:
        return None
    for name, rule in _SECTION_RULES:
        if rule.search(group):
            return name
    return "More"


def _is_whole(x) -> bool:
    return abs(float(x) - round(float(x))) < 1e-6


def control_of(p: dict) -> str:
    lo, hi, d = float(p["min"]), float(p["max"]), float(p["default"])
    if lo == 0 and hi == 1 and d in (0.0, 1.0):
        return "switch"
    if _is_whole(lo) and _is_whole(hi) and _is_whole(d) and 2 <= hi - lo <= 40 and re.search(r"type|style|variant|pattern|shape", p["name"], re.I):
        return "picker"
    return "slider"


def options(cdi: list, bridge: list, model_parts: Optional[list] = None) -> dict:
    """The editor's model of the options: {"sections": [{"name", "groups": [{"name", "controls": [...]}]}], "count"}.
    A control: {"kind": switch|picker|slider, "id", "name", "min", "max", "default", "value"} or
    {"kind": "colour", "name", "ids": {"hue", "saturation", "brightness"}, "params": {id: {...}}}."""
    live = {b["id"]: b for b in bridge if isinstance(b, dict) and "id" in b}
    by_section: dict = {s: {} for s in SECTIONS}
    count = 0
    for c in cdi:
        sec = section_of(c["group"])
        b = live.get(c["id"])
        if sec is None or b is None or _SKIP_PARAM.search(c["name"]):
            continue
        try:
            p = {"id": c["id"], "name": c["name"], "min": float(b["min"]), "max": float(b["max"]),
                 "default": float(b.get("default", b["min"])), "value": float(b.get("value", b.get("default", b["min"])))}
        except (KeyError, TypeError, ValueError):
            continue
        if p["max"] <= p["min"]:
            continue
        by_section[sec].setdefault(c["group"], []).append(p)
        count += 1
    out = []
    for sec in SECTIONS:
        groups = []
        for gname, params in by_section[sec].items():
            controls, used = [], set()
            # colour trios first: "<X> Hue" + "<X> Saturation" + "<X> Brightness" in the same group
            stems: dict = {}
            for p in params:
                m = _COLOUR.match(p["name"])
                if m:
                    stems.setdefault(m.group(1).strip().lower(), {})[m.group(2).lower()] = p
            for stem, parts in stems.items():
                if {"hue", "saturation", "brightness"} <= set(parts):
                    controls.append({"kind": "colour", "name": (_COLOUR.match(parts["hue"]["name"]).group(1).strip() or gname) + " colour",
                                     "ids": {k: parts[k]["id"] for k in ("hue", "saturation", "brightness")},
                                     "params": {parts[k]["id"]: parts[k] for k in ("hue", "saturation", "brightness")}})
                    used |= {parts[k]["id"] for k in ("hue", "saturation", "brightness")}
            for p in params:
                if p["id"] not in used:
                    controls.append({**p, "kind": control_of(p)})
            groups.append({"name": gname, "controls": controls})
        if sec == "Clothing" and model_parts:
            tints = clothing_tints(model_parts)                 # V5 C: colour any clothing piece (the user asked for it)
            if tints:
                groups.insert(0, {"name": "Clothing colours", "controls": [{"kind": "tint", **t} for t in tints]})
        if groups:
            out.append({"name": sec, "groups": groups})
    return {"sections": out, "count": count}


def look_values(values: dict, bridge: list) -> dict:
    """Keep only known parameters, inside their range, that differ from the default (a look is a diff)."""
    live = {b["id"]: b for b in bridge if isinstance(b, dict) and "id" in b}
    out = {}
    for k, v in (values or {}).items():
        b = live.get(k)
        if b is None:
            continue
        try:
            v = max(float(b["min"]), min(float(b["max"]), float(v)))
        except (TypeError, ValueError, KeyError):
            continue
        if abs(v - float(b.get("default", b["min"]))) > 1e-4:
            out[k] = round(v, 4)
    return out


# ------------------------------------------------------------------------------------------------- the looks
class LookError(ValueError):
    pass


class Looks:
    """Named looks in a folder (runtime/avatar/looks)."""

    def __init__(self, folder: Path):
        self.dir = Path(folder)

    def _file(self, name: str) -> Path:
        name = self.check_name(name)
        return self.dir / (re.sub(r"[^\w.-]+", "_", name) + ".json")

    @staticmethod
    def check_name(name) -> str:
        name = " ".join(str(name or "").split())
        if not LOOK_NAME.match(name) or name.startswith("_"):
            raise LookError("A look name is 1-40 letters, digits, spaces, dots, dashes or apostrophes.")
        return name

    def list(self) -> list:
        out = []
        if self.dir.is_dir():
            for f in sorted(self.dir.glob("*.json")):
                if f.name.startswith("_"):
                    continue
                try:
                    d = json.loads(f.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                out.append({"name": d.get("name", f.stem), "model": d.get("model", ""),
                            "count": len(d.get("values", {})) + len(d.get("tints", {})),
                            "updated": d.get("updated", "")})
        return sorted(out, key=lambda x: x["name"].lower())

    def get(self, name: str) -> dict:
        f = self._file(name)
        if not f.is_file():
            raise LookError(f"There is no look called '{name}'.")
        return json.loads(f.read_text(encoding="utf-8"))

    def exists(self, name: str) -> bool:
        try:
            return self._file(name).is_file()
        except LookError:
            return False

    def save(self, name: str, model: str, values: dict, tints: Optional[dict] = None) -> dict:
        name = self.check_name(name)
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        old = self.get(name) if self.exists(name) else {}
        d = {"name": name, "model": model, "values": dict(values), "tints": clean_tints(tints or {}),
             "created": old.get("created", now), "updated": now}
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self._file(name).with_suffix(".tmp")
        tmp.write_text(json.dumps(d, indent=1), encoding="utf-8")
        tmp.replace(self._file(name))
        return d

    def delete(self, name: str) -> None:
        f = self._file(name)
        if not f.is_file():
            raise LookError(f"There is no look called '{name}'.")
        f.unlink()
        d = self.defaults()
        changed = {k: v for k, v in d.items() if v != self.check_name(name)}
        if changed != d:
            self._write_defaults(changed)

    def rename(self, name: str, new: str) -> dict:
        new = self.check_name(new)
        if self.exists(new) and self._file(new) != self._file(name):
            raise LookError(f"A look called '{new}' already exists.")
        d = self.get(name)
        saved = self.save(new, d.get("model", ""), d.get("values", {}), d.get("tints"))
        if self._file(name) != self._file(new):
            self._file(name).unlink()
        self._write_defaults({k: (new if v == self.check_name(name) else v) for k, v in self.defaults().items()})
        return saved

    def duplicate(self, name: str, new: str) -> dict:
        if self.exists(new):
            raise LookError(f"A look called '{new}' already exists.")
        d = self.get(name)
        return self.save(new, d.get("model", ""), d.get("values", {}), d.get("tints"))

    def import_look(self, data: dict, name: Optional[str] = None) -> dict:
        if not isinstance(data, dict) or not isinstance(data.get("values"), dict):
            raise LookError("That is not a look file (it needs \"values\").")
        vals = {}
        for k, v in data["values"].items():
            if isinstance(k, str) and re.match(r"^[\w.-]{1,80}$", k) and isinstance(v, (int, float)):
                vals[k] = float(v)
        return self.save(name or data.get("name") or "Imported look", str(data.get("model", ""))[:200], vals,
                         data.get("tints"))

    # -- which look each chat model starts with
    def defaults(self) -> dict:
        try:
            d = json.loads((self.dir / "_defaults.json").read_text(encoding="utf-8"))
            return {str(k): str(v) for k, v in d.items()} if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def _write_defaults(self, d: dict) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / "_defaults.json").write_text(json.dumps(d, indent=1), encoding="utf-8")

    def set_default(self, chat_model: str, name: Optional[str]) -> dict:
        chat_model = str(chat_model or "").strip()
        if not re.match(r"^[\w.-]{1,60}$", chat_model):
            raise LookError("Unknown chat model.")
        d = self.defaults()
        if name:
            if not self.exists(name):
                raise LookError(f"There is no look called '{name}'.")
            d[chat_model] = self.check_name(name)
        else:
            d.pop(chat_model, None)
        self._write_defaults(d)
        return d

    def default_for(self, chat_model: str) -> Optional[str]:
        name = self.defaults().get(str(chat_model or ""))
        return name if name and self.exists(name) else None
