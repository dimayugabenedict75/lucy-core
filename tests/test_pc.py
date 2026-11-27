"""PC tools (P5): how the safety policy tiers them (read actions auto, control actions ask, hard actions always ask), routing, the admin
broker + its op menu (runs on any OS: the elevated launch is replaced by a thread running a fake runner), and the agent loop with a
system-tier PC action pausing for an approval card."""
import json, os, pathlib, sys, threading, time

HERE = pathlib.Path(__file__).resolve().parent
SRC = HERE.parent / "src"
for p in (str(SRC), str(HERE)):
    if p not in sys.path:
        sys.path.insert(0, p)

from _safety_helpers import Env  # noqa: E402
from _loop_helpers import start_server, tool, CALL, ANS  # noqa: E402
from lucy.safety.policy import AUTO, ASK, ASK_HARD, DENY  # noqa: E402
from lucy.tools import registry as R, routing  # noqa: E402
from lucy.tools import _pc  # noqa: E402
from lucy.broker import ops, server as broker_server  # noqa: E402
from lucy.broker.client import BrokerClient  # noqa: E402


# ====================================================================================================
# tiers, routing, describe_call
# ====================================================================================================

if R.default.get("service") is None:
    R.default.discover()


def lvl(e, name, args):
    spec = R.default.get(name)
    return e.layer.decide(name, spec.tier, args, "s1").level


# ------------------------------------------------------------------------------------------- tiers / asks
def test_read_actions_run_but_control_actions_ask(monkeypatch):
    e = Env(monkeypatch=monkeypatch)
    assert lvl(e, "service", {"action": "list"}) == AUTO
    assert lvl(e, "process", {"action": "list"}) == AUTO
    assert lvl(e, "system_info", {"action": "disk"}) == AUTO
    assert lvl(e, "window", {"action": "list"}) == AUTO
    assert lvl(e, "desktop", {"action": "clipboard_get"}) == AUTO
    assert lvl(e, "winget", {"action": "search", "query": "7zip"}) == AUTO
    assert lvl(e, "registry", {"action": "read", "key": "HKCU\\Software\\X"}) == AUTO
    # control / change actions ask in the default "ask_for_risky"
    assert lvl(e, "service", {"action": "start", "name": "Spooler"}) == ASK      # system tier -> asks (start isn't "hard")
    assert lvl(e, "window", {"action": "focus", "pid": 10}) == ASK
    assert lvl(e, "desktop", {"action": "open", "target": "notepad"}) == ASK
    e.close()


def test_hard_actions_always_ask_even_in_full_auto(monkeypatch):
    e = Env(mode="full_auto", monkeypatch=monkeypatch)
    for name, args in [("process", {"action": "kill", "pid": 1234}),
                       ("service", {"action": "stop", "name": "Spooler"}),
                       ("winget", {"action": "uninstall", "id": "7zip.7zip"}),
                       ("scheduled_task", {"action": "disable", "name": "T"}),
                       ("registry", {"action": "write", "key": "HKLM\\Software\\X", "value": "v", "data": "1"})]:
        assert lvl(e, name, args) == ASK_HARD, (name, args)
    # a plain control action is allowed to run in full auto
    assert lvl(e, "window", {"action": "focus", "pid": 10}) == AUTO
    e.close()


def test_dry_run_is_always_just_read(monkeypatch):
    e = Env(mode="ask_every_time", monkeypatch=monkeypatch)
    assert lvl(e, "service", {"action": "stop", "name": "Spooler", "dry_run": True}) == AUTO
    assert lvl(e, "process", {"action": "kill", "pid": 10, "dry_run": True}) == AUTO
    assert lvl(e, "winget", {"action": "install", "id": "7zip.7zip", "dry_run": True}) == AUTO
    e.close()


def test_registry_write_to_hkcu_vs_hklm_is_still_hard(monkeypatch):
    e = Env(monkeypatch=monkeypatch)
    # HKCU write does not need admin, but a registry write is a HARD action regardless.
    assert lvl(e, "registry", {"action": "write", "key": "HKCU\\Software\\App", "value": "v", "data": "1"}) == ASK_HARD
    e.close()


# ------------------------------------------------------------------------------------------- admin routing (_pc)
def test_pc_routes_admin_ops_to_the_broker_and_reads_to_local(monkeypatch):
    from lucy.tools import _pc
    from lucy.broker import ops

    class FakeClient:
        def __init__(self):
            self.calls = []

        def call(self, op, args, dry_run=False, wait=100):
            self.calls.append((op, dry_run))
            return {"done": True, "result": f"broker ran {op}"}

        def poll(self, job, wait=100):
            return {"done": True, "result": "polled"}
    fc = FakeClient()
    _pc.set_client(fc)
    _pc.set_runner(lambda argv, t, env: (0, "local out", ""))
    try:
        # service.list is read -> local (no broker call)
        from lucy.tools.pc_admin import _h_service, _h_process
        out = _h_service({"action": "list"}, None)
        assert fc.calls == [] and ("local out" in out or out.startswith("Failed") is False)
        # service.start is admin -> broker
        _h_service({"action": "start", "name": "Spooler"}, None)
        assert fc.calls[-1][0] == "service.start"
        # process.kill tries local first, then broker on "needs administrator rights"
        _pc.set_runner(lambda argv, t, env: (1, "", "Access is denied"))
        _h_process({"action": "kill", "pid": 99999}, None)
        assert fc.calls[-1][0] == "process.kill"
    finally:
        _pc.set_client(None)
        _pc.set_runner(None)


# ------------------------------------------------------------------------------------------- routing
def test_routing_keeps_the_pc_set_small():
    cases = {
        "install 7zip please": "winget",
        "the print spooler service is stuck": "service",
        "chrome is frozen, kill it": "process",
        "how much free space on D": "system_info",
        "back up my thesis folder to E": "file_ops",
        "take a screenshot": "screenshot",
        "click the Save button": "ui_click",
        "what windows are open": "window",
        "set the volume to 20": "desktop",
        "disable the startup task for OneDrive": "scheduled_task",
    }
    for text, want in cases.items():
        sel = routing.select_tools(text)
        assert want in sel, (text, want, sel)
        assert len(sel) <= 12, (text, len(sel), sel)           # still a small prompt


def test_describe_call_gives_a_plain_summary():
    from lucy.tools import pc_admin, pc_desktop, file_ops
    assert "UAC" in pc_admin.describe_call("service", {"action": "stop", "name": "Spooler"})
    assert "Delete" in file_ops.describe_call("file_ops", {"action": "delete", "path": "D:/x"})
    assert "Recycle Bin" in file_ops.describe_call("file_ops", {"action": "delete", "path": "D:/x"})
    assert "Open" in pc_desktop.describe_call("desktop", {"action": "open", "target": "notepad"})


def test_layer_uses_tool_describe_call_in_the_card(monkeypatch):
    e = Env(monkeypatch=monkeypatch)
    d = e.layer.decide("service", "system", {"action": "stop", "name": "Spooler"}, "s1")
    card = e.layer.describe("service", {"action": "stop", "name": "Spooler"}, d)
    assert "Spooler" in card["summary"] and "stop" in card["summary"].lower()
    assert card["details"]                                      # raw args still shown underneath
    e.close()

# ====================================================================================================
# inside the agent loop
# ====================================================================================================

PC_TOOLS = [tool("service", {"action": {"type": "string"}, "name": {"type": "string"}}, ["action"]),
            tool("system_info", {"action": {"type": "string"}}, ["action"]),
            tool("process", {"action": {"type": "string"}, "pid": {"type": "integer"}}, ["action"])]


def _fake_local(result):
    _pc.set_runner(lambda argv, t, env: (0, result, ""))


def test_a_read_action_runs_without_a_card(monkeypatch):
    e = Env(monkeypatch=monkeypatch)
    _fake_local("50000000000 free of 100000000000")
    try:
        ran, cards, tm, text, _ = drive_pc(e, [CALL("system_info", {"action": "disk"}), ANS("Plenty of space.")])
        assert cards == [] and text == "Plenty of space."
    finally:
        _pc.set_runner(None)
    e.close()


def test_a_control_action_asks_and_runs_when_approved(monkeypatch):
    e = Env(monkeypatch=monkeypatch)

    class FakeClient:
        def __init__(self):
            self.ran = []

        def call(self, op, args, dry_run=False, wait=100):
            self.ran.append(op)
            return {"done": True, "result": f"Done: {op}"}
    fc = FakeClient()
    _pc.set_client(fc)
    try:
        ran, cards, tm, text, _ = drive_pc(e, [CALL("service", {"action": "stop", "name": "Spooler"}),
                                               ANS("Stopped the Spooler.")], answer=lambda c: "approve")
        assert len(cards) == 1 and "Spooler" in cards[0]["summary"]
        assert fc.ran == ["service.stop"] and text == "Stopped the Spooler."
    finally:
        _pc.set_client(None)
    e.close()


def drive_pc(env, script, answer=None):
    """Like test_safety_loop.drive, but the tools actually run through the registry (so _pc / the safety layer run)."""
    import asyncio
    from lucy.server.agent_loop import AgentLoop, LoopConfig
    from _loop_helpers import Brain
    srv = start_server()
    srv.script = list(script)
    events = []

    async def execute(name, args):
        return await R.default.run(name, args, R.ToolContext(session_id="s1"))
    loop = AgentLoop(brain=Brain(srv.server_address[1]), tools=PC_TOOLS, execute=execute,
                     activity_for=lambda n, a: n, count_tokens=lambda t: max(1, len(t) // 4), temperature=0.5,
                     cfg=LoopConfig(), gate=env.layer.gate_for("s1"), session_id="s1")

    async def go():
        agen = loop.run([{"role": "user", "content": "do it"}])
        async for ev in agen:
            events.append(ev)
            if ev.kind == "approval_request":
                d = answer(ev.data) if answer else None
                if d:
                    env.layer.broker.resolve(ev.data["id"], d, "s1")
    asyncio.run(go())
    srv.shutdown()
    tm = [m for m in srv.requests[-1]["messages"] if m["role"] == "tool"] if srv.requests else []
    cards = [ev.data for ev in events if ev.kind == "approval_request"]
    text = "".join(ev.data for ev in events if ev.kind == "content")
    return None, cards, tm, text, events

# ====================================================================================================
# admin broker + op menu
# ====================================================================================================

# ------------------------------------------------------------------------------------------- the op menu directly
def fake_runner(script_map):
    """Return a runner that answers PowerShell/program calls from a dict of (substring -> (rc, out, err))."""
    calls = []

    def run(argv, timeout, env):
        calls.append((argv, env))
        joined = " ".join(argv)
        for needle, resp in script_map.items():
            if needle in joined or any(needle in str(v) for v in env.values()):
                return resp
        return 0, "", ""
    run.calls = calls
    return run


def ctx(runner=None, dry_run=False, guard=None):
    return ops.Ctx(runner=runner or fake_runner({}), guard=guard, dry_run=dry_run)


def test_service_list_parses_json_table():
    r = fake_runner({"Get-Service": (0, json.dumps([{"Name": "Spooler", "DisplayName": "Print Spooler",
                                                     "Status": "Running", "Start": "Automatic"}]), "")})
    out = ops.run("service.list", {}, ctx(r))
    assert "Spooler" in out and "Print Spooler" in out and "Running" in out


def test_service_stop_refuses_core_service_without_running_anything():
    r = fake_runner({})
    out = ops.run("service.stop", {"name": "RpcSs"}, ctx(r))
    assert out.startswith("Failed") and "core Windows" in out and r.calls == []


def test_dry_run_changes_nothing():
    r = fake_runner({})
    out = ops.run("service.restart", {"name": "Spooler", "dry_run": True}, ctx(r, dry_run=True))
    assert out.startswith("DRY RUN") and r.calls == []


def test_process_kill_protects_lucy_and_core_processes():
    me = os.getpid()
    assert ops.run("process.kill", {"pid": me}, ops.Ctx()).startswith("Failed")
    assert ops.run("process.kill", {"name": "lsass"}, ops.Ctx()).startswith("Failed")
    assert "Lucy herself" in ops.run("process.kill", {"name": "python"}, ops.Ctx())
    r = fake_runner({"taskkill": (0, "SUCCESS", "")})
    out = ops.run("process.kill", {"pid": 99999}, ctx(r))
    assert out.startswith("Done") and r.calls[0][0][:2] == ["taskkill", "/PID"]


def test_winget_install_builds_a_safe_argv():
    r = fake_runner({"winget": (0, "Successfully installed", "")})
    out = ops.run("winget.install", {"id": "7zip.7zip"}, ctx(r))
    argv = r.calls[0][0]
    assert argv[:3] == ["winget", "install", "--id"] and "7zip.7zip" in argv and "--silent" in out.lower() or out.startswith("Done")
    assert ops.run("winget.install", {"id": "bad id; rm -rf"}, ctx(r)).startswith("Failed")


def test_registry_key_parsing_and_denied_keys():
    assert ops.reg_key("HKLM\\Software\\X") == ("HKEY_LOCAL_MACHINE", "Software\\X")
    assert ops.reg_key("HKCU:/Software/App") == ("HKEY_CURRENT_USER", "Software/App".replace("/", "\\"))
    try:
        ops.reg_key("NOPE\\x")
        assert False
    except ops.OpError:
        pass
    out = ops.run("registry.write", {"key": "HKLM\\SAM\\x", "value": "v", "data": "1"}, ops.Ctx())
    assert out.startswith("Failed") and "security" in out.lower()


def test_disk_usage_lists_free_space(tmp_path):
    out = ops.run("info.disk", {}, ops.Ctx())
    assert "free of" in out
    (tmp_path / "big.bin").write_bytes(b"x" * 5000)
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "a.bin").write_bytes(b"y" * 3000)
    out2 = ops.run("info.disk", {"path": str(tmp_path)}, ops.Ctx())
    assert "sub/" in out2


def test_events_level_and_log_validation():
    assert ops.run("info.events", {"log": "Security"}, ops.Ctx()).startswith("Failed")   # Security is off the menu
    assert ops.run("info.events", {"log": "System", "level": "nope"}, ops.Ctx()).startswith("Failed")


# ------------------------------------------------------------------------------------------- guard (protected paths)
def test_guard_blocks_lucy_core_drive_roots_and_system(tmp_path):
    lucy = tmp_path / "Lucy_Core"
    lucy.mkdir()
    g = ops.Guard(str(lucy), extra_denied=[str(tmp_path / "secrets")])
    for bad in (str(lucy / "src" / "x.py"), str(tmp_path / "secrets" / "k")):
        try:
            g.check(bad)
            assert False, bad
        except ops.OpError:
            pass
    assert g.check(str(tmp_path / "ok" / "a.txt")).endswith("/ok/a.txt")


def test_guard_blocks_drive_roots_with_windows_path_rules(monkeypatch):
    import ntpath
    monkeypatch.setattr(ops.os, "path", ntpath)
    monkeypatch.setattr(ops.os, "name", "nt")
    g = ops.Guard("C:/Users/me/Lucy_Core", extra_denied=[])
    for bad in ("C:\\", "C:", "D:/", "/"):
        try:
            g.check(bad)
            assert False, bad
        except ops.OpError:
            pass


def test_denied_paths_read_from_yaml_without_pyyaml(tmp_path):
    (tmp_path / ".core").mkdir()
    (tmp_path / ".core" / "permissions.yaml").write_text(
        "denied_paths:\n  - \"{LUCY_ROOT}/.env\"\n  - \"{HOME}/.ssh\"\nreadonly_paths:\n  - \"C:/Windows\"\n")
    got = ops.denied_paths_from_yaml(str(tmp_path))
    assert any(".env" in x for x in got) and any(".ssh" in x for x in got) and not any("Windows" in x for x in got)


# ------------------------------------------------------------------------------------------- file ops
def test_fs_copy_move_delete_mkdir(tmp_path):
    trashed = []
    c = ops.Ctx(guard=ops.Guard(None), trash=lambda p: (trashed.append(p), "the Recycle Bin")[1])
    (tmp_path / "a.txt").write_text("hi")
    assert ops.run("fs.copy", {"source": str(tmp_path / "a.txt"), "destination": str(tmp_path / "b.txt")}, c).startswith("Done")
    assert (tmp_path / "b.txt").read_text() == "hi"
    assert ops.run("fs.copy", {"source": str(tmp_path / "a.txt"), "destination": str(tmp_path / "b.txt")}, c).startswith("Failed")
    assert ops.run("fs.mkdir", {"path": str(tmp_path / "d")}, c).startswith("Done") and (tmp_path / "d").is_dir()
    assert ops.run("fs.move", {"source": str(tmp_path / "b.txt"), "destination": str(tmp_path / "d")}, c).startswith("Done")
    assert (tmp_path / "d" / "b.txt").exists()
    assert ops.run("fs.delete", {"path": str(tmp_path / "a.txt")}, c).startswith("Done") and trashed


def test_fs_dry_run(tmp_path):
    c = ops.Ctx(guard=ops.Guard(None), dry_run=True)
    (tmp_path / "a.txt").write_text("hi")
    out = ops.run("fs.delete", {"path": str(tmp_path / "a.txt")}, c)
    assert out.startswith("DRY RUN") and (tmp_path / "a.txt").exists()


# ------------------------------------------------------------------------------------------- broker over loopback
class InProcBroker:
    """The real Broker, served in a background thread (no UAC). Client talks to it over 127.0.0.1 with the HMAC secret."""

    def __init__(self, tmp_path, runner=None):
        self.dir = pathlib.Path(tmp_path) / "broker"
        self.dir.mkdir(parents=True)
        self.root = pathlib.Path(tmp_path)
        self.runner = runner or fake_runner({"taskkill": (0, "SUCCESS", ""), "Get-Service": (0, "[]", "")})
        self.broker = None

    def launcher(self, python, args, cwd):
        secret = bytes.fromhex((self.dir / "secret").read_text())
        (self.dir / "secret").unlink()
        self.broker = ops_broker = broker_server.Broker(secret, root=str(self.root), parent_pid=os.getpid(),
                                                         idle_s=30, runner=self.runner, guard=ops.Guard(None))
        with open(self.dir / "port.json", "w") as f:
            json.dump({"port": ops_broker.port, "pid": os.getpid()}, f)
        threading.Thread(target=ops_broker.serve_forever, daemon=True).start()
        for _ in range(50):
            if ops_broker.listener.address[1]:
                break
            time.sleep(0.01)
        return None


def _client(tmp_path, runner=None):
    ip = InProcBroker(tmp_path, runner)
    return BrokerClient(ip.dir, ip.root, launcher=ip.launcher, python="python", start_timeout=5), ip


def test_broker_starts_and_runs_an_admin_op(tmp_path):
    cl, ip = _client(tmp_path, fake_runner({"taskkill": (0, "SUCCESS", "")}))
    r = cl.call("process.kill", {"pid": 99999}, wait=5)
    assert r.get("done") and str(r["result"]).startswith("Done")
    assert cl.running()
    assert cl.stop()


def test_broker_rejects_a_wrong_secret(tmp_path):
    cl, ip = _client(tmp_path)
    assert cl.ensure() is None
    from multiprocessing.connection import Client as MC
    try:
        MC(("127.0.0.1", ip.broker.port), authkey=b"x" * 32).close()
        bad = False
    except Exception:
        bad = True
    assert bad                                                 # authentication fails for the wrong key
    cl.stop()


def test_broker_only_serves_the_menu(tmp_path):
    cl, ip = _client(tmp_path)
    cl.ensure()
    r = cl._request({"op": "evil.delete_everything", "args": {}}, 5)
    assert not r["ok"] and "menu" in r["error"]
    cl.stop()


def test_broker_refuses_to_start_when_unsealed(tmp_path, monkeypatch):
    # verify_self must fail if a broker file is not in the lock.
    (tmp_path / ".core").mkdir()
    (tmp_path / ".core" / "constitution.lock").write_text(json.dumps({"files": {}}))
    why = broker_server.verify_self(str(tmp_path))
    assert why and "sealed" in why


def test_broker_job_poll_for_a_long_op(tmp_path):
    def slow(argv, timeout, env):
        time.sleep(0.3)
        return 0, "installed", ""
    cl, ip = _client(tmp_path, slow)
    r = cl.call("winget.install", {"id": "7zip.7zip"}, wait=0.05)       # returns before it finishes
    assert not r.get("done") and r.get("job")
    r2 = cl.poll(r["job"], wait=5)
    assert r2.get("done") and "installed" in str(r2["result"])
    cl.stop()
