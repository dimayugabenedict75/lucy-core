"""A2 batch 1: Windows Job Object box (lucy/winbox.py) and its wiring into jobs.py, run_tests and the python tool.

Logic tests use a fake Win32 layer and run everywhere. The `windows` tests use the real Job Objects and run only on
the user's PC (they are what proves the box works).
"""
import os
import subprocess
import sys
import textwrap
import time

import pytest

from lucy import winbox as W
from lucy.tools import jobs as J

PY = sys.executable
windows = pytest.mark.skipif(os.name != "nt", reason="Job Objects exist only on Windows")


class FakeApi:
    def __init__(self, fail=None):
        self.fail = fail or set()
        self.calls = []
        self.n = 0

    def create(self, limits):
        if "create" in self.fail:
            raise OSError(5, "denied")
        self.n += 1
        self.calls.append(("create", dict(limits)))
        return 1000 + self.n

    def assign(self, job, handle):
        if "assign" in self.fail:
            raise OSError(5, "denied")
        self.calls.append(("assign", job))

    def resume(self, handle):
        self.calls.append(("resume", handle))

    def terminate(self, job, code):
        self.calls.append(("terminate", job, code))

    def close(self, job):
        self.calls.append(("close", job))

    def active_processes(self, job):
        return 1

    def set_integrity(self, handle, rid):
        if "integrity" in self.fail:
            raise OSError(5, "denied")
        self.calls.append(("integrity", rid))

    def integrity_of(self, handle):
        return 0x1000


def _sleeper():
    return subprocess.Popen([PY, "-c", "import time; time.sleep(30)"], stdin=subprocess.DEVNULL)


# ------------------------------------------------------------------------------------------------------- settings
def test_defaults_are_strict_for_python_and_tests_loose_for_shell():
    s = W.merge(W.DEFAULTS, {})
    assert s["enabled"] is True
    assert s["python"]["max_processes"] == 1 and s["python"]["memory_mb"] > 0 and s["python"]["leftovers"] == "kill"
    assert s["tests"]["leftovers"] == "kill" and s["tests"]["ui_limits"] is True
    # the shell must keep apps it opens ("start notepad") and must not cap a game it launches
    assert s["shell"]["leftovers"] == "keep" and s["shell"]["memory_mb"] == 0 and s["shell"]["max_processes"] == 0


def test_integrity_defaults():
    s = W.merge(W.DEFAULTS, {})
    assert s["python"]["integrity"] == "low" and s["tools"]["integrity"] == "low"
    # these write into the user's project / Lucy's copy, so they stay at normal integrity
    assert s["shell"]["integrity"] == s["tests"]["integrity"] == s["laneb"]["integrity"] == "medium"
    assert W.merge(W.DEFAULTS, {"python": {"integrity": "high"}})["python"]["integrity"] == "low"   # no raising


def test_yaml_override_is_validated():
    s = W.merge(W.DEFAULTS, {"enabled": "nope", "python": {"memory_mb": 512, "max_processes": -3, "leftovers": "x",
                                                           "ui_limits": "yes", "bogus": 1},
                             "evil": {"memory_mb": 1}})
    assert s["enabled"] is True                         # wrong type ignored
    assert s["python"]["memory_mb"] == 512
    assert s["python"]["max_processes"] == 0            # negative clamps to 0 (= no limit)
    assert s["python"]["leftovers"] == "kill"           # unknown value ignored
    assert s["python"]["ui_limits"] is True
    assert "bogus" not in s["python"] and "evil" not in s


def test_shipped_sandbox_yaml_matches_the_defaults():
    import yaml
    from lucy import paths
    data = yaml.safe_load((paths.ROOT / ".core" / "sandbox.yaml").read_text(encoding="utf-8"))
    assert W.merge(W.DEFAULTS, data) == W.merge(W.DEFAULTS, {})


def test_env_switch_turns_the_box_off(monkeypatch):
    monkeypatch.setenv("LUCY_SANDBOX", "off")
    try:
        assert W.settings(reload=True)["enabled"] is False
        b = W.Box("python", api=FakeApi())
        assert not b.active and "switched off" in b.reason
    finally:
        monkeypatch.delenv("LUCY_SANDBOX")
        W.settings(reload=True)


# ------------------------------------------------------------------------------------------------------------ Box
def test_box_lifecycle_with_fake_api():
    api = FakeApi()
    b = W.Box("tests", api=api, enabled=True)
    assert b.active and "leftovers killed" in b.describe()
    p = _sleeper()
    try:
        b.attach(p)
        assert W.box_of(p) is b
        assert b.kill() is True
        assert ("terminate", b.handle, W.EXIT_CODE_KILLED) in api.calls
        assert b.active_processes() == 1
    finally:
        p.kill()
        p.wait()
    h = b.handle
    b.close()
    assert ("close", h) in api.calls and not b.active
    b.close()                                           # twice is fine
    assert api.calls.count(("close", h)) == 1


def test_create_failure_means_no_box_and_kill_falls_back():
    b = W.Box("python", api=FakeApi(fail={"create"}), enabled=True)
    assert not b.active and "could not create" in b.reason
    assert b.kill() is False                            # caller falls back to taskkill / killpg


def test_assign_failure_fails_open_and_releases_the_job():
    api = FakeApi(fail={"assign"})
    b = W.Box("python", api=api, enabled=True)
    h = b.handle
    p = _sleeper()
    try:
        b.attach(p)
        assert not b.active and "could not put the process" in b.reason
        assert ("close", h) in api.calls
        assert p.poll() is None                         # the program still runs (fail open, reported by doctor)
    finally:
        p.kill()
        p.wait()


def test_resume_only_when_started_suspended():
    api = FakeApi()
    b = W.Box("python", api=api, enabled=True)
    p = _sleeper()
    try:
        b.attach(p, resume=False)
        assert not [c for c in api.calls if c[0] == "resume"]
        assert b.suspend_flag == 0                      # a fake api never asks Popen to start suspended
    finally:
        p.kill()
        p.wait()
        b.close()


def test_limits_reach_the_api(monkeypatch):
    monkeypatch.setattr(W, "venv_launcher", lambda: False)   # in a Windows venv the box adds 1 (own test below)
    api = FakeApi()
    W.Box("python", limits={"memory_mb": 300, "max_processes": 1, "cpu_seconds": 0, "leftovers": "kill",
                            "ui_limits": True}, api=api, enabled=True)
    assert api.calls[0] == ("create", {"memory_mb": 300, "max_processes": 1, "cpu_seconds": 0, "leftovers": "kill",
                                       "ui_limits": True, "integrity": "medium"})


def test_low_box_lowers_before_resume_and_fails_closed():
    api = FakeApi()
    b = W.Box("python", api=api, enabled=True)
    assert b.low
    p = _sleeper()
    try:
        b.attach(p, resume=True)
        names = [c[0] for c in api.calls]
        assert names.index("assign") < names.index("integrity") < names.index("resume")
        assert ("integrity", 0x1000) in api.calls and b.lowered and "low integrity" in b.describe()
    finally:
        p.kill()
        p.wait()
        b.close()
    api = FakeApi(fail={"integrity"})
    b = W.Box("python", api=api, enabled=True)
    p = _sleeper()
    with pytest.raises(OSError):
        b.attach(p, resume=True)
    p.wait(10)                                          # killed, never resumed: it must not run with normal rights
    assert p.returncode is not None and not b.active
    assert not [c for c in api.calls if c[0] == "resume"]


def test_medium_kinds_and_overrides():
    api = FakeApi()
    b = W.Box("tests", api=api, enabled=True)
    assert not b.low
    b2 = W.Box("tools", api=api, enabled=True, integrity="medium", overrides={"max_processes": 32, "bogus": 1})
    assert not b2.low and b2.limits["max_processes"] == 32 and "bogus" not in b2.limits
    assert W.Box("tools", api=api, enabled=False).low is False          # switched off: no lowering either


def test_popen_points_temp_at_the_scratch_folder(monkeypatch, tmp_path):
    api = FakeApi()
    monkeypatch.setattr(W, "_default_api", lambda: api)
    monkeypatch.setenv("LUCY_SANDBOX_SCRATCH", str(tmp_path / "scratch"))
    show = "import os; print(os.environ.get('TEMP'))"
    p = W.popen([PY, "-c", show], "python", stdout=subprocess.PIPE, text=True)
    out = p.communicate(timeout=20)[0].strip()
    assert out == str(tmp_path / "scratch" / "python") and ("integrity", 0x1000) in api.calls
    own = tmp_path / "scratch" / "tools" / "lucy_tool_x"
    own.mkdir(parents=True)
    p = W.popen([PY, "-c", show], "tools", stdout=subprocess.PIPE, text=True, env={**os.environ, "TEMP": str(own)})
    assert p.communicate(timeout=20)[0].strip() == str(own)            # a caller's temp inside the scratch area stays
    p = W.popen([PY, "-c", show], "tests", stdout=subprocess.PIPE, text=True, env={**os.environ, "TEMP": "/x"})
    assert p.communicate(timeout=20)[0].strip() == "/x"               # medium kinds keep the normal temp


def test_temp_parent(monkeypatch, tmp_path):
    monkeypatch.setenv("LUCY_SANDBOX_SCRATCH", str(tmp_path))
    monkeypatch.setattr(W, "_WIN", False)
    assert W.temp_parent("tools") is None
    monkeypatch.setattr(W, "_WIN", True)
    assert W.temp_parent("tools") == tmp_path / "tools" and (tmp_path / "tools").is_dir()
    assert W.temp_parent("tools", "medium") is None and W.temp_parent("tests") is None


def test_run_returns_output_and_kills_on_timeout():
    r = W.run([PY, "-c", "import sys; print(sys.stdin.read().upper())"], "tests", input="hi", text=True, timeout=20)
    assert r.returncode == 0 and r.stdout.strip() == "HI"
    t0 = time.time()
    with pytest.raises(subprocess.TimeoutExpired):
        W.run([PY, "-c", "import time; time.sleep(30)"], "tests", timeout=1)
    assert time.time() - t0 < 15


def test_selfdev_tools_use_the_tools_box(monkeypatch):
    from lucy.selfdev import sandbox as SB
    seen = []

    def fake_run(argv, kind, **kw):
        seen.append((kind, kw.get("integrity"), kw.get("overrides"), kw.get("cwd")))
        return subprocess.CompletedProcess(argv, 0, SB.MARK + '{"ok": true, "result": "r"}\n', "")
    monkeypatch.setattr(SB.winbox, "run", fake_run)
    mod = __file__
    assert SB.run_job(mod).ok
    SB.run_job(mod, caps=["files"], write_paths=["x"])
    SB.run_job(mod, caps=["programs"])
    SB.run_job(mod, mode="test", caps=["files"])                      # tests never get caps: stays low
    assert [s[:3] for s in seen] == [("tools", None, None), ("tools", "medium", None),
                                     ("tools", None, {"max_processes": 32}), ("tools", None, None)]


def test_selfdev_tool_refused_by_the_sandbox_is_a_clean_failure(monkeypatch):
    from lucy.selfdev import sandbox as SB

    def refuse(*a, **k):
        raise OSError("the tools sandbox could not lower the program's rights")
    monkeypatch.setattr(SB.winbox, "run", refuse)
    o = SB.run_job(__file__)
    assert not o.ok and "could not lower" in o.error


def test_sandbox_yaml_is_sealed():
    from lucy import paths
    from lucy.safety import constitution
    assert any(p.as_posix().endswith(".core/sandbox.yaml") for p in constitution.config_files(paths.ROOT))


def test_venv_launcher_gets_one_extra_process(monkeypatch):
    api = FakeApi()
    monkeypatch.setattr(W, "venv_launcher", lambda: True)
    b = W.Box("python", api=api, enabled=True)
    assert api.calls[0][1]["max_processes"] == b.limits["max_processes"] + 1
    monkeypatch.setattr(W, "venv_launcher", lambda: False)
    W.Box("python", api=api, enabled=True)
    assert api.calls[1][1]["max_processes"] == b.limits["max_processes"]
    W.Box("shell", api=api, enabled=True)
    assert api.calls[2][1]["max_processes"] == 0        # "no limit" stays no limit


def test_struct_sizes_match_windows_x64():
    if os.name != "nt":
        pytest.skip("needs ctypes.wintypes on Windows")
    api = W._Win32()
    import ctypes
    assert ctypes.sizeof(api.EXT) == (144 if ctypes.sizeof(ctypes.c_void_p) == 8 else 112)
    assert ctypes.sizeof(api.ACCT) == 48


# --------------------------------------------------------------------------------------------------------- wiring
def test_kill_tree_uses_the_box_first(monkeypatch):
    api = FakeApi()
    b = W.Box("shell", api=api, enabled=True)
    p = _sleeper()
    b.attach(p)
    ran = []
    monkeypatch.setattr(J.subprocess, "run", lambda *a, **k: ran.append(a))
    J.kill_tree(p)
    p.wait(10)
    assert ("terminate", b.handle, W.EXIT_CODE_KILLED) in api.calls
    assert not ran                                      # no taskkill needed when the box did it
    b.close()


def test_jobs_pass_their_kind_and_close_the_box(monkeypatch):
    made = []
    real_popen = W.popen

    def spy(argv, kind, **kw):
        proc = real_popen(argv, kind, **kw)
        made.append((kind, proc))
        return proc
    monkeypatch.setattr(J.winbox, "popen", spy)
    job = J.JobManager().start([PY, "-c", "print('hi')"], kind="tests")
    assert job.wait(20) and job.kind == "tests" and made[0][0] == "tests"
    assert "hi" in job.read_new()[0]
    box = W.box_of(made[0][1])
    assert box is not None and not box.active           # closed after the program ended
    job2 = J.JobManager().start([PY, "-c", "0"])
    assert job2.wait(20) and made[1][0] == "shell"      # default kind


def test_run_tests_uses_the_tests_kind(monkeypatch):
    from lucy.tools import run_tests as R
    seen = {}

    def fake_start(argv, cwd=None, env=None, label="", max_runtime=None, kind="shell"):
        seen["kind"] = kind
        return "job"
    monkeypatch.setattr(R.jobs.default, "start", fake_start)
    R.start({"argv": ["x"], "cwd": ".", "label": "x"})
    assert seen["kind"] == "tests"


def test_python_tool_memory_hint():
    from lucy.tools import python_repl as P

    class R:
        pass
    r = R()
    r.proc = _sleeper()
    try:
        b = W.Box("python", api=FakeApi(), enabled=True)
        b.attach(r.proc)
        hint = P._memory_hint("Traceback ...\nMemoryError", r)
        assert f"{b.limits['memory_mb']} MB" in hint and "sandbox.yaml" in hint
        assert P._memory_hint("all good", r) == ""
        b.close()
        assert P._memory_hint("MemoryError", r) == ""   # no active box: no hint
    finally:
        r.proc.kill()
        r.proc.wait()


def test_python_tool_still_works_through_the_box():
    from lucy.tools import python_repl as P
    out = P._execute({"code": "x = 6 * 7\nx"}, "winbox-test")
    try:
        assert "42" in out
    finally:
        P.kill_session("winbox-test")


def test_doctor_has_the_sandbox_check():
    from lucy import doctor as D
    assert D.check_sandbox in D.CHECKS
    r = D.check_sandbox({})
    assert r["name"] == "Code sandbox" and r["status"] in (D.PASS, D.WARN, D.FAIL)
    if os.name == "nt":
        assert r["status"] == D.PASS, r


# ------------------------------------------------------------------------------------- real Job Objects (Windows)
def _gone(pid, wait=10.0):
    import psutil
    end = time.time() + wait
    while time.time() < end:
        if not psutil.pid_exists(pid):
            return True
        try:
            if psutil.Process(pid).status() == psutil.STATUS_ZOMBIE:
                return True
        except psutil.NoSuchProcess:
            return True
        time.sleep(0.2)
    return False


_SPAWNER = textwrap.dedent("""
    import subprocess, sys, time
    c = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    open(sys.argv[1], "w").write(str(c.pid))
    time.sleep(float(sys.argv[2]))
""")


def _start_spawner(tmp_path, kind, linger):
    pidfile = tmp_path / "child.pid"
    proc = W.popen([PY, "-c", _SPAWNER, str(pidfile), str(linger)], kind,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    end = time.time() + 15
    while not (pidfile.exists() and pidfile.read_text().strip()) and time.time() < end:
        time.sleep(0.1)
    return proc, int(pidfile.read_text())


@windows
def test_real_self_test_passes():
    r = W.self_test()
    assert r["ok"], r


@windows
def test_real_python_box_is_low_integrity_and_cannot_write_normal_folders():
    r = W.write_test()
    assert r["ok"], r
    p = W.popen([PY, "-c", "import time; time.sleep(20)"], "python",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    box = W.box_of(p)
    try:
        assert box.lowered and box.api.integrity_of(int(p._handle)) == 0x1000
    finally:
        J.kill_tree(p)
        box.close()


@windows
def test_real_python_tool_writes_temp_in_the_scratch_folder():
    from lucy.tools import python_repl as P
    out = P._execute({"code": "import tempfile, os\np = os.path.join(tempfile.gettempdir(), 'w.txt')\n"
                              "open(p, 'w').write('1')\np"}, "winbox-low")
    try:
        assert "LocalLow" in out or os.environ.get("LUCY_SANDBOX_SCRATCH", "?") in out, out
    finally:
        P.kill_session("winbox-low")


@windows
def test_real_kill_takes_the_grandchild_too(tmp_path):
    proc, child = _start_spawner(tmp_path, "shell", 60)
    box = W.box_of(proc)
    assert box and box.active, box and box.reason
    assert box.active_processes() >= 2                  # 4 with a venv (each python.exe is launcher + real python)
    J.kill_tree(proc)
    proc.wait(10)
    assert _gone(child), "grandchild survived the Stop"
    box.close()


@windows
def test_real_tests_kind_kills_leftovers_when_the_main_program_ends(tmp_path):
    proc, child = _start_spawner(tmp_path, "tests", 0.5)
    proc.wait(15)
    W.box_of(proc).close()
    assert _gone(child), "a leftover from a test run survived"


@windows
def test_real_shell_kind_keeps_leftovers(tmp_path):
    proc, child = _start_spawner(tmp_path, "shell", 0.5)
    proc.wait(15)
    W.box_of(proc).close()
    try:
        assert not _gone(child, wait=1.5), "shell leftovers must keep running (start notepad)"
    finally:
        import psutil
        try:
            psutil.Process(child).kill()
        except psutil.NoSuchProcess:
            pass


@windows
def test_real_python_kind_cannot_start_programs():
    code = ("import subprocess, sys\n"
            "try:\n    subprocess.run([sys.executable, '-c', '0'], timeout=10)\n    print('STARTED')\n"
            "except OSError as e:\n    print('REFUSED', e)\n")
    p = W.popen([PY, "-c", code], "python", stdout=subprocess.PIPE, text=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    out, _ = p.communicate(timeout=30)
    W.box_of(p).close()
    assert "REFUSED" in out and "STARTED" not in out, out


@windows
def test_real_memory_cap():
    limits = dict(W.settings()["python"], memory_mb=200)
    box = W.Box("python", limits=limits)
    assert box.active, box.reason
    p = subprocess.Popen([PY, "-c", "b = bytearray(600 * 1024 * 1024); print('GOT IT')"], stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, text=True, creationflags=W.CREATE_SUSPENDED)
    box.attach(p, resume=True)
    out, err = p.communicate(timeout=30)
    box.close()
    assert "GOT IT" not in out and "MemoryError" in err, (out, err)
