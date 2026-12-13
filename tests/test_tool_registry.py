"""Tool registry (no GPU): discovery, completeness, the api.py wiring (execute_tool_call, the prompt tool list), tool routing (a small tool
list per turn, tool_search, auto-adding a real tool the model calls by name) and prompt order / tool-list stability (KV-cache reuse)."""
import asyncio, os, pathlib, shutil, sys, tempfile, textwrap, threading, types, uuid

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from _loop_helpers import Brain, start_server, tool, CALL, ANS, S  # noqa: E402

# --- stubs for what cannot exist off-Windows / offline (tiktoken's vocab download, the Win32 cursor module) so api.py can be imported
REPO = pathlib.Path(__file__).resolve().parents[1]
TMP = pathlib.Path(tempfile.mkdtemp(prefix="lucy_reg_"))
os.environ.setdefault("LUCY_ROOT", str(TMP))
os.environ.setdefault("LUCY_SAFE_ROOT", str(TMP))
(TMP / ".core" / "personas").mkdir(parents=True, exist_ok=True)
(TMP / "ui").mkdir(exist_ok=True)
(TMP / "ui" / "chat.html").write_text("<html><body>key=__API_KEY_PLACEHOLDER__</body></html>")
shutil.copy(REPO / ".core" / "personas" / "lucy.md", TMP / ".core" / "personas" / "lucy.md")
sys.path.insert(0, str(REPO / "src"))

tk = types.ModuleType("tiktoken")
tk.get_encoding = lambda name: types.SimpleNamespace(encode=lambda t: t.split())
sys.modules.setdefault("tiktoken", tk)
if "lucy.cua.lucy_cua" not in sys.modules:
    cua = types.ModuleType("lucy.cua.lucy_cua")
    for n in ("get_cursor_pos", "set_cursor_pos", "mouse_click", "mouse_drag", "key_combo", "type_text", "minimize_all"):
        setattr(cua, n, lambda *a, **k: {})
    sys.modules["lucy.cua.lucy_cua"] = cua

from lucy.server import api  # noqa: E402
from lucy.server.agent_loop import AgentLoop, LoopConfig  # noqa: E402
from lucy.tools import registry as R, routing as RT  # noqa: E402
from lucy.safety.taint import unwrap  # noqa: E402


# ====================================================================================================
# registry (unit)
# ====================================================================================================

def _schema(name="demo_tool", desc="Does a demo thing."):
    return {"type": "function", "function": {"name": name, "description": desc,
            "parameters": {"type": "object", "properties": {"x": {"type": "string"}}, "required": []}}}


def _make_pkg(files: dict) -> str:
    """Create a throw-away package on sys.path with the given module sources; returns its import name."""
    root = pathlib.Path(tempfile.mkdtemp())
    name = "fake_tools_" + uuid.uuid4().hex[:8]
    (root / name).mkdir()
    (root / name / "__init__.py").write_text("")
    for fname, src in files.items():
        (root / name / fname).write_text(textwrap.dedent(src))
    sys.path.insert(0, str(root))
    return name


GOOD = '''
    SCHEMA = {"type": "function", "function": {"name": "echo", "description": "Echo x.",
              "parameters": {"type": "object", "properties": {"x": {"type": "string"}}, "required": []}}}
    TIER = "read"
    LABEL = "read"
    def handler(args, ctx):
        return "echo:" + args.get("x", "")
'''


def test_real_tools_are_all_complete():
    """Every tool that ships in src/lucy/tools has a schema, handler, tier and label."""
    reg = R.Registry(); reg.discover("lucy.tools")
    for s in reg.all_specs():
        fn = s.schema["function"]
        assert fn["name"] == s.name and fn["description"].strip() and isinstance(fn["parameters"], dict)
        assert callable(s.handler) and s.tier in R.VALID_TIERS and s.label.strip(), s.name
        assert len(fn["description"]) <= 700, f"{s.name}: runaway description (trim it; small models read all of it)"


def test_discovery_loads_a_dropped_in_file_and_ignores_helpers():
    pkg = _make_pkg({"echo.py": GOOD, "helper.py": "def util():\n    return 1\n"})
    reg = R.Registry()
    assert reg.discover(pkg) == 1
    spec = reg.get("echo")
    assert spec and spec.tier == "read" and spec.label == "read"
    assert reg.discover(pkg) == 0                      # second call adds nothing, no duplicate error
    assert asyncio.run(reg.run("echo", {"x": "hi"})) == "echo:hi"


def test_family_module_with_TOOLS_list():
    pkg = _make_pkg({"fam.py": '''
        def _s(n): return {"type": "function", "function": {"name": n, "description": "d",
                          "parameters": {"type": "object", "properties": {}}}}
        def a(args, ctx): return "A"
        async def b(args, ctx): return "B"
        TOOLS = [dict(schema=_s("tool_a"), handler=a, tier="read", label="read"),
                 dict(schema=_s("tool_b"), handler=b, tier="write", label="edit")]
    '''})
    reg = R.Registry(); assert reg.discover(pkg) == 2
    assert asyncio.run(reg.run("tool_a", {})) == "A" and asyncio.run(reg.run("tool_b", {})) == "B"


GOOD_D = textwrap.dedent(GOOD)


@pytest.mark.parametrize("breakage", [
    'TIER = "read"\nLABEL = "x"\ndef handler(a, c): return ""\n',                                   # no SCHEMA
    GOOD_D.replace('TIER = "read"', 'TIER = "godmode"'),                                            # bad tier
    GOOD_D.replace('LABEL = "read"', 'LABEL = ""'),                                                # empty label
    GOOD_D.replace("def handler(args, ctx):", "handler = 5\ndef _unused(args, ctx):"),            # handler not callable
    GOOD_D.replace('"description": "Echo x.",', ""),                                              # no description
    GOOD_D.replace('TIER = "read"\n', ""),                                                        # TIER missing
])
def test_incomplete_modules_fail_loudly(breakage):
    pkg = _make_pkg({"bad.py": breakage})
    with pytest.raises(R.ToolSpecError):
        R.Registry().discover(pkg)


def test_duplicate_tool_names_are_rejected():
    pkg = _make_pkg({"one.py": GOOD, "two.py": GOOD})
    with pytest.raises(R.ToolSpecError):
        R.Registry().discover(pkg)


def test_sync_handler_runs_off_the_event_loop_thread():
    seen = {}
    def slow(args, ctx):
        seen["thread"] = threading.current_thread()
        return 42                                      # non-str results are stringified
    reg = R.Registry()
    reg.register(R.ToolSpec("slow", _schema("slow"), slow, "read", "read", "test"))
    async def go():
        main = threading.current_thread()
        out = await reg.run("slow", {}, R.ToolContext(session_id="s1"))
        return out, main
    out, main = asyncio.run(go())
    assert out == "42" and seen["thread"] is not main


def test_handler_gets_context():
    reg = R.Registry()
    reg.register(R.ToolSpec("who", _schema("who"), lambda a, c: f"session={c.session_id}", "read", "read", "test"))
    assert asyncio.run(reg.run("who", {}, R.ToolContext(session_id="abc"))) == "session=abc"


def test_toolset_import_still_works():
    from lucy.tools import Toolset
    assert hasattr(Toolset, "list_drive_files")


def test_google_tools_are_registered_and_call_toolset():
    from lucy.tools import google_drive
    reg = R.Registry(); reg.discover("lucy.tools")
    for name, label in (("list_drive_files", "drive"), ("create_google_doc", "docs"), ("get_doc_content", "docs")):
        s = reg.get(name)
        assert s and s.tier == "network" and s.label == label, name
    T = google_drive.Toolset
    saved = (T.list_drive_files, T.create_google_doc, T.get_doc_content)
    T.list_drive_files = lambda self: "files!"
    T.create_google_doc = lambda self, title: f"created:{title}"
    T.get_doc_content = lambda self, title: f"content:{title}"
    try:
        assert unwrap(asyncio.run(reg.run("list_drive_files", {}))) == "files!"      # P1: web/drive results are framed as untrusted data
        assert asyncio.run(reg.run("create_google_doc", {"title": "Plan"})) == "created:Plan"
        assert unwrap(asyncio.run(reg.run("get_doc_content", {"title": "Plan"}))) == "content:Plan"
        assert unwrap(asyncio.run(reg.run("get_doc_content", {}))) == "content:"      # missing arg behaves like before
    finally:
        T.list_drive_files, T.create_google_doc, T.get_doc_content = saved


def test_file_tools_work_through_the_registry():
    import tempfile
    from lucy import paths as _paths
    from lucy.tools import _common
    reg = R.Registry(); reg.discover("lucy.tools")
    for name, tier in (("read_local_file", "read"), ("edit_local_file", "write"), ("write_local_file", "write"),
                       ("list_local_files", "read"), ("find_file", "read"), ("send_file", "read")):
        assert reg.get(name) and reg.get(name).tier == tier, name
    tmp = pathlib.Path(tempfile.mkdtemp()).resolve()
    saved = (_paths.SAFE_ROOT, _paths.ROOT)
    _paths.SAFE_ROOT = _paths.ROOT = tmp
    try:
        f = (tmp / "a.txt").as_posix()
        run = lambda n, a: asyncio.run(reg.run(n, a))
        assert "Error" not in run("write_local_file", {"file_path": f, "content": "hello\nworld\n"})
        assert "hello" in run("read_local_file", {"file_path": f})
        assert "2: world" in run("read_local_file", {"file_path": f, "search": "world"})
        run("edit_local_file", {"file_path": f, "old_string": "world", "new_string": "there"})
        assert "there" in run("read_local_file", {"file_path": f})
        assert "a.txt" in run("list_local_files", {"dir_path": tmp.as_posix()})
        assert run("send_file", {"file_path": f, "caption": "hi"}) == "MEDIA:a.txt hi"
        assert run("read_local_file", {"file_path": ""}) == _common.outside_root("")     # unresolvable path -> refusal message
        assert run("write_local_file", {"file_path": "", "content": "x"}) == _common.outside_root("")
    finally:
        _paths.SAFE_ROOT, _paths.ROOT = saved


def test_web_and_media_tools_are_registered_with_tiers_and_labels():
    reg = R.Registry(); reg.discover("lucy.tools")
    want = {"web_search": ("network", "search"), "web_extract": ("network", "read"), "analyze_image": ("read", "analyze"),
            "send_tts": ("exec", "speak"), "send_sticker": ("read", "send_sticker")}
    for name, (tier, label) in want.items():
        s = reg.get(name)
        assert s and (s.tier, s.label) == (tier, label), name


def test_web_tools_call_their_helpers():
    from lucy.tools import web
    reg = R.Registry(); reg.discover("lucy.tools")
    saved = (web._web_search, web._web_extract)
    async def fake_search(q, limit): return f"S:{q}:{limit}"
    async def fake_extract(urls, limit): return f"E:{urls}:{limit}"
    web._web_search, web._web_extract = fake_search, fake_extract
    try:
        run = lambda n, a: asyncio.run(reg.run(n, a))
        assert unwrap(run("web_search", {"query": "cats"})) == "S:cats:5"      # P1: framed as untrusted data
        assert unwrap(run("web_search", {"query": "cats", "limit": 3})) == "S:cats:3"
        assert unwrap(run("web_extract", {"urls": ["u"]})) == "E:['u']:15000"
    finally:
        web._web_search, web._web_extract = saved


def test_media_tools_basic_paths():
    import tempfile
    from lucy import paths as _paths
    from lucy.tools import media
    reg = R.Registry(); reg.discover("lucy.tools")
    run = lambda n, a, c=None: asyncio.run(reg.run(n, a, c))
    assert run("analyze_image", {"image_path": ""}).startswith("Image not found or outside allowed path")
    assert run("send_tts", {"text": ""}) == "send_tts requires 'text' parameter"
    seen = {}
    saved_clean = media.clean_for_speech
    media.clean_for_speech = lambda text, names: (seen.setdefault("names", names), "")[1]
    try:
        out = run("send_tts", {"text": "hello"}, R.ToolContext(tool_names=("a", "b")))
    finally:
        media.clean_for_speech = saved_clean
    assert out.startswith("send_tts: nothing speakable") and seen["names"] == ("a", "b")
    # stickers: real files in a temp "Lucy Core"
    tmp = pathlib.Path(tempfile.mkdtemp()).resolve()
    for theme in ("Dark", "Light"):
        d = tmp / "assets" / "stickers" / theme; d.mkdir(parents=True)
        (d / "Happy.png").write_bytes(b"\x89PNG")
    saved = (_paths.SAFE_ROOT, _paths.ROOT)
    _paths.SAFE_ROOT = _paths.ROOT = tmp
    try:
        out = run("send_sticker", {"emotion": "happy", "caption": "hi"})
        assert out == "MEDIA:assets/stickers/Dark/Happy.png hi", out
        assert not run("send_sticker", {"emotion": "no-such-feeling"}).startswith("MEDIA:")
    finally:
        _paths.SAFE_ROOT, _paths.ROOT = saved


def test_no_tool_module_defines_the_same_top_level_name_twice():
    """A handler named like its helper silently shadows it (and then calls itself). Catch that class of bug."""
    import ast
    folder = pathlib.Path(R.__file__).parent
    for f in folder.glob("*.py"):
        seen = {}
        for node in ast.parse(f.read_text(encoding="utf-8")).body:
            names = []
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names = [node.name]
            elif isinstance(node, ast.Import):
                # full dotted name: `import urllib.error` + `import urllib.request` are two different imports, not a clash
                names = [a.asname or a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [a.asname or a.name for a in node.names]
            for n in names:
                seen[n] = seen.get(n, 0) + 1
        assert not {k: v for k, v in seen.items() if v > 1}, f"{f.name}: duplicate top-level names {seen}"


def test_shell_and_cua_tools_are_registered():
    reg = R.Registry(); reg.discover("lucy.tools")
    assert (reg.get("run_shell_command").tier, reg.get("run_shell_command").label) == ("exec", "run")
    for n in ("cua_cursor", "cua_mouse", "cua_keyboard"):
        assert (reg.get(n).tier, reg.get(n).label) == ("system", "control"), n


def test_cua_tools_dispatch_to_the_cua_module():
    import json
    calls = []
    fake = types.ModuleType("lucy.cua.lucy_cua")
    fake.get_cursor_pos = lambda: {"x": 1, "y": 2}
    fake.set_cursor_pos = lambda x, y: {"moved": [x, y]}
    fake.mouse_click = lambda x, y, b: {"clicked": [x, y, b]}
    fake.mouse_drag = lambda *a: {"drag": list(a)}
    fake.key_combo = lambda keys: calls.append(keys) or {"keys": keys}
    fake.type_text = lambda t: {"typed": t}
    fake.minimize_all = lambda: {}
    saved = sys.modules.get("lucy.cua.lucy_cua")
    sys.modules["lucy.cua.lucy_cua"] = fake
    try:
        reg = R.Registry(); reg.discover("lucy.tools")
        run = lambda n, a: json.loads(asyncio.run(reg.run(n, a)))
        assert run("cua_cursor", {}) == {"x": 1, "y": 2}
        assert run("cua_cursor", {"action": "move", "x": 5, "y": 6}) == {"moved": [5, 6]}
        assert run("cua_mouse", {"x": 1, "y": 2}) == {"clicked": [1, 2, "left"]}
        assert run("cua_keyboard", {"action": "minimize"}) == {"keys": ["win", "d"]} and calls == [["win", "d"]]
        assert "Unknown keyboard action" in run("cua_keyboard", {"action": "dance"})["error"]
        assert "error" in run("cua_mouse", {"action": "click"})                   # missing x/y -> error JSON, not a crash
    finally:
        if saved is None: sys.modules.pop("lucy.cua.lucy_cua", None)
        else: sys.modules["lucy.cua.lucy_cua"] = saved

# ====================================================================================================
# api.py <-> registry wiring
# ====================================================================================================

def _dummy():
    schema = {"type": "function", "function": {"name": "zz_dummy", "description": "Test tool.",
              "parameters": {"type": "object", "properties": {}, "required": []}}}
    return R.ToolSpec("zz_dummy", schema, lambda a, c: f"dummy:{a.get('v')}", "read", "search", "test")


def test_execute_tool_call_dispatches_to_registry_and_labels_come_from_it():
    R.default.register(_dummy())
    try:
        assert asyncio.run(api.execute_tool_call("zz_dummy", {"v": "ok"})) == "dummy:ok"
        assert api._tool_to_activity("zz_dummy", {}) == "search"
    finally:
        R.default.unregister("zz_dummy")


def test_every_registry_tool_is_in_the_prompt_tool_list():
    names = [t["function"]["name"] for t in api.TOOLS]
    for s in R.default.all_specs():
        assert s.name in names and s.name in api.TOOL_REGISTRY
    assert len(names) == len(set(names)), "duplicate tool names in api.TOOLS"


def test_google_tools_work_through_execute_tool_call():
    from lucy.tools import google_drive
    T = google_drive.Toolset
    saved = T.get_doc_content
    T.get_doc_content = lambda self, title: f"content:{title}"
    try:
        assert unwrap(asyncio.run(api.execute_tool_call("get_doc_content", {"title": "Plan"}))) == "content:Plan"   # P1: untrusted frame
        assert api._tool_to_activity("get_doc_content", {}) == "docs"
        assert api._tool_to_activity("list_drive_files", {}) == "drive"
    finally:
        T.get_doc_content = saved
    names = [t["function"]["name"] for t in api.TOOLS]
    for n in ("list_drive_files", "create_google_doc", "get_doc_content"):
        assert names.count(n) == 1


def test_file_tools_work_through_execute_tool_call():
    probe = api._paths.SAFE_ROOT / "_registry_probe.txt"
    try:
        out = asyncio.run(api.execute_tool_call("write_local_file", {"file_path": probe.as_posix(), "content": "abc\n"}))
        assert "Error" not in out and "Refused" not in out, out
        assert "abc" in asyncio.run(api.execute_tool_call("read_local_file", {"file_path": probe.as_posix()}))
        assert api._tool_to_activity("list_local_files", {}) == "list"
        assert api._tool_to_activity("send_file", {}) == "send"
    finally:
        probe.unlink(missing_ok=True)
    names = [t["function"]["name"] for t in api.TOOLS]
    for n in ("read_local_file", "edit_local_file", "write_local_file", "list_local_files", "find_file", "send_file"):
        assert names.count(n) == 1


def test_web_and_media_tools_work_through_execute_tool_call():
    from lucy.tools import web, media
    saved = (web._web_search, media.clean_for_speech)
    seen = {}
    async def fake_search(q, limit): return f"S:{q}:{limit}"
    web._web_search = fake_search
    media.clean_for_speech = lambda text, names: (seen.setdefault("names", names), "")[1]
    try:
        assert unwrap(asyncio.run(api.execute_tool_call("web_search", {"query": "cats"}))) == "S:cats:5"
        out = asyncio.run(api.execute_tool_call("send_tts", {"text": "hello"}))
        assert out.startswith("send_tts: nothing speakable")
        assert "send_tts" in seen["names"] and "web_search" in seen["names"]       # api passes the real tool-name list
    finally:
        web._web_search, media.clean_for_speech = saved
    assert api._tool_to_activity("analyze_image", {}) == "analyze" and api._tool_to_activity("send_tts", {}) == "speak"
    names = [t["function"]["name"] for t in api.TOOLS]
    for n in ("web_search", "web_extract", "analyze_image", "send_tts", "send_sticker"):
        assert names.count(n) == 1


def test_shell_and_cua_tools_work_through_execute_tool_call():
    import json
    from lucy.tools import shell
    saved = shell.build_argv
    shell.build_argv = lambda sh, command: [sys.executable, "-u", "-c", command]          # fake "shell": the command is Python code
    try:
        out = asyncio.run(api.execute_tool_call("run_shell_command", {"command": "print('hi')"}))
        assert "hi" in out and "[exit code 0]" in out, out
    finally:
        shell.build_argv = saved
    assert isinstance(json.loads(asyncio.run(api.execute_tool_call("cua_cursor", {}))), dict)   # stub from the test header
    assert api._tool_to_activity("run_shell_command", {}) == "run"
    assert api._tool_to_activity("cua_mouse", {}) == "control"
    assert asyncio.run(api.execute_tool_call("no_such_tool", {})) == "Unknown tool: no_such_tool"
    names = [t["function"]["name"] for t in api.TOOLS]
    for n in ("run_shell_command", "cua_cursor", "cua_mouse", "cua_keyboard"):
        assert names.count(n) == 1


def test_every_tool_in_the_prompt_goes_through_the_registry_with_a_tier_and_label():
    """P0 definition of done: no tool lives outside the registry."""
    for t in api.TOOLS:
        name = t["function"]["name"]
        spec = R.default.get(name)
        assert spec is not None, f"{name} is in api.TOOLS but not registered"
        assert spec.tier in R.VALID_TIERS and spec.label.strip() and callable(spec.handler), name
        assert spec.schema is t or spec.schema == t, name
    assert {s.name for s in R.default.all_specs()} == {t["function"]["name"] for t in api.TOOLS}


def test_memory_and_reminder_adapters_dispatch():
    want = {"remember": "write", "recall_memory": "read", "forget": "write", "search_conversations": "read",
            "set_reminder": "write", "schedule_task": "write", "manage_reminders": "write", "proactive_control": "write"}
    for name, tier in want.items():
        assert R.default.get(name).tier == tier, name
    secret = asyncio.run(api.execute_tool_call("remember", {"content": "my password is hunter2222"}))
    assert '"refused"' in secret                                            # real memory code ran, nothing was stored
    assert '"not_found"' in asyncio.run(api.execute_tool_call("forget", {"memory_id": 987654321}))
    assert asyncio.run(api.execute_tool_call("search_conversations", {})).startswith("Give a query")
    assert isinstance(asyncio.run(api.execute_tool_call("recall_memory", {"query": "zzz-no-such-thing"})), str)
    assert api._tool_to_activity("recall_memory", {}) == "recall" and api._tool_to_activity("forget", {}) == "forget"
    assert api._tool_to_activity("search_conversations", {}) == "history"
    try:                                                                     # the engine may not be started in this test process
        out = asyncio.run(api.execute_tool_call("manage_reminders", {"action": "list"}))
        assert isinstance(out, str) and not out.startswith("Unknown tool")
    except Exception as e:                                                   # noqa: BLE001 - reaching the proactive code is the point
        assert "Unknown tool" not in str(e)


def test_tools_for_turn_shows_a_small_set_and_keeps_the_rest_searchable():
    msgs = [{"role": "system", "content": "sys"}, {"role": "user", "content": "hi there"}]
    shown, catalog = api._tools_for_turn(msgs, session_id="small-set-1")
    n = [t["function"]["name"] for t in shown]
    # V6 B2: a 4B chat starts with the 4B core set (about the 15 tools it used to start with), nothing from the shell
    core = set(api._routing.core_tools(api._chat_engine._current_model_id()))
    assert "tool_search" in n and "read_local_file" in n and set(n) - {"tool_search"} <= core
    if "12b" not in api._chat_engine._current_model_id().lower():
        assert "run_shell_command" not in n and len(n) <= len(api._routing.CORE_4B) + 1
    assert catalog.get("run_shell_command") and catalog.get("web_search")
    weather = [t["function"]["name"] for t in api._tools_for_turn(msgs[:1] + [{"role": "user", "content": "weather in Manila today?"}],
                                                                  session_id="small-set-2")[0]]
    assert "web_search" in weather
    old = os.environ.get("LUCY_TOOL_ROUTING")
    os.environ["LUCY_TOOL_ROUTING"] = "0"
    try:
        all_tools, no_catalog = api._tools_for_turn(msgs)
        assert all_tools is api.TOOLS and no_catalog is None                   # escape hatch: old behaviour
    finally:
        if old is None: os.environ.pop("LUCY_TOOL_ROUTING", None)
        else: os.environ["LUCY_TOOL_ROUTING"] = old

# ====================================================================================================
# routing + the loop
# ====================================================================================================

ALL = [tool("read_local_file", {"file_path": S}, ["file_path"]), tool("write_local_file", {"file_path": S, "content": S}, ["file_path", "content"]),
       tool("edit_local_file", {"file_path": S}, ["file_path"]), tool("remember", {"content": S}, ["content"]),
       tool("recall_memory", {"query": S}, []), tool("send_sticker", {"emotion": S}, ["emotion"]),
       tool("web_search", {"query": S}, ["query"]), tool("web_extract", {"urls": S}, ["urls"]),
       tool("run_shell_command", {"command": S}, ["command"]), tool("set_reminder", {"message": S, "when": S}, ["message", "when"]),
       tool("list_drive_files", {}, [])]
ALL[8]["function"]["description"] = "Run a command in the terminal. Returns its output."
ALL[10]["function"]["description"] = "List the most recent files in your Google Drive."


def names(tools):
    return [t["function"]["name"] for t in tools]


# ---------------------------------------------------------------- pure routing
def test_a_plain_chat_turn_gets_only_the_small_always_set():
    n = RT.select_tools("hi, how are you?")
    assert n == list(RT.ALWAYS) and len(n) + 2 <= 10          # + update_plan + tool_search


def test_families_follow_the_users_words():
    assert {"web_search", "web_extract"} <= set(RT.select_tools("what's the weather in Manila today?"))
    assert "set_reminder" in RT.select_tools("remind me tomorrow at 5pm to call mom")
    assert "run_shell_command" in RT.select_tools("run pip install requests")
    assert "analyze_image" in RT.select_tools("what is in this screenshot.png")
    assert {"cua_mouse", "cua_keyboard"} <= set(RT.select_tools("click the start button"))
    assert "list_drive_files" in RT.select_tools("find the budget doc on my google drive")
    assert "search_conversations" in RT.select_tools("what did we talk about yesterday")
    assert "send_file" in RT.select_tools("send me the report.pdf")
    assert "web_search" not in RT.select_tools("edit config.yaml and save it")


def test_short_follow_ups_keep_the_context_of_the_last_messages():
    hist = [{"role": "user", "content": "search for the latest iPhone"}, {"role": "assistant", "content": "ok"}]
    assert "web_search" in RT.select_tools("do it", hist)
    assert "web_search" not in RT.select_tools("do it", [{"role": "user", "content": "hello"}])
    assert "web_search" in RT.select_tools("go on", [{"role": "user", "content": [{"type": "text", "text": "google the news"}]}])


def test_available_filter_drops_unknown_names():
    assert RT.select_tools("search the web", available={"read_local_file", "web_search"}) == ["read_local_file", "web_search"]


def test_catalog_search_get_and_describe():
    cat = RT.ToolCatalog(ALL + [RT.TOOL_SEARCH])
    assert cat.get("run_shell_command") and cat.get(RT.TOOL_SEARCH_NAME) is None          # the meta tool is not in the catalog
    assert "list_drive_files" in names(cat.search("google drive"))
    assert names(cat.search("run a command"))[0] == "run_shell_command"
    assert cat.search("qqqq zzzz") == [] and cat.search("") == []
    assert RT.describe_tools(cat.search("terminal command")).startswith("- run_shell_command: Run a command in the terminal.")


# ---------------------------------------------------------------- the loop
def run_routed(script, shown, catalog, execute=None):
    srv = start_server(); srv.script = list(script)
    calls = []
    async def ex(name, args):
        calls.append((name, args)); return f"result of {name}"
    loop = AgentLoop(brain=Brain(srv.server_address[1]), tools=shown, execute=execute or ex, activity_for=lambda n, a: f"{n}:x",
                     count_tokens=lambda t: max(1, len(t) // 4), temperature=0.5, cfg=LoopConfig(), tool_catalog=catalog)
    async def go():
        return [e async for e in loop.run([{"role": "user", "content": "hi"}])]
    events = asyncio.run(go()); srv.shutdown()
    return types.SimpleNamespace(events=events, calls=calls, requests=srv.requests, loop=loop,
                                 text="".join(e.data for e in events if e.kind == "content"),
                                 errors=[e.data for e in events if e.kind == "error"],
                                 activities=[e.data for e in events if e.kind == "activity"])


def req_tools(r, i):
    return names(r.requests[i]["tools"])


def test_tool_search_adds_the_tool_for_the_rest_of_the_turn():
    shown = ALL[:2] + [RT.TOOL_SEARCH]
    r = run_routed([CALL("tool_search", {"query": "run a command"}), CALL("run_shell_command", {"command": "echo hi"}), ANS("Done.")],
                   shown, RT.ToolCatalog(ALL + [RT.TOOL_SEARCH]))
    assert "run_shell_command" not in req_tools(r, 0) and "run_shell_command" in req_tools(r, 1)
    assert r.calls == [("run_shell_command", {"command": "echo hi"})]                    # tool_search never reaches execute()
    tool_result = [m for m in r.requests[1]["messages"] if m["role"] == "tool"][0]["content"]
    assert "run_shell_command" in tool_result and "Run a command in the terminal" in tool_result
    assert r.text.endswith("Done.") and r.errors == [] and "think" in r.activities
    assert names(shown) == ["read_local_file", "write_local_file", RT.TOOL_SEARCH_NAME]      # the caller's list is not mutated


def test_a_real_tool_called_without_being_shown_is_added_and_run():
    r = run_routed([CALL("web_search", {"query": "cats"}), ANS("Found.")], ALL[:2], RT.ToolCatalog(ALL))
    assert r.calls == [("web_search", {"query": "cats"})] and r.text.endswith("Found.")
    assert "web_search" in req_tools(r, 1)


def test_without_a_catalog_an_unknown_tool_still_fails_as_before():
    r = run_routed([CALL("web_search", {"query": "cats"}), ANS("ok")], ALL[:2], None)
    assert r.calls == []
    assert "Unknown tool" in [m for m in r.requests[1]["messages"] if m["role"] == "tool"][0]["content"]


def test_tool_search_with_no_match_says_so_and_lists_what_the_model_has():
    r = run_routed([CALL("tool_search", {"query": "qqqq zzzz"}), ANS("ok")], ALL[:2] + [RT.TOOL_SEARCH], RT.ToolCatalog(ALL))
    out = [m for m in r.requests[1]["messages"] if m["role"] == "tool"][0]["content"]
    assert "No tool matches" in out and "read_local_file" in out


def test_endless_tool_search_cannot_hang_a_turn():
    script = [CALL("tool_search", {"query": f"run a command {i}"}) for i in range(8)] + [ANS("gave up searching")]
    r = run_routed(script, ALL[:2] + [RT.TOOL_SEARCH], RT.ToolCatalog(ALL))
    assert r.text.endswith("gave up searching") and r.errors == []


def test_the_loop_reports_tools_added_mid_turn():
    seen = []
    async def ex(name, args): return "ok"
    loop = AgentLoop(brain=Brain(1), tools=ALL[:2], execute=ex, activity_for=lambda n, a: n, count_tokens=lambda t: len(t) // 4,
                     temperature=0.5, cfg=LoopConfig(), tool_catalog=RT.ToolCatalog(ALL), on_tools_added=seen.append)
    assert loop._add_tools([ALL[6], ALL[0]]) == ["web_search"] and seen == [["web_search"]]      # read_local_file was already there
    assert loop._add_tools([ALL[6]]) == [] and seen == [["web_search"]]                          # nothing new -> no callback

# ====================================================================================================
# prompt order + tool-list stability
# ====================================================================================================

class setting:
    """Temporarily set LUCY_PROMPT_ORDER and fake the per-message memory/skills lookups."""
    def __init__(self, order=None, skills=False):
        self.order, self.skills = order, skills
    def __enter__(self):
        self.old = (os.environ.get("LUCY_PROMPT_ORDER"), api._memory_manager.get_contextual_memory, api._skills_manager.get_relevant_skills)
        if self.order is None: os.environ.pop("LUCY_PROMPT_ORDER", None)
        else: os.environ["LUCY_PROMPT_ORDER"] = self.order
        api._memory_manager.get_contextual_memory = lambda q: f"FACT-ABOUT<{q}>"
        api._skills_manager.get_relevant_skills = lambda q: ([{"name": "demo", "instructions": f"SKILL<{q}>"}] if self.skills else [])
        return self
    def __exit__(self, *a):
        old_order, api._memory_manager.get_contextual_memory, api._skills_manager.get_relevant_skills = self.old
        if old_order is None: os.environ.pop("LUCY_PROMPT_ORDER", None)
        else: os.environ["LUCY_PROMPT_ORDER"] = old_order


def common_prefix(a, b):
    n = 0
    while n < min(len(a), len(b)) and a[n] == b[n]:
        n += 1
    return n


def build(text):
    return api._build_messages("po-session", text)


def test_cache_prompt_is_requested_from_llama_server():
    assert api.llm.request_extras().get("cache_prompt") is True


def test_the_default_order_is_late_so_the_whole_history_stays_cached():
    with setting(None, skills=True):
        a, b = build("hello there"), build("something else entirely")
        order = api._prompt_order()
    assert order == "late" and a[:-1] == b[:-1]


def test_static_first_keeps_everything_that_never_changes_in_front_of_the_facts():
    with setting("static_first", skills=True):
        a, b = build("hello there"), build("something else entirely")
        order = api._prompt_order()                  # read inside: leaving the block restores the default ("late")
    n = common_prefix(a, b)
    assert order == "static_first"
    assert n >= 3 and a[0]["content"] == api._persona_text()            # persona + memory rules + tool rules (+ digest) are identical
    assert "FACT-ABOUT" in a[n]["content"] and "FACT-ABOUT" in b[n]["content"]      # the first difference IS the recalled facts
    assert all("FACT-ABOUT" not in m["content"] and "SKILL<" not in m["content"] for m in a[:n])
    assert [m["role"] for m in a[:n + 2]] == ["system"] * (n + 2)       # facts + skills are still system messages (no template risk)


def test_legacy_order_is_the_old_one_and_loses_the_cache_after_the_persona():
    with setting("legacy", skills=True):
        a, b = build("hello there"), build("something else entirely")
    assert common_prefix(a, b) == 1 and "FACT-ABOUT" in a[1]["content"]


def test_late_order_moves_facts_and_skills_onto_the_last_user_message():
    with setting("late", skills=True):
        a, b = build("hello there"), build("something else entirely")
    assert a[:-1] == b[:-1]                                              # everything before the user message is identical
    assert all("FACT-ABOUT" not in m["content"] for m in a[:-1] if isinstance(m["content"], str))
    last = a[-1]["content"]
    assert a[-1]["role"] == "user" and last.startswith("hello there") and "FACT-ABOUT<hello there>" in last and "SKILL<hello there>" in last


def test_an_unknown_order_falls_back_to_the_default():
    with setting("nonsense"):
        assert api._prompt_order() == "late"


# ---------------------------------------------------------------- the tool list is part of the prompt too
def _names(tools):
    return [t["function"]["name"] for t in tools]


def _turn(text, sid):
    return _names(api._tools_for_turn([{"role": "system", "content": "s"}, {"role": "user", "content": text}], None, sid)[0])


def test_tool_list_keeps_a_fixed_order_and_is_the_same_in_every_chat():
    a, b = _turn("what's the weather today?", "po-order-1"), _turn("what's the weather today?", "po-order-2")
    assert a == b and a[-1] == "tool_search"
    order = {n: i for i, n in enumerate(_names(api.TOOLS))}
    body = a[:-1]
    assert body == sorted(body, key=order.get)                           # same order as api.TOOLS, whatever the keyword order


def test_a_chats_tool_list_only_grows_and_never_reorders():
    """V6 B2 (replaces "sticky for 3 turns"): the list is at the top of the prompt; every change there made the
    model re-read the whole chat. A family a message needs is appended once and stays; nothing moves."""
    sid = "po-sticky-1"
    t1 = _turn("hi", sid)
    t2 = _turn("make me a powerpoint about cats", sid)
    assert "pptx_create" not in t1 and "pptx_create" in t2
    assert t2[:len(t1) - 1] == t1[:-1] and t2[-1] == "tool_search"                     # old ones first, same order
    assert _turn("thanks", sid) == t2 and _turn("cool", sid) == t2                       # stays, nothing moves


def test_tools_the_model_pulled_in_mid_turn_are_kept_for_the_next_turns():
    sid = "po-added-1"
    assert "github" not in _turn("hi", sid)                             # in neither core set (V6 B2: run_shell_command
    api._note_added_tools(sid, ["github"])                               # is in the 12B's): what AgentLoop reports
    assert "github" in _turn("hi again", sid)                            # after tool_search / auto-add