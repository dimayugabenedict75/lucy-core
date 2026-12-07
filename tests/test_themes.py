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
