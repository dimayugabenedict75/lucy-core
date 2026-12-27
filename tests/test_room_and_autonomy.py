"""V6 F (room lights through OpenRGB, fan profiles through FanControl) and G (she starts small thinking tasks herself,
no daily caps while the PC is idle, "while you were away")."""
import asyncio
import json
import random
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from lucy.room import fans as F
from lucy.room import lights as LG

ROOT = Path(__file__).resolve().parents[1]


# --------------------------------------------------------------------------------------------- a fake OpenRGB
def _rgb(c):
    """The real openrgb-python RGBColor (once installed) or the plain tuple stand-in -> (r, g, b)."""
    return (c.red, c.green, c.blue) if hasattr(c, "red") else tuple(c)

class Mode:
    def __init__(self, name):
        self.name, self.speed = name, 0


class Zone:
    def __init__(self, name, dev):
        self.name, self.dev = name, dev

    def set_color(self, c):
        self.dev.log.append(("zone", self.name, _rgb(c)))


class Device:
    def __init__(self, name, typ, modes, zones, log):
        self.name, self.type, self.log = name, NS(name=typ), log
        self.modes = [Mode(m) for m in modes]
        self.active_mode = 0
        self.zones = [Zone(z, self) for z in zones]
        self.leds = [0] * 12

    def set_mode(self, m):
        self.active_mode = self.modes.index(m)
        self.log.append(("mode", self.name, m.name))

    def set_color(self, c):
        self.log.append(("color", self.name, _rgb(c)))


class Client:
    def __init__(self, host, port, log, profiles, broken):
        self.log, self.profile_names, self.broken = log, profiles, broken
        self.devices = [Device("ASUS Aura DRAM", "DRAM", ["Direct", "Static", "Breathing", "Strobe"], ["Stick 1"], log),
                        Device("Keychron K8", "KEYBOARD", ["Direct", "Rainbow Wave"], ["Keys", "Logo"], log)]

    @property
    def profiles(self):
        return [NS(name=n) for n in self.profile_names]

    def _check(self):
        if self.broken["v"]:
            self.broken["v"] = False
            raise ConnectionError("socket closed")

    def update(self):
        self._check()

    def clear(self):
        self._check()
        self.log.append(("clear",))

    def save_profile(self, n):
        self.profile_names.append(n) if n not in self.profile_names else None
        self.log.append(("save_profile", n))

    def load_profile(self, n):
        self._check()
        self.log.append(("load_profile", n))

    def delete_profile(self, n):
        self.profile_names.remove(n)

    def disconnect(self):
        self.log.append(("disconnect",))


def _lights(tmp_path, profiles=None):
    log, broken, made = [], {"v": False}, []
    profs = profiles if profiles is not None else ["Default"]

    def factory(host, port):
        made.append((host, port))
        return Client(host, port, log, profs, broken)
    L = LG.Lights(tmp_path, client_factory=factory, clock=lambda: 1e9)
    return L, log, broken, made


def test_colours_names_and_the_brightness_cap():
    assert LG.parse_color("#FF8000") == (255, 128, 0) and LG.parse_color("warm white") == (255, 216, 168)
    assert LG.parse_color("ffffff", 50) == (128, 128, 128)
    with pytest.raises(ValueError):
        LG.parse_color("not a colour")


def test_status_lists_devices_modes_zones_profiles_and_her_scenes(tmp_path):
    L, log, _, _ = _lights(tmp_path)
    st = L.status()
    assert [d["name"] for d in st["devices"]] == ["ASUS Aura DRAM", "Keychron K8"]
    assert "Breathing" in st["devices"][0]["modes"] and st["devices"][1]["zones"] == ["Keys", "Logo"]
    assert st["openrgb_profiles"] == ["Default"] and st["scenes"] == []


def test_set_a_colour_backs_up_the_users_lighting_first(tmp_path):
    L, log, _, _ = _lights(tmp_path)
    L.set(color="purple", device="keyboard", zone="logo")
    assert log[0] == ("save_profile", LG.BACKUP_PROFILE)                 # restore always works
    assert ("zone", "Logo", (128, 0, 255)) in log
    L.set(color="#00ffff")
    assert sum(1 for x in log if x[0] == "save_profile") == 1            # only once
    assert ("color", "ASUS Aura DRAM", (0, 255, 255)) in log and ("color", "Keychron K8", (0, 255, 255)) in log


def test_flashing_modes_are_refused_unless_allowed(tmp_path):
    L, log, _, _ = _lights(tmp_path)
    with pytest.raises(ValueError):
        L.set(mode="Strobe", device="dram")
    L.settings.save({"allow_flashing": True})
    L.set(mode="Strobe", device="dram")
    assert ("mode", "ASUS Aura DRAM", "Strobe") in log


def test_her_own_scenes_are_kept_in_lucy_and_in_openrgb(tmp_path):
    L, log, _, _ = _lights(tmp_path)
    out = L.save_scene("Cozy evening", {"all": "amber", "mode": "Breathing"})
    assert "saved" in out and "Cozy evening" in L.scenes() and ("save_profile", "Cozy evening") in log
    assert ("mode", "ASUS Aura DRAM", "Breathing") in log                  # the keyboard has no Breathing: plain amber
    assert ("color", "Keychron K8", (255, 176, 0)) in log
    with pytest.raises(ValueError):
        L.set(mode="Breathing", device="keychron")                          # named: she hears what it can do
    assert L.load("cozy evening").startswith("Scene 'Cozy evening'")
    assert L.load("Default").startswith("OpenRGB profile")              # the user's own profile
    with pytest.raises(ValueError):
        L.load("nope")
    assert "deleted" in L.delete("Cozy evening") and "Cozy evening" not in L.scenes()


def test_off_and_restore(tmp_path):
    L, log, _, _ = _lights(tmp_path)
    L.off()
    assert ("clear",) in log
    assert "back" in L.restore() and log[-2:] == [("load_profile", LG.BACKUP_PROFILE), ("disconnect",)]
    L.settings.save({"user_profile": "Default"})
    L.restore()
    assert log[-2] == ("load_profile", "Default")


def test_a_dropped_connection_is_rebuilt_once(tmp_path):
    L, log, broken, made = _lights(tmp_path)
    L.status()
    broken["v"] = True                                                   # OpenRGB restarted / socket closed
    L.off()
    assert len(made) == 3 and ("clear",) in log      # + one after the backup save (C3)


def test_lights_switched_off_in_settings(tmp_path):
    L, *_ = _lights(tmp_path)
    L.settings.save({"lights": False})
    with pytest.raises(RuntimeError):
        L.status()


def test_the_package_function_survives_importing_the_module():
    """Session 8 bug: `lights()` in lucy/room/__init__.py was replaced by the submodule lucy.room.lights on import."""
    import importlib
    import lucy.room as R
    importlib.import_module("lucy.room.lights")
    assert callable(R.get_lights) and R.lights is LG


def test_the_tool_answers_errors_plainly(tmp_path, monkeypatch):
    from lucy import room
    from lucy.tools import room_lights as T
    L, log, _, _ = _lights(tmp_path)
    monkeypatch.setattr(room, "_LIGHTS", L)
    out = asyncio.run(T._h_room_lights({"action": "set", "color": "pink", "device": "toaster"}, None))
    assert out.startswith("Error:") and "Keychron K8" in out
    scene = json.dumps({"all": "cool white"})
    ok = asyncio.run(T._h_room_lights({"action": "save", "name": "Focus", "scene": scene}, None))
    assert "saved" in ok
    assert "Focus" in asyncio.run(T._h_room_lights({"action": "list"}, None))
    tiers = {t["schema"]["function"]["name"]: t["tier"] for t in T.TOOLS}
    assert tiers == {"room_lights": "read", "fan_profile": "system"}     # lights at will, fans ask first


# --------------------------------------------------------------------------------------------- fans
def test_fan_profiles_switch_and_quiet_waits_when_busy(tmp_path):
    exe = tmp_path / "FanControl" / "FanControl.exe"
    (exe.parent / "Configurations").mkdir(parents=True)
    exe.write_bytes(b"")
    for n in ("Quiet", "Balanced", "Performance"):
        (exe.parent / "Configurations" / f"{n}.json").write_text("{}", encoding="utf-8")
    st = LG.RoomSettings(tmp_path / "room.json")
    st.save({"fancontrol_exe": str(exe)})
    ran = []
    assert set(F.profiles(str(exe))) == {"Quiet", "Balanced", "Performance"}
    out = F.switch("performance", st, run=ran.append, fullscreen=lambda: "", cpu=lambda: 10)
    assert "Performance" in out and ran[-1][1:] == ["-c", str(exe.parent / "Configurations" / "Performance.json")]
    with pytest.raises(RuntimeError):
        F.switch("Quiet", st, run=ran.append, fullscreen=lambda: "a full-screen game", cpu=lambda: 10)
    with pytest.raises(RuntimeError):
        F.switch("Quiet", st, run=ran.append, fullscreen=lambda: "", cpu=lambda: 95)
    F.switch("Quiet", st, run=ran.append, fullscreen=lambda: "", cpu=lambda: 10)
    assert st.load()["fan_profile"] == "Quiet"
    with pytest.raises(ValueError):
        F.switch("Turbo", st, run=ran.append)


def test_asking_about_lights_or_fans_brings_the_tools():
    from lucy.tools import routing as R
    for q in ("set my rgb to purple", "turn the lights off", "switch the fans to quiet"):
        names = R.select_tools(q)
        assert "room_lights" in names or "fan_profile" in names, q


def test_openrgb_python_is_pinned():
    lock = (ROOT / "requirements.lock").read_text(encoding="utf-8")
    reqs = (ROOT / "requirements.txt").read_text(encoding="utf-8")
    assert "openrgb-python==0.3.8" in lock and "openrgb-python" in reqs


# --------------------------------------------------------------------------------------------- G
from lucy.proactive import ProactiveEngine, ProactiveHost  # noqa: E402
from lucy.proactive import engine as E  # noqa: E402


def test_her_task_idea_is_parsed_or_skipped():
    assert E.parse_self_task("Compare RX 9060 XT fan curves | Look up how others set fan curves for the RX 9060 XT "
                             "and summarise three good ones with links.")[0].startswith("Compare")
    assert E.parse_self_task("SKIP") is None and E.parse_self_task("no pipe here") is None
    assert E.parse_self_task("ab | short") is None


class FakeJobs:
    def __init__(self):
        self.added, self.rows = [], []
        self.cfg = {"self_start": True, "self_start_max_per_day": 3, "self_start_idle_minutes": 20}
        self.store = NS(list=lambda statuses=None, limit=100, sources=None:
                        [r for r in self.rows if not sources or r.get("source") in sources])

    def enabled(self):
        return True

    def add_job(self, **kw):
        self.added.append(kw)
        self.rows.append({"id": len(self.rows) + 1, "title": kw["title"], "status": "scheduled", "source": kw["source"],
                          "created_ts": 1e12, "updated_ts": 1e12})
        return {"id": len(self.rows)}


def _eng(tmp_path, reply, ready=True):
    t = {"now": datetime(2026, 12, 12, 15, 0, tzinfo=timezone.utc).timestamp()}

    async def llm_ready():
        return ready

    async def complete(msgs, opts):
        return reply
    host = ProactiveHost(root=tmp_path, runtime=tmp_path / "runtime", append_message=lambda s, r, c: sent.append(c),
                         pick_session=lambda: "s1", tz=lambda: timezone.utc, llm_ready=llm_ready, llm_complete=complete,
                         recent_messages=lambda s, n: [{"role": "user", "content": "my fans are so loud in genshin"}])
    sent = []
    eng = ProactiveEngine(host, clock=lambda: t["now"], rng=random.Random(1))
    eng.jobs = FakeJobs()
    eng.cfg["quiet_hours"]["enabled"] = False
    eng.bus.subscribe()
    return eng, sent, t


def test_she_starts_a_read_only_thinking_task_only_when_you_are_away(tmp_path):
    eng, sent, t = _eng(tmp_path, "Fan curves for quiet gaming | Find how others tune fan curves for the RX 9060 XT "
                                   "in games like Genshin and summarise the three best with links.")
    eng.last_user_ts = t["now"] - 5 * 60                                 # here 5 min ago: not yet
    asyncio.run(eng._maybe_self_task(t["now"]))
    assert eng.jobs.added == []
    eng.last_user_ts = t["now"] - 30 * 60                                # away 30 min
    asyncio.run(eng._maybe_self_task(t["now"]))
    job = eng.jobs.added[0]
    assert job["access"] == "read" and job["source"] == "self" and job["idle"] is True and "RX 9060 XT" in job["goal"]
    asyncio.run(eng._maybe_self_task(t["now"] + 60))
    assert len(eng.jobs.added) == 1                                      # at most once an hour


def test_no_self_task_without_a_loaded_model_or_over_the_daily_limit(tmp_path):
    eng, _, t = _eng(tmp_path, "X task title | " + "do a long enough read-only thing " * 2, ready=False)
    eng.last_user_ts = t["now"] - 3600
    asyncio.run(eng._maybe_self_task(t["now"]))
    assert eng.jobs.added == []                                          # never wakes the model
    eng2, _, t2 = _eng(tmp_path / "b", "X task title | " + "do a long enough read-only thing " * 2)
    eng2.last_user_ts = t2["now"] - 3600
    eng2.jobs.rows = [{"id": i, "title": "x", "status": "done", "source": "self", "created_ts": 1e12,
                       "updated_ts": 1e12} for i in range(3)]
    asyncio.run(eng2._maybe_self_task(t2["now"]))
    assert eng2.jobs.added == []


def test_while_you_were_away(tmp_path):
    eng, sent, t = _eng(tmp_path, "SKIP")
    eng.jobs.rows = [{"id": 4, "title": "Fan curve research", "status": "done", "source": "self",
                      "updated_ts": t["now"] - 60},
                     {"id": 5, "title": "Clean downloads", "status": "parked", "source": "user",
                      "updated_ts": t["now"] - 30},
                     {"id": 1, "title": "Old one", "status": "done", "source": "user", "updated_ts": t["now"] - 90000}]
    eng.last_user_ts = t["now"] - 2 * 3600
    eng.touch("s1")                                                      # you came back
    asyncio.run(eng._away_summary(t["now"]))
    assert len(sent) == 1 and "While you were away" in sent[0]
    assert "#4 Fan curve research: done (I started this one myself)" in sent[0]
    assert "#5 Clean downloads: waits for your OK" in sent[0] and "Old one" not in sent[0]
    asyncio.run(eng._away_summary(t["now"] + 5))
    assert len(sent) == 1                                                # once


def test_no_daily_caps_while_the_pc_is_idle():
    from lucy.autonomy.runner import JobRunner
    r = NS(cfg={"idle_unlimited": True, "idle_unlimited_minutes": 10}, last_user_ts=lambda: 1000.0)
    assert not JobRunner.idle_unlimited(r, 1000.0 + 300) and JobRunner.idle_unlimited(r, 1000.0 + 700)
    r.cfg["idle_unlimited"] = False
    assert not JobRunner.idle_unlimited(r, 1e9)


def test_an_open_openrgb_with_its_server_off_says_how_to_fix_it(tmp_path, monkeypatch):
    """Session 8 on the user's PC: "having trouble communicating with the hardware"; OpenRGB never got a request."""
    L = LG.Lights(tmp_path)
    L.settings.save({"port": 1})                                          # nothing answers there
    monkeypatch.setattr(LG, "running_openrgb", lambda: r"C:\Tools\OpenRGB\OpenRGB.exe")
    with pytest.raises(RuntimeError) as e:
        L.client()
    assert "SDK server is off" in str(e.value) and "Start Server" in str(e.value)
    monkeypatch.setattr(LG, "running_openrgb", lambda: "")
    monkeypatch.setattr(LG, "find_exe", lambda configured="": "")
    with pytest.raises(RuntimeError) as e:
        L.client()
    assert "openrgb_exe" in str(e.value) and "lucy.ps1 room" in str(e.value)


def test_a_running_openrgb_is_found_by_its_process(tmp_path, monkeypatch):
    exe = tmp_path / "Somewhere" / "OpenRGB.exe"
    exe.parent.mkdir()
    exe.write_bytes(b"")
    monkeypatch.setattr(LG, "running_openrgb", lambda: str(exe))
    monkeypatch.setattr(LG, "EXE_GUESSES", ())
    assert LG.find_exe() == str(exe)


def test_no_task_thinking_right_after_you_open_lucy(tmp_path):
    """Session 8: opening Lucy after hours made two model calls at once (the greeting and this)."""
    eng, _, t = _eng(tmp_path, "X task title | " + "do a long enough read-only thing " * 2)
    eng.last_user_ts = t["now"] - 3600
    eng._connected_at = t["now"] - 30                                     # the window just opened
    asyncio.run(eng._maybe_self_task(t["now"]))
    assert eng.jobs.added == []
    eng._connected_at = t["now"] - 900
    asyncio.run(eng._maybe_self_task(t["now"]))
    assert len(eng.jobs.added) == 1
