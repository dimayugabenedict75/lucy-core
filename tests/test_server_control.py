"""R1 (start without the tiktoken vocab) and R2 (one restart mechanism)."""
import pytest

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402
from lucy.server import api  # noqa: E402

KEY = {"X-API-Key": api.DEV_API_KEY}


def test_token_encoder_failure_does_not_stop_the_server(monkeypatch):
    import tiktoken

    def boom(*a, **k):
        raise OSError("no network and no cached vocab")
    monkeypatch.setattr(tiktoken, "get_encoding", boom)
    assert api._load_token_encoder() is None
    monkeypatch.setattr(api, "_TOKEN_ENCODER", None)
    assert api._count_tokens("x" * 400) == 100


def test_restart_without_a_supervisor_says_so(monkeypatch):
    monkeypatch.setattr(api, "SUPERVISED", False)
    r = TestClient(api.app).post("/api/server/restart", headers=KEY)
    assert r.status_code == 409 and "start_lucy.ps1" in r.json()["detail"]


def test_restart_with_a_supervisor_exits_with_75(monkeypatch):
    seen = []
    monkeypatch.setattr(api, "SUPERVISED", True)
    monkeypatch.setattr(api, "_shutdown_lucy_core_sequence", lambda code: seen.append(code))
    r = TestClient(api.app).post("/api/server/restart", headers=KEY)
    assert r.status_code == 200
    for _ in range(50):
        if seen:
            break
        import time
        time.sleep(0.05)
    assert seen == [api.RESTART_EXIT_CODE] == [75]


def test_old_restart_and_shutdown_routes_are_gone():
    c = TestClient(api.app)
    for path in ("/api/restart", "/api/shutdown"):
        assert c.post(path, headers=KEY).status_code in (404, 405), path


def test_stop_and_restart_helper_exists_and_stop_uses_exit_code_0(monkeypatch):
    assert callable(api._shutdown_lucy_core_sequence)
    seen = []
    monkeypatch.setattr(api, "_shutdown_lucy_core_sequence", lambda code=0: seen.append(code))
    r = TestClient(api.app).post("/api/server/stop", headers=KEY)
    assert r.status_code == 200
    import time
    for _ in range(50):
        if seen:
            break
        time.sleep(0.05)
    assert seen == [0]


def test_lifespan_runs_hooks_in_order_and_survives_a_failing_shutdown_hook(monkeypatch):
    import asyncio
    seen = []

    async def a_start():
        seen.append("async start")

    def bad_stop():
        raise RuntimeError("boom")
    monkeypatch.setattr(api, "_startup_hooks", [lambda: seen.append("sync start"), a_start])
    monkeypatch.setattr(api, "_shutdown_hooks", [bad_stop, lambda: seen.append("still stopped")])

    async def go():
        async with api._lifespan(None):
            seen.append("running")
    asyncio.run(go())
    assert seen == ["sync start", "async start", "running", "still stopped"]


def test_all_hooks_use_the_lifespan_not_on_event():
    import re
    from _source import server_source
    src = server_source()                                  # api.py + routes_*.py (C1 split)
    assert not re.search(r"@app\.on_event\(", src)
    assert len(api._startup_hooks) >= 7 and len(api._shutdown_hooks) >= 5
