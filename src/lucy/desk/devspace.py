"""Dev workspace for a project whose folder is a git repository (plan V3 item D2).

  changes(folder)      what is not committed yet: branch, changed and untracked files, a diff summary and the diff
                       itself (capped). Read-only git commands run by the harness, not by the model, so looking needs no
                       approval; changing (add / commit / checkout) still goes through the `git` tool and the safety layer.
  review_prompt(...)   the chat message for "Ask Lucy to review": the diff in a ```diff block plus what to look for.
  DEV_RULES            extra prompt rules for a project chat in a git repo (plan first, run the tests, commit only when
                       asked, end with what changed).

Tests run inside the Windows sandbox already (run_tests -> lucy/winbox.py kind "tests", plan A2).
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

DIFF_MAX = 30_000          # characters of diff put into a review message (about 7,500 tokens)
FILES_MAX = 200
TIMEOUT = 20

DEV_RULES = (
    "DEV WORKSPACE: the project folder is a git repository. Before changing more than one file, write a short "
    "numbered plan and wait for an OK unless the user already said go. Make small, focused edits. After editing, run "
    "the project's tests with run_tests and report the result honestly. Never commit, push, switch branches or "
    "discard changes unless the user asks for exactly that. Finish with what you changed (file by file) and how to "
    "check it.")


def _git() -> str | None:
    return shutil.which("git")


def _run(args: list[str], cwd: Path) -> subprocess.CompletedProcess:
    env = {**os.environ, "GIT_OPTIONAL_LOCKS": "0", "GIT_PAGER": "cat", "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"}
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.run([_git(), "-c", "core.quotepath=off", "-c", "color.ui=false", *args], cwd=str(cwd),
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=TIMEOUT,
                          env=env, creationflags=flags, stdin=subprocess.DEVNULL)


def is_repo(folder: str | Path | None) -> bool:
    if not folder or not _git():
        return False
    p = Path(folder)
    if not p.is_dir():
        return False
    try:
        r = _run(["rev-parse", "--is-inside-work-tree"], p)
    except (OSError, subprocess.SubprocessError):
        return False
    return r.returncode == 0 and r.stdout.strip() == "true"


_REPO_CACHE: dict = {}
_REPO_TTL = 60.0


def is_repo_cached(folder: str | Path | None) -> bool:
    """is_repo, remembered for a minute (the prompt is built every turn)."""
    import time
    key = str(folder or "")
    hit = _REPO_CACHE.get(key)
    now = time.monotonic()
    if hit and now - hit[1] < _REPO_TTL:
        return hit[0]
    val = is_repo(folder)
    _REPO_CACHE[key] = (val, now)
    return val


def changes(folder: str | Path, diff_max: int = DIFF_MAX) -> dict:
    """{repo, branch, files: [{status, path}], untracked, stat, diff, truncated, clean, error}."""
    out = {"repo": False, "branch": "", "files": [], "untracked": [], "stat": "", "diff": "", "truncated": False,
           "clean": True, "error": ""}
    if not _git():
        out["error"] = "git is not installed (or not on PATH)"
        return out
    p = Path(folder)
    if not is_repo(p):
        out["error"] = "the project folder is not a git repository"
        return out
    out["repo"] = True
    try:
        b = _run(["rev-parse", "--abbrev-ref", "HEAD"], p)
        out["branch"] = b.stdout.strip() if b.returncode == 0 else "(no commits yet)"
        st = _run(["status", "--porcelain=v1", "--untracked-files=all"], p)
        for line in st.stdout.splitlines()[:FILES_MAX * 2]:
            if len(line) < 4:
                continue
            code, path = line[:2], line[3:]
            if code == "??":
                out["untracked"].append(path)
            else:
                out["files"].append({"status": code.strip() or code, "path": path})
        out["files"] = out["files"][:FILES_MAX]
        out["untracked"] = out["untracked"][:FILES_MAX]
        has_head = b.returncode == 0
        base = ["diff", "HEAD"] if has_head else ["diff", "--cached"]
        out["stat"] = _run(base + ["--stat"], p).stdout.strip()[-4000:]
        diff = _run(base + ["--no-ext-diff", "-U3"], p).stdout
        if len(diff) > diff_max:
            diff, out["truncated"] = diff[:diff_max], True
        out["diff"] = diff
        out["clean"] = not (out["files"] or out["untracked"])
    except (OSError, subprocess.SubprocessError) as e:
        out["error"] = f"git failed: {e}"
    return out


def review_prompt(project: str, ch: dict) -> str:
    """The message the "Ask Lucy to review" button sends."""
    lines = [f"Please review my uncommitted changes in project \"{project}\" (branch {ch.get('branch') or '?'}).",
             "Point out bugs, risky or unclear parts, missing tests and anything that does not match the rest of the "
             "code. Say which file and line each point is about. Do not edit files unless I ask."]
    if ch.get("untracked"):
        lines.append("New files not added to git yet: " + ", ".join(ch["untracked"][:30])
                     + (" ..." if len(ch["untracked"]) > 30 else ""))
    if ch.get("stat"):
        lines.append("Summary:\n" + ch["stat"])
    if ch.get("diff"):
        lines.append("```diff\n" + ch["diff"].rstrip() + "\n```")
        if ch.get("truncated"):
            lines.append(f"(The diff was cut at {DIFF_MAX:,} characters; use the git tool to see the rest if needed.)")
    else:
        lines.append("(No tracked file changed; only the new files above.)")
    return "\n\n".join(lines)
