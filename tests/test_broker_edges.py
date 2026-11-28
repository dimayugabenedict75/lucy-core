"""Phase 5 review of the admin broker (runs ELEVATED): garbage, wrong shapes and oversized messages get an error or
a closed connection, never a crash, and the broker keeps serving. It reads JSON with recv_bytes (never pickle)."""
import json
import os
import threading
from multiprocessing.connection import Client

import pytest

from lucy.broker import server as S

SECRET = os.urandom(32)


@pytest.fixture
def broker(tmp_path):
    b = S.Broker(SECRET, root=str(tmp_path), log_path=str(tmp_path / "broker.log"), idle_s=60)
    t = threading.Thread(target=b.serve_forever, daemon=True)
    t.start()
    yield b
    b.stopping.set()
    try:
        Client(("127.0.0.1", b.port), authkey=SECRET).close()        # wake accept() so the loop sees "stopping"
    except Exception:                                                # noqa: BLE001
        pass
    t.join(5)


def _ask(b, raw: bytes):
    c = Client(("127.0.0.1", b.port), authkey=SECRET)
    try:
        c.send_bytes(raw)
        return json.loads(c.recv_bytes().decode("utf-8"))
    finally:
        c.close()


def test_garbage_and_wrong_shapes_get_errors(broker):
    assert _ask(broker, b"not json at all")["ok"] is False
    r = _ask(broker, json.dumps([1, 2, 3]).encode())                  # not an object: treated as an empty request
    assert r["ok"] is False and "not on the broker's menu" in r["error"]
    r = _ask(broker, json.dumps({"op": "fs.delete", "args": "C:/Windows"}).encode())    # args not a dict
    assert r["ok"] is True or "error" in r                             # handled, no crash
    assert _ask(broker, json.dumps({"op": "ping"}).encode())["ok"] is True


def test_oversized_message_closes_only_that_connection(broker):
    c = Client(("127.0.0.1", broker.port), authkey=SECRET)
    c.send_bytes(b"x" * ((1 << 20) + 10))
    with pytest.raises((EOFError, OSError)):
        c.recv_bytes()
    c.close()
    assert _ask(broker, json.dumps({"op": "ping"}).encode())["ok"] is True       # still serving


def test_never_unpickles():
    import inspect
    src = inspect.getsource(S)
    assert "recv_bytes(" in src and ".recv()" not in src and "pickle" not in src.replace("never pickle", "")
