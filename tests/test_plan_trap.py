"""D1: a plan step nothing can do must not keep a turn alive, and claimed restarts need a tool behind them."""
from _loop_helpers import ANS, CALL, run, tool_msgs
from lucy.server.agent_loop import unbacked_claim


def PLAN(*steps):
    return CALL("update_plan", {"steps": [{"text": t, "status": s} for t, s in steps]})


STUCK = ("recalibrate my inference engine", "pending")


def test_a_step_nothing_can_do_is_closed_and_answered_honestly():
    r = run([PLAN(STUCK), PLAN(STUCK), PLAN(STUCK), PLAN(STUCK), ANS("I could not do that: I have no tool for it.")])
    assert r.text.endswith("no tool for it.") and len(r.requests) == 5 and r.errors == []
    assert "closed as NOT done" in r.requests[-1]["messages"][-1]["content"]


def test_text_between_the_plan_updates_does_not_reset_the_count():
    r = run([PLAN(STUCK), ANS("one"), PLAN(STUCK), ANS("two"), PLAN(STUCK), PLAN(STUCK), ANS("Not done.")])
    assert r.text.endswith("Not done.") and len(r.requests) == 7


def test_a_closed_plan_cannot_be_reopened():
    r = run([PLAN(STUCK), PLAN(STUCK), PLAN(STUCK), PLAN(STUCK), PLAN(STUCK), ANS("Not done.")])
    assert "plan is closed" in tool_msgs(r)[-1]["content"] and r.text.endswith("Not done.")


def test_real_work_between_updates_is_not_a_trap():
    a = ("a", "pending")
    script = []
    for i in range(4):
        script += [PLAN(a), PLAN(a), CALL(a={"query": str(i)})]
    r = run(script + [PLAN(("a", "done")), ANS("Finished.")])
    assert r.text.endswith("Finished.") and len(r.calls) == 4
    assert not any("closed as NOT done" in str(m.get("content")) for m in r.requests[-1]["messages"])


def test_closing_steps_one_by_one_is_progress():
    names = "abcde"
    script = [PLAN(*[(n, "done" if j < i else "pending") for j, n in enumerate(names)]) for i in range(6)]
    r = run(script + [ANS("All done.")])
    assert r.text.endswith("All done.")
    assert not any("closed as NOT done" in str(m.get("content")) for m in r.requests[-1]["messages"])


def test_claimed_restarts_and_pushes_need_a_tool():
    for s in ("I'm restarting the core services now.", "I've recalibrated my inference engine.",
              "I'm executing a command to push the avatar state to the mobile rendering endpoint.",
              "The push is complete."):
        assert unbacked_claim(s, set()), s
        assert unbacked_claim(s, {"update_plan", "avatar_act"}), s
        assert not unbacked_claim(s, {"run_shell_command"}), s


def test_ordinary_talk_is_not_a_claim():
    for s in ("I'm running on the MoE model.", "I can restart the server if you like.", "Is the restart done?",
              "If the update is successful, the server restarts.", "I'm pushing for a better answer."):
        assert not unbacked_claim(s, set()), s
