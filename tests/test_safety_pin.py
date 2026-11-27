"""Optional approval PIN (python -m lucy.server.netguard set-pin): approve/always, safety mode, resume after pause,
seal and backup restore need the X-Approval-Pin header once a PIN is set. Deny and pause never do."""
import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402
from lucy.server import api, netguard  # noqa: E402
from _safety_helpers import Env  # noqa: E402

PIN = "4821"


@pytest.fixture
def world(monkeypatch, tmp_path):
    env = Env(monkeypatch=monkeypatch)
    monkeypatch.setenv("LUCY_PIN_FILE", str(tmp_path / "approval_pin.json"))
    monkeypatch.setattr(api, "_pin_limiter", netguard.FailureLimiter(max_failures=5, window=300))
    yield env, TestClient(api.app), {"X-API-Key": api.DEV_API_KEY}
    env.close()


def _approve(c, h, decision="approve", pin=None):
    hh = dict(h, **({netguard.PIN_HEADER: pin} if pin else {}))
    return c.post("/api/safety/approvals/nope", json={"decision": decision}, headers=hh)


def test_without_a_pin_nothing_changes(world):
    _, c, h = world
    assert _approve(c, h).status_code in (400, 404)                     # straight to "no such approval"
    assert c.get("/api/safety/status", headers=h).json()["pin_required"] is False


def test_pin_required_and_checked(world):
    _, c, h = world
    netguard.set_pin(PIN)
    assert c.get("/api/safety/status", headers=h).json()["pin_required"] is True
    r = _approve(c, h)
    assert r.status_code == 403 and r.json()["detail"] == "pin_required"
    r = _approve(c, h, pin="0000")
    assert r.status_code == 403 and r.json()["detail"] == "pin_wrong"
    assert _approve(c, h, pin=PIN).status_code in (400, 404)            # PIN ok: on to the (missing) approval
    assert _approve(c, h, "always").status_code == 403
    assert _approve(c, h, "deny").status_code in (400, 404)             # saying no never needs the PIN


def test_other_sensitive_routes_need_the_pin(world):
    _, c, h = world
    netguard.set_pin(PIN)
    for method, url, body in (("POST", "/api/safety/mode", {"mode": "auto"}),
                              ("POST", "/api/safety/pause", {"paused": False}),
                              ("POST", "/api/safety/seal", {"confirm": "SEAL"}),
                              ("POST", "/api/safety/backups/x/restore", None)):
        r = c.request(method, url, json=body, headers=h)
        assert r.status_code == 403 and r.json()["detail"] == "pin_required", url


def test_wrong_pins_are_rate_limited(world):
    _, c, h = world
    netguard.set_pin(PIN)
    for _ in range(5):
        assert _approve(c, h, pin="0000").status_code == 403
    assert _approve(c, h, pin=PIN).status_code == 429
