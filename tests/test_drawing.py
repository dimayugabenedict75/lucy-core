"""V9 I: live drawing. The instructions (added only when wanted) and, in a real browser, the canvas itself
(tests/js/drawing.test.js; skips without node / Playwright / Chromium)."""
import asyncio
import json
import shutil
import subprocess
import threading
import time
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
uvicorn = pytest.importorskip("uvicorn")
from lucy.server import api, drawing  # noqa: E402

SCRIPT = Path(__file__).resolve().parent / "js" / "drawing.test.js"

FIRST = ('Here.\n```canvas\n<svg viewBox="0 0 400 300" onload="alert(1)">\n'
         '<defs><linearGradient id="sky"><stop offset="0" stop-color="#013"/></linearGradient></defs>\n'
         '<rect width="400" height="300" fill="url(#sky)"/>\n<circle cx="5" ')
REST = ('cy="5" r="4" fill="url(https://evil.example/x)" style="fill:red" onclick="alert(1)"/>\n'
        '<script>alert(1)</script>\n<foreignObject><img src=x onerror="alert(1)"></foreignObject>\n'
        '<image href="https://evil.example/a.png"/>\n<a href="javascript:alert(1)"><circle r="9"/></a>\n'
        '<text x="10" y="20">Tom &amp; &lt;sea&gt;</text>\n</svg>\n```\nA small sea.')


def test_the_instructions_come_only_when_a_drawing_is_wanted():
    assert drawing.hint("Draw me a lighthouse") and drawing.hint("a quick sketch please")
    assert drawing.hint("make the sea darker", "Here\n```canvas\n<svg></svg>\n```")
    for other in ("what is the weather", "open the drawer", "withdraw 20", ""):
        assert not drawing.hint(other)
    session = "drawing-hint"
    assert "[LIVE DRAWING]" in str(api._build_messages(session, "draw a boat"))
    assert "[LIVE DRAWING]" not in str(api._build_messages(session, "what time is it"))


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_the_canvas_in_a_real_browser(monkeypatch, tmp_path):
    async def awake():
        return True

    async def no_title(_sid):
        return None

    async def reply(messages, **_kw):
        yield f"data: {json.dumps({'content': FIRST})}\n\n"
        while not (tmp_path / "go").exists():
            await asyncio.sleep(0.05)
        yield f"data: {json.dumps({'content': REST})}\n\n"

    monkeypatch.setattr(api.llm, "wake", awake)
    monkeypatch.setattr(api, "_generate_session_title", no_title)
    monkeypatch.setattr(api, "_stream_response", reply)
    with api._db_lock:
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
        done = subprocess.run(["node", str(SCRIPT), f"http://127.0.0.1:{port}", str(tmp_path)],
                              capture_output=True, text=True, timeout=200)
    finally:
        server.should_exit = True
        thread.join(10)
    if done.returncode == 3:
        pytest.skip(done.stdout.strip())
    assert done.returncode == 0, done.stdout + done.stderr
