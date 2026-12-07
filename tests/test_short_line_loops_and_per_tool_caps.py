"""Loops the 12B fell into (2026-12-04): the same short list line ("Time: 9:00 PM", "**") over and over, and nine
send_sticker calls in one reply. The repeat guard now catches short repeated lines and markup-only lines, and some
tools may only be used a set number of times per reply (send_sticker once, avatar_act three times)."""
from lucy.server.repeat_guard import RepeatGuard
from lucy.server.turn_guards import PER_TOOL_DEFAULT, TurnGuard, TurnLimits

LOOP = ("I've set a daily reminder for your meds.\n- **Time:** 9:00 PM\n- **Frequency:** Every day\n"
        + "- **Time:** 9:00 PM\n- **\n" * 6)


def _stream(text, chunk=3):
    g = RepeatGuard()
    g.begin_round()
    out = ""
    for i in range(0, len(text), chunk):
        out += g.feed(text[i:i + chunk])
        if g.tripped:
            break
    return out + g.flush(), g


def test_the_screenshot_loop_is_cut_and_never_shown_twice_more():
    out, g = _stream(LOOP)
    assert g.tripped                                              # the loop asks for a cut + anti-repeat retry
    assert out.count("9:00 PM") <= 2 and out.count("- **\n") <= 1
    assert out.startswith("I've set a daily reminder for your meds.")


def test_normal_lists_tables_and_short_answers_pass_untouched():
    for t in ("Shopping list:\n- milk\n- eggs\n- milk\n**Bold** note here.\nDone.\n",
              "| a | b |\n|---|---|\n| 1 | 2 |\n| 3 | 4 |\n",
              "Done. Done. Done. Done.\nYes.\nYes.\nYes.\n",
              "Step one: open it\nStep two: save it\nStep three: close it\n"):
        out, g = _stream(t)
        assert out == t and not g.tripped, t


def test_a_short_line_may_appear_twice_but_not_three_times():
    out, g = _stream("Reminder at 9:00 PM\nok then\nReminder at 9:00 PM\nfine\nReminder at 9:00 PM\nend\n")
    assert out.count("Reminder at 9:00 PM") == 2 and g.dropped == 1


def test_one_sticker_per_reply():
    t = TurnGuard(TurnLimits(40, 0, 15, 10))                       # positional, as agent_loop builds it
    assert t.check("send_sticker", {"name": "happy"}) is None
    refusal = t.check("send_sticker", {"name": "wave"})
    assert refusal and "once per reply" in refusal
    assert PER_TOOL_DEFAULT["send_sticker"] == 1
    for _ in range(3):
        assert t.check("avatar_act", {"emotion": "happy"}) is None
    assert "3 times" in t.check("avatar_act", {"emotion": "sad"})
    assert t.check("web_search", {"query": "x"}) is None          # other tools keep the general limit


def test_the_loop_refuses_the_second_sticker():
    import pytest
    pytest.importorskip("httpx")
    from _loop_helpers import ANS, CALL, run, tool, S
    tools = [tool("send_sticker", {"name": S}, ["name"])]
    r = run([CALL("send_sticker", {"name": "happy"}), CALL("send_sticker", {"name": "happy"}),
             CALL("send_sticker", {"name": "wave"}), ANS("Reminder set!")], tools=tools)
    assert [c for c in r.calls if c[0] == "send_sticker"] == [("send_sticker", {"name": "happy"})]
    assert "Reminder set!" in r.text
