"""Lucy Link (plan V8 phase B): Settings > General > Phone link, the wrapper around the user's own Tailscale.

No real Tailscale is ever started: a small fake `tailscale` command (a Python file, run through LUCY_TAILSCALE) plays
installed / signed out / Serve on / Funnel on / "approve Serve first" and records every call it gets.
What could not be checked here: the real Tailscale on Windows (output wording of the installed version), a phone scan.
"""
import json
import pathlib
import re
import shutil
import subprocess
import sys

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from lucy import doctor as D  # noqa: E402
from lucy import ports  # noqa: E402
from lucy import tailscale_link as tl  # noqa: E402
from lucy.server import api  # noqa: E402

REPO = pathlib.Path(__file__).resolve().parents[1]
HOST = "desktop-test.tail1234.ts.net"
PORT = ports.CORE

FAKE = r'''
import json, os, sys, time
args = sys.argv[1:]
sp, lp = os.environ["FAKE_TS_STATE"], os.environ["FAKE_TS_LOG"]
st = json.load(open(sp, encoding="utf-8"))
with open(lp, "a", encoding="utf-8") as f:
    f.write(json.dumps(args) + "\n")
def save():
    json.dump(st, open(sp, "w", encoding="utf-8"))
if args == ["status", "--json"]:
    if st.get("status_rc"):
        sys.stderr.write(st.get("status_err", "failed to connect to local Tailscale service; is Tailscale running?"))
        sys.exit(st["status_rc"])
    print(json.dumps(st["status"]))
    sys.exit(0)
if args[:2] == ["serve", "status"]:
    if "--json" in args:
        if not st.get("serve_json_supported", True):
            sys.stderr.write("flag provided but not defined: -json")
            sys.exit(2)
        print(json.dumps(st["serve"]))
        sys.exit(0)
    print(st.get("serve_text") or "No serve config")
    sys.exit(0)
if args[:2] == ["serve", "--bg"]:
    mode = st.get("on_behavior", "enable")
    if mode == "needs_approval":
        print("Serve is not enabled on your tailnet.\nTo enable, visit:\n\n\thttps://login.tailscale.com/f/serve?node=abc123\n")
        sys.stdout.flush()
        time.sleep(60)
    if mode == "fail":
        sys.stderr.write("error: something \x07 broke\n")
        sys.exit(1)
    host = st["status"]["Self"]["DNSName"].rstrip(".")
    st["serve"] = {"TCP": {"443": {"HTTPS": True}},
                   "Web": {host + ":443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:" + args[2]}}}}}
    save()
    print("Available within your tailnet:")
    sys.exit(0)
if args == ["serve", "--https=443", "off"]:
    if st.get("off_behavior", "works") == "works":
        st["serve"] = {}
        save()
    sys.exit(0)
if args == ["serve", "reset"]:
    st["serve"] = {}
    save()
    sys.exit(0)
sys.stderr.write("unexpected: " + repr(args))
sys.exit(9)
'''


def _status(backend="Running", certs=True, magic=True, dns=HOST):
    return {
        "Version": "1.78.1-tabc123-gdef456", "BackendState": backend, "MagicDNSSuffix": "tail1234.ts.net",
        "Self": {"DNSName": dns + ".", "HostName": "desktop-test", "Online": True, "TailscaleIPs": ["100.64.0.7"]},
        "CurrentTailnet": {"Name": "someone@example.com", "MagicDNSEnabled": magic},
        "CertDomains": [dns] if certs else [],
        "Peer": {"nodekey:aaa": {"HostName": "secret-phone-name", "DNSName": "secret-phone-name.tail1234.ts.net."}},
        "User": {"1": {"LoginName": "someone@example.com", "DisplayName": "Some One"}},
    }


def _serve_ours(port=PORT, host=HOST):
    return {"TCP": {"443": {"HTTPS": True}}, "Web": {host + ":443": {"Handlers": {"/": {"Proxy": f"http://127.0.0.1:{port}"}}}}}


class Fake:
    def __init__(self, tmp_path, monkeypatch, folder="Tailscale"):
        d = tmp_path / folder
        d.mkdir(parents=True, exist_ok=True)
        self.script = d / "tailscale.py"
        self.script.write_text(FAKE, encoding="utf-8")
        self.state_path = tmp_path / "state.json"
        self.log_path = tmp_path / "calls.log"
        self.state = {"status": _status(), "serve": {}}
        self.save()
        monkeypatch.setenv("LUCY_TAILSCALE", str(self.script))
        monkeypatch.setenv("FAKE_TS_STATE", str(self.state_path))
        monkeypatch.setenv("FAKE_TS_LOG", str(self.log_path))

    def save(self):
        self.state_path.write_text(json.dumps(self.state), encoding="utf-8")

    def reload(self):
        self.state = json.loads(self.state_path.read_text(encoding="utf-8"))
        return self.state

    def set(self, **kw):
        self.reload()
        self.state.update(kw)
        self.save()

    def calls(self):
        if not self.log_path.exists():
            return []
        return [json.loads(x) for x in self.log_path.read_text(encoding="utf-8").splitlines() if x.strip()]


@pytest.fixture
def fake(tmp_path, monkeypatch):
    return Fake(tmp_path, monkeypatch)


# ------------------------------------------------------------------------------------------ the command guard
@pytest.mark.parametrize("args", [
    ["funnel", "443", "on"], ["funnel", "--bg", "47820"], ["login"], ["up"], ["down"], ["set", "--shields-up"],
    ["logout"], ["serve", "--bg", "abc"], ["serve", "--bg", "0"], ["serve", "--bg", "70000"], ["serve", "--bg"],
    ["serve", "reset", "--all"], ["serve", "--https=8443", "off"], ["serve", "--funnel", "47820"],
    ["status", "--json", "--peers"], ["cert", HOST], ["file", "cp"], [],
])
def test_only_the_fixed_commands_can_run(args):
    with pytest.raises(ValueError):
        tl._check_args(args)


@pytest.mark.parametrize("args", [
    ["status", "--json"], ["serve", "status", "--json"], ["serve", "status"], ["serve", "--bg", "47820"],
    ["serve", "--https=443", "off"], ["serve", "reset"],
])
def test_the_allowed_commands_pass_the_guard(args):
    tl._check_args(args)


def test_funnel_and_login_are_never_built_anywhere_in_the_module():
    src = (REPO / "src" / "lucy" / "tailscale_link.py").read_text(encoding="utf-8")
    argv_lists = re.findall(r"_run\(\[([^\]]*)\]", src)
    assert argv_lists, "expected the module to build its commands through _run([...])"
    for a in argv_lists:
        assert "funnel" not in a.lower() and "login" not in a.lower() and '"up"' not in a and '"set"' not in a


def test_the_model_has_no_serve_tool_and_nothing_else_imports_the_module():
    # 1) no registered tool mentions tailscale, in its name, schema or label
    for spec in api._tool_registry.default.all_specs():
        blob = (spec.name + json.dumps(spec.schema) + spec.label).lower()
        assert "tailscale" not in blob, spec.name
    # 2) the only code that imports tailscale_link: the doctor and the authenticated routes
    users = []
    for p in (REPO / "src").rglob("*.py"):
        if p.name == "tailscale_link.py":
            continue
        if re.search(r"tailscale_link", p.read_text(encoding="utf-8", errors="replace")):
            users.append(p.relative_to(REPO / "src").as_posix())
    assert sorted(users) == ["lucy/doctor.py", "lucy/server/routes_link.py"]
    # 3) so neither the tools, the skills, the MCP code nor the self-written tools can reach it
    for folder in ("tools", "tools_user", "skills", "mcp", "selfdev"):
        for p in (REPO / "src" / "lucy" / folder).rglob("*.py"):
            assert "tailscale_link" not in p.read_text(encoding="utf-8", errors="replace"), p


# ------------------------------------------------------------------------------------------ finding the command
def test_windows_install_folders_are_built_with_backslashes_spaces_and_no_duplicates():
    env = {"ProgramFiles": r"C:\Program Files", "ProgramFiles(x86)": r"C:\Program Files (x86)",
           "LOCALAPPDATA": r"C:\Users\me\AppData\Local"}
    got = tl._windows_candidates(env)
    assert r"C:\Program Files\Tailscale\tailscale.exe" in got
    assert r"C:\Program Files (x86)\Tailscale\tailscale.exe" in got
    assert r"C:\Users\me\AppData\Local\Tailscale\tailscale.exe" in got
    assert len(got) == len({g.lower() for g in got})              # the built-in default is not listed twice
    assert tl._windows_candidates({}) == [r"C:\Program Files\Tailscale\tailscale.exe"]


def test_a_command_in_a_folder_with_spaces_and_brackets_runs(tmp_path, monkeypatch):
    f = Fake(tmp_path, monkeypatch, folder="Program Files (x86)/Tailscale")
    assert tl.get_state()["installed"] is True
    assert f.calls()[0] == ["status", "--json"]


def test_off_missing_and_wrong_paths_mean_not_installed(tmp_path, monkeypatch):
    monkeypatch.setenv("LUCY_TAILSCALE", "off")
    assert tl.find_tailscale() is None
    monkeypatch.setenv("LUCY_TAILSCALE", str(tmp_path / "nope.exe"))
    assert tl.find_tailscale() is None
    monkeypatch.delenv("LUCY_TAILSCALE")
    monkeypatch.setattr(tl.shutil, "which", lambda name: str(tmp_path / "bin" / "tailscale") if name == "tailscale" else None)
    assert tl.find_tailscale() == str(tmp_path / "bin" / "tailscale")        # PATH wins when no override is set
    monkeypatch.setattr(tl.shutil, "which", lambda name: None)
    if sys.platform != "win32":
        assert tl.find_tailscale() is None


# ------------------------------------------------------------------------------------------ reading the state
def test_not_installed_says_what_to_do_and_runs_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv("LUCY_TAILSCALE", "off")
    st = tl.get_state()
    assert st["installed"] is False and st["can_serve_on"] is False and st["can_serve_off"] is False
    assert "Install Tailscale" in st["next_step"]
    r = tl.set_serve(True)
    assert r["ok"] is False and "Install Tailscale" in r["message"]


def test_service_not_running(fake):
    fake.set(status_rc=1)
    st = tl.get_state()
    assert st["installed"] is True and st["running"] is False
    assert "not running" in st["next_step"] and st["can_serve_on"] is False
    assert "is Tailscale running" in st["problem"]


def test_signed_out(fake):
    fake.set(status=_status(backend="NeedsLogin"))
    st = tl.get_state()
    assert st["signed_in"] is False and st["can_serve_on"] is False
    assert "sign in" in st["next_step"].lower()


def test_tailscale_switched_off(fake):
    fake.set(status=_status(backend="Stopped"))
    st = tl.get_state()
    assert st["running"] is False and "switched off" in st["next_step"]


def test_https_certificates_off_names_the_missing_switch(fake):
    fake.set(status=_status(certs=False))
    st = tl.get_state()
    assert st["https_certs"] is False and st["magicdns"] is True
    assert "HTTPS Certificates" in st["next_step"] and "MagicDNS" not in st["next_step"]
    assert st["can_serve_on"] is False
    fake.set(status=_status(certs=False, magic=False))
    assert "MagicDNS and HTTPS Certificates" in tl.get_state()["next_step"]


def test_ready_but_serve_off_offers_the_switch(fake):
    st = tl.get_state()
    assert st["installed"] and st["running"] and st["https_certs"] and st["magicdns"]
    assert st["serve_on"] is False and st["can_serve_on"] is True and st["can_serve_off"] is False
    assert st["address"] == f"https://{HOST}" and "Press Switch on" in st["next_step"]
    assert st["version"] == "1.78.1"


def test_serve_on_shows_the_address_and_the_off_switch(fake):
    fake.set(serve=_serve_ours())
    st = tl.get_state()
    assert st["serve_on"] is True and st["serve_ours"] is True and st["can_serve_off"] is True and st["can_serve_on"] is False
    assert st["address"] == f"https://{HOST}" and st["funnel_on"] is False
    assert tl.phone_address() == f"https://{HOST}"


def test_a_custom_https_port_is_part_of_the_address(fake):
    s = _serve_ours()
    s["Web"] = {HOST + ":8443": s["Web"][HOST + ":443"]}
    s["TCP"] = {"8443": {"HTTPS": True}}
    fake.set(serve=s)
    assert tl.get_state()["address"] == f"https://{HOST}:8443"


def test_older_tailscale_without_serve_json_is_read_from_text(fake):
    fake.set(serve_json_supported=False, serve_text=f"https://{HOST} (tailnet only)\n|-- / proxy http://127.0.0.1:{PORT}\n")
    st = tl.get_state()
    assert st["serve_ours"] is True and st["address"] == f"https://{HOST}"
    fake.set(serve_text=f"https://{HOST} (tailnet only)\n|-- / proxy http://127.0.0.1:3000\n")
    st = tl.get_state()
    assert st["serve_ours"] is False and st["serve_other"] is True and st["can_serve_on"] is False
    fake.set(serve_text="No serve config")
    assert tl.get_state()["can_serve_on"] is True


def test_someone_elses_serve_setup_is_left_alone(fake):
    fake.set(serve=_serve_ours(port=3000))
    st = tl.get_state()
    assert st["serve_other"] is True and st["serve_ours"] is False and st["can_serve_on"] is False
    assert "will not replace it" in st["next_step"]
    r = tl.set_serve(True)
    assert r["ok"] is False
    assert not [c for c in fake.calls() if c[:2] == ["serve", "--bg"]]


def test_funnel_on_is_a_warning_and_lucy_never_touches_it(fake):
    s = _serve_ours()
    s["AllowFunnel"] = {HOST + ":443": True}
    fake.set(serve=s)
    st = tl.get_state()
    assert st["funnel_on"] is True and "PUBLIC internet" in st["next_step"] and st["can_serve_on"] is False
    assert tl.set_serve(True)["ok"] is False
    assert not [c for c in fake.calls() if c and c[0] == "funnel"]
    # funnel on for a handler that is not Lucy's is reported the same way
    s2 = _serve_ours(port=3000)
    s2["AllowFunnel"] = {HOST + ":443": True}
    fake.set(serve=s2)
    assert tl.get_state()["funnel_on"] is True


def test_the_state_never_contains_peers_accounts_or_keys(fake):
    fake.set(serve=_serve_ours())
    blob = json.dumps(tl.get_state()) + json.dumps(tl.set_serve(True))
    for secret in ("secret-phone-name", "someone@example.com", "Some One", "nodekey", "100.64.0.7"):
        assert secret not in blob


# ------------------------------------------------------------------------------------------ switching Serve
def test_switch_on_runs_the_one_serve_command_and_reads_back(fake):
    r = tl.set_serve(True)
    assert r["ok"] is True and r["state"]["serve_ours"] is True and r["state"]["address"] == f"https://{HOST}"
    assert ["serve", "--bg", str(PORT)] in fake.calls()
    # pressing it again changes nothing
    n = len(fake.calls())
    assert tl.set_serve(True)["ok"] is True
    assert [c for c in fake.calls()[n:] if c[:2] == ["serve", "--bg"]] == []


def test_serve_is_never_switched_on_by_a_status_read(fake):
    tl.get_state()
    tl.phone_address()
    D.check_phone_link({})
    assert not [c for c in fake.calls() if c[:2] == ["serve", "--bg"]]
    assert fake.reload()["serve"] == {}


def test_serve_that_needs_approval_returns_the_link(fake, monkeypatch):
    monkeypatch.setattr(tl, "SERVE_ON_TIMEOUT", 1.5)
    fake.set(on_behavior="needs_approval")
    r = tl.set_serve(True)
    assert r["ok"] is False and r["state"]["serve_ours"] is False
    assert "https://login.tailscale.com/f/serve?node=abc123" in r["message"] and "Switch on again" in r["message"]


def test_a_failed_switch_on_shows_a_clean_one_line_reason(fake):
    fake.set(on_behavior="fail")
    r = tl.set_serve(True)
    assert r["ok"] is False and r["message"].startswith("Tailscale could not switch Serve on: error: something")
    assert "\x07" not in r["message"] and "\n" not in r["message"]


def test_switch_on_is_refused_before_anything_runs_when_a_step_is_missing(fake):
    fake.set(status=_status(certs=False))
    r = tl.set_serve(True)
    assert r["ok"] is False and "HTTPS Certificates" in r["message"]
    assert not [c for c in fake.calls() if c and c[0] == "serve" and c[1] != "status"]


def test_switch_off(fake):
    fake.set(serve=_serve_ours())
    r = tl.set_serve(False)
    assert r["ok"] is True and r["state"]["serve_on"] is False
    assert ["serve", "--https=443", "off"] in fake.calls() and ["serve", "reset"] not in fake.calls()
    assert tl.set_serve(False)["ok"] is True                       # already off: nothing to do


def test_switch_off_falls_back_to_reset_only_when_the_whole_setup_is_lucys(fake):
    fake.set(serve=_serve_ours(), off_behavior="never")
    r = tl.set_serve(False)
    assert r["ok"] is True and ["serve", "reset"] in fake.calls()
    # a second site in the same setup: reset would remove it, so Lucy does not run it
    mixed = _serve_ours()
    mixed["Web"][HOST + ":443"]["Handlers"]["/other"] = {"Proxy": "http://127.0.0.1:3000"}
    fake.set(serve=mixed, off_behavior="never")
    n = len(fake.calls())
    r = tl.set_serve(False)
    assert r["ok"] is False and "tailscale serve reset" in r["message"]
    assert ["serve", "reset"] not in fake.calls()[n:]


def test_switch_off_leaves_someone_elses_serve_alone(fake):
    fake.set(serve=_serve_ours(port=3000))
    r = tl.set_serve(False)
    assert r["ok"] is True and "already off for Lucy" in r["message"]
    assert not [c for c in fake.calls() if c[:2] == ["serve", "--https=443"] or c[:2] == ["serve", "reset"]]


# ------------------------------------------------------------------------------------------ the routes
@pytest.fixture
def client():
    return TestClient(api.app)


def _h():
    return {"X-API-Key": api.DEV_API_KEY}


def test_routes_need_the_key(client):
    assert client.get("/api/link").status_code == 401
    assert client.post("/api/link/serve", json={"enabled": True}).status_code == 401
    assert client.post("/api/link/serve", json={"enabled": True}, headers={"X-API-Key": "wrong"}).status_code == 401
    assert client.get("/api/link", params={"api_key": api.DEV_API_KEY}).status_code in (200, 401)   # never needed


def test_get_link_without_tailscale_is_a_plain_answer(client):
    r = client.get("/api/link", headers=_h())
    assert r.status_code == 200 and r.json()["installed"] is False and "Install Tailscale" in r.json()["next_step"]


def test_post_validates_the_body_and_reports_a_blocked_switch_as_409(client):
    for bad in ({}, {"enabled": "yes"}, {"enabled": 1}, [True]):
        assert client.post("/api/link/serve", json=bad, headers=_h()).status_code == 422
    assert client.post("/api/link/serve", content=b"not json", headers=_h()).status_code == 422
    r = client.post("/api/link/serve", json={"enabled": True}, headers=_h())          # no Tailscale here
    assert r.status_code == 409 and "Install Tailscale" in r.json()["detail"]["message"]
    assert r.json()["detail"]["state"]["installed"] is False


def test_the_whole_flow_through_the_routes(client, fake):
    st = client.get("/api/link", headers=_h()).json()
    assert st["can_serve_on"] is True and st["serve_on"] is False
    on = client.post("/api/link/serve", json={"enabled": True}, headers=_h())
    assert on.status_code == 200 and on.json()["state"]["address"] == f"https://{HOST}"
    assert client.get("/api/link", headers=_h()).json()["serve_ours"] is True
    off = client.post("/api/link/serve", json={"enabled": False}, headers=_h())
    assert off.status_code == 200 and client.get("/api/link", headers=_h()).json()["serve_on"] is False


# ------------------------------------------------------------------------------------------ the doctor
def test_doctor_check_covers_each_state(fake):
    assert D.check_phone_link in D.CHECKS
    out = D.check_phone_link({})
    assert out["name"] == "Phone link (Tailscale)" and out["status"] == D.WARN and "Switch on" in out["detail"]
    fake.set(serve=_serve_ours())
    out = D.check_phone_link({})
    assert out["status"] == D.PASS and f"https://{HOST}" in out["detail"]
    s = _serve_ours()
    s["AllowFunnel"] = {HOST + ":443": True}
    fake.set(serve=s)
    out = D.check_phone_link({})
    assert out["status"] == D.FAIL and "PUBLIC" in out["detail"]
    fake.set(serve={}, status=_status(backend="NeedsLogin"))
    assert D.check_phone_link({})["status"] == D.WARN


def test_doctor_without_tailscale_is_a_warning_not_a_failure(monkeypatch):
    monkeypatch.setenv("LUCY_TAILSCALE", "off")
    out = D.check_phone_link({})
    assert out["status"] == D.WARN and "only needed for the phone" in out["detail"]


# ------------------------------------------------------------------------------------------ the page
def _js():
    return (REPO / "ui" / "chat.js").read_text(encoding="utf-8")


def test_settings_block_is_wired_and_never_uses_innerhtml():
    js, html = _js(), (REPO / "ui" / "chat.html").read_text(encoding="utf-8")
    for el in ('id="phoneLinkState"', 'id="phoneLinkNext"', 'id="phoneLinkQr"', 'id="phoneLinkUrl"', 'id="phoneServeOn"',
               'id="phoneServeOff"', 'data-click="loadPhoneLink"', 'data-click="setPhoneServe" data-arg="on"',
               'data-click="setPhoneServe" data-arg="off"'):
        assert el in html, el
    assert not re.search(r'\son\w+="', html[html.index('id="phoneLink"'):html.index('id="phoneLink"') + 2500])
    assert re.search(r"loadPhoneLink, setPhoneServe,", js)                      # in UI_ACTIONS
    assert "phone: () => loadPhoneLink()" in js                                  # loads when its Settings section opens (V8 N1)
    block = js[js.index("// ---- Phone link (V8 B)"):js.index("const UI_ACTIONS = {")]
    assert "innerHTML" not in block and "insertAdjacentHTML" not in block and "document.write" not in block
    assert "api_key" not in block and "X-API-Key" not in block                   # the cookie does the signing in
    assert "/vendor/qrcode.js" in block and "https://" not in block.replace("http://www.w3.org/2000/svg", "")


def test_the_mic_message_names_the_https_address_when_known():
    js = _js()
    fn = js[js.index("function micUnavailableReason()"):js.index("function micPermissionMessage")]
    assert "lucyLinkAddress" in fn and "Settings > General > Phone link" in fn
    assert "window.isSecureContext" in fn


def test_the_qr_library_is_vendored_listed_and_served(client):
    assert "qrcode.js" in api._VENDOR_FILES
    src = (REPO / "ui" / "vendor" / "qrcode.js").read_text(encoding="utf-8")
    assert "Kazuhiko Arase" in src[:400] and "MIT" in src[:600] and "sourceMappingURL" not in src
    r = client.get("/vendor/qrcode.js")
    assert r.status_code == 200 and "javascript" in r.headers["content-type"] and "qrcode" in r.text
    assert "qrcode.js" in (REPO / "ui" / "vendor" / "README.md").read_text(encoding="utf-8")


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_the_vendored_qr_library_encodes_the_https_address():
    code = (
        "const q = require(process.argv[1]); const url = process.argv[2];"
        "const qr = q(0, 'M'); qr.addData(url); qr.make();"
        "const n = qr.getModuleCount(); let dark = 0;"
        "for (let r = 0; r < n; r++) for (let c = 0; c < n; c++) if (qr.isDark(r, c)) dark++;"
        "console.log(JSON.stringify({n, dark}));"
    )
    url = f"https://{HOST}"
    out = subprocess.run(["node", "-e", code, str(REPO / "ui" / "vendor" / "qrcode.js"), url],
                         capture_output=True, text=True, timeout=30, check=True).stdout
    d = json.loads(out)
    assert d["n"] in range(21, 60) and (d["n"] - 17) % 4 == 0                  # a real version 1..10 symbol
    assert 0.25 < d["dark"] / (d["n"] * d["n"]) < 0.75


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_the_real_settings_block_in_a_dom():
    """tests/js/phone_link.test.js: the real chat.js block + chat.html markup in jsdom (hostile text, QR, error reasons)."""
    r = subprocess.run(["node", str(REPO / "tests" / "js" / "phone_link.test.js")], capture_output=True, text=True, timeout=120)
    if r.returncode == 3:
        pytest.skip("jsdom is not installed (cd tests/js && npm install)")
    assert r.returncode == 0, r.stdout + r.stderr
