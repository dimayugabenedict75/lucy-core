"""LLM process management: LLMManager (idle setting, sleep/wake, VRAM planning, learned usage), the Supervisor (idle unload, crash restart,
embed idle stop) and the health / llama.cpp facts (version, GPU memory, flag check, embed CPU fallback)."""
import asyncio, logging, os, pathlib, sys

import pytest

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "src"))
from lucy.server import health, llama_check, llm_manager  # noqa: E402
from lucy.server.embed_manager import EmbedServer  # noqa: E402
from lucy.server.llm_manager import LLMManager, llama_exe_override  # noqa: E402
from lucy.server.supervisor import Supervisor, MAX_RESTARTS, HUNG_TICKS  # noqa: E402


# ====================================================================================================
# LLMManager: sleep / wake / VRAM planning
# ====================================================================================================

_FAKE_MIB: dict = {}                      # resolved path -> MiB the code under test should see


def _key(p) -> str:
    return os.path.normcase(os.path.abspath(str(p)))


def sparse(path: pathlib.Path, mib: int) -> str:
    """A tiny file that the code under test SEES as `mib` MiB (it only reads the size: llm_manager._mib and
    embed_manager's Path.stat, both patched by the autouse fixture below).

    It used to create a real sparse file of that size; on the user's Windows PC that did not stay sparse, so every
    test allocated and scanned about 7 GB (60 to 115 s each, 11 of the suite's 31 minutes; 2026-11-28).
    """
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x")
    _FAKE_MIB[_key(path)] = mib
    return path.as_posix()


class _SizedPath(pathlib.Path):                                   # Python 3.12+: Path can be subclassed
    def stat(self, *a, **k):
        st = super().stat(*a, **k)
        mib = _FAKE_MIB.get(_key(self))
        if mib is None:
            return st
        vals = list(st[:10])
        vals[6] = mib * 1048576                                    # st_size
        return os.stat_result(vals)


@pytest.fixture(autouse=True)
def _fake_model_sizes(monkeypatch):
    from lucy.server import embed_manager
    real_mib = llm_manager._mib
    monkeypatch.setattr(llm_manager, "_mib", lambda p: _FAKE_MIB.get(_key(p), None) if p and _key(p) in _FAKE_MIB
                        else real_mib(p))
    monkeypatch.setattr(embed_manager, "Path", _SizedPath)
    yield
    _FAKE_MIB.clear()


def test_sparse_reports_the_size_without_using_the_disk(tmp_path):
    p = pathlib.Path(sparse(tmp_path / "m.gguf", 5000))
    assert p.stat().st_size == 1                                         # nothing big on the disk
    assert llm_manager._mib(str(p)) == 5000                              # but the code under test sees 5000 MiB
    assert _SizedPath(p).stat().st_size == 5000 * 1048576


def mk(tmp_path, big=5000, small=2000) -> LLMManager:
    rt = tmp_path / "runtime"
    (rt / "data").mkdir(parents=True)
    import json
    cfg = {"llama_server": sparse(tmp_path / "llama-server.exe", 1), "models": [
        {"id": "big", "label": "Big", "port": 18080, "temperature": 0.7, "gguf": sparse(tmp_path / "big.gguf", big), "mmproj": ""},
        {"id": "small", "label": "Small", "port": 18081, "temperature": 0.5, "gguf": sparse(tmp_path / "small.gguf", small), "mmproj": ""},
    ]}
    (rt / "data" / "llm_models.json").write_text(json.dumps(cfg), encoding="utf-8")
    (rt / "data" / "llm_state.json").write_text(json.dumps({"active": "big"}), encoding="utf-8")
    return LLMManager(runtime=rt)


class Patch:
    """Tiny monkeypatch that works with or without pytest."""
    def __init__(self):
        self.undo = []

    def set(self, obj, name, val):
        self.undo.append((obj, name, getattr(obj, name)))
        setattr(obj, name, val)

    def close(self):
        for o, n, v in reversed(self.undo):
            setattr(o, n, v)


def test_idle_setting_validated_saved_and_default(tmp_path):
    m = mk(tmp_path)
    assert m.state["idle_unload_min"] == 15
    assert m.update({"idle_unload_min": 30}) == [] and m.state["idle_unload_min"] == 30
    assert LLMManager(runtime=m.runtime).state["idle_unload_min"] == 30                # persisted
    for bad in (-1, 5000, "abc"):
        try:
            m.update({"idle_unload_min": bad})
            assert False, bad
        except ValueError:
            pass


def test_sleep_unloads_everything_and_marks_state(tmp_path):
    m = mk(tmp_path)
    p = Patch()
    stopped = []
    p.set(llm_manager, "stop_port", lambda port: stopped.append(port) or [])
    try:
        m._owned.add("big")
        assert asyncio.run(m.sleep_now("test")) is True
        assert sorted(stopped) == [18080, 18081] and m.sleeping and m.phase == "sleeping" and not m._owned
        st = asyncio.run(m.status())
        assert st["sleeping"] is True and st["phase"] == "sleeping"
    finally:
        p.close()


def test_sleep_refused_while_loading(tmp_path):
    m = mk(tmp_path)
    m.phase = "loading"
    assert asyncio.run(m.sleep_now()) is False


def test_wake_starts_load_when_sleeping_and_not_twice(tmp_path):
    m = mk(tmp_path)
    started = []

    async def fake_ensure(restart=False):
        started.append(1)
        m.phase = "idle"
    m.ensure_active = fake_ensure

    async def go():
        m.sleeping, m.phase = True, "sleeping"
        await m.wake()
        assert m.phase == "loading"
        await m.wake()                                   # already loading: no second load
        await asyncio.sleep(0.05)
    asyncio.run(go())
    assert started == [1]


def test_wake_does_nothing_when_model_is_up(tmp_path):
    m = mk(tmp_path)

    async def up(port):
        return True
    m._healthy = up
    started = []
    m.ensure_active = lambda restart=False: started.append(1)
    asyncio.run(m.wake())
    assert started == [] and m.phase == "idle"


def _plan(m, free):
    p = Patch()
    p.set(llama_check, "free_vram_mib", lambda exe, age=0: free)
    try:
        return asyncio.run(m._fit_target(m.models["big"]))
    finally:
        p.close()


def test_fits_loads_chosen_model(tmp_path):
    m = mk(tmp_path)
    t, free = _plan(m, 9000)
    assert t["id"] == "big" and free == 9000 and m.fallback_note == "" and m.state["active"] == "big"


def test_game_running_falls_back_to_smaller_model_and_remembers_preference(tmp_path):
    m = mk(tmp_path)
    t, _ = _plan(m, 3000)                                 # big needs >= 5000+700; small needs 2000+700
    assert t["id"] == "small" and m.state["active"] == "small" and m.preferred == "big"
    assert "Big" in m.fallback_note and "Small" in m.fallback_note
    assert llm_manager.json.loads(m.state_path.read_text("utf-8")).get("active") in (None, "big")   # saved choice untouched


def test_nothing_fits_gives_clear_error(tmp_path):
    m = mk(tmp_path)
    try:
        _plan(m, 1000)
        assert False, "should refuse"
    except RuntimeError as e:
        assert "Not enough free GPU memory" in str(e) and "1000" in str(e)


def test_unknown_free_memory_never_blocks_loading(tmp_path):
    m = mk(tmp_path)
    t, free = _plan(m, None)
    assert t["id"] == "big" and free is None


def test_fallback_can_be_turned_off(tmp_path):
    m = mk(tmp_path)
    m.cfg["auto_fallback"] = False
    try:
        _plan(m, 3000)
        assert False
    except RuntimeError:
        pass


def test_learned_usage_beats_the_file_size_floor(tmp_path):
    m = mk(tmp_path)
    key = m._vram_key(m.models["big"])                     # V6 B3: the key includes the flash attention mode
    m.state["vram_learned"][key] = 14000                  # measured: the 5 GB file really takes 14 GB with its context
    assert m._need_mib(m.models["big"]) == (14000, True)
    t, _ = _plan(m, 12000)
    assert t["id"] == "small"


def test_learn_vram_records_plausible_numbers_only(tmp_path):
    m = mk(tmp_path)
    p = Patch()
    p.set(asyncio, "sleep", _instant_sleep())
    try:
        p.set(llama_check, "free_vram_mib", lambda exe, age=0: 5000)
        asyncio.run(m._learn_vram(m.models["big"], 15000))             # used 10000
        key = m._vram_key(m.models["big"])
        assert m.state["vram_learned"][key] == 10000
        asyncio.run(m._learn_vram(m.models["small"], 5000))            # used 0: implausible -> ignored
        assert not [k for k in m.state["vram_learned"] if k.startswith("small")]
    finally:
        p.close()


def _instant_sleep():
    real = asyncio.sleep

    async def fast(delay, *a, **k):
        return await real(0)
    return fast


def test_pinned_exe_override(tmp_path):
    m = mk(tmp_path)
    assert llama_exe_override(m.runtime) is None
    exe = sparse(tmp_path / "pinned" / "llama-server.exe", 1)
    (m.runtime / "data" / "llama_exe.json").write_text('{"llama_server": "%s"}' % exe, encoding="utf-8")
    assert llama_exe_override(m.runtime) == exe
    m2 = LLMManager(runtime=m.runtime)
    assert m2.cfg["llama_server"] == exe and "pinned" in m2.exe_source
    (m.runtime / "data" / "llama_exe.json").write_text('{"llama_server": "%s"}' % (tmp_path / "gone.exe").as_posix(), encoding="utf-8")
    assert llama_exe_override(m.runtime) is None                       # pointing at nothing is ignored


def test_ensure_active_end_to_end_with_fallback_then_back_after_sleep(tmp_path):
    """Game running -> wake loads the small model; after sleep + free GPU the next wake loads the chosen one again."""
    m = mk(tmp_path)
    p = Patch()
    launched = []
    free = {"v": 3000}

    async def healthy(port):
        return False

    async def no_wait(mm, proc):
        return None

    async def no_learn(mm, fb):
        return None
    m._healthy, m._wait_ready, m._learn_vram = healthy, no_wait, no_learn
    m._launch = lambda mm: launched.append(mm["id"]) or object()
    p.set(llm_manager, "stop_port", lambda port: [])
    p.set(llama_check, "free_vram_mib", lambda exe, age=0: free["v"])
    try:
        m.sleeping, m.phase = True, "sleeping"
        asyncio.run(m.ensure_active())
        assert launched == ["small"] and m.phase == "idle" and not m.sleeping
        assert m.state["active"] == "small" and m.preferred == "big" and "Small" in m.message
        free["v"] = 12000
        asyncio.run(m.sleep_now())
        asyncio.run(m.ensure_active())
        assert launched == ["small", "big"] and m.state["active"] == "big" and m.fallback_note == ""
    finally:
        p.close()

# ====================================================================================================
# Supervisor
# ====================================================================================================

class Proc:
    def __init__(self, alive=True):
        self.alive = alive

    def poll(self):
        return None if self.alive else 1


class FakeLLM:
    def __init__(self, idle_min=10):
        self.phase, self.sleeping, self.last_used = "idle", False, 0.0
        self.state = {"idle_unload_min": idle_min}
        self.active = {"id": "m", "label": "Lucy 12B", "port": 8080}
        self._owned, self._procs = {"m"}, {"m": Proc()}
        self.inflight, self.healthy, self.message = 0, True, ""
        self.slept, self.restarted = [], 0

    def touch(self):
        self.last_used = CLOCK.t

    async def _healthy(self, port):
        return self.healthy

    async def sleep_now(self, reason="x"):
        self.slept.append(reason)
        self.sleeping, self.phase = True, "sleeping"
        self._owned.clear()
        return True

    async def ensure_active(self, restart=False):
        self.restarted += 1
        self._procs["m"] = Proc()
        self.healthy = True


class FakeEmbed:
    def __init__(self):
        self.stopped = 0

    def idle_stop(self, limit, now):
        if limit > 0 and now() - 0.0 >= limit and self.stopped == 0:
            self.stopped += 1
            return True
        return False


class Clock:
    t = 0.0

    def __call__(self):
        return self.t


CLOCK = Clock()


def run_sup(coro):
    return asyncio.run(coro)


def test_unloads_after_idle_minutes_but_not_before():
    llm = FakeLLM(10)
    s = Supervisor(llm, FakeEmbed(), lambda: False, clock=CLOCK)
    CLOCK.t = 9 * 60
    run_sup(s.tick())
    assert llm.slept == []
    CLOCK.t = 10 * 60 + 1
    run_sup(s.tick())
    assert len(llm.slept) == 1 and llm.sleeping


def test_never_unloads_while_busy_and_idle_counts_from_last_busy():
    llm, busy = FakeLLM(10), {"b": True}
    s = Supervisor(llm, FakeEmbed(), lambda: busy["b"], clock=CLOCK)
    CLOCK.t = 3600
    run_sup(s.tick())                                     # busy: touched at t=3600, not unloaded
    assert llm.slept == [] and llm.last_used == 3600
    busy["b"] = False
    CLOCK.t = 3600 + 5 * 60
    run_sup(s.tick())
    assert llm.slept == []                            # only 5 min since it was last busy
    CLOCK.t = 3600 + 11 * 60
    run_sup(s.tick())
    assert len(llm.slept) == 1


def test_zero_minutes_means_never():
    llm = FakeLLM(0)
    s = Supervisor(llm, FakeEmbed(), lambda: False, clock=CLOCK)
    CLOCK.t = 10 ** 6
    run_sup(s.tick())
    assert llm.slept == []


def test_embed_server_idle_stop_is_independent():
    llm, emb = FakeLLM(10), FakeEmbed()
    s = Supervisor(llm, emb, lambda: False, clock=CLOCK)
    CLOCK.t = 11 * 60
    run_sup(s.tick())
    assert emb.stopped == 1


def test_restarts_a_crashed_model_then_gives_up_after_the_limit():
    llm = FakeLLM(0)
    s = Supervisor(llm, FakeEmbed(), lambda: False, clock=CLOCK)
    for i in range(MAX_RESTARTS):
        llm._procs["m"] = Proc(alive=False)
        CLOCK.t += 30
        run_sup(s.tick())
    assert llm.restarted == MAX_RESTARTS
    llm._procs["m"] = Proc(alive=False)
    CLOCK.t += 30
    run_sup(s.tick())
    assert llm.restarted == MAX_RESTARTS and llm.phase == "error" and "keeps crashing" in llm.message and s.gave_up


def test_restart_window_expires():
    llm = FakeLLM(0)
    s = Supervisor(llm, FakeEmbed(), lambda: False, clock=CLOCK)
    for _ in range(MAX_RESTARTS):
        llm._procs["m"] = Proc(alive=False)
        CLOCK.t += 30
        run_sup(s.tick())
    CLOCK.t += 3600
    llm.phase = "idle"
    llm._procs["m"] = Proc(alive=False)
    run_sup(s.tick())
    assert llm.restarted == MAX_RESTARTS + 1


def test_hung_server_needs_several_failed_checks_and_busy_blocks_it():
    llm, busy = FakeLLM(0), {"b": False}
    s = Supervisor(llm, FakeEmbed(), lambda: busy["b"], clock=CLOCK)
    llm.healthy = False
    for _ in range(HUNG_TICKS - 1):
        run_sup(s.tick())
    assert llm.restarted == 0
    busy["b"] = True
    run_sup(s.tick())
    assert llm.restarted == 0                         # a long generation must not look like a hang
    busy["b"] = False
    for _ in range(HUNG_TICKS):
        run_sup(s.tick())
    assert llm.restarted == 1


def test_not_launched_by_us_or_sleeping_is_left_alone():
    llm = FakeLLM(0)
    s = Supervisor(llm, FakeEmbed(), lambda: False, clock=CLOCK)
    llm._owned.clear()
    llm._procs["m"] = Proc(alive=False)
    run_sup(s.tick())
    assert llm.restarted == 0
    llm._owned.add("m")
    llm.sleeping = True
    run_sup(s.tick())
    assert llm.restarted == 0

# ====================================================================================================
# health + llama.cpp facts
# ====================================================================================================

HELP = """
-m,    --model FNAME                    model path
-c,    --ctx-size N                     context size
-ngl,  --gpu-layers N                   layers on GPU
-fa,   --flash-attn [on|off|auto]       flash attention
       --port PORT                      port
       --reasoning-budget N             budget
       --embeddings                     embedding mode
"""


def test_parse_devices_and_free_vram():
    txt = "Available devices:\n  Vulkan0: AMD Radeon RX 9060 XT (16304 MiB, 15427 MiB free)\n  Vulkan1: iGPU (2048 MiB, 100 MiB free)\n"
    d = llama_check.parse_devices(txt)
    assert [x["free_mib"] for x in d] == [15427, 100] and d[0]["name"] == "AMD Radeon RX 9060 XT"
    assert llama_check.parse_devices("garbage") == []
    p = Patch()
    p.set(llama_check, "_run", lambda exe, *a, **k: txt)
    llama_check._DEV_CACHE.update(t=0.0, exe=None, val=None)
    try:
        assert llama_check.free_vram_mib("x.exe", 0) == 15427                        # the biggest GPU
    finally:
        p.close()
        llama_check._DEV_CACHE.update(t=0.0, exe=None, val=None)


def test_flags_in_ignores_values_including_negative_numbers():
    assert llama_check.flags_in(["x", "-m", "a.gguf", "--reasoning-budget", "-1", "--port", "8080", "-c", "100000"]) == \
        ["--port", "--reasoning-budget", "-c", "-m"]


def test_unknown_flags_found_after_an_update_renames_one(tmp_path):
    exe = tmp_path / "llama-server.exe"
    exe.write_bytes(b"x")
    p = Patch()
    p.set(llama_check, "_run", lambda e, *a, **k: HELP if a == ("--help",) else "version: 1 (build 2)")
    llama_check._FLAGS_CACHE.clear()
    try:
        argv = [str(exe), "-m", "a", "--port", "1", "-c", "2", "--flash-attn", "on", "--reasoning", "off"]
        assert llama_check.unknown_flags(str(exe), argv) == ["--reasoning"]            # '--reasoning-budget' must not satisfy '--reasoning'
        res = llama_check.check(str(exe), {"Lucy 12B": argv, "Bad": RuntimeError("GGUF not found")})
        assert not res["ok"] and any("--reasoning" in x for x in res["problems"]) and any("GGUF" in x for x in res["problems"])
        assert res["version"].startswith("version: 1")
    finally:
        p.close()
        llama_check._FLAGS_CACHE.clear()


def test_missing_exe_is_a_clear_problem(tmp_path):
    r = llama_check.check(str(tmp_path / "nope.exe"), {})
    assert r["exists"] is False and "not found" in r["problems"][0]


def test_log_capture_keeps_lucy_warnings_only():
    health.install_log_capture()
    health.install_log_capture()                                                       # twice = still one handler
    assert logging.getLogger().handlers.count(health._RING) == 1
    logging.getLogger("lucy.core.test").warning("gpu is hot")
    logging.getLogger("lucy.core.test").info("just info")
    logging.getLogger("someone.else").warning("not ours")
    msgs = [x["msg"] for x in health.recent_problems()]
    assert "gpu is hot" in msgs and "just info" not in msgs and "not ours" not in msgs


class HealthFakeLLM:
    sleeping = False
    phase = "idle"
    message = ""
    exe_source = "config"
    state = {"active": "m"}
    models = {"m": {"id": "m", "label": "Lucy 12B", "port": 1}}
    cfg = {"llama_server": "x.exe"}

    async def status(self):
        return {"phase": "idle"}


def test_embed_idle_stop_and_cooldown_logic(tmp_path):
    s = EmbedServer(runtime=tmp_path)
    stopped = []
    s.stop = lambda: stopped.append(1)
    s.is_ready = lambda: True
    s.last_used = 100.0
    assert s.idle_stop(600, now=lambda: 400.0) is False                                # used 5 min ago, limit 10
    assert s.idle_stop(600, now=lambda: 800.0) is True and stopped == [1]
    assert s.idle_stop(0, now=lambda: 10 ** 9) is False                                # 0 = never
    s.is_ready = lambda: False
    assert s.idle_stop(600, now=lambda: 10 ** 9) is False                              # nothing running: nothing to stop


def test_embed_runs_on_cpu_when_the_gpu_is_full(tmp_path):
    model = pathlib.Path(sparse(tmp_path / "stella.snq", 900))
    s = EmbedServer(runtime=tmp_path)
    s.cfg.update(model=str(model), llama_server=str(tmp_path / "llama-server.exe"), gpu_layers=99)
    p = Patch()
    try:
        p.set(llama_check, "free_vram_mib", lambda exe, age=0: 700)                     # a game ate the GPU
        assert s._pick_gpu_layers() == 0 and "CPU" in s.cpu_note
        assert s.build_argv(0)[s.build_argv(0).index("-ngl") + 1] == "0"
        p.set(llama_check, "free_vram_mib", lambda exe, age=0: 8000)
        assert s._pick_gpu_layers() is None and s.cpu_note == ""
        p.set(llama_check, "free_vram_mib", lambda exe, age=0: None)                    # unknown: don't second-guess
        assert s._pick_gpu_layers() is None
        s.cfg["vram_plan"] = False
        p.set(llama_check, "free_vram_mib", lambda exe, age=0: 10)
        assert s._pick_gpu_layers() is None
    finally:
        p.close()


def test_embed_default_exe_follows_the_pinned_override(tmp_path):
    (tmp_path / "data").mkdir()
    exe = tmp_path / "pinned" / "llama-server.exe"
    exe.parent.mkdir()
    exe.write_bytes(b"x")
    (tmp_path / "data" / "llama_exe.json").write_text('{"llama_server": "%s"}' % exe.as_posix(), encoding="utf-8")
    assert EmbedServer(runtime=tmp_path).cfg["llama_server"] == exe.as_posix()


def test_api_wiring_is_in_place():
    from _source import server_source
    # api.py + routes_*.py + split chat modules; moved code says `_api.llm`, so compare without the prefix (A4)
    src = server_source().replace("_api.", "")
    for needle in ('await llm.wake()', '"/api/health/full"', '"/health-panel"', '"/memory-panel"', "/api/memory/explain",
                   "/api/search/semantic", "Supervisor(llm, embed_server", "_db_migrate.run(", "_semantic.search("):
        assert needle in src, needle
    assert src.count("await llm.wake()") >= 2                                          # chat + CLI endpoints
    ui = HERE.parent / "ui"
    for page in ("health.html", "memory.html"):                  # no key in pages: cookie sign-in + CSP nonce
        text = (ui / page).read_text(encoding="utf-8")
        assert "__API_KEY_PLACEHOLDER__" not in text and "X-API-Key" not in text
        assert '<script nonce="__CSP_NONCE__">' in text

# ====================================================================================================
# V8: a MoE model in the 12B slot (experts in RAM): the planner and the launch command
# ====================================================================================================
def test_moe_offload_is_read_from_the_extra_args():
    f = LLMManager._moe_offload
    assert f({"extra_args": ["--n-cpu-moe", "9", "-t", "8"]}) == "9" and f({"extra_args": ["-ncmoe", "12"]}) == "12"
    assert f({"extra_args": ["--cpu-moe"]}) == "all" and f({"extra_args": ["-cmoe"]}) == "all"
    assert f({"extra_args": []}) == "" and f({}) == "" and f({"extra_args": ["--n-cpu-moe"]}) == ""        # a flag without its number: not offloading


def test_the_vram_hint_is_used_before_the_file_size_and_after_what_was_measured(tmp_path):
    m = mk(tmp_path, big=12000)
    big = m.models["big"]
    assert m._need_mib(big) == (12000, False)                                   # no hint: the file size, as before
    big["vram_mib"] = 9500
    assert m._need_mib(big) == (9500, False)                                    # the hint: far less than the file
    m.state["vram_learned"][m._vram_key(big)] = 9100
    assert m._need_mib(big) == (9100, True)                                     # measured beats the hint
    for bad in (0, -5, True, "9500", None):
        m2 = mk(tmp_path / str(bad), big=12000)
        m2.models["big"]["vram_mib"] = bad
        assert m2._need_mib(m2.models["big"]) == (12000, False), bad            # a nonsense hint is ignored


def test_the_learned_key_changes_with_n_cpu_moe_and_stays_the_same_for_other_models(tmp_path):
    m = mk(tmp_path)
    plain = m._vram_key(m.models["big"])
    assert ":moe" not in plain and plain == m._vram_key(m.models["small"]).replace("small:", "big:")        # nothing changed for ordinary models
    m.models["big"]["extra_args"] = ["--n-cpu-moe", "9"]
    k9 = m._vram_key(m.models["big"])
    m.models["big"]["extra_args"] = ["--n-cpu-moe", "11"]
    k11 = m._vram_key(m.models["big"])
    m.models["big"]["extra_args"] = ["--cpu-moe"]
    assert k9.endswith(":moe9") and k11.endswith(":moe11") and m._vram_key(m.models["big"]).endswith(":moeall") and len({plain, k9, k11}) == 3


def test_a_10_gb_file_with_experts_in_ram_is_not_pushed_out_by_the_file_size(tmp_path):
    free = 10500                                                              # e.g. CieloVox already holds some of the 16 GB
    m = mk(tmp_path, big=10600)
    t, _ = _plan(m, free)
    assert t["id"] == "small"                                                 # without the hint the planner believes it needs 10.6 GB: falls back to the small model
    m = mk(tmp_path / "hint", big=10600)
    m.models["big"]["vram_mib"] = 9500
    t, _ = _plan(m, free)
    assert t["id"] == "big" and m.fallback_note == ""                         # with the hint (9500 + 700 margin) it loads
    t, _ = _plan(m, 9000)
    assert t["id"] == "small"                                                 # and when the GPU is really short it still falls back


def test_experts_in_ram_may_use_far_less_than_half_the_file_and_are_still_learned(tmp_path):
    m = mk(tmp_path, big=11000)
    p = Patch()
    p.set(asyncio, "sleep", _instant_sleep())
    try:
        p.set(llama_check, "free_vram_mib", lambda exe, age=0: 10000)
        asyncio.run(m._learn_vram(m.models["big"], 14000))                      # used 4000 < half of 11000
        assert not m.state["vram_learned"]                                      # an ordinary model: implausible, as before
        m.models["big"]["extra_args"] = ["--n-cpu-moe", "20"]
        asyncio.run(m._learn_vram(m.models["big"], 14000))
        assert m.state["vram_learned"][m._vram_key(m.models["big"])] == 4000    # a MoE: plausible, remembered
        m.models["big"]["vram_mib"] = 5000
        m.models["big"]["extra_args"] = []
        asyncio.run(m._learn_vram(m.models["big"], 14000))
        assert m._vram_key(m.models["big"]) in m.state["vram_learned"]          # a hint alone also lowers the floor
        asyncio.run(m._learn_vram(m.models["big"], 10100))                      # used 100: under the small floor, still ignored
        assert m.state["vram_learned"][m._vram_key(m.models["big"])] == 4000
    finally:
        p.close()


def test_the_launch_command_of_the_moe_follows_the_settings_like_the_12b(tmp_path):
    import json
    from lucy import moe_setup
    mdir = tmp_path / "models"
    mdir.mkdir()
    (mdir / "Epsilon-IQ3_S.gguf").write_bytes(b"x")
    (mdir / "Epsilon-mmproj-Q8_0.gguf").write_bytes(b"x")
    m = mk(tmp_path)
    cfg = json.loads(m.models_path.read_text(encoding="utf-8"))
    cfg["models"][0] = moe_setup.build_entry(mdir / "Epsilon-IQ3_S.gguf", mdir / "Epsilon-mmproj-Q8_0.gguf", port=18080)
    cfg["models"][0]["id"] = "big"                                              # the slot id of this test's manager
    m.models_path.write_text(json.dumps(cfg), encoding="utf-8")
    m = LLMManager(runtime=m.runtime)
    big = m.models["big"]
    argv = m._build_argv(big)
    assert "--n-cpu-moe" not in argv and "--no-mmproj-offload" in argv
    assert argv[argv.index("--mmproj") + 1].endswith("Epsilon-mmproj-Q8_0.gguf") and argv[argv.index("-m") + 1].endswith("Epsilon-IQ3_S.gguf")
    assert argv[argv.index("-b") + 1] == "2048" and argv[argv.index("-ub") + 1] == "512" and argv[argv.index("-t") + 1] == str(moe_setup.DEFAULT_THREADS) and argv[argv.index("-tb") + 1] == str(moe_setup.DEFAULT_THREADS_BATCH)
    assert argv[len(argv) - argv[::-1].index("-ngl")] == "99"                       # the entry's -ngl comes last, so it wins
    for flag in ("--flash-attn", "--cache-type-k", "--cache-type-v", "-c", "--reasoning", "--parallel"):
        assert argv.count(flag) == 1, flag                                     # Settings and the defaults add these once; the entry adds none
    assert argv[argv.index("--reasoning") + 1] == "off" and argv[argv.index("--flash-attn") + 1] == "off" and argv[argv.index("--cache-type-k") + 1] == "f16"
    assert "--reasoning-budget" not in argv                                    # the MoE entry turns Reasoning off without the forced budget (V8)
    # Settings > Core > Model keep working for the MoE: Reasoning, Reading speed and the KV cache
    m.state["reasoning"] = True
    on = m._build_argv(big)
    assert on[on.index("--reasoning") + 1] == "on" and on[on.index("--reasoning-budget") + 1] == "-1"      # ON keeps Lucy's default (unlimited)
    m.state["reasoning"] = False
    m.state["flash_attn"] = "on"
    m.state["kv_cache"] = "q4_0"
    a2 = m._build_argv(big)
    assert a2[a2.index("--flash-attn") + 1] == "on" and a2[a2.index("--cache-type-k") + 1] == "q4_0" and a2[a2.index("--cache-type-v") + 1] == "q4_0"
    assert m.update({"temperature": 0.55}) == [] and abs(m.temperature - 0.55) < 1e-9


def test_two_managers_do_not_share_what_one_of_them_learned(tmp_path):
    a = mk(tmp_path / "a")
    a.state["vram_learned"]["big:100000:f16:fa-off"] = 7777
    a.models["big"]["label"] = "changed in a"
    b = mk(tmp_path / "b")
    assert b.state["vram_learned"] == {} and b.models["big"]["label"] != "changed in a"        # the defaults are copied, not shared


def test_reasoning_launch_flags_default_and_per_model_override(tmp_path):
    m = mk(tmp_path)
    big = m.models["big"]
    assert m._reasoning_args(big) == ["--reasoning", "off", "--reasoning-budget", "0"]              # the default, unchanged
    m.state["reasoning"] = True
    assert m._reasoning_args(big) == ["--reasoning", "on", "--reasoning-budget", "-1"]
    big["reasoning_on_args"] = ["--reasoning", "on", "--reasoning-budget", "512"]
    assert m._reasoning_args(big) == ["--reasoning", "on", "--reasoning-budget", "512"]
    m.state["reasoning"] = False
    big["reasoning_off_args"] = ["--reasoning", "off"]
    assert m._reasoning_args(big) == ["--reasoning", "off"]
    big["reasoning_off_args"] = []
    assert m._reasoning_args(big) == []                                                           # an empty list means no flag at all
    for junk in (None, "off", {"a": 1}, 5):
        big["reasoning_off_args"] = junk
        assert m._reasoning_args(big) == ["--reasoning", "off", "--reasoning-budget", "0"], junk     # not a list: ignored
    assert m._reasoning_args(m.models["small"]) == ["--reasoning", "off", "--reasoning-budget", "0"]   # other models are untouched


def test_per_request_reasoning_fields_follow_the_setting_and_the_active_model(tmp_path):
    m = mk(tmp_path)
    assert m.request_extras() == {"cache_prompt": True}                                          # no entry fields: exactly as before
    m.models["big"]["reasoning_off_request"] = {"chat_template_kwargs": {"enable_thinking": False}}
    m.models["big"]["reasoning_on_request"] = {"chat_template_kwargs": {"enable_thinking": True}, "max_tokens": 5000}
    m.state["active"] = "big"
    m.state["reasoning"] = False
    assert m.request_extras() == {"cache_prompt": True, "chat_template_kwargs": {"enable_thinking": False}}
    m.state["reasoning"] = True
    assert m.request_extras()["chat_template_kwargs"] == {"enable_thinking": True} and m.request_extras()["max_tokens"] == 5000
    m.state["active"] = "small"
    assert m.request_extras() == {"cache_prompt": True}                                          # the 4B does not get the MoE's fields
    m.state["active"] = "big"
    m.state["reasoning"] = False
    got = m.request_extras()
    got["chat_template_kwargs"]["enable_thinking"] = True                                         # a caller changing its copy ...
    assert m.models["big"]["reasoning_off_request"]["chat_template_kwargs"]["enable_thinking"] is False      # ... never changes the entry
    m.models["big"]["reasoning_off_request"] = "junk"
    assert m.request_extras() == {"cache_prompt": True}
