"""The folded "steps" list: the tools she used; what she says stays in the reply."""
from _loop_helpers import ANS, CALL, run


def steps(r):
    return [e.data for e in r.events if e.kind == "step"]


def test_each_tool_round_is_announced_before_it_runs():
    r = run([CALL("web_search", {"query": "weather"}), ANS("Sunny.")])
    assert steps(r) == [{"tools": ["web_search: weather"]}]
    kinds = [e.kind for e in r.events]
    assert kinds.index("step") < len(kinds) - 1 - kinds[::-1].index("content") and r.text.endswith("Sunny.")


def test_a_reply_without_tools_has_no_steps():
    assert steps(run([ANS("Hello.")])) == []
