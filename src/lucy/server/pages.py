"""HTML page helpers for Lucy Core: Content-Security-Policy, security headers, the login page.

The routes themselves (/, /health-panel, /memory-panel, /login, /logout) are in api.py; the logic is here so it
can be tested without the whole server. See docs/NETWORK_AND_LOGIN.md.
"""
from __future__ import annotations

import html
import secrets
from urllib.parse import urlsplit

NONCE_PLACEHOLDER = "__CSP_NONCE__"

# Fonts still come from jsdelivr (plan item F2). Scripts only from this server, or inline with the per-response
# nonce. script-src-attr allows the ~50 inline onclick="..." attributes until they are moved into chat.js (F1).
_CDN = "https://cdn.jsdelivr.net"


def new_nonce() -> str:
    return secrets.token_urlsafe(18)


def csp(nonce: str) -> str:
    return "; ".join([
        "default-src 'self'",
        f"script-src 'self' 'nonce-{nonce}'",
        "script-src-attr 'unsafe-inline'",
        f"style-src 'self' 'unsafe-inline' {_CDN}",
        f"font-src 'self' data: {_CDN}",
        "img-src 'self' data: blob:",
        "media-src 'self' data: blob:",
        "connect-src 'self'",
        "worker-src 'self' blob:",
        "frame-src 'self' blob:",
        "object-src 'none'",
        "base-uri 'none'",
        "form-action 'self'",
        "frame-ancestors 'self'",
    ])


def security_headers(nonce: str | None = None) -> dict[str, str]:
    h = {
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
        "X-Frame-Options": "SAMEORIGIN",
        "Cache-Control": "no-store",
    }
    if nonce is not None:
        h["Content-Security-Policy"] = csp(nonce)
    return h


def fill_nonce(page: str, nonce: str) -> str:
    return page.replace(NONCE_PLACEHOLDER, nonce)


def safe_next(target: str | None) -> str:
    """Only same-site paths after login ("/x", never "//evil.com" or "https://...")."""
    t = (target or "/").strip()
    if not t.startswith("/") or t.startswith("//") or t.startswith("/\\"):
        return "/"
    parts = urlsplit(t)
    if parts.scheme or parts.netloc:
        return "/"
    return t


def strip_query_param(path: str, query: str, name: str) -> str:
    """Path plus the query string without `name` (used to drop ?api_key= after signing in)."""
    from urllib.parse import parse_qsl, urlencode
    kept = [(k, v) for k, v in parse_qsl(query, keep_blank_values=True) if k != name]
    return path + ("?" + urlencode(kept) if kept else "")


_LOGIN_PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="theme-color" content="#020a18">
<title>Sign in - Lucy Core</title>
<style>
  body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;
       background:#020a18;color:#cfe6ff;font:16px/1.4 system-ui,-apple-system,"Segoe UI",sans-serif}
  form{width:min(360px,90vw);padding:28px;border:1px solid rgba(47,150,255,.32);border-radius:14px;
       background:rgba(6,22,48,.82)}
  h1{margin:0 0 6px;font-size:22px;letter-spacing:.08em;color:#f3faff}
  p{margin:0 0 18px;color:#8fb0d4;font-size:14px}
  label{display:block;font-size:13px;color:#b9d6f5;margin-bottom:6px}
  input{box-sizing:border-box;width:100%;padding:10px 12px;border-radius:8px;border:1px solid rgba(47,150,255,.32);
        background:#04132b;color:#f3faff;font-size:16px}
  button{margin-top:16px;width:100%;padding:10px;border:0;border-radius:8px;background:#27d3ff;color:#00111f;
         font-weight:600;font-size:16px;cursor:pointer}
  .err{margin:0 0 14px;padding:8px 10px;border-radius:8px;background:rgba(255,80,80,.12);color:#ffb3b3;font-size:14px}
</style></head>
<body>
<form method="post" action="/login" autocomplete="on">
  <h1>LUCY</h1>
  <p>Enter the API key (DEV_API_KEY) to use Lucy from this device. You stay signed in for {days} days.</p>
  {error}
  <label for="key">API key</label>
  <input id="key" name="key" type="password" autocomplete="current-password" required autofocus>
  <input type="hidden" name="next" value="{next}">
  <button type="submit">Sign in</button>
</form>
</body></html>
"""


def login_page(next_path: str = "/", error: str | None = None, days: int = 14) -> str:
    err = f'<div class="err">{html.escape(error)}</div>' if error else ""
    return (_LOGIN_PAGE.replace("{days}", str(int(days)))
            .replace("{error}", err)
            .replace("{next}", html.escape(safe_next(next_path), quote=True)))
