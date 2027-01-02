"""V9 N: a turn lives on the server. Closing the window leaves it running, other screens watch it live, and Stop or
Approve work from any of them. Runs a real server so that a disconnect is a real disconnect."""
import asyncio
import json
import threading
import time

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("uvicorn")
import httpx  # noqa: E402
import uvicorn  # noqa: E402
from lucy.server import api, live_turns  # noqa: E402
from lucy import safety as safety_pkg  # noqa: E402
from _loop_helpers import ANS, CALL, Brain, start_server  # noqa: E402

KEY = {"X-API-Key": api.DEV_API_KEY}


@pytest.fixture(scope="module")
def base():
    server = uvicorn.Server(uvicorn.Config(api.app, host="127.0.0.1", port=0, lifespan="off", log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(200):
        if server.started:
            break
        time.sleep(0.05)
    port = server.servers[0].sockets[0].getsockname()[1]
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(10)


@pytest.fixture
def client(base, monkeypatch):
    async def awake():
        return True

    async def no_title(_sid):
        return None

    monkeypatch.setattr(api.llm, "wake", awake)
    monkeypatch.setattr(api, "_generate_session_title", no_title)
    with httpx.Client(base_url=base, headers=KEY, timeout=30) as c:
        yield c


class Slow:
    """A reply that says one thing, waits until the test lets go, then finishes."""

    def __init__(self, monkeypatch):
        self.go = threading.Event()
        monkeypatch.setattr(api, "_stream_response", self.stream)

    async def stream(self, messages, **_kw):
        yield 'data: {"content": "first "}\n\n'
        yield 'data: {"pcm": "AAAA"}\n\n'
        yield 'data: {"media": "C:/x/say.wav"}\n\n'
        while not self.go.is_set():
            await asyncio.sleep(0.02)
        yield 'data: {"content": "second"}\n\n'


def _events(lines):
    for line in lines:
        if line.startswith("data: "):
            try:
                yield json.loads(line[6:])
            except ValueError:
                continue


def _send(client, session):
    return client.stream("POST", "/api/chat", json={"message": "hi", "session_id": session, "stream": True})


def _until(lines, key):
    seen = []
    for ev in _events(lines):
        seen.append(ev)
        if key in ev:
            return ev
    raise AssertionError(f"the stream ended without {key!r}: {seen}")


def _reply(session):
    with api._db_lock:
        rows = api._conn.execute("SELECT content FROM messages WHERE session_id = ? AND role = 'assistant' ORDER BY rowid",
                                 (session,)).fetchall()
    return [r[0] for r in rows]


def _wait(condition, seconds=10):
    end = time.time() + seconds
    while time.time() < end:
        if condition():
            return
        time.sleep(0.05)
    raise AssertionError("timed out")


def test_closing_the_window_does_not_stop_the_reply(client, monkeypatch):
    slow = Slow(monkeypatch)
    with _send(client, "live-close") as r:
        _until(r.iter_lines(), "content")
    time.sleep(0.3)                                     # the server has seen the disconnect by now
    assert live_turns.get("live-close") is not None
    slow.go.set()
    _wait(lambda: _reply("live-close"))
    assert _reply("live-close") == ["first second"]
    _wait(lambda: live_turns.get("live-close") is None)
    assert client.get("/api/live/live-close").status_code == 204


def test_another_screen_gets_it_from_the_start_without_the_voice(client, monkeypatch):
    slow = Slow(monkeypatch)
    with _send(client, "live-two") as owner:
        lines = owner.iter_lines()
        _until(lines, "media")
        with client.stream("GET", "/api/live/live-two") as viewer:
            seen = _events(viewer.iter_lines())
            assert next(seen)["turn"]["user_id"]
            assert next(seen) == {"content": "first "}
            slow.go.set()
            rest = list(seen)
    assert {"content": "second"} in rest and any("turn_done" in e for e in rest)
    assert not any("pcm" in e or "media" in e for e in rest), "the voice plays only on the device that asked"


def test_a_second_message_is_refused_while_she_works(client, monkeypatch):
    slow = Slow(monkeypatch)
    monkeypatch.setattr(api, "_wait_for_previous_reply", lambda sid: asyncio.sleep(0))
    with _send(client, "live-busy") as r:
        _until(r.iter_lines(), "content")
        assert client.post("/api/chat", json={"message": "and", "session_id": "live-busy"}).status_code == 409
        slow.go.set()


def test_stop_from_any_screen_saves_what_she_had(client, monkeypatch):
    Slow(monkeypatch)
    with _send(client, "live-stop") as r:
        lines = r.iter_lines()
        _until(lines, "content")
        answer = client.post("/api/chat/stop", json={"session_id": "live-stop"}).json()
        list(lines)                                     # the sender's stream ends too
    assert answer["stopped"] is True and answer["last_id"]
    assert _reply("live-stop") == ["first\n\n[Response interrupted by the user.]"]
    assert client.post("/api/chat/stop", json={"session_id": "live-stop"}).json()["stopped"] is False


def test_stop_while_she_is_still_getting_ready(client, monkeypatch):
    slow = Slow(monkeypatch)
    build = api._build_messages
    building = threading.Event()

    def slow_build(*a, **k):
        building.set()
        time.sleep(0.5)
        return build(*a, **k)

    monkeypatch.setattr(api, "_build_messages", slow_build)
    got = []
    sender = threading.Thread(target=lambda: got.append(
        client.post("/api/chat", json={"message": "hi", "session_id": "live-early", "stream": True}).text))
    sender.start()
    assert building.wait(5)
    client.post("/api/chat/stop", json={"session_id": "live-early"})
    sender.join(10)
    slow.go.set()
    assert '"content"' not in got[0], "she never started"
    assert _reply("live-early") == ["[Response interrupted by the user.]"]


def test_deleting_a_chat_stops_its_reply_and_it_stays_deleted(client, monkeypatch):
    slow = Slow(monkeypatch)
    with _send(client, "live-del") as r:
        _until(r.iter_lines(), "content")
    assert client.delete("/api/sessions/live-del").status_code == 200
    slow.go.set()
    time.sleep(0.3)
    assert not api._session_exists("live-del")


def test_new_routes_need_the_key(base):
    with httpx.Client(base_url=base) as anonymous:
        assert anonymous.get("/api/live/x").status_code == 401
        assert anonymous.post("/api/chat/stop", json={"session_id": "x"}).status_code == 401


@pytest.fixture
def fake_model(monkeypatch):
    srv = start_server()
    monkeypatch.setattr(api, "_BRAIN", Brain(srv.server_address[1]))
    yield srv
    srv.shutdown()


@pytest.fixture
def asking(monkeypatch):
    """The real safety layer, set to ask before every tool."""
    safety = safety_pkg.get()
    safety._reload()
    monkeypatch.setattr(safety.cfg, "mode", "ask_every_time")
    monkeypatch.setattr(safety.policy, "mode", "ask_every_time", raising=False)
    monkeypatch.setattr(safety, "_reload", lambda: None)
    return safety


def test_a_card_waits_with_no_window_open_and_is_answered_from_another(client, fake_model, asking):
    target = api._paths.ROOT / "live-turn-proof.txt"
    fake_model.script = [CALL("run_shell_command", {"command": f'echo done > "{target}"'}), ANS("All done."),
                     ANS("spare"), ANS("spare")]
    with _send(client, "live-card") as r:
        card = _until(r.iter_lines(), "approval_request")["approval_request"]
    time.sleep(0.3)                                 # every window is closed now
    assert live_turns.get("live-card") is not None
    with client.stream("GET", "/api/live/live-card") as viewer:
        lines = viewer.iter_lines()
        assert _until(lines, "approval_request")["approval_request"]["id"] == card["id"]
        url = f"/api/safety/approvals/{card['id']}"
        body = {"decision": "approve", "session_id": "live-card"}
        assert client.post(url, json=body).status_code == 200
        assert client.post(url, json=body).status_code == 404, "a card is answered once"
        assert _until(lines, "approval_resolved")["approval_resolved"]["decision"] == "approve"
        list(lines)
    assert "All done." in _reply("live-card")[-1]


def test_stop_reaches_a_turn_that_is_waiting_on_a_card(client, fake_model, asking):
    safety = asking
    fake_model.script = [CALL("run_shell_command", {"command": "echo never"}), ANS("spare")]
    with _send(client, "live-card-stop") as r:
        _until(r.iter_lines(), "approval_request")
    assert client.post("/api/chat/stop", json={"session_id": "live-card-stop"}).json()["stopped"]
    assert live_turns.get("live-card-stop") is None and not safety.broker.pending("live-card-stop")
    assert "interrupted" in _reply("live-card-stop")[-1]
