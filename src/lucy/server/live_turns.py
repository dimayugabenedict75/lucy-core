"""A chat turn lives on the server, not in the window that started it (plan V9 N).

  turn = start(session_id, event_stream)   run the reply as its own task and keep every event it sends
  turn.follow(owner=True)                  the device that asked: all events, voice included
  get(session_id).follow()                 any other device: replay from the start, then live, without the voice
  await stop(session_id)                   the Stop button, from any device

Closing a window only ends that window's follow(); the task carries on. Nothing here is saved to disk: when the turn
ends, the stored messages are the record.
"""
from __future__ import annotations

import asyncio
import json
import time
from typing import AsyncIterator, Dict, List, Optional

PING_S = 20.0            # a waiting approval card sends nothing for minutes: keep phone connections open
STOP_WAIT_S = 10.0
# Only the device that asked hears her and moves the avatar's mouth.
_OWNER_ONLY = ('data: {"pcm"', 'data: {"avatar_act"')


class LiveTurn:
    def __init__(self, session_id: str):
        self.session_id = session_id
        self.events: List[str] = []
        self.done = False
        self.task: Optional[asyncio.Task] = None
        self.loop = asyncio.get_running_loop()
        self._changed = asyncio.Event()

    def add(self, line: str) -> None:
        self.events.append(line)
        self._wake()

    def finish(self) -> None:
        self.done = True
        self._wake()

    def _wake(self) -> None:
        changed, self._changed = self._changed, asyncio.Event()
        changed.set()

    async def follow(self, owner: bool = False) -> AsyncIterator[str]:
        i = 0
        while True:
            while i < len(self.events):
                line = self.events[i]
                i += 1
                if owner or not _is_owner_only(line):
                    yield line
            if self.done:
                return
            changed = self._changed                     # taken with no await since the checks above
            try:
                await asyncio.wait_for(changed.wait(), PING_S)
            except asyncio.TimeoutError:
                yield ": ping\n\n"


def _is_owner_only(line: str) -> bool:
    if line.startswith(_OWNER_ONLY):
        return True
    if not line.startswith('data: {"media"'):
        return False
    try:
        path = str(json.loads(line[6:]).get("media") or "")
    except ValueError:
        return False
    return path.lower().endswith((".pcm", ".wav"))      # spoken audio, not a delivered picture or file


_turns: Dict[str, List[LiveTurn]] = {}
_stop_asked: Dict[str, float] = {}


def stop_asked_since(session_id: str, t: float) -> bool:
    """Stop pressed while a turn was still being prepared (model loading): the turn checks this as it begins."""
    return _stop_asked.get(session_id, 0.0) > t


def start(session_id: str, source: AsyncIterator[str], on_end=None) -> LiveTurn:
    turn = LiveTurn(session_id)
    _turns.setdefault(session_id, []).append(turn)

    async def run():
        async for line in source:
            turn.add(line)

    def ended(task: asyncio.Task) -> None:
        # A done callback runs even when the task was stopped before its first step.
        turn.finish()
        left = [t for t in _turns.get(session_id, []) if t is not turn]
        if left:
            _turns[session_id] = left
        else:
            _turns.pop(session_id, None)
        if on_end:
            on_end()
        if not task.cancelled():
            task.exception()                            # read it, so asyncio does not warn; event_stream logs errors

    turn.task = turn.loop.create_task(run())
    turn.task.add_done_callback(ended)
    return turn


def get(session_id: str) -> Optional[LiveTurn]:
    running = [t for t in _turns.get(session_id, []) if not t.done and not t.loop.is_closed()]
    return running[-1] if running else None


async def stop(session_id: str) -> bool:
    """Stop the running reply and wait until its partial text is saved."""
    _stop_asked[session_id] = time.monotonic()
    tasks = [t.task for t in _turns.get(session_id, []) if t.task and not t.task.done()]
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.wait(tasks, timeout=STOP_WAIT_S)
    return bool(tasks)


def stop_all() -> int:
    """For shutdown; safe to call from any thread."""
    n = 0
    for turns in list(_turns.values()):
        for t in list(turns):
            if t.task and not t.task.done() and not t.loop.is_closed():
                t.loop.call_soon_threadsafe(t.task.cancel)
                n += 1
    return n
