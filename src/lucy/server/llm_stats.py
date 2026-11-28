"""Model speed and prompt-cache statistics (plan item V1). llama-server sends a `timings` object with each streamed
reply (prompt_n = prompt tokens it had to compute, cache_n = prompt tokens reused from its cache, predicted_n /
predicted_per_second = generation). The agent loop hands them to STATS.record(); GET /api/llm/stats and the Health
panel show the summary. A low cache hit rate means every turn recomputes the whole prompt (slow first token):
usually the prompt changes at its start each turn (see LUCY_PROMPT_ORDER, plan item Q2).
"""
from __future__ import annotations

import threading
import time
from collections import deque

KEEP = 200
LOW_HIT_RATE = 0.30          # warn below this, over the last ALARM_WINDOW calls
ALARM_WINDOW = 20


class LlmStats:
    def __init__(self, keep: int = KEEP):
        self._calls: deque = deque(maxlen=keep)
        self._lock = threading.Lock()

    def record(self, model: str, timings: dict, now: float | None = None) -> None:
        if not isinstance(timings, dict):
            return
        def num(k):
            try:
                return float(timings.get(k) or 0)
            except (TypeError, ValueError):
                return 0.0
        row = {"ts": now if now is not None else time.time(), "model": str(model or "?"),
               "prompt_n": int(num("prompt_n")), "cache_n": int(num("cache_n")), "prompt_ms": num("prompt_ms"),
               "predicted_n": int(num("predicted_n")), "predicted_ms": num("predicted_ms"),
               "gen_tps": num("predicted_per_second"), "prompt_tps": num("prompt_per_second")}
        with self._lock:
            self._calls.append(row)

    def summary(self) -> dict:
        with self._lock:
            calls = list(self._calls)
        if not calls:
            return {"calls": 0}
        def hit(rows):
            cached = sum(r["cache_n"] for r in rows)
            total = cached + sum(r["prompt_n"] for r in rows)
            return round(cached / total, 3) if total else None
        gen = [r["gen_tps"] for r in calls if r["gen_tps"] > 0]
        first = [r["prompt_ms"] for r in calls if r["prompt_ms"] > 0]
        recent = calls[-ALARM_WINDOW:]
        recent_hit = hit(recent)
        warn = None
        if len(recent) >= ALARM_WINDOW // 2 and recent_hit is not None and recent_hit < LOW_HIT_RATE:
            warn = (f"prompt cache hit rate is only {recent_hit * 100:.0f}% over the last {len(recent)} calls: "
                    "every turn recomputes most of the prompt (slow first token)")
        return {"calls": len(calls), "cache_hit_rate": hit(calls), "recent_cache_hit_rate": recent_hit,
                "gen_tokens_per_s": round(sum(gen) / len(gen), 1) if gen else None,
                "prompt_ms_avg": round(sum(first) / len(first)) if first else None,
                "last": calls[-1], "warning": warn,
                "by_model": {m: len([r for r in calls if r["model"] == m]) for m in sorted({r["model"] for r in calls})}}


STATS = LlmStats()
