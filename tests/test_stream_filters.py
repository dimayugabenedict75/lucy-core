"""Filters on the model's output stream: text-format tool calls recovered from prose, the repeat guard, and the TTS (voice) filter."""
import json, pathlib, sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src/lucy/server"))
from text_tool_calls import TextToolCallFilter  # noqa: E402
from repeat_guard import RepeatGuard  # noqa: E402
from tts_filter import TTSStreamFilter, clean_for_speech, scrub_paths  # noqa: E402


# ====================================================================================================
# text-format tool calls
# ====================================================================================================

TTC_TOOLS = [
 {"function": {"name": "web_search", "parameters": {"type": "object", "required": ["query"],
    "properties": {"query": {"type": "string"}, "limit": {"type": "integer"}}}}},
 {"function": {"name": "edit_local_file", "parameters": {"type": "object", "required": ["file_path"],
    "properties": {"file_path": {"type": "string"}, "old_string": {"type": "string"}, "new_string": {"type": "string"}, "replace_all": {"type": "boolean"}}}}},
 {"function": {"name": "send_tts", "parameters": {"type": "object", "properties": {"text": {"type": "string"}}}}},
]

def run_ttc(text, step=1):
    f = TextToolCallFilter(TTC_TOOLS); shown = ""
    for i in range(0, len(text), step): shown += f.feed(text[i:i+step])
    shown += f.finish()
    return f, shown

def ttc_args(c): return json.loads(c["arguments"])

def test_user_example_kwargs_and_no_leak():
    for step in (1, 3, 1000):
        f, shown = run_ttc('Sure, let me look that up.\nAction: web_search(query="latest GPU news", limit=3)', step)
        assert shown.rstrip() == "Sure, let me look that up.", repr(shown)
        c = f.calls(); assert len(c) == 1 and c[0]["name"] == "web_search"
        assert ttc_args(c[0]) == {"query": "latest GPU news", "limit": 3}

def test_json_arg_and_positional_and_bare():
    f, _ = run_ttc('Action: web_search({"query": "cats", "limit": 2})'); assert ttc_args(f.calls()[0]) == {"query": "cats", "limit": 2}
    f, _ = run_ttc('Action: web_search("dog food")'); assert ttc_args(f.calls()[0]) == {"query": "dog food"}
    f, _ = run_ttc('Action: web_search(query: "x y", limit: 4)'); assert ttc_args(f.calls()[0]) == {"query": "x y", "limit": 4}

def test_react_two_line():
    f, shown = run_ttc('Action: web_search\nAction Input: {"query": "rtx 5090"}')
    assert shown == "" and ttc_args(f.calls()[0]) == {"query": "rtx 5090"}

def test_edit_local_file_multiline_triple_quotes():
    t = 'Action: edit_local_file(file_path="C:/x/a.py", old_string="""def f():\n    return (1)\n""", new_string="def f(): return 2", replace_all=False)'
    f, _ = run_ttc(t, 5); a = ttc_args(f.calls()[0])
    assert a["old_string"] == "def f():\n    return (1)\n" and a["replace_all"] is False and a["file_path"] == "C:/x/a.py"

def test_tool_call_xml_mistral_and_function_xml():
    f, _ = run_ttc('<tool_call>{"name": "web_search", "arguments": {"query": "a"}}</tool_call>'); assert ttc_args(f.calls()[0]) == {"query": "a"}
    f, _ = run_ttc('[TOOL_CALLS][{"name": "web_search", "arguments": {"query": "b"}}]'); assert ttc_args(f.calls()[0]) == {"query": "b"}
    f, _ = run_ttc('<function=web_search><parameter=query>c</parameter><parameter=limit>7</parameter></function>')
    assert ttc_args(f.calls()[0]) == {"query": "c", "limit": 7}

def test_multiple_calls_and_dedupe():
    f, _ = run_ttc('Action: web_search(query="a")\nAction: send_tts(text="hi")\nAction: web_search(query="a")')
    assert [c["name"] for c in f.calls()] == ["web_search", "send_tts"]

def test_normal_text_is_untouched():
    for t in ("The Action: items list is below.", "Take action: now!", "Use <b>bold</b> and [1] refs, a < b.",
              "Action: Run the tests first.", "I will use web_search later."):
        f, shown = run_ttc(t, 2); assert shown == t and not f.tripped and f.calls() == [], t

def test_truncated_call_is_not_run_and_text_is_recoverable():
    f, shown = run_ttc('Okay.\nAction: web_search(query="cut off here')
    assert f.tripped and f.calls() == [] and f.held_text.startswith("Action: web_search")
    assert shown == "Okay.\n"

def test_unknown_tool_is_surfaced_not_executed():
    # parsed so the agent loop can answer "Unknown tool ..."; only names in the schema are ever run
    f, _ = run_ttc('<tool_call>{"name": "rm_rf", "arguments": {}}</tool_call>'); assert [c["name"] for c in f.calls()] == ["rm_rf"]
    f, _ = run_ttc('<tool_call>{"name": "rm", "arguments": {}}</tool_call>'); assert f.calls() == []   # not even tool-shaped

def test_markdown_wrapped_action_and_hallucinated_tool():
    src = 'I\'ll streamline the output.\n\n**Action:** `send_sticker(emotion="Attuned", theme="Dark")`'
    for step in (1, 4, 999):
        f, shown = run_ttc(src, step)
        assert shown.rstrip() == "I'll streamline the output." and "*" not in shown, repr(shown)
        c = f.calls(); assert len(c) == 1 and c[0]["name"] == "send_sticker" and ttc_args(c[0]) == {"emotion": "Attuned", "theme": "Dark"}
    f, shown = run_ttc("**Action:** `web_search(query=\"x\")`"); assert f.calls()[0]["name"] == "web_search" and shown == ""
    f, shown = run_ttc("The Action: items are below."); assert shown == "The Action: items are below." and not f.tripped


def test_bare_tool_call_at_line_start_is_recovered_at_every_chunk_size():
    T2 = TTC_TOOLS + [{"function": {"name": "send_sticker", "parameters": {"type": "object", "required": ["emotion"],
                   "properties": {"emotion": {"type": "string"}, "theme": {"type": "string"}}}}}]
    def go(text, step):
        f = TextToolCallFilter(T2); shown = ""
        for i in range(0, len(text), step): shown += f.feed(text[i:i+step])
        return f, shown + f.finish()
    for src in ('Here you go!\nsend_sticker{"emotion": "Happy", "theme": "Dark"}', 'Here you go!\nsend_sticker(emotion="Happy", theme="Dark")'):
        for step in (1, 2, 6, 999):
            f, shown = go(src, step); c = f.calls()
            assert shown == "Here you go!\n" and len(c) == 1 and c[0]["name"] == "send_sticker" and ttc_args(c[0]) == {"emotion": "Happy", "theme": "Dark"}, (src, step, shown)
    for prose in ("so, stickers are fun. send_this isn't one", "I will remember that, the send_sticker tool is great."):
        for step in (1, 7): f, shown = go(prose, step); assert shown == prose and not f.tripped


def test_snake_case_call_in_the_middle_of_a_sentence_is_recovered_too():
    T2 = TTC_TOOLS + [{"function": {"name": "send_sticker", "parameters": {"type": "object", "required": ["emotion"], "properties": {"emotion": {"type": "string"}}}}}]
    for step in (1, 3, 999):
        f = TextToolCallFilter(T2); shown = ""
        src = 'Sure thing, send_sticker{"emotion": "Sad"} sending it now.'
        for i in range(0, len(src), step): shown += f.feed(src[i:i+step])
        shown += f.finish(); c = f.calls()
        assert shown == "Sure thing, " and [x["name"] for x in c] == ["send_sticker"] and ttc_args(c[0]) == {"emotion": "Sad"}, (step, shown)
    f = TextToolCallFilter(T2); out = f.feed("I like my_send_sticker{x} naming.") + f.finish(); assert out == "I like my_send_sticker{x} naming." and not f.tripped

# ====================================================================================================
# repeat guard
# ====================================================================================================

def rg_stream(text, g, n=3):
    out = ""
    for i in range(0, len(text), n):
        out += g.feed(text[i:i + n])
        if g.tripped:
            break
    return out + g.flush()


def test_loop_is_cut_after_the_first_copy():
    g = RepeatGuard(); g.begin_round()
    out = rg_stream("I'm waiting for the **agent loop** to settle.\n\n" * 19, g)
    assert out.count("settle") == 1 and g.tripped and g.dropped == 3


def test_normal_text_passes_untouched_and_without_delay():
    g = RepeatGuard(); g.begin_round()
    text = "First sentence here that is long enough. Second one is different. Third is also unique and fairly long."
    assert rg_stream(text, g) == text and not g.tripped
    g.begin_round()
    assert g.feed("A brand new sentence that starts differently") != ""          # released while streaming


def test_short_phrases_may_repeat():
    g = RepeatGuard(); g.begin_round()
    t = "Done. Done. Done. Done.\nYes.\nYes.\nYes.\n"
    assert rg_stream(t, g) == t


def test_code_blocks_are_ignored():
    g = RepeatGuard(); g.begin_round()
    t = "```js\n" + "console.log('the same long line again');\n" * 5 + "```\n"
    assert rg_stream(t, g) == t and g.dropped == 0


def test_memory_spans_rounds_but_only_same_round_repeats_trip():
    g = RepeatGuard(); g.begin_round()
    s = "I will check the configuration file now. Then I will report back to you. And finish the work."
    assert rg_stream(s, g) == s
    g.begin_round()
    assert rg_stream(s, g) == "" and g.dropped == 3 and not g.tripped               # hidden, but not a "loop"


def test_partial_repeat_is_held_then_released_when_it_diverges():
    g = RepeatGuard(); g.begin_round()
    g.feed("I am going to open the file and read it carefully. ")
    out = g.feed("I am going to open the door instead of that. ")
    out += g.flush()
    assert "door" in out


def test_tripped_guard_ignores_further_input():
    g = RepeatGuard(); g.begin_round()
    rg_stream("Same long sentence repeated over and over again.\n" * 6, g)
    assert g.tripped and g.feed("more") == ""

# ====================================================================================================
# TTS / voice filter
# ====================================================================================================

def tts_stream(text, step=1):
    f = TTSStreamFilter(); out = ""
    for i in range(0, len(text), step): out += f.feed(text[i:i+step])
    return out + f.flush()

def spoken(text, step=1):
    return " ".join(clean_for_speech(tts_stream(text, step)).split())

TTS_SCREENSHOT = (
    "You're right.\n\n"
    "I'm defaulting to the **TTS output** when I should just be delivering the text and letting the interface handle the audio.\n\n"
    "I've been treating the `send_tts` call as part of the *response*, rather than just a *side effect* of my thinking.\n\n"
    "I'll streamline the output. Less meta-commentary, more direct delivery.\n\n"
    '**Action:** `send_sticker(emotion="Attuned", theme="Dark")`\n'
    "MEDIA:C:/Users/dimay/Lucy/Lucy_Core/assets/stickers/Dark/Attuned.png")

def test_exact_screenshot_case_every_chunk_size():
    for step in (1, 2, 3, 7, 50, 10000):
        t = spoken(TTS_SCREENSHOT, step)
        assert "Action" not in t and "send_sticker" not in t and "Attuned" not in t and "MEDIA" not in t, (step, t)
        assert "C:" not in t and "Users" not in t and "png" not in t and "Dark" not in t, (step, t)
        assert t.startswith("You're right. I'm defaulting to the TTS output when I should just be delivering")
        assert t.endswith("Less meta-commentary, more direct delivery."), (step, t)
        assert "send tts call" in t                      # prose mentions of a tool name are still spoken

def test_action_variants_are_dropped_but_surrounding_speech_kept():
    cases = {
        "Sure thing.\nAction: send_file(file_path=\"C:/a/b.png\")\nDone!": "Sure thing. Done!",
        "On it. Action: web_search(query=\"x\") Then I answer.": "On it.",
        "Hello.\n  > **Action:** web_search\nAction Input: {\"query\": \"x\"}\nBye.": "Hello. Bye.",
        "Result.\nObservation: some tool output here\nAll good.": "Result. All good.",
        "I'll call send_tts(text=\"hi (there)\") now, okay?": "I'll call now, okay?",
    }
    for src, want in cases.items():
        for step in (1, 5, 999):
            assert spoken(src, step) == want, (src, step, spoken(src, step))

def test_paths_and_urls_removed_everywhere():
    for src, want in {
        "I saved it to C:\\Users\\dimay\\Desktop\\notes.txt. Next step.": "I saved it to. Next step.",
        "See https://example.com/a?b=1 for more.": "See for more.",
        "The file is at /mnt/c/Users/x/a.py and also ~/Lucy/b.md ok.": "The file is at and also ok.",
        "Look at assets/stickers/Dark/a.png now.": "Look at now.",
        "Read [the docs](https://x.io/doc) first.": "Read the docs first.",
        "Here ![sticker](C:/a/b.png) it is.": "Here it is.",
    }.items():
        for step in (1, 4, 999):
            assert spoken(src, step) == want, (src, step, spoken(src, step))

def test_normal_speech_is_untouched():
    for t in ["Hello there! How are you today?", "Use and or carefully, TCP IP is fine.", "The action: be kind.",
              "It costs 3.50 dollars, i.e. cheap. Version 3.2 is out.", "Let's meet at 5 p.m. tomorrow."]:
        got = spoken(t, 3)
        assert got.replace("(", "").replace("%", "") == t.replace("(", ""), (t, got)

def test_code_blocks_are_not_read():
    src = "Here is the fix.\n```python\nprint('hi')\nx = foo_bar(1)\n```\nThat should work."
    for step in (1, 6, 999): assert spoken(src, step) == "Here is the fix. That should work.", spoken(src, step)

def test_unterminated_things_never_swallow_the_reply():
    assert spoken("Text. send_x(unclosed forever") .startswith("Text.")
    f = TTSStreamFilter(); out = f.feed("Hello world, this is fine. ") + f.flush(); assert "fine." in out
    f = TTSStreamFilter(); out = f.feed("Action") + f.feed(" is needed here.") + f.flush(); assert out.strip() == "Action is needed here."

def test_helpers():
    assert clean_for_speech("Use and/or carefully, TCP/IP.") == "Use and or carefully, TCP IP."
    assert scrub_paths("see C:\\a\\b.txt.") == "see ." and clean_for_speech("**Bold** and send_tts") == "Bold and send tts"


TTS_NAMES = ("send_sticker", "remember", "forget", "web_search", "send_file", "recall_memory")

def stream_n(text, step=1, names=TTS_NAMES):
    f = TTSStreamFilter(names); out = ""
    for i in range(0, len(text), step): out += f.feed(text[i:i+step])
    return out + f.flush()

def spoken_n(text, step=1): return " ".join(clean_for_speech(stream_n(text, step), TTS_NAMES).split())

def test_brace_and_bracket_style_tool_calls_never_reach_the_voice():
    cases = {
        'Here you go. send_sticker{"emotion": "Happy", "theme": "Dark"} Hope that helps!': "Here you go. Hope that helps!",
        'Sure.\nsend_sticker {emotion: "Sad"}\nDone.': "Sure. Done.",
        'I will use remember(content="likes tea") now, okay?': "I will use now, okay?",
        'send_file[path="C:/a/b.png"] and then more words follow here.': "and then more words follow here.",
        'Look: {"emotion": "Happy"} that was JSON, and it is fine.': "Look: that was JSON, and it is fine.",
        'Okay. forget{"memory_id": 3} Anything else?': "Okay. Anything else?",
        "I can't say it doesn't matter, don't worry about it.": "I can't say it doesn't matter, don't worry about it.",
    }
    for src, want in cases.items():
        for step in (1, 2, 5, 999):
            assert spoken_n(src, step) == want, (src, step, spoken_n(src, step))

def test_clean_for_speech_alone_handles_calls_too():
    assert clean_for_speech('Here. send_sticker{"emotion": "Happy"} Bye.', TTS_NAMES) == "Here. Bye."
    assert clean_for_speech('x remember(content="a (b) c") y', TTS_NAMES) == "x y"
    assert clean_for_speech("The remember feature is handy.", TTS_NAMES) == "The remember feature is handy."   # name in prose is fine
