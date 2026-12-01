"""Per-tool rules from Settings > Safety > Tools (plan V3 D3): server/tool_rules.py edits the `tools:` block of
permissions.yaml, /api/safety/tools lists and sets them (re-seals that one file), and tools set to "deny" are not
offered to the model."""
import pytest

from lucy.server import tool_rules as T

YAML = """mode: ask_for_risky
network:
  allow_hosts: ["*"]

tools:                         # per-tool override: auto | ask | deny
  send_tts: auto
  send_sticker: auto   # stickers are harmless
  # cua_mouse: deny

untrusted:
  tools: [web_search]
"""


def test_update_add_and_remove_keep_everything_else():
    out = T.set_rule_in_text(YAML, "send_tts", "ask")
    assert "  send_tts: ask" in out and "  send_tts: auto" not in out
    out = T.set_rule_in_text(out, "run_shell_command", "deny")
    lines = out.split("\n")
    assert lines.index("  run_shell_command: deny") == lines.index("  send_sticker: auto   # stickers are harmless") + 1
    out = T.set_rule_in_text(out, "send_sticker", "ask")
    assert "  send_sticker: ask   # stickers are harmless" in out                    # the comment survives
    out = T.set_rule_in_text(out, "send_tts", "default")
    assert "send_tts" not in out
    assert "untrusted:\n  tools: [web_search]" in out and "# cua_mouse: deny" in out   # other blocks untouched
    assert T.set_rule_in_text(out, "web_search", "default") == out                       # nothing to remove


def test_no_block_or_an_empty_inline_block():
    assert T.set_rule_in_text("mode: x\n", "a_tool", "ask") == "mode: x\ntools:\n  a_tool: ask\n"
    assert T.set_rule_in_text("mode: x\n", "a_tool", "default") == "mode: x\n"
    assert "tools:\n  a_tool: ask" in T.set_rule_in_text("mode: x\ntools: {}\nother: 1\n", "a_tool", "ask")
    with pytest.raises(ValueError):
        T.set_rule_in_text("tools: {a: ask}\n", "b", "ask")                        # refuse to guess


def test_bad_input_is_refused():
    for tool, rule in (("x", "maybe"), ("bad name", "ask"), ("a\nb: auto", "ask"), ("", "ask")):
        with pytest.raises(ValueError):
            T.set_rule_in_text(YAML, tool, rule)


def test_write_keeps_crlf(tmp_path):
    p = tmp_path / "permissions.yaml"
    p.write_bytes(YAML.replace("\n", "\r\n").encode())
    T.write_rule(p, "send_tts", "deny")
    raw = p.read_bytes()
    assert b"  send_tts: deny\r\n" in raw and raw.count(b"\r\n") == raw.count(b"\n")


def _client():
    pytest.importorskip("fastapi")
    from lucy.server import api
    from _net_helpers import local_client
    return api, local_client(api.app, headers={"X-API-Key": api.DEV_API_KEY})


def test_route_lists_and_sets_a_rule_and_the_files_stay_sealed():
    api, c = _client()
    from lucy import safety
    r = c.get("/api/safety/tools")
    assert r.status_code == 200
    names = {t["name"]: t for t in r.json()["tools"]}
    assert "web_search" in names and names["web_search"]["rule"] in ("default", "auto", "ask", "deny")
    try:
        assert c.post("/api/safety/tools", json={"tool": "web_search", "rule": "deny"}).status_code == 200
        layer = safety.get()
        assert layer.constitution.diff() == []                                           # re-sealed
        assert layer.cfg.tool_overrides.get("web_search") == "deny"
        assert "web_search" in api._chat_engine._denied_tools()
        shown, catalog = api._tools_for_turn([{"role": "user", "content": "search the web for the news"}],
                                             session_id="tool-rules-test")
        assert "web_search" not in {t["function"]["name"] for t in shown}
        assert any(e.get("event") == "tool_rule" and e.get("tool") == "web_search" for e in layer.audit.tail(20))
        assert c.post("/api/safety/tools", json={"tool": "web_search", "rule": "nope"}).status_code == 400
    finally:
        c.post("/api/safety/tools", json={"tool": "web_search", "rule": "default"})
    assert safety.get().cfg.tool_overrides.get("web_search") is None
