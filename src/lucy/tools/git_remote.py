"""git_remote: git over the network (clone, fetch, pull, push, remotes) with the user's saved GitHub / Hugging Face token.

Local git work (status, add, commit, branch, diff, log ...) is the existing `git` tool; this is the other half.

How the token is used, and why it can't leak:
  * It is handed to git through GIT_CONFIG_* environment variables as an `http.<host>/.extraheader`, scoped to
    https://github.com/ or https://huggingface.co/ only. It is NOT on the command line (visible in process lists and
    logs), NOT in the remote URL, NOT written to .git/config, and never sent to any other host.
  * Git Credential Manager is switched off for these calls (no pop-ups, nothing stored) and prompts are disabled.
  * Whatever git prints is scrubbed of the token before the model sees it.

Normal pushes only. A push can not delete or overwrite remote history through this tool: refspecs with + or : are
refused, and --force lives in `hub_admin` (action force_push), which asks the user first.

Long operations (a big clone, a push of model weights) don't hit the tool timeout: after ~100 s the git process keeps
running as a background job and the result tells the model to follow it with run_shell_command action 'poll'.
Requires git 2.31+ (any current Git for Windows) and git-lfs for repos that use LFS (most Hugging Face model repos).
"""
from __future__ import annotations

import base64
import json
import os
import re
import shutil
import subprocess
import urllib.request
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from urllib.parse import urlsplit

from lucy import paths as _paths

from . import _creds, jobs
from ._common import outside_root, resolve_path

HOSTS = {"github.com": "github", "huggingface.co": "huggingface"}
ACTIONS = ("clone", "fetch", "pull", "push", "remote", "identity")
_REF = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/\-]*$")
_LOOP_MARGIN = 10
_hf_users: Dict[str, str] = {}


class GitRemoteError(Exception):
    pass


# --------------------------------------------------------------------------------------- helpers
def _git() -> str:
    exe = shutil.which("git")
    if not exe:
        raise GitRemoteError("git is not installed or not on PATH (install Git for Windows).")
    return exe


def _clean_url(url: str) -> str:
    """Accept OWNER/NAME (-> github.com) or an https URL; drop any user:password@ part; refuse everything else."""
    u = str(url or "").strip()
    if re.fullmatch(r"[A-Za-z0-9_.\-]+/[A-Za-z0-9_.\-]+", u):
        u = f"https://github.com/{u}"
    parts = urlsplit(u)
    if parts.scheme != "https" or not parts.hostname:
        raise GitRemoteError("'url' must be an https:// link or OWNER/NAME for GitHub (ssh and other schemes are not "
                             "used here, so the saved token can be applied safely).")
    host = parts.hostname.lower() + (f":{parts.port}" if parts.port else "")
    return f"https://{host}{parts.path}" + (f"?{parts.query}" if parts.query else "")


def _hf_username(tok: str) -> str:
    if tok in _hf_users:
        return _hf_users[tok]
    name = "hf-user"
    try:
        req = urllib.request.Request("https://huggingface.co/api/whoami-v2", headers={"Authorization": f"Bearer {tok}",
                                                                                      "User-Agent": "Lucy-Core"})
        with urllib.request.urlopen(req, timeout=15) as r:                                  # noqa: S310
            name = str(json.loads(r.read().decode("utf-8")).get("name") or name)
    except Exception:                                                                       # noqa: BLE001
        pass
    _hf_users[tok] = name
    return name


def auth_env(host: str) -> Tuple[Dict[str, str], Optional[str], str]:
    """Environment for one git call against `host` -> (env, token or None, note)."""
    env = {"GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"}
    if not host:                                           # local-only call (remote -v, config): nothing to authenticate
        return env, None, ""
    svc = HOSTS.get((host or "").lower())
    if not svc:
        return env, None, f"(no saved token is used for {host}; only public repos will work)"
    tok, _src = _creds.get(svc)
    if not tok:
        return env, None, f"(no {_creds.SERVICES[svc]['label']} token is set: public repos only; add one in Settings > Connectors)"
    user = "x-access-token" if svc == "github" else _hf_username(tok)
    basic = base64.b64encode(f"{user}:{tok}".encode("utf-8")).decode("ascii")
    env.update({
        "GIT_CONFIG_COUNT": "2",
        "GIT_CONFIG_KEY_0": f"http.https://{host}/.extraheader",
        "GIT_CONFIG_VALUE_0": f"Authorization: Basic {basic}",
        "GIT_CONFIG_KEY_1": "credential.helper",          # reset: Git Credential Manager must not interfere or store it
        "GIT_CONFIG_VALUE_1": "",
    })
    return env, tok, ""


def _inside(p: Path, root: Path) -> bool:
    try:
        p.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def _repo_dir(args: dict, must_exist: bool = True) -> Path:
    raw = str(args.get("cwd") or "").strip()
    if not raw:
        raise GitRemoteError("'cwd' is required: the folder of the local repository.")
    p = resolve_path(raw)
    if p is None:
        raise GitRemoteError(outside_root(raw).removeprefix("Error: "))
    if must_exist and not (p / ".git").exists():
        raise GitRemoteError(f"{raw} is not a git repository (no .git folder). Clone one first, or create it with the git tool's init action.")
    return p


def _remote_name(args: dict) -> str:
    r = str(args.get("remote") or "origin").strip()
    if not _REF.match(r):
        raise GitRemoteError(f"bad remote name {r!r}")
    return r


def _remote_host(repo: Path, remote: str) -> str:
    try:
        out = subprocess.run([_git(), "-C", str(repo), "remote", "get-url", remote], capture_output=True, text=True,
                             timeout=10, stdin=subprocess.DEVNULL).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        out = ""
    if not out:
        raise GitRemoteError(f"the repository has no remote called '{remote}'. Add one with action 'remote' (sub 'add').")
    return (urlsplit(out).hostname or "").lower() if "://" in out else ""      # ssh / scp-style: no token injection


_HTTP_401 = re.compile(r"(?<![\w.-])401(?![\w.-])")   # a status code, not digits inside a path or a timestamp
_HTTP_403 = re.compile(r"(?<![\w.-])403(?![\w.-])")


def _hint(text: str, host: str) -> str:
    low = text.lower()
    svc = HOSTS.get(host)
    # "behind the remote" first: its message carries paths (temp folders, timestamps) where "401" used to be found
    if "non-fast-forward" in low or "fetch first" in low or ("rejected" in low and "behind" in low):
        return "\nHint: the remote has commits you don't have. Run pull first (then push again). Overwriting it is hub_admin force_push, which asks the user."
    if "authentication failed" in low or "invalid username or password" in low or _HTTP_401.search(low):
        return (f"\nHint: the saved token was rejected (expired or revoked). The user can replace it in Settings > Connectors "
                f"('{svc or 'github'}' row > Edit).")
    if _HTTP_403.search(low) or ("permission to" in low and "denied" in low) or "write access to repository not granted" in low:
        return "\nHint: the token is valid but lacks write access to this repository (scope 'repo' for classic tokens, or 'Contents: write' for fine-grained ones)."
    if "repository not found" in low or ("not found" in low and "remote" in low):
        return "\nHint: repository not found: wrong name, or a private repo the token can't see."
    if "tell me who you are" in low or "unable to auto-detect email" in low:
        return "\nHint: git doesn't know who the author is. Run this tool's 'identity' action (user_name, user_email), then commit again."
    if "git-lfs" in low or ("lfs" in low and "not found" in low):
        return "\nHint: this repo uses Git LFS: git-lfs must be installed (`git lfs install`)."
    return ""


def _cap() -> float:
    return max(5.0, float(os.environ.get("LUCY_TOOL_TIMEOUT", "120")) - _LOOP_MARGIN)


def run_git(argv_tail: List[str], cwd: Optional[Path], host: str, label: str, args: dict, ctx=None,
            env_extra: Optional[Dict[str, str]] = None) -> str:
    """Start git as a background-capable job, wait up to the tool timeout, return its (scrubbed) output."""
    env, tok, note = auth_env(host)
    env.update(env_extra or {})
    try:
        job = jobs.default.start([_git()] + argv_tail, str(cwd) if cwd else str(_paths.SAFE_ROOT), env, label, 3600)
    except jobs.JobError as e:
        return f"Error: could not start git: {e}"
    done = job.wait(_cap())
    text, skipped = job.read_new(8000)
    text = _creds.scrub(text, tok).strip()
    if not done:
        return (f"Still running as job #{job.id} ({label}). It keeps going in the background: check it with "
                f"run_shell_command action 'poll' job_id {job.id} (or 'kill' to stop it).\n{text}".rstrip())
    if job.returncode not in (0, None):
        return f"Error: {label} failed (exit code {job.returncode}).\n{text or '[no output]'}{_hint(text, host)}"
    return (text or "[done, no output]") + (f"\n{note}" if note else "")


# --------------------------------------------------------------------------------------- actions
def _clone(args: dict, ctx) -> str:
    url = _clean_url(args.get("url") or args.get("repo"))
    name = re.sub(r"\.git$", "", urlsplit(url).path.rstrip("/").split("/")[-1]) or "repo"
    raw = str(args.get("dest") or "").strip()
    dest = resolve_path(raw) if raw else _paths.SAFE_ROOT / "workspace" / name
    if dest is None:
        raise GitRemoteError(outside_root(raw).removeprefix("Error: "))
    if _inside(dest, _paths.ROOT):
        raise GitRemoteError("won't clone into Lucy Core's own folder (that would change the agent's own code).")
    if dest.exists() and any(dest.iterdir()):
        raise GitRemoteError(f"{dest} already exists and is not empty. Pick another 'dest', or use pull in that folder.")
    dest.parent.mkdir(parents=True, exist_ok=True)
    tail = ["clone", "--progress"]
    depth = args.get("depth")
    if depth not in (None, ""):
        tail += ["--depth", str(max(1, int(depth)))]
    if args.get("branch"):
        b = str(args["branch"]).strip()
        if not _REF.match(b):
            raise GitRemoteError(f"bad branch name {b!r}")
        tail += ["--branch", b]
    tail += ["--", url, str(dest)]
    host = urlsplit(url).hostname or ""
    out = run_git(tail, dest.parent, host, f"git clone {url}", args, ctx)
    if out.startswith(("Error", "Still running")):
        return out
    return f"Cloned {url} into {dest.as_posix()}.\n{out}".rstrip()


def _fetch(args: dict, ctx) -> str:
    repo, remote = _repo_dir(args), _remote_name(args)
    tail = ["fetch", remote] + (["--prune"] if args.get("prune") else []) + (["--tags"] if args.get("tags") else [])
    return run_git(tail, repo, _remote_host(repo, remote), f"git fetch {remote}", args, ctx)


def _pull(args: dict, ctx) -> str:
    repo, remote = _repo_dir(args), _remote_name(args)
    if _inside(repo, _paths.ROOT):
        raise GitRemoteError("won't pull into Lucy Core's own folder (that would change the agent's own code).")
    tail = ["pull", "--rebase" if args.get("rebase") else "--ff-only", remote]
    if args.get("branch"):
        b = str(args["branch"]).strip()
        if not _REF.match(b):
            raise GitRemoteError(f"bad branch name {b!r}")
        tail.append(b)
    return run_git(tail, repo, _remote_host(repo, remote), f"git pull {remote}", args, ctx)


def _push(args: dict, ctx) -> str:
    repo, remote = _repo_dir(args), _remote_name(args)
    b = str(args.get("branch") or "HEAD").strip()
    if b != "HEAD" and not _REF.match(b):
        raise GitRemoteError(f"bad branch name {b!r}: plain names only (no +, : or spaces). Overwriting remote history is hub_admin force_push.")
    tail = ["push"] + ([] if args.get("set_upstream") is False else ["-u"]) + (["--tags"] if args.get("tags") else []) + [remote, b]
    return run_git(tail, repo, _remote_host(repo, remote), f"git push {remote} {b}", args, ctx)


def _remote(args: dict, ctx) -> str:
    repo = _repo_dir(args)
    sub = str(args.get("sub") or "list").strip().lower()
    if sub == "list":
        return run_git(["remote", "-v"], repo, "", "git remote -v", args, ctx)
    name = _remote_name({"remote": args.get("name") or args.get("remote")})
    url = _clean_url(args.get("url"))
    if sub in ("add", "set_url"):
        tail = ["remote", "add", name, url] if sub == "add" else ["remote", "set-url", name, url]
        out = run_git(tail, repo, "", f"git remote {sub} {name}", args, ctx)
        if out.startswith(("Error", "Still running")):
            return out
        return f"Remote {name} -> {url}" + ("" if out.startswith("[done") else f"\n{out}")
    raise GitRemoteError("'sub' must be list, add or set_url (for add / set_url give 'name' and 'url').")


def _identity(args: dict, ctx) -> str:
    n, e = str(args.get("user_name") or "").strip(), str(args.get("user_email") or "").strip()
    if not n or not e:
        raise GitRemoteError("give both 'user_name' and 'user_email' (the author name and email for commits).")
    if args.get("cwd"):
        repo, scope = _repo_dir(args), []
    else:
        repo, scope = None, ["--global"]
    for key, val in (("user.name", n), ("user.email", e)):
        out = run_git(["config"] + scope + [key, val], repo, "", f"git config {key}", args, ctx)
        if out.startswith("Error"):
            return out
    return f"Commit author set to {n} <{e}> ({'this repository' if repo else 'all repositories on this PC'})."


_DISPATCH = {"clone": _clone, "fetch": _fetch, "pull": _pull, "push": _push, "remote": _remote, "identity": _identity}

SCHEMA = {
    "type": "function",
    "function": {
        "name": "git_remote",
        "description": (
            "git over the network with the user's saved GitHub / Hugging Face token: clone, fetch, pull, push, remote "
            "(list/add/set_url), identity (set commit author). Local commits, status, branches and diffs are the 'git' tool: "
            "commit there first, then push here. Works for github.com and huggingface.co repos (models, datasets, spaces). "
            "Long jobs continue in the background (poll them with run_shell_command). Force-push: hub_admin."),
        "parameters": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": list(ACTIONS)},
                "url": {"type": "string", "description": "clone / remote add: https link, or OWNER/NAME for GitHub."},
                "dest": {"type": "string", "description": "clone: folder to create (default: <home>/workspace/<repo name>)."},
                "cwd": {"type": "string", "description": "Folder of the local repository (fetch / pull / push / remote)."},
                "remote": {"type": "string", "description": "Remote name (default origin)."},
                "branch": {"type": "string", "description": "Branch (push default: the current branch)."},
                "depth": {"type": "integer", "description": "clone: shallow clone with this many commits."},
                "rebase": {"type": "boolean", "description": "pull: rebase instead of fast-forward only."},
                "set_upstream": {"type": "boolean", "description": "push: remember the branch (default true)."},
                "tags": {"type": "boolean", "description": "push / fetch: include tags."},
                "prune": {"type": "boolean", "description": "fetch: drop remote branches that were deleted."},
                "sub": {"type": "string", "enum": ["list", "add", "set_url"], "description": "remote: what to do."},
                "name": {"type": "string", "description": "remote add / set_url: the remote's name."},
                "user_name": {"type": "string", "description": "identity: author name."},
                "user_email": {"type": "string", "description": "identity: author email."},
            },
            "required": ["action"],
        },
    },
}


def handler(args: dict, ctx) -> str:
    args = args or {}
    action = str(args.get("action") or "").strip().lower()
    fn = _DISPATCH.get(action)
    if fn is None:
        return f"Error: unknown action {action!r}. Use one of: {', '.join(ACTIONS)}."
    try:
        return fn(args, ctx)
    except GitRemoteError as e:
        return f"Error: {e}"
    except (ValueError, TypeError) as e:
        return f"Error: bad argument ({e})."


TIER = "network"
LABEL = "run"
