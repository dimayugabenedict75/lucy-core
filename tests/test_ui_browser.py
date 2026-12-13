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
import time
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
LLM_STATUS: dict = {"active": "lucy-4b", "phase": "idle", "message": "Lucy 4B ready", "sleeping": False,
                    "temperature": 0.5, "reasoning": False, "kv_cache": "q8_0", "flash_attn": "off", "mode": "lazy",
                    "models": [{"id": "lucy-4b", "label": "Lucy 4B", "ready": True, "port": 47822, "temperature": 0.5},
                               {"id": "lucy-12b", "label": "Lucy 12B", "ready": False, "port": 47821, "temperature": 0.7}]}
PRELOAD_LOOK: dict = {"name": None}
AWARE: dict = {"enabled": True, "titles": True, "paused_until": 0, "screen": "ask", "side": {"app": "", "category": ""}, "private": [], "private_default": ["keepass", "bank"],
               "categories": {}, "now": {"app": "Code.exe", "category": "coding", "state": "flow", "idle_s": 2}}   # V6 E                # V6 D1: what /api/avatar/look-preload answers (switched by the test)
TIMES: dict = {}                                  # V4 phase 2: when the reply's voice chunk and its face action came
CHAT_HITS = {"query": "drivers", "mode": "fts", "results": [
    {"session_id": "s1", "title": "GPU talk", "mid": 7, "role": "assistant", "date": "2026-11-30 10:00:00",
     "snippet": "the NVIDIA [[drivers]] crashed <b>again</b>"}]}
SYNC_EVENTS: list = []                         # V7 C3: what the stub /api/events sends
SESSION_S1 = {"title": "GPU talk", "messages": [
    {"id": 6, "role": "user", "content": "my screen froze", "timestamp": "2026-11-30 09:59:00", "attachments": []},
    {"id": 7, "role": "assistant", "content": "the NVIDIA drivers crashed again", "timestamp": "2026-11-30 10:00:00",
     "attachments": []}],
    # V7 A: compacted before message 6; the summary carries a hostile tag (must be sanitized)
    "compactions": [{"at_rid": 6, "messages": 12, "mechanical": False, "created_at": "2026-11-30 09:59:00",
                     "summary": "- The user picked port 47820.\n- <img src=x onerror=alert(1)> stays text"}]}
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
AVATAR_JS = (b"window.__mouth = []; window.__rows = []; window.lucyAvatar = {mouth: function (v) { window.__mouth.push(v); },"
             b" ready: function () { return true; },"
             # V5 C round 4: a fake renderer scan: "... Type" settings swap items (none / 10 / 20, two meshes per
             # item), everything else only bends; no values are passed any more (the renderer finds the variants)
             b" wardrobeRow: function (a) { window.__rows.push(a); if (a.values || !/Type/.test(a.param)) return {ok: true, swaps: false};"
             b"   var pic = 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==';"
             b"   return {ok: true, swaps: true, meshes: [a.param + '_m1', a.param + '_m2'],"
             b"   options: [{value: 0, empty: true}, {value: 10, thumb: pic}, {value: 20, thumb: pic}]}; },"
             b" partMeshIds: function (p) { return []; },"
             # V6 D1/D0: the hand-over of her look, what she wears, the renderer's own timeline
             b" preload: function (look) { window.__preloaded = look; },"
             b" status: function () { return {loaded: true, look: window.__preloaded ? window.__preloaded.name : null}; },"
             b" timeline: function () { return {renderer_boot: Date.now() - 300, first_frame: Date.now() - 100}; }};")


TINY_PNG = ("data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")
WARDROBE = {}
UI_SETTINGS = {"theme": "circuit"}                  # V5 D: what Lucy keeps for every device                                       # V5 C round 3: rows the page sent (param -> {meshes, options})


def _look_options() -> dict:
    """V5 C: the customiser's options for the stub, from the real classifier on the trimmed 2wintails cdi3, plus the
    wardrobe rows the page made (item cards + colour targets), like routes_avatar does."""
    from lucy import avatar_look as L
    from lucy import avatar_wardrobe as W
    cdi = L.read_cdi3(ROOT / "tests" / "fixtures" / "avatar_2wintails.cdi3.json")
    bridge = []
    for c in cdi:
        n = c["name"].lower()
        rng = (0, 5, 0) if "type" in n else (0, 1, 0.5) if any(w in n for w in ("hue", "saturation", "brightness")) else (-1, 1, 0)
        bridge.append({"id": c["id"], "min": rng[0], "max": rng[1], "default": rng[2], "value": rng[2]})
    fix = ROOT / "tests" / "fixtures" / "avatar_2wintails.cdi3.json"
    opts = L.options(cdi, bridge)
    scan = done = 0
    for sec in opts["sections"]:                       # the same rules as routes_avatar.look_options (round 4)
        for g in sec["groups"]:
            for c in g["controls"]:
                if not W.scannable(c):
                    continue
                scan += 1
                c["scan"] = True
                c["item"] = W.item_name(c["name"])
                row = WARDROBE.get(c["id"])
                if row is None:
                    continue
                done += 1
                if row["swaps"] and len(row["options"]) >= 2 and not W.HIDE_SETTING.search(c["name"]):
                    c["meshes"] = row["meshes"]
                    c["options"] = [{"value": o["value"], "empty": bool(o.get("empty")),
                                     "picture": "/api/avatar/wardrobe/picture/x.png" if o.get("thumb") else None}
                                    for o in row["options"]]
    return {"model": "2wintails", "tints": {}, "skin_parts": W.skin_parts(L.read_parts(fix)),
            "wardrobe": {"scan": scan, "done": done, "ready": scan > 0 and done >= scan}, **opts}


LOOKS = {"looks": [{"name": "Rebel", "model": "2wintails", "count": 3, "updated": ""}], "defaults": {},
         "chat_models": [{"id": "lucy-4b", "label": "Lucy 4B"}, {"id": "lucy-12b", "label": "Lucy 12B"}],
         "active_chat_model": "lucy-4b", "current": None}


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
        if path == "/api/events":                     # V7 C3: a stub event stream; "sync me" in a chat pushes one
            import time as _t
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            try:
                self.wfile.write(b"retry: 1000\n\n: hello\n\n")
                self.wfile.flush()
                sent, t0 = 0, _t.monotonic()
                while _t.monotonic() - t0 < 6:
                    while sent < len(SYNC_EVENTS):
                        self.wfile.write(f"id: t-{sent + 1}\ndata: {json.dumps(SYNC_EVENTS[sent])}\n\n".encode())
                        self.wfile.flush()
                        sent += 1
                    _t.sleep(0.1)
            except (BrokenPipeError, ConnectionResetError):
                pass
            return
        if path == "/api/sessions/s1" and SYNC_EVENTS:                  # the message added on the other screen
            extra = {"id": 8, "role": "user", "content": "sent from the phone", "timestamp": "2026-11-30 10:01:00",
                     "attachments": []}
            return self._send(json.dumps(dict(SESSION_S1, messages=SESSION_S1["messages"] + [extra])).encode(),
                              "application/json")
        html = {"/": "chat.html", "/health-panel": "health.html", "/memory-panel": "memory.html"}
        if path in html:
            return self._send(_page(html[path]).encode(), "text/html; charset=utf-8", csp=True)
        if path == "/login":
            return self._send(pages.login_page("/").encode(), "text/html; charset=utf-8", csp=True)
        static = {"/chat.js": (UI / "chat.js", "application/javascript"), "/chat.css": (UI / "chat.css", "text/css"),
                  "/themes.css": (UI / "themes.css", "text/css"),                                   # V5 D
                  "/proactive.js": (ROOT / "src" / "lucy" / "proactive" / "client.js", "application/javascript")}
        if path in static:
            return self._send(static[path][0].read_bytes(), static[path][1])
        if path.startswith("/assets/logo/"):                              # V6 UI: the real logo files
            f = ROOT / "assets" / "logo" / path.rsplit("/", 1)[-1]
            if f.is_file():
                return self._send(f.read_bytes(), "image/png")
        if path == "/api/proactive/awareness":                          # V6 E
            return self._send(json.dumps(AWARE).encode(), "application/json")
        if path == "/api/avatar/look-preload":
            return self._send(json.dumps(PRELOAD_LOOK).encode(), "application/json")
        if path == "/api/proactive/stream":            # V6: one greeting + one reminder for the toast-theme check
            evs = [{"id": 1, "kind": "greeting", "title": "Lucy", "text": "Evening, Benny.", "mutable": True},
                   {"id": 2, "kind": "reminder", "title": "Reminder", "text": "21:00 Take your meds"}]
            body = "retry: 600000\n" + "".join(f"id: {e['id']}\ndata: {json.dumps(e)}\n\n" for e in evs)
            return self._send(body.encode(), "text/event-stream")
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
        if path == "/api/avatar/look/options":                             # V5 C: rebuilt on each request
            return self._send(json.dumps(_look_options()).encode(), "application/json")
        if path == "/api/ui/settings":                                                       # V5 D
            return self._send(json.dumps(UI_SETTINGS).encode(), "application/json")
        if path == "/api/auth/sessions":
            return self._send(json.dumps(SESSIONS).encode(), "application/json")
        stubs = {"/api/projects/p1/changes": {"repo": True, "clean": False, "branch": "main",
                                              "files": [{"status": "M", "path": "app.py"}], "untracked": ["new.txt"],
                                              "review_message": "Please review my uncommitted changes ..."},
                 "/api/sessions": SESSION_LIST, "/api/safety/tools": TOOLS, "/api/safety/audit": AUDIT,
                 "/api/search/chats": CHAT_HITS, "/api/sessions/s1": SESSION_S1, "/api/memory/all": MEM_ALL,
                 "/api/memory/review": MEM_REVIEW, "/api/memory/health": MEM_HEALTH,
                 "/api/thoughts": {"paused": False, "level": {"level": "high", "why": ["a full-screen game is running"]},
                                   "items": [{"id": 7, "created": 1765600000, "kind": "observation", "uses": 2,
                                              "text": "Benny has mentioned 'speed' 3 times <b>bold</b>"}]},
                 "/api/avatar/looks": LOOKS,
                 "/api/skills": {"skills": [{"id": 1, "name": "Web search", "trigger": "search, look up",
                                             "source": "imported", "enabled": True},
                                            {"id": 2, "name": "Calendar", "trigger": "meeting", "source": "learned",
                                             "enabled": False}]},
                 "/api/llm/status": LLM_STATUS}
        if path == "/avatar/":
            return self._send(AVATAR_PAGE, "text/html; charset=utf-8")
        if path.startswith("/api/avatar/wardrobe/picture/"):              # V5 C round 3
            import base64 as _b64
            return self._send(_b64.b64decode(TINY_PNG.split(",", 1)[1]), "image/png")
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
            raw = self.rfile.read(n)
            if b"long stream please" in raw:           # V7 G2: 600 chunks, ~24K characters
                chunks = [{"content": f"Line {i}: " + "word " * 7 + ("\n\n" if i % 10 == 9 else " ")} for i in range(600)]
                body = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + 'data: {"content": "THE END"}\n\ndata: [DONE]\n\n'
                return self._send(body.encode(), "text/event-stream")
            if b"sync me" in raw:                     # V7 C3: the server tells every OTHER screen about the new message
                SYNC_EVENTS.append({"type": "message_added", "session": "s1", "message": 8, "role": "user"})
                SYNC_EVENTS.append({"type": "session_changed", "session": "s1"})
                body = 'data: {"content": "Got it."}\n\ndata: [DONE]\n\n'
                return self._send(body.encode(), "text/event-stream")
            if b"slow reply" in raw:          # V6: a reply that is NOT done yet (text + an approval card, then a pause)
                import time as _t
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                first = [{"content": "I'll run a network speed test for you."},
                         {"approval_request": {"id": "slow-1", "tool": "run_shell_command", "summary": "Run a shell command",
                                               "reason": "runs a program", "details": "ping -n 4 example.com"}},
                         {"activity": "think"}]
                self.wfile.write("".join(f"data: {json.dumps(e)}\n\n" for e in first).encode())
                self.wfile.flush()
                _t.sleep(2.5)
                self.wfile.write(b'data: {"approval_resolved": {"id": "slow-1", "decision": "approve"}}\n\n'
                                 b'data: {"content": " Done."}\n\ndata: [DONE]\n\n')
                self.wfile.flush()
                return
            if b"long chat now" in raw:          # V7 A: the server folded old messages before this reply
                events = [{"activity": "compact"}, {"compacted": {"messages": 3, "summary": "- folded", "mechanical": False,
                                                                 "at_rid": 99}}, {"content": "Still here."}]
                body = "".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n"
                return self._send(body.encode(), "text/event-stream")
            import base64 as _b64                                             # V5 A2: the voice chunk inline
            events = [{"content": "That is wonderful! "}, {"avatar_act": {"emotion": "joy", "seconds": 6}},
                      {"pcm": _b64.b64encode(_loud_pcm(800)).decode()}, {"content": "Well done."}]
            body = "".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n"
            return self._send(body.encode(), "text/event-stream")
        if self.path.split("?")[0] in ("/api/avatar/start", "/api/avatar/stop", "/api/voice/start", "/api/voice/stop"):
            POSTED.append((self.path.split("?")[0], {}))
            running = self.path.endswith("/start")
            return self._send(json.dumps({"running": running}).encode(), "application/json")
        if self.path.split("?")[0] == "/api/tts/hush":                        # E1 barge-in
            POSTED.append(("/api/tts/hush", {}))
            return self._send(b'{"ok": true, "seq": 1}', "application/json")
        if self.path.split("?")[0] == "/api/ui/settings":                                    # V5 D: the theme
            n = int(self.headers.get("Content-Length") or 0)
            UI_SETTINGS.update(json.loads(self.rfile.read(n) or b"{}"))
            POSTED.append(("/api/ui/settings", dict(UI_SETTINGS)))
            return self._send(json.dumps(UI_SETTINGS).encode(), "application/json")
        if self.path.split("?")[0] == "/api/llm/settings":                 # V6 UI: the model button switches
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n) or b"{}")
            POSTED.append(("/api/llm/settings", body))
            st = dict(LLM_STATUS)
            if body.get("model"):
                st.update(active=body["model"], message=body["model"] + " ready")
            return self._send(json.dumps(st).encode(), "application/json")
        if self.path.split("?")[0] in ("/api/proactive/awareness", "/api/proactive/awareness/pause"):   # V6 E
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n) or b"{}")
            POSTED.append((self.path.split("?")[0], body))
            if self.path.endswith("/pause"):
                AWARE["paused_until"] = (time.time() + 3600) if body.get("minutes") else 0
            else:
                AWARE.update({k: v for k, v in body.items() if k in ("enabled", "titles", "private", "screen")})
            return self._send(json.dumps(AWARE).encode(), "application/json")
        if self.path.split("?")[0] == "/__test/preload":                     # V6 D1: the test switches the look on/off
            n = int(self.headers.get("Content-Length") or 0)
            PRELOAD_LOOK.clear()
            PRELOAD_LOOK.update(json.loads(self.rfile.read(n) or b'{"name": null}'))
            return self._send(b'{"ok": true}', "application/json")
        if self.path.split("?")[0] == "/api/avatar/timeline":                # V6 D0
            n = int(self.headers.get("Content-Length") or 0)
            POSTED.append(("/api/avatar/timeline", json.loads(self.rfile.read(n) or b"{}")))
            return self._send(b'{"ok": true}', "application/json")
        if self.path.split("?")[0] == "/api/avatar/wardrobe/row":           # V5 C round 3
            n = int(self.headers.get("Content-Length") or 0)
            row = json.loads(self.rfile.read(n) or b"{}")
            WARDROBE[row["param"]] = {"meshes": row["meshes"], "options": row["options"], "swaps": row.get("swaps", True)}
            POSTED.append(("/api/avatar/wardrobe/row", {"param": row["param"], "meshes": row["meshes"]}))
            return self._send(b'{"ok": true}', "application/json")
        if self.path.split("?")[0] in ("/api/avatar/look/preview", "/api/avatar/look/preview/clear", "/api/avatar/looks",
                                       "/api/avatar/looks/default", "/api/avatar/look/tint", "/api/avatar/looks/rewear",
                                       "/api/avatar/looks/wear-default"):                 # V5 C
            n = int(self.headers.get("Content-Length") or 0)
            POSTED.append((self.path.split("?")[0], json.loads(self.rfile.read(n) or b"{}")))
            return self._send(b'{"ok": true}', "application/json")
        if self.path.split("?")[0] == "/api/skills" or (self.path.startswith("/api/skills/") and
                                                         self.path.endswith("/enabled")):       # V5 B2
            n = int(self.headers.get("Content-Length") or 0)
            POSTED.append((self.path, json.loads(self.rfile.read(n) or b"{}")))
            return self._send(b'{"status": "ok"}', "application/json")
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
    assert ("/api/skills/1/enabled", {"enabled": False}) in POSTED, POSTED             # B2: the switch works
    previews = [b["values"] for p, b in POSTED if p == "/api/avatar/look/preview"]        # V5 C: live preview
    assert any(v.get("ParamHairHue") == 0.8 for v in previews), previews
    assert any(v.get("ParamShirtType") == 10 for v in previews), previews            # the real variant point
    saved = [b for p, b in POSTED if p == "/api/avatar/looks"]
    assert saved and saved[-1]["name"] == "Gaming" and saved[-1]["values"]["ParamHairHue"] == 0.8
    assert saved[-1]["values"]["ParamShirtType"] == 0                                 # undone before saving
    rows = [b for p, b in POSTED if p == "/api/avatar/wardrobe/row"]                     # round 3: item pictures made
    assert {"param": "ParamShirtType", "meshes": ["ParamShirtType_m1", "ParamShirtType_m2"]} in rows, rows
    tints = [b for p, b in POSTED if p == "/api/avatar/look/tint"]                       # the shirt row's colour
    assert {"meshes": ["ParamShirtType_m1", "ParamShirtType_m2"], "rgb": [1, 0, 0]} in tints, tints
    assert saved[-1]["tints"] == {"ParamShirtType": {"meshes": ["ParamShirtType_m1", "ParamShirtType_m2"], "rgb": [1, 0, 0]}}
    assert ("/api/avatar/looks/wear-default", {}) in POSTED, POSTED                   # the look comes back on open
    # V6 D1: with a default look the renderer gets it first and the page only stores it (quiet)
    assert ("/api/avatar/looks/wear-default", {"quiet": True}) in POSTED, POSTED
    # V6 E: the chip paused for an hour, then resumed
    pauses = [b for p, b in POSTED if p == "/api/proactive/awareness/pause"]
    assert {"minutes": 60} in pauses and {"minutes": 0} in pauses, pauses
    tl = [b for p, b in POSTED if p == "/api/avatar/timeline"]                        # V6 D0
    assert tl and {"click", "bridge_up", "page_set", "ready", "renderer_boot"} <= set(tl[-1]["marks"]), tl
    assert ("/api/avatar/looks/default", {"chat_model": "lucy-12b", "name": "Rebel"}) in POSTED, POSTED
    assert ("DELETE /api/skills/2", {}) in POSTED, POSTED                              # B2: Remove works
    assert ("/api/skills", {"name": "Haiku", "trigger": "poem, haiku",
                            "instructions": "Write a three-line haiku."}) in POSTED, POSTED   # B2: Add works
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
