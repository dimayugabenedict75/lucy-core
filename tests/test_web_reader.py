"""C4: web_extract reads pages on this PC by default, refuses local/private addresses (SSRF), follows a few safe
redirects, and turns HTML into plain text. LUCY_WEB_READER=jina keeps the old third-party reader."""
import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
httpx = pytest.importorskip("httpx")
from lucy.tools import web_reader as wr  # noqa: E402

PUBLIC = lambda host: ["93.184.216.34"]                       # noqa: E731 - pretend DNS


@pytest.mark.parametrize("url,ok", [
    ("https://example.com/a", True), ("http://93.184.216.34/", True),
    ("http://127.0.0.1:8090/api/sessions", False), ("http://localhost/", False), ("http://[::1]/", False),
    ("http://192.168.1.1/admin", False), ("http://10.0.0.5/", False), ("http://169.254.169.254/latest/meta-data", False),
    ("http://100.64.0.7:8090/", False),                       # Tailscale addresses are not public either
    ("http://printer.local/", False), ("file:///etc/passwd", False), ("ftp://example.com/", False),
    ("http://[::ffff:127.0.0.1]/", False), ("not a url", False)])
def test_check_url(url, ok):
    if ok:
        assert wr.check_url(url, PUBLIC) == url
    else:
        with pytest.raises(wr.BlockedURL):
            wr.check_url(url, PUBLIC)


def test_hostname_resolving_to_a_private_address_is_blocked():
    with pytest.raises(wr.BlockedURL, match="private or local"):
        wr.check_url("https://evil.example/", lambda h: ["93.184.216.34", "127.0.0.1"])


def test_html_to_text():
    page = """<html><head><title>Tea &amp; you</title><style>p{}</style></head><body>
    <script>steal()</script><!-- hidden --><h1>Tea</h1><p>Green&nbsp;tea is <b>nice</b>.</p>
    <ul><li>one</li><li>two</li></ul><noscript>x</noscript></body></html>"""
    text = wr.html_to_text(page)
    assert text.startswith("# Tea & you")
    assert "# Tea" in text and "Green tea is nice." in text and "- one" in text and "- two" in text
    assert "steal" not in text and "hidden" not in text and "p{}" not in text


def _client(routes):
    def handler(request):
        return routes[str(request.url)](request)
    return httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=False)


def test_fetch_follows_safe_redirects_and_reads_html():
    routes = {
        "https://example.com/a": lambda r: httpx.Response(302, headers={"location": "/b"}),
        "https://example.com/b": lambda r: httpx.Response(200, headers={"content-type": "text/html"},
                                                          text="<title>B</title><p>hello</p>"),
    }
    text = asyncio.run(wr.fetch_text("https://example.com/a", _client(routes), PUBLIC))
    assert "hello" in text and text.startswith("# B")


def test_redirect_to_a_local_address_is_blocked():
    routes = {"https://example.com/a": lambda r: httpx.Response(302, headers={"location": "http://127.0.0.1:8090/x"})}
    with pytest.raises(wr.BlockedURL):
        asyncio.run(wr.fetch_text("https://example.com/a", _client(routes), PUBLIC))


def test_too_many_redirects():
    routes = {"https://example.com/a": lambda r: httpx.Response(302, headers={"location": "/a"})}
    with pytest.raises(wr.BlockedURL, match="redirects"):
        asyncio.run(wr.fetch_text("https://example.com/a", _client(routes), PUBLIC))


def test_big_pages_are_cut_and_pdf_is_explained(monkeypatch):
    monkeypatch.setattr(wr, "MAX_BYTES", 1000)
    routes = {"https://example.com/big": lambda r: httpx.Response(200, headers={"content-type": "text/plain"},
                                                                    content=b"x" * 50000),
              "https://example.com/f.pdf": lambda r: httpx.Response(200, headers={"content-type": "application/pdf"},
                                                                    content=b"%PDF")}
    assert len(asyncio.run(wr.fetch_text("https://example.com/big", _client(routes), PUBLIC))) <= 1000
    assert "PDF" in asyncio.run(wr.fetch_text("https://example.com/f.pdf", _client(routes), PUBLIC))


def test_reader_mode(monkeypatch):
    monkeypatch.delenv("LUCY_WEB_READER", raising=False)
    assert wr.reader_mode() == "local"
    monkeypatch.setenv("LUCY_WEB_READER", "Jina")
    assert wr.reader_mode() == "jina"


def test_web_extract_uses_the_local_reader(monkeypatch):
    from lucy.tools import web
    monkeypatch.delenv("LUCY_WEB_READER", raising=False)

    async def fake_fetch(url, client=None, resolve=None):
        if "127.0.0.1" in url:
            raise wr.BlockedURL("on this PC")
        return "page text " * 10
    monkeypatch.setattr(wr, "fetch_text", fake_fetch)
    out = asyncio.run(web._web_extract(["https://example.com/", "http://127.0.0.1:8090/api/x"], char_limit=30))
    assert "=== https://example.com/ ===" in out and "[... truncated" in out
    assert "[Not read: on this PC]" in out
