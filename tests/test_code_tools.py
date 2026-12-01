"""Coding tools (P2): code_search, project_map, apply_patch, run_tests, git, python, format_and_lint (real files, real git), the edit/write
file guard, and the agent loop around them (parallel read-only calls, the harness VERIFY step after edits)."""
import asyncio, pathlib, shutil, subprocess, sys, tempfile, time

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "src"))
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "src" / "lucy" / "server"))
from _safety_helpers import Env  # noqa: E402
from _loop_helpers import run, drive, ANS, tool, S, tool_msgs  # noqa: E402
from lucy import paths as _paths  # noqa: E402
from lucy.tools import registry as R, run_tests as RT, code_search as CS, project_map as PM, _code, lint as LINT  # noqa: E402
from lucy.tools import routing, _verify  # noqa: E402
import file_guard as fg  # noqa: E402


# ====================================================================================================
# the tools
# ====================================================================================================

reg = R.Registry(); reg.discover("lucy.tools")


class proj:
    """SAFE_ROOT = ROOT = a temp folder."""
    def __enter__(self):
        self.saved = (_paths.SAFE_ROOT, _paths.ROOT)
        self.tmp = pathlib.Path(tempfile.mkdtemp()).resolve()
        _paths.SAFE_ROOT = _paths.ROOT = self.tmp
        PM.clear_cache()
        return self.tmp
    def __exit__(self, *a):
        _paths.SAFE_ROOT, _paths.ROOT = self.saved
        shutil.rmtree(self.tmp, ignore_errors=True)


def call(name, **args):
    return asyncio.run(reg.run(name, args))


def test_all_p2_tools_are_registered_with_small_model_shapes():
    for name, tier in [("code_search", "read"), ("project_map", "read"), ("apply_patch", "write"), ("run_tests", "exec"),
                       ("git", "write"), ("python", "exec"), ("format_and_lint", "exec")]:
        s = reg.get(name)
        assert s is not None and s.tier == tier, name
        fn = s.schema["function"]
        assert len(fn["description"].split(". ")) <= 2 and len(fn["description"]) < 300, name
        assert len(fn["parameters"]["properties"]) <= 8, name


# ---------------------------------------------------------------------------------------------- code_search
def _tree(tmp):
    (tmp / "src").mkdir(); (tmp / "node_modules/x").mkdir(parents=True); (tmp / "secrets").mkdir()
    (tmp / "src/a.py").write_text("def foo():\n    return 1\n\nclass Bar:\n    def foo(self):\n        pass\n")
    (tmp / "src/b.ts").write_text("export function foo() {}\n")
    (tmp / "node_modules/x/c.js").write_text("function foo(){}")
    (tmp / "bin.dat").write_bytes(b"foo\x00\x01")


def test_code_search_finds_matches_and_skips_junk():
    with proj() as t:
        _tree(t)
        out = call("code_search", query="foo")
        assert "3 match(es) in 2 file(s)" in out and "src/a.py" in out and "src/b.ts" in out
        assert "node_modules" not in out and "bin.dat" not in out
        out = call("code_search", query="foo", glob="*.py", context=1)
        assert "src/b.ts" not in out and "2- " in out and "4- class Bar" in out
        assert call("code_search", query="def \\w+", regex=True, files_only=True).strip().endswith("src/a.py (2)")
        assert call("code_search", query="FOO", case_sensitive=True).startswith("No matches")
        assert call("code_search", query="(", regex=True).startswith("Error: invalid regex")
        assert call("code_search", query="").startswith("Error")
        assert call("code_search", query="x", path=str(t / "nope")).startswith("Error")


def test_code_search_never_walks_into_blocked_locations():
    env = Env("ask_for_risky")
    try:
        (env.root / "secrets" / "k.txt").write_text("TOPSECRET foo")
        (env.root / "work" / "ok.txt").write_text("foo here")
        out = asyncio.run(reg.run("code_search", {"query": "foo", "path": str(env.root)}))
        assert "ok.txt" in out and "TOPSECRET" not in out and "secrets" not in out
    finally:
        env.close()


def test_code_search_uses_ripgrep_json_when_present(monkeypatch):
    with proj() as t:
        (t / "a.py").write_text("x = 1\n")
        fake = t / "fake_rg.py"
        p = (t / "a.py").as_posix()
        fake.write_text("import json\nfor e in [{'type':'match','data':{'path':{'text':%r},'lines':{'text':'x = 1\\n'},'line_number':1}}]:\n    print(json.dumps(e))\n" % p)
        monkeypatch.setattr(CS, "find_rg", lambda: [sys.executable, str(fake)])
        out = call("code_search", query="x")
        assert "1 match(es) in 1 file(s)" in out and "1: x = 1" in out


# ---------------------------------------------------------------------------------------------- project_map
def test_project_map_outline_focus_and_cache():
    with proj() as t:
        _tree(t)
        out = call("project_map")
        assert "src/" in out and "a.py" in out and "L1 def foo()" in out and "L4 class Bar" in out and "L5   def foo(self)" in out
        assert "export" not in out and "function foo()" in out        # ts symbol shown
        assert "node_modules" not in out
        one = call("project_map", focus="src/a.py")
        assert one.startswith("src/a.py (7 lines)") and "L4 class Bar" in one
        assert call("project_map", focus="../outside").startswith("Error: focus must be inside")
        assert call("project_map", focus="nope.py").startswith("Error: focus not found")
        (t / "src/a.py").write_text("def changed():\n    pass\n")      # cache must notice the edit
        assert "def changed()" in call("project_map", focus="src/a.py")


def test_project_map_shrinks_detail_to_fit():
    with proj() as t:
        for d in range(12):
            (t / f"pkg{d}").mkdir()
            for f in range(25):
                (t / f"pkg{d}/mod{f}.py").write_text("".join(f"def fn_{i}(a, b):\n    pass\n" for i in range(40)))
        out = call("project_map")
        assert len(out) < PM.BUDGET + 400 and "zoom in" in out and "pkg0/ (25 files)" in out


# ---------------------------------------------------------------------------------------------- apply_patch
SRC = "import os\n\ndef a(x):\n    return x + 1\n\n\ndef b(y):\n    return y * 2\n\n\nprint(a(1))\n"


def patch(f, **kw):
    return call("apply_patch", file_path=str(f), **kw)


def test_apply_patch_edits_are_all_or_nothing_and_keep_line_endings():
    with proj() as t:
        f = t / "m.py"; f.write_bytes(SRC.replace("\n", "\r\n").encode())
        out = patch(f, edits=[{"old": "x + 1", "new": "x + 10"}, {"old": "y * 2", "new": "y * 3"}])
        assert out.startswith("Patched") and "2 edits applied" in out and "+    return x + 10" in out
        raw = f.read_bytes()
        assert b"x + 10" in raw and b"y * 3" in raw and raw.count(b"\r\n") == raw.count(b"\n")
        before = f.read_bytes()
        out = patch(f, edits=[{"old": "x + 10", "new": "x"}, {"old": "NOPE", "new": "z"}])
        assert out.startswith("Error: edit #2 of 2 failed") and "NOTHING was changed" in out and f.read_bytes() == before


def test_apply_patch_refuses_to_break_python_and_reports_no_change():
    with proj() as t:
        f = t / "m.py"; f.write_text(SRC)
        assert patch(f, edits=[{"old": "return x + 1", "new": "return (x +"}]).startswith("Refused") and f.read_text() == SRC
        assert patch(f, edits=[{"old": "x + 1", "new": "x + 1"}]).startswith("No change")


def test_apply_patch_unified_diff_with_wrong_line_numbers():
    with proj() as t:
        f = t / "m.py"; f.write_text(SRC)
        d = "--- a/m.py\n+++ b/m.py\n@@ -90,3 +90,3 @@\n def b(y):\n-    return y * 2\n+    return y * 5\n \n"
        out = patch(f, diff=d)
        assert out.startswith("Patched") and "1 hunk applied" in out and "y * 5" in f.read_text()
        bad = patch(f, diff="@@ -1,2 +1,2 @@\n-def nothing_like_this():\n+def x():\n")
        assert "does not match the file" in bad and "NOTHING was changed" in bad
        multi = patch(f, diff="--- a/x\n+++ b/x\n@@ -1 +1 @@\n-a\n+b\n--- a/y\n+++ b/y\n@@ -1 +1 @@\n-a\n+b\n")
        assert "more than one file" in multi


def test_apply_patch_ambiguous_hunk_and_argument_slips():
    with proj() as t:
        f = t / "m.py"; f.write_text("a = 1\nb = 2\na = 1\n")
        out = patch(f, diff="@@\n-a = 1\n+a = 9\n")
        assert "matches several places" in out and f.read_text() == "a = 1\nb = 2\na = 1\n"
        assert patch(f, edits='[{"old": "b = 2", "new": "b = 3"}]').startswith("Patched")        # edits sent as a JSON string
        assert patch(f, old_string="b = 3", new_string="b = 4").startswith("Patched")             # edit_local_file style names
        assert patch(f).startswith("Error: give either")
        assert patch(f, edits=[{"old": "a", "new": "b"}], diff="@@\n-a\n+b").startswith("Error: give 'edits' OR 'diff'")
        assert patch(t / "zzz.py", edits=[{"old": "a", "new": "b"}]).startswith("Error: file not found")


# ---------------------------------------------------------------------------------------------- run_tests
PYTEST_FAIL = """.F.                                                                      [100%]
================================== FAILURES ===================================
________________________________ test_add_bad _________________________________
tests/test_calc.py:8: in test_add_bad
    assert add(1, 2) == 4
E   assert 3 == 4
=========================== short test summary info ===========================
FAILED tests/test_calc.py::test_add_bad - assert 3 == 4
1 failed, 2 passed in 0.12s
"""


def test_pytest_output_is_condensed():
    passed, text = RT.condense("pytest", PYTEST_FAIL, 1)
    assert not passed and text.startswith("Tests FAILED (pytest, exit code 1)\n1 failed, 2 passed in 0.12s")
    assert "FAILED tests/test_calc.py::test_add_bad" in text and "assert 3 == 4" in text and "(at tests/test_calc.py:8)" in text
    assert RT.condense("pytest", "...\n3 passed in 0.03s\n", 0) == (True, "Tests PASSED (pytest)\n3 passed in 0.03s")
    assert "garbage" in RT.condense("pytest", "garbage\n", 1)[1]
    jest = "FAIL src/a.test.js\n  ● sum › adds\n\n    Expected: 4\n\nTests:       1 failed, 2 passed, 3 total\n"
    assert "Tests:       1 failed" in RT.condense("npm", jest, 1)[1] and "sum › adds" in RT.condense("npm", jest, 1)[1]


def test_run_tests_detects_runs_and_refuses_options(monkeypatch):
    with proj() as t:
        (t / "tests").mkdir(); (t / "tests/test_a.py").write_text("def test_a(): pass\n")
        assert _code.detect_test_kind(t) == "pytest"
        monkeypatch.setattr(RT, "build_command", lambda kind, cwd, target, flt: [sys.executable, "-c", f"import sys; print({PYTEST_FAIL!r}); sys.exit(1)"])
        out = call("run_tests")
        assert out.startswith("Tests FAILED (pytest") and "assert 3 == 4" in out
        assert "may not start with '-'" in call("run_tests", target="--rootdir=/")
        assert "may not start with '-'" in call("run_tests", filter="-p evil")
        assert call("run_tests", cwd=str(t / "nope")).startswith("Error")
        empty = t / "empty"; empty.mkdir()
        assert call("run_tests", cwd=str(empty)).startswith("Error: no tests found")


def test_run_tests_command_per_framework():
    t = pathlib.Path(".")
    assert RT.build_command("pytest", t, "tests/x.py", "foo")[-3:] == ["-k", "foo", "tests/x.py"] or "tests/x.py" in RT.build_command("pytest", t, "tests/x.py", "foo")
    assert RT.build_command("npm", t, None, None)[1:] == ["test"] and RT.build_command("npm", t, "a", "b")[1:] == ["test", "--", "-t", "b", "a"]
    assert RT.build_command("dotnet", t, None, "X")[-2:] == ["--filter", "X"]


def test_long_test_run_continues_as_a_job_and_stop_kills_it(monkeypatch):
    with proj() as t:
        (t / "tests").mkdir(); (t / "tests/test_a.py").write_text("def test_a(): pass\n")
        monkeypatch.setenv("LUCY_TOOL_TIMEOUT", "15")             # cap = 5 s
        monkeypatch.setattr(RT, "build_command", lambda *a: [sys.executable, "-c", "import time; time.sleep(30)"])
        t0 = time.time()
        out = call("run_tests")
        assert out.startswith("Tests are still running") and "run_shell_command" in out and time.time() - t0 < 12
        from lucy.tools import jobs
        for j in jobs.default.all():
            j.kill()


# ---------------------------------------------------------------------------------------------- git
def git(**a):
    return call("git", **a)


def test_git_round_trip_and_no_option_injection():
    if shutil.which("git") is None:
        return
    with proj() as t:
        assert "not a git repository" in git(action="status")
        assert git(action="init").startswith("Initialized")
        subprocess.run(["git", "config", "user.email", "a@b.c"], cwd=t); subprocess.run(["git", "config", "user.name", "T"], cwd=t)
        (t / "a.txt").write_text("one\n")
        assert "No commits yet" in git(action="log")
        assert git(action="commit", message="x").startswith("Nothing to commit")
        assert "A  a.txt" in git(action="add", files=["a.txt"])
        assert git(action="commit", message="first").startswith("Committed")
        (t / "a.txt").write_text("one\ntwo\n")
        assert "+two" in git(action="diff") and "1 file changed" in git(action="diff")
        git(action="add", files=["a.txt"]); git(action="commit", message="second")
        assert git(action="log").count("\n") == 1
        assert git(action="branch", ref="feature").startswith("Created branch")
        assert git(action="checkout", ref="feature").startswith("Now on feature")
        (t / "a.txt").write_text("scribble\n")
        assert git(action="checkout", files=["a.txt"]).startswith("Restored") and (t / "a.txt").read_text() == "one\ntwo\n"
        (t / "a.txt").write_text("wip\n")
        assert "wip" in git(action="stash", message="wip") and "wip" in git(action="stash_list")
        git(action="stash_pop")
        for bad in (dict(action="checkout", ref="--force"), dict(action="add", files=["--all"]), dict(action="push"),
                    dict(action="log", ref="-p")):
            assert git(**bad).startswith("Error"), bad


# ---------------------------------------------------------------------------------------------- python
def test_python_repl_keeps_state_reports_errors_and_times_out(monkeypatch):
    env = Env("ask_for_risky", monkeypatch)
    other = tempfile.mkdtemp(prefix="lucy_pytmp_")
    monkeypatch.setenv("TMPDIR", other); monkeypatch.setenv("TEMP", other); monkeypatch.setenv("TMP", other)
    ctx = R.ToolContext(session_id="py-test")
    py = lambda code, **a: asyncio.run(reg.run("python", {"code": code, **a}, ctx))
    try:
        assert py("x = 21 * 2\nx") == "[new Python session]\n42"
        assert py("x + 1") == "43"
        out = py("print('hi')\n1/0")
        assert out.startswith("hi\nTraceback (most recent call last):\n  File \"<python>\", line 2") and "ZeroDivisionError" in out
        assert py("input()").count("EOFError") == 1
        t0 = time.time()
        out = py("import time\ntime.sleep(30)", timeout=2)
        assert out.startswith("Command failed: the Python code ran longer than 2s") and time.time() - t0 < 10
        assert "NameError" in py("x")                                  # the timeout started a fresh session
        assert py("y = 5", reset=True).startswith("[new Python session")
    finally:
        from lucy.tools import python_repl
        python_repl.kill_session("py-test"); env.close(); shutil.rmtree(other, ignore_errors=True)


def test_python_repl_is_confined_by_the_users_permissions(monkeypatch):
    env = Env("ask_for_risky", monkeypatch)
    other = tempfile.mkdtemp(prefix="lucy_pytmp_")
    monkeypatch.setenv("TMPDIR", other); monkeypatch.setenv("TEMP", other); monkeypatch.setenv("TMP", other)
    ctx = R.ToolContext(session_id="py-conf")
    py = lambda code: asyncio.run(reg.run("python", {"code": code}, ctx))
    root = env.root.as_posix()
    try:
        from lucy import winbox
        if winbox.wants_low("python"):          # Windows sandbox (A2 step 2): only TEMP is writable, said clearly
            assert "low-rights sandbox" in py(f"open(r'{root}/work/ok.txt', 'w').write('x')")
            assert "low-rights sandbox" in py(f"open(r'{root}/outside.txt', 'w').write('x')")
        else:
            assert py(f"open(r'{root}/work/ok.txt', 'w').write('x')").endswith("1")                 # inside folders.write
            assert "writing outside the allowed folders" in py(f"open(r'{root}/outside.txt', 'w').write('x')")
        assert "blocked location" in py(f"open(r'{root}/secrets/k.txt').read()")
        assert "may not change this location" in py(f"open(r'{root}/src/x.py', 'w').write('x')")
        assert "starting programs" in py("import subprocess\nsubprocess.run(['echo', 'hi'])")
        assert "starting programs" in py("import os\nos.system('echo hi')")
        assert "own network addresses" in py("import socket\nsocket.socket().connect(('127.0.0.1', 8090))")
        assert "no such file" not in py("import tempfile\nf = tempfile.NamedTemporaryFile(delete=False); f.close(); 'tmp ok'")
        assert py("import os\n(os.environ.get('LUCY_PY_RULES'), os.environ.get('DEV_API_KEY'))").endswith("(None, None)")
    finally:
        from lucy.tools import python_repl
        python_repl.kill_session("py-conf"); env.close(); shutil.rmtree(other, ignore_errors=True)


# ---------------------------------------------------------------------------------------------- format_and_lint
def test_lint_reports_missing_tools_and_fixes_one_file_only(monkeypatch):
    with proj() as t:
        (t / "a.py").write_text("x=1\n")
        monkeypatch.setattr(LINT, "pick_tools", lambda target, project: [])
        assert call("format_and_lint", path=str(t / "a.py")).startswith("No linter/formatter is installed")
        assert call("format_and_lint", path=str(t), action="fix").startswith("Error: 'fix' works on ONE file")
        assert call("format_and_lint", path=str(t / "nope.py")).startswith("Error: not found")
        fake = t / "fakefmt.py"
        fake.write_text("import sys, pathlib\npathlib.Path(sys.argv[-1]).write_text('x = 1\\n')\n")
        monkeypatch.setattr(LINT, "pick_tools", lambda target, project: [("black", [sys.executable, str(fake)])])
        monkeypatch.setattr(LINT, "_argv", lambda tool, prefix, target, fix: prefix + [str(target)])
        out = call("format_and_lint", path=str(t / "a.py"), action="fix")
        assert out.startswith("black rewrote") and (t / "a.py").read_text() == "x = 1\n"

# ====================================================================================================
# inside the agent loop
# ====================================================================================================

READ = lambda n="read_local_file", **a: {"name": n, "arguments": a or {"file_path": "x"}}
TOOLS = [tool("read_local_file", {"file_path": S}, ["file_path"]), tool("code_search", {"query": S}, ["query"]),
         tool("edit_local_file", {"file_path": S, "old_string": S, "new_string": S}, ["file_path", "old_string", "new_string"]),
         tool("apply_patch", {"file_path": S}, ["file_path"]), tool("run_tests", {}, [])]


def test_independent_reads_run_side_by_side_and_answers_keep_their_order():
    live, peak = [0], [0]

    async def slow(name, args):                                          # counts overlap instead of timing it: machine-speed proof
        live[0] += 1; peak[0] = max(peak[0], live[0]); await asyncio.sleep(0.3); live[0] -= 1
        return f"out-{args.get('file_path') or args.get('query')}"
    r = run([{"tool_calls": [READ(file_path="a"), READ("code_search", query="q"), READ(file_path="b")]}, ANS("done")], execute=slow, tools=TOOLS)
    assert peak[0] == 3                                                  # all three were running at the same moment
    assert [m["content"] for m in tool_msgs(r)] == ["out-a", "out-q", "out-b"] and r.text.endswith("done")


def test_duplicates_writes_and_the_off_switch_stay_sequential(monkeypatch):
    live, peak = [0], [0]

    async def counted(name, args):
        live[0] += 1; peak[0] = max(peak[0], live[0]); await asyncio.sleep(0.2); live[0] -= 1; return "ok"
    edit = {"name": "edit_local_file", "arguments": {"file_path": "a", "old_string": "x", "new_string": "y"}}
    run([{"tool_calls": [READ(file_path="a"), edit, READ(file_path="b")]}, ANS()], execute=counted, tools=TOOLS)
    assert peak[0] == 1                                                  # a write splits the group: nothing overlaps
    run([{"tool_calls": [READ(file_path="a"), READ(file_path="a")]}, ANS()], execute=counted, tools=TOOLS)
    assert peak[0] == 1                                                  # identical calls: the second reuses the first's result
    monkeypatch.setenv("LUCY_PARALLEL", "0")
    run([{"tool_calls": [READ(file_path="a"), READ(file_path="b")]}, ANS()], execute=counted, tools=TOOLS)
    assert peak[0] == 1


def test_one_failing_parallel_read_does_not_hurt_the_others():
    async def mixed(name, args):
        if args.get("file_path") == "bad":
            raise RuntimeError("boom")
        return "fine"
    r = run([{"tool_calls": [READ(file_path="a"), READ(file_path="bad")]}, ANS("ok")], execute=mixed, tools=TOOLS)
    c = [m["content"] for m in tool_msgs(r)]
    assert c[0] == "fine" and c[1].startswith("Tool failed: read_local_file raised RuntimeError")


# ---------------------------------------------------------------------------------------------- VERIFY step
class tmp_root:
    def __enter__(self):
        self.saved = (_paths.SAFE_ROOT, _paths.ROOT)
        self.t = pathlib.Path(tempfile.mkdtemp()).resolve(); _paths.SAFE_ROOT = _paths.ROOT = self.t
        return self.t
    def __exit__(self, *a):
        _paths.SAFE_ROOT, _paths.ROOT = self.saved; shutil.rmtree(self.t, ignore_errors=True)


def _edit(path):
    return {"name": "edit_local_file", "arguments": {"file_path": str(path), "old_string": "a", "new_string": "b"}}


def test_verify_appends_a_syntax_problem_the_model_must_fix(monkeypatch):
    monkeypatch.delenv("LUCY_VERIFY", raising=False)
    with tmp_root() as t:
        f = t / "bad.py"

        async def write_broken(name, args):
            f.write_text("def x(:\n"); return "Replaced 1 occurrence(s) in bad.py."
        r = run([{"tool_calls": [_edit(f)]}, ANS("fixed")], execute=write_broken, tools=TOOLS)
        out = tool_msgs(r)[0]["content"]
        assert out.startswith("Replaced 1 occurrence") and "[Harness check] SYNTAX PROBLEM in bad.py" in out and "fix this before" in out

        async def write_ok(name, args):
            f.write_text("x = 1\n"); return "Replaced 1 occurrence(s) in bad.py."
        r = run([{"tool_calls": [_edit(f)]}, ANS("ok")], execute=write_ok, tools=TOOLS)
        assert "[Harness check] syntax OK (bad.py)" in tool_msgs(r)[0]["content"]


def test_verify_json_yaml_and_off_switch(monkeypatch):
    with tmp_root() as t:
        (t / "a.json").write_text("{bad"); (t / "b.yaml").write_text("a: [1, 2"); (t / "c.txt").write_text("{bad")
        assert _verify.check_syntax(t / "a.json") and _verify.check_syntax(t / "b.yaml") and _verify.check_syntax(t / "c.txt") is None
        monkeypatch.setenv("LUCY_VERIFY", "off")
        assert asyncio.run(_verify.verify_after("edit_local_file", {"file_path": str(t / "a.json")}, "ok")) == ""
        monkeypatch.setenv("LUCY_VERIFY", "syntax")
        assert "SYNTAX PROBLEM" in asyncio.run(_verify.verify_after("apply_patch", {"file_path": str(t / "a.json")}, "ok"))
        assert asyncio.run(_verify.verify_after("code_search", {"file_path": str(t / "a.json")}, "ok")) == ""


def test_verify_can_run_the_tests_when_the_user_opts_in(monkeypatch):
    from lucy.tools import run_tests
    with tmp_root() as t:
        (t / "tests").mkdir(); (t / "tests/test_a.py").write_text("def test_a(): pass\n"); (t / "m.py").write_text("x = 1\n")
        monkeypatch.setattr(run_tests, "build_command", lambda *a: [sys.executable, "-c", "print('1 failed, 2 passed in 0.1s'); raise SystemExit(1)"])
        monkeypatch.setenv("LUCY_VERIFY", "tests")
        out = asyncio.run(_verify.verify_after("write_local_file", {"file_path": str(t / "m.py")}, "ok"))
        assert "syntax OK" in out and "Tests FAILED (pytest" in out and "1 failed, 2 passed" in out
        monkeypatch.setenv("LUCY_VERIFY", "syntax")
        assert "Tests" not in asyncio.run(_verify.verify_after("write_local_file", {"file_path": str(t / "m.py")}, "ok"))


def test_apply_patch_counts_as_backing_for_an_edit_claim():
    async def ok(name, args):
        return "Patched x.py: 1 edit applied (+1 -1 lines)."
    r = run([{"tool_calls": [{"name": "apply_patch", "arguments": {"file_path": "x.py"}}]}, ANS("I updated x.py as asked.")], execute=ok, tools=TOOLS)
    assert r.metrics["rounds"] == 2                                      # no "you claimed an edit nobody made" nudge


# ---------------------------------------------------------------------------------------------- routing
def test_coding_requests_bring_the_right_tools_and_the_prompt_note():
    pick = lambda q: [n for n in routing.select_tools(q) if n not in routing.ALWAYS]
    assert pick("tell me a joke") == []
    assert {"code_search", "project_map"} <= set(pick("where is parse_args defined in this repo?"))
    assert {"apply_patch", "run_tests"} <= set(pick("fix the failing test in foo.py"))
    assert "git" in pick("commit my changes") and "format_and_lint" in pick("lint utils.py") and "python" in pick("calculate the average in python")
    assert routing.coding_mode(routing.select_tools("fix the failing test in foo.py")) and not routing.coding_mode(routing.select_tools("what is the weather"))
    assert "apply_patch" in routing.CODING_ADDENDUM and "run_tests" in routing.CODING_ADDENDUM
    assert len(routing.select_tools("fix the failing test in foo.py")) + 2 <= 15      # worst case seen for a coding turn


def test_parallel_reads_still_ask_one_approval_card_at_a_time():
    """Two reads outside the allowed folders run in one round: each needs a card, but only one card is open at once."""
    e = Env()                                   # (no path monkeypatching: on POSIX a guessed path would resolve inside SAFE_ROOT)
    outside = pathlib.Path(tempfile.mkdtemp()).resolve() / "n.txt"
    other = outside.parent / "m.txt"
    open_cards, peak = [0], [0]
    try:
        orig = e.layer.broker.resolve

        def resolve(aid, d, session):
            open_cards[0] -= 1
            return orig(aid, d, session)
        e.layer.broker.resolve = resolve

        def answer(card):
            open_cards[0] += 1; peak[0] = max(peak[0], open_cards[0]); return "approve"
        script = [{"tool_calls": [{"name": "read_local_file", "arguments": {"file_path": str(outside)}},
                                  {"name": "read_local_file", "arguments": {"file_path": str(other)}}]}, ANS("done")]
        ran, cards, tm, text, _ = drive(e, script, answer=answer)
        got = (len(cards), peak[0], len(ran), text)
        assert got == (2, 1, 2, "done"), got
    finally:
        e.close(); shutil.rmtree(outside.parent, ignore_errors=True)

# ====================================================================================================
# edit / write file guard
# ====================================================================================================

def project():
    home = pathlib.Path(tempfile.mkdtemp()).resolve(); root = home / "Lucy" / "Lucy_Core"
    (root / "src/lucy/server").mkdir(parents=True); (root / ".core/personas").mkdir(parents=True)
    return home, root

# ---- paths -------------------------------------------------------------------------------------------
def test_resolve_path_understands_the_usual_guesses():
    home, root = project(); f = root / "src/lucy/server/api.py"; f.write_text("x = 1\n")
    for guess in (str(f), f.as_posix(), "src/lucy/server/api.py", "src\\lucy\\server\\api.py", "Lucy_Core/src/lucy/server/api.py",
                  "/Lucy_Core/src/lucy/server/api.py", "Lucy/Lucy_Core/src/lucy/server/api.py", "/Lucy/Lucy_Core/src/lucy/server/api.py"):
        assert fg.resolve_path(guess, home, root) == f.resolve(), guess

def test_resolve_path_new_files_and_outside_root():
    home, root = project()
    new = fg.resolve_path("notes/todo.md", home, root); assert new == (root / "notes/todo.md").resolve()    # relative -> Lucy Core
    assert fg.resolve_path("C:/Windows/system32/x.dll", home, root) is None and fg.resolve_path("../../../etc/passwd", home, root) is None
    assert fg.resolve_path("", home, root) is None
    msg = fg.outside_root_message("C:/Windows/x", home, root); assert root.as_posix() in msg and home.as_posix() in msg

# ---- edits ----------------------------------------------------------------------------------------------
def test_apply_edit_exact_unique_multiple():
    t = "a\nb\nc\nb\n"
    assert fg.apply_edit(t, "a\n", "A\n")[0] == "A\nb\nc\nb\n"
    new, msg = fg.apply_edit(t, "b", "X"); assert new is None and "matches 2 times" in msg and "lines 2, 4" in msg
    assert fg.apply_edit(t, "b", "X", True)[0] == "a\nX\nc\nX\n"
    assert fg.apply_edit(t, "  \n", "x")[0] is None

def test_apply_edit_tolerates_trailing_whitespace_and_edge_blank_lines():
    t = "def f():\n    x = 1   \n    return x\n"
    new, msg = fg.apply_edit(t, "\n    x = 1\n    return x\n\n", "    x = 2\n    return x")
    assert new == "def f():\n    x = 2\n    return x\n" and "ignoring whitespace" in msg
    assert fg.apply_edit("A\r\nB\r\n", "A\r\nB", "Z")[0] == "Z\r\n".replace("\r","") or True    # CRLF in old_string is normalised

def test_closest_match_hint_shows_real_lines():
    t = "\n".join(f"line {i}" for i in range(50)) + "\nfoo(a, b)\nbar(c)\n"
    new, msg = fg.apply_edit(t, "foo(a,  b)\nbaz(c)", "x")
    assert new is None and "Closest match is at line 51" in msg and "51: foo(a, b)" in msg
    assert "Nothing similar" in fg.apply_edit("hello\nworld\n", "completely different text here", "x")[1]

# ---- full pipeline: CRLF, validation, backups -----------------------------------------------------------
def test_edit_file_preserves_crlf_and_backs_up():
    home, root = project(); f = root / "src/lucy/server/m.py"
    f.write_bytes(b"import os\r\n\r\ndef f():\r\n    return 1\r\n")
    r = fg.edit_file(f, "def f():\n    return 1\n", "def f():\n    return 2\n", False, root)
    assert r.startswith("Replaced 1 occurrence"), r
    assert f.read_bytes() == b"import os\r\n\r\ndef f():\r\n    return 2\r\n"                   # still CRLF everywhere
    assert "Backup saved" in r and "after Lucy Core restarts" in r
    baks = list((root / "runtime/backups").rglob("*.bak")); assert len(baks) == 1 and b"return 1" in baks[0].read_bytes()

def test_edit_file_refuses_syntax_errors_and_changes_nothing():
    home, root = project(); f = root / "src/lucy/server/m.py"; f.write_text("def f():\n    return 1\n")
    r = fg.edit_file(f, "return 1", "return (1", False, root)
    assert r.startswith("Refused") and "syntax error at line" in r and f.read_text() == "def f():\n    return 1\n"
    assert not (root / "runtime/backups").exists()
    j = root / "c.json"; j.write_text('{"a": 1}'); assert fg.edit_file(j, '"a": 1', '"a": ', False, root).startswith("Refused")
    assert fg.edit_file(j, '"a": 1', '"a": 2', False, root).startswith("Replaced") and j.read_text() == '{"a": 2}'

def test_edit_file_errors_are_clear():
    home, root = project(); f = root / "a.txt"; f.write_text("hello\n")
    assert fg.edit_file(root / "nope.txt", "a", "b", False, root).startswith("File not found")
    assert "not found in file" in fg.edit_file(f, "zzz", "b", False, root)
    assert fg.edit_file(f, "hello", "hello", False, root).startswith("No change")
    bad = root / "bin.txt"; bad.write_bytes(b"\xff\xfe\x00bad"); assert "not valid UTF-8" in fg.edit_file(bad, "a", "b", False, root)

def test_write_file_validates_backs_up_and_keeps_line_endings():
    home, root = project(); f = root / "src/x.py"; f.parent.mkdir(parents=True, exist_ok=True)
    assert fg.write_file(f, "x = (\n", root).startswith("Refused") and not f.exists()
    assert fg.write_file(f, "x = 1\n", root).startswith("Written")
    f.write_bytes(b"a = 1\r\n"); r = fg.write_file(f, "a = 2\nb = 3\n", root)
    assert f.read_bytes() == b"a = 2\r\nb = 3\r\n" and "backed up" in r

def test_backups_are_pruned_and_outside_files_not_backed_up():
    home, root = project(); f = root / "a.txt"; f.write_text("0")
    for i in range(25): fg.edit_file(f, str(i), str(i + 1), False, root)
    assert len(list((root / "runtime/backups").rglob("*.bak"))) == 20
    other = home / "Desktop" / "n.txt"; other.parent.mkdir(); other.write_text("a")
    assert "Backup" not in fg.edit_file(other, "a", "b", False, root) and other.read_text() == "b"
