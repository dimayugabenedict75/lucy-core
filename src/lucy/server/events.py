"""Realtime sync between screens (plan V7 C3): the desktop app, the PC browser and the phone see new chats, renames,
deletes and new messages without a refresh. The user's choice (session 9): other screens get the FINISHED reply
(no live mirroring of the text while she writes).

  bus.publish(type, **data)   from any thread; events are small (ids only, never whole chats)
  GET /api/events?since=N     SSE per open page: replays what it missed from a ring buffer (Last-Event-ID works too),
                              then live events, a ": ping" every PING_S seconds; "resync" when the page is too far
                              behind or Lucy restarted (the boot id changed) -> the page reloads its lists once
Types: session_created, session_changed (rename / pin), session_deleted, message_added (session, id, role),
turn_started, turn_finished. The page fetches only what changed. Pattern: proactive/web.py (async generator,
is_disconnected checks); NOT the old log stream (V7 G1).
"""
from __future__ import annotations

import asyncio
import json
import secrets
import threading
import time
from collections import deque
from typing import AsyncIterator, Awaitable, Callable, Optional

RING = 500
PING_S = 20.0


class EventBus:
    def __init__(self, ring: int = RING):
        self.boot = secrets.token_hex(4)           # changes on every start: a page from before a restart resyncs
        self._ring: deque = deque(maxlen=ring)
        self._next = 1
        self._lock = threading.Lock()
        self._subs: list = []                        # (loop, asyncio.Queue)

    def publish(self, type_: str, **data) -> dict:
        with self._lock:
            ev = {"id": self._next, "type": type_, "ts": time.time(), **data}
            self._next += 1
            self._ring.append(ev)
            subs = list(self._subs)
        for loop, q in subs:
            try:
                loop.call_soon_threadsafe(q.put_nowait, ev)
            except RuntimeError:                     # that page's loop is gone
                pass
        return ev

    def since(self, last_id: int) -> Optional[list]:
        """Events after last_id, or None when they are no longer in the ring (the page must resync)."""
        with self._lock:
            if not self._ring:
                return [] if last_id < self._next else []
            first = self._ring[0]["id"]
            if last_id and last_id < first - 1:
                return None
            return [e for e in self._ring if e["id"] > last_id]

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue()
        with self._lock:
            self._subs.append((asyncio.get_running_loop(), q))
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        with self._lock:
            self._subs = [(lp, x) for lp, x in self._subs if x is not q]

    def count(self) -> int:
        with self._lock:
            return len(self._subs)


bus = EventBus()


def _sse(ev: dict, boot: str) -> str:
    return f"id: {boot}-{ev['id']}\ndata: {json.dumps(ev, ensure_ascii=False)}\n\n"


def parse_last(value: Optional[str], boot: str) -> tuple:
    """'<boot>-<n>' -> (n, same_boot). A plain number counts as this boot."""
    v = str(value or "").strip()
    if not v:
        return 0, True
    b, _, n = v.rpartition("-")
    try:
        return int(n), (not b or b == boot)
    except ValueError:
        return 0, False


async def stream(is_disconnected: Callable[[], Awaitable[bool]], last: Optional[str] = None,
                 b: Optional[EventBus] = None, ping_every: float = PING_S) -> AsyncIterator[str]:
    b = b or bus
    q = b.subscribe()
    try:
        yield "retry: 3000\n\n"
        n, same = parse_last(last, b.boot)
        missed = b.since(n) if same else None
        if missed is None:
            yield _sse({"id": 0, "type": "resync", "boot": b.boot}, b.boot)
        else:
            yield f": hello {b.boot}\n\n"
            for ev in missed:
                yield _sse(ev, b.boot)
        seen = max([n] + [e["id"] for e in (missed or [])])
        while True:
            if await is_disconnected():
                return
            try:
                ev = await asyncio.wait_for(q.get(), timeout=ping_every)
            except asyncio.TimeoutError:
                yield ": ping\n\n"
                continue
            if ev["id"] <= seen:
                continue
            seen = ev["id"]
            yield _sse(ev, b.boot)
    finally:
        b.unsubscribe(q)
