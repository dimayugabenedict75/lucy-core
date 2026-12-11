"""V5 D: themes. Five looks (Circuit, Oilslick, Glass, Soft light, Clean minimal dark) replace Light / Dark; the choice
is kept in Lucy (runtime/data/ui_settings.json), so phone and PC match; old values move over (dark -> circuit,
light -> paper)."""
import json
import re
from pathlib import Path

import pytest

from lucy import ui_settings as U

ROOT = Path(__file__).resolve().parents[1]
THEMES = ("circuit", "oilslick", "glass", "paper", "minimal")


def test_the_theme_is_kept_in_lucy_and_old_values_move_over(tmp_path):
    assert U.THEMES == THEMES and U.load(tmp_path) == {"theme": "circuit"}            # nothing saved yet
    assert U.save(tmp_path, {"theme": "oilslick"}) == {"theme": "oilslick"}
    assert U.load(tmp_path) == {"theme": "oilslick"}
    assert not (tmp_path / "data" / "ui_settings.json").read_bytes().startswith(b"\xef\xbb\xbf")   # no BOM
    assert U.save(tmp_path, {"theme": "light"})["theme"] == "paper"                      # old Light
    assert U.save(tmp_path, {"theme": "dark"})["theme"] == "circuit"                     # old Dark
    with pytest.raises(ValueError):
        U.save(tmp_path, {"theme": "neon-pink"})
    (tmp_path / "data" / "ui_settings.json").write_text('{"theme": "nonsense"}', encoding="utf-8")
    assert U.load(tmp_path) == {"theme": "circuit"}                                      # a broken file is harmless


def test_every_theme_sets_every_colour_token():
    chat = (ROOT / "ui" / "chat.css").read_text(encoding="utf-8")
    themes = (ROOT / "ui" / "themes.css").read_text(encoding="utf-8")
    root = chat[chat.index(":root {"):chat.index("}", chat.index(":root {"))]
    needed = {t for t in re.findall(r"(--[\w-]+):", root)
              if not t.startswith(("--font", "--radius", "--cyan", "--gray", "--hex-img", "--pod-img"))}   # aliases, art, shape
    for t in THEMES[1:]:
        block = themes[themes.index(f':root[data-theme="{t}"] {{'):]
        block = block[:block.index("\n}")]
        missing = sorted(x for x in needed if f"{x}:" not in block)
        assert not missing, (t, missing)
        assert "color-scheme:" in block


def test_the_page_loads_the_themes_and_light_dark_is_gone():
    html = (ROOT / "ui" / "chat.html").read_text(encoding="utf-8")
    assert '<html lang="en" data-theme="circuit">' in html
    assert '<link rel="stylesheet" href="/themes.css?v=__THEMES_VERSION__">' in html
    assert 'id="themeTiles"' in html and 'id="themeSelect"' not in html
    assert 'class="fx-oil"' in html
    css = (ROOT / "ui" / "chat.css").read_text(encoding="utf-8")
    assert 'data-theme="light"' not in css
    js = (ROOT / "ui" / "chat.js").read_text(encoding="utf-8")
    for t in THEMES:
        assert f"id: '{t}'" in js
    assert "fetch('/api/ui/settings'" in js


def test_the_other_pages_follow_the_theme():
    for page in ("health.html", "memory.html"):
        src = (ROOT / "ui" / page).read_text(encoding="utf-8")
        for t in THEMES:
            assert f"html[data-theme={t}]" in src, (page, t)
        assert "localStorage.getItem('lucy.theme')" in src


def test_motion_stops_when_the_system_asks():
    themes = (ROOT / "ui" / "themes.css").read_text(encoding="utf-8")
    block = themes[themes.index("@media (prefers-reduced-motion: reduce)"):]
    assert ".fx-oil span" in block and "animation: none" in block


def test_routes(monkeypatch, tmp_path):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    from lucy import paths
    from lucy.server import api
    monkeypatch.setattr(paths, "RUNTIME", tmp_path)
    c = TestClient(api.app)
    h = {"X-API-Key": api.DEV_API_KEY}
    assert c.get("/api/ui/settings", headers=h).json() == {"theme": "circuit"}
    assert c.post("/api/ui/settings", headers=h, json={"theme": "glass"}).json() == {"theme": "glass"}
    assert c.get("/api/ui/settings", headers=h).json() == {"theme": "glass"}
    assert c.post("/api/ui/settings", headers=h, json={"theme": "bogus"}).status_code == 400
    css = c.get("/themes.css")
    assert css.status_code == 200 and ':root[data-theme="oilslick"]' in css.text


# -- V6 A1: Oilslick looks like oil on dark water (thin-film texture, not blurred rainbow blobs) --------------------
def _oil_block(css: str) -> str:
    start = css.index(':root[data-theme="oilslick"] {')
    return css[start:css.index("/* the name catches the light like the oil does */")]


def test_oilslick_uses_the_thin_film_texture_and_no_blur():
    import base64
    import io
    css = (ROOT / "ui" / "themes.css").read_text(encoding="utf-8")
    block = _oil_block(css)
    m = re.search(r"--oil-img: url\(data:image/jpeg;base64,([A-Za-z0-9+/=]+)\);", block)
    assert m, "the oil texture token is missing"
    raw = base64.b64decode(m.group(1))
    assert 10_000 < len(raw) < 80_000                                  # small enough to sit in themes.css
    assert "background-image: var(--oil-img)" in block
    assert "blur(" not in block and "hue-rotate" not in block          # no fake rainbow, no costly filter
    assert "mix-blend-mode: screen" in block                          # black water lets the page through
    PIL = pytest.importorskip("PIL")
    from PIL import Image
    with Image.open(io.BytesIO(raw)) as im:
        assert im.format == "JPEG" and im.size[0] == im.size[1] >= 512
        px = im.convert("RGB")
        w = im.size[0]
        dark = sum(1 for x in range(0, w, 8) for y in range(0, w, 8) if max(px.getpixel((x, y))) < 20)
        assert dark / ((w // 8) ** 2) > 0.4, "most of it should be black water"
        # seamless: the left and right edges (and top and bottom) continue into each other
        def step(x0, x1):
            return sum(abs(a - b) for y in range(0, w, 4) for a, b in zip(px.getpixel((x0, y)), px.getpixel((x1, y))))
        edge, inner = step(0, w - 1), step(w // 2, w // 2 - 1)
        assert edge < inner * 6 + 3000, (edge, inner)          # a broken tile measures ~10x more


def test_the_oil_texture_tool_makes_a_seamless_tile():
    pytest.importorskip("numpy")
    pytest.importorskip("PIL")
    import importlib.util
    import io
    from PIL import Image
    spec = importlib.util.spec_from_file_location("gen_oil", ROOT / "tools" / "gen_oil_texture.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    with Image.open(io.BytesIO(mod.texture_jpeg(n=128))) as im:
        assert im.size == (128, 128)
    assert mod.css_line(b"\xff\xd8x").startswith("--oil-img: url(data:image/jpeg;base64,")


def test_oilslick_keeps_the_oil_in_the_corners_and_the_middle_calm():
    """Like Circuit: the slicks gather in the four corners (a mask), and step back once a chat is open."""
    css = (ROOT / "ui" / "themes.css").read_text(encoding="utf-8")
    layer = css[css.index(':root[data-theme="oilslick"] .fx-oil {'):]
    layer = layer[:layer.index("}")]
    for corner in ("0% 0%", "100% 0%", "0% 100%", "100% 100%"):
        assert f"at {corner}, #000" in layer, corner
    assert layer.count("radial-gradient(") == 8                            # -webkit- and standard, 4 corners each
    assert ':root[data-theme="oilslick"] .chat-stage:not(.is-empty) .fx-oil { opacity: 0.55; }' in css


SHEEN_BUTTONS = ("#newSessionBtn", ".new-session-btn", ".input-area button#sendButton", ".settings-action-btn",
                 ".token-modal-save", ".approval-btn.ok")


def test_oilslick_coloured_buttons_shimmer_and_stop_for_reduced_motion():
    css = (ROOT / "ui" / "themes.css").read_text(encoding="utf-8")
    rule = css[css.index("/* V6 A1: the coloured buttons"):css.index("@keyframes oilSheen")]
    for sel in SHEEN_BUTTONS:
        assert f':root[data-theme="oilslick"] {sel},' in rule or f':root[data-theme="oilslick"] {sel} {{' in rule, sel
    assert "animation: oilSheen" in rule and "background-size: 260% 100%" in rule
    still = css[css.index("@media (prefers-reduced-motion: reduce)"):]
    for sel in SHEEN_BUTTONS:
        assert f':root[data-theme="oilslick"] {sel}' in still, sel
    # chat.css styles the New Session button by its id: a class-only rule would lose (the first try did)
    chat = (ROOT / "ui" / "chat.css").read_text(encoding="utf-8")
    assert "#newSessionBtn," in chat and ':root[data-theme="oilslick"] #newSessionBtn,' in rule
