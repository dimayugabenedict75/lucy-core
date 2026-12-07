"""Starting / stopping the voice server (V5 B6: it had no tests). A fake process and a fake health check stand in
for lucy_audio_server.exe; the warm-up thread talks to a tiny fake speech server."""
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest


class FakeProc:
    def __init__(self, *a, **k):
        self.args, self.kwargs, self.returncode, self.terminated = a, k, None, False
        FakeProc.last = self

    def poll(self):
        return self.returncode

    def terminate(self):
        self.terminated, self.returncode = True, 0

    def kill(self):
        self.returncode = -9

    def wait(self, timeout=None):
        return self.returncode


@pytest.fixture
def vc(monkeypatch, tmp_path):
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from lucy.server import voice_control as V
    exe, cfg = tmp_path / "lucy_audio_server.exe", tmp_path / "server.json"
    exe.write_bytes(b"MZ")
    cfg.write_text("{}")
    monkeypatch.setattr(V, "LUCY_AUDIO_EXE", str(exe))
    monkeypatch.setattr(V, "LUCY_AUDIO_CONFIG", str(cfg))
    monkeypatch.setattr(V, "LUCY_AUDIO_DIR", tmp_path)
    monkeypatch.setattr(V.subprocess, "Popen", FakeProc)
    monkeypatch.setattr(V.subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)
    monkeypatch.setattr(V, "_process", None)
    warmed = []
    monkeypatch.setattr(V, "_start_warm_up", lambda: warmed.append(True))
    V._test_warmed = warmed
    return V


def test_start_status_stop(vc, monkeypatch):
    monkeypatch.setattr(vc, "_wait_healthy", lambda timeout_s=30.0: True)
    r = vc.start_voice()
    assert r == {"running": True, "warming": True} and vc._test_warmed == [True]
    p = FakeProc.last
    assert p.kwargs["cwd"] == str(vc.LUCY_AUDIO_DIR)
    assert p.kwargs["env"]["GGML_VK_QUEUE_PRIORITY"] == "high"             # V5 A3: voice ahead on the GPU
    assert vc.voice_status()["running"] is True
    assert vc.start_voice() == {"running": True, "already_running": True}  # no second process
    assert vc.stop_voice() == {"running": False} and p.terminated
    assert vc.voice_status()["running"] is False


def test_a_server_that_never_gets_healthy_is_stopped(vc, monkeypatch):
    monkeypatch.setattr(vc, "_wait_healthy", lambda timeout_s=30.0: False)
    r = vc.start_voice()
    assert r["running"] is False and "did not become healthy" in r["error"]
    assert FakeProc.last.terminated and not vc._test_warmed


def test_missing_exe_is_a_readable_error(vc, monkeypatch, tmp_path):
    monkeypatch.setattr(vc, "LUCY_AUDIO_EXE", str(tmp_path / "nope.exe"))
    r = vc.start_voice()
    assert r["running"] is False and "executable not found" in r["error"]


class _Speech(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'data: {"type":"speech.audio.done"}\n\ndata: [DONE]\n\n')


def test_warm_up_loads_the_model_with_one_short_word(monkeypatch):
    pytest.importorskip("httpx")
    pytest.importorskip("fastapi")
    from lucy.server import voice_control as V
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Speech)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        monkeypatch.setattr(V, "LUCY_AUDIO_PORT", srv.server_address[1])
        V._warm_up()
        assert V._warm["state"] == "ready" and V._warm["seconds"] is not None
        monkeypatch.setattr(V, "LUCY_AUDIO_PORT", 1)                       # nothing there: "failed", not a crash
        V._warm_up()
        assert V._warm["state"] == "failed"
    finally:
        srv.shutdown()


def test_warm_up_can_be_switched_off(monkeypatch):
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from lucy.server import voice_control as V
    started = []
    monkeypatch.setattr(V.threading, "Thread", lambda **k: started.append(k) or type("T", (), {"start": lambda s: None})())
    monkeypatch.setenv("LUCY_TTS_WARMUP", "0")
    V._start_warm_up()
    assert started == []
    monkeypatch.setenv("LUCY_TTS_WARMUP", "1")
    V._start_warm_up()
    assert started and started[0]["name"] == "lucy-tts-warmup"
