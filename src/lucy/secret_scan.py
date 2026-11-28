"""Find and hide secrets (plan item Y4): API keys, tokens, private keys, passwords in config files.

    mask(text)          -> text with every secret replaced by "[secret hidden: <kind>]"
    find(text)          -> [(kind, start, end)] of the secrets found
    file_secrets(path)  -> kinds found in a text file (first 2 MB), [] for binary files

Used in two places:
  * every tool result, before the model sees it (server/agent_loop.py): a secret the model never saw cannot end up
    in a reply, a memory, a web request or a file it writes;
  * send_file (tools/files.py): a text file that holds secrets is not sent unless the call says allow_secrets.
Lucy's own keys (DEV_API_KEY, LUCY_API_KEY) and anything passed to register() are always hidden, whatever they
look like. Patterns are kept strict so normal text and code are not touched.
"""
from __future__ import annotations

import os
import re
import threading
from pathlib import Path

_PATTERNS = [
    ("private key", re.compile(r"-----BEGIN (?:[A-Z0-9]+ )?PRIVATE KEY-----.*?(?:-----END (?:[A-Z0-9]+ )?PRIVATE KEY-----|\Z)", re.S)),
    ("Anthropic key", re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{20,}")),
    ("OpenAI-style key", re.compile(r"\bsk-(?:proj-|live-)?[A-Za-z0-9_\-]{20,}")),
    ("GitHub token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,})")),
    ("Hugging Face token", re.compile(r"\bhf_[A-Za-z0-9]{30,}")),
    ("Google API key", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}")),
    ("Google OAuth token", re.compile(r"\bya29\.[0-9A-Za-z_\-]{20,}")),
    ("Google client secret", re.compile(r"\bGOCSPX-[A-Za-z0-9_\-]{20,}")),
    ("AWS key id", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("Slack token", re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}")),
    ("Stripe key", re.compile(r"\b(?:sk|rk)_live_[A-Za-z0-9]{20,}")),
    ("JSON web token", re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}")),
]
# key = value / "key": "value" where the key name says secret and the value is a literal (not code like input()).
_ASSIGN = re.compile(
    r"""(?ix)
    (?P<name>\b[\w.-]*(?:api[_-]?key|apikey|secret|token|passw(?:or)?d|pwd|private[_-]?key|access[_-]?key))\b
    (?P<sep>["']?\s*[:=]\s*)
    (?P<q>["']?)
    (?P<val>[A-Za-z0-9_\-./+=~!@#$%^&*]{8,})
    (?P=q)(?![A-Za-z0-9_\-./+=~!@#$%^&*\[(])""")
_DOTTED_NAME = re.compile(r"[A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)+")      # process.env.X, excluded.token: code
_NOT_SECRET_VALUES = {"none", "null", "true", "false", "changeme", "password", "your_api_key", "xxxxxxxx", "********"}

_extra: set[str] = set()
_lock = threading.Lock()


def register(value: str | None) -> None:
    """Always hide this exact value (a connector token, a key read from settings)."""
    if value and len(value) >= 8:
        with _lock:
            _extra.add(value)


def _known() -> list[str]:
    vals = [os.environ.get("DEV_API_KEY", ""), os.environ.get("LUCY_API_KEY", "")]
    with _lock:
        vals += list(_extra)
    return sorted({v for v in vals if v and len(v) >= 8 and v != "dev-harness"}, key=len, reverse=True)


def find(text: str) -> list[tuple[str, int, int]]:
    if not text:
        return []
    hits = []
    for v in _known():
        start = 0
        while (i := text.find(v, start)) != -1:
            hits.append(("Lucy key", i, i + len(v)))
            start = i + len(v)
    for kind, pat in _PATTERNS:
        hits += [(kind, m.start(), m.end()) for m in pat.finditer(text)]
    for m in _ASSIGN.finditer(text):
        val = m.group("val")
        if (val.lower() in _NOT_SECRET_VALUES or val.startswith(("$", "%", "{")) or set(val) <= set("*x")
                or val.replace(".", "").isdigit() or _DOTTED_NAME.fullmatch(val)):
            continue
        hits.append(("password or key in a setting", m.start("val"), m.end("val")))
    hits.sort(key=lambda h: (h[1], -(h[2] - h[1])))
    merged = []
    for h in hits:                                              # drop overlaps, keep the earliest/longest
        if merged and h[1] < merged[-1][2]:
            continue
        merged.append(h)
    return merged


def mask(text):
    if not isinstance(text, str) or not text:
        return text
    hits = find(text)
    if not hits:
        return text
    out, pos = [], 0
    for kind, a, b in hits:
        out.append(text[pos:a])
        out.append(f"[secret hidden: {kind}]")
        pos = b
    out.append(text[pos:])
    return "".join(out)


def file_secrets(path, limit: int = 2_000_000) -> list[str]:
    try:
        with open(Path(path), "rb") as f:
            raw = f.read(limit)
    except OSError:
        return []
    if b"\x00" in raw[:8192]:
        return []                                               # binary (images, zips, office files): not scanned
    text = raw.decode("utf-8", errors="replace")
    return sorted({k for k, _, _ in find(text)})
