"""The agent loop (lucy.server.agent_loop) against a scripted fake llama-server (no GPU, no model): tool-call handling, retries, the
claim / narration guards, multi-step promises + the update_plan checklist, and persistence (no step budget, workarounds, no endless repeating).
The fake server and the small helpers live in _loop_helpers.py."""
import asyncio, json, pathlib, sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from _loop_helpers import Brain, start_server, run, tool, CALL, ANS, tool_msgs, S, TOOLS  # noqa: E402
from lucy.server.agent_loop import LoopConfig, parse_args, coerce_args, narrates_without_acting, looks_failed  # noqa: E402
from lucy.server.multistep import find_promise, extract_queries, Plan, expected_actions  # noqa: E402


# ====================================================================================================
# the loop itself: tool calls, retries, replies, claim guard
# ====================================================================================================

# ---- the happy path & content ---------------------------------------------------------------
def test_basic_tool_round_and_separator():
    r = run([{"content": ["Checking."], "tool_calls": [{"name": "web_search", "arguments": {"query": "q"}}]}, ANS("It is 5.")])
    assert r.text == "Checking.\n\nIt is 5." and r.calls == [("web_search", {"query": "q"})] and r.metrics["tool_calls"] == 1
    assert "web_search:x" in r.activities

# ---- tool call handling ------------------------------------------------------------------------
def test_tool_exception_becomes_result():
    async def boom(n, a): raise RuntimeError("boom")
    r = run([CALL(), ANS()], execute=boom)
    assert tool_msgs(r)[0]["content"].startswith("Tool failed: web_search raised RuntimeError: boom") and r.text == "Final answer." and not r.errors

def test_invalid_json_not_executed_and_history_stays_valid():
    r = run([CALL(a='{"query": "cats'), ANS()])
    assert r.calls == []
    asst = [m for m in r.requests[1]["messages"] if m.get("tool_calls")][0]
    assert json.loads(asst["tool_calls"][0]["function"]["arguments"]) == {}
    assert tool_msgs(r)[0]["content"].startswith("Invalid arguments for web_search")

def test_unknown_tool_and_missing_required():
    r = run([CALL("teleport", {}), ANS()]); assert r.calls == [] and "Available tools" in tool_msgs(r)[0]["content"]
    r = run([CALL("web_search", {}), ANS()]); assert r.calls == [] and "Missing required" in tool_msgs(r)[0]["content"]

def test_type_coercion():
    r = run([CALL(a={"query": "x", "limit": "3"}), ANS()]); assert r.calls[0][1]["limit"] == 3

def test_finish_stop_with_tool_calls_still_executes():
    r = run([{"tool_calls": [{"name": "web_search", "arguments": {"query": "q"}}], "finish": "stop"}, ANS()]); assert len(r.calls) == 1

def test_empty_ids_repaired():
    r = run([{"tool_calls": [{"id": "", "name": "web_search", "arguments": {"query": "q"}}]}, ANS()])
    asst = [m for m in r.requests[1]["messages"] if m.get("tool_calls")][0]
    assert asst["tool_calls"][0]["id"] and tool_msgs(r)[0]["tool_call_id"] == asst["tool_calls"][0]["id"]

def test_text_format_call_recovered():
    r = run([{"content": ['Action: web_search(query="x")'], "finish": "stop"}, ANS()])
    assert r.calls == [("web_search", {"query": "x"})] and "Action:" not in r.text

def test_hallucinated_text_tool_gets_unknown_tool_feedback():
    r = run([{"content": ['Sure.\n**Action:** `send_sticker(emotion="Attuned")`'], "finish": "stop"}, CALL(), ANS("Sent.")])
    assert r.calls == [("web_search", {"query": "q"})]                 # send_sticker never ran
    assert "Unknown tool 'send_sticker'" in tool_msgs(r, 1)[0]["content"] and "Available tools" in tool_msgs(r, 1)[0]["content"]
    assert "Action" not in r.text and "send_sticker" not in r.text and r.text.startswith("Sure.")

def test_truncated_tool_call_not_executed():
    r = run([{"tool_calls": [{"name": "edit_local_file", "arguments": '{"file_path": "a.py", "old_string": "x", "new_str'}], "finish": "length"},
             CALL(), ANS()])
    assert r.calls == [("web_search", {"query": "q"})]
    assert "cut off by the output limit" in r.requests[1]["messages"][-1]["content"]

# ---- loops, failures, budgets -------------------------------------------------------------------
def test_duplicate_readonly_call_is_cached_and_the_model_is_pushed_to_use_it():
    r = run([CALL(), CALL(), CALL(), CALL(), ANS("Done.")])
    assert len(r.calls) == 1 and r.metrics["tool_calls"] == 4
    # no forced answer any more: the turn goes on until the model itself is done
    assert r.requests[-1]["tool_choice"] == "auto" and r.requests[-1]["tools"] and r.text == "Done."
    assert "already ran this exact call" in tool_msgs(r, 2)[-1]["content"]
    assert "already HAVE" in tool_msgs(r)[-1]["content"]

def test_mutation_invalidates_cache():
    r = run([CALL(), CALL("edit_local_file", {"file_path": "a", "old_string": "b", "new_string": "c"}), CALL(), ANS()])
    assert [c[0] for c in r.calls] == ["web_search", "edit_local_file", "web_search"]

def test_failure_streak_hint():
    async def bad(n, a): return "Error: boom"
    r = run([CALL(a={"query": "a"}), CALL(a={"query": "b"}), ANS()], execute=bad)
    assert "Blocked: web_search has failed 2 times" in tool_msgs(r)[-1]["content"] and r.metrics["tool_errors"] == 2

def test_edit_not_found_hint():
    async def bad(n, a): return "Error: 'old_string' not found in file: a.py"
    r = run([CALL("edit_local_file", {"file_path": "a.py", "old_string": "x", "new_string": "y"}), ANS()], execute=bad)
    assert "read_local_file" in tool_msgs(r)[0]["content"]

def test_tool_timeout():
    async def slow(n, a): await asyncio.sleep(5); return "late"
    r = run([CALL(), ANS()], execute=slow, cfg=LoopConfig(tool_timeout=0.2))
    assert tool_msgs(r)[0]["content"].startswith("Tool timed out") and r.text == "Final answer."

def test_big_result_capped():
    async def big(n, a): return "x" * 50000
    r = run([CALL(), ANS()], execute=big); c = tool_msgs(r)[0]["content"]
    assert len(c) < 13000 and "characters omitted" in c


# ---- replies -----------------------------------------------------------------------------------------
def test_empty_reply_after_tools_is_nudged():
    r = run([CALL(), {"content": [], "finish": "stop"}, ANS("Now I answer.")])
    assert r.text == "Now I answer." and "Use the tool results" in r.requests[2]["messages"][-1]["content"]

def test_empty_forever_falls_back_with_last_result():
    r = run([CALL()] + [{"content": [], "finish": "stop"}] * 6)
    assert "result of web_search" in r.text and "couldn't put a proper reply" in r.text

def test_length_cutoff_is_continued_without_breaking_words():
    r = run([{"content": ["Hello wor"], "finish": "length"}, {"content": ["ld."], "finish": "stop"}])
    assert r.text == "Hello world." and "cut off" in r.requests[1]["messages"][-1]["content"]

def test_narration_guard_nudges_once_then_acts():
    r = run([{"content": ["Sure, let me search for that."], "finish": "stop"}, CALL(), ANS("Found it.")])
    assert len(r.calls) == 1 and r.text.endswith("Found it.") and "did not call" in r.requests[1]["messages"][-1]["content"]
    # a model that keeps promising without acting is no longer abandoned after one nudge (see test_multistep.py):
    # 2nd broken promise -> the harness runs the search itself with the user's message as the query
    r = run([{"content": ["Let me look that up for you."], "finish": "stop"}] * 2 + [ANS("Here you go.")])
    assert r.calls == [("web_search", {"query": "hi"})] and r.text.endswith("Here you go.")

def test_narration_guard_ignores_offers_and_normal_text():
    for t in ["Do you want me to search for that?", "I'll keep that in mind.", "Paris is the capital of France.",
              "If you'd like, I can search the web."]:
        assert not narrates_without_acting(t), t
    for t in ["Sure. I will remember that preference.", "Sure, let me search for that.", "I'll check the file now.", "Okay, I'm going to edit api.py.", "Let me look that up for you.", "I'll take a look at the file."]:
        assert narrates_without_acting(t), t

# ---- the model itself ------------------------------------------------------------------------------------
def test_model_down_then_started():
    srv_live = start_server(); srv_live.script = [ANS("Back online.")]
    class B(Brain):
        async def ensure(self): self.ensured += 1; self.base_url = f"http://127.0.0.1:{srv_live.server_address[1]}/v1"
    b = B(1)                                           # port 1: connection refused
    r = run([], brain=b)
    assert r.text == "Back online." and b.ensured == 1 and "load:Lucy 12B" in r.activities and r.metrics["retries"] == 1

def test_model_loading_503_waits_then_retries():
    r = run([{"status": 503, "body": '{"error":{"message":"Loading model"}}'}, ANS("Ready now.")])
    assert r.text == "Ready now." and not r.errors

def test_model_start_failure_reported():
    class B(Brain):
        def __init__(self, port): super().__init__(port); self.up = False
        async def ensure(self): self._err = "llama-server not found"
    r = run([], brain=B(1), cfg=LoopConfig(ready_wait_s=3))
    assert r.errors and "llama-server not found" in r.errors[0]["detail"]

def test_context_overflow_prunes_and_retries():
    msgs = [{"role": "system", "content": "sys"}, {"role": "user", "content": "q1"},
            {"role": "assistant", "content": "", "tool_calls": [{"id": "t", "type": "function", "function": {"name": "web_search", "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": "t", "content": "y" * 6000},
            {"role": "assistant", "content": "a1"}, {"role": "user", "content": "q2"}]
    r = run([{"status": 400, "body": "request (9000 tokens) exceeds the available context size"}, ANS("ok")], messages=msgs,
            cfg=LoopConfig(ctx_tokens=3000, max_tokens=256))
    assert r.text == "ok" and len(r.requests) == 2
    assert "removed to save context" in json.dumps(r.requests[1]["messages"]) and "removed to save context" not in json.dumps(r.requests[0]["messages"])

def test_transient_500_and_silent_drop_are_retried():
    r = run([{"status": 500, "body": "oops"}, {"drop": True}, ANS("fine")], cfg=LoopConfig(http_retries=2))
    assert r.text == "fine" and r.metrics["retries"] == 2

def test_fatal_http_error_reported_not_raised():
    r = run([{"status": 401, "body": "nope"}])
    assert r.errors and r.errors[0]["status"] == 401 and r.errors[0]["error"] == "Failed to connect to brain"

# ---- helpers ---------------------------------------------------------------------------------------------------
def test_helpers():
    assert parse_args('{"a": 1}') == ({"a": 1}, None) and parse_args("") == ({}, None)
    assert parse_args('```json\n{"a": 1}\n```')[0] == {"a": 1} and parse_args("{'a': 2}")[0] == {"a": 2}
    assert parse_args('{"a": ')[0] is None and parse_args("[1]")[0] is None
    sch = {"properties": {"n": {"type": "integer"}, "b": {"type": "boolean"}, "l": {"type": "array"}, "s": {"type": "string"}}}
    assert coerce_args({"n": "7", "b": "true", "l": "[1,2]", "s": 5}, sch) == {"n": 7, "b": True, "l": [1, 2], "s": "5"}
    assert looks_failed("Error: x") and looks_failed("File not found: a") and looks_failed('{"error": "x"}')
    assert not looks_failed("No results found for 'x'") and not looks_failed("ok")


# ---- claim guard / narration / media ---------------------------------------------------------------------
REMEMBER = tool("remember", {"content": S}, ["content"])
STICKER = tool("send_sticker", {"emotion": S, "theme": S}, ["emotion"])

def test_unbacked_claim_is_challenged_once():
    r = run([ANS("I've saved that to persistent memory so it carries over."), ANS("Correction: I have not saved it yet.")], tools=TOOLS + [REMEMBER])
    assert r.metrics["rounds"] == 2 and "no remember call succeeded" in r.requests[1]["messages"][-1]["content"]
    assert "did not happen" in r.requests[1]["messages"][-1]["content"] and r.text.endswith("I have not saved it yet.")

def test_claim_can_be_made_true_by_calling_the_tool():
    r = run([ANS("I've saved that to memory."), CALL("remember", {"content": "likes tea"}), ANS("Saved.")], tools=TOOLS + [REMEMBER])
    assert r.calls == [("remember", {"content": "likes tea"})]

def test_backed_claim_is_not_challenged():
    r = run([CALL("remember", {"content": "likes tea"}), ANS("I've saved that to memory.")], tools=TOOLS + [REMEMBER])
    assert r.metrics["rounds"] == 2 and r.text.endswith("I've saved that to memory.")

def test_file_claim_needs_a_successful_edit_not_just_any_tool():
    r = run([CALL(), ANS("I updated api.py with the new tool.")])               # only web_search ran
    assert r.metrics["rounds"] == 3 and all(n in r.requests[2]["messages"][-1]["content"] for n in ("apply_patch", "edit_local_file", "write_local_file"))
    async def failing(n, a): return "Error: 'old_string' not found in file"
    r = run([CALL("edit_local_file", {"file_path": "a", "old_string": "x", "new_string": "y"}), ANS("I edited the file for you.")], execute=failing)
    assert "call succeeded" in r.requests[-1]["messages"][-1]["content"] and "edit_local_file" in r.requests[-1]["messages"][-1]["content"]

def test_questions_future_and_earlier_turn_statements_are_not_claims():
    for t in ["Did you want me to save that to memory?", "I saved it earlier in a previous chat.", "If I update the file you need to restart."]:
        assert run([ANS(t)]).metrics["rounds"] == 1, t

def test_familiarize_promise_is_nudged_to_actually_read():
    r = run([{"content": ["Sure, I'll familiarize myself with the Lucy Core harness."], "finish": "stop"}, CALL("read_local_file", {"file_path": ".core/harness.md"}), ANS("Done reading.")])
    assert r.calls == [("read_local_file", {"file_path": ".core/harness.md"})] and "did not call" in r.requests[1]["messages"][-1]["content"]

def test_media_result_shows_image_but_model_only_sees_a_confirmation():
    async def sticker(n, a): return "MEDIA:Lucy/Lucy_Core/assets/stickers/Dark/Happy.png hello"
    r = run([CALL("send_sticker", {"emotion": "Happy"}), ANS("There you go.")], execute=sticker, tools=TOOLS + [STICKER])
    assert [e.data for e in r.events if e.kind == "media"] == ["Lucy/Lucy_Core/assets/stickers/Dark/Happy.png"]
    seen = tool_msgs(r)[0]["content"]
    assert seen.startswith("Delivered to the user's chat via send_sticker") and "Happy.png" not in seen and "MEDIA:" not in seen.split("do not write")[0]


def test_remember_promise_after_the_tool_already_ran_is_fine():
    r = run([CALL("remember", {"content": "likes tea"}), ANS("Got it, I'll remember that.")], tools=TOOLS + [REMEMBER])
    assert r.metrics["rounds"] == 2

# ====================================================================================================
# multi-step: promise detection, the escalation ladder, update_plan
# ====================================================================================================

# the exact reply from the bug report
SCREENSHOT = ("That makes sense. Sticking with a known brand is always a safe bet. \U0001F91D\n"
              "Since you're looking for a general recommendation within the INGCO line, I'm going to search for "
              "\"INGCO soldering station review\" and \"INGCO soldering station specifications\" to see if any "
              "aggregated data or product listings provide a good overview of their typical offerings.\n"
              "I'll run the search now. \U0001F50D")
STOP = lambda t: {"content": [t], "finish": "stop"}
PLAN = lambda *steps: CALL("update_plan", {"steps": [{"text": t, "status": s} for t, s in steps]})

# ---- detection -----------------------------------------------------------------------------------
def test_trailing_emoji_no_longer_hides_the_promise():
    p = find_promise(SCREENSHOT)
    assert p and p.kind == "search"
    assert p.queries == ["INGCO soldering station review", "INGCO soldering station specifications"]

def test_decoration_only_fragments_are_ignored():
    assert find_promise("Okay. Let me check that file. \U0001F50D\U0001F50D") is not None
    assert find_promise("Found it. The answer is 42. \U0001F44D") is None

def test_finished_answers_and_offers_are_not_promises():
    for t in ["I'll search the web if you want. Want me to?", "Here is the result. I'll keep it short.",
              "Done - the file is saved.", "Should I search for it?"]:
        assert find_promise(t) is None, t

def test_query_extraction():
    assert extract_queries('search for "a b c" and "d e f"') == ["a b c", "d e f"]
    assert extract_queries("Now I'll search for INGCO soldering iron price in PH to compare") == ["INGCO soldering iron price in PH"]
    assert extract_queries("let me look that up") == []

# ---- ladder --------------------------------------------------------------------------------------
def test_screenshot_scenario_ends_with_a_real_search_and_answer():
    r = run([STOP(SCREENSHOT), STOP(SCREENSHOT), ANS("INGCO's station is 60W.")])
    assert [c[0] for c in r.calls] == ["web_search", "web_search"]
    assert [c[1]["query"] for c in r.calls] == ["INGCO soldering station review", "INGCO soldering station specifications"]
    assert r.text.endswith("INGCO's station is 60W.")
    assert r.metrics["tool_calls"] == 2

def test_first_broken_promise_is_just_a_nudge_and_a_real_call_clears_it():
    r = run([STOP(SCREENSHOT), CALL("web_search", {"query": "ingco soldering station"}), ANS("Found it.")])
    assert r.calls == [("web_search", {"query": "ingco soldering station"})]
    assert "did not call" in r.requests[1]["messages"][-1]["content"]

def test_second_unkept_promise_makes_the_harness_produce_the_call_itself():
    """The model said "I'll read the file" twice and stopped: it is not asked a third time. A grammar-constrained
    request (JSON schema = exactly one valid tool call) gets the call out of it, whatever the chat template does."""
    r = run([STOP("I'll read the file now."), STOP("I'll read the file now."),
             {"forced": {"tool": "read_local_file", "arguments": {"file_path": "a.md"}}}, ANS("It says hi.")])
    assert r.calls == [("read_local_file", {"file_path": "a.md"})] and r.text.endswith("It says hi.") and r.errors == []
    forced = r.requests[2]
    assert forced["stream"] is False and "tools" not in forced
    schema = forced["response_format"]["json_schema"]["schema"]["anyOf"]
    assert {a["properties"]["tool"]["enum"][0] for a in schema} >= {"read_local_file", "web_search", "finish_task"}
    assert r.text.count("I'll read the file now.") == 1                                   # narration is shown once, not per round

def test_narration_from_rejected_rounds_is_not_shown():
    r = run([STOP("I'll read the file now."), STOP("Now I am going to read that file for you."),
             {"forced": {"tool": "read_local_file", "arguments": {"file_path": "a.md"}}}, ANS("It says hi.")])
    assert "going to read that file" not in r.text and r.text.endswith("It says hi.")

def test_promise_about_a_local_file_is_not_turned_into_a_web_search():
    r = run([STOP("I'll search for `repeat_guard.py` across the entire user directory."),
             STOP("I'm searching for repeat_guard.py in the project folder."),
             {"forced": {"tool": "read_local_file", "arguments": {"file_path": "repeat_guard.py"}}}, ANS("Found it.")])
    assert [c[0] for c in r.calls] == ["read_local_file"]                                 # no junk web_search

def test_unkept_promise_falls_back_to_required_tool_choice_when_constrained_output_is_unavailable():
    r = run([STOP("I'll read the file now.")] * 2 + [CALL("read_local_file", {"file_path": "a.md"}), ANS("It says hi.")])
    assert [c[0] for c in r.calls] == ["read_local_file"] and r.errors == []
    assert r.requests[2]["stream"] is False and r.requests[3]["stream"] is False    # constrained call, both formats (fake answers 400)
    assert r.requests[4]["tool_choice"] == "required"
    assert "finish_task" in [t["function"]["name"] for t in r.requests[4]["tools"]]

def test_finish_task_is_the_way_out_when_a_tool_call_is_required():
    r = run([STOP("I'll read the file now.")] * 2 + [{"forced": {"tool": "finish_task", "arguments": {"summary": "Nothing left to do - all done."}}}])
    assert not r.calls and r.text.endswith("Nothing left to do - all done.")

def test_finish_task_is_refused_while_plan_steps_are_open():
    r = run([PLAN(("a", "pending")), ANS("x1"), ANS("x2"), ANS("x3"),
             {"forced": {"tool": "finish_task", "arguments": {"summary": "done!"}}},
             {"forced": {"tool": "web_search", "arguments": {"query": "q"}}}, PLAN(("a", "done")), ANS("Really finished.")])
    assert r.text.endswith("Really finished.") and "done!" not in r.text and [c[0] for c in r.calls] == ["web_search"]

def test_required_tool_choice_unsupported_by_the_server_falls_back_to_nudges():
    r = run([STOP("I'll read the file now.")] * 2 + [{"status": 400, "body": "tool_choice required is not supported"},
                                                      CALL("read_local_file", {"file_path": "a.md"}), ANS("ok then.")])
    assert r.errors == [] and [c[0] for c in r.calls] == ["read_local_file"] and r.text.endswith("ok then.")
    assert r.requests[2]["stream"] is False and r.requests[4]["tool_choice"] == "required" and r.requests[5]["tool_choice"] == "auto"

def test_pending_plan_is_pushed_until_done_and_then_a_tool_call_is_required():
    r = run([PLAN(("a", "pending")), ANS("one"), ANS("two"), ANS("three"),
             {"forced": {"tool": "web_search", "arguments": {"query": "q"}}}, PLAN(("a", "done")), ANS("Finished.")])
    assert r.text.endswith("Finished.") and r.errors == [] and [c[0] for c in r.calls] == ["web_search"]
    assert r.requests[4]["stream"] is False

def test_a_model_that_ignores_every_push_ends_with_an_honest_report_not_an_endless_loop():
    r = run([PLAN(("a", "pending"))] + [ANS(f"Reply number {i} that never acts.") for i in range(14)])
    last = r.requests[-1]
    assert last["tools"] == [] and "going around in circles" in last["messages"][-1]["content"]
    assert r.metrics["rounds"] <= 14 and r.errors == []

def test_bad_plan_is_rejected_with_a_message():
    r = run([CALL("update_plan", {"steps": []}), ANS("fine")])
    assert "Invalid plan" in tool_msgs(r)[0]["content"] and not r.calls

def test_plan_status_normalisation():
    p = Plan(); assert p.set([{"text": "a", "status": "completed"}, "b", {"text": "c", "status": "doing"}, {"text": "d", "status": "in_progress"}]) is None
    assert [s["status"] for s in p.steps] == ["done", "pending", "in_progress", "pending"]
    assert p.next_step() == "b"

# ---- UI liveness: the chat UI hides its indicator while text streams, so the loop must say "think" again ----
def _think_after_text(events):
    """True if a 'think' activity follows a content chunk before the next tool label appears."""
    seen_text = False
    for e in events:
        if e.kind == "content": seen_text = True
        elif e.kind == "activity" and seen_text:
            return e.data == "think"
    return False

def test_think_is_announced_for_every_model_round_including_nudge_rounds():
    r = run([STOP("Let me search for ingco."), CALL(), ANS("Done.")])
    assert r.activities.count("think") >= r.metrics["rounds"]
    assert _think_after_text(r.events)                       # ...and it follows the streamed text immediately

def test_think_is_sent_when_a_tool_call_starts_after_streamed_text():
    r = run([{"content": ["Checking."], "tool_calls": [{"name": "web_search", "arguments": {"query": "q"}}]}, ANS("ok")])
    assert _think_after_text(r.events)

# ====================================================================================================
# persistence: no step budget, workarounds, no endless repeating
# ====================================================================================================

FILE_TOOLS = TOOLS + [tool("write_local_file", {"file_path": S, "content": S}, ["file_path", "content"]),
                      tool("send_file", {"file_path": S}, ["file_path"]),
                      tool("run_shell_command", {"command": S}, ["command"])]
EDIT = lambda n="a": CALL("edit_local_file", {"file_path": f"{n}.py", "old_string": "x", "new_string": "y"})


# ---- no step budget -----------------------------------------------------------------------------
def test_a_long_task_is_never_cut_short_by_a_round_budget():
    steps = [CALL("web_search", {"query": f"step {i}"}) for i in range(25)]      # the old limit was 8 rounds
    r = run(steps + [ANS("All 25 steps done.")])
    assert len(r.calls) == 25 and r.text == "All 25 steps done."
    assert all(q["tools"] for q in r.requests)                                    # tools were offered to the very end


def test_the_optional_safety_ceiling_reports_honestly_instead_of_going_silent():
    r = run([CALL("web_search", {"query": f"s{i}"}) for i in range(3)] + [ANS("Got this far; say continue.")],
            cfg=LoopConfig(max_rounds=3))
    last = r.requests[-1]
    assert last["tools"] == [] and "safety limit of 3" in last["messages"][-1]["content"]
    assert r.text.endswith("Got this far; say continue.")


# ---- blockers: workarounds, never stopping --------------------------------------------------------
def test_failing_tool_gets_a_workaround_playbook_and_the_turn_continues():
    async def ex(n, a):
        return "Error: 'old_string' not found in file: a.py" if n == "edit_local_file" else "ok, written"
    r = run([EDIT("a"), EDIT("b"), EDIT("c"), CALL("write_local_file", {"file_path": "a.py", "content": "new"}),
             ANS("Rewrote the file instead.")], execute=ex, tools=FILE_TOOLS)
    assert [c[0] for c in r.calls] == ["edit_local_file"] * 3 + ["write_local_file"]
    hint = tool_msgs(r, 3)[-1]["content"]
    assert "Blocked: edit_local_file has failed 3 times" in hint and "write_local_file" in hint and "run_shell_command" in hint
    assert r.requests[3]["tools"] and r.text.endswith("Rewrote the file instead.")     # many failures never force an end


def test_eight_failures_no_longer_end_the_turn():
    async def bad(n, a): return "Error: boom"
    r = run([CALL("web_search", {"query": f"q{i}"}) for i in range(10)] + [CALL("read_local_file", {"file_path": "x"}), ANS("Found another way.")],
            execute=bad)
    assert r.text.endswith("Found another way.") and r.metrics["tool_calls"] == 11
    assert "Only after you have tried at least two genuinely different approaches" in tool_msgs(r, 9)[-1]["content"]


def test_an_identical_failing_call_is_not_re_run_forever():
    async def bad(n, a): return "Error: nope"
    r = run([EDIT("a"), EDIT("a"), EDIT("a"), EDIT("a"), ANS("Switching approach.")], execute=bad, tools=FILE_TOOLS)
    assert len(r.calls) == 2                                                          # 3rd/4th identical call short-circuited
    assert "already failed 2 times" in tool_msgs(r)[-1]["content"]


def test_unknown_tool_suggests_the_closest_real_one():
    r = run([CALL("send_files", {"file_path": "a"}), ANS("ok")], tools=FILE_TOOLS)
    assert "Did you mean: send_file" in tool_msgs(r)[0]["content"]


def test_unchanged_world_vs_changed_world_for_failed_calls():
    state = {"made": False}
    async def ex(n, a):
        if n == "write_local_file": state["made"] = True; return "written"
        return "ok" if state["made"] else "Error: File not found: a.py"
    r = run([CALL("read_local_file", {"file_path": "a.py"}), CALL("read_local_file", {"file_path": "a.py"}),
             CALL("write_local_file", {"file_path": "a.py", "content": "hi"}),
             CALL("read_local_file", {"file_path": "a.py"}), ANS("done")], execute=ex, tools=FILE_TOOLS)
    assert [c[0] for c in r.calls] == ["read_local_file", "read_local_file", "write_local_file", "read_local_file"]


def test_looks_failed_catches_refusals_and_no_ops():
    for t in ["Refused: this change would leave x.json as invalid JSON", "No change: new_string is identical",
              "Not a file: foo", "[error reading file: boom]", "Error: x", "Permission denied: y"]:
        assert looks_failed(t), t
    for t in ["Replaced 1 occurrence(s) in a.py.", "MEDIA:out/a.pdf", "Here are the results"]:
        assert not looks_failed(t), t


# ---- "send the file" / "edit the file" really get done ----------------------------------------------
def test_user_asked_to_send_a_file_but_the_model_only_talks_gets_pushed_to_call_send_file():
    r = run([STOP("All set, the report looks great."), CALL("send_file", {"file_path": "report.pdf"}), ANS("Sent it!")],
            messages=[{"role": "user", "content": "Please send me the report file"}], tools=FILE_TOOLS)
    assert [c[0] for c in r.calls] == ["send_file"] and r.text.endswith("Sent it!")
    assert "asked you to send the file" in r.requests[1]["messages"][-1]["content"]


def test_edit_request_is_not_considered_done_without_an_edit_tool():
    r = run([STOP("The function is fine as it is."), EDIT("a"), ANS("Edited it.")],
            messages=[{"role": "user", "content": "edit api.py and fix the loop bug"}], tools=FILE_TOOLS)
    assert [c[0] for c in r.calls] == ["edit_local_file"]


def test_coverage_nudge_is_capped_and_ignores_questions_and_negations():
    r = run([STOP("Nothing to send."), STOP("Still nothing."), STOP("Really nothing here.")],
            messages=[{"role": "user", "content": "send me the file"}], tools=FILE_TOOLS)
    assert not r.calls and r.text.endswith("Really nothing here.")                    # 2 nudges, then the model may finish
    for q in ["How do I send a file?", "don't send the file yet", "what does the edit button do?", "hi"]:
        assert expected_actions(q) == [], q
    assert expected_actions("send me the report as a file")[0][1] == frozenset({"send_file"})


# ---- repeating itself ------------------------------------------------------------------------------
LOOP = ["I'm patching agent_loop.py to redirect the output stream. "] * 20


def test_a_reply_stuck_in_a_loop_is_shown_once_cut_and_retried_with_anti_repeat_sampling():
    r = run([{"content": ["Starting now. "] + LOOP, "finish": "stop"}, ANS("Patched it and verified.")])
    assert r.text.count("I'm patching agent_loop.py to redirect the output stream.") == 1
    assert r.text.endswith("Patched it and verified.")
    assert "repeat_penalty" not in r.requests[0] and r.requests[1]["repeat_penalty"] >= 1.1
    assert r.requests[1]["dry_multiplier"] > 0
    note = r.requests[1]["messages"][-1]["content"]
    assert "Carry on with the next concrete step" in note and "repeating" not in note      # nothing the model can quote back


def test_a_model_that_never_stops_looping_ends_with_an_honest_message():
    r = run([{"content": LOOP, "finish": "stop"}] * 8)
    assert "stuck repeating myself" in r.text and r.errors == []
    assert r.text.count("I'm patching agent_loop.py to redirect the output stream.") == 1


# ---- the exact failure from the chat screenshot ------------------------------------------------------
FIND = tool("find_file", {"query": S}, ["query"])


def test_screenshot_in_progress_narration_and_malformed_action_line_end_in_a_real_call():
    """The model wrote "I'm searching...", "I'm executing find_file..." and "Action: [Sticker: Focused]" and the old
    loop took that for a final answer. Now: the harness gets a real find_file call out of it and the chat is clean."""
    r = run([STOP("I'll search for `repeat_guard.py` within the known safe paths."),
             STOP("I'm searching for `repeat_guard.py` across the entire user directory.\n\n"
                  "I'm executing `find_file` for that script name.\n\nAction: [Sticker: Focused]"),
             {"forced": {"tool": "find_file", "arguments": {"query": "repeat_guard.py"}}},
             ANS("Found it: src/lucy/server/repeat_guard.py.")],
            tools=FILE_TOOLS + [FIND], messages=[{"role": "user", "content": "i meant repeat_guard.py"}])
    assert [c[0] for c in r.calls] == ["find_file"] and r.errors == []
    assert r.text.endswith("Found it: src/lucy/server/repeat_guard.py.")
    assert "executing" not in r.text and "Action:" not in r.text and "Sticker" not in r.text    # no narration clutter
    assert "web_search" not in [c[0] for c in r.calls]                                         # not mistaken for a web search


def test_present_progressive_narration_alone_is_enough_to_trigger_a_push():
    for sentence in ["I'm listing the files in the current directory.", "Checking the directory now.",
                     "Okay, executing find_file for repeat_guard.py."]:
        r = run([STOP(sentence), CALL("find_file", {"query": "x"}), ANS("Done, found it.")], tools=FILE_TOOLS + [FIND])
        assert [c[0] for c in r.calls] == ["find_file"], sentence


def test_ordinary_replies_are_not_mistaken_for_narration():
    for sentence in ["I'm happy to help with that.", "I'm looking forward to it.", "Reading files can be slow.",
                     "I searched the folder and found it.", "Done! The report is in your chat."]:
        r = run([STOP(sentence)], tools=FILE_TOOLS + [FIND])
        assert not r.calls and r.text == sentence and len(r.requests) == 1, sentence
