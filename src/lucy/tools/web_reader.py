"""Read a web page on this PC (plan item C4). Used by web_extract instead of sending every URL to r.jina.ai.

    LUCY_WEB_READER=local   (default) fetch the page here and turn its HTML into plain text
    LUCY_WEB_READER=jina    old behaviour: ask https://r.jina.ai/<url> (a third-party service sees every URL;
                            better on pages that need JavaScript)

Safety: only http/https; the host must resolve to public addresses only (no loopback, private LAN, link-local,
cloud metadata 169.254.169.254, multicast...), checked again on every redirect (max 5); at most MAX_BYTES of the
body are read. This blocks "SSRF": a web page or a prompt making Lucy fetch http://127.0.0.1:8090/api/... or a
router admin page. (The safety layer's policy also denies local URLs for network tools.)
"""
from __future__ import annotations

import html as _html
import ipaddress
import os
import re
import socket
from urllib.parse import urljoin, urlsplit

import httpx

MAX_BYTES = 3_000_000
MAX_REDIRECTS = 5
TIMEOUT = 20.0
UA = "Mozilla/5.0 (compatible; LucyCore/1.0; +local reader)"


class BlockedURL(ValueError):
    pass


def reader_mode() -> str:
    return "jina" if os.environ.get("LUCY_WEB_READER", "local").strip().lower() == "jina" else "local"


def _ip_is_public(ip: str) -> bool:
    a = ipaddress.ip_address(ip)
    if isinstance(a, ipaddress.IPv6Address) and a.ipv4_mapped:
        a = a.ipv4_mapped
    return a.is_global and not (a.is_multicast or a.is_reserved)


def _resolve(host: str) -> list[str]:
    return sorted({info[4][0] for info in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)})


def check_url(url: str, resolve=_resolve) -> str:
    """Return the URL if it may be fetched, else raise BlockedURL with a plain reason."""
    try:
        parts = urlsplit(url)
    except ValueError:
        raise BlockedURL("not a valid URL")
    if parts.scheme not in ("http", "https"):
        raise BlockedURL(f"only http and https pages can be read (got {parts.scheme or 'no scheme'})")
    host = (parts.hostname or "").rstrip(".").lower()
    if not host:
        raise BlockedURL("the URL has no host")
    if host == "localhost" or host.endswith((".localhost", ".local", ".internal", ".lan", ".home.arpa")):
        raise BlockedURL(f"{host} is on this PC or the local network")
    try:
        ips = [str(ipaddress.ip_address(host.strip("[]")))]
    except ValueError:
        try:
            ips = resolve(host)
        except OSError as e:
            raise BlockedURL(f"cannot resolve {host} ({e})")
    if not ips:
        raise BlockedURL(f"cannot resolve {host}")
    bad = [ip for ip in ips if not _ip_is_public(ip)]
    if bad:
        raise BlockedURL(f"{host} points to a private or local address ({bad[0]})")
    return url


_DROP = re.compile(r"<(script|style|noscript|svg|template|iframe|head)\b[^>]*>.*?</\1\s*>", re.I | re.S)
_COMMENT = re.compile(r"<!--.*?-->", re.S)
_BLOCK = re.compile(r"</?(p|div|section|article|header|footer|main|aside|nav|br|tr|table|ul|ol|blockquote|pre|hr|form)"
                    r"\b[^>]*>", re.I)
_HEADING = re.compile(r"<h([1-6])\b[^>]*>(.*?)</h\1\s*>", re.I | re.S)
_LI = re.compile(r"<li\b[^>]*>", re.I)
_CELL = re.compile(r"</t[dh]\s*>", re.I)
_TAG = re.compile(r"<[^>]+>")
_TITLE = re.compile(r"<title\b[^>]*>(.*?)</title\s*>", re.I | re.S)


def html_to_text(page: str) -> str:
    """Readable plain text from HTML: no scripts or styles, headings as '#', list items as '-'."""
    title_m = _TITLE.search(page)
    title = _html.unescape(_TAG.sub("", title_m.group(1))).strip() if title_m else ""
    body = _COMMENT.sub("", page)
    body = _DROP.sub(" ", body)
    body = _HEADING.sub(lambda m: "\n\n" + "#" * int(m.group(1)) + " " + _TAG.sub("", m.group(2)).strip() + "\n\n", body)
    body = _LI.sub("\n- ", body)
    body = _CELL.sub(" | ", body)
    body = _BLOCK.sub("\n", body)
    body = _html.unescape(_TAG.sub("", body))
    lines = [re.sub(r"[ \t\u00a0]+", " ", ln).strip() for ln in body.splitlines()]
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    return (f"# {title}\n\n{text}" if title and not text.startswith("# " + title) else text).strip()


async def fetch_text(url: str, client: httpx.AsyncClient | None = None, resolve=_resolve) -> str:
    """Fetch one page with the checks above and return readable text. Raises BlockedURL or httpx errors."""
    own = client is None
    client = client or httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=False, headers={"User-Agent": UA})
    try:
        current = url
        for _ in range(MAX_REDIRECTS + 1):
            check_url(current, resolve)
            async with client.stream("GET", current) as resp:
                if resp.status_code in (301, 302, 303, 307, 308) and resp.headers.get("location"):
                    current = urljoin(current, resp.headers["location"])
                    continue
                if resp.status_code != 200:
                    raise httpx.HTTPStatusError(f"status {resp.status_code}", request=resp.request, response=resp)
                chunks, size = [], 0
                async for chunk in resp.aiter_bytes():
                    size += len(chunk)
                    if size > MAX_BYTES:
                        break
                    chunks.append(chunk)
                raw = b"".join(chunks)
                ctype = resp.headers.get("content-type", "").lower()
                enc = resp.encoding or "utf-8"
                break
        else:
            raise BlockedURL(f"more than {MAX_REDIRECTS} redirects")
    finally:
        if own:
            await client.aclose()
    if "pdf" in ctype:
        return "[This is a PDF. Download it with a file tool to read it; the page reader only reads web pages.]"
    text = raw.decode(enc, errors="replace")
    if "html" in ctype or text.lstrip()[:15].lower().startswith(("<!doctype html", "<html")):
        return html_to_text(text)
    return text
