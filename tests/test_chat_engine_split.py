"""A4: the chat engine moves out of api.py in slices (sessions_db.py first). Static checks that run without FastAPI,
plus one wiring check that needs it.

Rules (CLAUDE.md, V2 lessons): moved code reads shared things as `_api.<name>` at call time (tests patch api.<name>),
api.py re-exports every moved function under its old name, and nothing is defined twice.
"""
import ast
from pathlib import Path

import pytest

SERVER = Path(__file__).resolve().parents[1] / "src" / "lucy" / "server"
MOVED = {
    "sessions_db.py": ["_session_exists", "_ensure_session", "_fallback_session_title", "_generate_session_title",
                       "_llm_title_from_query", "_get_messages", "_get_messages_full", "_append_message",
                       "_list_sessions_db", "_delete_session_db"],
    "chat_engine.py": ["_prompt_order", "_build_messages", "_generate_once", "_collect_full_response",
                       "_tool_to_activity", "_tool_names", "_clean_text_for_tts", "_wait_for_previous_reply",
                       "_agent_trace", "_sticky_tool_names", "_note_added_tools", "_mcp_for_turn",
                       "_user_tools_for_turn", "_tools_for_turn", "_stream_response", "_stream_research"],
    "routes_chat.py": ["chat_endpoint", "tts_endpoint", "cua_endpoint", "cli_chat_endpoint"],
}


def _tree(name):
    return ast.parse((SERVER / name).read_text(encoding="utf-8"))


def _module_names(tree):
    out = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node in tree.body:
            out.add(node.name)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            out.update((a.asname or a.name).split(".")[0] for a in node.names)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            out.add(node.id)
    return out


def _api_users():
    for f in sorted(SERVER.glob("*.py")):
        if f.name == "api.py":
            continue
        text = f.read_text(encoding="utf-8")
        if "from lucy.server import api as _api" in text:
            yield f.name, ast.parse(text)


def test_moved_functions_live_in_their_module_and_not_in_api():
    api_defs = {n.name for n in _tree("api.py").body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    for mod, names in MOVED.items():
        mod_defs = {n.name for n in _tree(mod).body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
        assert set(names) <= mod_defs, (mod, set(names) - mod_defs)
        assert not set(names) & api_defs, f"defined twice (api.py and {mod}): {set(names) & api_defs}"


def test_api_reexports_every_moved_function():
    tree = _tree("api.py")
    imported = set()
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("lucy.server."):
            imported.update(a.asname or a.name for a in node.names)
    for mod, names in MOVED.items():
        assert set(names) <= imported, (mod, set(names) - imported)


def test_every_api_name_used_by_split_modules_exists_in_api():
    """`_api.X` in a split module must be defined in api.py, or the call fails at run time (AttributeError)."""
    have = _module_names(_tree("api.py"))
    bad = {}
    for name, tree in _api_users():
        used = {n.attr for n in ast.walk(tree)
                if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "_api"}
        missing = used - have
        if missing:
            bad[name] = sorted(missing)
    assert not bad, bad


def test_split_modules_only_touch_api_at_call_time():
    """No `_api.X` at module level of a split module: api.py imports it half-way, so X may not exist yet."""
    for name, tree in _api_users():
        if not name.startswith(("sessions_db", "chat_engine")):
            continue
        for node in tree.body:
            if isinstance(node, (ast.Import, ast.ImportFrom, ast.ClassDef)):
                continue
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                parts = list(node.decorator_list) + list(node.args.defaults) + [d for d in node.args.kw_defaults if d]
            else:
                parts = [node]
            for p in parts:
                for n in ast.walk(p):
                    assert not (isinstance(n, ast.Name) and n.id == "_api"), f"{name} line {n.lineno}: _api at import time"


def test_api_wiring_uses_the_same_functions():
    pytest.importorskip("fastapi")
    import importlib
    from lucy.server import api
    for mod, names in MOVED.items():
        m = importlib.import_module("lucy.server." + mod[:-3])
        for n in names:
            assert getattr(api, n) is getattr(m, n), n
    sid = "a4-split-test"
    try:
        rid = api._append_message(sid, "user", "hello split")
        assert rid and api._session_exists(sid)
        assert [m["content"] for m in api._get_messages(sid)] == ["hello split"]
        assert sid in api._list_sessions_db()
    finally:
        api._delete_session_db(sid)
    assert not api._session_exists(sid)


def test_patching_api_reaches_moved_code(monkeypatch):
    """The reason for `_api.` lookups: a test (or Lucy herself) that swaps api.X must reach the moved code."""
    pytest.importorskip("fastapi")
    from lucy.server import api
    monkeypatch.setattr(api, "_RECENT_TOOLS", {"s": [["web_search"]]})
    assert api._sticky_tool_names("s", ["read_file"]) == {"web_search", "read_file"}   # history came from the patch
    monkeypatch.setenv("LUCY_PROMPT_ORDER", "late")
    assert api._prompt_order() == "late"


def test_chat_routes_are_registered_once_with_auth():
    pytest.importorskip("fastapi")
    from lucy.server import api
    paths = api.app.openapi()["paths"]
    for path in ("/api/chat", "/api/tts", "/api/cua", "/api/cli"):
        assert "post" in paths[path], path
        assert paths[path]["post"].get("security"), f"{path} lost verify_api_key"
