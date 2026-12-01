"""Sign-in and pages (docs/NETWORK_AND_LOGIN.md): no key in any page, local auto sign-in, /login for other
devices, ?api_key= on a page URL, cookie works for the API, logout, rate limit, cross-site writes refused."""
from pathlib import Path
from urllib.parse import urlsplit, parse_qs

import pytest

pytest.importorskip("fastapi")
from lucy.server import api, netguard  # noqa: E402
from _net_helpers import local_client, remote_client  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
KEY = api.DEV_API_KEY


@pytest.fixture(autouse=True)
def fresh_state(monkeypatch):
    monkeypatch.setattr(api, "_login_limiter", netguard.FailureLimiter(max_failures=5, window=600))
    monkeypatch.setattr(api, "LOCAL_AUTOLOGIN", True)
    monkeypatch.setattr(api._paths, "UI_DIR", ROOT / "ui")          # the real pages (other tests use a temp root)


def _sign_in(c, nxt="/"):
    return c.post("/login", data={"key": KEY, "next": nxt})


def test_test_key_is_strong():
    assert not netguard.key_is_weak(KEY)


def test_remote_browser_is_sent_to_login():
    r = remote_client(api.app).get("/memory-panel")
    assert r.status_code == 303
    loc = urlsplit(r.headers["location"])
    assert loc.path == "/login" and parse_qs(loc.query)["next"] == ["/memory-panel"]


def test_local_browser_is_signed_in_and_page_has_no_key():
    r = local_client(api.app).get("/")
    assert r.status_code == 200
    assert netguard.SESSION_COOKIE in r.cookies
    assert "httponly" in r.headers["set-cookie"].lower() and "samesite=lax" in r.headers["set-cookie"].lower()
    assert KEY not in r.text and "__API_KEY" not in r.text
    csp = r.headers["content-security-policy"]
    nonce = csp.split("'nonce-")[1].split("'")[0]
    assert r.text.count(f'nonce="{nonce}"') == 2 and "__CSP_NONCE__" not in r.text
    assert r.headers["x-content-type-options"] == "nosniff"


def test_local_auto_sign_in_can_be_switched_off(monkeypatch):
    monkeypatch.setattr(api, "LOCAL_AUTOLOGIN", False)
    assert local_client(api.app).get("/").status_code == 303


def test_proxied_request_is_not_local():
    c = local_client(api.app)
    r = c.get("/", headers={"x-forwarded-for": "100.64.0.7"})          # Tailscale Serve and other proxies
    assert r.status_code == 303


def test_login_page_and_wrong_key():
    c = remote_client(api.app)
    page = c.get("/login")
    assert page.status_code == 200 and "<form" in page.text and "<script" not in page.text.lower()
    assert "content-security-policy" in page.headers
    r = c.post("/login", data={"key": "wrong", "next": "/"})
    assert r.status_code == 401 and "not right" in r.text
    assert netguard.SESSION_COOKIE not in r.cookies


def test_login_then_pages_and_api_work_with_the_cookie():
    c = remote_client(api.app)
    r = _sign_in(c, "/health-panel")
    assert r.status_code == 303 and r.headers["location"] == "/health-panel"
    assert c.get("/health-panel").status_code == 200
    assert c.get("/login").status_code == 303                          # already signed in
    # the cookie authenticates API calls (empty fact: past auth, refused as empty, nothing written)
    assert c.post("/api/memory/save", json={"fact": ""}).status_code == 422
    assert remote_client(api.app).post("/api/memory/save", json={"fact": ""}).status_code == 401


def test_login_never_redirects_off_site():
    r = _sign_in(remote_client(api.app), "//evil.com/x")
    assert r.status_code == 303 and r.headers["location"] == "/"


def test_logout_signs_the_session_out_on_the_server():
    c = remote_client(api.app)
    _sign_in(c)
    stolen = c.cookies.get(netguard.SESSION_COOKIE)
    r = c.get("/logout")
    assert r.status_code == 303 and r.headers["location"] == "/login"
    thief = remote_client(api.app)
    thief.cookies.set(netguard.SESSION_COOKIE, stolen)
    assert thief.get("/").status_code == 303                           # a copied cookie is dead after logout


def test_key_in_url_no_longer_works():                                  # F6
    c = remote_client(api.app)
    r = c.get(f"/memory-panel?api_key={KEY}")
    assert r.status_code == 303 and r.headers["location"].startswith("/login")
    assert netguard.SESSION_COOKIE not in r.cookies
    assert c.post("/api/memory/save", params={"api_key": KEY}, json={"fact": ""}).status_code == 401
    assert c.post("/api/memory/save", headers={"X-API-Key": KEY}, json={"fact": ""}).status_code == 422


def test_sessions_list_and_sign_out_others():                           # F4
    phone, pc = remote_client(api.app), local_client(api.app)
    _sign_in(phone)
    pc.get("/")                                                         # local auto sign-in
    listed = pc.get("/api/auth/sessions").json()["sessions"]
    assert sum(s["current"] for s in listed) == 1 and len(listed) >= 2
    r = pc.post("/api/auth/sessions/revoke-others")
    assert r.status_code == 200 and r.json()["count"] >= 1
    assert phone.get("/").status_code == 303                           # the phone is signed out
    assert pc.get("/").status_code == 200                              # this browser is not
    mine = [s for s in pc.get("/api/auth/sessions").json()["sessions"] if s["current"]][0]
    assert pc.delete(f"/api/auth/sessions/{mine['id']}").status_code == 200
    assert pc.delete("/api/auth/sessions/000000000000").status_code in (401, 404)


def test_docs_routes_are_off():                                         # F3
    c = local_client(api.app)
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert c.get(path).status_code == 404, path
    assert api.app.openapi()["paths"]                                  # still available in code


def test_fast_health_needs_key_from_the_network(monkeypatch):           # F7
    assert remote_client(api.app).post("/api/health/fast").status_code == 401


def test_changed_key_logs_everyone_out(monkeypatch):
    c = remote_client(api.app)
    _sign_in(c)
    monkeypatch.setattr(api, "DEV_API_KEY", "another-strong-key-0123456789abcdef")
    assert c.get("/").status_code == 303


def test_login_rate_limit():
    c = remote_client(api.app)
    for _ in range(5):
        assert c.post("/login", data={"key": "wrong"}).status_code == 401
    r = _sign_in(c)
    assert r.status_code == 429                                        # even the right key waits


def test_cross_site_write_with_cookie_is_refused():
    c = remote_client(api.app)
    _sign_in(c)
    r = c.post("/api/memory/save", json={"fact": ""}, headers={"origin": "https://evil.example"})
    assert r.status_code == 403
    r = c.post("/api/memory/save", json={"fact": ""}, headers={"origin": "http://lucy-pc:47820"})
    assert r.status_code == 422


def test_unknown_host_is_refused():
    from fastapi.testclient import TestClient
    c = TestClient(api.app, base_url="http://evil.example", follow_redirects=False)
    assert c.get("/login").status_code == 403


def test_weak_key_serves_only_this_pc(monkeypatch):
    monkeypatch.setattr(api, "DEV_API_KEY", "dev-harness")
    assert remote_client(api.app).get("/login").status_code == 403
    assert local_client(api.app).get("/login").status_code == 200


def test_vendor_and_static_files_stay_public():
    c = remote_client(api.app)
    for path in ("/chat.js", "/chat.css", "/vendor/highlight.js", "/vendor/lucy-pcm-tap.js", "/proactive.js"):
        assert c.get(path).status_code == 200, path
