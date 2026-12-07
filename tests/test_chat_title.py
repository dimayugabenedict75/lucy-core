"""V5 B8: the chat title is asked for AFTER the first reply (it shares the model's single slot; asking first delayed
the reply and could push her cached prompt out)."""
import asyncio
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_title_waits_for_the_reply():
    pytest.importorskip("fastapi")
    from lucy.server import routes_chat as R
    order = []

    async def fake_title(sid):
        order.append(("title", sid))

    async def go():
        done = asyncio.Event()
        task = asyncio.create_task(R._title_after_reply("s1", done))
        await asyncio.sleep(0.05)
        order.append(("reply finished",))
        done.set()
        await task

    from lucy.server import api
    old = api._generate_session_title
    api._generate_session_title = fake_title
    try:
        asyncio.run(go())
    finally:
        api._generate_session_title = old
    assert order == [("reply finished",), ("title", "s1")]


def test_title_task_is_created_after_reply_done_and_not_before():
    src = (ROOT / "src/lucy/server/routes_chat.py").read_text(encoding="utf-8")
    i_done = src.index("    reply_done = asyncio.Event()\n    _api._session_inflight[session_id] = reply_done")
    i_title = src.index("asyncio.create_task(_title_after_reply(session_id, reply_done))")
    assert i_title > i_done
    assert "asyncio.create_task(_api._generate_session_title(session_id))\n    reply_done" not in src
