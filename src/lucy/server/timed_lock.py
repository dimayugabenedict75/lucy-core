"""V7 G4: measure before fixing. The one SQLite connection sits behind one RLock; a slow holder (a big summary write,
a VACUUM) makes every other request wait. This RLock writes a warning with the holder's place in the code when it was
held longer than LUCY_LOCK_WARN_MS (default 250 ms), and keeps simple numbers (`stats()`, shown by the doctor).
Re-entrant like threading.RLock; only the OUTERMOST hold is timed."""
from __future__ import annotations

import logging
import os
import sys
import threading
import time

log = logging.getLogger("lucy.core.db")


class TimedRLock:
    def __init__(self, name: str = "db", warn_ms: float | None = None):
        self._lock = threading.RLock()
        self._local = threading.local()
        self.name = name
        self.warn_ms = float(os.environ.get("LUCY_LOCK_WARN_MS", "250")) if warn_ms is None else warn_ms
        self.holds = 0
        self.slow = 0
        self.max_ms = 0.0
        self.max_where = ""

    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool:
        ok = self._lock.acquire(blocking, timeout)
        if ok:
            depth = getattr(self._local, "depth", 0)
            if depth == 0:
                self._local.t0 = time.perf_counter()
                f = sys._getframe(2) if hasattr(sys, "_getframe") else None
                self._local.where = f"{os.path.basename(f.f_code.co_filename)}:{f.f_lineno} {f.f_code.co_name}" if f else "?"
            self._local.depth = depth + 1
        return ok

    def release(self) -> None:
        depth = getattr(self._local, "depth", 1) - 1
        self._local.depth = depth
        if depth == 0:
            ms = (time.perf_counter() - self._local.t0) * 1000
            self.holds += 1
            if ms > self.max_ms:
                self.max_ms, self.max_where = ms, self._local.where
            if ms >= self.warn_ms:
                self.slow += 1
                log.warning("%s lock held %.0f ms by %s (other requests waited)", self.name, ms, self._local.where)
        self._lock.release()

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, *exc):
        self.release()
        return False

    def stats(self) -> dict:
        return {"holds": self.holds, "slow": self.slow, "max_ms": round(self.max_ms, 1), "max_where": self.max_where,
                "warn_ms": self.warn_ms}
