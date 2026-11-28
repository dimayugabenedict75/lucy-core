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
        return self.do_GET()

    do_DELETE = do_GET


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
