"""Network and login guard for Lucy Core (see docs/NETWORK_AND_LOGIN.md).

Everything here is small and has no FastAPI dependency, so it is easy to test on its own:

- key strength: a missing key, the old default "dev-harness", or anything under 24 characters is WEAK.
  With a weak key the server only answers requests from this PC (and server.py refuses a network bind).
- HostOriginGuard (ASGI middleware): Host header allowlist (stops DNS rebinding), same-origin check for
  POST/PUT/PATCH/DELETE and websockets (stops other web pages from using your browser's login), and the
  weak-key "this PC only" rule.
- signed session tokens for the `lucy_session` cookie (HMAC of the API key: changing the key logs everyone out),
  plus SessionStore: a server-side list of signed-in browsers, so one or all can be signed out (plan item F4).
- FailureLimiter: slows down guessing on /login and the approval PIN.
- log scrubber: removes `api_key=...` and the key itself from log lines (and from old log files).
- approval PIN: optional, PBKDF2 hash in runtime/approval_pin.json.

CLI:  python -m lucy.server.netguard set-pin | clear-pin | status | scrub-logs
"""
from __future__ import annotations

import base64
import getpass
import hashlib
import hmac
import ipaddress
import json
import logging
import os
import re
import secrets
import sqlite3
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

# ----------------------------------------------------------------------------------------------- key strength
WEAK_KEYS = {"", "dev-harness"}
MIN_KEY_LEN = 24


def key_is_weak(key: str | None) -> bool:
    """True for a missing key, the old default, or a short key (anyone could guess it)."""
    if key is None:
        return True
    k = key.strip()
    return k in WEAK_KEYS or len(k) < MIN_KEY_LEN


def is_loopback_bind(host: str) -> bool:
    """True if a server bound to `host` is reachable only from this PC."""
    h = (host or "").strip().strip("[]").lower()
    if h == "localhost":
        return True
    try:
        return ipaddress.ip_address(h).is_loopback
    except ValueError:
        return False


EXIT_WEAK_KEY = 2          # server.py exit code: refused to listen on the network with a weak key (launchers stop)


def resolve_bind(env=None) -> tuple[str, int, str | None]:
    """Where server.py listens: (host, port, problem). problem is a message when the server must not start.
    LUCY_HOST not set: all interfaces with a strong key, 127.0.0.1 with a weak one. LUCY_HOST set to a network
    address with a weak key: refuse."""
    env = os.environ if env is None else env
    weak = key_is_weak(env.get("DEV_API_KEY"))
    try:
        from lucy import ports as _ports
        port = int(env.get("LUCY_PORT", str(_ports.CORE)))
    except ValueError:
        return "", 0, f"LUCY_PORT is not a number: {env.get('LUCY_PORT')!r}"
    host = (env.get("LUCY_HOST") or "").strip()
    if not host:
        return ("127.0.0.1" if weak else "0.0.0.0"), port, None
    if weak and not is_loopback_bind(host):
        return host, port, (f"Refusing to listen on {host}: DEV_API_KEY is missing or weak, so anyone on the network "
                            "could use Lucy. Set a strong DEV_API_KEY (see docs/NETWORK_AND_LOGIN.md) or use "
                            "LUCY_HOST=127.0.0.1.")
    return host, port, None


# ----------------------------------------------------------------------------------------------- host / origin helpers
def split_host(host: str) -> tuple[str, int | None]:
    """'Name:8090' -> ('name', 8090); '[::1]:80' -> ('::1', 80). Lower-case, no trailing dot."""
    h = (host or "").strip()
    port = None
    if h.startswith("["):                                   # [IPv6]:port
        end = h.find("]")
        name = h[1:end] if end != -1 else h[1:]
        rest = h[end + 1:] if end != -1 else ""
        if rest.startswith(":") and rest[1:].isdigit():
            port = int(rest[1:])
    elif h.count(":") == 1:                                 # name:port
        name, _, p = h.partition(":")
        if p.isdigit():
            port = int(p)
    else:                                                   # name, or a bare IPv6 address
        name = h
    return name.lower().rstrip("."), port


def _is_ip(name: str) -> bool:
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        return False


def allowed_hosts_from_env() -> list[str]:
    raw = os.environ.get("LUCY_ALLOWED_HOSTS", "")
    return [h.strip().lower().rstrip(".") for h in raw.split(",") if h.strip()]


def host_allowed(host: str, extra: list[str] | None = None) -> bool:
    """Host header allowlist: IP addresses, localhost, one-label names (your PC's name), *.ts.net (Tailscale),
    *.local (mDNS) and LUCY_ALLOWED_HOSTS (comma list; "*.example.com" allows subdomains)."""
    name, _ = split_host(host)
    if not name:
        return False
    if _is_ip(name) or name == "localhost" or name.endswith(".localhost"):
        return True
    if "." not in name:
        return True
    if name.endswith(".ts.net") or name.endswith(".local"):
        return True
    for h in (extra if extra is not None else allowed_hosts_from_env()):
        if h.startswith("*.") and (name.endswith(h[1:]) or name == h[2:]):
            return True
        if name == h:
            return True
    return False


def _default_port(scheme: str) -> int | None:
    return {"http": 80, "https": 443, "ws": 80, "wss": 443}.get(scheme)


def same_origin(origin: str, host: str) -> bool:
    """Does the browser's Origin header point at this server (the Host header)? Scheme is not compared because a
    TLS proxy (Tailscale Serve) talks plain http to Lucy while the page is https."""
    try:
        o = urlsplit(origin)
    except ValueError:
        return False
    if not o.scheme or not o.hostname:
        return False
    o_port = o.port or _default_port(o.scheme)
    h_name, h_port = split_host(host)
    if o.hostname.lower().rstrip(".") != h_name:
        return False
    if h_port is None:
        return o_port in (80, 443, None)
    return o_port == h_port


PROXY_HEADERS = ("x-forwarded-for", "forwarded", "x-real-ip", "x-forwarded-host", "x-forwarded-proto",
                 "tailscale-user-login")


def is_local_request(client_host: str | None, host_header: str, header_names) -> bool:
    """A request from a browser or script on THIS PC: loopback source address, loopback Host, and no proxy headers
    (Tailscale Serve and other proxies also connect from 127.0.0.1, but they add forwarding headers)."""
    if not client_host:
        return False
    try:
        if not ipaddress.ip_address(client_host).is_loopback:
            return False
    except ValueError:
        return False
    name, _ = split_host(host_header)
    if not (name == "localhost" or (_is_ip(name) and ipaddress.ip_address(name).is_loopback)):
        return False
    names = {n.lower() for n in header_names}
    return not any(p in names for p in PROXY_HEADERS)


def scope_is_local(scope) -> bool:
    headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers") or []}
    client = scope.get("client") or (None, None)
    return is_local_request(client[0], headers.get("host", ""), headers.keys())


# ----------------------------------------------------------------------------------------------- ASGI middleware
UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


class HostOriginGuard:
    """Pure ASGI middleware (http + websocket).

    1. Host header must be allowed (host_allowed).
    2. With a weak API key, only local requests are served.
    3. POST/PUT/PATCH/DELETE and websockets: if the browser says where the request comes from (Origin or
       Sec-Fetch-Site), it must be this same server. Scripts without those headers (CLI, curl) are not affected.
    """

    def __init__(self, app, get_key, extra_hosts=None):
        self.app = app
        self.get_key = get_key
        self.extra_hosts = extra_hosts

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers") or []}
        host = headers.get("host", "")
        extra = self.extra_hosts if self.extra_hosts is not None else allowed_hosts_from_env()
        if not host_allowed(host, extra):
            return await self._deny(scope, receive, send, 403,
                                    "Host not allowed. Add it to LUCY_ALLOWED_HOSTS if this is really your server.")
        if key_is_weak(self.get_key()) and not scope_is_local(scope):
            return await self._deny(scope, receive, send, 403,
                                    "Lucy Core has no strong API key yet (DEV_API_KEY), so it only answers on this PC. "
                                    "See docs/NETWORK_AND_LOGIN.md.")
        if scope["type"] == "websocket" or scope.get("method", "GET").upper() in UNSAFE_METHODS:
            site = headers.get("sec-fetch-site")
            if site is not None and site not in ("same-origin", "none"):
                return await self._deny(scope, receive, send, 403, "Cross-site request refused.")
            origin = headers.get("origin")
            if origin is not None and not self._origin_ok(origin, host, site, headers, scope):
                return await self._deny(scope, receive, send, 403, "Cross-origin request refused.")
        return await self.app(scope, receive, send)

    @staticmethod
    def _origin_ok(origin: str, host: str, site: str | None, headers: dict, scope) -> bool:
        if origin == "null":
            # Browsers send "Origin: null" for a same-site form post under some referrer policies; trust it only when
            # the browser itself says the request is same-origin.
            return site == "same-origin"
        if same_origin(origin, host):
            return True
        # A proxy on this PC (Tailscale Serve) may forward with Host = 127.0.0.1:47820 and put the address the browser
        # used in X-Forwarded-Host; accept that only from a loopback peer and for an allowed host name.
        fwd = (headers.get("x-forwarded-host") or "").split(",")[0].strip()
        client = (scope.get("client") or (None,))[0]
        try:
            loopback = client is not None and ipaddress.ip_address(client).is_loopback
        except ValueError:
            loopback = False
        return bool(fwd) and loopback and host_allowed(fwd, []) and same_origin(origin, fwd)

    @staticmethod
    async def _deny(scope, receive, send, status: int, text: str):
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        body = text.encode("utf-8")
        await send({"type": "http.response.start", "status": status,
                    "headers": [(b"content-type", b"text/plain; charset=utf-8"),
                                (b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body})


# ----------------------------------------------------------------------------------------------- session tokens
SESSION_COOKIE = "lucy_session"


def session_days() -> int:
    try:
        return max(1, min(365, int(os.environ.get("LUCY_SESSION_DAYS", "14"))))
    except ValueError:
        return 14


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode("ascii")


def _session_mac(api_key: str, payload: str) -> str:
    secret = hmac.new(api_key.encode("utf-8"), b"lucy-session-v1", hashlib.sha256).digest()
    return _b64(hmac.new(secret, payload.encode("ascii"), hashlib.sha256).digest())


def new_session_id() -> str:
    return secrets.token_urlsafe(18)                       # no dots, so it fits in the token format


def make_session_token(api_key: str, days: int | None = None, now: float | None = None, sid: str | None = None) -> str:
    """v2.<expiry>.<session id>.<hmac>. The session id is what SessionStore knows (as a hash)."""
    exp = int((time.time() if now is None else now) + (days or session_days()) * 86400)
    sid = sid or new_session_id()
    if "." in sid:
        raise ValueError("session id must not contain dots")
    payload = f"v2.{exp}.{sid}"
    return payload + "." + _session_mac(api_key, payload)


def session_id(api_key: str, token: str | None, now: float | None = None) -> str | None:
    """The session id inside a valid, unexpired token signed with this key; else None."""
    if not token or not (api_key or "").strip():
        return None
    parts = token.split(".")
    if len(parts) != 4 or parts[0] != "v2" or not parts[1].isdigit() or not parts[2]:
        return None
    payload = ".".join(parts[:3])
    try:
        good = hmac.compare_digest(parts[3].encode("ascii"), _session_mac(api_key, payload).encode("ascii"))
    except (UnicodeEncodeError, ValueError):
        return None
    if not good or int(parts[1]) <= (time.time() if now is None else now):
        return None
    return parts[2]


def check_session_token(api_key: str, token: str | None, now: float | None = None) -> bool:
    """Signature and expiry only (SessionStore.is_active also checks that it was not signed out)."""
    return session_id(api_key, token, now) is not None


class SessionStore:
    """Server-side record of signed-in browsers (runtime/auth_sessions.sqlite). Only a SHA-256 of each session
    id is stored, so the file is useless for signing in. is_active() is cached for a few seconds."""

    CACHE_SECONDS = 10.0
    TOUCH_EVERY = 300.0

    def __init__(self, path):
        self.path = Path(path)
        self._lock = threading.Lock()
        self._cache: dict[str, tuple[bool, float]] = {}
        self._touched: dict[str, float] = {}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as c:
            c.execute("""CREATE TABLE IF NOT EXISTS auth_sessions (
                id TEXT PRIMARY KEY, created REAL NOT NULL, last_seen REAL NOT NULL, expires REAL NOT NULL,
                ip TEXT, user_agent TEXT, revoked INTEGER NOT NULL DEFAULT 0)""")

    def _db(self):
        c = sqlite3.connect(str(self.path), timeout=5)
        return _Closing(c)

    @staticmethod
    def hid(sid: str) -> str:
        return hashlib.sha256(sid.encode("utf-8")).hexdigest()

    @staticmethod
    def short(sid: str) -> str:
        """The id shown in the UI and used to sign one session out (12 hex characters of the hash)."""
        return SessionStore.hid(sid)[:12]

    def create(self, days: int, ip: str = "", user_agent: str = "", now: float | None = None) -> str:
        now = time.time() if now is None else now
        sid = new_session_id()
        with self._lock, self._db() as c:
            c.execute("INSERT INTO auth_sessions (id, created, last_seen, expires, ip, user_agent) VALUES (?,?,?,?,?,?)",
                      (self.hid(sid), now, now, now + days * 86400, (ip or "")[:64], (user_agent or "")[:200]))
        return sid

    def is_active(self, sid: str | None, now: float | None = None) -> bool:
        if not sid:
            return False
        now = time.time() if now is None else now
        h = self.hid(sid)
        with self._lock:
            hit = self._cache.get(h)
            if hit and hit[1] > now:
                return hit[0]
            with self._db() as c:
                row = c.execute("SELECT revoked, expires FROM auth_sessions WHERE id = ?", (h,)).fetchone()
            ok = bool(row) and not row[0] and row[1] > now
            self._cache[h] = (ok, now + self.CACHE_SECONDS)
            return ok

    def touch(self, sid: str, ip: str | None = None, now: float | None = None) -> None:
        now = time.time() if now is None else now
        h = self.hid(sid)
        with self._lock:
            last = self._touched.get(h)
            if last is not None and now - last < self.TOUCH_EVERY:
                return
            self._touched[h] = now
            with self._db() as c:
                if ip:
                    c.execute("UPDATE auth_sessions SET last_seen = ?, ip = ? WHERE id = ?", (now, ip[:64], h))
                else:
                    c.execute("UPDATE auth_sessions SET last_seen = ? WHERE id = ?", (now, h))

    def list(self, now: float | None = None) -> list[dict]:
        now = time.time() if now is None else now
        with self._lock, self._db() as c:
            rows = c.execute("SELECT id, created, last_seen, expires, ip, user_agent FROM auth_sessions "
                             "WHERE revoked = 0 AND expires > ? ORDER BY last_seen DESC", (now,)).fetchall()
        return [{"id": r[0][:12], "created": r[1], "last_seen": r[2], "expires": r[3], "ip": r[4] or "",
                 "user_agent": r[5] or ""} for r in rows]

    def _revoke_where(self, where: str, args: tuple) -> int:
        with self._lock, self._db() as c:
            n = c.execute(f"UPDATE auth_sessions SET revoked = 1 WHERE revoked = 0 AND {where}", args).rowcount
            self._cache.clear()
        return n

    def revoke(self, short_id: str) -> int:
        if not re.fullmatch(r"[0-9a-f]{12}", short_id or ""):
            return 0
        return self._revoke_where("substr(id, 1, 12) = ?", (short_id,))

    def revoke_sid(self, sid: str) -> int:
        return self._revoke_where("id = ?", (self.hid(sid),))

    def revoke_all(self, except_sid: str | None = None) -> int:
        if except_sid:
            return self._revoke_where("id != ?", (self.hid(except_sid),))
        return self._revoke_where("1 = 1", ())

    def prune(self, now: float | None = None, keep_days: int = 30) -> int:
        cutoff = (time.time() if now is None else now) - keep_days * 86400
        with self._lock, self._db() as c:
            return c.execute("DELETE FROM auth_sessions WHERE expires < ? OR (revoked = 1 AND last_seen < ?)",
                             (cutoff, cutoff)).rowcount


class _Closing:
    """sqlite3 connection as a context manager that commits AND closes (sqlite3's own only commits)."""

    def __init__(self, conn):
        self.conn = conn

    def __enter__(self):
        return self.conn

    def __exit__(self, exc_type, *a):
        try:
            if exc_type is None:
                self.conn.commit()
            else:
                self.conn.rollback()
        finally:
            self.conn.close()


# ----------------------------------------------------------------------------------------------- failure limiter
class FailureLimiter:
    """At most `max_failures` wrong attempts per key (client address) in `window` seconds; then blocked until
    the oldest failure leaves the window."""

    def __init__(self, max_failures: int = 5, window: float = 600.0):
        self.max_failures = max_failures
        self.window = window
        self._fails: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def _recent(self, key: str, now: float) -> list[float]:
        lst = [t for t in self._fails.get(key, []) if now - t < self.window]
        if lst:
            self._fails[key] = lst
        else:
            self._fails.pop(key, None)
        return lst

    def blocked(self, key: str, now: float | None = None) -> bool:
        with self._lock:
            return len(self._recent(key, time.time() if now is None else now)) >= self.max_failures

    def fail(self, key: str, now: float | None = None) -> None:
        now = time.time() if now is None else now
        with self._lock:
            self._recent(key, now)
            self._fails.setdefault(key, []).append(now)

    def reset(self, key: str) -> None:
        with self._lock:
            self._fails.pop(key, None)


# ----------------------------------------------------------------------------------------------- log scrubbing
_KEY_PARAM_RE = re.compile(r"(?i)(api_key=)[^&\s\"'<>]+")


def scrub_text(text: str, key: str | None = None) -> str:
    out = _KEY_PARAM_RE.sub(r"\1***", text)
    if key and len(key) >= 6:
        out = out.replace(key, "***")
    return out


class ScrubFilter(logging.Filter):
    """Removes the API key from log records (uvicorn access lines carry ?api_key=... in the URL)."""

    _lucy_scrub = True

    def __init__(self, get_key):
        super().__init__()
        self.get_key = get_key

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
        except Exception:                                    # noqa: BLE001 - never break logging
            return True
        clean = scrub_text(msg, self.get_key())
        if clean != msg:
            record.msg, record.args = clean, None
        return True


def install_log_scrubber(get_key, handlers=(), loggers=("uvicorn.access", "uvicorn.error", "uvicorn")) -> None:
    """Attach the scrub filter to the given handlers and loggers (idempotent)."""
    def add(target):
        if not any(getattr(f, "_lucy_scrub", False) for f in target.filters):
            target.addFilter(ScrubFilter(get_key))
    for h in handlers:
        add(h)
    for name in loggers:
        add(logging.getLogger(name))


def scrub_log_file(path: Path, key: str | None = None) -> int:
    """Rewrite one log file without keys. Returns the number of lines changed."""
    path = Path(path)
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
    except OSError:
        return 0
    changed = 0
    out = []
    for line in lines:
        clean = scrub_text(line, key)
        changed += clean != line
        out.append(clean)
    if changed:
        tmp = path.with_name(path.name + ".scrub-tmp")
        tmp.write_text("".join(out), encoding="utf-8")
        os.replace(tmp, path)
    return changed


# ----------------------------------------------------------------------------------------------- approval PIN
PIN_ITERATIONS = 200_000
PIN_MIN, PIN_MAX = 4, 64
PIN_HEADER = "X-Approval-Pin"


def pin_path() -> Path:
    env = os.environ.get("LUCY_PIN_FILE")
    if env:
        return Path(env)
    from lucy import paths
    return Path(paths.RUNTIME) / "approval_pin.json"


def set_pin(pin: str, path: Path | None = None) -> None:
    if not (PIN_MIN <= len(pin) <= PIN_MAX):
        raise ValueError(f"the PIN must be {PIN_MIN} to {PIN_MAX} characters")
    salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), salt, PIN_ITERATIONS)
    p = Path(path or pin_path())
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps({"algo": "pbkdf2_sha256", "iterations": PIN_ITERATIONS,
                               "salt": salt.hex(), "hash": digest.hex()}), encoding="utf-8")
    os.replace(tmp, p)


def clear_pin(path: Path | None = None) -> bool:
    p = Path(path or pin_path())
    try:
        p.unlink()
        return True
    except FileNotFoundError:
        return False


def _load_pin(path: Path | None = None) -> dict | None:
    try:
        d = json.loads(Path(path or pin_path()).read_text(encoding="utf-8"))
        if d.get("algo") == "pbkdf2_sha256" and d.get("salt") and d.get("hash"):
            return d
    except (OSError, ValueError, AttributeError):
        pass
    return None


def pin_is_set(path: Path | None = None) -> bool:
    return _load_pin(path) is not None


def check_pin(pin: str | None, path: Path | None = None) -> bool:
    d = _load_pin(path)
    if d is None or not pin:
        return False
    try:
        digest = hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), bytes.fromhex(d["salt"]),
                                     int(d.get("iterations", PIN_ITERATIONS)))
        return hmac.compare_digest(digest.hex(), d["hash"])
    except (ValueError, TypeError):
        return False


# ----------------------------------------------------------------------------------------------- CLI
def _log_files() -> list[Path]:
    from lucy import paths
    rt = Path(paths.RUNTIME)
    files = sorted(rt.glob("*.log")) + sorted(rt.glob("*.log.*"))
    logs = rt / "logs"
    if logs.is_dir():
        files += sorted(p for p in logs.rglob("*") if p.is_file() and ".log" in p.name)
    return [p for p in files if not p.name.endswith(".scrub-tmp")]


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    cmd = args[0] if args else "status"
    key = os.environ.get("DEV_API_KEY")
    if cmd == "set-pin":
        pin = getpass.getpass("New approval PIN: ")
        if pin != getpass.getpass("Repeat the PIN: "):
            print("The two PINs differ; nothing changed.")
            return 1
        try:
            set_pin(pin)
        except ValueError as e:
            print(f"Not set: {e}")
            return 1
        print(f"Approval PIN set ({pin_path()}). Approvals, safety mode, resume, seal and restore now ask for it.")
        return 0
    if cmd == "clear-pin":
        print("Approval PIN removed." if clear_pin() else "No PIN was set.")
        return 0
    if cmd == "status":
        print(f"API key (DEV_API_KEY): {'WEAK or missing - Lucy only answers on this PC' if key_is_weak(key) else 'strong'}")
        print(f"Approval PIN: {'set' if pin_is_set() else 'not set'} ({pin_path()})")
        print(f"Session length: {session_days()} days (LUCY_SESSION_DAYS)")
        print(f"Extra allowed hosts: {', '.join(allowed_hosts_from_env()) or '(none)'}")
        return 0
    if cmd == "scrub-logs":
        total = 0
        for f in _log_files():
            n = scrub_log_file(f, key)
            if n:
                print(f"{f}: {n} lines cleaned")
            total += n
        print(f"Done. {total} lines cleaned. If logs were ever shared, change DEV_API_KEY.")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
