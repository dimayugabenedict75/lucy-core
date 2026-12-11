"""V6 D: Video opens with her set look from the first frame (no "base model, then part by part"), and the steps of
opening it are timed (D0) so the slow ones can be found."""
import asyncio
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from lucy import avatar_look as L
from lucy import avatar_setup as AS
from lucy.server import avatar_control as A

ROOT = Path(__file__).resolve().parents[1]
RENDERER = ROOT / "lucy_avatar" / "web" / "renderer.js"


class Bridge:
    def __init__(self):
        self.calls = []

    async def call(self, method, path, json=None, timeout=5.0):
        self.calls.append((method, path, json))
        if path == "/api/parameters" and method == "GET":
            return {"ok": True, "parameters": [{"id": "ParamShirtType", "min": 0, "max": 5, "default": 0},
                                               {"id": "ParamHairHue", "min": 0, "max": 1, "default": 0.5}]}
        return {"ok": True, "matched": 3}


@pytest.fixture
def look(tmp_path, monkeypatch):
    store = L.Looks(tmp_path / "looks")
    store.save("Cafe date", "2wintails", {"ParamShirtType": 2, "ParamHairHue": 0.8},
               {"ParamShirtType": {"meshes": ["ArtMesh12", "ArtMesh13"], "rgb": [0.9, 0.2, 0.3]},
                "Hoodie": {"parts": ["HOODIE"], "rgb": [0.1, 0.1, 0.1]}})
    store.set_default("lucy-4b", "Cafe date")
    monkeypatch.setattr(A, "looks_store", lambda: store)
    bridge = Bridge()
    monkeypatch.setattr(A.avatar, "running", lambda: True)
    monkeypatch.setattr(A.avatar, "call", bridge.call)
    A._applied_for.update(chat_model=None, look=None)
    return store, bridge


def test_the_preload_has_her_values_and_the_exact_meshes_to_colour(look):
    p = A.preload_default_look("lucy-4b")
    assert p["name"] == "Cafe date" and p["values"] == {"ParamShirtType": 2.0, "ParamHairHue": 0.8}
    tints = {tuple(t["targets"]): t["rgba"] for t in p["tints"]}
    assert tints[("ArtMesh12", "ArtMesh13")] == [0.9, 0.2, 0.3, 1.0]
    assert tints[("part:HOODIE",)] == [0.1, 0.1, 0.1, 1.0]                     # the same targets apply_tints sends
    assert A.preload_default_look("lucy-12b") == {"name": None}                # no default: the base model
    assert A.preload_default_look(None) == {"name": None}


def test_a_broken_store_never_blocks_opening_video(monkeypatch):
    def broken():
        raise OSError("disk gone")
    monkeypatch.setattr(A, "looks_store", broken)
    assert A.preload_default_look("lucy-4b") == {"name": None}


def test_quiet_wear_only_stores_the_values_no_clear_no_fade_no_colour_reset(look):
    _, bridge = look
    r = asyncio.run(A.apply_default_look("lucy-4b", force=True, quiet=True))
    assert r["ok"] and r["quiet"] and r["look"] == "Cafe date"
    paths = [(m, p) for m, p, _ in bridge.calls]
    assert ("POST", "/api/parameters/clear") not in paths and ("POST", "/api/tint") not in paths
    sent = [b for m, p, b in bridge.calls if m == "POST" and p == "/api/parameters"]
    assert sent == [{"values": {"ParamShirtType": 2, "ParamHairHue": 0.8}, "persist": True}]


def test_the_normal_wear_still_clears_and_colours(look):
    _, bridge = look
    asyncio.run(A.apply_default_look("lucy-4b", force=True))
    paths = [(m, p) for m, p, _ in bridge.calls]
    assert ("POST", "/api/parameters/clear") in paths and ("POST", "/api/tint") in paths


def test_each_opening_is_saved_as_ms_since_the_click(tmp_path):
    f = tmp_path / "avatar_timeline.jsonl"
    row = A.save_timeline({"click": 1000, "bridge_up": 2800, "first_frame": 5200, "ready": 5600, "junk": "x",
                           "neg": -5}, f)
    assert row["ms"] == {"click": 0, "bridge_up": 1800, "first_frame": 4200, "ready": 4600}
    assert list(row["ms"]) == ["click", "bridge_up", "first_frame", "ready"]            # in time order
    for i in range(A.TIMELINE_KEEP + 5):
        A.save_timeline({"click": i, "ready": i + 10}, f)
    assert len(f.read_text(encoding="utf-8").splitlines()) == A.TIMELINE_KEEP
    assert A.save_timeline({}, f) == {}


def test_the_timeline_report_shows_steps_as_rows():
    lines = [json.dumps({"at": "2026-12-09 21:00:01", "ms": {"click": 0, "bridge_up": 1800, "engine_loaded": 3900,
                                                             "first_frame": 4200, "ready": 4600}}),
             json.dumps({"at": "2026-12-09 21:05:09", "ms": {"click": 0, "bridge_up": 1500, "ready": 3000}})]
    out = AS.timeline_report(lines)
    assert "| avatar process up | 1800 ms | 1500 ms |" in out
    assert "| first frame drawn | 4200 ms | - |" in out
    assert "No Video openings" in AS.timeline_report([])


# --------------------------------------------------------------------------------------------- the renderer
def test_the_renderer_puts_the_look_on_before_the_first_frame():
    """Runs the REAL tintTargets / applyPreload / waitForLook from renderer.js in node with a fake engine."""
    node = shutil.which("node")
    if not node or not RENDERER.is_file():
        pytest.skip("node or lucy_avatar not here")
    r = subprocess.run([node, str(ROOT / "tests" / "js" / "first_look.test.js"), str(RENDERER)], capture_output=True,
                       text=True, timeout=60)
    assert r.returncode == 0 and r.stdout.strip() == "ok", r.stdout + r.stderr


def test_load_model_waits_for_the_look_and_puts_it_on_in_the_same_tick_as_the_model():
    if not RENDERER.is_file():
        pytest.skip("lucy_avatar not here")
    src = RENDERER.read_text(encoding="utf-8")
    body = src[src.index("async function loadModel(pkg) {"):]
    body = body[:body.index("\n  }\n")]
    i_wait, i_m = body.index("await waitForLook();"), body.index("M = { raw, params, pkg")
    i_apply = body.index("applyPreload();")
    assert i_wait < i_m < i_apply
    assert "await" not in body[i_m:i_apply]                    # nothing can draw between the model and its look
    assert "ready: () => !!M && lookApplied," in src
    assert "if (M && PRELOAD) applyPreload();" in src           # a late hand-over still puts it on


# --------------------------------------------------------------------------------------------- the page
def test_the_page_hands_the_look_over_and_wears_it_quietly_only_when_the_renderer_has_it():
    js = (ROOT / "ui" / "chat.js").read_text(encoding="utf-8")
    body = js[js.index("async function openAvatar() {"):js.index("// ---- V4 phase 2: her face follows the reply")]
    assert body.index("fetch('/api/avatar/look-preload'") < body.index("fetch('/api/avatar/start'")   # in parallel
    assert "typeof api.preload === 'function'" in body and "api.preload(look)" in body
    assert "frame.src = avatarPageUrl(hasLook);" in body
    assert "avatarWearDefault(hasLook && worn === look.name)" in body                # an older renderer: normal way
    assert "avatarSendTimeline(api);" in body


# --------------------------------------------------------------------------------------------- routes (PC)
def test_the_routes(look, monkeypatch, tmp_path):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    from lucy import paths
    from lucy.server import api
    from lucy.server import routes_avatar as R
    monkeypatch.setattr(R, "_chat_model_id", lambda: "lucy-4b")
    monkeypatch.setattr(paths, "RUNTIME", tmp_path / "runtime")
    c = TestClient(api.app)
    c.headers.update({"X-API-Key": api.DEV_API_KEY})
    p = c.get("/api/avatar/look-preload").json()
    assert p["name"] == "Cafe date" and p["values"]["ParamShirtType"] == 2
    _, bridge = look
    assert c.post("/api/avatar/looks/wear-default", json={"quiet": True}).json()["quiet"] is True
    assert ("POST", "/api/parameters/clear", {"persisted": True, "fade_ms": 250}) not in bridge.calls
    assert c.post("/api/avatar/looks/wear-default").status_code == 200          # no body: the normal way (older pages)
    assert ("POST", "/api/parameters/clear", {"persisted": True, "fade_ms": 250}) in bridge.calls
    r = c.post("/api/avatar/timeline", json={"marks": {"click": 10, "ready": 4010}}).json()
    assert r["row"]["ms"] == {"click": 0, "ready": 4000}
    assert (tmp_path / "runtime" / "logs" / "avatar_timeline.jsonl").is_file()


def test_both_ways_the_bridge_sets_values_respect_the_floor():
    """Session 8 video (~22 s): two frames of the base model right after she appeared, from the bridge's still-empty
    stored values. Both the persist message and a full sync go through withFloor()."""
    if not RENDERER.is_file():
        pytest.skip("lucy_avatar not here")
    src = RENDERER.read_text(encoding="utf-8")
    assert "case 'persist': S.persist = withFloor(m.values);" in src
    sync = src[src.index("function applySync(st) {"):src.index("function applyIdleMotion()")]
    assert "S.persist = withFloor(st.persist_params);" in sync
    assert "lookFloor = Object.keys(vals).length ? Object.assign({}, vals) : null;" in src
