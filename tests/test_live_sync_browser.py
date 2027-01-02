"""V9 N in a real browser: the real app on a real server, a scripted reply, two pages (tests/js/live_sync.test.js).
Skips without node / Playwright / Chromium."""
import asyncio
import shutil
import subprocess
import threading
import time
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
uvicorn = pytest.importorskip("uvicorn")
from lucy.server import api  # noqa: E402

SCRIPT = Path(__file__).resolve().parent / "js" / "live_sync.test.js"


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_two_screens_see_the_same_reply_live(monkeypatch, tmp_path):
    async def awake():
        return True

    async def no_title(_sid):
        return None

    async def reply(messages, session_id=None, **_kw):
        name = next(str(m["content"]) for m in reversed(messages) if m["role"] == "user")
        task = next(t for t in ("task-one", "task-two", "task-three", "task-four") if t in name)
        yield f'data: {{"content": "alpha-{task} "}}\n\n'
        while not (tmp_path / task).exists():
            await asyncio.sleep(0.05)
        yield f'data: {{"content": "omega-{task}"}}\n\n'

    monkeypatch.setattr(api.llm, "wake", awake)
    monkeypatch.setattr(api, "_generate_session_title", no_title)
    monkeypatch.setattr(api, "_stream_response", reply)
    with api._db_lock:                                    # the page clicks the first chat in the list
        ids = [r[0] for r in api._conn.execute("SELECT session_id FROM sessions").fetchall()]
    for sid in ids:
        api._delete_session_db(sid)

    server = uvicorn.Server(uvicorn.Config(api.app, host="127.0.0.1", port=0, lifespan="off", log_level="error",
                                           timeout_graceful_shutdown=2))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        while not server.started:
            time.sleep(0.05)
        port = server.servers[0].sockets[0].getsockname()[1]
        try:
            done = subprocess.run(["node", str(SCRIPT), f"http://127.0.0.1:{port}", str(tmp_path)],
                                  capture_output=True, text=True, timeout=240)
        except subprocess.TimeoutExpired as e:
            pytest.fail(f"timed out after these steps:\n{(e.stdout or b'').decode(errors='replace')[-2000:]}")
    finally:
        server.should_exit = True
        thread.join(10)
    if done.returncode == 3:
        pytest.skip(done.stdout.strip())
    assert done.returncode == 0, done.stdout + done.stderr
