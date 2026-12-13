"""Follow a log file as Server-Sent Events, without a worker thread (plan V7 G1).

The old `/api/logs?follow=true` stream was a plain generator with `time.sleep`: Starlette ran it in its thread pool,
and when the viewer closed the page while no new line arrived, the generator never noticed. Every log view that was
opened and closed kept one pool thread busy forever (the pool has about 40), and synchronous routes queued behind
them. This one is an async generator: it sleeps with `asyncio.sleep`, asks `is_disconnected()` on every tick, sends
a `: ping` comment every `ping_every` seconds (so proxies and phones keep the stream open, and so a closed socket is
noticed), and reopens the file when it was rotated or truncated (a new file id, or the file got shorter).
"""
from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path
from typing import AsyncIterator, Awaitable, Callable, Optional

POLL_S = 0.5
PING_S = 15.0
MAX_LINES_PER_TICK = 500          # a burst of log lines is sent in pieces, so the disconnect check still runs


def _file_id(st: os.stat_result) -> tuple:
    return (st.st_dev, st.st_ino)


async def follow_sse(path: Path, is_disconnected: Callable[[], Awaitable[bool]], *, poll: float = POLL_S,
                     ping_every: float = PING_S, clock: Callable[[], float] = time.monotonic,
                     sleep: Callable[[float], Awaitable] = asyncio.sleep) -> AsyncIterator[str]:
    """Yield `data: {"log": line}` events for lines appended to `path` after the call, until the client leaves."""
    path = Path(path)
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    f = open(path, "r", encoding="utf-8", errors="replace")
    try:
        f.seek(0, 2)
        ident: Optional[tuple] = _file_id(os.fstat(f.fileno()))
        partial = ""
        last_out = clock()
        yield "retry: 4000\n\n"
        while True:
            if await is_disconnected():
                return
            sent = 0
            while sent < MAX_LINES_PER_TICK:
                line = f.readline()
                if not line:
                    break
                if not line.endswith("\n"):              # a line still being written: wait for its end
                    partial += line
                    break
                text, partial = (partial + line).rstrip("\r\n"), ""
                yield f"data: {json.dumps({'log': text}, ensure_ascii=False)}\n\n"
                sent += 1
            if sent:
                last_out = clock()
                if sent >= MAX_LINES_PER_TICK:
                    continue                             # more is waiting: no sleep, but check the client first
            # rotated (a new file under the same name) or truncated (the file got shorter than where we are)?
            try:
                st = os.stat(path)
                rotated = _file_id(st) != ident or st.st_size < f.tell()
            except OSError:
                rotated = False                          # being replaced right now: look again next tick
            if rotated:
                f.close()
                f = open(path, "r", encoding="utf-8", errors="replace")
                ident, partial = _file_id(os.fstat(f.fileno())), ""
                continue                                 # read the new file from its start
            if clock() - last_out >= ping_every:
                last_out = clock()
                yield ": ping\n\n"
            await sleep(poll)
    finally:
        f.close()
