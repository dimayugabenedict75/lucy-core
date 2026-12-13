"""V6 H: Lucy sees the screen. On demand (look_at_screen) and an optional watch mode (about once a minute, only when
the picture changed, only with a loaded idle model, never during a fullscreen game). Pictures are NEVER kept, only
her words. Plus the ultrawide habit: the biggest other visible window is noted ("coding, YouTube on the side")."""
import asyncio
import sqlite3
from pathlib import Path

import pytest

PIL = pytest.importorskip("PIL")
from PIL import Image, ImageDraw  # noqa: E402

from lucy.awareness import screen as SC  # noqa: E402
from lucy.awareness import sensor as SE  # noqa: E402
from lucy.awareness import understand as U  # noqa: E402
from lucy.awareness.service import AwarenessService  # noqa: E402
from lucy.awareness.timeline import Timeline  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
VS = "Visual Studio Code"


def _pic(kind: str):
    """Fake screens: 'code' (dark with text lines), 'video' (a big bright block), 'code2' (code, one line moved)."""
    img = Image.new("RGB", (1600, 670), (20, 20, 30))
    d = ImageDraw.Draw(img)
    if kind.startswith("code"):
        for i in range(0, 600, 30):
            d.rectangle([40, 30 + i, 40 + (i * 7) % 700, 40 + i], fill=(200, 200, 210))
        if kind == "code2":
            d.rectangle([1500, 650, 1505, 655], fill=(255, 255, 255))            # a blinking cursor: same screen
    else:
        d.rectangle([800, 0, 1600, 670], fill=(240, 120, 60))
    return img


# --------------------------------------------------------------------------------------------- the ultrawide habit
def test_the_biggest_other_window_is_noted_with_the_same_privacy_rules():
    priv = list(SE.PRIVATE_DEFAULT)
    s = SE.make_sample(1, "Code.exe", "a.py", 0, "", titles=True, private=priv,
                       side_app="chrome.exe", side_title="lofi beats - YouTube")
    assert s.side_app == "chrome.exe" and "YouTube" in s.side_title
    p = SE.make_sample(1, "Code.exe", "a.py", 0, "", titles=True, private=priv, side_app="KeePassXC.exe",
                       side_title="Passwords.kdbx")
    assert p.side_app == "private" and p.side_title == ""
    t = SE.make_sample(1, "Code.exe", "a.py", 0, "", titles=False, private=priv, side_app="chrome.exe",
                       side_title="lofi - YouTube")
    assert t.side_title == ""


def test_the_reader_asks_for_the_side_only_without_fullscreen():
    raw = lambda want: ("Code.exe", "a.py - Lucy_Core - " + VS, 1.0)                   # noqa: E731
    side = lambda want: ("chrome.exe", "lofi - YouTube" if want("chrome.exe") else "")   # noqa: E731
    s = SE.read_windows(5, titles=True, private=[], raw=raw, fullscreen=lambda: "", side=side)
    assert s.side_app == "chrome.exe" and s.side_title == "lofi - YouTube"
    g = SE.read_windows(5, titles=True, private=[], raw=raw, fullscreen=lambda: "a full-screen game", side=side)
    assert g.side_app == ""
    same = SE.read_windows(5, titles=True, private=[], raw=raw, fullscreen=lambda: "",
                           side=lambda want: ("Code.exe", "a.py - Lucy_Core - " + VS))
    assert same.side_app == ""                                                  # the same window is not a side


def test_coding_with_a_video_on_the_side_is_not_deep_flow():
    def seg(a, b, side=""):
        return {"start": a * 60.0, "end": b * 60.0, "app": "Code.exe", "title": f"x.py - Lucy_Core - {VS}",
                "category": "coding", "active_s": (b - a) * 60 * 0.9, "side_app": "chrome.exe" if side else "",
                "side_category": side}
    alone = U.read([seg(0, 60)], 60 * 60, idle_s=5)
    with_video = U.read([seg(0, 60, side="media")], 60 * 60, idle_s=5)
    assert alone.state == "flow" and with_video.state == "steady" and with_video.side_category == "media"


def test_an_older_activity_database_gets_the_new_columns(tmp_path):
    db = tmp_path / "activity.sqlite"
    c = sqlite3.connect(str(db))
    c.execute("CREATE TABLE segments (id INTEGER PRIMARY KEY, start REAL, end REAL, app TEXT, title TEXT, "
              "category TEXT, active_s REAL, fullscreen TEXT)")
    c.execute("INSERT INTO segments (start, end, app, title, category, active_s, fullscreen) "
              "VALUES (0, 5, 'a', '', 'x', 0, '')")
    c.commit()
    c.close()
    tl = Timeline(db)                                                          # E's database from the last zip
    tl.add(SE.Sample(10.0, "Code.exe", "", idle_s=1, side_app="chrome.exe"), "coding", 5.0, "media")
    rows = tl.since(0)
    assert rows[0]["side_app"] in ("", None) and rows[-1]["side_category"] == "media"


# --------------------------------------------------------------------------------------------- the fingerprint
def test_a_blinking_cursor_is_the_same_screen_a_new_window_is_not():
    a, b, c = (SC.fingerprint(_pic(k)) for k in ("code", "code2", "video"))
    assert not SC.changed(a, b) and SC.changed(a, c) and SC.changed(None, a)


def test_look_always_deletes_the_picture(tmp_path):
    seen = []

    async def describe(path, prompt):
        seen.append(Path(path).exists())
        return "Coding in VS Code."
    out = asyncio.run(SC.look(describe, tmp_path, "what?", img=_pic("code")))
    assert out == "Coding in VS Code." and seen == [True] and not list(tmp_path.iterdir())

    async def boom(path, prompt):
        raise RuntimeError("model gone")
    with pytest.raises(RuntimeError):
        asyncio.run(SC.look(boom, tmp_path, "what?", img=_pic("code")))
    assert not list(tmp_path.iterdir())                                        # deleted even when it failed


# --------------------------------------------------------------------------------------------- watch mode
def _svc(tmp_path, pics, *, ready=True, screen="watch"):
    t = {"now": 1000.0}
    calls = []

    async def describe(path, prompt):
        calls.append(prompt)
        return "Watching a TikTok on the right, VS Code on the left."

    async def can_see():
        return ready
    it = iter(pics)
    svc = AwarenessService(tmp_path, clock=lambda: t["now"], describe=describe, can_see=can_see,
                           grabber=lambda: _pic(next(it)),
                           read=lambda now, titles, private: SE.Sample(now, "Code.exe", "", idle_s=2))
    svc.settings.save({"screen": screen})
    return svc, calls, t


def test_watch_mode_describes_only_real_changes_and_keeps_only_words(tmp_path):
    svc, calls, t = _svc(tmp_path, ["code", "code2", "video"])
    svc.sample_once()
    assert asyncio.run(svc.watch_once()) and len(calls) == 1                   # first look
    assert asyncio.run(svc.watch_once()) is None and len(calls) == 1           # the cursor blinked: no model call
    assert asyncio.run(svc.watch_once()) and len(calls) == 2                   # a new window: described
    note = svc.timeline.last_note(0)
    assert note and "TikTok" in note["text"]
    assert not list((tmp_path / "tmp").glob("*")) if (tmp_path / "tmp").exists() else True   # no pictures kept
    pic = svc.picture()
    assert pic.screen and "TikTok" in pic.screen


def test_watch_mode_never_wakes_the_model_never_in_games_and_only_when_switched_on(tmp_path):
    asleep, calls, _ = _svc(tmp_path / "a", ["code"], ready=False)
    assert asyncio.run(asleep.watch_once()) is None and calls == []
    ask, calls2, _ = _svc(tmp_path / "b", ["code"], screen="ask")
    assert asyncio.run(ask.watch_once()) is None and calls2 == []
    game, calls3, _ = _svc(tmp_path / "c", ["code"])
    game.last = SE.Sample(1, "GenshinImpact.exe", "", fullscreen="a full-screen game")
    assert asyncio.run(game.watch_once()) is None and calls3 == []
    paused, calls4, t = _svc(tmp_path / "d", ["code"])
    paused.settings.save({"paused_until": t["now"] + 600})
    assert asyncio.run(paused.watch_once()) is None and calls4 == []


def test_the_screen_setting_accepts_only_ask_or_watch(tmp_path):
    from lucy.awareness.timeline import Settings
    st = Settings(tmp_path / "awareness.json")
    assert st.load()["screen"] == "ask"
    st.save({"screen": "spy"})
    assert st.load()["screen"] == "ask"


# --------------------------------------------------------------------------------------------- on demand
def test_look_at_screen_describes_and_keeps_nothing(tmp_path, monkeypatch):
    from lucy import paths
    from lucy.tools import media
    from lucy.tools import screen_look as T
    monkeypatch.setattr(paths, "RUNTIME", tmp_path)
    monkeypatch.setattr(SC, "grab", lambda max_w=SC.MAX_W: _pic("code"))
    asked = []

    async def analyze(path, prompt):
        asked.append(prompt)
        return "VS Code with api.py; a terminal shows a red ModuleNotFoundError."
    monkeypatch.setattr(media, "_analyze_image", analyze)
    out = asyncio.run(T._h_look_at_screen({"question": "the error"}, None))
    assert "ModuleNotFoundError" in out and "not kept" in out and "the error" in asked[0]
    assert not list((tmp_path / "tmp").iterdir())
    assert T.TOOLS[0]["tier"] == "read"                                      # no approval card (the user's choice)


def test_asking_about_the_screen_brings_the_tool():
    from lucy.tools import routing as R
    for q in ("what is on my screen?", "can you see this error?", "what am I watching right now"):
        assert "look_at_screen" in R.select_tools(q), q
    assert "look_at_screen" not in R.select_tools("hello there")


def test_the_notice_prompt_uses_the_side_window_and_the_last_look():
    from lucy.proactive.compose import build_messages
    facts = {"type": "breather", "why": "70 min of coding", "side": "chrome.exe (media) on the side",
             "screen": "A TikTok on the right half."}
    msgs = build_messages("notice", facts, "You are Lucy.")
    text = msgs[-1]["content"]
    assert "chrome.exe (media) on the side" in text and "A TikTok on the right half." in text


def test_the_page_has_the_screen_switch():
    html = (ROOT / "ui" / "chat.html").read_text(encoding="utf-8")
    js = (ROOT / "ui" / "chat.js").read_text(encoding="utf-8")
    assert '<select id="awScreen" data-change="saveAwareness">' in html
    assert "screen: (document.getElementById('awScreen') || {}).value === 'watch' ? 'watch' : 'ask'," in js
