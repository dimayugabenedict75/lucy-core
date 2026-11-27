"""Chat UI HTML safety: renderMarkdown()/sanitizeHtml()/escapeHtml() in ui/chat.js (vendored DOMPurify + marked).

The behaviour tests are in tests/js/render_markdown.test.js; they run the real chat.js code in a DOM
(jsdom after `cd tests/js && npm install`, or headless Chromium if Playwright is installed).
The checks below that need no browser make sure the page actually loads the vendored libraries.
"""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / "ui"


def test_render_markdown_js_suite():
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    r = subprocess.run([node, str(ROOT / "tests" / "js" / "render_markdown.test.js")],
                       capture_output=True, text=True, timeout=180, cwd=str(ROOT))
    if r.returncode == 3:
        pytest.skip(r.stdout.strip() or "no DOM backend for the JS tests")
    assert r.returncode == 0, r.stdout + r.stderr


def test_page_loads_vendored_libraries_not_cdn_marked():
    html = (UI / "chat.html").read_text(encoding="utf-8")
    assert '<script src="/vendor/marked.umd.js"></script>' in html
    assert '<script src="/vendor/purify.min.js"></script>' in html
    assert "npm/marked" not in html                      # was an unpinned CDN script with no integrity hash
    # the sanitizer must load before chat.js uses it
    assert html.index("/vendor/purify.min.js") < html.index("/chat.js")


def test_vendored_files_exist_with_license_headers():
    assert "@license DOMPurify" in (UI / "vendor" / "purify.min.js").read_text(encoding="utf-8")[:300]
    assert "marked v" in (UI / "vendor" / "marked.umd.js").read_text(encoding="utf-8")[:300]
    hl = (UI / "vendor" / "highlight.js").read_text(encoding="utf-8")
    assert "highlight.js v11" in hl[:300] and "registerLanguage('powershell'" in hl and "window.hljs = hljs" in hl
    assert "registerProcessor('lucy-pcm-tap'" in (UI / "vendor" / "lucy-pcm-tap.js").read_text(encoding="utf-8")


def test_page_loads_highlight_locally():
    html = (UI / "chat.html").read_text(encoding="utf-8")
    assert '<script src="/vendor/highlight.js"></script>' in html
    assert "highlightjs/cdn-assets" not in html
    assert "audioWorklet.addModule('/vendor/lucy-pcm-tap.js')" in (UI / "chat.js").read_text(encoding="utf-8")


def test_render_markdown_always_returns_sanitized_html():
    js = (UI / "chat.js").read_text(encoding="utf-8")
    body = js[js.index("function renderMarkdown("):js.index("function parseMediaMarkers(")]
    body = body[:body.index("\n}\n".replace("\n", "\r\n") if "\r\n" in body else "\n}\n")]
    returns = re.findall(r"return [^;]+;", body)
    assert returns, "renderMarkdown has no return"
    for ret in returns:                                   # every exit is either sanitized or fully escaped
        assert "sanitizeHtml(" in ret or "escapeHtml(" in ret, ret


def test_memory_prompt_is_built_without_html():
    js = (UI / "chat.js").read_text(encoding="utf-8")
    start = js.index("function renderMemoryPrompt(")
    body = js[start:js.index("async function loadSafety(", start)]
    assert "innerHTML" not in body
    assert "'/api/memory/save'" in body and "method: 'POST'" in body
    assert "data.memory_prompt" in js
