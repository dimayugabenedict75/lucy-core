"""Preview store (plan V8 phase N4): where generated web pages wait for a few minutes so the chat can show them in a sandbox.

Lucy's own page has a strict security policy (no inline scripts), so a page Lucy wrote can not run inside it, and it must never run in Lucy's
origin anyway: that is how a prompt-injected reply could reach your keys and your files. Instead the chat posts the code here, gets an
unguessable address back, and shows that address in a sandboxed frame (src/lucy/server/routes_preview.py sets the sandbox).

Memory only, on purpose: nothing is written to disk, the Library or the chat history; a restart forgets everything; items expire (one hour) and
only the newest few are kept. No FastAPI here, so it is tested anywhere (tests/test_preview.py).
"""
from __future__ import annotations

import secrets
import threading
import time
from collections import OrderedDict

MAX_BYTES = 1_500_000          # one page (UTF-8); generated pages are 10-100 KB, this is far above any real one
MAX_ITEMS = 24
TTL_SECONDS = 3600


class BadPreview(ValueError):
    """The code is not something to store. The message is safe to show."""


class PreviewStore:
    def __init__(self, max_items: int = MAX_ITEMS, ttl: float = TTL_SECONDS, clock=time.monotonic):
        self.max_items, self.ttl, self._clock = max_items, ttl, clock
        self._items: "OrderedDict[str, tuple[float, bytes]]" = OrderedDict()
        self._lock = threading.Lock()

    def _expire(self, now: float) -> None:
        for k in [k for k, (t, _) in self._items.items() if now - t > self.ttl]:
            del self._items[k]

    def put(self, html: object) -> str:
        if not isinstance(html, str) or not html.strip():
            raise BadPreview("There is no code to preview.")
        data = html.encode("utf-8", errors="replace")
        if len(data) > MAX_BYTES:
            raise BadPreview("The page is too big to preview.")
        pid = secrets.token_urlsafe(18)                         # 144 random bits: not guessable
        with self._lock:
            now = self._clock()
            self._expire(now)
            self._items[pid] = (now, data)
            while len(self._items) > self.max_items:
                self._items.popitem(last=False)                 # the oldest goes first
        return pid

    def get(self, pid: object) -> bytes | None:
        if not isinstance(pid, str):
            return None
        with self._lock:
            self._expire(self._clock())
            hit = self._items.get(pid)
            return hit[1] if hit else None

    def __len__(self) -> int:
        with self._lock:
            self._expire(self._clock())
            return len(self._items)

    def clear(self) -> None:
        with self._lock:
            self._items.clear()


default = PreviewStore()
