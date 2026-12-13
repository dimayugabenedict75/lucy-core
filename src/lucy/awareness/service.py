"""The awareness service (plan V6 phase E): samples the PC every few seconds into the timeline, and tells the
proactive engine's "notice" watcher what the picture is right now. Runs inside the proactive engine (started and
stopped with it); never touches the model.
"""
from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path
from typing import Callable, Optional

from . import sensor as _sensor
from . import understand as U
from .timeline import Settings, Timeline

log = logging.getLogger("lucy.core.awareness")

INTERVAL_S = 5.0
LOOK_BACK_S = 4 * 3600
WATCH_S = 60.0                      # V6 H: watch mode looks about once a minute (only described when it changed)
NOTE_FRESH_S = 10 * 60              # a screen note older than this is not "what is on screen now"


class AwarenessService:
    def __init__(self, runtime: Path, *, clock: Callable[[], float] = time.time,
                 read: Optional[Callable] = None, interval: float = INTERVAL_S,
                 describe: Optional[Callable] = None, can_see: Optional[Callable] = None,
                 grabber: Optional[Callable] = None):
        data = Path(runtime) / "data"
        self.tmp = Path(runtime) / "tmp"
        self.describe, self.can_see, self.grabber = describe, can_see, grabber   # V6 H (None = no watch mode)
        self._last_hash: Optional[int] = None
        self._last_watch = 0.0
        self.settings = Settings(data / "awareness.json")
        self.timeline = Timeline(data / "activity.sqlite")
        self.clock, self.interval = clock, interval
        self._read = read or _sensor.read_windows        # tests pass a fake (now, titles=, private=) -> Sample
        self.last: Optional[_sensor.Sample] = None
        self._task: Optional[asyncio.Task] = None
        self._stop = asyncio.Event()
        self._pruned = 0.0

    # ---------------------------------------------------------------------------------------------- sampling
    def sample_once(self, now: Optional[float] = None) -> Optional[_sensor.Sample]:
        now = self.clock() if now is None else now
        d = self.settings.load()
        if not d.get("enabled") or self.settings.paused(now, d):
            self.last = None
            return None
        s = self._read(now, titles=bool(d.get("titles")), private=self.settings.private_words(d))
        if s is None:
            return None
        cat = U.category(s.app, s.title, d.get("categories"), s.fullscreen)
        side_cat = U.category(s.side_app, s.side_title, d.get("categories")) if s.side_app else ""
        self.timeline.add(s, cat, self.interval, side_cat)
        self.last = s
        if now - self._pruned > 3600:
            self._pruned = now
            self.timeline.prune(now)
        return s

    # ---------------------------------------------------------------------------------------------- V6 H: watch mode
    async def watch_once(self, now: Optional[float] = None) -> Optional[str]:
        """One look in watch mode: only when it is on, nothing is paused or fullscreen (a game), the model is loaded
        and idle, and the screen really changed since the last look. Keeps her one-line description; the picture is
        deleted. Returns the new note (or None)."""
        from . import screen as SC
        now = self.clock() if now is None else now
        d = self.settings.load()
        if d.get("screen") != "watch" or not d.get("enabled") or self.settings.paused(now, d):
            return None
        if self.describe is None or (self.last and self.last.fullscreen):
            return None
        if self.can_see is not None and not await self.can_see():
            return None                                        # asleep (Lazy) or busy replying: never wake it
        grab = self.grabber or SC.grab
        img = await asyncio.to_thread(grab)
        h = SC.fingerprint(img)
        if not SC.changed(self._last_hash, h):
            return None                                        # the same screen: costs nothing
        text = await SC.look(self.describe, self.tmp, SC.WATCH_PROMPT, img=img)
        self._last_hash = h
        if not text or text.lower().strip(" .") == "unclear":
            return None
        self.timeline.add_note(now, text)
        from lucy import untrusted as _untrusted                # I1: a web page on the screen is not an instruction
        _untrusted.mark_screen_text(text)
        return text

    async def run(self) -> None:
        while not self._stop.is_set():
            try:
                await asyncio.to_thread(self.sample_once)
            except Exception:                                  # noqa: BLE001 - noticing must never break Lucy
                log.exception("awareness: sampling failed")
            if self.clock() - self._last_watch >= WATCH_S:
                self._last_watch = self.clock()
                try:
                    await self.watch_once()
                except Exception:                              # noqa: BLE001 - seeing must never break Lucy
                    log.exception("awareness: watching the screen failed")
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self.interval)
            except asyncio.TimeoutError:
                pass

    def start(self) -> None:
        if self._task and not self._task.done():
            return
        self._stop.clear()
        self._task = asyncio.get_running_loop().create_task(self.run(), name="lucy-awareness")

    async def stop(self) -> None:
        self._stop.set()
        if self._task:
            try:
                await asyncio.wait_for(self._task, timeout=5)
            except (asyncio.TimeoutError, asyncio.CancelledError, Exception):   # noqa: BLE001
                self._task.cancel()
            self._task = None

    # ---------------------------------------------------------------------------------------------- reading
    def picture(self, now: Optional[float] = None, **thresholds) -> Optional[U.Picture]:  # breather / stretch / stuck_min
        now = self.clock() if now is None else now
        d = self.settings.load()
        if not d.get("enabled") or self.settings.paused(now, d):
            return None
        segs = self.timeline.since(now - LOOK_BACK_S)
        last = self.last
        pic = U.read(segs, now, idle_s=last.idle_s if last else 0.0, fullscreen=last.fullscreen if last else "",
                     **thresholds)
        note = self.timeline.last_note(now - NOTE_FRESH_S)            # V6 H: what she last saw on the screen
        if note:
            pic.screen = note["text"]
            if pic.moment:
                pic.moment["facts"]["screen"] = note["text"]
        return pic

    def status(self, now: Optional[float] = None) -> dict:
        now = self.clock() if now is None else now
        d = self.settings.load()
        pic = self.picture(now) if d.get("enabled") else None
        last = self.last
        return {"enabled": bool(d.get("enabled")), "titles": bool(d.get("titles")), "screen": d.get("screen", "ask"),
                "side": {"app": last.side_app if last else "", "category": pic.side_category if pic else ""},
                "paused_until": float(d.get("paused_until") or 0) if self.settings.paused(now, d) else 0,
                "private": d.get("private") or [], "private_default": list(_sensor.PRIVATE_DEFAULT),
                "categories": d.get("categories") or {},
                "now": {"app": last.app if last else "", "category": pic.now_category if pic else "",
                        "state": pic.state if pic else "", "idle_s": round(last.idle_s) if last else None}}


def learned_multiplier(events: list, now: float, grace_s: float = 1800) -> float:
    """How much longer (> 1) or sooner (< 1) this kind of nudge should wait, from how the last ones went (oldest
    first): answered -> x0.85, dismissed / muted / ignored for grace_s -> x1.3; kept within 0.7..3."""
    m = 1.0
    for e in events[-6:]:
        fb = str(e.get("feedback") or "").lower()
        if e.get("engaged"):
            m *= 0.85
        elif fb in ("dismiss", "dismissed", "mute", "muted", "snooze") or now - float(e.get("ts") or now) > grace_s:
            m *= 1.3
    return max(0.7, min(3.0, m))
