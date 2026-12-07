"""V5 phase C routes: the customiser's options, preview, saving / applying / renaming / deleting looks, a default look
per chat model, import / export, and avatar_act outfit=<saved look>. A fake bridge stands in for lucy_avatar."""
import asyncio
import json
import shutil
from pathlib import Path

import pytest

FIX = Path(__file__).parent / "fixtures" / "avatar_2wintails.cdi3.json"


class FakeBridge:
    def __init__(self, cdi):
        self.calls = []
        self.params = []
        for c in cdi:
            n = c["name"].lower()
            rng = (0, 5, 0) if "type" in n else (0, 1, 0.5) if "hue" in n or "saturation" in n or "brightness" in n else (-1, 1, 0)
            self.params.append({"id": c["id"], "name": c["name"], "min": rng[0], "max": rng[1], "default": rng[2], "value": rng[2]})

    async def call(self, method, path, json=None, timeout=5.0):
        self.calls.append((method, path, json))
        if path == "/api/parameters" and method == "GET":
            return {"ok": True, "parameters": self.params}
        return {"ok": True}


@pytest.fixture
def env(monkeypatch, tmp_path):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    from lucy import avatar_look as L
    from lucy.server import api, avatar_control as A
    model = tmp_path / "2wintails"
    model.mkdir()
    shutil.copy(FIX, model / "m.cdi3.json")
    (model / "m.model3.json").write_text(json.dumps({"FileReferences": {"DisplayInfo": "m.cdi3.json"}}))
    bridge = FakeBridge(L.read_cdi3(FIX))
    monkeypatch.setattr(A.avatar, "running", lambda: True)
    monkeypatch.setattr(A.avatar, "call", bridge.call)
    monkeypatch.setattr(A, "find_model", lambda: model)
    monkeypatch.setattr(A, "looks_store", lambda: L.Looks(tmp_path / "looks"))
    A._applied_for.update(chat_model=None, look=None)
    c = TestClient(api.app)
    c.headers.update({"X-API-Key": api.DEV_API_KEY})
    return c, bridge, A


def test_options_lists_the_four_sections(env):
    c, _, _ = env
    r = c.get("/api/avatar/look/options").json()
    assert r["model"] == "2wintails" and [s["name"] for s in r["sections"]][:4] == ["Hair", "Face & eyes", "Clothing", "Body & extras"]


def test_preview_is_not_kept_and_save_applies_a_clean_look(env):
    c, bridge, A = env
    assert c.post("/api/avatar/look/preview", json={"values": {"ParamShirtType": 2}}).status_code == 200
    m, path, body = bridge.calls[-1]
    assert path == "/api/parameters" and body["persist"] is False
    r = c.post("/api/avatar/looks", json={"name": "Gaming", "values": {"ParamShirtType": 2, "ParamHairHue": 0.5, "Nope": 1}})
    assert r.status_code == 200 and r.json()["look"] == {"name": "Gaming", "count": 1}     # default + unknown dropped
    posts = [b for m, p, b in bridge.calls if p.startswith("/api/parameters") and m == "POST"]
    assert posts[-2] == {"persisted": True, "fade_ms": 250}                                # old look cleared first
    assert posts[-1] == {"values": {"ParamShirtType": 2.0}, "persist": True}
    assert c.get("/api/avatar/looks").json()["current"] == "Gaming"


def test_rename_duplicate_delete_and_bad_names(env):
    c, _, _ = env
    c.post("/api/avatar/looks", json={"name": "Rebel", "values": {"ParamShirtType": 3}, "apply": False})
    assert c.post("/api/avatar/looks/Rebel/duplicate", json={"to": "Rebel 2"}).status_code == 200
    assert c.post("/api/avatar/looks/Rebel/rename", json={"to": "Street"}).status_code == 200
    names = [x["name"] for x in c.get("/api/avatar/looks").json()["looks"]]
    assert names == ["Rebel 2", "Street"]
    assert c.delete("/api/avatar/looks/Street").status_code == 200
    assert c.delete("/api/avatar/looks/Street").status_code == 400
    assert c.post("/api/avatar/looks", json={"name": "../evil", "values": {}}).status_code == 400


def test_default_look_per_chat_model_and_export_import(env):
    c, bridge, A = env
    c.post("/api/avatar/looks", json={"name": "Helper", "values": {"ParamShirtType": 1}, "apply": False})
    r = c.post("/api/avatar/looks/default", json={"chat_model": "lucy-12b", "name": "Helper"})
    assert r.status_code == 200 and r.json()["defaults"] == {"lucy-12b": "Helper"}
    # (setting the default may already have applied it when lucy-12b is the loaded model: start from "nothing applied")
    A._applied_for.update(chat_model=None, look=None)
    out = asyncio.run(A.apply_default_look("lucy-12b"))
    assert out and out["look"] == "Helper"
    assert asyncio.run(A.apply_default_look("lucy-12b")) is None                          # same model: nothing to do
    exported = c.get("/api/avatar/looks/Helper/export")
    assert "attachment" in exported.headers["content-disposition"]
    d = exported.json()
    d["name"] = "Helper copy"
    assert c.post("/api/avatar/looks/import", json={"look": d}).json()["look"]["name"] == "Helper copy"
    assert c.post("/api/avatar/looks/default", json={"chat_model": "lucy-4b", "name": "Missing"}).status_code == 400


def test_avatar_act_outfit_only_by_saved_name(env):
    c, bridge, A = env
    from lucy.tools import avatar as T
    c.post("/api/avatar/looks", json={"name": "Gaming", "values": {"ParamShirtType": 4}, "apply": False})
    out = asyncio.run(T.handler({"outfit": "gaming"}, None))
    assert out == "Avatar: now wearing 'Gaming'."
    out = asyncio.run(T.handler({"outfit": "pirate"}, None))
    assert "no saved look called 'pirate'" in out and "Gaming" in out
    assert "ONLY when the user asks" in T.SCHEMA["function"]["description"]


def test_clothing_colours_preview_save_and_wear(env):
    """V5 C: a colour on a clothing piece (by part name) is shown at once, saved with the look, and when she wears a
    look the old colours are cleared first."""
    c, bridge, A = env
    r = c.post("/api/avatar/look/tint", json={"parts": ["JEANPANTS"], "rgb": [1, 0, 0]})
    assert r.status_code == 200
    m, path, body = bridge.calls[-1]
    assert path == "/api/tint" and body["meshes"] == ["part:JEANPANTS"] and body["r"] == 1.0
    c.post("/api/avatar/look/tint", json={"parts": ["JEANPANTS"], "rgb": None})
    assert bridge.calls[-1][2] == {"meshes": ["part:JEANPANTS"], "reset": True}
    tints = {"Jeans": {"parts": ["JEANPANTS"], "rgb": [1, 0, 0]}}
    c.post("/api/avatar/looks", json={"name": "Red jeans", "values": {}, "tints": tints, "apply": False})
    bridge.calls.clear()
    assert c.post("/api/avatar/looks/Red jeans/apply").json()["ok"]
    tint_calls = [b for m, p, b in bridge.calls if p == "/api/tint"]
    assert tint_calls[0]["reset"] is True and "part:JEANPANTS" in tint_calls[0]["meshes"]      # old colours first
    assert tint_calls[-1]["meshes"] == ["part:JEANPANTS"] and tint_calls[-1]["r"] == 1.0
    opts = c.get("/api/avatar/look/options").json()
    assert opts["tints"] == tints                                                        # the editor starts from them


def test_wear_default_and_rewear(env):
    c, bridge, A = env
    c.post("/api/avatar/looks", json={"name": "Casual", "values": {"ParamShirtType": 2}, "apply": False})
    from lucy.server import api
    model = api.llm.active["id"]
    c.post("/api/avatar/looks/default", json={"chat_model": model, "name": "Casual"})
    bridge.calls.clear()
    r = c.post("/api/avatar/looks/wear-default").json()
    assert r.get("look") == "Casual"                      # the page asks once the model is on screen (the reopen fix)
    assert c.post("/api/avatar/looks/rewear").json()["look"] == "Casual"



PNG = ("data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")


def test_wardrobe_rows_become_item_cards_with_exact_colours(env, monkeypatch, tmp_path):
    """V5 C round 4: the page scans every setting; the ones that swap items come back as cards (one per look, none
    first) with their exact meshes; the rest stay controls; "Hide ..." stays a switch; round 3 rows mean "make again"."""
    c, bridge, A = env
    from lucy.avatar_wardrobe import Wardrobe
    monkeypatch.setattr(A, "wardrobe", lambda: Wardrobe(tmp_path / "wardrobe"))
    before = c.get("/api/avatar/look/options").json()
    scan = [ctl for s in before["sections"] for g in s["groups"] for ctl in g["controls"] if ctl.get("scan")]
    assert before["wardrobe"]["ready"] is False and before["wardrobe"]["scan"] == len(scan) > 0
    assert isinstance(before["skin_parts"], list)
    r = c.post("/api/avatar/wardrobe/row", json={"param": "ParamShirtType", "swaps": True, "meshes": ["ArtMesh12", "ArtMesh13"],
                                                  "options": [{"value": 0, "empty": True}, {"value": 10, "thumb": PNG}]})
    assert r.status_code == 200 and r.json() == {"ok": True, "options": 2, "meshes": 2}
    others = [ctl["id"] for ctl in scan if ctl["id"] != "ParamShirtType"]
    for pid in others:
        c.post("/api/avatar/wardrobe/row", json={"param": pid, "swaps": False, "meshes": [], "options": []})
    opts = c.get("/api/avatar/look/options").json()
    assert opts["wardrobe"]["ready"] is True
    shirt = next(ctl for s in opts["sections"] for g in s["groups"] for ctl in g["controls"] if ctl.get("id") == "ParamShirtType")
    assert shirt["item"] == "Shirt" and shirt["meshes"] == ["ArtMesh12", "ArtMesh13"]
    assert shirt["options"][0] == {"value": 0.0, "empty": True, "picture": None}
    assert not any(ctl.get("options") for s in opts["sections"] for g in s["groups"] for ctl in g["controls"]
                   if ctl.get("id") in others)                                          # no swaps: stays a control
    pic = c.get(shirt["options"][1]["picture"])
    assert pic.status_code == 200 and pic.content.startswith(b"\x89PNG")
    assert c.get("/api/avatar/wardrobe/picture/..%2Frows.json").status_code == 404
    c.post("/api/avatar/look/tint", json={"meshes": ["ArtMesh12", "ArtMesh13"], "rgb": [0, 1, 0]})
    assert bridge.calls[-1][2]["meshes"] == ["ArtMesh12", "ArtMesh13"] and bridge.calls[-1][2]["g"] == 1.0
    c.post("/api/avatar/looks", json={"name": "Green", "values": {},
                                      "tints": {"ParamShirtType": {"meshes": ["ArtMesh12", "ArtMesh13"], "rgb": [0, 1, 0]}},
                                      "apply": False})
    bridge.calls.clear()
    c.post("/api/avatar/looks/Green/apply")
    resets = [b for m, p, b in bridge.calls if p == "/api/tint" and b.get("reset")]
    assert any("ArtMesh12" in b["meshes"] for b in resets)                             # old colours cleared first
    assert c.post("/api/avatar/wardrobe/row", json={"param": "../x", "meshes": [], "options": []}).status_code == 400
    # a round 3 file (no "swaps" key) counts as not scanned: the page offers to make the pictures again
    import json as _json
    f = tmp_path / "wardrobe" / "2wintails" / "rows.json"
    rows = _json.loads(f.read_text(encoding="utf-8"))
    rows["ParamShirtType"].pop("swaps")
    f.write_text(_json.dumps(rows), encoding="utf-8")
    assert c.get("/api/avatar/look/options").json()["wardrobe"]["ready"] is False
    assert c.post("/api/avatar/wardrobe/clear").json()["removed"] >= 1
