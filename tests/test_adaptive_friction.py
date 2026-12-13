"""V7 F4: her optional work follows the PC's load. Heavy load = no side-thoughts and a short answer; never less careful
(the note says so). Her own llama-server does not count as load."""
from lucy import friction as F


def test_levels_from_signals():
    assert F.decide({"fullscreen": "a full-screen game"})["level"] == "high"
    assert F.decide({"fullscreen": "a presentation"})["level"] != "high"        # a presentation is not a game
    assert F.decide({"battery": True})["level"] == "high"
    assert F.decide({"gpu_other": 75.0, "cpu": 30.0})["level"] == "high"
    assert F.decide({"cpu": 95.0})["level"] == "high"
    assert F.decide({"gpu_other": 3.0, "cpu": 5.0})["level"] == "low"
    assert F.decide({"gpu_other": 30.0, "cpu": 40.0})["level"] == "normal"
    assert F.decide({"gpu_other": 75.0}, {"gpu_other_high": 90})["level"] != "high"   # thresholds from friction.json


def test_lucys_own_gpu_use_is_not_load():
    names = {111: "llama-server.exe", 222: "GenshinImpact.exe", 333: "lucy_audio_server.exe"}
    text = ("pid_111_luid_0x1_phys_0_eng_0_engtype_3D=88.0\n"
            "pid_222_luid_0x1_phys_0_eng_0_engtype_3D=41.5\n"
            "pid_333_luid_0x1_phys_0_eng_0_engtype_3D=5.0\nnot a line")
    assert F.parse_gpu(text, lambda pid: names.get(pid, "")) == 41.5


def test_heavy_load_asks_for_a_short_answer_and_keeps_care(monkeypatch):
    monkeypatch.setattr(F, "_override", {"level": "high", "why": ["a full-screen game is running"]})
    note = F.reply_note()
    assert "short and direct" in note and "stay exactly as careful" in note and "full-screen game" in note
    assert not F.allows("thoughts") and F.allows("claim_check")
    monkeypatch.setattr(F, "_override", {"level": "low", "why": []})
    assert F.reply_note() == "" and F.allows("thoughts")


def test_switched_off_readings_mean_no_signals(monkeypatch):
    monkeypatch.setenv("LUCY_PC_STATE", "off")
    assert F.signals() == {}
    assert F.level()["level"] == "low"


def test_the_first_gpu_reading_is_waited_for_not_empty(monkeypatch):
    """Session 9: the first look always said "not high" because the first reading came back empty."""
    monkeypatch.setitem(F._state, "at", 0.0)
    monkeypatch.setitem(F._state, "gpu_other", None)
    monkeypatch.setitem(F._state, "sampling", False)
    monkeypatch.delenv("LUCY_PC_STATE", raising=False)

    def fake_sample():
        with F._lock:
            F._state.update(gpu_other=70.0, at=1.0, sampling=False)
    monkeypatch.setattr(F, "_sample_gpu", fake_sample)
    assert F.gpu_other() == 70.0
    assert F.decide({"gpu_other": 68.0})["level"] == "high"                   # Genshin's dips stay "high"
