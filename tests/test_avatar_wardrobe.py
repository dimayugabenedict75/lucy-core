"""V5 C round 3: the wardrobe (item pictures + exact colour targets per picker, made by the avatar renderer), kept per
model; colours by exact meshes in looks; the model folder is never touched."""
import base64
import json
from pathlib import Path

import pytest

from lucy import avatar_look as L
from lucy import avatar_wardrobe as W

PNG = ("data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")


def test_a_row_is_saved_with_pictures_and_its_meshes(tmp_path):
    w = W.Wardrobe(tmp_path)
    row = w.save_row("2wintails v1.3", "ParamShirtType", ["ArtMesh12", "ArtMesh13", "bad id!"],
                     [{"value": 0, "empty": True}, {"value": 1, "thumb": PNG}, {"value": 2, "thumb": "data:text/html,<b>"}])
    assert row["meshes"] == ["ArtMesh12", "ArtMesh13"]
    assert row["options"][0] == {"value": 0.0, "empty": True}
    assert row["options"][1]["file"] == "ParamShirtType_1.png"
    assert row["options"][2] == {"value": 2.0, "empty": True}              # not a PNG: no file
    f = w.picture("2wintails v1.3", "ParamShirtType_1.png")
    assert f and f.read_bytes().startswith(b"\x89PNG")
    assert w.rows("2wintails v1.3")["ParamShirtType"]["meshes"] == ["ArtMesh12", "ArtMesh13"]
    assert w.all_meshes("2wintails v1.3") == ["ArtMesh12", "ArtMesh13"]
    assert w.clear("2wintails v1.3") == 2 and w.rows("2wintails v1.3") == {}


def test_pictures_cannot_escape_the_folder(tmp_path):
    w = W.Wardrobe(tmp_path)
    w.save_row("m", "ParamX", [], [{"value": 1, "thumb": PNG}])
    for bad in ("../rows.json", "..\\x.png", "x.json", "a/b.png", ""):
        assert w.picture("m", bad) is None
    with pytest.raises(ValueError):
        w.save_row("m", "../evil", [], [])
    big = "data:image/png;base64," + base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * (W.MAX_PNG + 10)).decode()
    assert W.decode_png(big) is None


def test_skin_never_counts_as_an_item_but_clothing_folders_do():
    parts = [{"id": "P1", "name": "SKIN LEG"}, {"id": "P2", "name": "Boob Shadow (skin)"}, {"id": "P3", "name": "HANDS"},
             {"id": "P4", "name": "LEGS"}, {"id": "P5", "name": "BODY"}, {"id": "P6", "name": "GAMING HAND R"}]
    assert W.skin_parts(parts) == ["P1", "P2", "P3"]       # BODY / LEGS hold the clothes: never left out


def test_item_names():
    assert W.item_name("Shirt Type") == "Shirt"
    assert W.item_name("Glove Type L") == "Glove L"
    assert W.item_name("Straps Type4 (Pentagram)") == "Straps 4 (Pentagram)"
    assert W.item_name("Choker Charm Type2") == "Choker Charm 2"
    assert W.item_name("Long Skirt Type") == "Long Skirt"


def test_looks_store_mesh_colours_and_still_read_round_2_part_colours(tmp_path):
    looks = L.Looks(tmp_path)
    tints = {"ParamShirtType": {"meshes": ["ArtMesh12", "ArtMesh13"], "rgb": [1, 0, 0]},
             "Jeans": {"parts": ["JEANPANTS"], "rgb": [0, 0, 1]},
             "Broken": {"meshes": ["bad id!"], "rgb": [1, 1, 1]}}
    d = looks.save("Red", "2wintails", {}, tints)
    assert d["tints"] == {"ParamShirtType": {"meshes": ["ArtMesh12", "ArtMesh13"], "rgb": [1.0, 0.0, 0.0]},
                          "Jeans": {"parts": ["JEANPANTS"], "rgb": [0.0, 0.0, 1.0]}}


def test_the_wardrobe_lives_in_runtime_not_in_the_model_folder():
    """The model files are never written: pictures and colour targets are Lucy's own files under runtime."""
    src = (Path(__file__).resolve().parents[1] / "src/lucy/server/avatar_control.py").read_text(encoding="utf-8")
    assert 'Wardrobe(Path(paths.RUNTIME) / "avatar" / "wardrobe")' in src


def test_the_renderers_wardrobe_code_on_a_fake_model():
    """Runs the real wardrobeRow (and its helpers) from lucy_avatar/web/renderer.js in node on a fake model: the
    shirt meshes are found (body and skin are not), 'no shirt' is none, the worn value comes back, the crop is right."""
    import shutil
    import subprocess
    root = Path(__file__).resolve().parents[1]
    js = root / "lucy_avatar" / "web" / "renderer.js"
    node = shutil.which("node")
    if not node or not js.is_file():
        pytest.skip("node or lucy_avatar not here")
    r = subprocess.run([node, str(root / "tests" / "js" / "wardrobe_row.test.js"), str(js)], capture_output=True, text=True,
                       timeout=60)
    assert r.returncode == 0 and r.stdout.strip() == "ok", r.stdout + r.stderr


# -- round 4: every setting is scanned; only the ones that swap items become cards ---------------------------------
def test_which_settings_are_scanned():
    assert W.scannable({"kind": "slider", "name": "Shirt Type"})            # a slider by its numbers, but swaps items
    assert W.scannable({"kind": "switch", "name": "Glasses (Round)"})
    assert W.scannable({"kind": "picker", "name": "Horn Type"})
    for shape in ("T-shirt Width", "T-shirt Length", "Collar Bow Size", "Hair Hue", "Eye Position X", "Skirt Physics"):
        assert not W.scannable({"kind": "slider", "name": shape}), shape
    assert not W.scannable({"kind": "colour", "name": "Hair colour"})
    assert W.HIDE_SETTING.search("Hide Pentagram Strap Bottom") and not W.HIDE_SETTING.search("Hoodie Type")


def test_a_setting_that_does_not_swap_is_kept_as_such(tmp_path):
    w = W.Wardrobe(tmp_path)
    w.save_row("m", "ParamTshirtWidth", ["X"], [{"value": 0, "empty": True}], swaps=False)
    assert w.rows("m")["ParamTshirtWidth"] == {"meshes": [], "options": [], "swaps": False}
    w.save_row("m", "ParamShirtType", ["A"], [{"value": 0, "empty": True}, {"value": 10, "thumb": PNG}])
    assert w.rows("m")["ParamShirtType"]["swaps"] is True and w.all_meshes("m") == ["A"]


# -- round 5: one row for "Horns - Demon A / B / C" and "Head Wing A ... E" -----------------------------------------
def _sw(pid, name, pic=None, meshes=()):
    c = {"kind": "switch", "id": pid, "name": name, "min": 0.0, "max": 1.0, "default": 0.0, "value": 0.0}
    if pic:
        c["options"] = [{"value": 0.0, "empty": True, "picture": None}, {"value": 1.0, "empty": False, "picture": pic}]
        c["meshes"] = list(meshes)
    return c


def test_demon_horns_become_one_row_with_one_size_slider():
    sl = lambda pid, name: {"kind": "slider", "id": pid, "name": name, "min": -1.0, "max": 1.0, "default": 0.0, "value": 0.0}
    controls = [_sw("PDevil", "Horns - Devil"), _sw("PDA", "Horns - Demon A", "/a.png", ["mA"]),
                _sw("PDB", "Horns - Demon B", "/b.png", ["mB", "mShared"]), sl("PSB", "Horn Size (Demon B)"),
                sl("PYB", "Horn Position Y (Demon B)"), _sw("PDC", "Horns - Demon C", "/c.png", ["mC", "mShared"]),
                sl("PSC", "Horn Size (Demon C)"), sl("PYC", "Horn Position Y (Demon C)"), sl("PAnt", "Antennae Size")]
    opts = W.combine_exclusive({"sections": [{"name": "Body & extras", "groups": [{"name": "Horns", "controls": controls}]}]})
    ctl = opts["sections"][0]["groups"][0]["controls"]
    names = [c["name"] for c in ctl]
    assert names == ["Horns - Devil", "Horns - Demon", "Horn Size (Demon Horns)", "Horn Position Y (Demon Horns)", "Antennae Size"]
    combo = ctl[1]
    assert combo["kind"] == "combo" and combo["item"] == "Demon Horns" and combo["members"] == ["PDA", "PDB", "PDC"]
    assert [o["value"] for o in combo["options"]] == ["none", "A", "B", "C"]          # None first
    assert combo["options"][0]["set"] == {"PDA": 0.0, "PDB": 0.0, "PDC": 0.0}
    assert combo["options"][2]["set"] == {"PDA": 0.0, "PDB": 1.0, "PDC": 0.0}         # one at a time
    assert combo["options"][3]["picture"] == "/c.png" and combo["meshes"] == ["mA", "mB", "mShared", "mC"]
    size = ctl[2]
    assert size["id"] == "multi:Horns - Demon:Horn Size" and size["ids"] == ["PSB", "PSC"]   # one size for every type


def test_head_wings_a_to_e():
    controls = [_sw(f"PHW{x}", f"Head Wing {x}", f"/{x}.png", [f"m{x}"]) for x in "ABCDE"]
    controls.append({"kind": "slider", "id": "PHWS", "name": "Head Wing Size", "min": 0.0, "max": 1.0, "default": 0.5, "value": 0.5})
    opts = W.combine_exclusive({"sections": [{"name": "Body & extras", "groups": [{"name": "Horns", "controls": controls}]}]})
    ctl = opts["sections"][0]["groups"][0]["controls"]
    assert [c["name"] for c in ctl] == ["Head Wing", "Head Wing Size"]
    assert [o["value"] for o in ctl[0]["options"]] == ["none", "A", "B", "C", "D", "E"]


def test_single_letter_settings_are_left_alone():
    controls = [_sw("PGA", "Glasses A"), _sw("PX", "Halo Type")]
    opts = W.combine_exclusive({"sections": [{"name": "Face & eyes", "groups": [{"name": "Glasses", "controls": controls}]}]})
    assert [c["name"] for c in opts["sections"][0]["groups"][0]["controls"]] == ["Glasses A", "Halo Type"]
