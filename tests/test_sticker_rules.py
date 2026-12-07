"""V5 B9: stickers are an occasional extra. One per reply at most, a sticker after the answer ends the turn (no
second round that writes the answer again: the evals showed "Jasmine. Jasmine. Jasmine."), the sticker tool is no
longer in every prompt, and there are no stickers while the avatar is open."""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from _loop_helpers import run, tool, CALL, ANS, S, TOOLS  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[1]
STICKER = tool("send_sticker", {"emotion": S, "theme": S}, ["emotion"])


async def _sticker(n, a):
    return "MEDIA:Lucy/Lucy_Core/assets/stickers/Dark/Happy.png" if n == "send_sticker" else f"result of {n}"


def _answer_then(calls):
    """A round with the answer AND tool calls (what the 12B did: 'Jasmine.' + send_sticker)."""
    return {"content": ["Jasmine."], "tool_calls": [{"name": n, "arguments": a} for n, a in calls]}


def test_a_sticker_after_the_answer_ends_the_turn():
    r = run([_answer_then([("send_sticker", {"emotion": "Happy"})]), ANS("Jasmine."), ANS("Jasmine.")],
            execute=_sticker, tools=TOOLS + [STICKER])
    assert r.text.count("Jasmine.") == 1                 # said once, not again after the sticker
    assert len(r.requests) == 1 and r.metrics["rounds"] == 1


def test_only_one_sticker_per_reply():
    script = [CALL("send_sticker", {"emotion": "Happy"}),                     # no answer yet: the turn goes on
              {"tool_calls": [{"name": "send_sticker", "arguments": {"emotion": "Silly"}}]},
              ANS("Done.")]
    r = run(script, execute=_sticker, tools=TOOLS + [STICKER])
    media = [e.data for e in r.events if e.kind == "media"]
    assert len(media) == 1                                                    # the second one was not sent
    results = [m["content"] for m in r.msgs if m.get("role") == "tool"]
    assert len(results) == 2 and "already has its sticker" in results[1]


def test_a_real_tool_after_the_answer_still_runs_on():
    """Only reactions end a turn early: real work after some text continues as before."""
    r = run([_answer_then([("web_search", {"query": "q"})]), ANS("Found it.")], tools=TOOLS + [STICKER])
    assert r.calls == [("web_search", {"query": "q"})] and "Found it." in r.text


def test_the_sticker_tool_is_not_in_every_prompt():
    from lucy.tools import routing as RT
    assert "send_sticker" not in RT.ALWAYS
    assert "send_sticker" not in RT.select_tools("hi, how are you?")
    assert "send_sticker" in RT.select_tools("send me a sticker!")
    assert "send_sticker" in RT.select_tools("react with an emoji")


def test_descriptions_and_persona_say_optional_and_none_with_the_avatar():
    media = (ROOT / "src/lucy/tools/media.py").read_text(encoding="utf-8")
    assert "OPTIONAL, and rare: most replies have NO sticker" in media
    persona = (ROOT / ".core/personas/lucy.md").read_text(encoding="utf-8")
    assert "An occasional extra, not a habit" in persona and "core functional tool" not in persona
    engine = (ROOT / "src/lucy/server/chat_engine.py").read_text(encoding="utf-8")
    assert 'denied = set(denied) | {"send_sticker"}' in engine           # avatar open: her face shows the feeling
    api = (ROOT / "src/lucy/server/api.py").read_text(encoding="utf-8")
    assert '    tool_names.add("send_sticker")\n' not in api                # skills no longer pull it in


def test_no_sticker_while_one_was_sent_in_her_last_few_replies():
    """V5 B9 (after the second quick evals): stickers still came in almost every reply, so a cooldown per chat."""
    from lucy.server.agent_loop import AgentLoop
    r_with = run([CALL("send_sticker", {"emotion": "Happy"}), ANS("Done.")], execute=_sticker, tools=TOOLS + [STICKER])
    assert len([e for e in r_with.events if e.kind == "media"]) == 1
    old = getattr(AgentLoop, "sticker_cooldown", None)
    AgentLoop.sticker_cooldown = True                     # as chat_engine sets it when a recent reply had one
    try:
        r = run([CALL("send_sticker", {"emotion": "Happy"}), ANS("Done.")], execute=_sticker, tools=TOOLS + [STICKER])
    finally:
        if old is None:
            del AgentLoop.sticker_cooldown
        else:
            AgentLoop.sticker_cooldown = old
    assert [e for e in r.events if e.kind == "media"] == []
    assert "sent a sticker very recently" in [m["content"] for m in r.msgs if m.get("role") == "tool"][0]


def test_chat_engine_reads_the_cooldown_from_the_chat_history():
    src = (ROOT / "src/lucy/server/chat_engine.py").read_text(encoding="utf-8")
    assert "agent.sticker_cooldown = _recent_sticker(session_id)" in src
    assert "STICKER_COOLDOWN_REPLIES = 4" in src and '\'"kind": "sticker"\' in r[0]' in src
