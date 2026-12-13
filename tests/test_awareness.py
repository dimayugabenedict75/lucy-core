"""V6 E: Lucy notices what the PC is doing (privacy first) and speaks at natural breakpoints: after a long focus block,
when you switch projects, in a pause of a very long stretch; never in flow, gaming or away. The model writes the
words; while it sleeps she stays quiet (the user's choice). Lazy / Proactive mode decides whether it may sleep."""
import asyncio
import random
from datetime import datetime, timezone
from pathlib import Path

import pytest

from lucy.awareness import sensor as SE
from lucy.awareness import understand as U
from lucy.awareness.service import AwarenessService, learned_multiplier
from lucy.awareness.timeline import Settings, Timeline

ROOT = Path(__file__).resolve().parents[1]
VS = "Visual Studio Code"


def seg(a, b, app, title="", act=0.8, cat=None):
    return {"start": a * 60.0, "end": b * 60.0, "app": app, "title": title, "category": cat or U.category(app, title),
            "active_s": (b - a) * 60 * act}


# --------------------------------------------------------------------------------------------- privacy
def test_private_apps_never_keep_a_title_and_titles_can_be_off():
    priv = list(SE.PRIVATE_DEFAULT)
    assert SE.make_sample(1, "KeePassXC.exe", "Passwords.kdbx", 0, "", titles=True, private=priv).app == "private"
    s = SE.make_sample(1, "msedge.exe", "InPrivate - Bank of X", 0, "", titles=True, private=priv)
    assert s.app == "private" and s.title == ""
    assert SE.make_sample(1, "Code.exe", "api.py - Lucy_Core", 0, "", titles=False, private=priv).title == ""
    t = SE.clean_title("mail from benny@example.com token ghp_" + "a" * 40)
    assert "benny@example.com" not in t and "[email]" in t and "a" * 40 not in t


def test_the_windows_reader_does_not_even_read_a_title_it_may_not_keep():
    asked = []

    def raw(want_title):
        asked.append((want_title("KeePassXC.exe"), want_title("Code.exe")))
        return "Code.exe", "api.py - Lucy_Core - Visual Studio Code", 3.0
    s = SE.read_windows(10, titles=True, private=list(SE.PRIVATE_DEFAULT), raw=raw, fullscreen=lambda: "")
    assert asked == [(False, True)] and s.app == "Code.exe" and s.idle_s == 3.0
    SE.read_windows(10, titles=False, private=[], raw=raw, fullscreen=lambda: "")
    assert asked[-1] == (False, False)                          # titles off: never read


# --------------------------------------------------------------------------------------------- timeline
def test_only_changes_become_rows_and_input_counts_as_active(tmp_path):
    tl = Timeline(tmp_path / "activity.sqlite")
    for i in range(10):                                         # 50 s in VS Code, typing
        tl.add(SE.Sample(i * 5.0, "Code.exe", "a.py", idle_s=1), "coding", 5.0)
    tl.add(SE.Sample(50.0, "chrome.exe", "YouTube", idle_s=60), "media", 5.0)   # switched, no input
    rows = tl.since(0)
    assert [r["app"] for r in rows] == ["Code.exe", "chrome.exe"]
    assert rows[0]["start"] == 0 and rows[0]["end"] == 45 and rows[0]["active_s"] == 50
    assert rows[1]["active_s"] == 0
    tl.add(SE.Sample(500.0, "chrome.exe", "YouTube", idle_s=1), "media", 5.0)   # a long gap (sleep): a new row
    assert len(tl.since(0)) == 3
    assert tl.prune(now=10 * 86400) == 3 and tl.since(0) == []
    tl.add(SE.Sample(1.0, "Code.exe", "", idle_s=1), "coding", 5.0)
    tl.forget_all()
    assert tl.since(0) == []


def test_settings_have_safe_defaults_and_keep_only_known_keys(tmp_path):
    st = Settings(tmp_path / "awareness.json")
    d = st.load()
    assert d["enabled"] is True and d["titles"] is True and d["private"] == []
    st.save({"private": ["  my-bank ", "", "diary"], "evil": 1, "categories": {"Foo.EXE": "game"}})
    d = st.load()
    assert d["private"] == ["my-bank", "diary"]                           # trimmed (a padded word never matches)
    assert "evil" not in d and d["categories"] == {"foo.exe": "game"}
    assert "diary" in st.private_words() and "keepass" in st.private_words()
    assert st.paused(100, {**d, "paused_until": 200}) and not st.paused(300, {**d, "paused_until": 200})


# --------------------------------------------------------------------------------------------- understanding
def test_categories_use_the_app_the_title_and_the_users_corrections():
    assert U.category("Code.exe") == "coding" and U.category("WINWORD.EXE") == "docs"
    assert U.category("chrome.exe", "lofi beats - YouTube") == "media"
    assert U.category("chrome.exe", "Pull requests · GitHub") == "coding"
    assert U.category("chrome.exe", "") == "browser"
    assert U.category("mystery.exe", "", {"mystery.exe": "game"}) == "game"
    assert U.category("whatever.exe", "", None, "a full-screen game") == "game"
    assert U.project_of(f"api.py - Lucy_Core - {VS}") == "Lucy_Core"


def test_a_long_block_that_just_ended_is_a_breather_moment():
    day = [seg(0, 30, "Code.exe", f"api.py - Lucy_Core - {VS}"), seg(30, 31, "chrome.exe", "GitHub"),
           seg(31, 70, "Code.exe", f"x.py - Lucy_Core - {VS}"), seg(70, 73, "chrome.exe", "YouTube", act=0.1)]
    p = U.read(day, 73 * 60, idle_s=20)
    assert p.moment and p.moment["type"] == "breather" and "70 min of coding on Lucy_Core" in p.moment["why"]
    assert p.moment["facts"]["block_minutes"] == 70


def test_never_in_flow_gaming_or_away_and_not_when_stale():
    day = [seg(0, 70, "Code.exe", f"x.py - Lucy_Core - {VS}"), seg(70, 73, "chrome.exe", "YouTube", act=0.1)]
    assert U.read(day[:1], 69 * 60, idle_s=5).state == "flow" and U.read(day[:1], 69 * 60, idle_s=5).moment is None
    g = U.read(day + [seg(73, 80, "GenshinImpact.exe")], 80 * 60, idle_s=1, fullscreen="a full-screen game")
    assert g.state == "gaming" and g.moment is None
    a = U.read(day, 80 * 60, idle_s=600)
    assert a.state == "away" and a.moment is None
    stale = U.read(day + [seg(73, 90, "chrome.exe", "YouTube", act=0.1)], 90 * 60, idle_s=20)   # ended 20 min ago
    assert stale.moment is None


def test_switching_projects_is_a_bridge_moment():
    day = [seg(0, 70, "Code.exe", f"x.py - Lucy_Core - {VS}"), seg(70, 75, "Code.exe", f"site.ts - Portfolio - {VS}")]
    p = U.read(day, 75 * 60, idle_s=5)
    assert p.moment and p.moment["type"] == "bridge" and p.moment["facts"]["next_project"] == "Portfolio"


def test_a_short_pause_in_a_very_long_stretch_is_a_stretch_moment_typing_is_not():
    long = [seg(0, 120, "Code.exe", f"a.py - Lucy_Core - {VS}")]
    p = U.read(long, 120 * 60, idle_s=90)
    assert p.state == "pausing" and p.moment and p.moment["type"] == "stretch"
    assert U.read(long, 120 * 60, idle_s=10).moment is None


def test_ignored_nudges_wait_longer_answered_ones_sooner():
    now = 10_000
    assert learned_multiplier([], now) == 1.0
    assert learned_multiplier([{"ts": now - 10, "engaged": 1}], now) == pytest.approx(0.85)
    assert learned_multiplier([{"ts": now - 4000, "engaged": 0}] * 2, now) == pytest.approx(1.69)
    assert learned_multiplier([{"ts": now - 10, "feedback": "dismiss"}] * 10, now) == 3.0      # capped
    assert learned_multiplier([{"ts": now - 10, "engaged": 0}], now) == 1.0                    # too new to judge


# --------------------------------------------------------------------------------------------- the service
def test_the_service_samples_only_when_on_and_not_paused(tmp_path):
    t = {"now": 1000.0}

    def read(now, titles, private):
        return SE.Sample(now, "Code.exe", "a.py - Lucy_Core - " + VS if titles else "", idle_s=2)
    svc = AwarenessService(tmp_path, clock=lambda: t["now"], read=read)
    assert svc.sample_once().app == "Code.exe"
    svc.settings.save({"paused_until": t["now"] + 600})
    assert svc.sample_once() is None and svc.picture() is None
    svc.settings.save({"paused_until": 0, "enabled": False})
    assert svc.sample_once() is None
    st = svc.status()
    assert st["enabled"] is False and "keepass" in st["private_default"]


# --------------------------------------------------------------------------------------------- in the engine
from lucy.proactive import ProactiveEngine, ProactiveHost  # noqa: E402
from lucy.proactive.runtime import set_engine  # noqa: E402


class FakeAwareness:
    def __init__(self, moment):
        self.moment, self.asked = moment, []

    def picture(self, now, **kw):
        self.asked.append(kw)
        return U.Picture("steady", "media", moment=self.moment)


def _engine(tmp_path, llm_up, reply="Seventy minutes on Lucy_Core. Stretch, water, then the UI?", ui=True):
    sent, calls = [], []

    async def ready():
        return llm_up["v"]

    async def complete(msgs, opts):
        calls.append(msgs)
        return reply
    t = {"now": datetime(2026, 12, 10, 15, 0, tzinfo=timezone.utc).timestamp()}
    host = ProactiveHost(root=tmp_path, runtime=tmp_path / "runtime", append_message=lambda s, r, c: sent.append(c),
                         pick_session=lambda: "s1",
                         recent_messages=lambda s, n: [{"role": "user", "content": "next: the UI"}],
                         tz=lambda: timezone.utc, llm_ready=ready, llm_complete=complete)
    eng = ProactiveEngine(host, clock=lambda: t["now"], rng=random.Random(1))
    eng.cfg["delivery"]["sticker_chance"] = 0
    eng.cfg["quiet_hours"]["enabled"] = False
    eng.last_user_ts = t["now"] - 3600
    if ui:                                                       # a chat window is open
        eng.bus.subscribe()
        eng._connected_at = t["now"] - 60
    set_engine(eng)
    return eng, sent, calls, t


MOMENT = {"type": "breather", "key": "breather:4200", "why": "70 min of coding on Lucy_Core, then a pause",
          "facts": {"block_minutes": 70, "block_category": "coding", "project": "Lucy_Core", "now_category": "media"}}


def test_with_the_model_asleep_she_stays_quiet_and_the_moment_stays_fresh(tmp_path):
    llm = {"v": False}
    eng, sent, calls, t = _engine(tmp_path, llm)
    eng.awareness = FakeAwareness(dict(MOMENT))
    asyncio.run(eng._process_watchers(t["now"]))
    assert sent == [] and calls == []                           # asleep: nothing, not even a canned line
    assert not eng.store.kv_get("noticed:breather:4200")         # not used up: it can still be said while fresh
    llm["v"] = True                                              # the model comes up (Proactive mode, or a chat)
    t["now"] += 120
    asyncio.run(eng._process_watchers(t["now"]))
    assert len(sent) == 1 and "Lucy_Core" in sent[0] and calls
    prompt = calls[0][-1]["content"]
    assert "70 min of coding on Lucy_Core" in prompt and "next: the UI" in prompt     # E3: bridged to the chat
    assert eng.store.kv_get("noticed:breather:4200")
    t["now"] += 60
    asyncio.run(eng._process_watchers(t["now"]))
    assert len(sent) == 1                                        # used up + cooldown: not twice


def test_a_skip_uses_the_moment_up_and_no_window_means_no_notice(tmp_path):
    llm = {"v": True}
    eng, sent, calls, t = _engine(tmp_path, llm, reply="SKIP")
    eng.awareness = FakeAwareness(dict(MOMENT))
    asyncio.run(eng._process_watchers(t["now"]))
    assert sent == [] and eng.store.kv_get("noticed:breather:4200")
    eng2, sent2, calls2, t2 = _engine(tmp_path / "b", {"v": True}, ui=False)
    eng2.awareness = FakeAwareness(dict(MOMENT, key="breather:1"))
    asyncio.run(eng2._process_watchers(t2["now"]))
    assert sent2 == [] and calls2 == []


def test_ignored_notices_raise_the_bar_for_the_next_one(tmp_path):
    eng, sent, calls, t = _engine(tmp_path, {"v": True})
    for i in range(2):                                           # two breathers nobody answered, long ago
        eid = eng.store.add_event("notice", "x", key=f"breather:{i}", status="sent", ts=t["now"] - 7200 - i)
    fake = FakeAwareness(None)
    eng.awareness = fake
    asyncio.run(eng._process_watchers(t["now"]))
    assert fake.asked and fake.asked[-1]["breather_min"] == pytest.approx(45 * 1.69)


def test_notice_is_an_initiative_kind_with_its_own_daily_cap():
    from lucy.proactive import policy as P
    from lucy.proactive.config import DEFAULTS
    assert "notice" in P.INITIATIVE_KINDS and DEFAULTS["notice"]["max_per_day"] >= 1
    src = (ROOT / "src/lucy/proactive/policy.py").read_text(encoding="utf-8")
    assert 'kind in ("greeting", "checkin", "notice") and not ui_connected' in src


# --------------------------------------------------------------------------------------------- Lazy / Proactive
def test_the_mode_is_a_setting_that_needs_no_reload(tmp_path):
    from lucy.server import llm_manager as LM
    rt = tmp_path / "runtime"
    (rt / "data").mkdir(parents=True)
    m = LM.LLMManager(runtime=rt)
    assert m.state["mode"] == "lazy"
    assert m.update({"mode": "proactive"}) == [] and m.state["mode"] == "proactive"
    with pytest.raises(ValueError):
        m.update({"mode": "hyper"})


class _LLM:
    def __init__(self, mode, sleeping=False):
        self.state = {"idle_unload_min": 15, "mode": mode}
        self.phase, self.sleeping, self.active = "idle", sleeping, {"id": "lucy-4b", "label": "Lucy 4B"}
        self._owned, self.last_used, self.inflight = {"lucy-4b"}, 0.0, 0
        self.slept, self.woke = [], 0

    async def sleep_now(self, why):
        self.slept.append(why)
        return True

    async def wake(self):
        self.woke += 1


class _Embed:
    def idle_stop(self, limit, clock):
        return False


def test_proactive_mode_never_idles_the_model_out_and_brings_it_back(monkeypatch):
    from lucy import pc_state
    from lucy.server.supervisor import Supervisor
    lazy = _LLM("lazy")
    s = Supervisor(lazy, _Embed(), busy=lambda: False, clock=lambda: 10_000.0)
    asyncio.run(s._idle_check(False))
    assert lazy.slept                                            # lazy: idle 15 min -> unloaded, as before
    pro = _LLM("proactive")
    asyncio.run(Supervisor(pro, _Embed(), busy=lambda: False, clock=lambda: 10_000.0)._idle_check(False))
    assert pro.slept == []                                       # proactive: never idles out
    asleep = _LLM("proactive", sleeping=True)
    monkeypatch.setattr(pc_state, "fullscreen_state", lambda: "")
    s2 = Supervisor(asleep, _Embed(), busy=lambda: False, clock=lambda: 10_000.0)
    asyncio.run(s2._idle_check(False))
    assert asleep.woke == 1
    asyncio.run(s2._idle_check(False))
    assert asleep.woke == 1                                      # at most every 5 minutes
    gaming = _LLM("proactive", sleeping=True)
    monkeypatch.setattr(pc_state, "fullscreen_state", lambda: "a full-screen game")
    asyncio.run(Supervisor(gaming, _Embed(), busy=lambda: False, clock=lambda: 10_000.0)._idle_check(False))
    assert gaming.woke == 0                                      # never while a game owns the screen


# --------------------------------------------------------------------------------------------- the page
def test_the_page_has_the_indicator_and_the_awareness_settings():
    html = (ROOT / "ui" / "chat.html").read_text(encoding="utf-8")
    js = (ROOT / "ui" / "chat.js").read_text(encoding="utf-8")
    assert 'id="noticeChip"' in html and 'data-click="toggleNoticing"' in html
    assert 'id="panel-awareness"' in html and '<select id="lucyModeSelect">' in html
    assert "{id: 'lucyModeSelect', key: 'mode'}" in js and "toggleNoticing, saveAwareness, forgetNoticed" in js
