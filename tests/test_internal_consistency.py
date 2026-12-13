"""V7 F: the "why" layer (reasons recorded AT decision time, read back only when asked), the mood guess (tone and
length only; on by default, switchable, resettable), the self-check when the user disputes something. Rules only."""
import asyncio
import sys
import pathlib

sys.path.insert(0, str(pathlib.Path(__file__).parent))

from lucy import consistency as C  # noqa: E402


def test_the_reason_is_her_own_words_before_the_call():
    said = "Okay. The log is huge, so I'll search it for errors first instead of reading it all. "
    assert C.reason_from(said) == "Okay. The log is huge, so I'll search it for errors first instead of reading it all."
    assert C.reason_from("") == ""


def test_why_is_read_back_only_when_asked_and_never_invented(tmp_path):
    log = C.WhyLog(tmp_path / "why.json")
    log.add("s1", "web_search", '{"query": "llama.cpp release"}', "I'll check the newest release first.", ts=1000)
    log.add("s2", "run_shell_command", '{"command": "dir"}', "", ts=1001)
    assert C.why_note("thanks!", log.recent("s1")) == ""
    note = C.why_note("why did you search the web?", log.recent("s1"))
    assert "web_search" in note and "I'll check the newest release first." in note and "AT THE TIME" in note
    assert "(you said nothing before it)" in C.why_note("why'd you do that", log.recent("s2"))
    empty = C.why_note("what made you do that?", log.recent("nope"))
    assert "do not invent one" in empty


def test_the_agent_loop_records_the_reason_at_decision_time():
    from _loop_helpers import Brain, start_server, TOOLS, ANS
    from lucy.server.agent_loop import AgentLoop, LoopConfig
    srv = start_server()
    srv.script = [{"content": ["The file is big. I'll search it instead of reading it all. "],
                   "tool_calls": [{"name": "web_search", "arguments": {"query": "q"}}]}, ANS("Done.")]
    trace = []

    async def ex(name, args):
        return "result"
    loop = AgentLoop(brain=Brain(srv.server_address[1]), tools=TOOLS, execute=ex, activity_for=lambda n, a: n,
                     count_tokens=lambda t: max(1, len(t) // 4), temperature=0.5, cfg=LoopConfig(), trace=trace.append)

    async def go():
        return [e async for e in loop.run([{"role": "user", "content": "find it"}])]
    asyncio.run(go())
    srv.shutdown()
    why = [t for t in trace if t.get("event") == "why"]
    assert why and why[0]["tool"] == "web_search"
    assert why[0]["reason"] == "The file is big. I'll search it instead of reading it all."


def test_mood_from_stickers_emoji_and_messages():
    t = {"now": 1000.0}
    m = C.MoodMeter(clock=lambda: t["now"])
    g = m.observe("s1", "[sticker: Angry.png]")
    assert g["mood"] == "frustrated" and g["confidence"] >= 0.45 and "Angry" in g["why"][0]
    note = C.mood_note(g)
    assert "TONE and LENGTH only" in note and "Never change facts" in note and "do not mention" in note
    assert C.mood_note(m.observe("s2", "haha nice one 😂"))  .count("happy") >= 1
    assert m.observe("s3", "No, wrong!!! I said the D: drive")["mood"] == "frustrated"
    t["now"] += 5
    assert m.observe("s4", "can you explain how the compaction works in detail please")["mood"] == "neutral"


def test_short_quick_replies_read_as_rushed_and_neutral_adds_nothing():
    t = {"now": 1000.0}
    m = C.MoodMeter(clock=lambda: t["now"])
    for _ in range(3):
        t["now"] += 60
        m.observe("s1", "please look at the log file and tell me what went wrong with the start this morning")
    t["now"] += 5                                         # answered 5 s later, much shorter than his usual
    g = m.observe("s1", "ok go")
    assert g["mood"] == "rushed"
    assert C.mood_note({"mood": "neutral", "confidence": 0.0}) == ""
    assert C.mood_note({"mood": "happy", "confidence": 0.3}) == ""             # too unsure: say nothing


def test_mood_is_on_by_default_and_can_be_switched_off(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "settings_path", lambda: tmp_path / "consistency.json")
    assert C.mood_enabled()
    C.mood().observe("s1", "[sticker: Happy.png]")
    C.set_mood_enabled(False)
    assert not C.mood_enabled() and C.mood().last == {}


def test_a_dispute_asks_her_to_check_and_never_to_silently_overwrite():
    note = C.dispute_note("that's outdated, the port changed")
    assert "Check it now" in note and "never change a memory silently" in note and "never just agree" in note
    assert C.dispute_note("that's great, thanks") == ""


def test_heavy_load_skips_the_optional_mood_and_self_check(monkeypatch):
    from lucy import friction as F
    monkeypatch.setattr(F, "_override", {"level": "high", "why": ["game"]})
    assert not F.allows("mood") and not F.allows("self_check")
    monkeypatch.setattr(F, "_override", {"level": "normal", "why": []})
    assert F.allows("mood") and F.allows("self_check")
