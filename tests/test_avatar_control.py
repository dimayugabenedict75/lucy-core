"""Lucy Avatar (plan V4 phase 1): server/avatar_control.py (what is missing, bridge.toml, start/stop), the /avatar
proxy rules, and the /avatar proxy + control routes against a fake lucy_avatar (needs FastAPI + websockets)."""
import json
import socket
import subprocess
import threading
import time
from pathlib import Path

import pytest

from lucy import ports
from lucy.server import avatar_control as A

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def tree(tmp_path, monkeypatch):
    if not (ROOT / "lucy_avatar" / "bridge.example.toml").is_file():
        pytest.skip("lucy_avatar/ is not part of this copy")
    d = tmp_path / "lucy_avatar"
    (d / "web" / "vendor").mkdir(parents=True)
    (d / "bridge.example.toml").write_text((ROOT / "lucy_avatar" / "bridge.example.toml").read_text(encoding="utf-8"),
                                           encoding="utf-8")
    monkeypatch.setattr(A, "AVATAR_DIR", d)
    monkeypatch.setattr(A, "DATA_DIR", tmp_path / "runtime" / "avatar")
    monkeypatch.setattr(A, "CONFIG_PATH", tmp_path / "runtime" / "avatar" / "bridge.toml")
    monkeypatch.delenv("LUCY_AVATAR_EXE", raising=False)
    monkeypatch.delenv("LUCY_AVATAR_MODEL", raising=False)
    return d


def _complete(d):
    exe = d / "target" / "release" / A.EXE_NAME
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"")
    for f in ("live2dcubismcore.min.js", "live2d-engine.js"):
        (d / "web" / "vendor" / f).write_text("//")
    m = d / "models" / "2wintails_Customisable_ver_1.3"
    m.mkdir(parents=True)
    (m / "2wintails_Customisable_ver_1.3.model3.json").write_text("{}")
    return m


def test_problems_name_each_missing_piece_with_the_fix(tree):
    probs = A.problems()
    assert len(probs) == 3 and all("lucy.ps1 avatar build" in p or "models" in p for p in probs)
    m = _complete(tree)
    assert A.problems() == [] and A.find_model() == m


def test_bridge_toml_forces_what_lucy_needs_and_keeps_the_rest(tree):
    m = _complete(tree)
    p = A.write_config(m)
    text = p.read_text(encoding="utf-8")
    for line in (f"port = {ports.AVATAR}", "vts_port = 0", 'bind = "127.0.0.1"', "embedded = true",
                 f"model_path = '{m}'"):
        assert line in text, line
    assert "[lipsync]" in text and "[idle]" in text                    # the example's other settings are there
    edited = text.replace("gain = 7.0", "gain = 9.5").replace(f"port = {ports.AVATAR}", "port = 8092")
    p.write_text(edited, encoding="utf-8")
    again = A.write_config(m).read_text(encoding="utf-8")
    assert "gain = 9.5" in again and f"port = {ports.AVATAR}" in again and "port = 8092" not in again
    import tomllib
    cfg = tomllib.loads(again)
    assert cfg["port"] == ports.AVATAR and cfg["embedded"] is True and cfg["vts_port"] == 0


def test_proxy_rules():
    for ok in ("", "renderer.js", "boot.js", "vendor/live2d-engine.js", "model/3/2wintails/texture_00.png", "audio/ab12"):
        assert A.path_allowed(ok), ok
    for bad in ("api/status", "api/quit", "ws/events", "model/3/../../x", "vendor/../api", "model/x/y", "../etc"):
        assert not A.path_allowed(bad), bad
    page = ("<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'self'; connect-src 'self' "
            "ws://127.0.0.1:*\"><script src=\"/boot.js\"></script><script src=\"/vendor/x.js\"></script>")
    out = A.rewrite_index(page, "lucy-pc:47820")
    assert 'src="/avatar/boot.js"' in out and 'src="/avatar/vendor/x.js"' in out
    assert "ws://lucy-pc:47820 wss://lucy-pc:47820" in out
    hostile = A.rewrite_index(page, 'lucy-pc:47820"; script-src *')    # a forged Host header cannot add policy
    assert "script-src *" not in hostile and 'ws://lucy-pc:47820script-src' in hostile


def test_start_passes_secrets_in_the_environment_only(tree, monkeypatch):
    _complete(tree)
    seen = {}

    class P:
        pid = 4242

        def poll(self):
            return None

        def wait(self, timeout=None):
            return 0

    def fake_popen(argv, **kw):
        seen.update(argv=argv, env=kw["env"], cwd=kw["cwd"])
        return P()
    monkeypatch.setattr(A.subprocess, "Popen", fake_popen)
    a = A.Avatar()
    monkeypatch.setattr(a, "_wait_healthy", lambda timeout=0: True)
    assert a.start() == {"running": True}
    assert "--embedded" in seen["argv"] and "--config" in seen["argv"]
    assert seen["env"]["LIVE2D_BRIDGE_TOKEN"] == a.token and seen["env"]["LIVE2D_BRIDGE_SECRET"] == a.secret
    assert len(a.token) >= 32 and a.token != a.secret
    cfg_text = Path(seen["argv"][seen["argv"].index("--config") + 1]).read_text(encoding="utf-8")
    assert a.token not in cfg_text and a.secret not in cfg_text          # never written to a file
    assert a.headers() == {"X-API-Key": a.token, "Cookie": f"lb_r={a.secret}"}
    assert a.start()["already_running"] is True


def test_start_refuses_with_the_fix_when_something_is_missing(tree):
    r = A.Avatar().start()
    assert r["running"] is False and "avatar build" in r["error"] and r["problems"]


def test_doctor_voice_speed(tmp_path):
    from lucy import doctor
    log = tmp_path / "deltastream_chunks.log"
    rows = []
    for i, rtf in enumerate((0.5, 0.7, 0.75, 2.1, 0.72)):
        rows.append({"event": "start", "stream": str(i), "playback": "browser"})
        rows.append({"event": "done", "stream": str(i), "audio_ms": 4000, "rtf": rtf})
    rows.append({"event": "done", "stream": "short", "audio_ms": 400, "rtf": 9.0})   # too short to count
    log.write_text("\n".join(json.dumps(r) for r in rows) + "\nnot json\n")
    v = doctor.voice_speed(log)
    assert v == {"n": 5, "median": 0.72, "browser": 5, "directsound": 0}
    assert doctor.voice_speed(tmp_path / "missing.log") == {"n": 0}


# ---------------------------------------------------------------------------------------------- through Lucy
def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


@pytest.fixture
def fake_bridge(monkeypatch):
    """A tiny stand-in for lucy_avatar: checks the cookie / token / Origin exactly like the real guard."""
    pytest.importorskip("fastapi")
    websockets = pytest.importorskip("websockets")
    import uvicorn
    from starlette.applications import Starlette
    from starlette.responses import JSONResponse, PlainTextResponse
    from starlette.routing import Route, WebSocketRoute

    secret, token = "s" * 32, "t" * 32
    seen = {}

    def gate(req):
        seen.setdefault("origins", []).append(req.headers.get("origin"))
        return f"lb_r={secret}" in req.headers.get("cookie", "")

    async def index(req):
        if not gate(req):
            return PlainTextResponse("no", 403)
        return PlainTextResponse("<script src=\"/renderer.js\"></script> connect-src 'self' ws://127.0.0.1:*",
                                 media_type="text/html")

    async def model(req):
        return PlainTextResponse("TEXTURE" * 1000) if gate(req) else PlainTextResponse("no", 403)

    async def status(req):
        return JSONResponse({"ok": req.headers.get("x-api-key") == token})

    async def ws(sock):
        if f"lb_r={secret}" not in sock.headers.get("cookie", "") or sock.headers.get("origin"):
            await sock.close(code=4403)
            return
        await sock.accept()
        await sock.send_text(json.dumps({"t": "load"}))
        while True:
            m = await sock.receive_text()
            await sock.send_text("echo:" + m)

    app = Starlette(routes=[Route("/", index), Route("/model/{gen}/{path:path}", model), Route("/api/status", status),
                            WebSocketRoute("/ws/renderer", ws)])
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error", ws="auto"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    monkeypatch.setattr(A.avatar, "token", token)
    monkeypatch.setattr(A.avatar, "secret", secret)
    monkeypatch.setattr(type(A.avatar), "base", property(lambda self: f"http://127.0.0.1:{port}"))
    monkeypatch.setattr(A.avatar, "running", lambda: True)
    yield seen
    server.should_exit = True
    t.join(5)


def test_proxy_serves_the_renderer_and_never_the_bridge_api(fake_bridge):
    from lucy.server import api
    from _net_helpers import local_client, remote_client
    c = local_client(api.app)
    c.get("/")                                                           # local auto sign-in sets lucy_session
    page = c.get("/avatar/")
    assert page.status_code == 200 and 'src="/avatar/renderer.js"' in page.text
    assert "ws://127.0.0.1:47820" in page.text or "ws://127.0.0.1:" in page.text
    tex = c.get("/avatar/model/1/2wintails/texture_00.png")
    assert tex.status_code == 200 and tex.text.startswith("TEXTURE")
    assert c.get("/avatar/api/status").status_code == 404                # the bridge API is not reachable here
    assert remote_client(api.app).get("/avatar/").status_code in (303, 401)   # not signed in
    assert all(o is None for o in fake_bridge["origins"])               # the browser's Origin never goes through


def test_websocket_goes_both_ways(fake_bridge):
    from lucy.server import api
    from _net_helpers import local_client
    c = local_client(api.app)
    c.get("/")                                                           # local auto sign-in sets lucy_session
    cookie = c.cookies.get("lucy_session")
    assert cookie
    # a browser sends its session cookie with the socket (the test client does not, so it is passed by hand)
    with c.websocket_connect("/avatar/ws/renderer", headers={"cookie": f"lucy_session={cookie}"}) as ws:
        assert json.loads(ws.receive_text()) == {"t": "load"}
        ws.send_text(json.dumps({"t": "hello"}))
        assert ws.receive_text() == 'echo:{"t": "hello"}'
    with c.websocket_connect("/avatar/ws/renderer", headers={"x-api-key": api.DEV_API_KEY}) as ws:
        assert json.loads(ws.receive_text()) == {"t": "load"}                # scripts: the API key


def test_control_routes_need_sign_in():
    pytest.importorskip("fastapi")
    from lucy.server import api
    from _net_helpers import remote_client
    r = remote_client(api.app)
    for path in ("/api/avatar/start", "/api/avatar/stop"):
        assert r.post(path).status_code in (401, 403), path
    assert r.get("/api/avatar/status").status_code in (401, 403)
