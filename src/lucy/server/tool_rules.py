"""Per-tool rules from Settings (plan V3 D3): the `tools:` block of .core/permissions.yaml.

    tools:                         # per-tool override: auto | ask | deny  (cannot weaken the hard protections)
      send_tts: auto
      run_shell_command: ask       <- what the Settings switch writes

`set_rule_in_text` changes only that block, line by line, so the user's comments, order and line endings stay as they
are. "default" removes the tool's line (back to the built-in tier). permissions.yaml is sealed: the route that calls
this re-seals ONLY that file afterwards (like the permission-mode switch does) and needs the approval PIN.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

RULES = ("auto", "ask", "deny", "default")
_NAME = re.compile(r"^[A-Za-z0-9_.\-]{1,80}$")
_TOP = re.compile(r"^[A-Za-z_][\w\-]*\s*:")                 # a top-level key (no indent)


def valid_name(name: str) -> bool:
    return bool(_NAME.match(str(name or "")))


def set_rule_in_text(text: str, tool: str, rule: str) -> str:
    """Return `text` (LF line endings) with the tool's rule set. Adds a `tools:` block at the end if there is none."""
    if rule not in RULES:
        raise ValueError(f"rule must be one of {RULES}")
    if not valid_name(tool):
        raise ValueError("bad tool name")
    lines = text.split("\n")
    start = next((i for i, ln in enumerate(lines) if re.match(r"^tools\s*:", ln)), None)
    entry = f"  {tool}: {rule}"
    if start is None:
        if rule == "default":
            return text
        tail = "" if text.endswith("\n") or not text else "\n"
        return text + tail + "tools:\n" + entry + "\n"
    # inline form `tools: {}` / `tools: {a: ask}`: rewrite as a block
    head = lines[start].split("#", 1)[0]
    inline = head.split(":", 1)[1].strip()
    if inline:
        if inline not in ("{}", "null", "~"):
            raise ValueError("permissions.yaml has an inline `tools:` map; edit it by hand into one tool per line")
        comment = lines[start][len(head):]
        lines[start] = "tools:" + (" " + comment.strip() if comment.strip() else "")
    end = start + 1
    while end < len(lines) and not _TOP.match(lines[end]):
        end += 1
    pat = re.compile(r"^\s+" + re.escape(tool) + r"\s*:")
    hit = next((i for i in range(start + 1, end) if pat.match(lines[i])), None)
    if hit is not None:
        if rule == "default":
            del lines[hit]
        else:
            comment = lines[hit].split("#", 1)[1] if "#" in lines[hit] else ""
            lines[hit] = entry + (f"   # {comment.strip()}" if comment.strip() else "")
    elif rule != "default":
        last = start                                         # after the last real entry (before blank lines)
        for i in range(start + 1, end):
            if lines[i].strip() and not lines[i].lstrip().startswith("#"):
                last = i
        lines.insert(last + 1, entry)
    return "\n".join(lines)


def write_rule(path: Path, tool: str, rule: str) -> None:
    raw = path.read_bytes() if path.is_file() else b""
    crlf = b"\r\n" in raw
    text = set_rule_in_text(raw.decode("utf-8").replace("\r\n", "\n"), tool, rule)
    data = text.replace("\n", "\r\n") if crlf else text
    tmp = path.with_name(path.name + ".tmp-lucy")
    tmp.write_bytes(data.encode("utf-8"))
    os.replace(tmp, path)
