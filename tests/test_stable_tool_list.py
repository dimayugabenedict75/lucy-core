"""V6 B2: one stable tool list per chat, and the coding / office notes next to the message, so the start of the prompt
stays the same from turn to turn and llama-server reuses its cache (session 8 measured 25-48 s re-reads on the 12B)."""
from pathlib import Path

import pytest

from lucy.server import speed_probe as P
from lucy.server.tool_sets import ToolSets
from lucy.tools import routing as RT

ROOT = Path(__file__).resolve().parents[1]
ORDER = ["read_local_file", "write_local_file", "edit_local_file", "remember", "recall_memory", "search_conversations",
         "web_search", "web_extract", "list_local_files", "find_file", "send_file", "set_reminder", "manage_reminders",
         "send_sticker", "run_shell_command", "docx_create", "office_render", "github"]


def test_the_first_list_is_core_plus_the_message_in_the_canonical_order():
    s = ToolSets()
    got = s.for_turn("c1", "lucy-4b", RT.CORE_4B, ["read_local_file", "docx_create"], ORDER)
    assert got == [n for n in ORDER if n in set(RT.CORE_4B) | {"docx_create"}]


def test_later_needs_are_appended_and_nothing_ever_moves_or_goes():
    s = ToolSets()
    t1 = s.for_turn("c1", "lucy-4b", RT.CORE_4B, list(RT.ALWAYS), ORDER)
    t2 = s.for_turn("c1", "lucy-4b", RT.CORE_4B, list(RT.ALWAYS) + ["docx_create", "office_render"], ORDER)
    t3 = s.for_turn("c1", "lucy-4b", RT.CORE_4B, list(RT.ALWAYS), ORDER)       # the next message needs nothing new
    assert t2 == t1 + ["docx_create", "office_render"] and t3 == t2
    s.add("c1", "lucy-4b", ["github"])                                           # pulled in with tool_search
    assert s.for_turn("c1", "lucy-4b", RT.CORE_4B, [], ORDER) == t2 + ["github"]


def test_a_new_tool_goes_at_the_end_even_when_it_sorts_earlier():
    """Sorting new tools into place would move every tool after them: still a changed prompt."""
    s = ToolSets()
    order = ["analyze_image"] + ORDER                          # comes FIRST in the canonical order
    t1 = s.for_turn("c1", "lucy-4b", RT.CORE_4B, [], order)
    t2 = s.for_turn("c1", "lucy-4b", RT.CORE_4B, ["analyze_image"], order)
    assert t2 == t1 + ["analyze_image"]


def test_each_chat_and_each_model_has_its_own_list():
    s = ToolSets()
    a = s.for_turn("c1", "lucy-4b", RT.CORE_4B, ["docx_create"], ORDER)
    b = s.for_turn("c2", "lucy-4b", RT.CORE_4B, [], ORDER)
    c = s.for_turn("c1", "lucy-12b", RT.CORE_12B, [], ORDER)
    assert "docx_create" in a and "docx_create" not in b and "docx_create" not in c
    assert "run_shell_command" in c and "run_shell_command" not in a


def test_old_chats_are_forgotten_beyond_the_limit():
    s = ToolSets(max_chats=3)
    for i in range(5):
        s.for_turn(f"c{i}", "m", RT.CORE_4B, [], ORDER)
    assert s.current("c0", "m") == [] and s.current("c4", "m")


def test_the_core_sets_per_model():
    assert RT.core_tools("lucy-12b") == RT.CORE_12B and RT.core_tools("lucy-4b") == RT.CORE_4B
    assert RT.core_tools(None) == RT.CORE_4B
    assert set(RT.ALWAYS) <= set(RT.CORE_4B) <= set(RT.CORE_12B)
    assert len(RT.CORE_4B) <= 15                       # the small model never starts with more than it used to (15)
    for dev in ("run_shell_command", "apply_patch", "run_tests", "git"):
        assert dev in RT.CORE_12B and dev not in RT.CORE_4B


def test_a_stable_list_is_what_the_speed_probe_calls_unchanged():
    """The measured problem, in miniature: the same chat, a new message -> the probe sees no tool change."""
    P.reset()
    s = ToolSets()
    tools = lambda names: [{"type": "function", "function": {"name": n}} for n in names]       # noqa: E731
    hist = [{"role": "system", "content": "persona"}, {"role": "user", "content": "hi"}]
    P.Call("Lucy 4B", hist, tools(s.for_turn("c", "m", RT.CORE_4B, list(RT.ALWAYS), ORDER)), None, 1)
    hist2 = hist + [{"role": "assistant", "content": "hey"}, {"role": "user", "content": "what is 12 x 7?"}]
    r = P.Call("Lucy 4B", hist2, tools(s.for_turn("c", "m", RT.CORE_4B, list(RT.ALWAYS), ORDER)), None, 2).result()
    assert r["tools_changed"] is False


# ------------------------------------------------------------------------------------- wiring (source checks)
def test_tools_for_turn_uses_the_chats_list_in_its_own_order():
    src = (ROOT / "src/lucy/server/chat_engine.py").read_text(encoding="utf-8")
    body = src[src.index("def _tools_for_turn("):src.index("def _current_model_id(")]
    assert "_api._tool_sets.SETS.for_turn(session_id, model_id, _api._routing.core_tools(model_id), wanted, order)" in body
    assert "for n in keep if n in by_name and n not in denied" in body            # the chat's order, not TOOLS order
    assert "_sticky_tool_names(" not in body                                       # the old 3-turn window is gone
    assert "cat.picked =" in body


def test_coding_and_office_notes_sit_right_before_the_message():
    src = (ROOT / "src/lucy/server/chat_engine.py").read_text(encoding="utf-8")
    body = src[src.index("async def _stream_response("):src.index("_tts_filter = ")]
    for note in ("CODING_ADDENDUM", "office_guidance()"):
        part = body[:body.index(note)]
        at = part[part.rindex("_at = "):]
        assert 'm.get("role") == "user"' in at and "max(" in at, note           # the LAST user message
        assert 'm.get("role") != "system"' not in at, note                      # not "after the system blocks"
    assert 'getattr(_catalog, "picked", None)' in body


def test_tools_pulled_in_mid_turn_join_the_chats_list():
    src = (ROOT / "src/lucy/server/chat_engine.py").read_text(encoding="utf-8")
    body = src[src.index("def _note_added_tools("):src.index("def _mcp_for_turn(")]
    assert "_api._tool_sets.SETS.add(session_id, _current_model_id(), names)" in body


# ------------------------------------------------------------------------------------- with the real api (PC)
def test_the_real_tools_for_turn_keeps_one_list_per_chat(monkeypatch):
    pytest.importorskip("fastapi")
    from lucy.server import api
    monkeypatch.setattr(api._chat_engine, "_current_model_id", lambda: "lucy-4b")
    names = lambda text, sid: [t["function"]["name"] for t in api._tools_for_turn(              # noqa: E731
        [{"role": "system", "content": "s"}, {"role": "user", "content": text}], None, sid)[0]]
    a = names("hi", "stable-1")
    b = names("make a word document about tea", "stable-1")
    c = names("thanks!", "stable-1")
    assert a[-1] == b[-1] == c[-1] == "tool_search"
    assert b[:len(a) - 1] == a[:-1] and "docx_create" in b and c == b
    monkeypatch.setattr(api._chat_engine, "_current_model_id", lambda: "lucy-12b")
    d = names("thanks!", "stable-1")                                               # the 12B: its own list
    assert "run_shell_command" in d and "docx_create" not in d


# ------------------------------------------------------------------------------------- routing reads the user only
def test_routing_ignores_the_harness_note_with_recalled_facts():
    """Session 8 on the user's PC: the list still grew 17 -> 23 -> 28 -> 42 in a 6-turn chat. The recalled facts
    appended to the message (they change every turn) were pulled into routing."""
    note = ("\n\n[Harness note - internal, do not mention or quote it] Context for this message:\n"
            "- Benny keeps his notes in Google Docs and runs pytest on his python repo every day\n"
            "- Benny made a PowerPoint deck for work")
    plain = RT.select_tools("What is 12 times 7?")
    assert RT.select_tools("What is 12 times 7?" + note) == plain
    assert RT.user_words("hi" + note) == "hi" and RT.user_words("no note here") == "no note here"
    hist = [{"role": "user", "content": "thanks" + note}]
    assert RT.select_tools("ok", hist) == RT.select_tools("ok", [{"role": "user", "content": "thanks"}])


def test_tools_for_turn_strips_the_note_before_routing():
    src = (ROOT / "src/lucy/server/chat_engine.py").read_text(encoding="utf-8")
    body = src[src.index("def _tools_for_turn("):src.index("def _current_model_id(")]
    assert body.index("_api._routing.user_words(text)") < body.index("_api._routing.select_tools(text, history")


def test_a_folder_called_docs_is_not_google_drive():
    """Session 8: the speed test's "List three file names in the folder .../docs" added the Drive family."""
    assert "list_drive_files" not in RT.select_tools("List three file names in the folder C:/Lucy/docs")
    assert "list_drive_files" not in RT.select_tools("check the docs for the API")
    assert "list_drive_files" in RT.select_tools("find the budget doc on my google drive")
    assert "create_google_doc" in RT.select_tools("make a gdoc with my notes")
