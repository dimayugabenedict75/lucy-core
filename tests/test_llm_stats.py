"""V1: llama.cpp timings are captured from the stream; hit rate, speed and the low-cache warning are computed."""
from _safety_helpers import Env  # noqa: E402
from _loop_helpers import ANS, drive  # noqa: E402
from lucy.server import llm_stats as L  # noqa: E402


def test_summary_hit_rate_speed_and_warning():
    s = L.LlmStats()
    assert s.summary() == {"calls": 0}
    for _ in range(12):
        s.record("Lucy 12B", {"prompt_n": 900, "cache_n": 100, "prompt_ms": 800, "predicted_per_second": 20})
    out = s.summary()
    assert out["calls"] == 12 and out["cache_hit_rate"] == 0.1 and out["gen_tokens_per_s"] == 20
    assert out["prompt_ms_avg"] == 800 and "only 10%" in out["warning"] and out["by_model"] == {"Lucy 12B": 12}
    for _ in range(20):
        s.record("Lucy 4B", {"prompt_n": 50, "cache_n": 950, "predicted_per_second": 60})
    out = s.summary()
    assert out["recent_cache_hit_rate"] == 0.95 and out["warning"] is None
    s.record("x", "not a dict")
    s.record("x", {"prompt_n": "junk"})
    assert s.summary()["calls"] == 33


def test_the_agent_loop_records_timings_from_the_stream(monkeypatch):
    fresh = L.LlmStats()
    monkeypatch.setattr(L, "STATS", fresh)
    e = Env("full_auto", monkeypatch)
    try:
        step = ANS("hi")
        step["timings"] = {"prompt_n": 30, "cache_n": 970, "predicted_n": 5, "predicted_per_second": 42.5,
                           "prompt_ms": 120}
        drive(e, [step])
    finally:
        e.close()
    out = fresh.summary()
    assert out["calls"] == 1 and out["cache_hit_rate"] == 0.97 and out["gen_tokens_per_s"] == 42.5
