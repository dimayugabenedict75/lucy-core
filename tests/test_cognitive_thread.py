"""V7 D: Lucy's private side-thoughts. Cheap rules write them (no model call), the few that fit ride late on the next
message as hints (capped), the user sees them only in Settings > Thoughts, and a deleted / paused thought is gone."""
from lucy import thoughts as T


def _store(tmp_path, t):
    return T.ThoughtStore(tmp_path / "thoughts.sqlite", clock=lambda: t["now"], user_name="Benny")


def test_a_word_said_three_times_in_a_few_minutes_becomes_an_observation(tmp_path):
    t = {"now": 1000.0}
    s = _store(tmp_path, t)
    for i, msg in enumerate(["the speed of the 12B is bad", "can we fix the speed today?", "hello there",
                             "speed again, sorry"]):
        t["now"] = 1000.0 + i * 100
        s.observe_user("s1", msg)
    texts = [x["text"] for x in s.list()]
    assert any("mentioned 'speed' 3 times in the last 5 minutes" in x for x in texts), texts
    assert not any("'hello'" in x for x in texts)
    t["now"] += 3 * 3600                                  # an hour later the old mentions no longer count
    s.observe_user("s2", "speed")
    assert not [x for x in s.list() if x["session"] == "s2"]


def test_corrections_failures_and_denials_become_cautions(tmp_path):
    t = {"now": 1000.0}
    s = _store(tmp_path, t)
    s.observe_user("s1", "No, I meant the D: drive, not C:")
    s.on_trace({"event": "tool", "session": "s1", "tool": "run_shell_command", "ok": False, "error": "Error: x"})
    assert not [x for x in s.list() if "failed" in x["text"]]                  # once is not a pattern
    s.on_trace({"event": "tool", "session": "s1", "tool": "run_shell_command", "ok": False, "error": "Error: y"})
    s.on_trace({"event": "tool", "session": "s1", "tool": "file_ops", "ok": False,
                "error": "Not run: the user DENIED this file_ops call (delete a.zip).", "args": '{"action": "delete"}'})
    s.on_trace({"event": "tool", "session": "s1", "tool": "web_search", "ok": True})
    kinds = {x["text"].split(" ")[0]: x["kind"] for x in s.list()}
    texts = " | ".join(x["text"] for x in s.list())
    assert "Benny corrected me" in texts and "run_shell_command failed 2 times" in texts and "Benny denied file_ops" in texts
    assert set(kinds.values()) == {"caution"}


def test_the_prompt_block_holds_relevant_thoughts_only_and_stays_small(tmp_path):
    t = {"now": 1000.0}
    s = _store(tmp_path, t)
    for i in range(30):
        s.add("s1", "observation", f"note {i} about the fan curves and the {'x' * 150}", "test")
    s.add("s1", "caution", "Benny prefers the D: drive for big downloads", "test")
    t["now"] += 7200                                      # nothing is "recent" any more: only word overlap counts
    got = s.relevant("s1", "where should the big downloads go?")
    assert got[0]["text"].startswith("Benny prefers the D: drive")
    block = s.block(s.relevant("s1", "fan curves please"))
    assert len(block) <= T.MAX_BLOCK_CHARS + 200 and block.count("\n- ") <= T.MAX_IN_PROMPT
    assert "NOT facts" in block and "never mention" in block
    assert s.relevant("s1", "tell me a joke") == []
    assert s.list()[-1]["uses"] >= 0


def test_a_deleted_or_paused_thought_is_gone_from_the_prompt(tmp_path):
    t = {"now": 1000.0}
    s = _store(tmp_path, t)
    tid = s.add("s1", "caution", "Benny denied deleting the zip", "test")
    assert s.relevant("s1", "delete the zip")
    assert s.delete(tid) and s.relevant("s1", "delete the zip") == []
    s.add("s1", "caution", "Benny denied deleting the zip", "test")
    s.set_paused(True)
    assert s.relevant("s1", "delete the zip") == [] and s.observe_user("s1", "No, wrong") == []
    s.set_paused(False)
    assert s.clear() == 1 and s.list() == []


def test_thoughts_expire_are_capped_and_repeat_into_strength(tmp_path):
    t = {"now": 1000.0}
    s = _store(tmp_path, t)
    a = s.add("s1", "question", "is the 4B loaded?", "test")
    assert s.add("s1", "question", "is the 4B loaded?", "test") == a and s.list()[0]["strength"] == 2
    t["now"] += T.TTL["question"] + 1
    assert s.list() == []
    for i in range(T.MAX_ROWS + 20):
        s.add("s1", "link", f"link {i}", "test")
    assert len(s.list(limit=1000)) <= T.MAX_ROWS


def test_heavy_load_skips_the_thought_rules(tmp_path, monkeypatch):
    from lucy import friction as F
    t = {"now": 1000.0}
    s = _store(tmp_path, t)
    monkeypatch.setattr(F, "_override", {"level": "high", "why": ["a full-screen game is running"]})
    assert s.observe_user("s1", "No, I meant the other one") == []
    monkeypatch.setattr(F, "_override", {"level": "normal", "why": []})
    assert s.observe_user("s1", "No, I meant the other one")
