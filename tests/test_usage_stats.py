"""O6: tool calls, success and time are recorded by the real agent loop and summarised."""
from _safety_helpers import Env  # noqa: E402
from _loop_helpers import ANS, CALL, drive  # noqa: E402
from lucy.server import usage_stats as U  # noqa: E402


def test_summary():
    s = U.UsageStats()
    assert s.summary() == {"calls": 0, "success_rate": None, "tools": []}
    s.record("web_search", True, 100)
    s.record("web_search", True, 300)
    s.record("run_shell_command", False, 50, "Command failed: exit 1")
    out = s.summary()
    assert out["calls"] == 3 and out["success_rate"] == 0.667
    ws = out["tools"][0]
    assert ws["tool"] == "web_search" and ws["avg_ms"] == 200 and ws["success_rate"] == 1.0
    assert out["tools"][1]["last_error"] == "Command failed: exit 1"


def test_the_agent_loop_records_successes_and_failures(monkeypatch):
    fresh = U.UsageStats()
    monkeypatch.setattr(U, "STATS", fresh)
    e = Env("full_auto", monkeypatch)

    async def execute(name, args):
        if name == "read_local_file":
            return "Error: file not found"
        return "page text"
    try:
        drive(e, [CALL("web_extract", {"urls": ["https://example.com"]}),
                  CALL("read_local_file", {"file_path": e.p("work/nope.txt")}), ANS("done")], execute=execute)
    finally:
        e.close()
    rows = {r["tool"]: r for r in fresh.summary()["tools"]}
    assert rows["web_extract"]["ok"] == 1 and rows["read_local_file"]["failed"] == 1
