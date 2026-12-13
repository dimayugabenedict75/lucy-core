"""V7 B: honest tools. B2 hardware facts are measured (never guessed, never Linux commands on Windows); B1 / B4 the
numbers (claims caught, words before the first tool call) are logged and shown; B3 creating a tool asks the user."""
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(pathlib.Path(__file__).parent))

from lucy import hardware as H  # noqa: E402

INTEL_NVIDIA = {"cpu": {"Name": "Intel(R) Core(TM) i7-12700K", "NumberOfCores": 12, "NumberOfLogicalProcessors": 20,
                        "MaxClockSpeed": 3600},
                "ram": [{"Capacity": 17179869184, "ConfiguredClockSpeed": 3200}] * 2,
                "gpu": {"Name": "NVIDIA GeForce RTX 4070", "DriverVersion": "31.0.15"},
                "os": {"Caption": "Microsoft Windows 11 Pro", "BuildNumber": "26100"},
                "drives": {"FriendlyName": "WD SN850X", "MediaType": "SSD", "BusType": "NVMe", "Size": 1000204886016,
                           "HealthStatus": "Healthy"}}
AMD = {"cpu": [{"Name": "AMD Ryzen 7 7700", "NumberOfCores": 8, "NumberOfLogicalProcessors": 16, "MaxClockSpeed": 3800}],
       "ram": [{"Capacity": 34359738368, "Speed": 6000}],
       "gpu": [{"Name": "AMD Radeon RX 9060 XT", "DriverVersion": "32.0.21"}],
       "os": [{"Caption": "Microsoft Windows 11 Home", "BuildNumber": "26100"}], "drives": []}


def test_hardware_report_from_intel_and_nvidia():
    s = H.static_facts(lambda _: INTEL_NVIDIA, refresh=True)
    out = H.report("all", static=s, live={"read_at": "10:00:00", "cpu_percent": 7.5,
                                          "ram": {"used_gb": 12.0, "total_gb": 31.8, "percent": 38}})
    assert "CPU: Intel(R) Core(TM) i7-12700K - 12 cores / 20 threads" in out
    assert "RAM: 32.0 GB installed (2 module(s), 3200 MHz)" in out and "CPU load now: 7.5%" in out
    assert "GPU: NVIDIA GeForce RTX 4070" in out and "Drive: WD SN850X" in out
    # nothing was measured for these: the report says so (she may not fill them in)
    assert "VRAM numbers" in out and "GPU temperature" in out and "drive temperatures" in out
    assert "CPU temperature and RAM temperature" in out and "never a guess" in out


def test_hardware_report_from_amd_with_live_gpu_numbers():
    s = H.static_facts(lambda _: AMD, refresh=True)
    out = H.report("gpu", static=s, live={"read_at": "10:00:00", "vram": {"gpu": "RX 9060 XT", "total_gb": 16.0,
                                                                          "free_gb": 3.2},
                                         "gpu_load_percent": 41.0, "gpu_temp_c": 58.0})
    assert "VRAM: 16.0 GB total, 3.2 GB free now" in out and "GPU temperature now: 58.0 C" in out
    assert "GPU load now (3D engine): 41.0%" in out and "CPU:" not in out           # only the part asked for
    assert "VRAM numbers" not in out


def test_missing_sensors_and_a_failed_read_are_not_measured_never_invented():
    s = H.static_facts(lambda _: {}, refresh=True)                     # PowerShell gave nothing
    out = H.report("all", static=s, live={"read_at": "10:00:00"})
    assert "CPU model" in out and "GPU model" in out and "RAM" in out.split("Not measured:")[1]
    assert "GB" not in out.split("Not measured:")[0]                   # no number appears anywhere


def test_live_facts_use_real_readers_and_skip_cdroms():
    class P:
        class _VM:
            total, available, percent = 32 * 1024 ** 3, 16 * 1024 ** 3, 50.0

        @staticmethod
        def virtual_memory(): return P._VM()

        @staticmethod
        def cpu_percent(interval=None): return 9.0

        @staticmethod
        def disk_partitions(all=False):
            mk = lambda mp, opts, fs: type("p", (), {"mountpoint": mp, "opts": opts, "fstype": fs})()  # noqa: E731
            return [mk("C:\\", "rw,fixed", "NTFS"), mk("E:\\", "cdrom", "")]

        @staticmethod
        def disk_usage(mp):
            return type("u", (), {"free": 200 * 1024 ** 3, "total": 1000 * 1024 ** 3, "percent": 80.0})()
    lv = H.live_facts(lambda _: {"gpu_load": 12.5, "disk_temps": [{"name": "Samsung 990", "temp": 41, "wear": 2}]},
                      psutil_mod=P, vram=lambda: {"name": "RX 9060 XT", "total_mib": 16304, "free_mib": 9000},
                      gpu_temp=lambda: 55.04)
    assert lv["cpu_percent"] == 9.0 and lv["ram"]["percent"] == 50.0
    assert [v["drive"] for v in lv["volumes"]] == ["C:"]
    assert lv["gpu_load_percent"] == 12.5 and lv["gpu_temp_c"] == 55.0 and lv["vram"]["total_gb"] == 15.9
    assert lv["drive_temps"][0]["temp_c"] == 41


def test_the_hardware_skill_no_longer_tells_her_to_run_linux_commands():
    skill = (ROOT / "src/lucy/skills/hardware-stats.md").read_text(encoding="utf-8")
    assert "hardware_info" in skill
    for linux in ("Run `lscpu", "Run `free -h", "Run `nvidia-smi", "Run `df -h"):
        assert linux not in skill


def test_the_hardware_tool_is_read_tier_short_and_routed():
    from lucy.tools import hardware_info as T
    from lucy.tools import routing as R
    assert T.TOOLS[0]["tier"] == "read" and len(T.TOOLS[0]["schema"]["function"]["description"]) <= 700
    for q in ("what GPU do I have?", "how much RAM is in this PC", "check my temps", "whats my cpu usage"):
        assert "hardware_info" in R.select_tools(q), q
    assert "hardware_info" not in R.select_tools("tell me a joke")


def test_a_hardware_answer_without_measuring_is_sent_back_once():
    from _loop_helpers import run, tool, CALL, ANS
    from lucy.server.agent_loop import LoopConfig
    hw = tool("hardware_info", {"part": {"type": "string"}}, [])

    async def measure(name, args):
        return "GPU: AMD Radeon RX 9060 XT\nVRAM: 16.0 GB total"
    r = run([ANS("You have an RX 9060 XT with 16 GB of VRAM."), CALL("hardware_info", {"part": "gpu"}),
             ANS("Measured: an RX 9060 XT, 16.0 GB VRAM.")], tools=[hw],
            messages=[{"role": "user", "content": "what GPU do I have?"}], execute=measure, cfg=LoopConfig())
    notes = [m["content"] for m in r.requests[1]["messages"] if m["role"] == "user"]
    assert any("without measuring" in n for n in notes)
    assert r.text.endswith("Measured: an RX 9060 XT, 16.0 GB VRAM.")


def test_turns_log_their_words_and_the_speed_report_shows_them(tmp_path):
    from lucy import speed_report as S
    trace = tmp_path / "agent_trace.jsonl"
    evs = [{"event": "unbacked_claim"}, {"event": "narration", "model": "Lucy 4B", "words": 40, "words_before_tool": 25},
           {"event": "hardware_nudge"}, {"event": "narration", "model": "Lucy 12B", "words": 100, "words_before_tool": None},
           {"event": "narration", "model": "Lucy 4B", "words": 20, "words_before_tool": 5}]
    trace.write_text("\n".join(json.dumps(e) for e in evs), encoding="utf-8")
    h = S.honesty_rows(trace)
    assert h["turns"] == 3 and h["claims"] == 1 and h["hardware"] == 1
    lines = "\n".join(S.honesty_lines(h))
    assert "Lucy 4B: 2 turns, 30 words per reply on average, 15 words before the first tool call" in lines
    assert "Lucy 12B: 1 turns, 100 words per reply" in lines


def test_the_agent_loop_writes_the_narration_event():
    import asyncio
    from _loop_helpers import Brain, start_server, TOOLS, CALL, ANS
    from lucy.server.agent_loop import AgentLoop, LoopConfig
    srv = start_server()
    srv.script = [{"content": ["Let me look that up. "], "tool_calls": [{"name": "web_search", "arguments": {"query": "q"}}]},
                  ANS("Found it: the answer is 42.")]
    trace = []

    async def ex(name, args):
        return "result"
    loop = AgentLoop(brain=Brain(srv.server_address[1]), tools=TOOLS, execute=ex, activity_for=lambda n, a: n,
                     count_tokens=lambda t: max(1, len(t) // 4), temperature=0.5, cfg=LoopConfig(), trace=trace.append)

    async def go():
        return [e async for e in loop.run([{"role": "user", "content": "search it"}])]
    asyncio.run(go())
    srv.shutdown()
    ev = [t for t in trace if t.get("event") == "narration"]
    assert ev and ev[0]["words_before_tool"] == 5 and ev[0]["words"] == 11 and ev[0]["model"] == "Lucy 12B"


def test_creating_a_tool_always_asks_even_in_full_auto(monkeypatch):
    from _safety_helpers import Env
    from lucy.safety import ASK_HARD, AUTO
    e = Env("full_auto", monkeypatch)
    try:
        d = e.layer.decide("user_tool", "write", {"action": "create", "name": "word_count"}, "s1")
        assert d.level == ASK_HARD and not d.can_always_allow
        assert e.layer.decide("user_tool", "write", {"action": "list"}, "s1").level == AUTO
        assert e.layer.decide("user_tool", "write", {"action": "improve", "name": "word_count"}, "s1").level == AUTO
    finally:
        e.close()


def test_a_tool_that_does_the_same_job_is_not_made_twice():
    """B3 (session 9 data): word_count, word_count_v2 and word_counter were made in one session, never used."""
    from lucy.selfdev.user_tools import duplicate_of
    tools = {"word_count": {"description": "Counts the total number of words in a given string.", "enabled": True},
             "old_tool": {"description": "Something else.", "enabled": False}}
    assert duplicate_of("word_count_v2", "x", tools) == "word_count"
    assert duplicate_of("word_counter", "different words", tools) == "word_count"
    assert duplicate_of("char_count", "Counts the total number of words in a given string.", tools) == "word_count"
    assert duplicate_of("char_count", "Counts characters.", tools) is None
    assert duplicate_of("old_tools", "Something else.", tools) is None          # a switched-off tool does not block
