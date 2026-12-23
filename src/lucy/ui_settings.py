"""Settings of the chat page that follow you from device to device (plan V5 phase D, V8 phase N): the theme, the font,
the text size in chats, the zoom, the density, the chat width and the animations.

Kept in runtime/data/ui_settings.json, so the phone and the PC show the same look (the user, 2026-12-07). The page
also keeps a copy in its browser storage only to paint the right look before the first request comes back
(the early script in ui/chat.html; its value lists must match the ones here: tests/test_ui_appearance.py checks that).
No FastAPI here: tested anywhere (tests/test_themes.py, tests/test_ui_appearance.py).
"""
from __future__ import annotations

import json
from pathlib import Path

# The themes (V5 D). The old Light / Dark switch is gone: "dark" was Circuit, "light" becomes Soft light.
# Same order as the tiles in ui/chat.js: animated, then still, then seasonal.
THEMES = ("circuit", "oilslick", "luxury", "rgb", "glass", "paper", "minimal", "christmas", "newyear")
DEFAULT_THEME = "circuit"
_OLD = {"dark": "circuit", "light": "paper"}


def normalize_theme(value) -> str:
    v = str(value or "").strip().lower()
    v = _OLD.get(v, v)
    return v if v in THEMES else DEFAULT_THEME


def _file(runtime: Path) -> Path:
    return Path(runtime) / "data" / "ui_settings.json"


# V8 N2: the Appearance settings. "theme" for the font means "the theme's own font" (no override).
FONTS = ("theme", "vt323", "jetbrains-mono", "space-mono", "orbitron", "ibm-plex-sans", "courier-prime")
FONT_SIZES = ("small", "medium", "large", "xlarge")
ZOOMS = (80, 90, 100, 110, 125, 150)
DENSITIES = ("comfortable", "compact")
CHAT_WIDTHS = ("narrow", "normal", "wide")
ANIMATIONS = ("full", "calm", "off")
DEFAULTS = {"theme": DEFAULT_THEME, "font": "theme", "font_size": "medium", "zoom": 100,
            "density": "comfortable", "chat_width": "normal", "animations": "full"}
_CHOICES = {"font": FONTS, "font_size": FONT_SIZES, "zoom": ZOOMS, "density": DENSITIES,
            "chat_width": CHAT_WIDTHS, "animations": ANIMATIONS}


def _norm(key: str, value):
    """The value if it is allowed for this setting, else None. A zoom may arrive as "110" or 110."""
    if key == "theme":
        return normalize_theme(value) if str(value or "").strip().lower() in THEMES + tuple(_OLD) else None
    if key == "zoom":
        try:
            v = int(str(value).strip().rstrip("%"))
        except (TypeError, ValueError):
            return None
        return v if v in ZOOMS else None
    v = str(value or "").strip().lower()
    return v if v in _CHOICES.get(key, ()) else None


def load(runtime: Path) -> dict:
    try:
        d = json.loads(_file(runtime).read_text(encoding="utf-8-sig"))
        d = d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        d = {}
    out = {}
    for key, default in DEFAULTS.items():
        v = _norm(key, d.get(key)) if key in d else None
        out[key] = default if v is None else v
    return out


def save(runtime: Path, changes: dict) -> dict:
    cur = load(runtime)
    for key, value in (changes or {}).items():
        if key not in DEFAULTS:
            raise ValueError(f"unknown setting {key!r}; one of: {', '.join(DEFAULTS)}")
        v = _norm(key, value)
        if v is None:
            allowed = THEMES if key == "theme" else _CHOICES[key]
            raise ValueError(f"unknown {key} {value!r}; one of: {', '.join(str(a) for a in allowed)}")
        cur[key] = v
    f = _file(runtime)
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(cur, indent=1), encoding="utf-8")       # no BOM
    tmp.replace(f)
    return cur
