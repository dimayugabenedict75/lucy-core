"""G1 (plan V7): the live log stream (/api/logs?follow=true) ends when the viewer leaves and uses no worker thread.

The old stream was a sync generator with time.sleep: Starlette ran it in its thread pool and a closed page kept that
thread polling forever (one leaked thread per opened log view)."""
import ast
import asyncio
import json
import os
import pathlib
import sys
import threading

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from lucy.server.log_follow import follow_sse  # noqa: E402


class FakeClient:
    """is_disconnected() turns True after `after` checks (a viewer that closes the page)."""
    def __init__(self, after):
        self.after, self.checks = after, 0

    async def __call__(self):
        self.checks += 1
        return self.checks > self.after


def _collect(path, client, *, write=None, max_items=200, **kw):
    async def go():
        out = []
        ticks = {"n": 0}

        async def sleep(_s):
            ticks["n"] += 1
            if ticks["n"] > 300:
                raise RuntimeError("the stream never ended (the viewer left long ago)")
            if write:
                write(ticks["n"])
            await asyncio.sleep(0)

        async for item in follow_sse(path, client, poll=0.01, sleep=sleep, **kw):
            out.append(item)
            if len(out) >= max_items:
                break
        return out
    return asyncio.run(go())


def _logs(items):
    return [json.loads(i[6:])["log"] for i in items if i.startswith("data: ")]


def test_log_stream_ends_when_the_viewer_leaves(tmp_path):
    log = tmp_path / "lucy_core.log"
    log.write_text("old line\n", encoding="utf-8")
    out = _collect(log, FakeClient(after=5))              # nothing new is written: the old stream never ended here
    assert out[0].startswith("retry:") and _logs(out) == []


def test_log_stream_sends_only_new_complete_lines(tmp_path):
    log = tmp_path / "lucy_core.log"
    log.write_text("before start\n", encoding="utf-8")

    def write(tick):
        with open(log, "a", encoding="utf-8") as f:
            if tick == 1:
                f.write("first\nsecond half")             # an unfinished line is held back ...
            elif tick == 2:
                f.write("-done\n")                         # ... and sent whole once it ends
    out = _collect(log, FakeClient(after=6), write=write)
    assert _logs(out) == ["first", "second half-done"]


def test_log_stream_follows_a_rotated_or_truncated_file(tmp_path):
    log = tmp_path / "lucy_core.log"
    log.write_text("x" * 500 + "\n", encoding="utf-8")

    def write(tick):
        if tick == 1:
            log.write_text("after rotation\n", encoding="utf-8")       # shorter than where the reader is
    out = _collect(log, FakeClient(after=6), write=write)
    assert _logs(out) == ["after rotation"]


def test_log_stream_pings_while_quiet(tmp_path):
    log = tmp_path / "lucy_core.log"
    t = {"now": 0.0}

    def clock():
        t["now"] += 10.0                                   # every look at the clock: 10 s later
        return t["now"]
    out = _collect(log, FakeClient(after=4), clock=clock, ping_every=15.0)
    assert ": ping\n\n" in out                            # a dead socket is noticed on the next write


def test_log_stream_leaks_no_threads_over_50_viewers(tmp_path):
    log = tmp_path / "lucy_core.log"
    log.write_text("", encoding="utf-8")
    before = threading.active_count()
    for _ in range(50):
        _collect(log, FakeClient(after=2))
    assert threading.active_count() <= before


def test_log_route_uses_the_async_stream_not_a_sleeping_generator():
    """The route must hand an ASYNC generator to StreamingResponse; a sync one runs in the thread pool (G1)."""
    src = (ROOT / "src/lucy/server/routes_admin.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    fn = next(n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef) and n.name == "get_logs")
    body = ast.unparse(fn)
    assert "follow_sse(" in body and "request.is_disconnected" in body
    assert "time.sleep" not in src
    assert not any(isinstance(n, ast.FunctionDef) for n in ast.walk(fn)), "no sync generator inside get_logs"
