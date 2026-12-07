"""Lucy controls her face (plan V4 phase 2): [emotion:x] / [gesture:y] tags cut out of the reply and turned into
actions (server/avatar_tags.py), actions riding along with the speech so they fire when those words are heard
(speech_pipeline.mark), the avatar_act tool, act() -> the bridge API, and a whole chat turn with a fake model."""
import asyncio
import json

import pytest

from lucy.server import avatar_tags as T
from lucy.server import speech_pipeline as S


def _run(tokens):
    f = T.AvatarTagFilter()
    out = [f.feed(t) for t in tokens] + [f.flush()]
    return "".join(o[0] for o in out), [a for o in out for a in o[1]]


def test_tags_are_cut_out_even_when_split_across_tokens():
    text, acts = _run(["Yay! [emo", "tion:jo", "y] We did it", ". [gesture:nod] Next step."])
    assert text == "Yay! We did it. Next step." and acts == [{"emotion": "joy"}, {"gesture": "nod"}]


def test_synonyms_unknown_names_and_ordinary_brackets():
    assert _run(["[emotion:Embarrassed] oh"]) == ("oh", [{"emotion": "shy"}])
    assert _run(["[mood: excited] yes"]) == ("yes", [{"emotion": "joy"}])
    assert _run(["[gesture:happy] hi"]) == ("hi", [{"emotion": "happy"}])          # she meant an emotion
    assert _run(["[emotion:wizard] hm"]) == ("hm", [])                             # unknown: dropped, not shown
    for code in ("array[0] = 5", "see [1] and [link](x)", "a [ b"):
        assert _run([code]) == (code, []), code
    assert T.strip_tags("a [emotion:sad] b [gesture:wave]") == "a  b "


def test_a_tag_left_open_at_the_end_is_shown_as_text():
    assert _run(["The list [gesture"]) == ("The list [gesture", [])


def test_the_prompt_names_every_emotion_and_the_4b_is_livelier():
    calm, lively = T.prompt_block("lucy-12b"), T.prompt_block("lucy-4b")
    for name in T.EMOTIONS + T.GESTURES:
        assert name in calm
    assert "freely" in lively and "freely" not in calm and "avatar_act" in calm


def test_actions_come_right_before_the_words_they_belong_to():
    async def synth(text):
        yield "media:" + text[:6]

    async def go():
        p = S.SpeechPipeline(synth, min_chars=10)
        p.feed("Hello there. ")
        p.mark({"emotion": "surprised"})
        p.feed("Wait, really? That is amazing news. ")
        p.mark({"gesture": "nod"})
        p.feed("Yes indeed it is.")
        return [m async for m in p.finish()]
    out = asyncio.run(go())
    assert out == ["media:Hello ", {"emotion": "surprised"}, "media:Wait, ", {"gesture": "nod"}, "media:Yes in"]


def test_an_action_without_words_still_comes_out():
    async def synth(text):
        yield "media"

    async def go():
        p = S.SpeechPipeline(synth)
        p.mark({"emotion": "happy"})
        return [m async for m in p.finish()]
    assert asyncio.run(go()) == [{"emotion": "happy"}]


def test_act_talks_to_the_bridge(monkeypatch):
    from lucy.server import avatar_control as A
    calls = []

    async def call(method, path, json=None, timeout=5.0):
        calls.append((method, path, json))
        return {"ok": True}
    monkeypatch.setattr(A.avatar, "running", lambda: True)
    monkeypatch.setattr(A.avatar, "call", call)
    r = asyncio.run(A.act({"emotion": "Blushing", "seconds": 4, "intensity": 0.8, "gesture": "nodding",
                           "expression": "Toggle - Crying", "expression_action": "on", "look": "left"}))
    assert r["ok"] is True
    assert ("POST", "/api/emotion", {"name": "shy", "intensity": 0.8, "duration_ms": 4000.0}) in calls
    assert ("POST", "/api/gesture", {"name": "nod"}) in calls
    assert ("POST", "/api/expressions/Toggle%20-%20Crying/activate", {}) in calls
    assert ("POST", "/api/look", {"mode": "point", "x": -0.7, "y": 0.0}) in calls
    bad = asyncio.run(A.act({"emotion": "wizard"}))
    assert bad["ok"] is False and "unknown emotion" in bad["emotion"]["error"]
    monkeypatch.setattr(A.avatar, "running", lambda: False)
    assert asyncio.run(A.act({"emotion": "happy"}))["ok"] is False


def test_the_tool(monkeypatch):
    from lucy.tools import avatar as tool
    from lucy.server import avatar_control as A
    assert tool.SCHEMA["function"]["name"] == "avatar_act" and tool.TIER == "read"
    assert asyncio.run(tool.handler({}, None)).startswith("Nothing to do")
    seen = []

    async def act(a):
        seen.append(a)
        return {"ok": True, "expression": {"ok": True}}
    monkeypatch.setattr(A, "act", act)
    out = asyncio.run(tool.handler({"expression": "Blush", "expression_action": "on"}, None))
    assert "done" in out and seen == [{"expression": "Blush", "expression_action": "on"}]


# ---------------------------------------------------------------------------------------------- a whole turn
def test_a_chat_turn_with_the_avatar_open(monkeypatch):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    from lucy.server import api
    from _loop_helpers import ANS, Brain, start_server
    srv = start_server()
    monkeypatch.setattr(api, "_BRAIN", Brain(srv.server_address[1]))
    try:
        srv.script = [ANS("[emotion:joy] That is wonderful! [gesture:nod] Congratulations."), ANS("spare")]
        events = []
        with TestClient(api.app).stream("POST", "/api/chat", headers={"X-API-Key": api.DEV_API_KEY},
                                        json={"message": "I got the job!", "session_id": "face-tags",
                                              "stream": True, "avatar_open": "true"}) as r:
            for line in r.iter_lines():
                if line.startswith("data: ") and line[6:] != "[DONE]":
                    try:
                        events.append(json.loads(line[6:]))
                    except ValueError:
                        pass
        text = "".join(e["content"] for e in events if isinstance(e, dict) and isinstance(e.get("content"), str))
        acts = [e["avatar_act"] for e in events if isinstance(e, dict) and "avatar_act" in e]
        assert "[emotion" not in text and "That is wonderful!" in text and "Congratulations." in text
        assert [a.get("emotion") or a.get("gesture") for a in acts] == ["joy", "nod"]
        sys_notes = [m["content"] for m in srv.requests[0]["messages"] if m["role"] == "system"]
        assert any("LUCY AVATAR" in n for n in sys_notes)                     # the prompt taught the tags
        saved = api._conn.execute("SELECT content FROM messages WHERE session_id='face-tags' AND role='assistant'"
                                  ).fetchone()
        assert saved and "[emotion" not in saved[0]
    finally:
        srv.shutdown()
        api._delete_session_db("face-tags")


def test_a_sticker_she_types_out_becomes_her_face():
    """V5 C: stickers are off while the avatar is open; a '[sticker:happy]' she writes anyway is a face, not text."""
    from lucy.server.avatar_tags import AvatarTagFilter, strip_tags
    f = AvatarTagFilter()
    text, acts = f.feed("Everything is running clean.\n\n[sticker:happy]")
    rest, more = f.flush()
    assert "[sticker" not in text + rest and acts + more == [{"emotion": "happy"}]
    assert strip_tags("Ok. [sticker:thinking]").strip() == "Ok."
