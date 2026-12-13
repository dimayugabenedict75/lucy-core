"""The cognitive thread (plan V7 D): Lucy's private side-thoughts.

Lucy asked for "a dedicated internal-monologue track ... side-thoughts I don't always say out loud", e.g. "I noticed
Benny mentioned speed three times in the last five minutes" or "if I use this tool, it will affect that variable".

The user's decisions (session 9): thoughts are written by CHEAP RULES ONLY (never an extra model call) and are HIDDEN
(a Thoughts panel in Settings shows them, with delete, clear and pause). They never speak aloud and are not exported.

  D1 store    runtime/data/thoughts.sqlite: text, kind (caution / observation / link / question), source, session,
              created, expires, strength, uses. Capped (MAX_ROWS), expiring, deduplicated (the same thought again only
              makes it stronger).
  D2 writing  rules at fixed points: a user message (a word said in 3+ of the last messages within 30 min; a
              correction "no, I meant..."), a tool result (the same tool failing twice; the user denying a call).
  D3 using    up to MAX_IN_PROMPT relevant thoughts (word overlap with the new message, plus the newest of this chat)
              ride LATE on the user's message as a harness note (never early: the prompt cache, V6 B2), capped at
              MAX_BLOCK_CHARS. Framed as hints, not facts.
F4 (adaptive friction) may switch the writing off under load: `enabled_now()` asks lucy.friction.
"""
from __future__ import annotations

import json
import logging
import re
import sqlite3
import threading
import time
from collections import deque
from pathlib import Path
from typing import Callable, Deque, Dict, List, Optional

log = logging.getLogger("lucy.core.thoughts")

KINDS = ("caution", "observation", "link", "question")
MAX_ROWS = 300
MAX_IN_PROMPT = 4
MAX_BLOCK_CHARS = 700
REPEAT_MIN = 3                 # a word in this many of the user's recent messages ...
REPEAT_WINDOW_S = 30 * 60      # ... within this time
TTL = {"caution": 3 * 86400, "observation": 2 * 86400, "link": 7 * 86400, "question": 86400}
_STOP = set("""about above after again against also because been before being below between both could does doing
down during each from further have having here hers herself himself into itself just more most myself once only other
ours ourselves over same should some such than that their theirs them themselves then there these they this those
through under until very what when where which while whom will with would your yours yourself yourselves please thanks
thank lucy want need make like know think really still just okay yeah sure maybe something anything everything thing
things good well right going gonna wanna that's it's what's don't can't isn't didn't doesn't""".split())
_WORD = re.compile(r"[a-zA-Z][a-zA-Z0-9_\-']{3,}")
_CORRECTION = re.compile(r"^\s*(?:no[,.!]|no\s+(?:i|that|it|not|the)\b|nope\b|not that\b|that'?s (?:wrong|not)\b|"
                         r"wrong\b|i meant\b|i said\b|actually,|you misunderstood|that is not what)", re.IGNORECASE)
NOTE = "[Harness note - internal, do not mention or quote it] "


def _words(text: str) -> set:
    return {w.lower().strip("'") for w in _WORD.findall(text or "") if w.lower().strip("'") not in _STOP}


class ThoughtStore:
    def __init__(self, path: Path, clock: Callable[[], float] = time.time, user_name: str = "the user"):
        self.path = Path(path)
        self.settings_path = self.path.with_suffix(".json")
        self.clock, self.user_name = clock, user_name
        self._lock = threading.RLock()
        self._recent: Dict[str, Deque[tuple]] = {}            # session -> (time, words) of the user's last messages
        self._fails: Dict[str, Deque[tuple]] = {}             # session -> (time, tool) of failed tool calls
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as c:
            c.execute("CREATE TABLE IF NOT EXISTS thoughts (id INTEGER PRIMARY KEY, session TEXT, kind TEXT, text TEXT, "
                      "source TEXT, created REAL, expires REAL, strength REAL DEFAULT 1, uses INTEGER DEFAULT 0, "
                      "last_used REAL DEFAULT 0)")
            c.execute("CREATE INDEX IF NOT EXISTS thoughts_session ON thoughts(session, created)")

    def _db(self):
        c = sqlite3.connect(self.path, timeout=5)
        c.row_factory = sqlite3.Row
        return c

    # ------------------------------------------------------------------------------------------- settings
    def paused(self) -> bool:
        try:
            return bool(json.loads(self.settings_path.read_text(encoding="utf-8")).get("paused"))
        except (OSError, ValueError):
            return False

    def set_paused(self, paused: bool) -> None:
        self.settings_path.write_text(json.dumps({"paused": bool(paused)}), encoding="utf-8")

    # ------------------------------------------------------------------------------------------- D1 store
    def add(self, session: Optional[str], kind: str, text: str, source: str) -> Optional[int]:
        """Store a thought (or make an existing identical one stronger). Returns its id."""
        from lucy.untrusted import clean_line
        kind = kind if kind in KINDS else "observation"
        text = clean_line(text, 220)
        if not text:
            return None
        now = self.clock()
        with self._lock, self._db() as c:
            row = c.execute("SELECT id FROM thoughts WHERE session IS ? AND text = ? AND expires > ?",
                            (session, text, now)).fetchone()
            if row:
                c.execute("UPDATE thoughts SET strength = strength + 1, expires = ? WHERE id = ?",
                          (now + TTL[kind], row["id"]))
                return int(row["id"])
            cur = c.execute("INSERT INTO thoughts (session, kind, text, source, created, expires) VALUES (?, ?, ?, ?, ?, ?)",
                            (session, kind, text, source, now, now + TTL[kind]))
            c.execute("DELETE FROM thoughts WHERE expires <= ?", (now,))
            c.execute("DELETE FROM thoughts WHERE id NOT IN (SELECT id FROM thoughts ORDER BY strength DESC, created DESC "
                      "LIMIT ?)", (MAX_ROWS,))
            return int(cur.lastrowid)

    def list(self, limit: int = 200) -> List[dict]:
        with self._lock, self._db() as c:
            rows = c.execute("SELECT * FROM thoughts WHERE expires > ? ORDER BY created DESC LIMIT ?",
                             (self.clock(), int(limit))).fetchall()
        return [dict(r) for r in rows]

    def delete(self, tid: int) -> bool:
        with self._lock, self._db() as c:
            return c.execute("DELETE FROM thoughts WHERE id = ?", (int(tid),)).rowcount > 0

    def clear(self) -> int:
        with self._lock, self._db() as c:
            return c.execute("DELETE FROM thoughts").rowcount

    # ------------------------------------------------------------------------------------------- D2 rules
    def observe_user(self, session: Optional[str], text: str) -> List[int]:
        """Rules on a new user message: repeated topics, corrections."""
        if not text or not text.strip() or self.paused() or not enabled_now():
            return []
        now, made = self.clock(), []
        q = self._recent.setdefault(session or "_", deque(maxlen=12))
        q.append((now, _words(text)))
        fresh = [w for t, w in q if now - t <= REPEAT_WINDOW_S]
        for word in sorted(_words(text)):
            n = sum(1 for ws in fresh if word in ws)
            if n >= REPEAT_MIN:
                first = min(t for t, ws in q if now - t <= REPEAT_WINDOW_S and word in ws)
                mins = max(1, round((now - first) / 60))
                tid = self.add(session, "observation", f"{self.user_name} has mentioned '{word}' {n} times in the "
                                                        f"last {mins} minutes: it matters to them right now.", "repeat")
                if tid:
                    made.append(tid)
        if _CORRECTION.search(text):
            tid = self.add(session, "caution", f"{self.user_name} corrected me: \"{text.strip()[:120]}\" - check what "
                                               "I assumed before the next step.", "correction")
            if tid:
                made.append(tid)
        return made

    def on_trace(self, ev: dict) -> Optional[int]:
        """Rules on the agent loop's trace: a tool failing twice, a call the user denied."""
        if not isinstance(ev, dict) or ev.get("event") != "tool" or ev.get("ok") is not False:
            return None
        if self.paused() or not enabled_now():
            return None
        session, tool, now = ev.get("session"), str(ev.get("tool") or "?"), self.clock()
        err = str(ev.get("error") or "")
        if "DENIED" in err:
            return self.add(session, "caution", f"{self.user_name} denied {tool} ({str(ev.get('args') or '')[:80]}): do "
                                                "not try it again without asking.", "denied")
        q = self._fails.setdefault(session or "_", deque(maxlen=20))
        q.append((now, tool))
        n = sum(1 for t, name in q if name == tool and now - t <= 15 * 60)
        if n >= 2:
            return self.add(session, "caution", f"{tool} failed {n} times here (last: {err[:80]}): use a different "
                                                "approach instead of repeating it.", "tool_failures")
        return None

    # ------------------------------------------------------------------------------------------- D3 use
    def relevant(self, session: Optional[str], text: str, n: int = MAX_IN_PROMPT) -> List[dict]:
        if self.paused():
            return []
        now, want = self.clock(), _words(text)
        with self._lock, self._db() as c:
            rows = [dict(r) for r in c.execute("SELECT * FROM thoughts WHERE expires > ? AND (session IS ? OR "
                                               "kind = 'link') ORDER BY created DESC LIMIT 60", (now, session))]
        scored = []
        for r in rows:
            overlap = len(want & _words(r["text"]))
            recent = 1 if now - r["created"] < 1800 else 0
            if overlap or recent:
                scored.append((overlap * 2 + recent + min(r["strength"], 3) * 0.2, r))
        scored.sort(key=lambda t: -t[0])
        out, size = [], 0
        for _s, r in scored:
            if len(out) >= n or size + len(r["text"]) > MAX_BLOCK_CHARS:
                break
            out.append(r)
            size += len(r["text"])
        if out:
            with self._lock, self._db() as c:
                c.executemany("UPDATE thoughts SET uses = uses + 1, last_used = ? WHERE id = ?", [(now, r["id"]) for r in out])
        return out

    @staticmethod
    def block(thoughts: List[dict]) -> str:
        if not thoughts:
            return ""
        return ("Your private side-thoughts (hints you noted earlier, NOT facts - check before relying on one; you may "
                "ignore them; never mention or read out this list):\n" + "\n".join(f"- ({t['kind']}) {t['text']}"
                                                                                 for t in thoughts))


def enabled_now() -> bool:
    """F4: under heavy load the optional thought rules are skipped."""
    try:
        from lucy import friction
        return friction.allows("thoughts")
    except Exception:                                          # noqa: BLE001 - no friction module = always on
        return True


_store: Optional[ThoughtStore] = None


def get() -> ThoughtStore:
    global _store
    if _store is None:
        from lucy import paths
        name = "the user"
        try:
            from lucy.proactive.runtime import get_engine
            eng = get_engine()
            name = (eng.cfg.get("user_name") if eng is not None else None) or name
        except Exception:                                      # noqa: BLE001
            pass
        _store = ThoughtStore(Path(paths.RUNTIME) / "data" / "thoughts.sqlite", user_name=name)
    return _store
