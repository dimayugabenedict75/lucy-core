"""Settings of the chat page that follow you from device to device (plan V5 phase D): today the theme.

Kept in runtime/data/ui_settings.json, so the phone and the PC show the same look (the user, 2026-12-07). The page
also keeps a copy in its browser storage only to paint the right colours before the first request comes back.
No FastAPI here: tested anywhere (tests/test_themes.py).
"""
from __future__ import annotations

import json
from pathlib import Path

# The themes (V5 D). The old Light / Dark switch is gone: "dark" was Circuit, "light" becomes Soft light.
THEMES = ("circuit", "oilslick", "luxury", "glass", "paper", "minimal")
DEFAULT_THEME = "circuit"
_OLD = {"dark": "circuit", "light": "paper"}


def normalize_theme(value) -> str:
    v = str(value or "").strip().lower()
    v = _OLD.get(v, v)
    return v if v in THEMES else DEFAULT_THEME


def _file(runtime: Path) -> Path:
    return Path(runtime) / "data" / "ui_settings.json"


def load(runtime: Path) -> dict:
    try:
        d = json.loads(_file(runtime).read_text(encoding="utf-8-sig"))
        d = d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        d = {}
    return {"theme": normalize_theme(d.get("theme"))}


def save(runtime: Path, changes: dict) -> dict:
    cur = load(runtime)
    if "theme" in (changes or {}):
        if str(changes["theme"]).strip().lower() not in THEMES + tuple(_OLD):
            raise ValueError(f"unknown theme; one of: {', '.join(THEMES)}")
        cur["theme"] = normalize_theme(changes["theme"])
    f = _file(runtime)
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(cur, indent=1), encoding="utf-8")       # no BOM
    tmp.replace(f)
    return cur
