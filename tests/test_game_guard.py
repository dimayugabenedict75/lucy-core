"""O5 (user's rule): 12B loaded + a game fills the GPU -> switch to the 4B; switch back when the 12B fits again."""
import asyncio

import pytest

from lucy.server import game_guard as G


class FakeLLM:
    def __init__(self):
        self.cfg = {"llama_server": "x", "vram_margin_mib": 700}
        self.models = {"big": {"id": "big", "label": "Lucy 12B"}, "small": {"id": "small", "label": "Lucy 4B"}}
        self.need = {"big": 9000, "small": 3500}
        self.preferred = "big"
        self.state = {"active": "big"}
        self.phase, self.sleeping, self.inflight = "idle", False, 0
        self.loads = []
        self.fallback_note = ""

    @property
    def active(self):
        return self.models[self.state["active"]]

    def _need_mib(self, m):
        return self.need[m["id"]], True

    async def ensure_active(self, restart=False, target_id=None):
        self.loads.append(target_id)
        self.state["active"] = target_id or self.preferred


@pytest.fixture
def run(monkeypatch):
    frees = []
    monkeypatch.setattr(G.llama_check, "free_vram_mib", lambda exe, wait: frees.pop(0))

    def go(guard, llm, free, busy=False):
        frees.append(free)
        return asyncio.run(guard.tick(llm, busy))
    return go


def test_plenty_of_room_does_nothing(run):
    g, llm = G.GameGuard(), FakeLLM()
    for _ in range(5):
        assert run(g, llm, 4000) == ""
    assert llm.loads == []


def test_game_switches_to_the_small_model_after_two_low_checks(run):
    g, llm = G.GameGuard(), FakeLLM()
    assert run(g, llm, 300) == ""                                     # one low reading: could be a blip
    did = run(g, llm, 250)
    assert "Lucy 4B" in did and llm.loads == ["small"] and llm.active["id"] == "small"
    assert "game" in llm.fallback_note and "Lucy 12B comes back" in llm.fallback_note


def test_a_blip_resets_the_count(run):
    g, llm = G.GameGuard(), FakeLLM()
    run(g, llm, 300)
    run(g, llm, 4000)
    assert run(g, llm, 300) == "" and llm.loads == []


def test_never_switches_while_busy_loading_or_sleeping(run):
    g, llm = G.GameGuard(), FakeLLM()
    assert asyncio.run(g.tick(llm, True)) == ""                       # chatting
    llm.inflight = 1
    assert asyncio.run(g.tick(llm, False)) == ""
    llm.inflight, llm.phase = 0, "loading"
    assert asyncio.run(g.tick(llm, False)) == ""
    llm.phase, llm.sleeping = "idle", True
    assert asyncio.run(g.tick(llm, False)) == "" and llm.loads == []


def test_switches_back_when_the_big_model_fits_again(run):
    g, llm = G.GameGuard(), FakeLLM()
    run(g, llm, 300)
    run(g, llm, 300)                                                  # now on the 4B
    assert run(g, llm, 2000) == ""                                    # game still running: 2000 + 3500 < 9000 + 700
    for _ in range(2):
        assert run(g, llm, 7000) == ""                                # 7000 + 3500 >= 9700: fits, wait for 3 in a row
    did = run(g, llm, 7000)
    assert "Lucy 12B loaded again" in did and llm.loads == ["small", None] and llm.active["id"] == "big"


def test_user_choosing_another_model_cancels_game_mode(run):
    g, llm = G.GameGuard(), FakeLLM()
    run(g, llm, 300)
    run(g, llm, 300)
    llm.preferred = "small"                                           # user picked the 4B in Settings
    assert run(g, llm, 9000) == "" and g.switched_from is None and llm.loads == ["small"]


def test_can_be_turned_off_and_needs_a_smaller_model(run):
    g, llm = G.GameGuard(), FakeLLM()
    llm.cfg["game_switch"] = False
    assert run(g, llm, 100) == "" and run(g, llm, 100) == ""
    g2, solo = G.GameGuard(), FakeLLM()
    solo.models = {"big": solo.models["big"]}
    assert run(g2, solo, 100) == "" and run(g2, solo, 100) == "" and solo.loads == []


def test_unknown_gpu_memory_does_nothing(monkeypatch):
    monkeypatch.setattr(G.llama_check, "free_vram_mib", lambda exe, wait: None)
    g, llm = G.GameGuard(), FakeLLM()
    assert asyncio.run(g.tick(llm, False)) == "" and llm.loads == []
