"""api.py smoke test (coverage 53%): every simple GET route (no path parameters) answers without a server error
(5xx) when called with the key. Catches crashes in rarely used routes after refactors (C1). Endless streams, the
slow doctor and the admin broker are left out; a 4xx (missing query parameter, nothing configured) is fine, and so
is 503 "not running": the task and proactive systems only start with Lucy (lifespan), not in this test."""
import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402
from lucy.server import api  # noqa: E402

# /api/events is an endless stream (V7 C3): calling it here hung the whole test run (session 9, my bug)
SKIP = {"/api/doctor", "/api/health/full", "/api/safety/broker", "/logout", "/api/events"}


def _simple_get_routes():
    out = []
    for path, item in api.app.openapi()["paths"].items():
        if "get" in item and "{" not in path and "stream" not in path and path not in SKIP:
            out.append(path)
    return sorted(out)


ROUTES = _simple_get_routes()


def test_there_are_routes_to_check():
    assert len(ROUTES) >= 25, ROUTES


def test_no_endless_stream_is_called():
    """Every SSE route must be in SKIP (or have "stream" in its path): TestClient waits for it forever."""
    import pathlib
    import re
    src = pathlib.Path(__file__).resolve().parents[1] / "src" / "lucy" / "server"
    for f in src.glob("routes_*.py"):
        text = f.read_text(encoding="utf-8")
        for m in re.finditer(r'@router\.get\("([^"]+)"\)\s*\nasync def \w+\([^)]*\)[^:]*:\s*\n(?:[^\n]*\n){0,6}?[^\n]*text/event-stream', text):
            p = m.group(1)
            assert p in SKIP or "stream" in p or "{" in p or "follow" in text[m.start():m.end()], f"{f.name}: {p}"


@pytest.mark.parametrize("path", ROUTES)
def test_get_route_does_not_crash(path):
    r = TestClient(api.app, raise_server_exceptions=False).get(path, headers={"X-API-Key": api.DEV_API_KEY})
    if r.status_code == 503:
        assert "not running" in r.text, f"{path}: 503 without the usual 'not running' reason: {r.text[:300]}"
        return
    assert r.status_code < 500, f"{path}: HTTP {r.status_code}: {r.text[:300]}"


def test_moved_route_groups_are_still_registered():
    """C1 moves route groups out of api.py into routers; every one of them must still be served, with auth."""
    paths = api.app.openapi()["paths"]
    safety = {"/api/safety/status": "get", "/api/safety/approvals/{approval_id}": "post", "/api/safety/mode": "post",
              "/api/safety/seal": "post", "/api/safety/pause": "post", "/api/safety/broker": "get",
              "/api/safety/backups": "get", "/api/safety/backups/{backup_id}/restore": "post", "/api/safety/audit": "get"}
    for path, method in safety.items():
        assert path in paths and method in paths[path], path
        assert paths[path][method].get("security"), f"{path} lost its auth"
    assert "get" in paths["/api/safety/seal"]                          # GET and POST on the same path
    memory = {"/api/memory": "get", "/api/memory/all": "get", "/api/memory/{memory_id}/edit": "post",
              "/api/memory/{memory_id}/archive": "post", "/api/memory/{memory_id}/unarchive": "post",
              "/api/memory/explain": "get", "/api/memory/{memory_id}": "delete", "/api/memory/save": "post",
              "/api/search/semantic": "get"}
    for path, method in memory.items():
        assert path in paths and method in paths[path], path
        assert paths[path][method].get("security"), f"{path} lost its auth"
    assert api.MEMORY_SAVE_MAX_CHARS == 2000


def test_every_router_route_is_served():
    """C1: each server/routes_*.py router is included in the app (a forgotten include_router would drop a whole group)."""
    import importlib
    import pkgutil
    import re
    from lucy import server
    # app.openapi(), not app.routes: newer FastAPI keeps an included router's routes inside the router object
    # (2026-11-29: app.routes listed only the 5 routes still defined in api.py itself).
    served = {(p, m.upper()) for p, item in api.app.openapi()["paths"].items() for m in item}
    groups = [m.name for m in pkgutil.iter_modules(server.__path__) if m.name.startswith("routes_")]
    assert len(groups) >= 7, groups
    for name in groups:
        mod = importlib.import_module(f"lucy.server.{name}")
        for r in mod.router.routes:
            path = re.sub(r"\{(\w+):\w+\}", r"{\1}", r.path)           # OpenAPI writes {path:path} as {path}
            if not getattr(r, "methods", None):                       # WebSocket routes (V4 /avatar/ws/renderer)
                continue                                                # are not in OpenAPI; they have no methods
            for m in r.methods:
                assert (path, m) in served, f"{name}: {m} {r.path} is not served"
    for fn in ("mcp_status", "persona_status", "selfdev_decide", "server_restart", "root", "list_sessions"):
        assert callable(getattr(api, fn)), fn                      # still importable as api.<name>
