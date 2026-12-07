"""V5 phase C polish: the model picker (any folder under lucy_avatar\\models, remembered), the avatar_act tool naming
the model's real expression toggles, and her avatar reacting when she speaks first (proactive messages)."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _models(tmp_path, *names):
    root = tmp_path / "lucy_avatar"
    for n in names:
        d = root / "models" / n
        d.mkdir(parents=True)
        (d / f"{n}.model3.json").write_text("{}")
    return root


def test_model_picker_lists_remembers_and_refuses_other_folders(tmp_path, monkeypatch):
    from lucy.server import avatar_control as A
    root = _models(tmp_path, "2wintails", "Hiyori")
    monkeypatch.setattr(A, "AVATAR_DIR", root)
    monkeypatch.setattr(A, "_choice_file", lambda: tmp_path / "runtime" / "avatar" / "model.json")
    monkeypatch.delenv("LUCY_AVATAR_MODEL", raising=False)
    names = [m["name"] for m in A.list_models()]
    assert names == ["2wintails", "Hiyori"]
    assert A.find_model().name == "2wintails"                         # nothing picked: the first one
    A.choose_model(str(root / "models" / "Hiyori"))
    assert A.find_model().name == "Hiyori"                            # remembered for the next start
    try:
        A.choose_model(str(tmp_path))
        raise AssertionError("a folder outside lucy_avatar\\models was accepted")
    except ValueError:
        pass


def test_the_tool_names_the_models_real_expressions():
    from lucy.tools import avatar as T
    T.set_expression_names(["Toggle - Angry", "Toggle - XD Eyes", "Waving Toggle"])
    desc = T.SCHEMA["function"]["parameters"]["properties"]["expression"]["description"]
    assert "Toggle - XD Eyes" in desc and "Waving Toggle" in desc
    T.set_expression_names([])
    assert T.SCHEMA["function"]["parameters"]["properties"]["expression"]["description"] == T._BASE_EXPRESSION_HELP


def test_she_reacts_when_she_speaks_first():
    host = (ROOT / "src/lucy/proactive/host.py").read_text(encoding="utf-8")
    assert "greet: Callable[[str], Awaitable[None]] | None = None" in host
    eng = (ROOT / "src/lucy/proactive/engine.py").read_text(encoding="utf-8")
    assert 'getattr(self.host, "greet", None)' in eng and "async def _greet(self, kind: str)" in eng
    api = (ROOT / "src/lucy/server/api.py").read_text(encoding="utf-8")
    assert "greet=_proactive_greet" in api and '"gesture": "wave"' in api


def test_avatar_start_applies_the_look_and_the_expression_names():
    src = (ROOT / "src/lucy/server/routes_avatar.py").read_text(encoding="utf-8")
    i = src.index("async def avatar_start")
    body = src[i:i + 600]
    assert "apply_default_look(_chat_model_id(), force=True)" in body and "refresh_expression_names()" in body


def test_dragging_pans_and_the_view_can_be_reset():
    """V5 C: in Lucy's window a plain drag moves her, the wheel zooms toward the mouse, two fingers pinch, a
    double-click resets (the desktop widget keeps drag = move the window)."""
    js = (ROOT / "lucy_avatar/web/renderer.js")
    if not js.is_file():
        return
    src = js.read_text(encoding="utf-8")
    assert "const EMBEDDED = !window.ipc;" in src and "const pan = EMBEDDED || e.ctrlKey;" in src
    assert "function zoomAt(px, py, newSize)" in src and "view.addEventListener('dblclick'" in src
    assert "resetView,                                             // V5 C" in src
    assert "function partDrawables(partIds)" in src and "String(x).startsWith('part:')" in src


def test_the_window_layout_customize_left_chat_right():
    html = (ROOT / "ui/chat.html").read_text(encoding="utf-8")
    i_look, i_stage, i_chat = html.index('id="avatarLook"'), html.index('id="avatarFrame"'), html.index('id="avatarChat"')
    assert i_look < i_stage < i_chat                                   # left | avatar | right
    assert 'id="lookPaneAvatar"' in html and 'data-idle="follow_cursor"' in html[html.index('id="lookPaneAvatar"'):]


def test_the_renderer_makes_item_pictures_and_finds_each_items_meshes():
    """V5 C round 3: per picker, the meshes that change with its value = the item (its exact colour target), and a
    cropped picture of each variant; the parameter values are put back right after."""
    js = (ROOT / "lucy_avatar/web/renderer.js")
    if not js.is_file():
        return
    src = js.read_text(encoding="utf-8")
    i = src.index("function wardrobeRow(args)")
    body = src[i:src.index("function partMeshIds(", i)]
    assert "const changing = [...all].filter((i) => !common.has(i) && !skip.has(i));" in body        # skin left out
    assert "const variable = new Set(changing.filter((i) => !covered.has(i)));" in body             # covered bits too
    assert "P.values.set(saved);" in body and "finally" in body                  # always restored
    assert "wardrobeRow,                                           // V5 C" in src
    assert "partMeshIds,                                           // V5 C" in src
