"""X2: the real pages in a real browser (headless Chromium via Playwright): no CSP errors, no requests to other
sites, every button wired up, Settings and the signed-in devices list work, markdown is sanitized, the login page
has no scripts, the chat page fits a phone screen. Served here with the real CSP from lucy/server/pages.py and
stub API answers, so no model or FastAPI is needed. Skips when node/Playwright/Chromium are missing
(cd tests\\js && npm install && npx playwright install chromium)."""
import http.server
import json
import shutil
import subprocess
import threading
from pathlib import Path

import pytest

from lucy.server import pages

ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / "ui"
LOGIN_KEY = "browser-test-key-0123456789abcdef"
SESSIONS = {"sessions": [
    {"id": "aaaaaaaaaaaa", "created": 1, "last_seen": 1764200000, "expires": 2e9, "ip": "127.0.0.1",
     "user_agent": "Mozilla/5.0 (Windows NT 10.0) Chrome/130 Electron/33", "current": True},
    {"id": "bbbbbbbbbbbb", "created": 1, "last_seen": 1764100000, "expires": 2e9, "ip": "100.64.0.7",
     "user_agent": "Mozilla/5.0 (Linux; Android 14) Chrome/130 Mobile", "current": False}]}


# C1/C3/C4 (memory review, chat search, memory health): stub answers for the new controls
POSTED: list = []
TIMES: dict = {}                                  # V4 phase 2: when the reply's voice chunk and its face action came
CHAT_HITS = {"query": "drivers", "mode": "fts", "results": [
    {"session_id": "s1", "title": "GPU talk", "mid": 7, "role": "assistant", "date": "2026-11-30 10:00:00",
     "snippet": "the NVIDIA [[drivers]] crashed <b>again</b>"}]}
SESSION_S1 = {"title": "GPU talk", "messages": [
    {"id": 6, "role": "user", "content": "my screen froze", "timestamp": "2026-11-30 09:59:00", "attachments": []},
    {"id": 7, "role": "assistant", "content": "the NVIDIA drivers crashed again", "timestamp": "2026-11-30 10:00:00",
     "attachments": []}]}
MEM_ALL = {"active": [{"id": 5, "text": "Benny's build server is Gremlin", "category": "fact", "importance": 3,
                       "source": "agent"}], "archived": [], "vectors": {"mode": "tfidf", "have": 0, "total": 1}}
MEM_REVIEW = {"count": 1, "items": [dict(MEM_ALL["active"][0], queued="2026-11-30 10:01:00", session_id="s1",
                                         similar={"id": 2, "text": "The build box is called Gremlin", "score": 0.6})]}
MEM_HEALTH = {"total": 1, "pending_review": 1, "flagged": 0, "would_merge": 0, "would_decay": 0, "would_archive": 0,
              "stale_unused": 0, "stale_days": 90, "stale_ids": [], "tonight": []}


# D1/D3/D4 (rename/pin/import chats, tool rules, audit viewer)
SESSION_LIST = {"sessions": {
    "s1": {"title": "GPU talk", "message_count": 2, "updated_at": "2026-11-30 10:00:00", "pinned": False},
    "s2": {"title": "Pinned plans", "message_count": 4, "updated_at": "2026-11-01 10:00:00", "pinned": True}}}
TOOLS = {"rules": ["default", "auto", "ask", "deny"], "tools": [
    {"name": "run_shell_command", "label": "Run", "tier": "exec", "rule": "default", "calls": 4, "success_rate": 0.25,
     "last_error": "exit 1"},
    {"name": "web_search", "label": "Search", "tier": "network", "rule": "auto", "calls": 8, "success_rate": 1.0,
     "last_error": ""}]}
AUDIT = {"events": ["mode", "tool_call"], "chain": {"ok": True, "chained": 3, "legacy": 0},
         "entries": [{"ts": "2026-11-30 10:00:00", "tool": "web_search", "decision": "auto", "h": "x", "prev": "y"},
                     {"ts": "2026-11-30 10:01:00", "event": "mode", "mode": "ask_for_risky", "by": "user"}]}


# V4 Lucy Avatar: a stand-in renderer page (the real one needs the Cubism files) and a loud PCM chunk for lip sync
AVATAR_PAGE = (b"<!doctype html><html><body><script src='/avatar/stub.js'></script></body></html>")
AVATAR_JS = (b"window.__mouth = []; window.lucyAvatar = {mouth: function (v) { window.__mouth.push(v); },"
             b" ready: function () { return true; }};")


def _loud_pcm(ms: int = 1500) -> bytes:
    import math
    import struct
    n = int(24000 * ms / 1000)
    return b"".join(struct.pack("<h", int(12000 * math.sin(2 * math.pi * 220 * i / 24000))) for i in range(n))


def _page(name: str) -> str:
    html = (UI / name).read_text(encoding="utf-8")
    return (html.replace("__SAFE_ROOT_PLACEHOLDER__", "C:/Users/test").replace("__CSS_VERSION__", "1")
            .replace("__JS_VERSION__", "1"))


class _Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, body: bytes, ctype: str, status: int = 200, csp: bool = False):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        if csp:
            nonce = pages.new_nonce()
            body = pages.fill_nonce(body.decode("utf-8"), nonce).encode("utf-8")
            for k, v in pages.security_headers(nonce).items():
                self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.split("?")[0]
        html = {"/": "chat.html", "/health-panel": "health.html", "/memory-panel": "memory.html"}
        if path in html:
            return self._send(_page(html[path]).encode(), "text/html; charset=utf-8", csp=True)
        if path == "/login":
            return self._send(pages.login_page("/").encode(), "text/html; charset=utf-8", csp=True)
        static = {"/chat.js": (UI / "chat.js", "application/javascript"), "/chat.css": (UI / "chat.css", "text/css"),
                  "/proactive.js": (ROOT / "src" / "lucy" / "proactive" / "client.js", "application/javascript")}
        if path in static:
            return self._send(static[path][0].read_bytes(), static[path][1])
        if path == "/vendor/fonts/fonts.css":
            return self._send(b"/* none */", "text/css")
        if path.startswith("/vendor/") and (UI / "vendor" / Path(path).name).is_file():
            return self._send((UI / "vendor" / Path(path).name).read_bytes(), "application/javascript")
        if path == "/api/doctor":
            return self._send(json.dumps({"checks": [
                {"name": "API key", "status": "PASS", "detail": "strong (not shown)", "hint": ""},
                {"name": "Backups", "status": "WARN", "detail": "no backups", "hint": "see docs/BACKUP.md"}]}).encode(),
                "application/json")
        if path == "/api/usage":
            return self._send(json.dumps({"calls": 12, "success_rate": 0.75, "tools": [
                {"tool": "web_search", "calls": 8, "ok": 8, "failed": 0, "avg_ms": 900, "success_rate": 1.0, "last_error": ""},
                {"tool": "run_shell_command", "calls": 4, "ok": 1, "failed": 3, "avg_ms": 2100, "success_rate": 0.25,
                 "last_error": "Command failed: exit 1"}]}).encode(), "application/json")
        if path == "/api/llm/stats":
            return self._send(json.dumps({"calls": 5, "cache_hit_rate": 0.9, "recent_cache_hit_rate": 0.2,
                                          "gen_tokens_per_s": 31.5, "prompt_ms_avg": 400,
                                          "warning": "prompt cache hit rate is only 20%"}).encode(), "application/json")
        if path == "/api/disk":
            return self._send(json.dumps({"disk": {"total_bytes": 5e7, "logs_bytes": 1e6, "folders": [
                {"name": "data", "bytes": 4e7}], "biggest": []}, "databases": [
                {"name": "sessions.sqlite", "integrity": "ok", "bytes": 1e6}]}).encode(), "application/json")
        if path == "/api/auth/sessions":
            return self._send(json.dumps(SESSIONS).encode(), "application/json")
        stubs = {"/api/projects/p1/changes": {"repo": True, "clean": False, "branch": "main",
                                              "files": [{"status": "M", "path": "app.py"}], "untracked": ["new.txt"],
                                              "review_message": "Please review my uncommitted changes ..."},
                 "/api/sessions": SESSION_LIST, "/api/safety/tools": TOOLS, "/api/safety/audit": AUDIT,
                 "/api/search/chats": CHAT_HITS, "/api/sessions/s1": SESSION_S1, "/api/memory/all": MEM_ALL,
                 "/api/memory/review": MEM_REVIEW, "/api/memory/health": MEM_HEALTH}
        if path == "/avatar/":
            return self._send(AVATAR_PAGE, "text/html; charset=utf-8")
        if path == "/avatar/stub.js":
            return self._send(AVATAR_JS, "application/javascript")
        if path.startswith("/api/file/") and path.endswith(".pcm"):         # V4 phase 2: a reply's voice chunk
            import time as _t
            TIMES.setdefault("pcm", _t.monotonic())
            return self._send(_loud_pcm(800), "application/octet-stream")
        if path == "/test/loud.pcm":
            return self._send(_loud_pcm(), "application/octet-stream")
        if path in stubs and self.command == "GET":
            return self._send(json.dumps(stubs[path]).encode(), "application/json")
        if path.startswith("/api/"):
            return self._send(b"{}", "application/json")
        return self._send(b"", "text/plain", 404)

    def do_POST(self):
        if self.path.split("?")[0] == "/login":                                # the REAL origin rule from netguard
            from urllib.parse import parse_qs
            from lucy.server.netguard import HostOriginGuard
            n = int(self.headers.get("Content-Length") or 0)
            form = parse_qs(self.rfile.read(n).decode("utf-8"))
            hdrs = {k.lower(): v for k, v in self.headers.items()}
            origin = hdrs.get("origin")
            if origin is not None and not HostOriginGuard._origin_ok(origin, hdrs.get("host", ""),
                                                                     hdrs.get("sec-fetch-site"), hdrs,
                                                                     {"client": self.client_address}):
                return self._send(b"Cross-origin request refused.", "text/plain", 403)
            if form.get("key", [""])[0] != LOGIN_KEY:
                return self._send(b"wrong key", "text/plain", 401)
            self.send_response(303)
            self.send_header("Location", form.get("next", ["/"])[0])
            self.send_header("Set-Cookie", "lucy_session=test; Path=/; HttpOnly; SameSite=Lax")
            self.end_headers()
            return
        if self.path.split("?")[0] == "/api/safety/approvals/test-pin":       # PIN flow (lucyPrompt + fetchWithPin)
            if self.headers.get("X-Approval-Pin") == "4821":
                return self._send(b'{"status": "ok"}', "application/json")
            return self._send(b'{"detail": "pin_required"}', "application/json", 403)
        if self.path.split("?")[0] == "/api/avatar/act":
            n = int(self.headers.get("Content-Length") or 0)
            act = json.loads(self.rfile.read(n) or b"{}")
            POSTED.append(("/api/avatar/act", act))
            if act.get("emotion") == "joy":
                import time as _t
                TIMES.setdefault("joy", _t.monotonic())
            return self._send(b'{"ok": true}', "application/json")
        if self.path.split("?")[0] == "/api/chat":                             # a reply with a face tag and a voice chunk
            n = int(self.headers.get("Content-Length") or 0)
            self.rfile.read(n)
            events = [{"content": "That is wonderful! "}, {"avatar_act": {"emotion": "joy", "seconds": 6}},
                      {"media": "C:/Users/test/.hermes/cache/audio/stream/pcm_0001.pcm"}, {"content": "Well done."}]
            body = "".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n"
            return self._send(body.encode(), "text/event-stream")
        if self.path.split("?")[0] in ("/api/avatar/start", "/api/avatar/stop", "/api/voice/start", "/api/voice/stop"):
            POSTED.append((self.path.split("?")[0], {}))
            running = self.path.endswith("/start")
            return self._send(json.dumps({"running": running}).encode(), "application/json")
        if self.path.split("?")[0] == "/api/tts/hush":                        # E1 barge-in
            POSTED.append(("/api/tts/hush", {}))
            return self._send(b'{"ok": true, "seq": 1}', "application/json")
        if self.path.split("?")[0] in ("/api/sessions/import", "/api/safety/tools"):
            n = int(self.headers.get("Content-Length") or 0)
            POSTED.append((self.path, json.loads(self.rfile.read(n) or b"{}")))
            if self.path == "/api/sessions/import":
                return self._send(b'{"session_id": "s1", "title": "GPU talk (imported)", "count": 2}', "application/json")
            return self._send(b'{"ok": true}', "application/json")
        if self.path.startswith("/api/memory/") and self.path.endswith("/review"):
            n = int(self.headers.get("Content-Length") or 0)
            POSTED.append((self.path, json.loads(self.rfile.read(n) or b"{}")))
            return self._send(b'{"status": "ok"}', "application/json")
        return self.do_GET()

    def do_DELETE(self):
        POSTED.append(("DELETE " + self.path.split("?")[0], {}))
        return self.do_GET()

    def do_PATCH(self):
        n = int(self.headers.get("Content-Length") or 0)
        POSTED.append(("PATCH " + self.path, json.loads(self.rfile.read(n) or b"{}")))
        return self._send(b'{"ok": true}', "application/json")


def test_pages_in_a_real_browser():
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        r = subprocess.run([node, str(ROOT / "tests" / "js" / "ui_browser.test.js"),
                            f"http://127.0.0.1:{srv.server_address[1]}"],
                           capture_output=True, text=True, timeout=180, cwd=str(ROOT / "tests" / "js"))
    finally:
        srv.shutdown()
    if r.returncode == 3:
        pytest.skip(r.stdout.strip())
    assert r.returncode == 0, r.stdout + r.stderr
    assert ("/api/memory/5/review", {"action": "accept"}) in POSTED, POSTED          # the Review tab's Keep button
    assert ("PATCH /api/sessions/s1", {"title": "GPU drivers"}) in POSTED, POSTED     # Rename
    assert ("PATCH /api/sessions/s1", {"pinned": True}) in POSTED, POSTED             # Pin to top
    assert ("/api/safety/tools", {"tool": "run_shell_command", "rule": "ask"}) in POSTED, POSTED
    assert any(p == "/api/sessions/import" and b.get("messages") for p, b in POSTED), POSTED
    assert ("/api/tts/hush", {}) in POSTED, POSTED                                    # pressing the mic hushed her
    acts = [b for p, b in POSTED if p == "/api/avatar/act"]
    assert {"emotion": "thinking", "seconds": 20, "intensity": 0.7} in acts, acts     # while she works
    assert {"emotion": "joy", "seconds": 6} in acts, acts                             # the reply's tag, with its audio
    assert acts.index({"emotion": "joy", "seconds": 6}) > acts.index({"emotion": "thinking", "seconds": 20, "intensity": 0.7})
    assert any(b.get("emotion") in ("shy", "surprised") for b in acts), acts           # her own click reaction
    temp = [p for p, _ in POSTED if p.startswith("DELETE /api/sessions/avatar-tmp-")]
    assert temp, POSTED                                       # the mini chat's temporary session is deleted on close
    order = [p for p, _ in POSTED if p.startswith(("/api/avatar/start", "/api/avatar/stop", "/api/voice/"))]
    for want in ("/api/avatar/start", "/api/voice/start", "/api/avatar/stop", "/api/voice/stop"):
        assert want in order, order                                                  # Video turns voice on and off
    assert order.index("/api/avatar/stop") > order.index("/api/avatar/start")
