"""V8 phase N4: the code viewer: Code / Preview tabs, Download and Expand on every code block, and the sandboxed preview of generated pages.

What runs here: the in-memory store, the routes (auth, limits, the exact sandbox headers), the rule that nothing reaches the disk, the page's own
code in a DOM (node + jsdom: tests/js/code_viewer.test.js).
What could not be run here: a real browser (whether the sandboxed frame really runs a generated page's scripts, how big pages look, the phone layout).
"""
import ast
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from lucy import preview_store as PS

ROOT = Path(__file__).resolve().parents[1]
PAGE = "<!doctype html><html><head><title>Hello</title></head><body><script>document.title='x'</script><h1>Hi</h1></body></html>"


# ------------------------------------------------------------------------------------------ the store
def test_put_get_round_trip_returns_the_exact_bytes():
    s = PS.PreviewStore()
    pid = s.put(PAGE)
    assert s.get(pid) == PAGE.encode("utf-8") and len(s) == 1
    assert s.get("nope") is None and s.get(None) is None and s.get(5) is None


def test_ids_are_long_random_and_url_safe():
    s = PS.PreviewStore()
    ids = {s.put("<p>x</p>") for _ in range(20)}
    assert len(ids) == 20 and all(re.fullmatch(r"[A-Za-z0-9_-]{24}", i) for i in ids)


@pytest.mark.parametrize("bad", [None, "", "   \n", 5, ["<p>"], {"html": "x"}])
def test_empty_and_wrong_types_are_refused(bad):
    with pytest.raises(PS.BadPreview):
        PS.PreviewStore().put(bad)


def test_a_huge_page_is_refused():
    with pytest.raises(PS.BadPreview, match="too big"):
        PS.PreviewStore().put("x" * (PS.MAX_BYTES + 1))
    PS.PreviewStore().put("x" * PS.MAX_BYTES)                      # exactly the limit is fine
    with pytest.raises(PS.BadPreview, match="too big"):
        PS.PreviewStore().put("\u00e9" * (PS.MAX_BYTES // 2 + 1))  # the limit counts bytes, not characters


def test_items_expire_and_the_newest_few_are_kept():
    t = [0.0]
    s = PS.PreviewStore(max_items=3, ttl=100, clock=lambda: t[0])
    a = s.put("a")
    t[0] = 50
    b = s.put("b")
    t[0] = 101
    assert s.get(a) is None and s.get(b) == b"b"                   # a expired, b did not
    c, d, e = s.put("c"), s.put("d"), s.put("e")
    assert s.get(b) is None and [s.get(x) for x in (c, d, e)] == [b"c", b"d", b"e"] and len(s) == 3   # the oldest was dropped


def test_clear_forgets_everything():
    s = PS.PreviewStore()
    pid = s.put("<p>x</p>")
    s.clear()
    assert s.get(pid) is None and len(s) == 0


def test_the_store_and_route_modules_can_not_write_anywhere():
    allowed = {"lucy/preview_store.py": {"__future__", "secrets", "threading", "time", "collections"},
               "lucy/server/routes_preview.py": {"re", "fastapi", "lucy", "lucy.server"}}
    forbidden = {"write_bytes", "write_text", "open", "sqlite3", "tempfile", "shutil", "Path", "pickle", "RUNTIME", "dump", "dumps", "_library", "ingest_bytes"}
    for rel, ok in allowed.items():
        tree = ast.parse((ROOT / "src" / rel).read_text(encoding="utf-8"))
        imported = set()
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                imported |= {a.name for a in n.names}
            elif isinstance(n, ast.ImportFrom):
                imported.add(n.module or "")
        assert {i for i in imported if not any(i == o or i.startswith(o + ".") for o in ok)} == set(), (rel, imported)
        names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} | {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
        assert not (names & forbidden), (rel, names & forbidden)


# ------------------------------------------------------------------------------------------ the routes
@pytest.fixture
def client(tmp_path, monkeypatch):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from lucy import paths
    from lucy.server import api
    monkeypatch.setattr(paths, "RUNTIME", tmp_path)
    PS.default.clear()
    c = TestClient(api.app)
    c.api, c.tmp = api, tmp_path
    yield c
    PS.default.clear()


def H(c):
    return {"X-API-Key": c.api.DEV_API_KEY}


def test_both_routes_need_the_key(client):
    assert client.post("/api/preview", json={"html": PAGE}).status_code == 401
    assert client.post("/api/preview", json={"html": PAGE}, headers={"X-API-Key": "wrong"}).status_code == 401
    pid = client.post("/api/preview", json={"html": PAGE}, headers=H(client)).json()["id"]
    assert client.get(f"/preview/{pid}").status_code == 401                          # a guessed or leaked address alone is not enough
    assert client.get(f"/preview/{pid}", headers={"X-API-Key": "wrong"}).status_code == 401
    assert client.get("/preview/anything").status_code == 401


def test_create_then_show_serves_the_page_unchanged(client):
    r = client.post("/api/preview", json={"html": PAGE}, headers=H(client))
    j = r.json()
    assert r.status_code == 200 and j["url"] == f"/preview/{j['id']}" and j["expires_in"] == PS.TTL_SECONDS
    g = client.get(j["url"], headers=H(client))
    assert g.status_code == 200 and g.content == PAGE.encode("utf-8") and g.headers["content-type"].startswith("text/html")
    assert "charset=utf-8" in g.headers["content-type"].lower()


def test_the_sandbox_headers_are_exactly_these(client):
    pid = client.post("/api/preview", json={"html": PAGE}, headers=H(client)).json()["id"]
    h = client.get(f"/preview/{pid}", headers=H(client)).headers
    csp = h["content-security-policy"]
    d = {p.split(" ", 1)[0]: (p.split(" ", 1)[1] if " " in p else "") for p in csp.split("; ")}
    assert set(d["sandbox"].split()) == {"allow-scripts", "allow-forms", "allow-modals"}
    for never in ("allow-same-origin", "allow-popups", "allow-top-navigation", "allow-downloads", "allow-popups-to-escape-sandbox"):
        assert never not in csp, never                                              # the page keeps an opaque origin and can not leave
    assert d["connect-src"] == "'none'" and d["frame-src"] == "'none'" and d["object-src"] == "'none'" and d["form-action"] == "'none'" and d["base-uri"] == "'none'"
    assert d["default-src"] == "'none'" and d["frame-ancestors"] == "'self'"
    assert "'self'" not in d["script-src"] and "'self'" not in d["img-src"]           # not even Lucy's own files
    assert d["script-src"].split()[0:2] == ["'unsafe-inline'", "'unsafe-eval'"] and set(re.findall(r"https://[\w.-]+", d["script-src"])) == {
        "https://cdnjs.cloudflare.com", "https://cdn.jsdelivr.net", "https://unpkg.com", "https://cdn.tailwindcss.com"}
    assert "http:" not in csp and "*" not in csp
    assert h["x-frame-options"] == "SAMEORIGIN" and h["x-content-type-options"] == "nosniff" and h["referrer-policy"] == "no-referrer" and "no-store" in h["cache-control"]


def test_an_unknown_expired_or_odd_address_is_a_plain_404(client):
    for pid in ("x" * 24, "short", "a" * 70):                                       # reach the route: a plain sentence, no sandbox headers
        r = client.get(f"/preview/{pid}", headers=H(client))
        assert r.status_code == 404 and "Press Preview again" in r.text and "content-security-policy" not in {k.lower() for k in r.headers}
    for pid in ("..%2f..%2fetc", "<script>", "%00", "a/b"):                         # never reach the route at all
        assert client.get(f"/preview/{pid}", headers=H(client)).status_code == 404


@pytest.mark.parametrize("body", [{}, {"html": ""}, {"html": "   "}, {"html": 5}, {"html": None}, [1], "x"])
def test_bad_bodies_are_refused(client, body):
    assert client.post("/api/preview", json=body, headers=H(client)).status_code == 422
    assert client.post("/api/preview", content=b"not json", headers={**H(client), "Content-Type": "application/json"}).status_code == 422
    assert len(PS.default) == 0


def test_a_huge_page_is_refused_by_the_route(client):
    r = client.post("/api/preview", json={"html": "x" * (PS.MAX_BYTES + 10)}, headers=H(client))
    assert r.status_code == 413 and "too big" in r.json()["detail"]
    r = client.post("/api/preview", content=b"x" * (PS.MAX_BYTES * 2 + 5000), headers={**H(client), "Content-Type": "application/json"})
    assert r.status_code == 413
    assert len(PS.default) == 0


def test_a_page_with_nasty_content_is_served_as_is_with_the_sandbox_not_cleaned(client):
    nasty = "<script>parent.document.cookie; fetch('/api/health'); top.location='http://evil'</script><img src=x onerror=alert(1)>"
    pid = client.post("/api/preview", json={"html": nasty}, headers=H(client)).json()["id"]
    g = client.get(f"/preview/{pid}", headers=H(client))
    assert g.content == nasty.encode() and "sandbox" in g.headers["content-security-policy"]       # the sandbox is the protection, not editing the code


def test_nothing_is_written_to_disk_by_the_routes(client):
    client.post("/api/preview", json={"html": PAGE}, headers=H(client))
    assert list(client.tmp.rglob("*")) == []


# ------------------------------------------------------------------------------------------ the page
def _js():
    return (ROOT / "ui" / "chat.js").read_text(encoding="utf-8")


def test_the_page_code_matches_the_server_rules():
    js = _js()
    block = js[js.index("// ---- Code viewer (V8 N4)"):js.index("// Cards live in the message's file group")]
    assert "const SANDBOX = 'allow-scripts allow-forms allow-modals';" in block
    assert block.index("frame.setAttribute('sandbox', SANDBOX)") < block.index("frame.src = url")          # sandboxed before it starts
    assert "const URL_OK = /^\\/preview\\/[A-Za-z0-9_-]{16,64}$/;" in block                                     # only a Lucy preview address is opened
    assert "fetch('/api/preview'" in block and block.count("fetch(") == 1
    assert "api_key" not in block and "X-API-Key" not in block
    assert PS_ID_OK()


def PS_ID_OK():
    from lucy.server import routes_preview
    return routes_preview._ID.pattern == r"^[A-Za-z0-9_-]{16,64}$"


def test_every_code_block_gets_the_viewer_and_the_tray_of_buttons_is_styled():
    js, css = _js(), (ROOT / "ui" / "chat.css").read_text(encoding="utf-8")
    fn = js[js.index("function enhanceCodeBlocks(root) {"):js.index("// Cards live in the message's file group")]
    for label in ("'Copy'", "'Download'", "'Expand'", "'Code'", "'Preview'"):
        assert label in fn or label in js[js.index("const CodeView"):js.index("function enhanceCodeBlocks")], label
    assert "CodeView.download(text, fence)" in fn and "CodeView.open(text, fence, big, view)" in fn and "if (kind !== 'code')" in fn
    assert js.count("enhanceCodeBlocks(") >= 4                                   # still run when a reply finishes, is stopped, or is loaded from history
    for sel in (".code-tabs", ".code-actions", ".code-preview-frame", ".code-viewer-overlay", ".code-viewer-head", ".code-viewer-body"):
        assert sel in css, sel
    assert ".code-preview[hidden] { display: none !important; }" in css          # the hidden pane must stay hidden whatever else sets display
    assert "calc(92vh / var(--ui-zoom, 1))" in css and "calc(100dvh / var(--ui-zoom, 1))" in css      # fits when the page is zoomed


def test_the_preview_frame_is_allowed_by_the_pages_own_policy():
    src = (ROOT / "src" / "lucy" / "server" / "pages.py").read_text(encoding="utf-8")
    assert "frame-src 'self' blob:" in src and "img-src 'self' data: blob:" in src       # the frame is same-origin; the SVG preview is a blob image


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_the_code_viewer_in_a_dom():
    r = subprocess.run(["node", str(ROOT / "tests" / "js" / "code_viewer.test.js")], capture_output=True, text=True, timeout=120)
    if r.returncode == 3:
        pytest.skip("jsdom is not installed (cd tests/js && npm install)")
    assert r.returncode == 0, r.stdout + r.stderr
