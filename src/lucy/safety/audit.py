"""Append-only audit log: one JSON line per tool call (runtime/logs/audit.jsonl).

Fields: ts, session, tool, tier, decision (auto|approved|denied|refused), by (policy|user|session_rule|timeout|
no_approver|hard_rule|direct), reason, args (shortened, secrets masked), ok, ms, result (first chars), model (the model
that asked for the call, e.g. "Lucy 12B"; set by the agent loop through MODEL, plan V7 G7).
The agent's file tools cannot write this file (policy: Lucy safety state) and nothing in Lucy ever rewrites it.

Tamper evidence (plan item O4): every line also has `prev` (the previous line's `h`) and `h` = sha256(prev + the
line's other fields as sorted JSON), first 32 hex chars. `verify(path)` walks the chain: an edited line or a deleted
line in the middle breaks it at that point. Lines written before the chain existed are skipped. Limit: lines cut
off the END cannot be detected from the file alone.
"""
from __future__ import annotations

import contextvars
import hashlib
import json
import re
import threading
import time
from pathlib import Path
from typing import Any

# G7: which model made the tool call (the agent loop sets it before each call; tasks and threads inherit it).
MODEL: contextvars.ContextVar = contextvars.ContextVar("lucy_audit_model", default=None)

_SECRET_KEY = re.compile(r"(?i)(pass(word)?|secret|token|api[_-]?key|authorization|cookie)")
_SECRET_VAL = re.compile(r"(?i)\b(sk-[a-z0-9_-]{12,}|gh[pousr]_[a-z0-9]{20,}|AIza[0-9a-z_-]{30,}|ya29\.[0-9a-z_-]{20,})")


def redact(v: Any, depth: int = 0) -> Any:
    if depth > 4:
        return "..."
    if isinstance(v, dict):
        return {k: ("***" if _SECRET_KEY.search(str(k)) else redact(x, depth + 1)) for k, x in list(v.items())[:30]}
    if isinstance(v, (list, tuple)):
        return [redact(x, depth + 1) for x in list(v)[:30]]
    if isinstance(v, str):
        s = _SECRET_VAL.sub("***", v)
        return s if len(s) <= 400 else s[:400] + f"...(+{len(s) - 400} chars)"
    return v


def _chain_hash(prev: str, entry: dict) -> str:
    body = {k: v for k, v in entry.items() if k not in ("h", "prev")}
    canon = json.dumps(body, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256((prev + "\n" + canon).encode("utf-8")).hexdigest()[:32]


def _last_hash(path: Path) -> str:
    """`h` of the last chained line ('' if none). Reads only the end of the file."""
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - 65536))
            tail = f.read().decode("utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    for ln in reversed(tail):
        try:
            h = json.loads(ln).get("h")
        except (ValueError, AttributeError):
            continue
        if h:
            return str(h)
    return ""


def verify(path: Path) -> dict:
    """{"ok": bool, "chained": n, "legacy": n, "problem": text or None, "line": n or None}."""
    out = {"ok": True, "chained": 0, "legacy": 0, "problem": None, "line": None}
    prev, started = "", False
    try:
        f = open(path, "r", encoding="utf-8")
    except FileNotFoundError:
        return out
    except OSError as e:
        return {**out, "ok": False, "problem": f"cannot read: {e}"}
    with f:
        for no, ln in enumerate(f, 1):
            if not ln.strip():
                continue
            try:
                entry = json.loads(ln)
            except ValueError:
                return {**out, "ok": False, "problem": "a line is not valid JSON (edited?)", "line": no}
            if "h" not in entry:
                if started:
                    return {**out, "ok": False, "problem": "a line without a hash after the chain started", "line": no}
                out["legacy"] += 1
                continue
            if started and entry.get("prev") != prev:
                return {**out, "ok": False, "problem": "the chain is broken (a line before this one was removed "
                                                       "or changed)", "line": no}
            if _chain_hash(entry.get("prev", ""), entry) != entry["h"]:
                return {**out, "ok": False, "problem": "this line was changed after it was written", "line": no}
            started, prev = True, entry["h"]
            out["chained"] += 1
    return out


class AuditLog:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.Lock()
        self._prev: str | None = None                                   # read lazily from the file

    def write(self, **entry: Any) -> None:
        entry = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), **entry}
        model = MODEL.get()
        if model and "tool" in entry and "model" not in entry:
            entry["model"] = str(model)[:60]
        if "args" in entry:
            entry["args"] = redact(entry["args"])
        entry = json.loads(json.dumps(entry, ensure_ascii=False, default=str))   # exactly what will be stored
        try:
            with self._lock:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                if self._prev is None:
                    self._prev = _last_hash(self.path)
                entry.pop("h", None)
                entry["prev"] = self._prev
                entry["h"] = _chain_hash(self._prev, entry)
                line = json.dumps(entry, ensure_ascii=False, default=str)
                with open(self.path, "a", encoding="utf-8") as f:      # append mode only: never truncates
                    f.write(line + "\n")
                self._prev = entry["h"]
        except OSError:
            pass                                                         # auditing must never break a tool call

    def tail(self, n: int = 50) -> list:
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                lines = f.readlines()[-n:]
        except OSError:
            return []
        out = []
        for ln in lines:
            try:
                out.append(json.loads(ln))
            except ValueError:
                continue
        return out
