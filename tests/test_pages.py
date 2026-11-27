"""lucy.server.pages: CSP, security headers, login page, safe redirects. No FastAPI needed."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from lucy.server import pages  # noqa: E402


def test_csp_has_no_third_party_scripts():
    c = pages.csp("abc")
    directives = dict(d.strip().split(" ", 1) for d in c.split(";"))
    assert directives["script-src"] == "'self' 'nonce-abc'"
    assert "http" not in directives["script-src"] and "unsafe-eval" not in c
    assert directives["object-src"] == "'none'" and directives["base-uri"] == "'none'"
    assert directives["connect-src"] == "'self'"
    assert directives["frame-ancestors"] == "'self'"
    assert "blob:" not in directives["script-src"]          # the mic worklet is a file now (ui/vendor/lucy-pcm-tap.js)


def test_nonces_are_random_and_filled():
    a, b = pages.new_nonce(), pages.new_nonce()
    assert a != b and len(a) >= 20
    assert pages.fill_nonce('<script nonce="__CSP_NONCE__">', a) == f'<script nonce="{a}">'


def test_security_headers():
    h = pages.security_headers("n1")
    assert "'nonce-n1'" in h["Content-Security-Policy"]
    assert h["X-Content-Type-Options"] == "nosniff" and h["Referrer-Policy"] == "no-referrer"
    assert "Content-Security-Policy" not in pages.security_headers()


@pytest.mark.parametrize("target,expected", [
    ("/", "/"), ("/memory-panel", "/memory-panel"), ("/?a=1", "/?a=1"), (None, "/"), ("", "/"),
    ("//evil.com", "/"), ("https://evil.com/", "/"), ("/\\evil.com", "/"), ("javascript:alert(1)", "/"),
    ("evil.com", "/")])
def test_safe_next(target, expected):
    assert pages.safe_next(target) == expected


def test_strip_query_param():
    assert pages.strip_query_param("/", "api_key=abc", "api_key") == "/"
    assert pages.strip_query_param("/x", "a=1&api_key=abc&b=2", "api_key") == "/x?a=1&b=2"


def test_login_page_escapes_and_has_no_script():
    html = pages.login_page('/"><script>alert(1)</script>', error="<b>bad</b>", days=7)
    assert "<script" not in html.lower()                     # next and error are escaped
    assert "&lt;b&gt;bad&lt;/b&gt;" in html
    assert 'value="/&quot;&gt;&lt;script&gt;' in html
    assert 'value="/"' in pages.login_page("https://evil.com/")    # off-site next becomes "/"
    assert "7 days" in html and 'action="/login"' in html and 'method="post"' in html


def test_pages_have_nonce_placeholders_and_no_key():
    for name in ("chat.html", "health.html", "memory.html"):
        text = (ROOT / "ui" / name).read_text(encoding="utf-8")
        assert "__API_KEY_PLACEHOLDER__" not in text, name
        assert "<script>" not in text, f"{name}: inline script without a nonce"
    chat = (ROOT / "ui" / "chat.html").read_text(encoding="utf-8")
    assert chat.count('<script nonce="__CSP_NONCE__">') == 2
    import re
    srcs = re.findall(r'<script[^>]*\ssrc="([^"]+)"', chat)
    assert srcs and all(s.startswith("/") for s in srcs), srcs           # no script from another host


def test_ui_code_has_no_api_key():
    for p in (ROOT / "ui" / "chat.js", ROOT / "src" / "lucy" / "proactive" / "client.js"):
        text = p.read_text(encoding="utf-8")
        assert "api_key" not in text and "X-API-Key" not in text and "__API_KEY__" not in text, p.name
