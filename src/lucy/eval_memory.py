"""Eval chats get a throwaway memory (V5 B10).

`.\\lucy.ps1 evals` runs each case in a chat whose id starts with "eval-". Before this, a case like "remember that my
favourite tea is jasmine" was saved into Lucy's REAL long-term memory (the chat was deleted, the memory stayed). Now
`remember` in an eval chat lands here, in a small in-process store that is never written to disk; `recall_memory`
there sees these notes plus the real memories (read-only); `forget` there can only forget these notes.
"""
from __future__ import annotations

import re
import threading
from collections import OrderedDict

EVAL_PREFIX = "eval-"
MAX_SESSIONS = 50                     # old eval chats fall out (each run uses new chat ids)

_lock = threading.Lock()
_notes: "OrderedDict[str, list]" = OrderedDict()
_next_id = [0]


def is_eval_session(session_id) -> bool:
    return str(session_id or "").startswith(EVAL_PREFIX)


def remember(session_id: str, content: str, category: str = "fact") -> dict:
    with _lock:
        _next_id[0] += 1
        doc = {"id": -_next_id[0], "text": " ".join(str(content).split()), "category": category or "fact",
               "importance": 3}
        _notes.setdefault(session_id, []).append(doc)
        _notes.move_to_end(session_id)
        while len(_notes) > MAX_SESSIONS:
            _notes.popitem(last=False)
    return {"status": "saved", "id": doc["id"], "text": doc["text"], "scope": "eval chat (not kept)"}


def _words(text: str) -> set:
    return {w for w in re.findall(r"[a-z0-9]+", (text or "").lower()) if len(w) > 2}


def recall(session_id: str, query: str, limit: int = 8) -> list:
    with _lock:
        docs = list(_notes.get(session_id, []))
    if not query:
        return docs[-limit:]
    q = _words(query)
    scored = [(len(q & _words(d["text"])), d) for d in docs]
    return [d for s, d in sorted(scored, key=lambda x: -x[0]) if s > 0][:limit]


def forget(session_id: str, memory_id) -> bool:
    try:
        mid = int(memory_id)
    except (TypeError, ValueError):
        return False
    with _lock:
        docs = _notes.get(session_id, [])
        for d in docs:
            if d["id"] == mid:
                docs.remove(d)
                return True
    return False


def clear(session_id: str) -> None:
    with _lock:
        _notes.pop(session_id, None)
