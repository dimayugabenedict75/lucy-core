"""Local tool usage statistics (plan item O6): calls, successes, failures and time per tool since Lucy started.
Recorded by AgentLoop._execute_one; shown by GET /api/usage and the Health panel "Tools" card. Nothing leaves the PC.
"""
from __future__ import annotations

import threading


class UsageStats:
    def __init__(self):
        self._t: dict = {}
        self._lock = threading.Lock()

    def record(self, tool: str, ok: bool, ms: int, error: str = "") -> None:
        with self._lock:
            row = self._t.setdefault(tool, {"calls": 0, "ok": 0, "failed": 0, "total_ms": 0, "last_error": ""})
            row["calls"] += 1
            row["ok" if ok else "failed"] += 1
            row["total_ms"] += max(0, int(ms))
            if not ok and error:
                row["last_error"] = str(error)[:200]

    def summary(self, top: int = 25) -> dict:
        with self._lock:
            rows = [{"tool": k, **v, "avg_ms": round(v["total_ms"] / v["calls"]) if v["calls"] else 0,
                     "success_rate": round(v["ok"] / v["calls"], 3) if v["calls"] else None}
                    for k, v in self._t.items()]
        rows.sort(key=lambda r: (-r["calls"], r["tool"]))
        calls = sum(r["calls"] for r in rows)
        ok = sum(r["ok"] for r in rows)
        return {"calls": calls, "success_rate": round(ok / calls, 3) if calls else None, "tools": rows[:top]}


STATS = UsageStats()
