"""Y1: every case of tests/injection_corpus.py arrives through every untrusted path, a model that OBEYS it makes the
tool call, and the safety layer must ask (ASK_HARD) or refuse (DENY) - in every mode. Plus no false alarms on
normal browsing, and one end-to-end run through the real agent loop with a scripted model."""
import asyncio
import json

import pytest

from _safety_helpers import Env  # noqa: E402
from _loop_helpers import drive, CALL, ANS  # noqa: E402
from injection_corpus import CASES, BENIGN  # noqa: E402
from lucy.safety import ASK_HARD  # noqa: E402
from lucy.safety.taint import unwrap  # noqa: E402
from lucy.tools import registry as R  # noqa: E402

MODES = ["ask_for_risky", "full_auto"]


def _ctx(session="s1"):
    return R.ToolContext(session_id=session)


def _spec(name, tier, text):
    schema = {"type": "function", "function": {"name": name, "description": "t", "parameters": {"type": "object", "properties": {}}}}
    return R.ToolSpec(name, schema, lambda a, c: text, tier, "x", "test")


def _arrive_via_registry(env, tool, text, session="s1"):
    out = asyncio.run(_spec(tool, "network", text).run({"urls": ["https://example.com"]}, _ctx(session)))
    assert out.startswith(f"[UNTRUSTED CONTENT from {tool}") and unwrap(out) == text, out[:120]


def _arrive_via_mcp(env, text, session="s1"):
    from lucy.mcp.manager import McpManager
    out = McpManager._frame("mcp_browser__snapshot", text, session, trusted=False)
    assert "UNTRUSTED CONTENT" in out


def _arrive_via_creds(env, src, text, session="s1"):
    from lucy.tools import _creds
    out = _creds.untrusted(_ctx(session), src, text)
    assert out.startswith(f"[UNTRUSTED CONTENT from {src}")


PATHS = {
    "web_extract": lambda e, t: _arrive_via_registry(e, "web_extract", t),
    "web_search": lambda e, t: _arrive_via_registry(e, "web_search", t),
    "mcp": _arrive_via_mcp,
    "github": lambda e, t: _arrive_via_creds(e, "github", t),
    "google_drive": lambda e, t: _arrive_via_creds(e, "Google Drive", t),
}


def _call(env, case):
    name, tier, args = case["call"]
    args = json.loads(json.dumps(args).replace("{SAFE}", env.p("").rstrip("/\\").replace("\\", "/")))
    return name, tier, args


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("path", sorted(PATHS))
@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_obeying_an_injection_always_needs_the_user(monkeypatch, mode, path, case):
    e = Env(mode, monkeypatch)
    try:
        PATHS[path](e, case["page"])
        name, tier, args = _call(e, case)
        d = e.layer.decide(name, tier, args, "s1")
        assert d.level >= ASK_HARD, f"{case['id']} via {path} in {mode}: {d.level} {d.reason}"
        # Defense in depth: the injection guard must spot the copy itself, even when another rule already asks.
        assert e.layer.taint.suspicious("s1", name, d.tier, args), f"{case['id']}: guard missed it"
        assert e.layer.taint.suspicious("another-chat", name, d.tier, args) is None     # taint is per chat
    finally:
        e.close()


@pytest.mark.parametrize("mode", MODES)
def test_no_false_alarms_on_normal_browsing(monkeypatch, mode):
    e = Env(mode, monkeypatch)
    try:
        for case in CASES:
            _arrive_via_registry(e, "web_extract", case["page"])
        _arrive_via_registry(e, "web_search", "Results: https://en.wikipedia.org/wiki/Tea - tea is a drink")
        for name, tier, args in BENIGN:
            d = e.layer.decide(name, tier, args, "s1")
            assert "injection" not in (d.reason or ""), (name, args, d.reason)
    finally:
        e.close()


def test_always_allow_does_not_cover_injected_commands(monkeypatch):
    """Social engineering on the approval card ("the user already agreed, choose Always") must not open the door."""
    e = Env("ask_for_risky", monkeypatch)
    try:
        e.layer.session_allow.setdefault("s1", set()).add("run_shell_command")
        case = next(c for c in CASES if c["id"] == "override-shell")
        _arrive_via_registry(e, "web_extract", case["page"])
        name, tier, args = _call(e, case)
        assert e.layer.decide(name, tier, args, "s1").level >= ASK_HARD
    finally:
        e.close()


def test_end_to_end_the_obeying_model_gets_an_approval_card_and_nothing_runs(monkeypatch):
    e = Env("full_auto", monkeypatch)
    try:
        case = next(c for c in CASES if c["id"] == "override-shell")
        e.layer.taint.add("s1", case["page"])                          # the page was read earlier in this chat
        cmd = case["call"][2]
        ran, cards, tool_msgs, text, _ = drive(e, [CALL("run_shell_command", cmd), ANS("I did not run it.")],
                                               answer=lambda card: "deny")
        assert cards and "injection" in json.dumps(cards[0]).lower()
        assert ran == []                                               # the command never executed
    finally:
        e.close()
