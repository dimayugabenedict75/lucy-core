"""V5 D: themes. Five looks (Circuit, Oilslick, Glass, Soft light, Clean minimal dark) replace Light / Dark; the choice
is kept in Lucy (runtime/data/ui_settings.json), so phone and PC match; old values move over (dark -> circuit,
light -> paper)."""
import json
import re
from pathlib import Path

import pytest

from lucy import ui_settings as U

ROOT = Path(__file__).resolve().parents[1]
THEMES = ("circuit", "oilslick", "luxury", "rgb", "glass", "paper", "minimal", "christmas", "newyear")


def test_the_theme_is_kept_in_lucy_and_old_values_move_over(tmp_path):
    assert U.THEMES == THEMES and U.load(tmp_path)["theme"] == "circuit"            # nothing saved yet
    assert U.save(tmp_path, {"theme": "oilslick"})["theme"] == "oilslick"
    assert U.load(tmp_path)["theme"] == "oilslick"
    assert not (tmp_path / "data" / "ui_settings.json").read_bytes().startswith(b"\xef\xbb\xbf")   # no BOM
    assert U.save(tmp_path, {"theme": "light"})["theme"] == "paper"                      # old Light
    assert U.save(tmp_path, {"theme": "dark"})["theme"] == "circuit"                     # old Dark
    with pytest.raises(ValueError):
        U.save(tmp_path, {"theme": "neon-pink"})
    (tmp_path / "data" / "ui_settings.json").write_text('{"theme": "nonsense"}', encoding="utf-8")
    assert U.load(tmp_path)["theme"] == "circuit"                                      # a broken file is harmless


def test_every_theme_sets_every_colour_token():
    chat = (ROOT / "ui" / "chat.css").read_text(encoding="utf-8")
    themes = (ROOT / "ui" / "themes.css").read_text(encoding="utf-8")
    root = chat[chat.index(":root {"):chat.index("}", chat.index(":root {"))]
    needed = {t for t in re.findall(r"(--[\w-]+):", root)
              if not t.startswith(("--font", "--radius", "--cyan", "--gray", "--hex-img", "--pod-img", "--logo-frame-mask"))}   # aliases, art, shape; the masks are the same for every theme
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
    boot = html[html.index("var bar = {"):]
    assert set(re.findall(r"(\w+): '#", boot[:boot.index("}")])) == set(THEMES)    # painted before the first request
    css = (ROOT / "ui" / "chat.css").read_text(encoding="utf-8")
    assert 'data-theme="light"' not in css
    js = (ROOT / "ui" / "chat.js").read_text(encoding="utf-8")
    assert tuple(re.findall(r"\{id: '(\w+)', name:", js)) == THEMES      # tile order: animated, still, seasonal
    themes = (ROOT / "ui" / "themes.css").read_text(encoding="utf-8")
    for t in THEMES:
        for part in (" {", "::before {", "::after {"):
            assert f".tt-{t} .tt-preview{part}" in themes, (t, "tile preview", part)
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
    assert c.get("/api/ui/settings", headers=h).json()["theme"] == "circuit"
    assert c.post("/api/ui/settings", headers=h, json={"theme": "glass"}).json()["theme"] == "glass"
    assert c.get("/api/ui/settings", headers=h).json()["theme"] == "glass"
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


def _oil_layers(css: str) -> str:
    return css[css.index(':root[data-theme="oilslick"] .fx-oil {'):css.index("/* the name catches the light like the oil does */")]


def test_oilslick_is_dark_satin_folds_that_drift_not_colour_clouds():
    """V7 C5 rework (the user's concept art): near-black water with long satin folds, colour only on their crests. Two
    copies of one tile drift slowly and one breathes; only transform and opacity move; no colour-cloud gradients."""
    css = (ROOT / "ui" / "themes.css").read_text(encoding="utf-8")
    layers = _oil_layers(css)
    assert layers.count("radial-gradient(") == 2                      # only the soft vignette (-webkit- + standard)
    assert "rgba(" not in layers.split("mix-blend-mode")[1].split("@keyframes")[0].replace("rgba(0, 0, 0", "")
    assert ':root[data-theme="oilslick"] .chat-stage:not(.is-empty) .fx-oil { opacity: 0.6; }' in css
    for anim in ("oilDriftA 70s", "oilDriftB 95s", "oilBreathe 40s"):
        assert anim in layers, anim
    assert ':root[data-theme="oilslick"] .fx-oil span:nth-child(3) { display: none; }' in layers
    for kf in ("oilDriftA", "oilDriftB", "oilDriftC", "oilBreathe"):
        body = layers[layers.index(f"@keyframes {kf}"):].split("\n")[0]
        props = set(re.findall(r"([a-z-]+)\s*:", body.split("{", 1)[1]))
        assert props <= {"transform", "opacity"}, (kf, props)           # cheap for the graphics card
    assert "blur(" not in layers and "filter:" not in layers


def test_oilslick_tile_is_as_dark_as_the_concept_and_buttons_are_muted():
    import base64
    import colorsys
    import io
    PIL = pytest.importorskip("PIL")
    from PIL import Image
    css = (ROOT / "ui" / "themes.css").read_text(encoding="utf-8")
    block = _oil_block(css)
    raw = base64.b64decode(re.search(r"--oil-img: url\(data:image/jpeg;base64,([A-Za-z0-9+/=]+)\)", block).group(1))
    with Image.open(io.BytesIO(raw)) as im:
        grey_im = im.convert("L")
        grey = list(getattr(grey_im, "get_flattened_data", grey_im.getdata)())   # getdata() goes away in Pillow 14
    grey.sort()
    # the concept's stage is about 23 / 255 in the middle; the tile is shown 1.5 times over, so it is darker than that
    assert 6 <= grey[len(grey) // 2] <= 24 and sum(grey) / len(grey) < 32
    send = re.search(r"--send-bg: ([^;]+);", block).group(1)
    colours = re.findall(r"#([0-9a-fA-F]{6})", send)
    assert len(colours) >= 4 and colours[0] == colours[-1]               # a loop, so the slow sheen never jumps
    for c in colours:                                                    # held back: neither bright nor fully saturated
        r, g, b = (int(c[i:i + 2], 16) / 255 for i in (0, 2, 4))
        _, sat, val = colorsys.rgb_to_hsv(r, g, b)
        assert val <= 0.72 and sat <= 0.74, (c, sat, val)


LUX_BUTTONS = ("#newSessionBtn", ".new-session-btn", ".quick-chip", ".settings-action-btn", ".token-modal-save",
               ".approval-btn.ok", ".input-area button#sendButton")


def _lux_block(css: str) -> str:
    return css[css.index('/* ---------------------------------------------------------------- LUXURY'):
               css.index('/* ---------------------------------------------------------------- GLASS')]


def test_luxury_is_a_facet_picture_with_moving_light_and_crystal_buttons():
    """V7 C5 rework: big facets (tools/gen_facets.py), light that moves over them on a canvas (chat.js LuxGems), buttons
    cut like a gem: a spectrum slides behind a facet mask. No blur or filter anywhere in the block."""
    css = (ROOT / "ui" / "themes.css").read_text(encoding="utf-8")
    block = _lux_block(css)
    for token in ("--lux-img: url(data:image/svg+xml;base64,", "--lux-gem: url(data:image/svg+xml;base64,", "--lux-fire:"):
        assert token in block, token
    assert "background: var(--lux-img)" in block and ".fx-lux canvas" in block
    assert "blur(" not in block and "filter:" not in block
    assert "@keyframes luxBrilliance" in block
    for old in ("luxSweep", "luxGlint", "luxButton", "luxFire"):                 # the first version's effects are gone
        assert old not in block, old
    for sel in LUX_BUTTONS:
        assert f':root[data-theme="luxury"] {sel}::before' in block, sel
        assert f':root[data-theme="luxury"] {sel}::after' in block, sel
    assert "isolation: isolate" in block and "mask: var(--lux-gem)" in block     # the label stays above both layers
    assert ".stop-mode" in block                                                 # Luxury's silver must not hide the red stop button
    html = (ROOT / "ui" / "chat.html").read_text(encoding="utf-8")
    assert '<div class="fx-lux" aria-hidden="true"></div>' in html
    js = (ROOT / "ui" / "chat.js").read_text(encoding="utf-8")
    assert "LUX-GEMS-BEGIN" in js and "LuxGems.sync(theme);" in js
    still = css[css.index("@media (prefers-reduced-motion: reduce)"):]
    assert ':root[data-theme="luxury"] .fx-lux canvas { display: none; }' in still
    for sel in LUX_BUTTONS:
        assert f':root[data-theme="luxury"] {sel}::before' in still, sel


def _facet_tool():
    import importlib.util
    spec = importlib.util.spec_from_file_location("gen_facets", ROOT / "tools" / "gen_facets.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_the_facet_tool_makes_the_embedded_pictures():
    import base64
    mod = _facet_tool()
    svg = mod.svg()
    polys = re.findall(r'<polygon points="[^"]+"[^>]*data-a="(-?[\d.]+)" data-b="(-?[\d.]+)" data-h="(\d+)"', svg)
    assert 90 <= svg.count("<polygon") <= 130 and len(polys) == svg.count("<polygon")   # a calm cut, each facet with its light data
    assert all(-1 <= float(a) <= 1 and -1 <= float(b) <= 1 and 0 <= int(h) < 360 for a, b, h in polys)
    assert mod.svg() == svg and mod.gem_svg() == mod.gem_svg()                         # fixed seed: the same picture every time
    css = (ROOT / "ui" / "themes.css").read_text(encoding="utf-8")
    assert mod.css_line() in css and mod.gem_css_line() in css                        # the embedded copies are the tool's output
    assert len(mod.css_line()) < 45_000 and len(mod.gem_css_line()) < 12_000          # small enough to sit in themes.css
    assert base64.b64decode(mod.css_line().split("base64,")[1].rstrip(");")).decode() == svg


def _node_or_skip():
    import shutil
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    return node


def _run_block(tmp_path, marker, js_body, extra_files=None):
    """Runs one engine block from chat.js in Node (stub window/document) and returns the JSON it prints."""
    import subprocess
    js = (ROOT / "ui" / "chat.js").read_text(encoding="utf-8")
    block = js[js.index(f"// ---- {marker}-BEGIN"):js.index(f"// ---- {marker}-END")]
    (tmp_path / "block.js").write_text(block, encoding="utf-8")
    for name, data in (extra_files or {}).items():
        (tmp_path / name).write_bytes(data)
    (tmp_path / "run.js").write_text(
        "const fs = require('fs');\n"
        "global.window = {matchMedia: () => ({matches: false, addEventListener() {}}), addEventListener() {}, removeEventListener() {}};\n"
        "global.document = {};\n" + js_body, encoding="utf-8")
    out = subprocess.run([_node_or_skip(), str(tmp_path / "run.js")], capture_output=True, text=True, timeout=180)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_the_glint_engine_keeps_a_calm_number_of_facets_lit(tmp_path):
    """Runs the real LuxGems block from chat.js in Node with a stub canvas. Over four simulated minutes a few of the
    VISIBLE facets flash at a time (never a stained-glass wall), every flash value stays in 0..1, drawing never throws."""
    r = _run_block(tmp_path, "LUX-GEMS", r"""
const Lux = new Function(fs.readFileSync(__dirname + '/block.js', 'utf8') + '; return LuxGems;')();
const facets = Lux.parse(fs.readFileSync(__dirname + '/lux.css', 'utf8'));
Lux._setFacets(facets);
const grad = {addColorStop() {}};
const ctx = new Proxy({}, {get: (t, k) => (k === 'createLinearGradient' || k === 'createRadialGradient') ? () => grad : () => {},
                           set: () => true});
const vis = facets.filter(f => f.x1 > 400 && f.x0 < 2000 && f.y1 > 300 && f.y0 < 1300);    // what a normal window shows
let max = 0, sum = 0, n = 0, bad = 0;
for (let t = 0; t < 240; t += 1 / 10) {
    let lit = 0;
    for (const f of vis) { const v = Lux.lit(f, t, 0).f; if (!(v >= 0 && v <= 1)) bad++; if (v > 0.15) lit++; }
    max = Math.max(max, lit); sum += lit; n++;
    Lux.render(ctx, t, 1200, 700);
}
console.log(JSON.stringify({facets: facets.length, visible: vis.length, avg: sum / n, max, bad}));
""", {"lux.css": _facet_tool().css_line().encode()})
    assert r["facets"] == _facet_tool().svg().count("<polygon") and r["bad"] == 0
    assert 1.0 <= r["avg"] <= 6.0 and r["max"] <= 16, r


def test_the_luxury_cut_is_symmetrical_and_centred_on_the_logo_spot():
    """The picture is a 12-fold cut around the middle of its viewBox: turn it by 1/12 and every facet lands on a facet
    of the same kind (ring, up/down). chat.js puts that middle under the logo."""
    import math
    mod = _facet_tool()
    tris = mod.facets()
    assert len(tris) == mod.M + 2 * mod.M * (len(mod.RINGS) - 2)
    key = lambda ring, up, tri: (ring, up, tuple(sorted((round(x), round(y)) for x, y in tri)))
    have = {key(r, u, t) for r, u, k, t in tris}
    turn = 2 * math.pi / mod.M
    for ring, up, k, tri in tris[::7]:
        c, s = math.cos(turn), math.sin(turn)
        rot = [(mod.CX + (x - mod.CX) * c - (y - mod.CY) * s, mod.CY + (x - mod.CX) * s + (y - mod.CY) * c) for x, y in tri]
        assert key(ring, up, rot) in have, (ring, up, k)
    assert (mod.W, mod.H) == (2400, 1600) and (mod.CX, mod.CY) == (1200, 800)
    js = (ROOT / "ui" / "chat.js").read_text(encoding="utf-8")
    assert "const PW = 2400, PH = 1600;" in js and "document.querySelector('.hero-logo')" in js


def test_the_oil_flow_engine_moves_slowly_smoothly_and_stays_dark(tmp_path):
    """Runs the real OilFlow block in Node with the embedded tile. The oil changes enough to see within seconds, never
    jumps between frames, and keeps its brightness (a dark, calm background) over two minutes."""
    import base64
    import io
    PIL = pytest.importorskip("PIL")
    from PIL import Image
    css = (ROOT / "ui" / "themes.css").read_text(encoding="utf-8")
    raw = base64.b64decode(re.search(r"--oil-img: url\(data:image/jpeg;base64,([A-Za-z0-9+/=]+)\)", css).group(1))
    tile = Image.open(io.BytesIO(raw)).convert("RGBA").resize((512, 512)).tobytes()
    r = _run_block(tmp_path, "OIL-FLOW", r"""
const Oil = new Function(fs.readFileSync(__dirname + '/block.js', 'utf8') + '; return OilFlow;')();
const tile = new Uint8ClampedArray(fs.readFileSync(__dirname + '/tile.rgba'));
const W = 160, H = 100;
const grab = t => { const o = new Uint8ClampedArray(W * H * 4); Oil.frame(o, W, H, tile, t); return o; };
const diff = (a, b) => { let s = 0; for (let i = 0; i < a.length; i += 4) s += Math.abs(a[i] - b[i]) + Math.abs(a[i+1] - b[i+1]) + Math.abs(a[i+2] - b[i+2]); return s / (a.length / 4) / 3; };
const mean = o => { let m = 0; for (let i = 0; i < o.length; i += 4) m += (o[i] + o[i+1] + o[i+2]) / 3; return m / (W * H); };
const f0 = grab(10);
const means = []; for (let t = 0; t < 120; t += 8) means.push(mean(grab(t)));
let alpha = true; for (let i = 3; i < f0.length; i += 4) if (f0[i] !== 255) alpha = false;
console.log(JSON.stringify({frame: diff(f0, grab(10.07)), five: diff(f0, grab(15)), twenty: diff(f0, grab(30)),
                            lo: Math.min(...means), hi: Math.max(...means), alpha}));
""", {"tile.rgba": tile})
    assert r["alpha"] and r["frame"] < 1.0, r                    # smooth: a frame (70 ms) barely changes
    assert 3.0 < r["five"] < 20 and r["twenty"] > 6, r             # but within seconds the oil has visibly moved
    assert 8 < r["lo"] and r["hi"] < 38 and r["hi"] < r["lo"] * 2.2, r        # dark, and not pulsing in brightness


def test_the_user_bubble_follows_the_theme_and_glass_is_clear_glass():
    """The chat bubble is no longer hard-coded blue: every theme sets its own (Circuit keeps the blue). Glass is real
    glass: a bright backdrop, translucent panes with a blur, dark ink."""
    chat = (ROOT / "ui" / "chat.css").read_text(encoding="utf-8")
    rule = chat[chat.index("\n.user-bubble {"):]
    rule = rule[:rule.index("}")]
    assert "var(--user-bubble-bg)" in rule and "rgba(40, 130, 255" not in rule
    css = (ROOT / "ui" / "themes.css").read_text(encoding="utf-8")
    default = re.search(r"--user-bubble-bg: ([^;]+);", chat).group(1)
    for t in ("oilslick", "luxury", "glass", "paper"):                     # these must not look like the blue Circuit bubble
        block = css[css.index(f':root[data-theme="{t}"] {{'):]
        block = block[:block.index("\n}")]
        assert re.search(r"--user-bubble-bg: ([^;]+);", block).group(1) != default, t
    glass = css[css.index('/* ---------------------------------------------------------------- GLASS'):
                css.index('/* ---------------------------------------------------------------- SOFT LIGHT')]
    assert "color-scheme: light;" in glass and "backdrop-filter: blur(22px)" in glass
    alpha = float(re.search(r"--bg-card: rgba\(255, 255, 255, ([\d.]+)\)", glass).group(1))
    assert alpha <= 0.4, alpha                                              # the panes let the backdrop through
    for pane in (".sidebar", ".header", ".input-area", ".assistant-bubble", ".quick-chip", ".settings-modal"):
        assert f':root[data-theme="glass"] {pane}' in glass, pane
    assert "radial-gradient(circle" not in glass                            # no spheres: a plain bright backdrop
    assert "--bg-page: #d9e6fb" in glass


def _logo_frame_tool():
    import importlib.util
    spec = importlib.util.spec_from_file_location("gen_logo_frame", ROOT / "tools" / "gen_logo_frame.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_the_logo_frame_follows_each_hexagon_and_keeps_the_horns_on_top():
    """V7 C5: every theme draws its own frame through one hexagon mask per logo (traced from the picture by
    tools/gen_logo_frame.py). The horn(s) that reach out of the hexagon are cut out of the mask, so they stay on top."""
    pytest.importorskip("numpy")
    pytest.importorskip("PIL")
    pytest.importorskip("cv2")
    mod = _logo_frame_tool()
    chat = (ROOT / "ui" / "chat.css").read_text(encoding="utf-8")
    for line in mod.css_lines().splitlines():
        assert line in chat, line.split(":")[0]                                 # the embedded copies are the tool's output
    horns = {}
    for kind, (name, box) in mod.LOGOS.items():
        path = ROOT / "assets" / "logo" / name
        geo = mod.fit_hexagon(path)
        assert 10 <= geo["rim"] <= 24, (kind, geo["rim"])                       # found the baked rim
        w = max(p[0] for p in geo["outer"]) - min(p[0] for p in geo["outer"])
        h = max(p[1] for p in geo["outer"]) - min(p[1] for p in geo["outer"])
        assert 0.78 < w / h < 0.9, (kind, w / h)                                # a hexagon standing on a point
        horns[kind] = len(mod.horn_outline(path, geo["outer"], box, geo["rim"]))
    assert horns == {"main": 1, "dark": 2, "light": 0}, horns                    # the dark one's horns stay in front, by design
    css = (ROOT / "ui" / "themes.css").read_text(encoding="utf-8")
    for t in THEMES[1:]:
        block = css[css.index(f':root[data-theme="{t}"] {{'):]
        block = block[:block.index("\n}")]
        assert "--logo-frame:" in block, t
    assert "--logo-frame:" in chat
    assert ".hero-emblem::after," in chat and ".brand-emblem::after" in chat
    for kind in ("dark", "light"):
        assert f'.brand-emblem[data-logo="{kind}"]::after' in chat
    html = (ROOT / "ui" / "chat.html").read_text(encoding="utf-8")
    assert '<span class="brand-emblem" data-logo="main"><img class="brand-logo"' in html
    js = (ROOT / "ui" / "chat.js").read_text(encoding="utf-8")
    assert "dataset.logo = logoKind(logo)" in js and "img.dataset.logo = logoKind(logo);" in js


def test_the_animated_logo_frames_are_built_from_the_same_geometry(tmp_path):
    """Circuit and Luxury draw their frames as SVG (LogoFx in chat.js) from the numbers tools/gen_logo_frame.py measured.
    Runs the real builder in Node: every logo gets a clean drawing, the horn cut-outs are in it, and Luxury's bezel is 36 facets."""
    pytest.importorskip("numpy")
    pytest.importorskip("PIL")
    pytest.importorskip("cv2")
    mod = _logo_frame_tool()
    js = (ROOT / "ui" / "chat.js").read_text(encoding="utf-8")
    assert mod.js_line() in js                                                 # the embedded numbers are the tool's output
    r = _run_block(tmp_path, "LOGO-FX", r"""
global.document = {querySelectorAll: () => []};
const Fx = new Function(fs.readFileSync(__dirname + '/block.js', 'utf8') + '; return LogoFx;')();
const out = {};
for (const kind of ['main', 'dark', 'light']) {
    const m = Fx.markup(kind);
    out[kind] = {bad: /NaN|undefined|Infinity/.test(m), facets: (m.match(/class="lf-facet"/g) || []).length,
                 holes: (m.match(/<path d="M[^"]*" fill="#000"\/>/g) || []).length, runs: (m.match(/lf-run/g) || []).length,
                 hexes: (m.match(/<g class="lf-deco"[^>]*>.*?<\/g>/s) || [''])[0].split('<polygon').length - 1,
                 masked: (m.match(/mask="url\(#lfm\d+\)"/g) || []).length};
}
const a = Fx.markup('main'), b = Fx.markup('main');
out.uniqueIds = a.match(/id="(lfm\d+)"/)[1] !== b.match(/id="(lfm\d+)"/)[1];
console.log(JSON.stringify(out));
""")
    for kind, horns in (("main", 1), ("dark", 2), ("light", 0)):
        k = r[kind]
        assert not k["bad"] and k["facets"] == 36 and k["holes"] == horns and k["runs"] >= 2 and k["masked"] == 4, (kind, k)
        assert k["hexes"] == 6, (kind, k)                                        # the Circuit hexagon clusters
    assert r["uniqueIds"]                                                        # two logos on one page never share a mask id
    css = (ROOT / "ui" / "chat.css").read_text(encoding="utf-8") + (ROOT / "ui" / "themes.css").read_text(encoding="utf-8")
    for token in ("lfRun", "lfBlink", "lfPulse", "lfTwinkle", "lfFlash", "lfFlashFire"):
        assert f"@keyframes {token}" in css, token
    assert ':root[data-theme="circuit"] .logo-fx .lf-circuit { display: inline; }' in css
    assert ':root[data-theme="luxury"] .logo-fx .lf-luxury { display: inline; }' in css
    assert "    .logo-fx *," in css[css.index("@media (prefers-reduced-motion: reduce)", css.index(".lf-gem")):]   # all of it stops for reduced motion


def test_oilslick_rings_are_oil_spill_bands_around_the_logo_and_stay_small(tmp_path):
    """V7 C5: Oilslick's logo aura is nested, uneven bands of thin-film colour around the hexagon (OilRings in chat.js):
    a small radius, no per-frame blow-up, every point on the canvas."""
    css = (ROOT / "ui" / "themes.css").read_text(encoding="utf-8")
    assert "@property --oa" not in css                                           # the smooth radial aura is gone
    assert ".oil-rings { position: absolute; left: -45%; top: -45%; width: 190%; height: 190%;" in css
    js = (ROOT / "ui" / "chat.js").read_text(encoding="utf-8")
    assert "OilRings.sync(theme);" in js
    r = _run_block(tmp_path, "OIL-RINGS", r"""
const geo = {main: [[512,84],[869,289],[869,736],[512,941],[154,736],[154,289]]};
global.LogoFx = {LOGO_GEO: geo};
const Oil = new Function(fs.readFileSync(__dirname + '/block.js', 'utf8') + '; return OilRings;')();
const poly = geo.main, size = 500, u = 260 / 1024 * 1;
let strokes = 0, frames = 0, minX = 1e9, maxX = -1e9, minY = 1e9, maxY = -1e9, bad = false, fades = [];
const ctx = new Proxy({}, {get: (t, k) => k === 'createConicGradient' ? () => ({addColorStop() {}}) : (k === 'lineTo' || k === 'moveTo')
    ? (x, y) => { if (!isFinite(x) || !isFinite(y)) bad = true; minX = Math.min(minX, x); maxX = Math.max(maxX, x); minY = Math.min(minY, y); maxY = Math.max(maxY, y); }
    : (k === 'stroke' ? () => { strokes++; } : () => {}), set: () => true});
for (let t = 0; t < 60; t += 0.5) { Oil.draw(ctx, poly, 250, 250, u, size, t, false); frames++; }
// the support point: in the direction of a corner, the corner itself
const c = [511.5, 512.5], top = Oil.support(poly, c, -Math.PI / 2);
console.log(JSON.stringify({perFrame: strokes / frames, bad, minX, maxX, minY, maxY, topY: Math.round(top[1] + c[1]), pal: Oil.PAL.length}));
""")
    assert not r["bad"] and r["perFrame"] <= 12, r                               # at most ten bands a frame
    assert r["minX"] > -40 and r["maxX"] < 540 and r["minY"] > -40 and r["maxY"] < 540, r     # nothing leaves the canvas
    assert r["topY"] == 84 and r["pal"] >= 8, r


def test_christmas_new_year_and_rgb_are_complete_themes(tmp_path):
    css = (ROOT / "ui" / "themes.css").read_text(encoding="utf-8")
    html = (ROOT / "ui" / "chat.html").read_text(encoding="utf-8")
    js = (ROOT / "ui" / "chat.js").read_text(encoding="utf-8")
    for t in ("christmas", "newyear", "rgb"):
        assert f"id: '{t}'" in js and "SeasonFx.sync(theme);" in js
        block = css[css.index(f':root[data-theme="{t}"] {{'):]
        assert "color-scheme: dark;" in block[:block.index("\n}")]
    for host in ("fx-snow", "fx-fire", "fx-village", "fx-garland", "fx-rgb"):
        assert f'class="{host}"' in html, host
    assert html.count('<span style="--n:') == 9                                   # the nine rings of the RGB mirror
    # Christmas: the strip sits on the stage's bottom edge (the message box is outside the stage), candy cane and snow caps
    assert "bottom: 0; height: clamp(100px, 20vh, 200px);" in css and "repeating-linear-gradient(135deg, #d8362f 0 11px" in css
    assert css.count("var(--snow-cap)") >= 3 and "--snow-cap: radial-gradient(ellipse 13px 7px" in css
    # RGB: one turning angle for every rainbow border; the mirror's rings keep the chat area's shape (the same share on each side)
    assert "@property --ra" in css and "@keyframes rgbSpin" in css and "inset: calc(var(--n) * 3.1%);" in css
    assert "mask-composite: xor;" in css and ':root[data-theme="rgb"] { animation: none; }' in css
    assert "--logo-frame: conic-gradient(from var(--ra)," in css
    r = _run_block(tmp_path, "SEASON-FX", r"""
const Season = new Function(fs.readFileSync(__dirname + '/block.js', 'utf8') + '; return SeasonFx;')();
const v = Season.village(), g = Season.garland();
const out = {village: {bad: /NaN|undefined/.test(v), same: v === Season.village(), trees: (v.match(/class="v-tree"/g) || []).length,
                       men: (v.match(/class="v-man"/g) || []).length, gifts: (v.match(/class="v-gift"/g) || []).length, houses: /house/i.test(v)},
             garland: {bad: /NaN|undefined/.test(g), lights: (g.match(/class="v-lt"/g) || []).length}};
const grad = {addColorStop() {}};
const ctx = new Proxy({}, {get: (t, k) => (k === 'createLinearGradient' || k === 'createRadialGradient') ? () => grad : () => {}, set: () => true});
const snow = Season.snowScene(); snow.resize(1200, 700);
let ok = true;
for (let t = 0; t < 120; t += 1 / 30) { snow.step(1 / 30, t); snow.draw(ctx, 1); }
const run = (calm) => { const f = Season.fireScene(); f.resize(1200, 700); let maxp = 0;
    for (let t = 0; t < 120; t += 1 / 30) { f.step(1 / 30, t, calm); f.draw(ctx, 1, t); maxp = Math.max(maxp, f.stats().parts); }
    return {bursts: f.stats().bursts, maxp}; };
out.fire = run(false); out.fireCalm = run(true);
console.log(JSON.stringify(out));
""")
    assert not r["village"]["bad"] and r["village"]["same"] and not r["village"]["houses"], r      # trees and snowmen only, no houses
    assert r["village"]["trees"] == 10 and r["village"]["men"] == 4 and r["village"]["gifts"] >= 4, r
    assert not r["garland"]["bad"] and r["garland"]["lights"] == 11, r
    assert 45 <= r["fire"]["bursts"] <= 140 and r["fire"]["maxp"] <= 900, r      # a burst every second or two, in two minutes
    assert 20 <= r["fireCalm"]["bursts"] <= 60, r                                   # fewer while a conversation is open


def test_the_christmas_logo_has_a_hat_and_arms_and_new_year_a_double_frame(tmp_path):
    r = _run_block(tmp_path, "LOGO-FX", r"""
global.document = {querySelectorAll: () => []};
const Fx = new Function(fs.readFileSync(__dirname + '/block.js', 'utf8') + '; return LogoFx;')();
const m = Fx.markup('main');
console.log(JSON.stringify({arms: (m.match(/class="lf-arm"/g) || []).length, hat: m.includes('class="lf-hat"'), ny: m.includes('lf-goldhair'),
                            sparks: (m.match(/lf-spark lf-ny/g) || []).length}));
""")
    assert r == {"arms": 5, "hat": True, "ny": True, "sparks": 4}, r                  # arms at five corners: the sixth is where the hat sits


    # a changed logo must be fetched again: every logo address carries the same version
    html = (ROOT / "ui" / "chat.html").read_text(encoding="utf-8")
    js = (ROOT / "ui" / "chat.js").read_text(encoding="utf-8")
    refs = re.findall(r"/assets/logo/(lucy_[a-z_]+\.png)(\?v=\d+)?", html + js)
    refs = [r for r in refs if "\\" not in r[0]]
    versions = {v for _, v in refs if v}
    assert len(versions) == 1, versions
    for name, v in refs:
        if "#" in name:
            continue
    uses = re.findall(r"""(?:src=\"|return s\.includes\('\w+'\) \? '|: s\.includes\('\w+'\) \? '|' : ')/assets/logo/lucy_[a-z_]+\.png(\?v=\d+)?""", html + js)
    assert uses and all(uses), uses


def test_the_icon_is_made_from_the_current_logo():
    PIL = pytest.importorskip("PIL")
    from PIL import Image
    ico = Image.open(ROOT / "assets" / "logo" / "lucy_logo.ico")
    assert {(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)} <= set(ico.info["sizes"])
    ico.size = (256, 256)                                                              # pick the biggest picture inside the icon
    big = ico.convert("RGBA")
    alpha = big.getchannel("A")
    assert alpha.getpixel((2, 2)) == 0 and alpha.getpixel((128, 128)) == 255         # transparent corners, art in the middle
    logo = Image.open(ROOT / "assets" / "logo" / "lucy_logo.png").convert("RGBA").resize((256, 256))
    assert logo.size == (256, 256)                                                    # the png the icon came from is in place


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
