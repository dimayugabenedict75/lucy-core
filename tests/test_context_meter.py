"""The live context meter: the loop reports the context size after each model call and each tool result."""
from _loop_helpers import run, CALL, ANS


def test_context_is_reported_while_a_tool_turn_runs():
    r = run([CALL(), ANS()])
    seen = [e.data for e in r.events if e.kind == "context"]
    assert len(seen) == 3                                            # model call, tool result, model call
    assert 0 < seen[0]["tokens"] < seen[1]["tokens"] and seen[0]["limit"] > 0 and seen[0]["level"] == "ok"
