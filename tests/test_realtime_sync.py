"""V7 C3: realtime sync between screens. Events are small, ordered and numbered; a page that reconnects gets what it
missed from the ring buffer, or "resync" when it is too far behind or Lucy restarted; the stream ends when the page
leaves. Every route that changes a chat publishes its event."""
import asyncio
import pathlib

from lucy.server.events import EventBus, parse_last, stream

ROOT = pathlib.Path(__file__).resolve().parents[1]


def _collect(bus, last=None, after_start=None, leave_after=3):
    async def go():
        out, checks = [], {"n": 0}

        async def gone():
            checks["n"] += 1
            return checks["n"] > leave_after

        gen = stream(gone, last, b=bus, ping_every=0.05)
        async for item in gen:
            out.append(item)
            if after_start and len(out) == 2:
                after_start()
        return out
    return asyncio.run(go())


def test_events_are_numbered_in_order_and_replayed_after_a_reconnect():
    b = EventBus(ring=10)
    for i in range(3):
        b.publish("message_added", session="s1", message=i + 1, role="user")
    assert [e["id"] for e in b.since(1)] == [2, 3]
    out = _collect(b, last=f"{b.boot}-1")
    data = [x for x in out if x.startswith("id:")]
    assert [d.split("\n")[0] for d in data] == [f"id: {b.boot}-2", f"id: {b.boot}-3"]
    assert '"type": "message_added"' in data[0]


def test_too_far_behind_or_after_a_restart_the_page_resyncs():
    b = EventBus(ring=3)
    for i in range(6):
        b.publish("session_changed", session=f"s{i}")
    assert b.since(1) is None
    assert any('"type": "resync"' in x for x in _collect(b, last=f"{b.boot}-1"))
    assert any('"type": "resync"' in x for x in _collect(b, last="oldboot-4"))       # Lucy restarted
    assert parse_last("", b.boot) == (0, True) and parse_last("7", b.boot) == (7, True)


def test_live_events_reach_an_open_stream_and_the_stream_ends_when_the_page_leaves():
    b = EventBus()
    out = _collect(b, after_start=lambda: b.publish("session_deleted", session="s9"), leave_after=6)
    assert any('"session_deleted"' in x and '"s9"' in x for x in out)
    assert b.count() == 0                                                     # unsubscribed when it ended
    assert ": ping\n\n" in out


def test_publishing_from_another_thread_is_safe():
    import threading
    b = EventBus()

    def later():
        threading.Thread(target=lambda: b.publish("turn_finished", session="s1")).start()
    out = _collect(b, after_start=later, leave_after=8)
    assert any('"turn_finished"' in x for x in out)


def test_every_route_that_changes_a_chat_publishes():
    sessions = (ROOT / "src/lucy/server/routes_sessions.py").read_text(encoding="utf-8")
    for t in ("session_created", "session_changed", "session_deleted"):
        assert f'bus.publish("{t}"' in sessions, t
    chat = (ROOT / "src/lucy/server/routes_chat.py").read_text(encoding="utf-8")
    for t in ("message_added", "turn_started", "turn_finished", "session_changed"):
        assert f'bus.publish("{t}"' in chat, t
    route = (ROOT / "src/lucy/server/routes_events.py").read_text(encoding="utf-8")
    assert "Depends(_api.verify_api_key)" in route and "request.is_disconnected" in route
