"""Every HTTP route needs the API key unless it is listed in PUBLIC with a reason.

verify_api_key declares the X-API-Key header and ?api_key= query as OpenAPI security schemes, so any
route that depends on it (directly or through its router) shows `security` in app.openapi().
A new route without auth makes this test fail until it gets Depends(verify_api_key) or a PUBLIC entry.
"""
import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402
from lucy.server import api  # noqa: E402

PUBLIC = {
    ("GET", "/"): "chat page; its own gate: session cookie, local auto sign-in, or redirect to /login",
    ("GET", "/health-panel"): "health page, same gate as /",
    ("GET", "/memory-panel"): "memory page, same gate as /",
    ("GET", "/login"): "sign-in form",
    ("POST", "/login"): "sign-in (checks the key itself, rate limited)",
    ("GET", "/logout"): "clears the session cookie",
    ("GET", "/chat.css"): "static asset",
    ("GET", "/themes.css"): "static asset (V5 D themes)",
    ("GET", "/chat.js"): "static asset, contains no secrets",
    ("GET", "/vendor/{name}"): "vendored libraries (DOMPurify, marked), fixed allowlist",
    ("GET", "/vendor/fonts/{name}"): "vendored fonts (F2), *.woff2 names and fonts.css only",
    ("GET", "/assets/logo/{name}"): "logo image",
    ("GET", "/proactive.js"): "proactive client script, contains no secrets",
    ("GET", "/api/health"): "liveness check for launchers",
    ("POST", "/api/health/fast"): "F7: free from this PC (launchers); from the network the handler itself needs the key",
}

METHODS = {"get", "post", "put", "patch", "delete"}


def _operations():
    for path, item in api.app.openapi()["paths"].items():
        for method, op in item.items():
            if method in METHODS:
                yield method.upper(), path, op


def test_every_route_requires_the_key_or_is_listed_public():
    missing = [f"{m} {p}" for m, p, op in _operations() if not op.get("security") and (m, p) not in PUBLIC]
    assert not missing, "routes without auth (add Depends(verify_api_key) or a PUBLIC entry):\n" + "\n".join(missing)


def test_public_list_has_no_stale_entries():
    present = {(m, p) for m, p, _ in _operations()}
    stale = [f"{m} {p}" for (m, p) in PUBLIC if (m, p) not in present]
    assert not stale, "PUBLIC lists routes that no longer exist: " + ", ".join(stale)


def test_public_routes_really_have_no_auth_scheme():
    for m, p, op in _operations():
        if (m, p) in PUBLIC:
            assert not op.get("security"), f"{m} {p} has auth now; remove it from PUBLIC"


def test_a_protected_route_rejects_missing_and_wrong_keys():
    c = TestClient(api.app)
    url = "/api/memory/save"                                    # empty fact: even a broken auth check writes nothing
    assert c.post(url, json={"fact": ""}).status_code == 401
    assert c.post(url, json={"fact": ""}, headers={"X-API-Key": "wrong"}).status_code == 401
    assert c.post(url, json={"fact": ""}, params={"api_key": "wrong"}).status_code == 401
    # a non-ASCII key used to raise TypeError in compare_digest (a 500); now it is a plain 401
    assert c.post(url, json={"fact": ""}, headers={"X-API-Key": "w\u00e9rong".encode()}).status_code == 401
    assert c.post(url, json={"fact": ""}, headers={"X-API-Key": api.DEV_API_KEY}).status_code == 422   # past auth
