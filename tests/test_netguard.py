"""lucy.server.netguard: key strength, bind rules, Host/Origin guard, session tokens, failure limiter, log scrubbing,
approval PIN. No FastAPI needed (the middleware is tested with a tiny ASGI app)."""
import asyncio
import json
import logging
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from lucy.server import netguard as ng  # noqa: E402

STRONG = "s" * 40


# ------------------------------------------------------------------ key strength and bind
@pytest.mark.parametrize("key,weak", [(None, True), ("", True), ("dev-harness", True), ("short-key", True),
                                      ("x" * 23, True), ("x" * 24, False), ("  " + "y" * 30 + "  ", False)])
def test_key_is_weak(key, weak):
    assert ng.key_is_weak(key) is weak


def test_resolve_bind():
    assert ng.resolve_bind({}) == ("127.0.0.1", 47820, None)                      # weak key: this PC only
    assert ng.resolve_bind({"DEV_API_KEY": STRONG}) == ("0.0.0.0", 47820, None)
    assert ng.resolve_bind({"DEV_API_KEY": STRONG, "LUCY_HOST": "100.64.0.1", "LUCY_PORT": "9000"}) == \
        ("100.64.0.1", 9000, None)
    host, port, problem = ng.resolve_bind({"LUCY_HOST": "0.0.0.0"})
    assert problem and "Refusing" in problem
    assert ng.resolve_bind({"LUCY_HOST": "127.0.0.1"})[2] is None
    assert ng.resolve_bind({"LUCY_HOST": "localhost"})[2] is None
    assert ng.resolve_bind({"LUCY_PORT": "abc"})[2]
    assert ng.EXIT_WEAK_KEY == 2


# ------------------------------------------------------------------ hosts and origins
@pytest.mark.parametrize("host,ok", [
    ("127.0.0.1:8090", True), ("localhost:8090", True), ("[::1]:8090", True), ("100.101.102.103:8090", True),
    ("lucy-pc:8090", True), ("lucy-pc.tail1234.ts.net", True), ("lucy.local", True), ("testserver", True),
    ("evil.com", False), ("evil.com.", False), ("lucy-pc.evil.com", False), ("", False),
    ("ts.net.evil.com", False), ("x.localhost", True)])
def test_host_allowed(host, ok):
    assert ng.host_allowed(host, []) is ok


def test_extra_hosts():
    assert ng.host_allowed("lucy.example.com", ["lucy.example.com"])
    assert ng.host_allowed("a.example.com", ["*.example.com"])
    assert not ng.host_allowed("example.org", ["*.example.com"])


def test_extra_hosts_from_env(monkeypatch):
    monkeypatch.setenv("LUCY_ALLOWED_HOSTS", "Lucy.Example.com , *.home.arpa")
    assert ng.allowed_hosts_from_env() == ["lucy.example.com", "*.home.arpa"]
    assert ng.host_allowed("nas.home.arpa")


def test_same_origin():
    assert ng.same_origin("http://127.0.0.1:8090", "127.0.0.1:8090")
    assert ng.same_origin("https://lucy.tail1.ts.net", "lucy.tail1.ts.net")        # Tailscale Serve (https -> http)
    assert not ng.same_origin("http://127.0.0.1:8091", "127.0.0.1:8090")
    assert not ng.same_origin("https://evil.com", "lucy.tail1.ts.net")
    assert not ng.same_origin("null", "127.0.0.1:8090")
    assert not ng.same_origin("garbage", "127.0.0.1:8090")


def test_is_local_request():
    assert ng.is_local_request("127.0.0.1", "127.0.0.1:8090", ["host"])
    assert ng.is_local_request("::1", "localhost:8090", ["host"])
    assert not ng.is_local_request("100.64.0.7", "127.0.0.1:8090", ["host"])          # remote address
    assert not ng.is_local_request("127.0.0.1", "lucy.tail1.ts.net", ["host"])         # proxied name
    assert not ng.is_local_request("127.0.0.1", "127.0.0.1:8090", ["host", "X-Forwarded-For"])
    assert not ng.is_local_request(None, "127.0.0.1", [])


# ------------------------------------------------------------------ middleware
async def _ok_app(scope, receive, send):
    if scope["type"] == "websocket":
        await send({"type": "websocket.accept"})
        return
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": b"ok"})


def _call(key, client, headers, method="GET", kind="http"):
    sent = []

    async def send(m):
        sent.append(m)
    scope = {"type": kind, "method": method, "client": (client, 5000),
             "headers": [(k.encode(), v.encode()) for k, v in headers]}
    asyncio.run(ng.HostOriginGuard(_ok_app, lambda: key, extra_hosts=[])(scope, None, send))
    first = sent[0]
    return first.get("status") or first["type"]


def test_guard_host_allowlist():
    assert _call(STRONG, "100.64.0.7", [("host", "evil.com")]) == 403
    assert _call(STRONG, "100.64.0.7", [("host", "lucy-pc:8090")]) == 200


def test_guard_weak_key_serves_only_this_pc():
    assert _call("dev-harness", "100.64.0.7", [("host", "lucy-pc:8090")]) == 403
    assert _call("dev-harness", "127.0.0.1", [("host", "127.0.0.1:8090")]) == 200
    # Tailscale Serve connects from 127.0.0.1 but adds forwarding headers: still remote
    assert _call("dev-harness", "127.0.0.1", [("host", "lucy.tail1.ts.net"), ("x-forwarded-for", "100.64.0.7")]) == 403


def test_guard_cross_site_writes():
    h = [("host", "lucy-pc:8090")]
    assert _call(STRONG, "100.64.0.7", h + [("origin", "https://evil.com")], "POST") == 403
    assert _call(STRONG, "100.64.0.7", h + [("origin", "null")], "DELETE") == 403
    assert _call(STRONG, "100.64.0.7", h + [("sec-fetch-site", "cross-site")], "PUT") == 403
    assert _call(STRONG, "100.64.0.7", h + [("sec-fetch-site", "same-site")], "POST") == 403
    assert _call(STRONG, "100.64.0.7", h + [("origin", "http://lucy-pc:8090"), ("sec-fetch-site", "same-origin")], "POST") == 200
    assert _call(STRONG, "100.64.0.7", h, "POST") == 200                       # scripts send no Origin
    assert _call(STRONG, "100.64.0.7", h + [("origin", "https://evil.com")], "GET") == 200    # reads are not writes


def test_guard_websocket():
    h = [("host", "lucy-pc:8090")]
    assert _call(STRONG, "100.64.0.7", h + [("origin", "https://evil.com")], kind="websocket") == "websocket.close"
    assert _call(STRONG, "100.64.0.7", h + [("origin", "http://lucy-pc:8090")], kind="websocket") == "websocket.accept"


def test_guard_passes_lifespan():
    seen = []

    async def app(scope, receive, send):
        seen.append(scope["type"])
    asyncio.run(ng.HostOriginGuard(app, lambda: "weak")({"type": "lifespan"}, None, None))
    assert seen == ["lifespan"]


# ------------------------------------------------------------------ session tokens
def test_session_tokens():
    t = ng.make_session_token(STRONG, days=1, now=1000)
    assert ng.check_session_token(STRONG, t, now=1001)
    assert not ng.check_session_token(STRONG, t, now=1000 + 86400 + 1)              # expired
    assert not ng.check_session_token("o" * 40, t, now=1001)                        # key changed: logged out
    assert not ng.check_session_token(STRONG, t[:-3] + "AAA", now=1001)             # tampered signature
    parts = t.split(".")
    assert not ng.check_session_token(STRONG, ".".join([parts[0], "9999999999", parts[2], parts[3]]), now=1001)
    for bad in (None, "", "x", "v1.1.2", "v3.1.2.3", "v2.abc.n.s", "v2.99999999999.n.\u00e9", "v2.99999999999..x"):
        assert not ng.check_session_token(STRONG, bad)
    assert ng.make_session_token(STRONG) != ng.make_session_token(STRONG)           # random part
    t2 = ng.make_session_token(STRONG, days=1, now=1000, sid="abc_DEF-123")
    assert ng.session_id(STRONG, t2, now=1001) == "abc_DEF-123"
    assert ng.session_id(STRONG, t2, now=1000 + 86401) is None
    with pytest.raises(ValueError):
        ng.make_session_token(STRONG, sid="a.b")


def test_session_days(monkeypatch):
    monkeypatch.delenv("LUCY_SESSION_DAYS", raising=False)
    assert ng.session_days() == 14
    monkeypatch.setenv("LUCY_SESSION_DAYS", "3")
    assert ng.session_days() == 3
    monkeypatch.setenv("LUCY_SESSION_DAYS", "0")
    assert ng.session_days() == 1
    monkeypatch.setenv("LUCY_SESSION_DAYS", "nope")
    assert ng.session_days() == 14


# ------------------------------------------------------------------ failure limiter
def test_failure_limiter():
    lim = ng.FailureLimiter(max_failures=3, window=60)
    for i in range(2):
        lim.fail("a", now=100 + i)
    assert not lim.blocked("a", now=102)
    lim.fail("a", now=102)
    assert lim.blocked("a", now=103) and not lim.blocked("b", now=103)
    assert not lim.blocked("a", now=170)                                            # old failures expire
    lim.fail("c", now=1)
    lim.reset("c")
    assert not lim._fails.get("c")


# ------------------------------------------------------------------ log scrubbing
def test_scrub_text():
    key = "k" * 40
    assert ng.scrub_text("GET /api/x?api_key=abc&y=1 HTTP/1.1", key) == "GET /api/x?api_key=***&y=1 HTTP/1.1"
    assert ng.scrub_text("GET /a?b=1&API_KEY=" + key, key) == "GET /a?b=1&API_KEY=***"
    assert ng.scrub_text(f"key {key} leaked", key) == "key *** leaked"
    assert ng.scrub_text("nothing here", key) == "nothing here"


def test_log_filter_scrubs_uvicorn_style_records():
    key = "k" * 40
    logger = logging.getLogger("lucy.test.scrub")
    logger.propagate = False
    lines = []

    class H(logging.Handler):
        def emit(self, record):
            lines.append(self.format(record))
    h = H()
    logger.addHandler(h)
    try:
        ng.install_log_scrubber(lambda: key, handlers=[h], loggers=())
        ng.install_log_scrubber(lambda: key, handlers=[h], loggers=())             # idempotent
        assert sum(isinstance(f, ng.ScrubFilter) for f in h.filters) == 1
        logger.warning('%s - "%s %s HTTP/%s" %d', "1.2.3.4", "GET", f"/api/s?api_key={key}", "1.1", 200)
    finally:
        logger.removeHandler(h)
    assert key not in lines[0] and "api_key=***" in lines[0]


def test_scrub_log_file(tmp_path):
    f = tmp_path / "lucy_core.log"
    f.write_text("a GET /x?api_key=SECRET1 b\nclean line\nkey KEYKEYKEYKEY here\n", encoding="utf-8")
    assert ng.scrub_log_file(f, "KEYKEYKEYKEY") == 2
    text = f.read_text(encoding="utf-8")
    assert "SECRET1" not in text and "KEYKEYKEYKEY" not in text and "clean line" in text
    assert ng.scrub_log_file(f, "KEYKEYKEYKEY") == 0
    assert ng.scrub_log_file(tmp_path / "missing.log") == 0


# ------------------------------------------------------------------ approval PIN
def test_pin_roundtrip(tmp_path):
    p = tmp_path / "approval_pin.json"
    assert not ng.pin_is_set(p) and not ng.check_pin("1234", p)
    ng.set_pin("4821", p)
    assert ng.pin_is_set(p)
    assert ng.check_pin("4821", p) and not ng.check_pin("4822", p) and not ng.check_pin("", p)
    stored = json.loads(p.read_text(encoding="utf-8"))                             # only a salted hash is stored
    assert set(stored) == {"algo", "iterations", "salt", "hash"}
    assert "4821" not in json.dumps({k: v for k, v in stored.items() if k not in ("salt", "hash")})
    assert all(len(stored[k]) >= 32 and set(stored[k]) <= set("0123456789abcdef") for k in ("salt", "hash"))
    with pytest.raises(ValueError):
        ng.set_pin("12", p)
    assert ng.clear_pin(p) and not ng.clear_pin(p) and not ng.pin_is_set(p)


def test_pin_file_env_and_corrupt_file(tmp_path, monkeypatch):
    p = tmp_path / "pin.json"
    monkeypatch.setenv("LUCY_PIN_FILE", str(p))
    assert ng.pin_path() == p
    p.write_text("{not json", encoding="utf-8")
    assert not ng.pin_is_set() and not ng.check_pin("1234")


def test_cli_status_and_scrub(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("LUCY_PIN_FILE", str(tmp_path / "pin.json"))
    monkeypatch.setenv("DEV_API_KEY", "dev-harness")
    assert ng.main(["status"]) == 0
    assert "WEAK" in capsys.readouterr().out
    log = tmp_path / "x.log"
    log.write_text("GET /?api_key=abc\n", encoding="utf-8")
    monkeypatch.setattr(ng, "_log_files", lambda: [log])
    assert ng.main(["scrub-logs"]) == 0
    assert "abc" not in log.read_text(encoding="utf-8")
    assert ng.main(["nonsense"]) == 2


# ------------------------------------------------------------------ server-side sessions (F4)
def test_session_store_lifecycle(tmp_path):
    st = ng.SessionStore(tmp_path / "auth.sqlite")
    a = st.create(14, ip="100.64.0.7", user_agent="Phone", now=1000)
    b = st.create(14, ip="127.0.0.1", user_agent="PC", now=1000)
    assert st.is_active(a, now=1001) and st.is_active(b, now=1001) and not st.is_active("nope", now=1001)
    assert not st.is_active(None)
    listed = st.list(now=1001)
    assert {x["user_agent"] for x in listed} == {"Phone", "PC"} and all(len(x["id"]) == 12 for x in listed)
    raw = (tmp_path / "auth.sqlite").read_bytes()
    assert a.encode() not in raw and b.encode() not in raw                          # only hashes are stored
    assert st.revoke(ng.SessionStore.short(a)) == 1
    assert not st.is_active(a, now=1002) and st.is_active(b, now=1002)              # revoke clears the cache
    assert st.revoke("not-hex") == 0 and st.revoke(ng.SessionStore.short(a)) == 0
    c = st.create(14, now=1003)
    assert st.revoke_all(except_sid=b) == 1 and st.is_active(b, now=1004) and not st.is_active(c, now=1004)
    assert st.revoke_sid(b) == 1 and not st.is_active(b, now=1005)
    assert st.list(now=1005) == []


def test_session_store_expiry_touch_and_prune(tmp_path):
    st = ng.SessionStore(tmp_path / "auth.sqlite")
    a = st.create(1, now=0)
    assert st.is_active(a, now=10) and not st.is_active(a, now=86401 + 20)     # cache lasts 10 s, then expiry wins
    st.touch(a, ip="1.2.3.4", now=50)
    assert st.list(now=60)[0]["ip"] == "1.2.3.4" and st.list(now=60)[0]["last_seen"] == 50
    st.touch(a, ip="5.6.7.8", now=60)                                              # throttled: no write
    assert st.list(now=61)[0]["ip"] == "1.2.3.4"
    assert st.prune(now=40 * 86400) == 1


def test_session_store_survives_reopen(tmp_path):
    a = ng.SessionStore(tmp_path / "auth.sqlite").create(14)
    assert ng.SessionStore(tmp_path / "auth.sqlite").is_active(a)


def test_login_form_with_origin_null_from_the_same_site_is_allowed():
    """2026-11-28: phone sign-in failed with "Cross-origin request refused": the form post came with Origin: null."""
    h = [("host", "lucy-pc:8090")]
    assert _call(STRONG, "100.64.0.7", h + [("origin", "null"), ("sec-fetch-site", "same-origin")], "POST") == 200
    assert _call(STRONG, "100.64.0.7", h + [("origin", "null")], "POST") == 403                 # no browser vouching
    assert _call(STRONG, "100.64.0.7", h + [("origin", "null"), ("sec-fetch-site", "cross-site")], "POST") == 403


def test_tailscale_serve_forwarded_host_is_accepted_only_from_this_pc():
    proxied = [("host", "127.0.0.1:8090"), ("x-forwarded-host", "lucy-pc.tail1.ts.net"),
               ("x-forwarded-for", "100.64.0.7"), ("origin", "https://lucy-pc.tail1.ts.net")]
    assert _call(STRONG, "127.0.0.1", proxied, "POST") == 200
    assert _call(STRONG, "100.64.0.7", proxied, "POST") == 403                                  # not from a local proxy
    evil = [("host", "127.0.0.1:8090"), ("x-forwarded-host", "evil.com"), ("origin", "https://evil.com")]
    assert _call(STRONG, "127.0.0.1", evil, "POST") == 403                                      # host not allowed
