"""V6 A1: lighter 2048 px textures for phones (lucy/avatar_textures.py, renderer.js ?tex=2048, chat.js)."""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from pathlib import Path

import pytest

PIL = pytest.importorskip("PIL")
from PIL import Image  # noqa: E402

from lucy import avatar_textures as T  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def _model(tmp_path: Path, big: int = 4096) -> Path:
    """A fake model laid out like 2wintails: model3.json naming textures in a subfolder (one big, one already small)."""
    d = tmp_path / "2wintails"
    (d / "tex").mkdir(parents=True)
    im = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    im.paste((255, 255, 255, 255), (0, 0, big // 2, big))            # left half: opaque white, right: clear black
    im.save(d / "tex" / "texture_00.png")
    Image.new("RGBA", (1024, 1024), (10, 20, 30, 255)).save(d / "tex" / "texture_01.png")
    (d / "2wintails.model3.json").write_text(json.dumps({"Version": 3, "FileReferences": {
        "Moc": "2wintails.moc3", "Textures": ["tex/texture_00.png", "tex\\texture_01.png"]}}), encoding="utf-8")
    return d


def _hash(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def test_big_textures_get_a_2048_copy_and_the_model_files_stay_untouched(tmp_path):
    d = _model(tmp_path)
    before = {p.name: _hash(p) for p in d.rglob("*") if p.is_file()}
    rep = T.build(d, log=lambda *_: None)
    assert rep["made"] == 1 and rep["small"] == 1 and not rep["failed"]
    with Image.open(d / ".tex2048" / "tex" / "texture_00.png") as im:
        assert im.size == (2048, 2048)
    assert not (d / ".tex2048" / "tex" / "texture_01.png").exists()       # small one: the phone uses the original
    man = json.loads((d / ".tex2048" / "manifest.json").read_text(encoding="utf-8"))
    assert list(man["textures"]) == ["tex/texture_00.png"] and man["small"] == ["tex/texture_01.png"]
    after = {p.name: _hash(p) for p in d.rglob("*") if p.is_file() and ".tex2048" not in p.parts}
    assert after == before                                               # the 2wintails rule: originals never change


def test_no_dark_fringe_at_the_edge_of_a_part(tmp_path):
    """Clear pixels are black in many textures; a plain resize smears that black into the visible edge."""
    d = _model(tmp_path)
    T.build(d, log=lambda *_: None)
    with Image.open(d / ".tex2048" / "tex" / "texture_00.png") as im:
        r, g, b, a = im.getpixel((1023, 1000))                           # the last column of the white half
    assert a > 0 and min(r, g, b) >= 250, (r, g, b, a)


def test_up_to_date_is_cheap_and_notices_a_changed_texture(tmp_path):
    d = _model(tmp_path)
    assert not T.up_to_date(d)
    T.build(d, log=lambda *_: None)
    assert T.up_to_date(d)
    assert T.ensure(d) is None                                           # nothing to do: no image opened
    Image.new("RGBA", (8192, 8192), (1, 2, 3, 255)).save(d / "tex" / "texture_00.png")
    assert not T.up_to_date(d)
    rep = T.ensure(d)
    assert rep and rep["made"] == 1
    assert T.up_to_date(d)


def test_unchanged_textures_are_kept_not_redone(tmp_path):
    d = _model(tmp_path)
    T.build(d, log=lambda *_: None)
    rep = T.build(d, log=lambda *_: None)
    assert rep["made"] == 0 and rep["kept"] == 1


def test_a_missing_or_broken_texture_does_not_stop_the_others(tmp_path):
    d = _model(tmp_path)
    m3 = d / "2wintails.model3.json"
    j = json.loads(m3.read_text(encoding="utf-8"))
    j["FileReferences"]["Textures"] += ["tex/missing.png", "../outside.png"]
    m3.write_text(json.dumps(j), encoding="utf-8")
    (d / "tex" / "broken.png").write_bytes(b"not a png")
    rep = T.build(d, log=lambda *_: None)
    assert rep["made"] == 1 and set(rep["failed"]) == {"tex/missing.png", "../outside.png"}


def test_avatar_start_builds_them_in_the_background(tmp_path, monkeypatch):
    from lucy.server import avatar_control as A
    d = _model(tmp_path)
    t = A.phone_textures_in_background(d)
    assert t is not None
    t.join(timeout=60)
    assert T.up_to_date(d)
    assert A.phone_textures_in_background(None) is None
    src = (ROOT / "src/lucy/server/avatar_control.py").read_text(encoding="utf-8")
    start = src[src.index("    def start(self) -> dict:"):]
    assert "phone_textures_in_background(model)" in start[:start.index("write_config(model)")]


def test_the_texture_copies_are_served_through_the_avatar_proxy():
    from lucy.server import avatar_control as A
    assert A.path_allowed("model/3/.tex2048/manifest.json")
    assert A.path_allowed("model/3/.tex2048/tex/texture_00.png")


def test_chat_js_asks_for_the_phone_textures_on_a_phone_only():
    js = (ROOT / "ui" / "chat.js").read_text(encoding="utf-8")
    body = js[js.index("function avatarPageUrl("):]
    body = body[:body.index("\n}") + 2]
    assert "if (_avatarMobile()) q.push('tex=2048');" in body        # V6 D1 added look=1 next to it
    assert "frame.src = avatarPageUrl(hasLook);" in js


def test_the_renderers_texture_swap_code():
    """Runs the real phoneTextures / lighterTextures from renderer.js in node with a fake fetch."""
    js = ROOT / "lucy_avatar" / "web" / "renderer.js"
    node = shutil.which("node")
    if not node or not js.is_file():
        pytest.skip("node or lucy_avatar not here")
    src = js.read_text(encoding="utf-8")
    assert "await lighterTextures(base, settings);" in src                # before engine.load: right from the start
    assert src.index("await lighterTextures(base, settings);") < src.index("await engine.load(")
    r = subprocess.run([node, str(ROOT / "tests" / "js" / "phone_textures.test.js"), str(js)], capture_output=True,
                       text=True, timeout=60)
    assert r.returncode == 0 and r.stdout.strip() == "ok", r.stdout + r.stderr
