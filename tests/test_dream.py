"""V9 K: suggestions wait for him; the routes, and the card in a real browser (skips without node / Chromium)."""
import shutil
import subprocess
import threading
import time
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
uvicorn = pytest.importorskip("uvicorn")
from fastapi.testclient import TestClient  # noqa: E402
from lucy.persona import reflect  # noqa: E402
from lucy.persona.self_store import SelfStore  # noqa: E402
from lucy.server import api  # noqa: E402

SCRIPT = Path(__file__).resolve().parent / "js" / "dream.test.js"
KEY = {"X-API-Key": api.DEV_API_KEY}


@pytest.fixture
def dreaming(monkeypatch, tmp_path):
    async def nothing(*_a, **_k):
        return False

    r = reflect.Reflector(store=SelfStore(tmp_path / "self.md"), memory=api._memory_manager,
                          fetch_messages=lambda after, limit: [], llm_complete=nothing, llm_ready=nothing,
                          state_path=tmp_path / "dream.json", notes_dir=tmp_path / "notes")
    r.propose({"memories": [{"text": "He likes green tea <b>"}, {"text": "He likes coffee too"}]})
    monkeypatch.setattr(api, "_reflector", r)
    yield r
    for d in list(api._memory_manager.list_all()):
        if d["text"].startswith("He likes"):
            api._memory_manager.forget(d["id"])


def test_routes_need_the_key_and_answer_once(dreaming):
    client = TestClient(api.app)
    assert client.get("/api/persona/dream").status_code == 401
    assert client.post("/api/persona/dream/1", json={"decision": "approve"}).status_code == 401
    assert client.get("/api/persona/dream", headers=KEY).json()["pending"] == 2
    assert client.post("/api/persona/dream/1", headers=KEY, json={"decision": "yes"}).status_code == 400
    assert client.post("/api/persona/dream/1", headers=KEY, json={"decision": "decline"}).status_code == 200
    assert client.post("/api/persona/dream/1", headers=KEY, json={"decision": "approve"}).status_code == 404


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_the_card_in_a_real_browser(dreaming):
    server = uvicorn.Server(uvicorn.Config(api.app, host="127.0.0.1", port=0, lifespan="off", log_level="error",
                                           timeout_graceful_shutdown=2))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        while not server.started:
            time.sleep(0.05)
        port = server.servers[0].sockets[0].getsockname()[1]
        done = subprocess.run(["node", str(SCRIPT), f"http://127.0.0.1:{port}"], capture_output=True, text=True,
                              timeout=200)
    finally:
        server.should_exit = True
        thread.join(10)
    if done.returncode == 3:
        pytest.skip(done.stdout.strip())
    assert done.returncode == 0, done.stdout + done.stderr
    assert dreaming.pending() == []
    assert [d["text"] for d in api._memory_manager.list_all() if d["text"].startswith("He likes")] == ["He likes green tea <b>"]


def test_the_model_stays_loaded_until_todays_look_and_no_longer(tmp_path):
    import asyncio

    from lucy.server.supervisor import Supervisor

    r = reflect.Reflector(store=SelfStore(tmp_path / "s.md"), memory=None, fetch_messages=lambda a, b: [],
                          llm_complete=None, llm_ready=None, state_path=tmp_path / "d.json", notes_dir=tmp_path / "n")
    s = reflect.ReflectionScheduler(r, paused=lambda: False, busy=lambda: False, idle_for=lambda: None)
    assert s.hold_minutes() == 30
    slept = []

    class Llm:
        state = {"idle_unload_min": 15}
        phase, sleeping, inflight, last_used = "idle", False, 0, 0.0
        active = {"id": "m", "label": "M"}
        _owned = {"m"}
        hold_minutes = staticmethod(s.hold_minutes)

        async def sleep_now(self, why):
            slept.append(why)
            return True

    class Embed:
        def idle_stop(self, limit, clock):
            return False

    def after(minutes):
        watcher = Supervisor.__new__(Supervisor)
        watcher.llm, watcher.embed, watcher.clock = Llm(), Embed(), lambda: minutes * 60.0
        asyncio.run(watcher._idle_check(False))
        return len(slept)

    assert after(16) == 0, "15 minutes passed, but she has not looked yet today"
    r._save_state(last_dream_day=s._today())
    assert after(16) == 1
