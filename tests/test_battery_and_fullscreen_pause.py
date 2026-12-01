"""Background work waits while the PC is on battery or a full-screen game/app runs (plan V3 E4): lucy/pc_state.py,
the task-queue gate (autonomy/runner.py) and the reflection scheduler. Chat and "Run now" are never held back."""
import asyncio
import types

import pytest

from lucy import pc_state as P


@pytest.fixture
def live(monkeypatch):
    monkeypatch.setenv("LUCY_PC_STATE", "on")
    P._cache.clear()
    yield
    P._cache.clear()


def test_reasons_and_switches(live, monkeypatch):
    state = {"bat": False, "fs": ""}
    monkeypatch.setattr(P, "on_battery", lambda: state["bat"])
    monkeypatch.setattr(P, "fullscreen_state", lambda: state["fs"])
    assert P.block_reason({}, now=0) == ""
    state["bat"] = True
    P._cache.clear()
    assert P.block_reason({}, now=100) == "on battery"
    assert P.block_reason({"pause_on_battery": False}, now=200) == ""
    state.update(bat=False, fs="a full-screen game")
    P._cache.clear()
    assert P.block_reason({}, now=300) == "a full-screen game is running"
    assert P.block_reason({"pause_on_fullscreen": False}, now=300) == ""
    state["fs"] = "busy"
    P._cache.clear()
    assert P.block_reason({}, now=400) == "a full-screen app is running"


def test_results_are_cached_briefly(live, monkeypatch):
    calls = []
    P._cache.clear()
    monkeypatch.setattr(P, "on_battery", lambda: calls.append(1) or True)
    P.block_reason({}, now=0)
    P.block_reason({}, now=5)
    assert len(calls) == 1
    P.block_reason({}, now=P.CACHE_SECONDS + 1)
    assert len(calls) == 2


def test_env_switch_and_safe_fallbacks(monkeypatch):
    monkeypatch.setenv("LUCY_PC_STATE", "off")
    monkeypatch.setattr(P, "on_battery", lambda: True)
    assert P.block_reason({}) == ""
    assert isinstance(P.on_battery.__call__(), bool)


def test_the_job_gate_holds_background_work_but_not_run_now():
    pytest.importorskip("fastapi")                     # lucy.autonomy imports the proactive web routes
    from lucy.autonomy.runner import JobRunner
    r = JobRunner.__new__(JobRunner)
    r.cfg_fn = lambda: {"jobs": {}}
    r._force = set()
    r.policy = types.SimpleNamespace(pause_state=lambda: (False, "all", 0.0), is_quiet=lambda: False,
                                     is_rest_day=lambda: False)
    r.busy = lambda: False
    async def ready():
        return True
    r.hooks = types.SimpleNamespace(paused=lambda: False, llm_ready=ready)
    r.pc_busy = lambda cfg: "on battery"
    r._builtins = {}
    r.llm_idle = lambda now: True
    r.last_user_ts = lambda: 0.0
    job = {"id": 1, "source": "user", "kind": "goal"}
    why = asyncio.run(r._blocked(job, 0.0))
    assert why == "pc_busy: on battery"
    r._force = {1}                                                      # "Run now" ignores it
    assert asyncio.run(r._blocked(job, 0.0)) is None


def test_reflection_waits_too():
    from lucy.persona.reflect import ReflectionScheduler
    r = types.SimpleNamespace(running=False)
    s = ReflectionScheduler(r, paused=lambda: False, busy=lambda: False, idle_for=lambda: 10 ** 6,
                            pc_busy=lambda: "a full-screen game is running")
    assert s.due() is None
