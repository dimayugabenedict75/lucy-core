"""V8 phase H: "Show her" (one camera frame to the vision model, never saved) and Settings > General > Devices.

What runs here: the picture checks, the route (auth, limits, errors, the model call with a fake), proof by reading the source and by watching the
disk and the logs that the frame goes nowhere, and (node + jsdom) the real Devices code with fake microphones, speakers, cameras and streams.
What could not be run here: a real camera, microphone, speaker or phone, and a real vision model (whether your 4B / 12B accept images depends on how
llama-server was started with its mmproj; the route reports the model's own error in plain words).
"""
import asyncio
import base64
import json
import logging
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from lucy import glance as G

ROOT = Path(__file__).resolve().parents[1]
JPEG = b"\xff\xd8\xff\xe0" + b"\x00\x10JFIF" + b"\x00" * 40
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 40
WEBP = b"RIFF\x24\x00\x00\x00WEBP" + b"\x00" * 40


def url(raw, mime="image/jpeg"):
    return f"data:{mime};base64," + base64.b64encode(raw).decode()


# ------------------------------------------------------------------------------------------ the picture checks
@pytest.mark.parametrize("raw,mime", [(JPEG, "image/jpeg"), (PNG, "image/png"), (WEBP, "image/webp")])
def test_real_pictures_pass(raw, mime):
    assert G.check_image(url(raw, mime)) == url(raw, mime)


@pytest.mark.parametrize("bad", [
    None, "", 5, ["x"], "hello", "http://example.com/a.jpg", "file:///C:/secret.png", "data:text/html;base64,PGI+PC9iPg==",
    "data:image/svg+xml;base64," + base64.b64encode(b"<svg onload=alert(1)/>").decode(),
    "data:image/gif;base64," + base64.b64encode(b"GIF89a" + b"\x00" * 30).decode(),
    "data:image/jpeg;base64,not base64 at all!!", "data:image/jpeg;base64,",
    url(b"this is not a jpeg at all, just text"), url(PNG, "image/jpeg"), url(JPEG, "image/png"), url(b"\xff\xd8\xff"),
])
def test_everything_else_is_refused(bad):
    with pytest.raises(G.BadImage):
        G.check_image(bad)


def test_a_huge_picture_is_refused_before_it_is_decoded():
    with pytest.raises(G.BadImage, match="too big"):
        G.check_image("data:image/jpeg;base64," + "A" * (G.MAX_DATA_URL_CHARS + 10))
    with pytest.raises(G.BadImage, match="too big"):
        G.check_image(url(b"\xff\xd8\xff" + b"\x00" * (G.MAX_IMAGE_BYTES + 10)))


def test_question_is_trimmed_cleaned_and_defaults():
    assert G.clean_question(None) == G.DEFAULT_QUESTION and G.clean_question("   ") == G.DEFAULT_QUESTION
    assert G.clean_question("  What is this?\x00\x07 ") == "What is this?"
    assert len(G.clean_question("x" * 5000)) == G.MAX_QUESTION_CHARS


def test_message_shape_and_reply_reading():
    msgs = G.build_messages("I am Lucy.", "What is this?", url(JPEG))
    assert [m["role"] for m in msgs] == ["system", "user"] and "not saved" in msgs[0]["content"] and msgs[0]["content"].startswith("I am Lucy.")
    assert msgs[1]["content"][0] == {"type": "text", "text": "What is this?"} and msgs[1]["content"][1]["image_url"]["url"] == url(JPEG)
    assert G.reply_text({"choices": [{"message": {"content": "  A desk. "}}]}) == "A desk."
    assert G.reply_text({"choices": [{"message": {"content": [{"type": "text", "text": "A"}, {"type": "text", "text": "desk"}]}}]}) == "A desk"
    for junk in (None, {}, {"choices": []}, {"choices": [{"message": {"content": None}}]}, "x", {"choices": [{"message": 5}]}):
        assert G.reply_text(junk) == ""


# ------------------------------------------------------------------------------------------ the frame goes nowhere
def test_the_modules_have_no_way_to_store_anything():
    """Read the real imports and names (not the words in comments or in the model prompt)."""
    import ast
    allowed = {"lucy/glance.py": {"__future__", "base64", "binascii", "re", "typing"},
               "lucy/server/routes_vision.py": {"asyncio", "re", "httpx", "fastapi", "lucy", "lucy.server", "lucy.server.speed_probe"}}
    forbidden = {"write_bytes", "write_text", "open", "sqlite3", "_library", "ingest_bytes", "sessions_db", "_sessions", "tempfile", "shutil",
                 "Path", "pickle", "RUNTIME", "_paths", "remember", "_agent_trace", "dump", "dumps"}
    for rel, ok_imports in allowed.items():
        tree = ast.parse((ROOT / "src" / rel).read_text(encoding="utf-8"))
        imported = set()
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                imported |= {a.name for a in n.names}
            elif isinstance(n, ast.ImportFrom):
                imported.add(n.module or "")
                imported |= {f"{n.module}.{a.name}" for a in n.names if n.module == "lucy.server"}
        assert {i for i in imported if not any(i == o or i.startswith(o + ".") for o in ok_imports)} == set(), (rel, imported)
        names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} | {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
        assert not (names & forbidden), (rel, names & forbidden)
        for n in ast.walk(tree):                                                       # and no log call touches the picture
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in ("debug", "info", "warning", "error", "exception", "log"):
                fixed = lambda x: isinstance(x, ast.Constant) or (isinstance(x, ast.IfExp) and fixed(x.body) and fixed(x.orelse))      # noqa: E731
                assert all(fixed(x) for x in n.args), (rel, ast.dump(n)[:120])                  # only fixed sentences are logged


def test_only_the_settings_button_can_send_a_frame():
    assert not [p for p in (ROOT / "src").rglob("*.py") if "glance" in p.read_text(encoding="utf-8", errors="replace")
                and p.relative_to(ROOT / "src").as_posix() not in ("lucy/glance.py", "lucy/server/routes_vision.py", "lucy/server/api.py")]
    from lucy.server import api
    for spec in api._tool_registry.default.all_specs():                                   # no model tool can use the camera
        assert not re.search(r"glance|camera|webcam|vision", (spec.name + json.dumps(spec.schema) + spec.label).lower()), spec.name
    js = (ROOT / "ui" / "chat.js").read_text(encoding="utf-8")
    assert len(re.findall(r"fetch\('/api/vision/glance'", js)) == 1                         # one call site: the button
    block = js[js.index("// ---- Devices (V8 H)"):js.index("// ---- end Devices (V8 H)")]
    assert "/api/vision/glance" in block and "showHer" in block


# ------------------------------------------------------------------------------------------ the route
@pytest.fixture
def client(tmp_path, monkeypatch):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from lucy import paths
    from lucy.server import api, routes_vision
    monkeypatch.setattr(paths, "RUNTIME", tmp_path)

    async def wake():
        return None
    monkeypatch.setattr(api.llm, "wake", wake)
    seen = []

    async def fake_model(messages):
        seen.append(messages)
        return {"ok": True, "text": "I see a desk and a cup.", "why": ""}
    monkeypatch.setattr(routes_vision, "_ask_model", fake_model)
    c = TestClient(api.app)
    c.seen, c.rv, c.api, c.tmp = seen, routes_vision, api, tmp_path
    return c


def H(c):
    return {"X-API-Key": c.api.DEV_API_KEY}


def test_route_needs_the_key(client):
    assert client.post("/api/vision/glance", json={"image": url(JPEG)}).status_code == 401
    assert client.post("/api/vision/glance", json={"image": url(JPEG)}, headers={"X-API-Key": "wrong"}).status_code == 401
    assert not client.seen


def test_a_good_frame_is_answered_and_marked_not_saved(client):
    r = client.post("/api/vision/glance", json={"image": url(JPEG), "question": "What is on my desk?"}, headers=H(client))
    assert r.status_code == 200 and r.json() == {"reply": "I see a desk and a cup.", "saved": False}
    msgs = client.seen[0]
    assert msgs[1]["content"][0]["text"] == "What is on my desk?" and msgs[1]["content"][1]["image_url"]["url"] == url(JPEG)
    assert "not saved" in msgs[0]["content"]


def test_without_a_question_the_default_is_used(client):
    assert client.post("/api/vision/glance", json={"image": url(PNG, "image/png")}, headers=H(client)).status_code == 200
    assert client.seen[0][1]["content"][0]["text"] == G.DEFAULT_QUESTION


@pytest.mark.parametrize("body", [{}, {"image": "nope"}, {"image": url(b"text, not a jpeg")}, {"image": None}, [1, 2], "str"])
def test_bad_requests_are_refused_before_the_model_is_asked(client, body):
    assert client.post("/api/vision/glance", json=body, headers=H(client)).status_code == 422
    assert client.post("/api/vision/glance", content=b"not json", headers={**H(client), "Content-Type": "application/json"}).status_code == 422
    assert not client.seen


def test_a_huge_body_is_refused_by_its_size_alone(client):
    r = client.post("/api/vision/glance", content=b"x" * (G.MAX_DATA_URL_CHARS + 5000), headers={**H(client), "Content-Type": "application/json"})
    assert r.status_code == 413 and "too big" in r.json()["detail"] and not client.seen


def test_nothing_is_written_to_disk_and_nothing_is_logged(client, caplog):
    caplog.set_level(logging.DEBUG)
    marker = b"UNIQUE-FRAME-MARKER-123456"
    raw = JPEG + marker
    r = client.post("/api/vision/glance", json={"image": url(raw), "question": "hi"}, headers=H(client))
    assert r.status_code == 200
    assert list(client.tmp.rglob("*")) == []                                           # nothing under the (temporary) runtime folder
    logs = "\n".join(rec.getMessage() for rec in caplog.records)
    assert base64.b64encode(raw).decode()[:40] not in logs and "base64" not in logs and "UNIQUE-FRAME" not in logs
    assert any("glance" in rec.getMessage() for rec in caplog.records)                 # it does log THAT a frame was answered


def test_a_busy_model_is_not_asked_twice(client, monkeypatch):
    class Locked:
        def locked(self):
            return True
    monkeypatch.setattr(client.rv, "_busy", Locked())
    r = client.post("/api/vision/glance", json={"image": url(JPEG)}, headers=H(client))
    assert r.status_code == 409 and "already looking" in r.json()["detail"] and not client.seen


def test_model_not_running_and_model_errors_are_plain(client, monkeypatch):
    async def boom():
        raise RuntimeError("no gpu")
    monkeypatch.setattr(client.api.llm, "wake", boom)
    r = client.post("/api/vision/glance", json={"image": url(JPEG)}, headers=H(client))
    assert r.status_code == 503 and "not running" in r.json()["detail"] and "no gpu" not in r.json()["detail"]

    async def wake():
        return None

    async def failing(messages):
        return {"ok": False, "text": "", "why": "The model could not read the picture (HTTP 500)."}
    monkeypatch.setattr(client.api.llm, "wake", wake)
    monkeypatch.setattr(client.rv, "_ask_model", failing)
    r = client.post("/api/vision/glance", json={"image": url(JPEG)}, headers=H(client))
    assert r.status_code == 502 and r.json()["detail"] == "The model could not read the picture (HTTP 500)."


# ---- the one request to the model, with a fake HTTP client
class _Resp:
    def __init__(self, status, payload=None, text=""):
        self.status_code, self._p, self.text = status, payload, text or json.dumps(payload or {})

    def json(self):
        return self._p


def _fake_client(monkeypatch, rv, response=None, error=None):
    sent = {}

    class FakeClient:
        def __init__(self, *a, **k):
            sent["timeout"] = k.get("timeout")

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, u, json=None):                       # noqa: A002
            sent["url"], sent["json"] = u, json
            if error:
                raise error
            return response
    monkeypatch.setattr(rv.httpx, "AsyncClient", FakeClient)
    return sent


def test_the_model_request_has_no_tools_no_stream_and_reads_the_answer(client, monkeypatch):
    importlib_rv = client.rv
    monkeypatch.undo() if False else None
    # un-fake _ask_model for this test: use the real function with a fake HTTP client
    real = importlib_rv.__dict__["_ask_model"]
    assert real  # (the fixture replaced the attribute; reload the original from the module source)
    import importlib
    from lucy.server import routes_vision
    importlib.reload(routes_vision)
    sent = _fake_client(monkeypatch, routes_vision, _Resp(200, {"choices": [{"message": {"content": "A desk."}}]}))
    out = asyncio.run(routes_vision._ask_model(G.build_messages("p", "q", url(JPEG))))
    assert out == {"ok": True, "text": "A desk.", "why": ""}
    payload = sent["json"]
    assert "tools" not in payload and payload["stream"] is False and payload["max_tokens"] <= 600 and sent["url"].endswith("/chat/completions")


def test_model_errors_become_plain_sentences_without_the_picture(client, monkeypatch):
    import importlib

    from lucy.server import routes_vision
    importlib.reload(routes_vision)
    big = "A" * 400
    _fake_client(monkeypatch, routes_vision, _Resp(500, None, text='{"error": "image input is not supported - data:image/jpeg;base64,' + big + '"}'))
    out = asyncio.run(routes_vision._ask_model(G.build_messages("p", "q", url(JPEG))))
    assert out["ok"] is False and "HTTP 500" in out["why"] and "mmproj" in out["why"] and big not in out["why"] and len(out["why"]) < 400
    _fake_client(monkeypatch, routes_vision, _Resp(200, {"choices": [{"message": {"content": ""}}]}))
    assert asyncio.run(routes_vision._ask_model([]))["why"].startswith("The model answered with nothing")
    import httpx
    _fake_client(monkeypatch, routes_vision, error=httpx.ConnectError("refused"))
    assert "did not answer" in asyncio.run(routes_vision._ask_model([]))["why"]


# ------------------------------------------------------------------------------------------ the Settings block
def test_the_devices_section_is_in_general_and_documented():
    html = (ROOT / "ui" / "chat.html").read_text(encoding="utf-8")
    sec = html[html.index('data-section="devices"'):html.index('data-section="phone"')]
    for el in ("micDeviceSelect", "speakerDeviceSelect", "cameraDeviceSelect", "micMeter", "micTestBtn", "cameraPreview", "cameraToggleBtn",
               "cameraShowBtn", "cameraQuestion", "cameraReply", 'data-click="toggleCamera"', 'data-click="showHerFrame"', 'data-click="toggleMicTest"',
               'data-change="pickMicDevice"', 'data-pass="value"'):
        assert el in sec, el
    assert "not saved and is not part of any chat" in sec and "off until you turn it on" in sec
    assert not re.search(r'\son\w+="', sec) and " autoplay" not in sec
    assert "<video" in sec and sec.count("<video") == 1
    doc = (ROOT / "docs" / "DEVICES.md").read_text(encoding="utf-8")
    assert "never saved" in doc.lower() and "Show her" in doc


def test_the_mic_start_and_the_speakers_use_the_choice():
    js = (ROOT / "ui" / "chat.js").read_text(encoding="utf-8")
    assert "stream = await openMicStream();" in js
    assert js.count("navigator.mediaDevices.getUserMedia(") == 4 and "getUserMedia({audio: {channelCount" not in js       # the old direct call is gone
    assert "window.Devices.applySpeaker(_audioCtx)" in js and js.count("window.Devices.applySpeaker(") == 3
    assert "Devices.stopAll();" in js[js.index("function closeSettings"):js.index("function closeSettings") + 500]
    assert "devices: 'general'" in js and "devices: () => Devices.refresh()" in js


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_devices_and_show_her_in_a_dom():
    r = subprocess.run(["node", str(ROOT / "tests" / "js" / "devices.test.js")], capture_output=True, text=True, timeout=120)
    if r.returncode == 3:
        pytest.skip("jsdom is not installed (cd tests/js && npm install)")
    assert r.returncode == 0, r.stdout + r.stderr
