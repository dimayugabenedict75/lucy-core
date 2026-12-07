"""V5 B7: the doctor shows free GPU memory and which programs hold it."""
from lucy import doctor as D
from lucy import gpu_usage as G

COUNTER = """
pid_4120_luid_0x00000000_0x0000d7a2_phys_0=7340032000
pid_4120_luid_0x00000000_0x0000d7a2_phys_1=104857600
pid_888_luid_0x00000000_0x0000d7a2_phys_0=2516582400
pid_77_luid_0x00000000_0x0000d7a2_phys_0=1048576
pid_9_luid_0x00000000_0x0000d7a2_phys_0=0
garbage line
pid_x_luid=12
"""


def test_parse_counter_adds_up_per_program():
    per = G.parse_counter(COUNTER)
    assert per == {4120: 7340032000 + 104857600, 888: 2516582400, 77: 1048576}


def test_holders_biggest_first_with_lucys_names():
    names = {4120: "llama-server.exe", 888: "GenshinImpact.exe", 77: "explorer.exe"}
    rows = G.holders(G.parse_counter(COUNTER), names=names)
    assert [r["name"] for r in rows] == ["llama-server (Lucy's chat model / embeddings)", "GenshinImpact.exe"]
    assert rows[0]["mib"] == round((7340032000 + 104857600) / 1048576) and rows[1]["pid"] == 888   # tiny ones dropped
    assert G.friendly("lucy_audio_server.exe") == "lucy_audio (voice)"


def _run_check(monkeypatch, dev, per, names):
    monkeypatch.setattr(G, "device_memory", lambda: dev)
    monkeypatch.setattr(G, "process_memory", lambda: per)
    monkeypatch.setattr(G, "name_of", lambda pid, n=None: names.get(pid, f"pid {pid}"))
    return D.check_gpu({"root": None, "runtime": None, "safe_root": None})


def test_doctor_warns_when_the_gpu_is_nearly_full(monkeypatch):
    names = {1: "llama-server.exe", 2: "GenshinImpact.exe"}
    per = {1: 9000 * 1048576, 2: 6000 * 1048576}
    r = _run_check(monkeypatch, {"name": "AMD Radeon RX 9060 XT", "total_mib": 16304, "free_mib": 900}, per, names)
    assert r["status"] == D.WARN and "900 of 16304 MiB free" in r["detail"]
    assert "GenshinImpact.exe 6000 MiB" in r["detail"] and "Close the biggest program" in r["hint"]
    r = _run_check(monkeypatch, {"name": "AMD Radeon RX 9060 XT", "total_mib": 16304, "free_mib": 7000}, per, names)
    assert r["status"] == D.PASS and "biggest: llama-server" in r["detail"]


def test_doctor_without_numbers_is_not_a_failure(monkeypatch):
    r = _run_check(monkeypatch, None, {}, {})
    assert r["status"] == D.PASS and "not readable" in r["detail"]
    assert D.check_gpu in D.CHECKS and D.CHECKS.index(D.check_gpu) < D.CHECKS.index(D.check_voice)
