"""web.py (coverage 28%): Bing result parsing (redirect links, cite fallback, snippets), errors, and the opt-in Jina
reader with its Wikipedia fallback. No network: httpx's MockTransport answers."""
import asyncio
import base64

import pytest

httpx = pytest.importorskip("httpx")
from lucy.tools import web as W  # noqa: E402

REAL_CLIENT = httpx.AsyncClient


def _mock(monkeypatch, handler):
    monkeypatch.setattr(W.httpx, "AsyncClient",
                        lambda *a, **k: REAL_CLIENT(transport=httpx.MockTransport(handler), follow_redirects=True))


BING = """<html><body>
<li><h2><a href="https://www.bing.com/ck/a?!&&p=x&u=a1{enc}&ntb=1">Green <b>tea</b> &amp; health</a></h2>
<cite>https://ignored.example</cite><div class="b_caption"><p>Green tea is a drink.\nIt has caffeine.</p></div></li>
<li><h2><a href="/ck/a?nothing">Second result</a></h2>
<cite>https://second.example &#8250; path</cite><div class="b_caption"><p>Second snippet.</p></div></li>
</body></html>""".replace("{enc}", base64.b64encode(b"https://tea.example/article").decode())


def test_search_parses_results(monkeypatch):
    seen = {}

    def handler(req):
        seen["q"] = req.url.params.get("q")
        return httpx.Response(200, text=BING)
    _mock(monkeypatch, handler)
    out = asyncio.run(W._web_search("green tea", limit=5))
    assert seen["q"] == "green tea"
    assert "[1] Green tea & health\n    URL: https://tea.example/article" in out
    assert "Green tea is a drink. It has caffeine." in out
    assert "[2] Second result" in out and "https://second.example" in out


def test_search_limit_errors_and_no_results(monkeypatch):
    _mock(monkeypatch, lambda req: httpx.Response(200, text=BING))
    assert "[2]" not in asyncio.run(W._web_search("tea", limit=1))
    _mock(monkeypatch, lambda req: httpx.Response(503, text="busy"))
    assert asyncio.run(W._web_search("tea")) == "Search failed with status 503"
    _mock(monkeypatch, lambda req: httpx.Response(200, text="<html>nothing</html>"))
    assert asyncio.run(W._web_search("zzz")) == "No results found for 'zzz'"

    def boom(req):
        raise httpx.ConnectError("offline")
    _mock(monkeypatch, boom)
    assert asyncio.run(W._web_search("tea")).startswith("Search error: offline")


def test_jina_reader_and_wikipedia_fallback(monkeypatch):
    monkeypatch.setenv("LUCY_WEB_READER", "jina")

    def handler(req):
        u = str(req.url)
        if u.startswith("https://r.jina.ai/https://good.example"):
            return httpx.Response(200, text="x" * 50)
        if u.startswith("https://r.jina.ai/"):
            return httpx.Response(451, text="no")
        if "/api/rest_v1/page/summary/Tea" in u:
            return httpx.Response(200, json={"title": "Tea", "extract": "Tea is an aromatic beverage."})
        return httpx.Response(404)
    _mock(monkeypatch, handler)
    out = asyncio.run(W._web_extract(["https://good.example/a", "https://en.wikipedia.org/wiki/Tea",
                                      "https://en.wikipedia.org/wiki/Nope", "https://bad.example/"], char_limit=20))
    assert "=== https://good.example/a ===\n" + "x" * 20 + "\n\n[... truncated" in out
    assert "# Tea\n\nTea is an aro\n\n[... truncated ...]" in out                 # cut at char_limit
    assert "[Failed to extract Wikipedia page: status 404]" in out
    assert "[Failed to extract" in out and "Jina status 451" in out


def test_jina_single_url_string_and_network_error(monkeypatch):
    monkeypatch.setenv("LUCY_WEB_READER", "jina")

    def boom(req):
        raise httpx.ConnectError("offline")
    _mock(monkeypatch, boom)
    out = asyncio.run(W._web_extract("https://x.example/"))
    assert out.startswith("=== https://x.example/ ===\n[Error extracting: offline")
