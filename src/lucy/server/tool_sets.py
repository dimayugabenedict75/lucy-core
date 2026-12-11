"""One stable tool list per chat (plan V6 phase B2).

Why: llama-server only re-reads a prompt from its first changed token, and the chat template puts the tool list at
the very top. Choosing tools anew for every message (the old "sticky for 3 turns" routing) changed that list on most
turns, so the model re-read the whole conversation each time: 7-14 s on the 4B, 25-48 s on the 12B (session 8,
`.\\lucy.ps1 speed`). Now a chat's list only GROWS and never reorders:

  - it starts as the model's core set (lucy.tools.routing.CORE_4B / CORE_12B) plus what the first message needs;
  - a later message that needs a family the list lacks (Office, GitHub, Drive...) appends those tools at the end
    (one re-read, once per family per chat), and tools the model pulls in with tool_search join the same way;
  - nothing is ever dropped while the chat lasts (switching the model starts a new list: it has its own cache).

Kept in memory (a restart starts fresh, and so does llama-server's cache).
"""
from __future__ import annotations

import threading
from collections import OrderedDict
from typing import Iterable, Optional

MAX_CHATS = 200


class ToolSets:
    def __init__(self, max_chats: int = MAX_CHATS):
        self._sets: "OrderedDict[tuple, list]" = OrderedDict()
        self._lock = threading.Lock()
        self._max = max_chats

    @staticmethod
    def _key(session_id: Optional[str], model_id: Optional[str]) -> tuple:
        return (str(session_id or "_"), str(model_id or "?"))

    def for_turn(self, session_id: Optional[str], model_id: Optional[str], core: Iterable[str],
                 wanted: Iterable[str], order: Iterable[str]) -> list:
        """The chat's tool names for this message, in a stable order. `core`: the model's core set; `wanted`: what
        this message needs (routing, skills); `order`: every known tool in its canonical order (TOOLS), used only
        when the list is first made. Returns the list (a copy)."""
        key = self._key(session_id, model_id)
        with self._lock:
            names = self._sets.get(key)
            if names is None:
                start = set(core) | set(wanted)
                names = [n for n in order if n in start]
                names += [n for n in list(core) + list(wanted) if n in start and n not in names]   # not in `order`
            else:
                for n in wanted:
                    if n not in names:
                        names.append(n)                            # new tools go at the END, nothing moves
            self._sets[key] = names
            self._sets.move_to_end(key)
            while len(self._sets) > self._max:
                self._sets.popitem(last=False)
            return list(names)

    def add(self, session_id: Optional[str], model_id: Optional[str], names: Iterable[str]) -> None:
        """Tools the model pulled in mid-turn (tool_search, a call by name): they stay for the rest of the chat."""
        key = self._key(session_id, model_id)
        with self._lock:
            cur = self._sets.setdefault(key, [])
            for n in names:
                if n not in cur:
                    cur.append(n)

    def current(self, session_id: Optional[str], model_id: Optional[str]) -> list:
        with self._lock:
            return list(self._sets.get(self._key(session_id, model_id), []))

    def forget(self, session_id: Optional[str]) -> None:
        with self._lock:
            for k in [k for k in self._sets if k[0] == str(session_id or "_")]:
                self._sets.pop(k, None)


SETS = ToolSets()
