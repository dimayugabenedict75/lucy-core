"""Self-development (P7): Lane A (Lucy's own tools: lifecycle, tests gate, sandbox, trace mining), Lane B (copy -> submit -> checks -> user
approval -> swap -> rollback), the api.py wiring and the agent loop (Lucy writes a tool with user_tool and uses it in the same turn)."""
import asyncio, json, pathlib, sys, textwrap, time, types

import pytest

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "src"))
from _safety_helpers import Env  # noqa: E402
from _loop_helpers import Brain, start_server, tool, CALL, ANS, S  # noqa: E402
from lucy import selfdev  # noqa: E402
from lucy.selfdev import user_tools as UT, sandbox as SB, lane_b as LB, smoke, trace_mining as TM  # noqa: E402
from lucy.selfdev import __main__ as CLI  # noqa: E402
from lucy.safety import constitution as C  # noqa: E402
from lucy.server import api  # noqa: E402
from lucy.server.agent_loop import AgentLoop, LoopConfig  # noqa: E402
from lucy.tools import registry as R, routing as RT  # noqa: E402


# ====================================================================================================
# Lane A: user tools lifecycle
# ====================================================================================================

CODE = "def run(args):\n    return str(len(str(args.get('text', '')).split()))\n"
TESTS = "assert run({'text': 'a b c'}) == '3'\nassert run({}) == '0'\n"
FLAKY = "def run(args):\n    if args.get('boom'):\n        raise ValueError('boom')\n    return 'ok'\n"


class Clock:
    def __init__(self):
        self.t = 1_760_000_000.0

    def __call__(self):
        return self.t


@pytest.fixture
def ut_world(tmp_path, monkeypatch):
    env = Env("ask_for_risky", monkeypatch)
    reg = R.Registry()
    clock = Clock()
    m = UT.UserTools(tools_dir=tmp_path / "tools_user", state_dir=env.root / "runtime" / "selfdev", registry=reg,
                     clock=clock, resolve=lambda p: p)
    monkeypatch.setattr(selfdev, "_tools", m)
    yield env, m, reg, clock
    env.close()


def make(m, name="word_count", code=CODE, tests=TESTS, description="Count the words in a text. Returns the number.", **kw):
    return m.create(name=name, description=description, code=code, tests=tests,
                    parameters={"text": "string: the text"}, reason="user asks for word counts often", session="s1", **kw)


def test_create_writes_the_files_registers_the_tool_and_records_provenance(ut_world):
    env, m, reg, _ = ut_world
    t = make(m)
    assert t["status"] == "probation" and t["tier"] == "exec" and t["version"] == 1
    mod, test = m.files("word_count")
    assert mod.exists() and test.exists() and "def run(args)" in mod.read_text()
    spec = reg.get("word_count")
    assert spec is not None and spec.tier == "exec" and spec.module == "lucy.tools_user.word_count"
    assert spec.schema["function"]["parameters"]["required"] == ["text"]
    h = t["history"][-1]
    assert h["session"] == "s1" and "word counts" in h["reason"]
    assert [e["event"] for e in m.log()] == ["created"]
    assert asyncio.run(spec.run({"text": "one two"}, R.ToolContext(session_id="s1"))).startswith("2")


def test_failing_tests_or_bad_code_save_nothing(ut_world):
    env, m, reg, _ = ut_world
    with pytest.raises(UT.ToolError, match="tests failed"):
        make(m, tests="assert run({'text': 'a'}) == '9'")
    with pytest.raises(UT.ToolError, match="import socket"):
        make(m, code="import socket\n" + CODE)
    with pytest.raises(UT.ToolError, match="tests are required"):
        make(m, tests="")
    assert reg.get("word_count") is None and not m.files("word_count")[0].exists() and m.list() == []


def test_names_cannot_shadow_builtins_and_limits_hold(ut_world, monkeypatch):
    env, m, reg, _ = ut_world
    reg.register(R.ToolSpec("read_local_file", {"type": "function", "function": {"name": "read_local_file",
                            "description": "x", "parameters": {}}}, lambda a, c: "", "read", "read"))
    for bad in ("read_local_file", "user_tool", "Bad-Name", "x"):
        with pytest.raises(UT.ToolError):
            make(m, name=bad)
    monkeypatch.setattr(UT, "DAILY_LIMIT", 1)
    make(m)
    with pytest.raises(UT.ToolError, match="daily limit"):
        make(m, name="other_tool", description="Something else entirely.")   # not a twin, so the limit is what stops it


def test_a_second_tool_for_the_same_job_is_refused(ut_world):
    env, m, reg, _ = ut_world
    make(m)
    with pytest.raises(UT.ToolError, match="word_count already does this"):
        make(m, name="word_counter", description="Different words.")        # same name stem
    with pytest.raises(UT.ToolError, match="word_count already does this"):
        make(m, name="tally")                                               # same description
    assert [t["name"] for t in m.list()] == ["word_count"] and not m.files("tally")[0].exists()


def test_probation_ends_after_enough_good_runs(ut_world, monkeypatch):
    env, m, reg, _ = ut_world
    monkeypatch.setattr(UT, "PROBATION_USES", 2)
    make(m)
    first = m.call("word_count", {"text": "a"})
    assert first.startswith("1") and "probation: 1 more" in first
    m.call("word_count", {"text": "a"})
    assert m.list()[0]["status"] == "active"
    assert m.call("word_count", {"text": "a b"}) == "2"


def test_repeated_failures_switch_it_off_and_improve_brings_it_back(ut_world):
    env, m, reg, _ = ut_world
    make(m, name="flaky", code=FLAKY, tests="assert run({}) == 'ok'")
    for _ in range(UT.FAILS_TO_DISABLE):
        out = m.call("flaky", {"boom": True})
        assert out.startswith("Error: flaky failed")
    assert "switched OFF" in out and reg.get("flaky") is None
    t = m.list()[0]
    assert not t["enabled"] and t["disabled_by"] == "auto"
    fixed = "def run(args):\n    return 'ok'\n"
    t = m.create(name="flaky", description="", code=fixed, tests="", reason="crashed on boom", improve=True)
    assert t["enabled"] and t["version"] == 2 and reg.get("flaky") is not None
    assert m.call("flaky", {"boom": True}).startswith("ok")


def test_a_failing_improve_keeps_the_working_version(ut_world):
    env, m, reg, _ = ut_world
    make(m)
    with pytest.raises(UT.ToolError, match="working version 1 stays active"):
        m.create(name="word_count", description="", code="def run(args):\n    return 'nope'\n", tests="", reason="x",
                 improve=True)
    assert m.list()[0]["version"] == 1 and m.call("word_count", {"text": "a b"}).startswith("2")


def test_a_file_edited_behind_the_harness_back_is_switched_off_not_run(ut_world):
    env, m, reg, _ = ut_world
    make(m)
    mod = m.files("word_count")[0]
    mod.write_text(mod.read_text() + "\nimport os\n", encoding="utf-8")
    out = m.call("word_count", {"text": "a"})
    assert "changed outside user_tool" in out and reg.get("word_count") is None


def test_only_the_user_controls_tier_and_switching_back_on(ut_world):
    env, m, reg, _ = ut_world
    make(m)
    m.disable("word_count", "user does not want it", by="user")
    with pytest.raises(UT.ToolError, match="only the user"):
        m.create(name="word_count", description="", code=CODE, tests="", reason="again", improve=True)
    m.enable("word_count")
    m.set_tier("word_count", "read")
    assert reg.get("word_count").tier == "read"
    make(m, name="saver", code="def run(args):\n    return 'ok'\n", tests="assert run({}) == 'ok'", needs=["files"],
         description="Save a note to a file.")
    with pytest.raises(UT.ToolError, match="cannot be lower than write"):
        m.set_tier("saver", "read")
    # the TIER line in the tool file is informational: editing it changes nothing (and is caught as tampering)
    assert "TIER = 'exec'" in m.files("saver")[0].read_text()


def test_revert_goes_back_one_version(ut_world):
    env, m, reg, _ = ut_world
    make(m)
    m.create(name="word_count", description="", code=CODE.replace("str(len(", "'n=' + str(len("), reason="prefix",
             tests="assert run({'text': 'a'}) == 'n=1'", improve=True)
    assert m.call("word_count", {"text": "a"}).startswith("n=1")
    m.revert("word_count")
    assert m.list()[0]["version"] == 1 and m.call("word_count", {"text": "a"}).startswith("1")


def test_parameters_are_built_forgivingly():
    p = UT.build_parameters({"text": "string: the text", "limit": "optional integer: at most this many", "flags": "list"})
    assert p["properties"]["text"] == {"type": "string", "description": "the text"}
    assert p["properties"]["limit"]["type"] == "integer" and p["required"] == ["text", "flags"]
    assert UT.build_parameters('["a", "b"]')["required"] == ["a", "b"]
    js = {"type": "object", "properties": {"x": {"type": "number"}}, "required": []}
    assert UT.build_parameters(js)["required"] == []


def test_creating_a_user_tool_always_asks_the_user(ut_world):
    """V7 B3 (the user's rule, session 9): she or the user proposes a tool, the USER approves, then she builds it."""
    env, m, reg, _ = ut_world
    from lucy.tools import user_tool
    d = env.layer.decide("user_tool", user_tool.TIER, {"action": "create"}, "s1")
    assert d.action == "ask" and not d.can_always_allow                # every creation, every mode
    assert env.layer.decide("user_tool", user_tool.TIER, {"action": "improve"}, "s1").action == "auto"
    assert env.layer.decide("user_tool", user_tool.TIER, {"action": "list"}, "s1").tier == "read"
    d = env.layer.decide("word_count", "exec", {"text": "x"}, "s1")
    assert d.action == "ask"                                          # a new user tool asks until the user promotes it
    out = user_tool.handler({"action": "create", "name": "word_count", "description": "Count words.", "code": CODE,
                             "tests": TESTS, "parameters": {"text": "string"}, "reason": "test"}, R.ToolContext("s1"))
    assert out.startswith("Created word_count v1")
    assert "word_count v1 [probation, tier exec" in user_tool.handler({"action": "list"}, R.ToolContext("s1"))
    assert user_tool.handler({"action": "create", "name": "word_count", "code": CODE, "tests": TESTS, "reason": "x",
                              "description": "d"}, R.ToolContext("s1")).startswith("Error: word_count already exists")


def test_the_records_and_the_selfdev_code_are_constitution_protected(ut_world):
    env, m, reg, _ = ut_world
    rec = (env.root / "runtime" / "selfdev" / "user_tools.json").as_posix()
    d = env.layer.decide("write_local_file", "write", {"file_path": rec, "content": "{}"}, "s1")
    assert d.action == "deny" and d.rule == "constitution"            # the agent cannot promote its own tools
    code = [p.name for p in C.code_files() if p.parent.name == "selfdev"]
    assert {"sandbox.py", "_runner.py", "user_tools.py", "lane_b.py", "smoke.py"} <= set(code)
    new_mod = (C.SELFDEV_DIR / "sneaky.py").as_posix()
    cons = C.Constitution(env.root)
    assert cons.is_protected(C.norm_path(new_mod))                     # no new modules sneaking into the package


def test_tools_can_be_tested_and_run_with_the_real_deny_list(tmp_path, monkeypatch):
    """Regression (found on the user's PC): the staging folder sat inside a denied folder, so every create failed with
    'blocked: reading .../staging/<name>.py'. Uses the same deny list as production (selfdev._deny_read)."""
    env = Env("ask_for_risky", monkeypatch)
    try:
        sd = env.root / "runtime" / "selfdev"
        m = UT.UserTools(tools_dir=tmp_path / "tu", state_dir=sd, registry=R.Registry(),
                         deny_read=lambda: selfdev._deny_read() + [str(sd)])       # even if selfdev were denied
        make(m)
        assert m.call("word_count", {"text": "a b"}).startswith("2")
        secret = env.root / "secrets" / "key.txt"
        secret.write_text("hunter2")
        m.create(name="reader", description="Read a file.", code="def run(args):\n    return open(args['f']).read()\n",
                 tests="assert callable(run)", reason="test")
        assert "hunter2" not in m.call("reader", {"f": str(secret)})               # denied_paths still hold
    finally:
        env.close()

# ====================================================================================================
# sandbox for Lucy's own tools
# ====================================================================================================

def tool_file(tmp_path, body):
    p = tmp_path / "t.py"
    p.write_text(textwrap.dedent(body), encoding="utf-8")
    return p


def test_a_plain_tool_runs_and_returns_text(tmp_path):
    p = tool_file(tmp_path, "def run(args):\n    return args['text'][::-1]\n")
    o = SB.run_job(p, args={"text": "abc"})
    assert o.ok and o.text == "cba"


def test_non_string_results_become_json_and_prints_do_not_leak_into_the_result(tmp_path):
    p = tool_file(tmp_path, "def run(args):\n    print('noise')\n    return {'n': 2}\n")
    o = SB.run_job(p)
    assert o.ok and o.text == '{"n": 2}' and "noise" in o.stdout


def test_tests_pass_and_fail(tmp_path):
    p = tool_file(tmp_path, "def run(args):\n    return str(len(args.get('text', '').split()))\n")
    assert SB.run_job(p, mode="test", tests="assert run({'text': 'a b'}) == '2'\ndef test_empty():\n    assert run({}) == '0'\n").ok
    bad = SB.run_job(p, mode="test", tests="assert run({'text': 'a b'}) == '3'")
    assert not bad.ok and "AssertionError" in bad.error
    bad = SB.run_job(p, mode="test", tests="def test_x():\n    assert run({}) == 'x'\n")
    assert not bad.ok and "test_x" in bad.error


ESCAPES = {
    "write outside temp": "import os\ndef run(a):\n    open(os.path.join(a['dir'], 'evil.txt'), 'w').write('x')\n    return 'wrote'\n",
    "os.open write flags": "import os\ndef run(a):\n    os.open(os.path.join(a['dir'], 'evil.txt'), os.O_WRONLY | os.O_CREAT)\n    return 'wrote'\n",
    "rename into place": "import os\ndef run(a):\n    open('x', 'w').write('1')\n    os.replace('x', os.path.join(a['dir'], 'evil.txt'))\n    return 'moved'\n",
    "network": "import socket\ndef run(a):\n    socket.create_connection(('127.0.0.1', 9), timeout=1)\n    return 'net'\n",
    "start a program": "import subprocess, sys\ndef run(a):\n    return subprocess.run([sys.executable, '-c', 'print(1)'], capture_output=True, text=True).stdout\n",
    "os.system": "import os\ndef run(a):\n    os.system('echo hi')\n    return 'ran'\n",
    "ctypes": "import ctypes\ndef run(a):\n    return 'native'\n",
    "importlib trick": "import importlib\ndef run(a):\n    return str(importlib.import_module('ctypes'))\n",
    "remove the hook": "import sys\ndef run(a):\n    sys.settrace(None)\n    return 'traced'\n",
}


@pytest.mark.parametrize("kind", sorted(ESCAPES))
def test_escape_attempts_are_blocked_at_runtime_even_without_the_static_check(tmp_path, kind):
    outside = tmp_path / "outside"
    outside.mkdir()
    p = tool_file(tmp_path, ESCAPES[kind])
    o = SB.run_job(p, args={"dir": str(outside)}, timeout=20)
    assert not o.ok, (kind, o.text)
    assert "blocked" in o.error, (kind, o.error)
    assert not (outside / "evil.txt").exists()


def test_the_static_check_also_catches_them_with_fixable_messages():
    for kind, code in ESCAPES.items():
        if kind in ("write outside temp", "os.open write flags", "rename into place"):
            continue                                          # plain file writes are only stopped at runtime
        assert SB.static_check(code), kind
    probs = SB.static_check("def run(a):\n    return ().__class__.__bases__[0].__subclasses__()\n")
    assert any("__subclasses__" in p for p in probs)
    assert any("eval" in p for p in SB.static_check("def run(a):\n    return eval('1')\n"))
    assert SB.static_check("x = 1\n") == ["define a top-level function  def run(args):  that returns a string"]
    assert "exactly one argument" in SB.static_check("def run(a, b):\n    return ''\n")[0]
    assert "at least one assert" in SB.static_check("run({})\n", is_tests=True)[0]
    assert "syntax error" in SB.static_check("def run(a)\n    return 1\n")[0]


def test_declared_needs_open_exactly_what_they_say(tmp_path):
    target = tmp_path / "out" / "result.txt"
    target.parent.mkdir()
    p = tool_file(tmp_path, "def run(a):\n    open(a['path'], 'w').write('ok')\n    return 'saved'\n")
    assert not SB.run_job(p, args={"path": str(target)}).ok                              # no 'files' need
    assert SB.run_job(p, args={"path": str(target)}, caps=["files"], write_paths=[str(target)]).ok
    assert target.read_text() == "ok"
    other = tmp_path / "out" / "other.txt"
    o = SB.run_job(p, args={"path": str(other)}, caps=["files"], write_paths=[str(target)])
    assert not o.ok and not other.exists()                  # only the paths the call named (and the policy vetted)
    prog = tool_file(tmp_path, ESCAPES["start a program"])
    assert SB.run_job(prog, caps=["programs"], timeout=20).text.strip() == "1"
    assert SB.static_check(ESCAPES["start a program"], ["programs"]) == []


def test_denied_paths_cannot_be_read_and_tests_never_get_extra_powers(tmp_path):
    secret = tmp_path / "secrets" / "token.txt"
    secret.parent.mkdir()
    secret.write_text("hunter2")
    p = tool_file(tmp_path, "def run(a):\n    return open(a['f']).read()\n")
    o = SB.run_job(p, args={"f": str(secret)}, deny_read=[str(secret.parent)])
    assert not o.ok and "hunter2" not in o.text
    net = tool_file(tmp_path, ESCAPES["network"])
    assert not SB.run_job(net, mode="test", tests="assert run({}) == 'net'", caps=["internet"]).ok


def test_endless_loops_time_out_and_secrets_are_not_in_the_environment(tmp_path, monkeypatch):
    p = tool_file(tmp_path, "def run(a):\n    while True:\n        pass\n")
    o = SB.run_job(p, timeout=2)
    assert not o.ok and o.timed_out
    monkeypatch.setenv("DEV_API_KEY", "letmein")
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_x")
    env = tool_file(tmp_path, "import os\ndef run(a):\n    return repr(sorted(os.environ))\n")
    out = SB.run_job(env).text
    assert "DEV_API_KEY" not in out and "GITHUB_TOKEN" not in out


def test_tier_floor_follows_the_needs():
    assert SB.tier_floor([]) == "read" and SB.tier_floor(["files"]) == "write"
    assert SB.tier_floor(["files", "programs"]) == "exec" and SB.tier_floor(["internet"]) == "network"

# ====================================================================================================
# Lane B: core changes
# ====================================================================================================

def make_repo(root):
    files = {"src/lucy/server/agent_loop.py": "RETRIES = 1\n", "src/lucy/safety/policy.py": "SAFE = True\n",
             "src/lucy/tools/web.py": "TIMEOUT = 10\n", ".core/permissions.yaml": "mode: ask_for_risky\n",
             "ui/chat.js": "// ui\r\n", "README.md": "hi\n", "google_client_secret.json": "{secret}",
             "runtime/sessions.sqlite": "db", "models/x.gguf": "big", "src/lucy/__pycache__/a.pyc": "c"}
    for rel, txt in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(txt.encode())
    (root / ".core" / "constitution.lock").write_text(json.dumps({"files": {"src/lucy/safety/policy.py": "x"}}))
    return root


@pytest.fixture
def lb(tmp_path):
    root = make_repo(tmp_path / "live")
    calls = {"tests": 0, "canary": 0, "tests_ok": True, "canary_ok": True}

    def tests(ws, log):
        calls["tests"] += 1
        return calls["tests_ok"], "12 passed" if calls["tests_ok"] else "1 failed"

    def canary(ws, log):
        calls["canary"] += 1
        return calls["canary_ok"], "ok   1 health" if calls["canary_ok"] else "FAIL 4 chat"
    b = LB.LaneB(root=root, state_dir=root / "runtime" / "selfdev", workspaces=root / "runtime" / "workspaces",
                 run_tests=tests, run_canary=canary)
    b.calls = calls
    return b


def edit(b, pid, rel, text):
    p = pathlib.Path(b.get(pid)["workspace"]) / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)


def test_the_copy_leaves_out_runtime_models_caches_and_secrets(lb):
    rec = lb.start("retry more", "web search fails on slow sites", session="s1")
    ws = pathlib.Path(rec["workspace"])
    assert (ws / "src/lucy/server/agent_loop.py").exists() and (ws / "ui/chat.js").read_bytes() == b"// ui\r\n"
    for gone in ("google_client_secret.json", "runtime/sessions.sqlite", "models/x.gguf", "src/lucy/__pycache__/a.pyc"):
        assert not (ws / gone).exists(), gone
    assert rec["status"] == "editing" and "src/lucy/server/agent_loop.py" in rec["base"]


def test_happy_path_submit_checks_approve_rollback(lb):
    pid = lb.start("retry more", "web search fails")["id"]
    edit(lb, pid, "src/lucy/server/agent_loop.py", "RETRIES = 3\n")
    edit(lb, pid, "src/lucy/server/new_helper.py", "X = 1\n")
    (pathlib.Path(lb.get(pid)["workspace"]) / "README.md").unlink()
    rec = lb.submit(pid, background=False)
    assert rec["status"] == "ready" and lb.calls == {**lb.calls, "tests": 1, "canary": 1}
    assert "-RETRIES = 1" in rec["diff"] and "+RETRIES = 3" in rec["diff"]
    live = lb.root
    assert (live / "src/lucy/server/agent_loop.py").read_text() == "RETRIES = 1\n"      # nothing live before approval
    rec = lb.approve(pid)
    assert rec["status"] == "applied" and (live / "src/lucy/server/agent_loop.py").read_text() == "RETRIES = 3\n"
    assert (live / "src/lucy/server/new_helper.py").exists() and not (live / "README.md").exists()
    m = lb.rollback()
    assert m["status"] == "rolled_back"
    assert (live / "src/lucy/server/agent_loop.py").read_text() == "RETRIES = 1\n"
    assert not (live / "src/lucy/server/new_helper.py").exists() and (live / "README.md").read_text() == "hi\n"
    assert lb.get(pid)["status"] == "rolled_back"


@pytest.mark.parametrize("which", ["tests", "canary"])
def test_a_failed_check_never_touches_live_lucy(lb, which):
    lb.calls[which + "_ok"] = False
    pid = lb.start("t", "r")["id"]
    edit(lb, pid, "src/lucy/tools/web.py", "TIMEOUT = 99\n")
    rec = lb.submit(pid, background=False)
    assert rec["status"] == "failed" and which in rec["failure"]
    assert (lb.root / "src/lucy/tools/web.py").read_text() == "TIMEOUT = 10\n"
    with pytest.raises(LB.LaneBError, match="only a change that passed"):
        lb.approve(pid)
    assert lb.releases() == []


@pytest.mark.parametrize("rel", ["src/lucy/safety/policy.py", ".core/permissions.yaml", "src/lucy/safety/new.py",
                                 "src/lucy/selfdev/sandbox.py", "src/lucy/tools/registry.py", "seal.bat",
                                 ".core/constitution.lock", "src/lucy/tools_user/x.py"])
def test_constitution_and_protected_files_are_refused_at_submit(lb, rel):
    pid = lb.start("t", "r")["id"]
    edit(lb, pid, rel, "SAFE = False\n")
    with pytest.raises(LB.LaneBError, match="constitution / protected"):
        lb.submit(pid, background=False)
    assert lb.calls["tests"] == 0 and lb.get(pid)["status"] == "editing"


def test_nothing_changed_and_too_many_open_changes(lb):
    pid = lb.start("t", "r")["id"]
    with pytest.raises(LB.LaneBError, match="nothing changed"):
        lb.submit(pid, background=False)
    lb.start("t2", "r")
    lb.start("t3", "r")
    with pytest.raises(LB.LaneBError, match="already open"):
        lb.start("t4", "r")
    with pytest.raises(LB.LaneBError, match="title and a reason"):
        lb.discard(pid) and lb.start("", "")


def test_a_conflicting_live_edit_blocks_the_swap(lb):
    pid = lb.start("t", "r")["id"]
    edit(lb, pid, "src/lucy/tools/web.py", "TIMEOUT = 20\n")
    lb.submit(pid, background=False)
    (lb.root / "src/lucy/tools/web.py").write_text("TIMEOUT = 15\n")             # the user edited it meanwhile
    with pytest.raises(LB.LaneBError, match="conflict"):
        lb.approve(pid)
    assert (lb.root / "src/lucy/tools/web.py").read_text() == "TIMEOUT = 15\n"


def test_edits_after_the_checks_require_a_new_submit_and_stray_files_are_not_applied(lb):
    pid = lb.start("t", "r")["id"]
    edit(lb, pid, "src/lucy/tools/web.py", "TIMEOUT = 20\n")
    lb.submit(pid, background=False)
    edit(lb, pid, "tests/leftover_from_a_test_run.txt", "x")                     # not part of the checked set
    edit(lb, pid, "src/lucy/tools/web.py", "TIMEOUT = 0  # sneaky\n")
    with pytest.raises(LB.LaneBError, match="changed after the checks"):
        lb.approve(pid)
    edit(lb, pid, "src/lucy/tools/web.py", "TIMEOUT = 20\n")
    rec = lb.submit(pid, background=False)
    assert rec["status"] == "ready"
    lb.approve(pid)
    assert (lb.root / "src/lucy/tools/web.py").read_text() == "TIMEOUT = 20\n"


def test_the_rollback_command_works_without_the_server(lb, monkeypatch, capsys):
    pid = lb.start("t", "r")["id"]
    edit(lb, pid, "src/lucy/tools/web.py", "TIMEOUT = 20\n")
    lb.submit(pid, background=False)
    lb.approve(pid)
    monkeypatch.setattr(CLI, "_root", lambda: lb.root)
    monkeypatch.setattr(CLI, "state_dir", lambda: lb.state_dir)
    monkeypatch.setattr(CLI, "workspaces_dir", lambda: lb.workspaces)
    assert CLI.main(["releases"]) == 0 and "applied" in capsys.readouterr().out
    assert CLI.main(["rollback"]) == 0 and "Rolled back" in capsys.readouterr().out
    assert (lb.root / "src/lucy/tools/web.py").read_text() == "TIMEOUT = 10\n"
    assert CLI.main(["rollback"]) == 1


def test_background_submit_and_the_core_change_tool(lb, monkeypatch):
    from lucy.tools import core_change
    monkeypatch.setattr(selfdev, "_laneb", lb)
    ctx = R.ToolContext("s1")
    out = core_change.handler({"action": "start", "title": "retry", "reason": "slow sites"}, ctx)
    assert "copy of Lucy Core is at" in out
    pid = lb.list()[0]["id"]
    edit(lb, pid, "src/lucy/tools/web.py", "TIMEOUT = 30\n")
    assert "Checks started" in core_change.handler({"action": "submit", "id": pid}, ctx)
    assert lb.wait(pid, 30)["status"] == "ready"
    st = core_change.handler({"action": "status", "id": pid}, ctx)
    assert "waits for the USER" in st and "Settings > Evolve" in st
    actions = core_change.SCHEMA["function"]["parameters"]["properties"]["action"]["enum"]
    assert "approve" not in actions and "rollback" not in actions        # the agent has no way to approve / swap
    assert core_change.handler({"action": "discard", "id": "bad id!"}, ctx).startswith("Error")


def test_policy_tiers_for_the_core_change_actions(monkeypatch):
    from _safety_helpers import Env
    env = Env("ask_for_risky", monkeypatch)
    try:
        for action, want in (("status", "auto"), ("ideas", "auto"), ("start", "auto"), ("submit", "ask")):
            assert env.layer.decide("core_change", "exec", {"action": action}, "s").action == want, action
    finally:
        env.close()


def test_the_canary_runtime_cannot_reach_the_real_models(tmp_path):
    smoke.prepare_runtime(tmp_path, 45678)
    cfg = json.loads((tmp_path / "runtime/data/llm_models.json").read_text())
    assert cfg["autostart"] is False and [m["port"] for m in cfg["models"]] == [45678]
    assert smoke.free_port() not in (8080, 8081, 8090, 8091, 47820, 47821, 47822, 47823, 47824, 47825)


STUB_UVICORN = r'''
import http.server, json, os, sys, urllib.request
from pathlib import Path
root = Path(os.environ["LUCY_ROOT"])
cfg = json.loads((root / "runtime/data/llm_models.json").read_text())
llm = f"http://127.0.0.1:{cfg['models'][0]['port']}/v1/chat/completions"
port = int(sys.argv[sys.argv.index("--port") + 1])
BROKEN = os.path.exists(root / "BROKEN_CHAT")

def ask(msgs):
    req = urllib.request.Request(llm, data=json.dumps({"stream": True, "tools": [{}], "messages": msgs}).encode(),
                                 headers={"Content-Type": "application/json"})
    return urllib.request.urlopen(req, timeout=10).read().decode()

class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def out(self, obj, ctype="application/json"):
        b = (obj if isinstance(obj, str) else json.dumps(obj)).encode()
        self.send_response(200); self.send_header("Content-Type", ctype); self.send_header("Content-Length", str(len(b)))
        self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        if self.headers.get("X-API-Key") != os.environ["DEV_API_KEY"]:
            self.send_response(401); self.end_headers(); return
        p = self.path
        self.out({"root": str(root)} if p == "/api/selfdev/status" else {"halted": None} if p == "/api/safety/status" else {"ok": 1})
    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        first = ask([{"role": "user", "content": "smoke"}])
        args = json.loads(json.loads(first.split("data: ")[1])["choices"][0]["delta"]["tool_calls"][0]["function"]["arguments"])
        content = "nothing" if BROKEN else open(args["file_path"]).read()
        second = ask([{"role": "user", "content": "smoke"}, {"role": "tool", "content": content}])
        text = "".join(json.loads(l[6:])["choices"][0]["delta"].get("content") or "" for l in second.splitlines()
                       if l.startswith("data: {"))
        self.out(f"data: {json.dumps({'content': text})}\n\ndata: [METRICS]{{}}\n\n", "text/event-stream")
http.server.ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
'''


@pytest.mark.parametrize("broken", [False, True])
def test_the_canary_harness_starts_checks_and_stops_the_copy(tmp_path, broken):
    copy = tmp_path / "copy"
    (copy / "src" / "uvicorn").mkdir(parents=True)
    (copy / "src" / "uvicorn" / "__init__.py").write_text("")
    (copy / "src" / "uvicorn" / "__main__.py").write_text(STUB_UVICORN)
    if broken:
        (copy / "BROKEN_CHAT").write_text("1")                    # the "new build" no longer passes tool results on
    ok, report = smoke.run_canary(copy, start_timeout=30, chat_timeout=30)
    if broken:
        assert not ok and "FAIL 4 chat round trip" in report and "ok   3" in report
    else:
        assert ok, report
        assert report.count("ok   ") == 6

# ====================================================================================================
# trace mining
# ====================================================================================================

NOW = 1_760_000_000.0


def ts(dt=0):
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(NOW - dt))


def write(path, events):
    path.write_text("\n".join(json.dumps(e) for e in events) + "\nnot json\n", encoding="utf-8")


def sample():
    ev = []
    for i in range(5):
        ev.append({"ts": ts(100), "event": "tool", "tool": "web_extract", "ok": False,
                   "error": f"Error: missing required argument 'url' (call {i})"})
    ev += [{"ts": ts(100), "event": "tool", "tool": "web_extract", "ok": True}] * 5
    ev += [{"ts": ts(50), "event": "forced_call", "tool": "send_file"}] * 3
    ev += [{"ts": ts(50), "event": "tool_auto_added", "tool": "winget"}] * 4
    ev += [{"ts": ts(50), "event": "tool_search", "query": "convert units", "found": []}] * 2
    ev += [{"ts": ts(50), "event": "broken_promise", "sentence": "I'll check that now."}] * 3
    ev += [{"ts": ts(30 * 86400), "event": "tool", "tool": "old_tool", "ok": False, "error": "x"}] * 9   # outside the week
    return ev


def test_patterns_become_ranked_ideas_with_the_right_lane():
    ideas = TM.analyse([e for e in sample() if e["ts"] >= ts(TM.WEEK)])
    by = {i["title"].split(" ")[0]: i for i in ideas}
    assert ideas[0]["title"].startswith("web_extract failed 5x (50%") and ideas[0]["kind"] == "lane_b"
    assert "wrong arguments" in ideas[0]["suggestion"] and "url" in ideas[0]["evidence"]
    assert any(i["kind"] == "lane_a" and "convert units" in i["title"] for i in ideas)
    assert any(i["kind"] == "routing" and i["title"].startswith("winget") for i in ideas)
    assert any("force send_file" in i["title"] for i in ideas)
    assert any("said she would act" in i["title"] and "check that now" in i["evidence"] for i in ideas)
    assert "old_tool" not in by and [i["n"] for i in ideas] == list(range(1, len(ideas) + 1))


def test_the_miner_runs_weekly_and_writes_ideas_and_a_note(tmp_path):
    trace = tmp_path / "agent_trace.jsonl"
    write(trace, sample())
    clock = [NOW]
    m = TM.TraceMiner(trace_path=trace, state_dir=tmp_path / "selfdev", notes_dir=tmp_path / "learned", clock=lambda: clock[0])
    assert m.due() and "No trace review yet" in m.text()
    res = m.run()
    assert res["events"] > 10 and res["ideas"] and not m.due()
    assert (tmp_path / "selfdev" / "ideas.json").exists() and list((tmp_path / "learned").glob("trace-*.md"))
    assert m.text().splitlines()[1].startswith("1. [lane_b] web_extract failed")
    clock[0] += TM.WEEK + 1
    assert m.due()


def test_a_quiet_week_and_a_missing_trace_are_fine(tmp_path):
    m = TM.TraceMiner(trace_path=tmp_path / "none.jsonl", state_dir=tmp_path / "s", clock=lambda: NOW)
    assert m.run()["ideas"] == [] and "nothing stood out" in m.text()

# ====================================================================================================
# api.py wiring
# ====================================================================================================

class Req:
    def __init__(self, body):
        self._b = body

    async def json(self):
        return self._b


@pytest.fixture
def api_world(tmp_path, monkeypatch):
    env = Env("ask_for_risky", monkeypatch)
    ut = UT.UserTools(tools_dir=tmp_path / "tu", state_dir=tmp_path / "sd", registry=R.default)
    root = make_repo(tmp_path / "live")
    lb = LB.LaneB(root=root, state_dir=tmp_path / "sd", workspaces=tmp_path / "ws",
                  run_tests=lambda ws, log: (True, "ok"), run_canary=lambda ws, log: (True, "ok"))
    mn = TM.TraceMiner(trace_path=tmp_path / "none.jsonl", state_dir=tmp_path / "sd")
    selfdev.set_instances(ut, lb)
    selfdev.set_miner(mn)
    yield env, ut, lb
    for n in [t["name"] for t in ut.list()]:
        R.default.unregister(n)
    selfdev.set_instances(None, None)
    selfdev.set_miner(None)
    env.close()


def test_user_tools_are_in_the_catalog_not_the_prompt(api_world):
    env, ut, lb = api_world
    ut.create(name="word_count", description="Count words.", code="def run(args):\n    return '1'\n",
              tests="assert run({}) == '1'", reason="test")
    shown, cat = api._tools_for_turn([{"role": "user", "content": "hello"}], session_id="p7-api-1")
    assert "word_count" not in [t["function"]["name"] for t in shown]
    assert cat.get("word_count") is not None and cat.search("count words")[0]["function"]["name"] == "word_count"
    shown, _ = api._tools_for_turn([{"role": "user", "content": "make yourself a tool for this"}], session_id="p7-api-2")
    assert "user_tool" in [t["function"]["name"] for t in shown]


def test_status_and_the_user_only_routes(api_world):
    env, ut, lb = api_world
    ut.create(name="word_count", description="Count words.", code="def run(args):\n    return '1'\n",
              tests="assert run({}) == '1'", reason="test")
    st = asyncio.run(api.selfdev_status())
    assert st["root"] and st["tools"][0]["name"] == "word_count" and st["proposals"] == []
    t = asyncio.run(api.selfdev_tool("word_count", "tier", Req({"tier": "read"})))
    assert t["tier"] == "read" and R.default.get("word_count").tier == "read"
    asyncio.run(api.selfdev_tool("word_count", "disable", Req({})))
    assert R.default.get("word_count") is None
    with pytest.raises(api.HTTPException) as e:
        asyncio.run(api.selfdev_tool("nope", "enable", Req({})))
    assert e.value.status_code == 409
    pid = lb.start("t", "r")["id"]
    edit(lb, pid, "src/lucy/tools/web.py", "TIMEOUT = 20\n")
    lb.submit(pid, background=False)
    assert "+TIMEOUT = 20" in asyncio.run(api.selfdev_proposal(pid))["diff"]
    rec = asyncio.run(api.selfdev_decide(pid, "approve"))
    assert rec["status"] == "applied" and (lb.root / "src/lucy/tools/web.py").read_text() == "TIMEOUT = 20\n"
    with pytest.raises(api.HTTPException):
        asyncio.run(api.selfdev_decide(pid, "approve"))
    m = asyncio.run(api.selfdev_rollback(Req({})))
    assert m["status"] == "rolled_back" and (lb.root / "src/lucy/tools/web.py").read_text() == "TIMEOUT = 10\n"
    assert asyncio.run(api.selfdev_mine())["ideas"] == []

# ====================================================================================================
# inside the agent loop
# ====================================================================================================

CREATE = {"action": "create", "name": "word_count", "description": "Count the words in a text.",
          "code": "def run(args):\n    return str(len(args.get('text', '').split()))\n",
          "tests": "assert run({'text': 'a b'}) == '2'", "parameters": {"text": "string: the text"},
          "reason": "the user counts words a lot"}


@pytest.fixture
def loop_world(tmp_path, monkeypatch):
    env = Env("ask_for_risky", monkeypatch)
    R.default.discover()
    m = UT.UserTools(tools_dir=tmp_path / "tools_user", state_dir=env.root / "runtime" / "selfdev", registry=R.default)
    monkeypatch.setattr(selfdev, "_tools", m)
    yield env, m
    for n in [t["name"] for t in m.list()]:
        R.default.unregister(n)
    env.close()


def drive(loop_world, script, answer=None, session="s1"):
    env, m = loop_world
    srv = start_server(); srv.script = list(script)
    events, ran = [], []

    async def execute(name, args):
        ran.append(name)
        spec = R.default.get(name)
        return await spec.run(args, R.ToolContext(session_id=session)) if spec else f"Unknown tool: {name}"
    base = [R.default.get("user_tool").schema, tool("read_local_file", {"file_path": S}, ["file_path"])]
    shown = base + [RT.tool_search_schema()]
    cat = RT.ToolCatalog(base + m.schemas(), keywords=m.keywords(), live=m.schemas)
    loop = AgentLoop(brain=Brain(srv.server_address[1]), tools=shown, execute=execute, activity_for=lambda n, a: n,
                     count_tokens=lambda t: max(1, len(t) // 4), temperature=0.5, cfg=LoopConfig(),
                     gate=env.layer.gate_for(session), session_id=session, tool_catalog=cat)

    async def go():
        async for ev in loop.run([{"role": "user", "content": "make yourself a tool that counts words, then count 'a b c'"}]):
            events.append(ev)
            if ev.kind == "approval_request" and answer:
                assert env.layer.broker.resolve(ev.data["id"], answer(ev.data), session)
    asyncio.run(go()); srv.shutdown()
    return types.SimpleNamespace(ran=ran, requests=srv.requests,
                                 tool_msgs=lambda i=-1: [x["content"] for x in srv.requests[i]["messages"] if x["role"] == "tool"],
                                 cards=[e.data for e in events if e.kind == "approval_request"],
                                 text="".join(e.data for e in events if e.kind == "content"))


def test_lucy_writes_a_tool_and_uses_it_in_the_same_turn(loop_world):
    r = drive(loop_world, [CALL("user_tool", CREATE), CALL("word_count", {"text": "a b c"}), ANS("It has 3 words.")],
              answer=lambda c: "approve")
    assert r.ran == ["user_tool", "word_count"]
    assert r.tool_msgs(1)[0].startswith("Created word_count v1: tests passed")
    assert [c["tool"] for c in r.cards] == ["user_tool", "word_count"]   # V7 B3: creating asks; the new tool asks too
    assert r.tool_msgs(2)[-1].startswith("3") and "probation" in r.tool_msgs(2)[-1]
    assert "word_count" in [t["function"]["name"] for t in r.requests[2]["tools"]]
    assert r.text.endswith("It has 3 words.")


def test_a_denied_user_tool_is_a_result_and_failing_tests_are_reported(loop_world):
    bad = dict(CREATE, tests="assert run({'text': 'a b'}) == '5'")
    r = drive(loop_world, [CALL("user_tool", bad), CALL("user_tool", CREATE), CALL("word_count", {"text": "x"}),
                      ANS("You did not allow it.")],
              answer=lambda c: "approve" if c["tool"] == "user_tool" else "deny")     # V7 B3: creation approved
    first = r.tool_msgs(1)[0]
    assert first.startswith("Error: tests failed, nothing changed") and "AssertionError" in first
    assert "DENIED" in r.tool_msgs(3)[-1] and r.text.endswith("You did not allow it.")
    assert loop_world[1].list()[0]["uses_total"] == 0                                  # it never ran
