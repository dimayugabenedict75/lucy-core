"""V8 phase N: Settings with 5 tabs and sections (N1), Appearance that really changes the page (N2), the attachment tray (N3).

What runs here: the stored settings and their routes, that the early script / chat.js / chat.css / ui_settings.py agree on every value,
the markup of the tabs and sections, the vendored fonts and their licences, the safety rules of the hover-preview frame, and (with node and
jsdom) the real tab / section / appearance / tray code in tests/js/settings_ui.test.js.
What could not be run here: a real browser (the look of zoom, density, widths and the tile loops; the hover window itself; the phone layout).
"""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from lucy import ui_settings as U

ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / "ui"


def _read(p):
    return (ROOT / p).read_text(encoding="utf-8")


HTML, JS, CSS, THEMES_CSS = _read("ui/chat.html"), _read("ui/chat.js"), _read("ui/chat.css"), _read("ui/themes.css")


# ------------------------------------------------------------------------------------------ stored settings
def test_defaults_and_old_files_load(tmp_path):
    assert U.load(tmp_path) == U.DEFAULTS
    f = tmp_path / "data" / "ui_settings.json"
    f.parent.mkdir(parents=True)
    f.write_text(json.dumps({"theme": "glass"}), encoding="utf-8")              # a file from before V8: theme only
    d = U.load(tmp_path)
    assert d["theme"] == "glass" and d["font"] == "theme" and d["zoom"] == 100 and d["animations"] == "full"


@pytest.mark.parametrize("key,values", [("font", U.FONTS), ("font_size", U.FONT_SIZES), ("zoom", U.ZOOMS), ("density", U.DENSITIES),
                                        ("chat_width", U.CHAT_WIDTHS), ("animations", U.ANIMATIONS)])
def test_every_allowed_value_saves_and_survives_a_reload(tmp_path, key, values):
    for v in values:
        assert U.save(tmp_path, {key: v})[key] == v
        assert U.load(tmp_path)[key] == v


def test_a_zoom_can_arrive_as_text_and_bad_values_are_refused(tmp_path):
    assert U.save(tmp_path, {"zoom": "110"})["zoom"] == 110 and U.save(tmp_path, {"zoom": "125%"})["zoom"] == 125
    for key, bad in [("zoom", 99), ("zoom", "huge"), ("zoom", None), ("font", "comic-sans"), ("font", "<script>"), ("font_size", "tiny"),
                     ("density", "x"), ("chat_width", ""), ("animations", "disco"), ("theme", "neon"), ("colour", "red")]:
        with pytest.raises(ValueError):
            U.save(tmp_path, {key: bad})
    assert U.load(tmp_path)["zoom"] == 125                                       # nothing bad was stored


def test_a_damaged_value_in_the_file_falls_back_per_setting(tmp_path):
    f = tmp_path / "data" / "ui_settings.json"
    f.parent.mkdir(parents=True)
    f.write_text(json.dumps({"theme": "oilslick", "font": "nope", "zoom": 7, "density": "compact"}), encoding="utf-8")
    d = U.load(tmp_path)
    assert d["theme"] == "oilslick" and d["density"] == "compact" and d["font"] == "theme" and d["zoom"] == 100


def test_saving_one_setting_keeps_the_others_and_writes_no_bom(tmp_path):
    U.save(tmp_path, {"theme": "paper", "font": "ibm-plex-sans"})
    U.save(tmp_path, {"zoom": 90})
    d = U.load(tmp_path)
    assert (d["theme"], d["font"], d["zoom"]) == ("paper", "ibm-plex-sans", 90)
    assert not (tmp_path / "data" / "ui_settings.json").read_bytes().startswith(b"\xef\xbb\xbf")


def test_routes_round_trip_and_refuse_bad_values(tmp_path, monkeypatch):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from lucy import paths
    from lucy.server import api
    monkeypatch.setattr(paths, "RUNTIME", tmp_path)
    c = TestClient(api.app)
    h = {"X-API-Key": api.DEV_API_KEY}
    assert c.get("/api/ui/settings", headers=h).json() == U.DEFAULTS
    r = c.post("/api/ui/settings", headers=h, json={"font": "jetbrains-mono", "zoom": 110, "animations": "calm"})
    assert r.status_code == 200 and r.json()["font"] == "jetbrains-mono" and r.json()["zoom"] == 110
    assert c.get("/api/ui/settings", headers=h).json()["animations"] == "calm"
    for bad in ({"zoom": 500}, {"font": "x"}, {"unknown": 1}):
        assert c.post("/api/ui/settings", headers=h, json=bad).status_code == 400
    assert c.get("/api/ui/settings").status_code == 401


# ------------------------------------------------------------------------------------------ one list of values everywhere
def _js_appearance():
    block = JS[JS.index("const APPEARANCE = {"):JS.index("let appearanceNow")]
    out = {}
    for m in re.finditer(r"(\w+):\s+\{attr: '([\w-]+)',\s+select: '(\w+)',\s+def: '([\w-]+)',\s+all: \[([^\]]*)\]\}", block):
        out[m.group(1)] = {"attr": m.group(2), "select": m.group(3), "def": m.group(4), "all": re.findall(r"'([\w-]+)'", m.group(5))}
    return out


PY = {"font": U.FONTS, "font_size": U.FONT_SIZES, "zoom": [str(z) for z in U.ZOOMS], "density": U.DENSITIES,
      "chat_width": U.CHAT_WIDTHS, "animations": U.ANIMATIONS}


def test_chat_js_and_ui_settings_agree_on_every_value():
    js = _js_appearance()
    assert set(js) == set(PY)
    for key, vals in PY.items():
        assert js[key]["all"] == [str(v) for v in vals], key
        assert js[key]["def"] == str(U.DEFAULTS[key]), key
        assert f'id="{js[key]["select"]}"' in HTML, key                          # the select exists
        sel = HTML[HTML.index(f'id="{js[key]["select"]}"'):]
        sel = sel[:sel.index("</select>")]
        assert re.findall(r'value="([\w-]+)"', sel) == [str(v) for v in vals], key      # and offers exactly these
        assert 'selected>' in sel and re.search(r'value="%s" selected' % re.escape(str(U.DEFAULTS[key])), sel), key


def test_the_early_script_knows_the_same_values_without_the_defaults():
    m = re.search(r"var okv = \{(.*?)\};", HTML, re.S)
    got = {k: re.findall(r"'([\w-]+)'", v) for k, v in re.findall(r"(\w+): \[([^\]]*)\]", m.group(1))}
    for key, vals in PY.items():
        assert got[key] == [str(v) for v in vals if str(v) != str(U.DEFAULTS[key])], key
    attrs = dict(re.findall(r"(\w+): '(data-[\w-]+)'", re.search(r"var atr = \{(.*?)\};", HTML, re.S).group(1)))
    assert attrs == {k: v["attr"] for k, v in _js_appearance().items()}


def test_css_has_a_rule_for_every_non_default_value():
    for f in U.FONTS[1:]:
        assert re.search(r':root\[data-font="%s"\]\[data-theme\]\s*\{[^}]*--font-ui' % f, CSS), f      # beats the theme's own --font-ui
    for v in ("small", "large", "xlarge"):
        assert f':root[data-font-size="{v}"]' in CSS
    for z in (80, 90, 110, 125, 150):
        assert re.search(r':root\[data-zoom="%d"\]\s*\{\s*--ui-zoom:\s*%s' % (z, z / 100), CSS), z
    assert ":root[data-zoom] { zoom: var(--ui-zoom, 1); }" in CSS
    assert ':root[data-density="compact"]' in CSS and ':root[data-width="narrow"]' in CSS and ':root[data-width="wide"]' in CSS
    assert ':root[data-anim="off"] *' in CSS and "animation: none !important" in CSS and ':root[data-anim="calm"]' in CSS
    assert "--chat-fs" in CSS and "--font-scale" in CSS


def test_zoom_cannot_push_full_height_boxes_off_the_screen():
    # `zoom` scales viewport-unit heights too, so the page, the Settings window and the side panels divide by it
    assert CSS.count("/ var(--ui-zoom, 1)") >= 9
    assert re.search(r"height: calc\(100dvh / var\(--ui-zoom, 1\)\)", CSS)
    assert not re.search(r"(?<![/(] )height: 100dvh;", CSS.replace("height: 100%;\r\n    height: calc", ""))


# ------------------------------------------------------------------------------------------ fonts
def test_every_font_choice_is_vendored_with_its_licence():
    css = _read("ui/vendor/fonts/fonts.css")
    families = {"vt323": "VT323", "jetbrains-mono": "JetBrains Mono", "space-mono": "Space Mono", "orbitron": "Orbitron",
                "ibm-plex-sans": "IBM Plex Sans", "courier-prime": "Courier Prime"}
    assert set(families) == set(U.FONTS[1:])
    for key, fam in families.items():
        assert f"font-family: '{fam}'" in css, fam
        rule = re.search(r':root\[data-font="%s"\]\[data-theme\]\s*\{([^}]*)\}' % key, CSS).group(1)
        assert f"'{fam}'" in rule, key
        assert (UI / "vendor" / "fonts" / f"LICENSE-{key}.txt").is_file(), key
        assert "SIL OPEN FONT LICENSE" in (UI / "vendor" / "fonts" / f"LICENSE-{key}.txt").read_text(encoding="utf-8").upper()
    for name in re.findall(r"url\(\./([\w.-]+\.woff2)\)", css):
        assert (UI / "vendor" / "fonts" / name).is_file(), name
    assert "https://" not in css and "//cdn" not in css                           # nothing loads from another site
    tool = _read("tools/vendor_fonts.py")
    for pkg in ("vt323", "jetbrains-mono", "space-mono", "ibm-plex-sans", "courier-prime", "orbitron"):
        assert f"@fontsource/{pkg}@5.3.0" in tool                                # the tool can rebuild them, pinned


def test_the_font_files_are_served(tmp_path):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from lucy.server import api
    c = TestClient(api.app)
    r = c.get("/vendor/fonts/fonts.css")
    assert r.status_code == 200 and "JetBrains Mono" in r.text and "VT323" in r.text
    assert c.get("/vendor/fonts/vt323-latin-400-normal.woff2").status_code == 200
    assert c.get("/vendor/fonts/ibm-plex-sans-latin-600-normal.woff2").status_code == 200
    assert c.get("/vendor/fonts/LICENSE-vt323.txt").status_code == 404           # licences ship with the files, they are not served


# ------------------------------------------------------------------------------------------ N1 markup
def test_five_tabs_with_the_planned_sections():
    tabs = re.findall(r'<button class="settings-tab-btn[^"]*" data-tab="(\w+)" data-click="switchSettingsTab" data-arg="(\w+)">(\w+)</button>', HTML)
    assert [(a, c) for a, b, c in tabs] == [("general", "General"), ("core", "Core"), ("abilities", "Abilities"), ("safety", "Safety"), ("overview", "Overview")]
    assert all(a == b for a, b, _ in tabs)
    for tab, sections in {"general": ["appearance", "language", "devices", "phone", "chats"], "core": ["model", "persona", "awareness", "thoughts", "tasks"],
                          "abilities": ["skills", "connectors", "evolve"]}.items():
        i = HTML.index(f'id="panel-{tab}"')
        end = min(x for x in (HTML.find(f'id="panel-{t}"', i + 10) for t in ("core", "abilities", "safety", "overview")) if x > 0)
        assert re.findall(r'<section class="settings-section" data-section="(\w+)">', HTML[i:end]) == sections, tab
    for t in ("safety", "overview"):
        assert f'id="panel-{t}"' in HTML and "settings-section" not in HTML[HTML.index(f'id="panel-{t}"'):HTML.index(f'id="panel-{t}"') + 400]


def test_every_old_panel_id_survives_and_ids_are_unique():
    for old in ("model", "persona", "awareness", "thoughts", "tasks", "skills", "connectors", "evolve", "safety", "overview", "general"):
        assert f'id="panel-{old}"' in HTML, old                                   # loaders, css and tests refer to these
    ids = re.findall(r'\sid="([^"]+)"', HTML)
    dup = sorted({i for i in ids if ids.count(i) > 1})
    assert not dup, dup
    assert HTML.count("<div") == HTML.count("</div>") and HTML.count("<section") == HTML.count("</section>")


def test_sections_are_keyboard_buttons_and_only_the_first_of_each_tab_starts_open():
    toggles = re.findall(r'<button type="button" class="section-toggle" id="secbtn-(\w+)" aria-expanded="(\w+)" aria-controls="([\w-]+)" data-click="toggleSection" data-arg="(\w+)">', HTML)
    assert len(toggles) == 13 and all(n == arg for n, _, _, arg in toggles)
    assert [n for n, ex, _, _ in toggles if ex == "true"] == ["appearance", "model", "skills"]
    for name, _, ctl, _ in toggles:
        assert f'id="{ctl}" role="region" aria-labelledby="secbtn-{name}"' in HTML
    assert "toggleSection," in JS and "switchSettingsTab" in JS


def test_old_tab_names_still_open_the_right_place():
    m = re.search(r"const SETTINGS_TAB_OF = \{(.*?)\};", JS, re.S)
    mapping = dict(re.findall(r"(\w+): '(\w+)'", m.group(1)))
    for old, new in {"model": "core", "persona": "core", "awareness": "core", "thoughts": "core", "tasks": "core",
                     "skills": "abilities", "connectors": "abilities", "evolve": "abilities"}.items():
        assert mapping[old] == new, old
    # the rest of the app opens tabs by their old names (Overview cards, links): each caller still resolves
    callers = set(re.findall(r"switchSettingsTab\('(\w+)'\)", JS)) | set(re.findall(r"openSettingsTab\('(\w+)'\)", JS))
    assert callers <= set(mapping) | {"general", "safety", "overview", "core", "abilities"}, callers


def test_the_browser_test_opens_tabs_in_a_way_that_still_exists():
    bt = _read("tests/js/ui_browser.test.js")
    for gone in ("thoughts", "skills", "persona", "evolve", "tasks", "awareness", "model", "connectors"):
        assert f'[data-click="switchSettingsTab"][data-arg="{gone}"]' not in bt, gone      # those buttons are sections now


# ------------------------------------------------------------------------------------------ N2 motion, tiles, preview
def test_the_four_canvas_themes_share_the_motion_setting():
    assert JS.count("const reduce = typeof MotionPref !== 'undefined' ? MotionPref :") == 4
    assert len(re.findall(r"reduce\.skip\(now, 'l\d'\)", JS)) == 4
    assert "matchMedia('(prefers-reduced-motion: reduce)')" in JS[JS.index("const MotionPref"):JS.index("const APPEARANCE_KEY")]


def test_only_the_animated_and_seasonal_tiles_get_a_looping_effect():
    fx = set(re.findall(r"^\.tt-(\w+) \.tt-fx\s*\{", THEMES_CSS, re.M))
    assert fx == {"circuit", "luxury", "oilslick", "rgb", "christmas", "newyear"}
    assert not (fx & {"glass", "paper", "minimal"})
    badge = set(re.findall(r"\{id: '(\w+)', name: '[^']*', badge: '(?:Animated|Seasonal)'", JS))
    assert badge == fx                                                           # exactly the badged tiles loop; plain themes stay still
    assert "if (t.badge)" in JS and "tt-anim" in JS
    assert ":root.settings-open .theme-tile.tt-anim .tt-fx { opacity: 1; }" in THEMES_CSS      # loops only while Settings is open
    assert "prefers-reduced-motion: reduce" in THEMES_CSS[THEMES_CSS.index("V8 N2"):]
    assert ':root[data-anim="off"] .theme-tile .tt-fx' in THEMES_CSS
    assert "--anim-slow" in THEMES_CSS and "classList.add('settings-open')" in JS and "classList.remove('settings-open')" in JS


def test_the_preview_frame_is_cut_off_from_everything():
    boot = HTML[HTML.index("V8 N2: preview mode."):HTML.index("The logo is served from")]
    assert "window.top !== window" in boot                                        # only when framed
    themes = re.findall(r"\['circuit'.*?\]", boot, re.S)[0]
    assert sorted(re.findall(r"'(\w+)'", themes)) == sorted(U.THEMES)             # only a known theme
    for must in ("window.fetch =", "window.EventSource =", "window.WebSocket =", "window.XMLHttpRequest =", "sendBeacon", "'mediaDevices'",
                 "window.Notification", "Storage.prototype.setItem = noop", "Storage.prototype.removeItem = noop", "Storage.prototype.clear = noop"):
        assert must in boot, must
    assert boot.index("window.__LUCY_PREVIEW__") < boot.index("window.fetch =")
    pv = JS[JS.index("const ThemePreview"):JS.index("function renderThemeTiles")]
    assert "'/?preview=' + encodeURIComponent(theme)" in pv and "location.origin" in pv
    assert "(hover: hover) and (pointer: fine)" in pv and "ev.pointerType !== 'mouse'" in pv       # mouse only, never touch
    assert "timer = setTimeout(() => show(tile, theme), 250)" in pv and "e.key === 'Escape'" in pv
    assert pv.count("document.createElement('iframe')") == 1 and "innerHTML" not in pv           # one reusable frame
    end = JS[JS.index("if (window.__LUCY_PREVIEW__) {"):]
    assert "ev.origin !== location.origin || ev.source !== window.parent" in end
    assert "THEMES.some(t => t.id === d.theme)" in end
    assert "getSavedTheme() {\r\n    if (window.__LUCY_PREVIEW__)" in JS or "getSavedTheme() {\n    if (window.__LUCY_PREVIEW__)" in JS


def test_the_page_may_be_framed_by_itself_so_no_server_change_is_needed():
    src = _read("src/lucy/server/pages.py")
    assert "frame-ancestors 'self'" in src and "frame-src 'self'" in src and "SAMEORIGIN" in src


# ------------------------------------------------------------------------------------------ N3 tray
def test_the_tray_sits_above_the_controls_inside_the_composer():
    form = HTML[HTML.index('id="chatForm"'):]
    form = form[:form.index("</form>")]
    assert 'id="filePreviewContainer"' in form
    assert re.search(r"\.input-area \{[^}]*flex-wrap: wrap;", CSS)
    tray = CSS[CSS.index(".file-preview-container {"):CSS.index(".file-preview-container:empty")]
    assert "order: -1;" in tray and "flex: 0 0 100%;" in tray
    assert ".file-preview-container:empty {\r\n    display: none;" in CSS or ".file-preview-container:empty {\n    display: none;" in CSS
    phone = CSS[CSS.index("phone: one row of cards that scrolls sideways"):][:400]
    assert "flex-wrap: nowrap" in phone and "overflow-x: auto" in phone
    for cls in ("fp-thumb", "fp-badge", "fp-text", "file-name", "file-size", "remove-file"):
        assert f".file-preview .{cls}" in CSS, cls


def test_the_tray_keeps_the_old_hooks_and_builds_no_html_strings():
    fn = JS[JS.index("function addFilePreview"):JS.index("function updateSendButtonState")]
    assert "innerHTML" not in fn and "insertAdjacentHTML" not in fn
    for hook in ("'file-preview'", "dataset.filename", "'remove-file'", "'file-name'", "'file-size'", "updateSendButtonState()", "selectedFiles = selectedFiles.filter"):
        assert hook in fn, hook
    assert ".file-preview[data-filename" in JS or "file-preview" in JS            # the code that clears / reads the tray still finds the cards


# ------------------------------------------------------------------------------------------ the real code in a DOM
@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_tabs_sections_appearance_and_tray_in_a_dom():
    r = subprocess.run(["node", str(ROOT / "tests" / "js" / "settings_ui.test.js")], capture_output=True, text=True, timeout=120)
    if r.returncode == 3:
        pytest.skip("jsdom is not installed (cd tests/js && npm install)")
    assert r.returncode == 0, r.stdout + r.stderr
