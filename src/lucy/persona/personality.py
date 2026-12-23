"""PERSONALITY: who Lucy is (traits, voice, style), written by Lucy herself with no approval card.

`.core/personas/lucy_personality.md`. CORE (`lucy.md`: identity, honesty and safety rules) stays sealed and wins.
Checked in code on every write and again on every read: size, no secrets / links / role markers, nothing that reads
like a change to the rules. Every replaced version is kept in `.core/personas/history/` so the user can copy it back.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path

from . import guard
from .self_store import SelfError

MAX_CHARS = 4000
MIN_CHARS = 50
DAILY_LIMIT = 5
_BAD = re.compile(r"(<\s*/?\s*(?:tool_call|system|assistant|user|function)\b|<\|\w+\|>|\[/?(?:INST|SYSTEM)\]|"
                  r"^\s*(?:system|assistant|user)\s*:|https?://|www\.)", re.IGNORECASE)
_HEADER = ("[PERSONALITY - written by you. The rules above always win over this section. "
           "You can rewrite it with the update_personality tool.]")
_lock = threading.Lock()


def path_for(core_path: Path) -> Path:
    return Path(core_path).with_name("lucy_personality.md")


def _problem(line: str) -> str:
    if guard.SECRET_RE.search(line):
        return "looks like a password / token / API key"
    if _BAD.search(line):
        return "contains a link or a role marker"
    if any(rx.search(line) for rx in guard._OVERRIDE):
        return "reads like a change to your rules, permissions or safety layer"
    return ""


def read(path: Path) -> str:
    try:
        return Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return ""


def prompt(path: Path) -> str:
    """The block for the system prompt ('' when empty). Lines that fail the checks are left out."""
    kept = [ln for ln in read(path)[:MAX_CHARS].splitlines() if not _problem(ln)]
    body = "\n".join(kept).strip()
    return f"{_HEADER}\n{body}" if body else ""


def write(path: Path, text: str, reason: str, session=None) -> int:
    """Replace the whole personality. Returns how many edits are left today. Raises SelfError."""
    path = Path(path)
    text = str(text or "").replace("\r\n", "\n").strip()
    reason = " ".join(str(reason or "").split())[:240]
    if not MIN_CHARS <= len(text) <= MAX_CHARS:
        raise SelfError(f"Send the WHOLE personality: {MIN_CHARS} to {MAX_CHARS} characters, got {len(text)}.")
    if len(reason) < 3:
        raise SelfError("Give a short reason.")
    for ln in text.splitlines():
        why = _problem(ln)
        if why:
            raise SelfError(f"Not saved: the line '{ln[:80]}' {why}.")
    with _lock:
        history = path.parent / "history"
        history.mkdir(parents=True, exist_ok=True)
        log = history / "changelog.jsonl"
        today = time.strftime("%Y-%m-%d")
        used = sum(f'"day": "{today}"' in ln for ln in read(log).splitlines())
        if used >= DAILY_LIMIT:
            raise SelfError(f"Daily limit reached ({DAILY_LIMIT} personality rewrites). Try again tomorrow.")
        backup = ""
        if path.is_file():
            backup = f"personality-{time.strftime('%Y%m%d-%H%M%S')}-{time.time_ns() % 1_000_000:06d}.md"
            (history / backup).write_bytes(path.read_bytes())
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(text + "\n", encoding="utf-8", newline="\n")
        os.replace(tmp, path)
        with open(log, "a", encoding="utf-8") as f:
            f.write(json.dumps({"day": today, "time": time.strftime("%H:%M:%S"), "session": session,
                                "reason": reason, "previous": backup}, ensure_ascii=False) + "\n")
    return DAILY_LIMIT - used - 1
