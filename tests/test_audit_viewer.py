"""Audit log viewer (plan V3 D4): /api/safety/audit filters and the hash-chain check, /api/safety/audit/export."""
import pytest


def _client():
    pytest.importorskip("fastapi")
    from lucy.server import api
    from _net_helpers import local_client
    return local_client(api.app, headers={"X-API-Key": api.DEV_API_KEY})


def test_filters_and_chain():
    from lucy import safety
    c = _client()
    layer = safety.get()
    layer.audit.write(event="viewer_test", note="purple elephant")
    layer.audit.write(tool="web_search", decision="auto", args={"query": "purple elephant"})
    r = c.get("/api/safety/audit", params={"q": "PURPLE elephant"}).json()
    assert len(r["entries"]) >= 2 and r["chain"]["ok"] is True
    only = c.get("/api/safety/audit", params={"q": "purple elephant", "event": "viewer_test"}).json()["entries"]
    assert only and all(e.get("event") == "viewer_test" for e in only)
    calls = c.get("/api/safety/audit", params={"q": "purple elephant", "event": "tool_call"}).json()["entries"]
    assert calls and all(e.get("tool") for e in calls)
    assert {"viewer_test", "tool_call"} <= set(r["events"])


def test_export_is_the_raw_file():
    from lucy import safety
    c = _client()
    safety.get().audit.write(event="export_test")
    r = c.get("/api/safety/audit/export")
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    assert r.content == safety.get().audit.path.read_bytes()
