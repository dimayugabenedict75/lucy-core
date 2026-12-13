"""The activity timeline (plan V6 phase E1): a compact record of what the PC was doing, kept a few days.

runtime/data/activity.sqlite, one row per SEGMENT = one app (and title) in front, from `start` to `end`, with how many
of those seconds had keyboard / mouse input (`active_s`). Samples come every few seconds; only changes are written
(the open segment lives in memory and is saved when the app or title changes, or once a minute).

Settings (runtime/data/awareness.json, Settings > Awareness):
  enabled      noticing on / off (off = nothing is sampled or kept)
  titles       read window titles (private apps never)
  private      extra private words (apps / titles) besides sensor.PRIVATE_DEFAULT
  categories   {"process.exe": "coding" | "browser" | ...} the user's own corrections
  paused_until one-click pause (epoch seconds)
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Optional

from .sensor import PRIVATE_DEFAULT, Sample

KEEP_DAYS = 3
FLUSH_S = 60.0
DEFAULTS = {"enabled": True, "titles": True, "private": [], "categories": {}, "paused_until": 0,
            "screen": "ask"}             # V6 H: "ask" = she looks only when you ask; "watch" = about once a minute


class Settings:
    def __init__(self, path: Path):
        self.path = Path(path)

    def load(self) -> dict:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            d = d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            d = {}
        out = {**DEFAULTS, **{k: v for k, v in d.items() if k in DEFAULTS}}
        out["private"] = [str(x).strip()[:60] for x in (out.get("private") or []) if str(x).strip()][:100]
        out["categories"] = {str(k).lower()[:80]: str(v)[:20] for k, v in (out.get("categories") or {}).items()}
        out["screen"] = out.get("screen") if out.get("screen") in ("ask", "watch") else "ask"
        return out

    def save(self, changes: dict) -> dict:
        cur = self.load()
        for k, v in (changes or {}).items():
            if k in DEFAULTS:
                cur[k] = v
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(cur, indent=1), encoding="utf-8")
        tmp.replace(self.path)
        return self.load()

    def private_words(self, d: Optional[dict] = None) -> list:
        d = d or self.load()
        return list(PRIVATE_DEFAULT) + list(d.get("private") or [])

    def paused(self, now: float, d: Optional[dict] = None) -> bool:
        d = d or self.load()
        return float(d.get("paused_until") or 0) > now


class Timeline:
    def __init__(self, path: Path, keep_days: int = KEEP_DAYS):
        self.path = Path(path)
        self.keep_s = keep_days * 86400
        self._lock = threading.Lock()
        self.cur: Optional[dict] = None              # the open segment (not yet written, or written and growing)
        self._last_flush = 0.0
        self._init()

    def _db(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        c = sqlite3.connect(str(self.path), timeout=5)
        c.row_factory = sqlite3.Row
        return c

    def _init(self) -> None:
        with self._db() as c:
            c.execute("CREATE TABLE IF NOT EXISTS segments (id INTEGER PRIMARY KEY, start REAL, end REAL, app TEXT, "
                      "title TEXT, category TEXT, active_s REAL, fullscreen TEXT)")
            c.execute("CREATE INDEX IF NOT EXISTS seg_end ON segments(end)")
            have = {r[1] for r in c.execute("PRAGMA table_info(segments)")}
            for col in ("side_app", "side_title", "side_category"):     # V6 H: an older database gets the columns
                if col not in have:
                    c.execute(f"ALTER TABLE segments ADD COLUMN {col} TEXT DEFAULT ''")
            c.execute("CREATE TABLE IF NOT EXISTS screen_notes (id INTEGER PRIMARY KEY, t REAL, text TEXT)")

    def add(self, s: Sample, category: str, interval: float, side_category: str = "") -> None:
        """One sample. Active = there was input within the sampling interval (plus a little slack)."""
        active = interval if s.idle_s <= interval + 2 else 0.0
        with self._lock:
            cur = self.cur
            same = cur and cur["app"] == s.app and cur["title"] == s.title and cur["fullscreen"] == s.fullscreen \
                and cur.get("side_app", "") == s.side_app \
                and s.t - cur["end"] <= interval * 3                       # a gap (sleep, pause) starts a new one
            if same:
                cur["end"] = s.t
                cur["active_s"] += active
                if s.t - self._last_flush >= FLUSH_S:
                    self._write(cur)
                return
            if cur:
                self._write(cur)
            self.cur = {"id": None, "start": s.t, "end": s.t, "app": s.app, "title": s.title, "category": category,
                        "active_s": active, "fullscreen": s.fullscreen, "side_app": s.side_app,
                        "side_title": s.side_title, "side_category": side_category}
            self._write(self.cur)

    def _write(self, seg: dict) -> None:
        with self._db() as c:
            if seg.get("id") is None:
                cur = c.execute("INSERT INTO segments (start, end, app, title, category, active_s, fullscreen, "
                                "side_app, side_title, side_category) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                                (seg["start"], seg["end"], seg["app"], seg["title"], seg["category"], seg["active_s"],
                                 seg["fullscreen"], seg.get("side_app", ""), seg.get("side_title", ""),
                                 seg.get("side_category", "")))
                seg["id"] = cur.lastrowid
            else:
                c.execute("UPDATE segments SET end = ?, active_s = ? WHERE id = ?",
                          (seg["end"], seg["active_s"], seg["id"]))
        self._last_flush = seg["end"]

    def since(self, ts: float) -> list:
        """Segments that end after ts, oldest first (the open one included, up to date)."""
        with self._lock:
            if self.cur and self.cur.get("id") is not None:
                self._write(self.cur)
            with self._db() as c:
                rows = c.execute("SELECT * FROM segments WHERE end >= ? ORDER BY start", (ts,)).fetchall()
        return [dict(r) for r in rows]

    def prune(self, now: Optional[float] = None) -> int:
        now = time.time() if now is None else now
        with self._lock, self._db() as c:
            c.execute("DELETE FROM screen_notes WHERE t < ?", (now - self.keep_s,))
            return c.execute("DELETE FROM segments WHERE end < ?", (now - self.keep_s,)).rowcount

    # ---- V6 H: what she saw on the screen (text only; the picture is never kept)
    def add_note(self, t: float, text: str) -> None:
        with self._lock, self._db() as c:
            c.execute("INSERT INTO screen_notes (t, text) VALUES (?, ?)", (t, str(text)[:300]))

    def last_note(self, since: float) -> Optional[dict]:
        with self._lock, self._db() as c:
            r = c.execute("SELECT t, text FROM screen_notes WHERE t >= ? ORDER BY t DESC LIMIT 1", (since,)).fetchone()
        return dict(r) if r else None

    def forget_all(self) -> None:
        """Settings > Awareness > Forget what you noticed."""
        with self._lock, self._db() as c:
            c.execute("DELETE FROM segments")
            c.execute("DELETE FROM screen_notes")
            self.cur = None
