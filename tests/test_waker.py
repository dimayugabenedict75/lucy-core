"""V8 P1: the phone's "turn on Lucy" helper. Only the app's own page may ask, and it starts her once."""
import importlib.util
import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("waker", Path(__file__).resolve().parent.parent / "tools" / "waker.py")
W = importlib.util.module_from_spec(spec)
spec.loader.exec_module(W)


@pytest.fixture()
def server(monkeypatch):
    started = []
    monkeypatch.setattr(W, "lucy_up", lambda: False)
    monkeypatch.setattr(W, "_run_lucy", lambda: started.append(1))
    monkeypatch.setattr(W, "_starting", False)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), W.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}/", started
    srv.shutdown()


def call(url, method, headers):
    with urllib.request.urlopen(urllib.request.Request(url, method=method, headers=headers), timeout=5) as r:
        return json.loads(r.read()), r.headers


def test_the_app_can_ask_and_start_once(server):
    url, started = server
    app = {"Origin": "http://tauri.localhost", "X-Lucy-Wake": "1"}
    body, headers = call(url, "GET", app)
    assert body["lucy"] is False and headers["Access-Control-Allow-Origin"] == "http://tauri.localhost"
    assert call(url, "POST", app)[0] == {"started": True}
    assert call(url, "POST", app)[0] == {"started": False}
    assert started == [1]


@pytest.mark.parametrize("headers", [{}, {"Origin": "https://evil.example", "X-Lucy-Wake": "1"}])
def test_other_callers_are_refused(server, headers):
    url, started = server
    with pytest.raises(urllib.error.HTTPError) as e:
        call(url, "POST", headers)
    assert e.value.code == 403 and started == []
