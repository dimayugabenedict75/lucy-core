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
    assert directives["script-src-attr"] == "'none'"          # F1: no inline onclick="" anywhere


def test_nonces_are_random_and_filled():
    a, b = pages.new_nonce(), pages.new_nonce()
    assert a != b and len(a) >= 20
    assert pages.fill_nonce('<script nonce="__CSP_NONCE__">', a) == f'<script nonce="{a}">'


def test_security_headers():
    h = pages.security_headers("n1")
    assert "'nonce-n1'" in h["Content-Security-Policy"]
    assert h["X-Content-Type-Options"] == "nosniff" and h["Referrer-Policy"] == "same-origin"
    assert "Content-Security-Policy" not in pages.security_headers()


@pytest.mark.parametrize("target,expected", [
    ("/", "/"), ("/memory-panel", "/memory-panel"), ("/?a=1", "/?a=1"), (None, "/"), ("", "/"),
    ("//evil.com", "/"), ("https://evil.com/", "/"), ("/\\evil.com", "/"), ("javascript:alert(1)", "/"),
    ("evil.com", "/")])
def test_safe_next(target, expected):
    assert pages.safe_next(target) == expected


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


def test_no_inline_event_handler_attributes():
    import re
    pat = re.compile(r'<[^>]*\son[a-z]+\s*=', re.I)
    for p in (ROOT / "ui" / "chat.html", ROOT / "ui" / "health.html", ROOT / "ui" / "memory.html",
              ROOT / "ui" / "chat.js", ROOT / "src" / "lucy" / "proactive" / "client.js"):
        text = p.read_text(encoding="utf-8")
        hits = [m.group(0)[:80] for m in pat.finditer(text)]
        assert not hits, f"{p.name}: {hits[:3]}"
    assert "<script" not in pages.login_page("/").lower()


def test_every_ui_action_exists():
    import re
    html = (ROOT / "ui" / "chat.html").read_text(encoding="utf-8")
    js = (ROOT / "ui" / "chat.js").read_text(encoding="utf-8")
    block = js[js.index("const UI_ACTIONS = {"):]
    block = block[:block.index("};")]
    known = set(re.findall(r"\w+", block.split("{", 1)[1])) | {"stopPropagation", "prevent", "clickElement"}
    used = set(re.findall(r'data-(?:click|change|input|submit)="(\w+)"', html))
    assert used and used <= known, used - known


def test_ui_code_has_no_api_key():
    for p in (ROOT / "ui" / "chat.js", ROOT / "src" / "lucy" / "proactive" / "client.js"):
        text = p.read_text(encoding="utf-8")
        assert "api_key" not in text and "X-API-Key" not in text and "__API_KEY__" not in text, p.name


def test_page_loads_nothing_from_other_sites():                    # F2
    import re
    chat = (ROOT / "ui" / "chat.html").read_text(encoding="utf-8")
    assert not re.findall(r'(?:href|src)="(?:https?:)?//', chat)
    assert "http" not in pages.csp("n")
    assert '<link rel="stylesheet" href="/vendor/fonts/fonts.css">' in chat


def test_vendor_fonts_parser():
    sys.path.insert(0, str(ROOT / "tools"))
    import vendor_fonts as vf
    css = """/* exo-2-cyrillic-400-normal */
@font-face {
  font-family: 'Exo 2';
  font-weight: 400;
  src: url(./files/exo-2-cyrillic-400-normal.woff2) format('woff2'), url(./files/exo-2-cyrillic-400-normal.woff) format('woff');
  unicode-range: U+0400-045F;
}
/* exo-2-latin-ext-400-normal */
@font-face {
  font-family: 'Exo 2';
  src: url(./files/exo-2-latin-ext-400-normal.woff2) format('woff2'), url(./files/exo-2-latin-ext-400-normal.woff) format('woff');
}
/* exo-2-latin-400-normal */
@font-face {
  font-family: 'Exo 2';
  src: url(./files/exo-2-latin-400-normal.woff2) format('woff2'), url(./files/exo-2-latin-400-normal.woff) format('woff');
}
"""
    faces = vf.parse_faces(css)
    assert [f["subset"] for f in faces] == [None, "latin-ext", "latin"]
    out = vf.local_face(faces[2])
    assert "src: url(./exo-2-latin-400-normal.woff2) format('woff2');" in out and ".woff)" not in out
    assert vf.NAME_RE.match("exo-2-latin-400-normal.woff2") and not vf.NAME_RE.match("../x.woff2")


def test_no_window_prompt_in_the_chat_ui():
    """window.prompt() does not exist in the Electron desktop app (it throws): the approval PIN silently failed and
    the turn hung on "Waiting for your OK" (2026-11-28). Use lucyPrompt() instead."""
    import re
    js = (ROOT / "ui" / "chat.js").read_text(encoding="utf-8")
    assert not re.findall(r"\bprompt\((?!\))", js), "use lucyPrompt() instead of prompt()"
    assert "function lucyPrompt(" in js
