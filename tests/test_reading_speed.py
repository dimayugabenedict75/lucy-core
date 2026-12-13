"""V6 B0: reading speed, measured. Where the prompt changed between two model calls (that is what makes llama-server
read again), Lucy's prep time, llama's own numbers, other model calls in between, the disk, and the report."""
import asyncio
import json
from collections import namedtuple
from pathlib import Path

from _loop_helpers import ANS, CALL, TOOLS, Brain, start_server  # noqa: E402
from lucy import speed_report as R  # noqa: E402
from lucy.server import speed_probe as P  # noqa: E402
from lucy.server.agent_loop import AgentLoop, LoopConfig  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SYS = [{"role": "system", "content": "You are Lucy."}, {"role": "system", "content": "Rules."}]


def _chat(n):
    out = []
    for i in range(n):
        out += [{"role": "user", "content": f"question {i}"}, {"role": "assistant", "content": f"answer {i}"}]
    return out


# ------------------------------------------------------------------------------------------ what changed
def test_a_normal_follow_up_only_adds_at_the_end():
    a = P.segments(SYS + _chat(2) + [{"role": "user", "content": "new"}], TOOLS)
    b = P.segments(SYS + _chat(3) + [{"role": "user", "content": "newer"}], TOOLS)
    c = P.first_change(a, b)
    assert c["changed"].startswith("msg 6 (user)")                 # the old last message got its answer after it
    assert c["tools_changed"] is False and c["same_chars"] > 0
    same = P.first_change(b, P.segments(SYS + _chat(3) + [{"role": "user", "content": "newer"},
                                                         {"role": "assistant", "content": "x"}], TOOLS))
    assert same["changed"] == "added at the end"


def test_a_sliding_history_window_is_found_at_the_first_history_message():
    """MAX_CONTEXT_MESSAGES drops the oldest message every turn once a chat is long: the whole history moves."""
    hist = _chat(5)
    a = P.segments(SYS + hist, TOOLS)
    b = P.segments(SYS + hist[1:] + [{"role": "assistant", "content": "more"}], TOOLS)
    c = P.first_change(a, b)
    assert c["changed"] == "msg 2 (assistant) (was user)"
    assert c["same_chars"] == len("You are Lucy.") + len("Rules.")


def test_a_note_inserted_before_the_history_is_found_there():
    """The coding / office notes go in after the system blocks on some turns only."""
    a = P.segments(SYS + _chat(3), TOOLS)
    b = P.segments(SYS + [{"role": "system", "content": "CODING NOTE"}] + _chat(3), TOOLS)
    c = P.first_change(a, b)
    assert c["changed"] == "msg 2 (system) (was user)" and "CODING" in c["new"]


def test_a_changed_tool_list_is_reported_apart():
    a = P.segments(SYS + _chat(1), TOOLS)
    b = P.segments(SYS + _chat(1) + [{"role": "user", "content": "x"}], TOOLS[:2])
    c = P.first_change(a, b)
    assert c["tools_changed"] is True and c["changed"] == "added at the end"


def test_a_changed_word_inside_a_system_block_is_pinned_down():
    a = P.segments([{"role": "system", "content": "Harness: 12 tools, 40 stickers."}] + _chat(1), [])
    b = P.segments([{"role": "system", "content": "Harness: 13 tools, 40 stickers."}] + _chat(1), [])
    c = P.first_change(a, b)
    assert c["changed"] == "msg 0 (system)" and c["same_chars"] == len("Harness: 1")
    assert "12 tools" in c["old"] and "13 tools" in c["new"]


def test_images_and_tool_calls_take_part_in_the_comparison():
    img = [{"type": "text", "text": "look"}, {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}]
    img2 = [{"type": "text", "text": "look"}, {"type": "image_url", "image_url": {"url": "data:image/png;base64,BBBB"}}]
    a = P.segments([{"role": "user", "content": img}], [])
    b = P.segments([{"role": "user", "content": img2}], [])
    assert P.first_change(a, b)["changed"] == "msg 0 (user)"
    tc1 = [{"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "a", "arguments": "{}"}}]}]
    tc2 = [{"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "b", "arguments": "{}"}}]}]
    assert P.first_change(P.segments(tc1, []), P.segments(tc2, []))["changed"] == "msg 0 (assistant)"


def test_snippets_never_carry_a_secret():
    key = "sk-ant-api03-" + "A" * 40
    a = P.segments([{"role": "user", "content": "my key is " + "B" * 30}], [])
    b = P.segments([{"role": "user", "content": "my key is " + key}], [])
    c = P.first_change(a, b)
    assert key not in c["new"]


# ------------------------------------------------------------------------------------------ prep, side calls, disk
def test_prep_time_belongs_to_the_first_call_of_a_turn_only():
    P.reset()
    t0 = P.clock() - 0.25                                        # the message arrived 250 ms ago
    P.turn_started("s1", t0)
    P.mark("s1", "built")
    first = P.Call("Lucy 4B", SYS, [], "s1", round_no=1)
    second = P.Call("Lucy 4B", SYS + _chat(1), [], "s1", round_no=2)
    r1, r2 = first.result(), second.result()
    assert r1["prep_ms"] >= 240 and r1["marks"]["built"] >= 240
    assert "prep_ms" not in r2


def test_side_calls_are_listed_on_the_next_chat_call_then_cleared():
    P.reset()
    P.Call("Lucy 4B", SYS, [], None, 1)
    P.side_call("title")
    P.side_call("speech_to_text")
    r = P.Call("Lucy 4B", SYS + _chat(1), [], None, 2).result()
    assert r["side"] == ["title", "speech_to_text"]
    assert P.Call("Lucy 4B", SYS + _chat(2), [], None, 3).result()["side"] == []


def test_the_disk_delta_reports_busy_disks_only():
    D = namedtuple("D", "read_bytes write_bytes read_time write_time")
    before = (100.0, {"PhysicalDrive0": D(0, 0, 0, 0), "PhysicalDrive1": D(0, 0, 0, 0)})
    after = (101.0, {"PhysicalDrive0": D(1_200_000_000, 0, 800, 0), "PhysicalDrive1": D(10_000, 0, 1, 0)})
    d = P.disk_delta(before, after)
    assert list(d) == ["PhysicalDrive0"] and d["PhysicalDrive0"] == {"read_mb": 1200.0, "write_mb": 0.0,
                                                                     "busy_pct": 80}


def test_the_other_model_calls_leave_a_note():
    """Title, proactive messages, speech-to-text, image descriptions, plain completions, the forced tool call."""
    checks = {"src/lucy/server/sessions_db.py": "title", "src/lucy/server/api.py": "proactive",
              "src/lucy/server/stt.py": "speech_to_text", "src/lucy/tools/media.py": "image",
              "src/lucy/server/chat_engine.py": "plain_completion", "src/lucy/server/agent_loop.py": "forced_tool_json"}
    for f, kind in checks.items():
        assert f'_speed.side_call("{kind}")' in (ROOT / f).read_text(encoding="utf-8"), f


def test_the_chat_route_times_lucys_prep():
    src = (ROOT / "src/lucy/server/routes_chat.py").read_text(encoding="utf-8")
    body = src[src.index("async def chat_endpoint("):]
    assert body.index("_t_arrived = _speed.clock()") < body.index("await request.json()")
    assert body.index("_speed.turn_started(session_id, _t_arrived)") < body.index("asyncio.create_task(_api.llm.wake())")
    assert body.index('_speed.mark(session_id, "built")') > body.index("_api._build_messages")
    # V6 B: the model check runs while the prompt is built, not before it
    assert body.index("asyncio.create_task(_api.llm.wake())") < body.index("_api._build_messages") < \
        body.index("await _wake")


# ------------------------------------------------------------------------------------------ the real agent loop
def test_the_agent_loop_writes_one_speed_line_per_model_call():
    P.reset()
    srv = start_server()
    step1 = CALL("web_search", {"query": "octopus"})
    step1["timings"] = {"prompt_n": 900, "cache_n": 0, "prompt_ms": 450.0, "prompt_per_second": 2000.0}
    step2 = ANS("Octopuses have three hearts.")
    step2["timings"] = {"prompt_n": 40, "cache_n": 910, "prompt_ms": 20.0, "predicted_n": 8,
                        "predicted_per_second": 70.0}
    srv.script = [step1, step2]
    trace = []

    async def execute(name, args):
        return "result"
    P.turn_started("speed-s1")
    loop = AgentLoop(brain=Brain(srv.server_address[1]), tools=TOOLS, execute=execute,
                     activity_for=lambda n, a: n, count_tokens=lambda t: max(1, len(t) // 4), temperature=0.5,
                     cfg=LoopConfig(), trace=trace.append, session_id="speed-s1")

    async def go():
        return [e async for e in loop.run([{"role": "user", "content": "tell me about octopuses"}])]
    asyncio.run(go())
    srv.shutdown()
    rows = [t for t in trace if t.get("event") == "speed"]
    assert len(rows) == 2, trace
    a, b = rows
    assert a["session"] == "speed-s1" and a["model"] == "Lucy 12B"
    assert a["prompt_n"] == 900 and a["cache_n"] == 0 and a["prompt_ms"] == 450.0
    assert isinstance(a["prep_ms"], int) and "prep_ms" not in b
    assert a["changed"] == "first request" and b["changed"] == "added at the end"
    assert b["cache_n"] == 910 and b["gen_tps"] == 70.0
    assert a["first_token_ms"] is not None and a["first_token_ms"] >= 0


# ------------------------------------------------------------------------------------------ the report
def _row(**kw):
    base = {"event": "speed", "session": "eval-speed-x", "model": "Lucy 4B", "round": 1, "tools_n": 12,
            "first_token_ms": 300, "prompt_n": 50, "cache_n": 950, "prompt_ms": 25.0, "prompt_tps": 2000.0,
            "changed": "added at the end", "same_chars": 9000, "tools_changed": False, "side": [], "disk": {}}
    return {**base, **kw}


def test_the_report_names_where_the_cache_breaks():
    rows = [_row(changed="first request", prompt_n=3000, cache_n=0, prep_ms=180, marks={"built": 120}),
            _row(), _row(changed="msg 2 (assistant) (was user)", prompt_n=2900, cache_n=100, tools_changed=True),
            _row(changed="msg 3 (assistant) (was user)", prompt_n=2950, cache_n=100, side=["title"])]
    text = "\n".join(R.summary(rows))
    assert "2 of 3 follow-up calls read more than they reused" in text
    assert "msg N (assistant) x2" in text                          # the sliding window, seen twice
    assert "tool list changed in 1 of 3" in text and "title" in text
    assert "disk stayed quiet" in text
    tbl = "\n".join(R.table(rows))
    assert "180 (built 120)" in tbl and "| 95 |" in tbl


def test_the_report_flags_a_busy_disk():
    rows = [_row(changed="first request"), _row(disk={"PhysicalDrive1": {"read_mb": 2400.0, "busy_pct": 96}})]
    assert "PhysicalDrive1: up to 2400.0 MB" in "\n".join(R.summary(rows))


def test_the_llama_log_part_reads_flags_and_counts_full_reprocessing():
    whole = ("\n==== 2026-12-01 10:00:00 llama-server.exe -m a.gguf -c 8192\nold\n"
             "\n==== 2026-12-09 09:00:00 C:/llama/llama-server.exe -m C:/m/Lucy-4B.gguf -c 32768 -ngl 999 -fa on "
             "-b 2048 -ub 512 --jinja --port 47822\n"
             "llama_context: n_ctx = 32768\nllama_context: flash_attn = 1\nllama_kv_cache: swa layers ...\n"
             "load_tensors: offloaded 35/35 layers to GPU\n")
    since = ("slot update_slots: forcing full prompt re-processing due to lack of cache data (likely due to SWA)\n"
             "something else\nslot update_slots: forcing full prompt re-processing due to lack of cache data\n")
    log = R.llama_log_report(since, whole)
    assert log["reprocess"] == 2 and log["started"] == "2026-12-09 09:00:00"
    assert "-c 32768" in log["flags"] and "-fa on" in log["flags"] and "-ub 512" in log["flags"]
    assert "--jinja" in log["flags"] and not any("8192" in f for f in log["flags"])
    assert any("offloaded 35/35" in d for d in log["details"])


def test_speed_rows_reads_only_this_runs_session(tmp_path):
    t = tmp_path / "agent_trace.jsonl"
    t.write_text("\n".join(json.dumps(x) for x in [_row(session="other"), {"event": "tool", "session": "eval-speed-x"},
                                                    _row(), _row(round=2)]) + "\n", encoding="utf-8")
    rows = R.speed_rows(t, "eval-speed-x")
    assert [r["round"] for r in rows] == [1, 2]
    assert len(R.speed_rows(t, last=2)) == 2


def test_the_cli_knows_speed():
    src = (ROOT / "src/lucy/__main__.py").read_text(encoding="utf-8")
    assert 'if cmd == "speed":' in src and "speed_report.main(rest)" in src
