"""Lucy's look (V5 phase C): the customiser's options from the model's cdi3 + the bridge's ranges, and saved looks
(save / apply-ready values / rename / duplicate / delete / import / a default look per chat model)."""
import json
import re
from pathlib import Path

import pytest

from lucy import avatar_look as L

FIX = Path(__file__).parent / "fixtures" / "avatar_2wintails.cdi3.json"


def _bridge(cdi):
    """Bridge-like ranges for the fixture: 'Type' params are drawn variants 0..5, 0..1 toggles, the rest -1..1."""
    out = []
    for c in cdi:
        n = c["name"].lower()
        if "type" in n:
            out.append({"id": c["id"], "min": 0, "max": 5, "default": 0, "value": 0})
        elif any(w in n for w in ("hue", "saturation", "brightness")):
            out.append({"id": c["id"], "min": 0, "max": 1, "default": 0.5, "value": 0.5})
        elif re.search(r"glasses \(|freckles|mole|blush|piercing", n):
            out.append({"id": c["id"], "min": 0, "max": 1, "default": 0, "value": 0})
        else:
            out.append({"id": c["id"], "min": -1, "max": 1, "default": 0, "value": 0})
    return out


@pytest.fixture
def opts():
    cdi = L.read_cdi3(FIX)
    return L.options(cdi, _bridge(cdi), L.read_parts(FIX)), cdi


def test_only_appearance_groups_in_the_four_sections(opts):
    o, cdi = opts
    names = [s["name"] for s in o["sections"]]
    assert names[:4] == ["Hair", "Face & eyes", "Clothing", "Body & extras"]
    groups = {g["name"] for s in o["sections"] for g in s["groups"]}
    assert {"Hair Colour", "Eye Options", "Clothing - Top", "Animal Ears", "Horns", "Wings", "Tails"} <= groups
    for bad in ("PHYSICS", "HAIR PHYSICS", "FACE TRACKING", "BODY TRACKING", "ANIMATIONS", "MISC", "Gaming Controller"):
        assert bad not in groups
    assert not any("TOGGLES" in g for g in groups)
    ids = [c.get("id") for s in o["sections"] for g in s["groups"] for c in g["controls"]]
    assert "ParamWatermark" not in ids                                    # "Slide me!" helper (no group)


def test_sections_get_the_right_groups(opts):
    o, _ = opts
    where = {g["name"]: s["name"] for s in o["sections"] for g in s["groups"]}
    assert where["Hair Colour"] == "Hair" and where["Hair - Back"] == "Hair"
    assert where["Eye Options"] == "Face & eyes" and where["Makeup"] == "Face & eyes" and where["Skin Tone"] == "Face & eyes"
    assert where["Clothing - Sleeves"] == "Clothing" and where["Clothing - Legs"] == "Clothing"
    assert where["Body Proportions"] == "Body & extras" and where["Animal Ears"] == "Body & extras"


def test_control_kinds(opts):
    o, _ = opts
    ctl = {(c.get("id") or c["name"]): c for s in o["sections"] for g in s["groups"] for c in g["controls"]}
    colour = next(c for c in ctl.values() if c["kind"] == "colour")
    assert colour["name"] == "Hair colour" and set(colour["ids"]) == {"hue", "saturation", "brightness"}
    assert "ParamHairHue" not in ctl                                       # folded into the colour control
    assert ctl["ParamShirtType"]["kind"] == "picker"
    assert ctl["ParamFreckles"]["kind"] == "switch"
    assert ctl["ParamEyeSizeY"]["kind"] == "slider"


def test_a_look_keeps_only_real_changes_in_range(opts):
    _, cdi = opts
    b = _bridge(cdi)
    v = L.look_values({"ParamShirtType": 3, "ParamEyeSizeY": 5, "ParamFreckles": 0, "NotAParam": 1}, b)
    assert v == {"ParamShirtType": 3.0, "ParamEyeSizeY": 1.0}            # clamped, default dropped, unknown dropped


def test_cdi3_path_follows_model3(tmp_path):
    (tmp_path / "m.model3.json").write_text(json.dumps({"FileReferences": {"DisplayInfo": "x.cdi3.json"}}))
    (tmp_path / "x.cdi3.json").write_text("{}")
    (tmp_path / "a.cdi3.json").write_text("{}")
    assert L.cdi3_path(tmp_path).name == "x.cdi3.json"


def test_looks_save_rename_duplicate_delete(tmp_path):
    looks = L.Looks(tmp_path / "looks")
    looks.save("Rebel", "2wintails", {"ParamHairHue": 0.9, "ParamShirtType": 2})
    looks.save("Helper", "2wintails", {"ParamHairHue": 0.2})
    assert [x["name"] for x in looks.list()] == ["Helper", "Rebel"]
    looks.set_default("lucy-4b", "Rebel")
    looks.set_default("lucy-12b", "Helper")
    assert looks.default_for("lucy-4b") == "Rebel"
    looks.rename("Rebel", "Gaming")
    assert looks.default_for("lucy-4b") == "Gaming" and not looks.exists("Rebel")   # the default follows the rename
    looks.duplicate("Gaming", "Gaming 2")
    assert looks.get("Gaming 2")["values"] == {"ParamHairHue": 0.9, "ParamShirtType": 2}
    looks.delete("Gaming")
    assert looks.default_for("lucy-4b") is None and looks.default_for("lucy-12b") == "Helper"
    with pytest.raises(L.LookError):
        looks.get("Gaming")
    with pytest.raises(L.LookError):
        looks.duplicate("Helper", "Gaming 2")                            # name taken
    for bad in ("", "_defaults", "a/b", "x" * 41, "../evil"):
        with pytest.raises(L.LookError):
            L.Looks.check_name(bad)


def test_import_cleans_the_file(tmp_path):
    looks = L.Looks(tmp_path)
    d = looks.import_look({"name": "Shared", "model": "2wintails",
                           "values": {"ParamHairHue": 0.3, "bad key!": 1, "ParamX": "nope", "ParamY": 2}})
    assert d["name"] == "Shared" and d["values"] == {"ParamHairHue": 0.3, "ParamY": 2.0}
    with pytest.raises(L.LookError):
        looks.import_look({"name": "x"})
    with pytest.raises(L.LookError):
        looks.set_default("lucy-4b", "No such look")


# -- V5 C: clothing colours (the user asked for colours on the clothes) ------------------------------------------
def test_clothing_pieces_are_found_by_their_part_names():
    tints = {t["name"]: t["parts"] for t in L.clothing_tints(L.read_parts(FIX))}
    assert set(tints) == {"Boots", "Hoodie", "Hoodie Sleeve", "Idol Skirt", "Jeans", "Shirt", "T-shirt"}
    assert len(tints["Hoodie"]) == 3                      # HOODIE + HOODIE BACK + its other part: one colour
    names = " ".join(tints)
    assert "Ear" not in names and "Shadow" not in names and "Skin" not in names and "Legs" not in names


def test_the_clothing_section_starts_with_its_colours(opts):
    o, _ = opts
    cloth = next(s for s in o["sections"] if s["name"] == "Clothing")
    first = cloth["groups"][0]
    assert first["name"] == "Clothing colours" and all(c["kind"] == "tint" for c in first["controls"])
    assert {"name": "Jeans", "parts": ["JEANPANTS"], "kind": "tint"} in first["controls"]


def test_looks_keep_their_colours_through_rename_duplicate_and_import(tmp_path):
    looks = L.Looks(tmp_path)
    tints = {"Hoodie": {"parts": ["HOODIE", "Part214"], "rgb": [1, 0.4, 0.7]},
             "Bad": {"parts": ["x y"], "rgb": [1, 1]}, "Jeans": {"parts": ["JEANPANTS"], "rgb": [2, -1, 0.5]}}
    looks.save("Pink", "2wintails", {"ParamShirtType": 2}, tints)
    d = looks.get("Pink")
    assert d["tints"] == {"Hoodie": {"parts": ["HOODIE", "Part214"], "rgb": [1.0, 0.4, 0.7]},
                          "Jeans": {"parts": ["JEANPANTS"], "rgb": [1.0, 0.0, 0.5]}}   # broken entry dropped, clamped
    looks.rename("Pink", "Rose")
    looks.duplicate("Rose", "Rose 2")
    assert looks.get("Rose 2")["tints"] == d["tints"]
    imp = looks.import_look({"name": "Shared", "values": {}, "tints": d["tints"]})
    assert imp["tints"] == d["tints"] and looks.list()[0]["count"] >= 1


def test_colour_sets_with_bracketed_names_become_one_colour_control():
    """'Pupil (Hue)' / 'Pupil (Saturation)' / 'Pupil (Brightness)' -> one 'Pupil colour' (round 4)."""
    cdi = [{"id": f"P{k}", "name": f"Pupil ({k})", "group": "Eye Options"} for k in ("Hue", "Saturation", "Brightness")]
    bridge = [{"id": c["id"], "min": 0, "max": 1, "default": 0.5, "value": 0.5} for c in cdi]
    o = L.options(cdi, bridge)
    ctl = o["sections"][0]["groups"][0]["controls"]
    assert len(ctl) == 1 and ctl[0]["kind"] == "colour" and ctl[0]["name"] == "Pupil colour"
    assert set(ctl[0]["ids"].values()) == {"PHue", "PSaturation", "PBrightness"}
