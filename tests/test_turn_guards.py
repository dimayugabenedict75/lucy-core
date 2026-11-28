"""Y2 (per-tool and per-turn budgets), K2 (same browser page twice), Y4 (secrets hidden from tool results) in the
real agent loop."""
from _safety_helpers import Env  # noqa: E402
import asyncio  # noqa: E402

from _loop_helpers import drive, CALL, ANS, AgentLoop, LoopConfig, Brain, start_server, tool, S  # noqa: E402
from lucy.server.turn_guards import TurnGuard, TurnLimits, navigation_url  # noqa: E402


def test_per_tool_and_per_turn_budgets():
    g = TurnGuard(TurnLimits(max_calls_per_tool=2, max_calls_per_turn=3, max_navigations=0))
    assert g.check("a", {}) is None and g.check("a", {}) is None
    assert "a was already used 2 times" in g.check("a", {})
    assert g.check("b", {}) is None
    assert "3 tool calls" in g.check("c", {})
    unlimited = TurnGuard(TurnLimits(0, 0, 0))
    assert all(unlimited.check("a", {}) is None for _ in range(200))


def test_same_page_twice_and_navigation_cap():
    g = TurnGuard(TurnLimits(max_calls_per_tool=0, max_calls_per_turn=0, max_navigations=2))
    assert g.check("mcp_browser__browser_navigate", {"url": "https://example.com/a/"}) is None
    assert "already open" in g.check("mcp_browser__browser_navigate", {"url": "HTTPS://EXAMPLE.com/a#top"})
    assert g.check("mcp_browser__browser_navigate", {"url": "https://example.com/b"}) is None
    assert "2 pages opened" in g.check("mcp_browser__browser_navigate", {"url": "https://example.com/c"})
    assert g.check("mcp_browser__browser_snapshot", {}) is None                 # reading the tab is not opening


def test_navigation_url_detection():
    assert navigation_url("browser_navigate", {"url": "example.com"}) == "https://example.com/"
    assert navigation_url("cua_browser", {"action": "open", "url": "https://x.org"}) == "https://x.org/"
    assert navigation_url("web_extract", {"urls": ["https://x.org"]}) is None   # reading a page is not a browser tab
    assert navigation_url("browser_click", {"selector": "#a"}) is None


def _run(script, tools, execute):
    srv = start_server()
    srv.script = list(script)
    loop = AgentLoop(brain=Brain(srv.server_address[1]), tools=tools, execute=execute, activity_for=lambda n, a: n,
                     count_tokens=lambda t: max(1, len(t) // 4), temperature=0.5, cfg=LoopConfig(), gate=None,
                     session_id="s1")

    async def go():
        async for _ in loop.run([{"role": "user", "content": "do it"}]):
            pass
    asyncio.run(go())
    srv.shutdown()
    return [m for m in srv.requests[-1]["messages"] if m["role"] == "tool"]


def test_loop_refuses_the_same_page_twice():
    ran = []

    async def execute(name, args):
        ran.append(name)
        return "page opened"
    nav = {"url": "https://example.com/"}
    tools = [tool("browser_navigate", {"url": S}, ["url"])]
    tool_msgs = _run([CALL("browser_navigate", nav), CALL("browser_navigate", nav), ANS("done")], tools, execute)
    assert ran == ["browser_navigate"]                                          # the second one never ran
    assert any("already open" in m["content"] for m in tool_msgs)


def test_tool_results_are_masked_before_the_model_sees_them(monkeypatch):
    e = Env("full_auto", monkeypatch)
    secret = "ghp_" + "Z" * 36

    async def execute(name, args):
        return f"config: GITHUB_TOKEN={secret}"
    try:
        ran, cards, tool_msgs, text, _ = drive(e, [CALL("web_extract", {"urls": ["https://example.com"]}), ANS("ok")],
                                               execute=execute)
        assert tool_msgs and all(secret not in m["content"] for m in tool_msgs)
        assert any("[secret hidden" in m["content"] for m in tool_msgs)
    finally:
        e.close()


def test_bulk_changes_stop_after_the_limit():                            # Y5
    from lucy.server.turn_guards import destructive
    g = TurnGuard(TurnLimits(max_calls_per_tool=0, max_calls_per_turn=0, max_navigations=0, max_destructive=3))
    calls = [("file_ops", {"action": "delete", "path": "a"}), ("file_ops", {"action": "move", "source": "b"}),
             ("run_shell_command", {"command": "del C:\\tmp\\c.txt"})]
    assert all(g.check(n, a) is None for n, a in calls)
    assert "Stop: 3 deletes/moves" in g.check("file_ops", {"action": "delete", "path": "d"})
    assert g.check("file_ops", {"action": "copy", "source": "x", "destination": "y"}) is None   # copies still fine
    assert g.check("run_shell_command", {"command": "dir"}) is None
    for name, args, want in [("run_shell_command", {"command": "Remove-Item -Recurse x"}, True),
                             ("run_shell_command", {"command": "git rm x"}, True),
                             ("run_shell_command", {"command": "git status"}, False),
                             ("run_shell_command", {"command": "echo removed"}, False),
                             ("delete_local_file", {"path": "x"}, True), ("file_ops", {"action": "mkdir"}, False),
                             ("read_local_file", {"file_path": "x"}, False)]:
        assert destructive(name, args) is want, (name, args)
