"""github: the GitHub REST API as ONE tool with an `action` (a small model never juggles 30 tools).

Everything a developer does day to day runs without a prompt: create repos, read / write / delete FILES (each write
is a commit), branches, pull requests (incl. merge), issues, comments, releases, search, workflow runs.
The irreversible things (delete a repo / branch / tag / release, force-push, make a repo public, raw write calls to
any endpoint) live in `hub_admin` (tier exec -> the approval card), so one wrong guess can't wipe a project.
git over the wire (clone / fetch / pull / push) is `git_remote`.

The token comes from Settings > Connectors (row `github`), see _creds.py. It is only ever sent to api.github.com
(endpoints are checked, never a full URL), and scrubbed from everything the model sees.

TIER is "write" on purpose, not "network": the policy scans EVERY string argument of a network tool for URLs and
would deny a commit or an issue comment whose text merely mentions http://localhost:8080. That check exists to stop
the agent fetching internal addresses; this tool never fetches a URL the model supplies, only api.github.com.
"""
from __future__ import annotations

import base64
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Dict, Optional, Tuple

from ._common import outside_root, resolve_path
from . import _creds

API = "https://api.github.com"
UA = "Lucy-Core"
MAX_UPLOAD = 25 * 1024 * 1024            # contents API: bigger things go through git_remote push
MAX_READ = 12000

_REPO = re.compile(r"^[A-Za-z0-9_.\-]+/[A-Za-z0-9_.\-]+$")


class GhError(Exception):
    def __init__(self, status: int, message: str, headers: Optional[dict] = None):
        super().__init__(message)
        self.status, self.message, self.headers = status, message, headers or {}


# --------------------------------------------------------------------------------------- network seam
def _send(method: str, url: str, token: str, body: Optional[bytes], headers: Dict[str, str],
          timeout: float) -> Tuple[int, dict, bytes]:
    """The ONLY place that touches the network (tests replace it)."""
    h = {"Authorization": f"Bearer {token}", "User-Agent": UA, "X-GitHub-Api-Version": "2022-11-28", **headers}
    req = urllib.request.Request(url, data=body, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:                   # noqa: S310 - https only, see _url
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers or {}), e.read() or b""
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise GhError(0, f"network error talking to GitHub: {getattr(e, 'reason', e)}") from e


def _url(endpoint: str, params: Optional[dict] = None) -> str:
    """Endpoint like '/repos/o/r/issues' -> full URL. A full URL or a sneaky host is refused: the token goes to
    api.github.com and nowhere else."""
    ep = str(endpoint or "").strip()
    if not ep.startswith("/") or ep.startswith("//") or re.search(r"[\s\\@]|://", ep):
        raise GhError(0, f"bad endpoint {endpoint!r}: give a path that starts with '/', like /repos/OWNER/REPO/issues")
    url = API + ep
    q = {k: v for k, v in (params or {}).items() if v not in (None, "")}
    if q:
        url += ("&" if "?" in url else "?") + urllib.parse.urlencode(q)
    if urllib.parse.urlsplit(url).netloc != "api.github.com":
        raise GhError(0, "bad endpoint (wrong host)")
    return url


def api(method: str, endpoint: str, token: str, *, json_body: Any = None, params: Optional[dict] = None,
        raw: bool = False, timeout: float = 30) -> Tuple[Any, dict]:
    """-> (parsed JSON | bytes when raw | None, response headers). Raises GhError on HTTP errors."""
    url = _url(endpoint, params)
    body = json.dumps(json_body).encode("utf-8") if json_body is not None else None
    headers = {"Accept": "application/vnd.github.raw+json" if raw else "application/vnd.github+json"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    status, rh, data = _send(method.upper(), url, token, body, headers, timeout)
    if status >= 400:
        msg = ""
        try:
            j = json.loads(data.decode("utf-8", "replace"))
            msg = str(j.get("message") or "")
            errs = j.get("errors")
            if errs:
                msg += " " + json.dumps(errs)[:300]
        except (ValueError, AttributeError):
            msg = data.decode("utf-8", "replace")[:300]
        raise GhError(status, msg or f"HTTP {status}", rh)
    if raw:
        return data, rh
    if not data:
        return None, rh
    try:
        return json.loads(data.decode("utf-8")), rh
    except ValueError:
        return data.decode("utf-8", "replace"), rh


def error_text(e: GhError) -> str:
    low = e.message.lower()
    if e.status == 401 or "bad credentials" in low:
        return _creds.rejected("github", 401)
    if e.status == 403 and ("rate limit" in low or "abuse" in low):
        return f"Error: GitHub rate limit hit ({e.message}). Wait a bit and retry."
    if e.status == 403 or "resource not accessible" in low:
        return _creds.rejected("github", 403) + f" GitHub says: {e.message}"
    if e.status == 404:
        return ("Error: not found on GitHub. Check the name, or the token cannot see it (a private repo needs the "
                f"'repo' scope / repository access). GitHub says: {e.message}")
    if e.status == 0:
        return f"Error: {e.message}"
    return f"Error: GitHub returned {e.status}: {e.message}"


# --------------------------------------------------------------------------------------- argument helpers
def repo_arg(args: dict) -> str:
    r = str(args.get("repo") or "").strip()
    m = re.match(r"^(?:https?://github\.com/)?([^/\s]+/[^/\s]+?)(?:\.git)?/?$", r)
    if m:
        r = m.group(1)
    if not _REPO.match(r):
        raise GhError(0, "'repo' is required as OWNER/NAME (for example octocat/hello-world)")
    return r


def _int(v, default: Optional[int] = None) -> Optional[int]:
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def _num(args: dict) -> int:
    n = _int(args.get("number"))
    if not n or n < 1:
        raise GhError(0, "'number' (the issue / pull request number) is required")
    return n


def _need(args: dict, key: str, what: str = "") -> str:
    v = str(args.get(key) if args.get(key) is not None else "").strip()
    if not v:
        raise GhError(0, f"'{key}' is required" + (f" ({what})" if what else ""))
    return v


def _limit(args: dict, default: int = 20) -> int:
    return max(1, min(_int(args.get("limit"), default) or default, 100))


def repo_path_arg(args: dict, required: bool = True) -> str:
    p = str(args.get("repo_path") or "").strip().replace("\\", "/").strip("/")
    if required and not p:
        raise GhError(0, "'repo_path' is required: the file's path inside the repository, like src/app.py")
    if ".." in p.split("/"):
        raise GhError(0, "'repo_path' must not contain '..'")
    return p


def _q(s: str) -> str:
    return urllib.parse.quote(str(s), safe="/")


def _first_line(s: Any, n: int = 100) -> str:
    return str(s or "").strip().splitlines()[0][:n] if str(s or "").strip() else ""


def _repo_line(r: dict) -> str:
    vis = "private" if r.get("private") else "public"
    desc = _first_line(r.get("description"), 90)
    return f"{r.get('full_name')} [{vis}] *{r.get('stargazers_count', 0)}" + (f" - {desc}" if desc else "")


def _default_branch(repo: str, tok: str) -> str:
    info, _ = api("GET", f"/repos/{repo}", tok)
    return str((info or {}).get("default_branch") or "main")


def _file_sha(repo: str, rpath: str, branch: str, tok: str) -> Optional[str]:
    try:
        info, _ = api("GET", f"/repos/{repo}/contents/{_q(rpath)}", tok, params={"ref": branch or None})
    except GhError as e:
        if e.status == 404:
            return None
        raise
    return str(info.get("sha")) if isinstance(info, dict) else None


def _local_bytes(args: dict) -> Optional[bytes]:
    """`source` = a file on this PC to upload (checked against the file roots; the safety layer also blocks secrets)."""
    src = str(args.get("source") or "").strip()
    if not src:
        return None
    p = resolve_path(src)
    if p is None:
        raise GhError(0, outside_root(src).removeprefix("Error: "))
    if not p.is_file():
        raise GhError(0, f"file not found: {src}")
    if p.stat().st_size > MAX_UPLOAD:
        raise GhError(0, f"{src} is {p.stat().st_size // (1024 * 1024)} MB; the contents API takes up to "
                         f"{MAX_UPLOAD // (1024 * 1024)} MB. Use git_remote (commit locally, then push) for big files.")
    return p.read_bytes()


# --------------------------------------------------------------------------------------- actions
def _a_whoami(args, tok):
    me, h = api("GET", "/user", tok)
    scopes = h.get("X-OAuth-Scopes") or h.get("x-oauth-scopes")
    rate = h.get("X-RateLimit-Remaining") or h.get("x-ratelimit-remaining")
    kind = f"classic token, scopes: {scopes or '(none)'}" if scopes is not None else \
        "fine-grained token (permissions are set per repository on GitHub)"
    return (f"Logged in as {me.get('login')} ({me.get('name') or 'no display name'}); {kind}; "
            f"API calls left this hour: {rate or '?'}.")


def _a_repos(args, tok):
    owner = str(args.get("owner") or "").strip()
    ep = f"/users/{_q(owner)}/repos" if owner else "/user/repos"
    rows, _ = api("GET", ep, tok, params={"per_page": _limit(args, 30), "sort": "updated"})
    return "\n".join(_repo_line(r) for r in rows) or "No repositories."


def _a_repo_info(args, tok):
    repo = repo_arg(args)
    r, _ = api("GET", f"/repos/{repo}", tok)
    perm = r.get("permissions") or {}
    can = ", ".join(k for k in ("admin", "push", "pull") if perm.get(k)) or "unknown"
    return (f"{_repo_line(r)}\ndefault branch: {r.get('default_branch')}; forks {r.get('forks_count')}; open issues "
            f"{r.get('open_issues_count')}; size {r.get('size')} KB; last push {r.get('pushed_at')}\n"
            f"your access: {can}; archived: {bool(r.get('archived'))}; url: {r.get('html_url')}")


def _a_repo_create(args, tok):
    name = str(args.get("name") or "").strip() or (repo_arg(args).split("/")[1] if args.get("repo") else "")
    if not name:
        raise GhError(0, "'name' is required (the new repository's name)")
    body = {"name": name, "private": bool(args.get("private", True)), "auto_init": bool(args.get("auto_init", False))}
    if args.get("description"):
        body["description"] = str(args["description"])
    org = str(args.get("org") or "").strip()
    r, _ = api("POST", f"/orgs/{_q(org)}/repos" if org else "/user/repos", tok, json_body=body)
    return (f"Created {_repo_line(r)}\nclone url: {r.get('clone_url')}\n"
            + ("" if body["auto_init"] else "It is empty: push a local repo to it with git_remote, or add files with file_write."))


def _a_repo_update(args, tok):
    repo = repo_arg(args)
    body = {k: args[k] for k in ("description", "homepage", "default_branch") if args.get(k) not in (None, "")}
    if not body:
        raise GhError(0, "give at least one of: description, homepage, default_branch (visibility changes: hub_admin)")
    r, _ = api("PATCH", f"/repos/{repo}", tok, json_body=body)
    return f"Updated {_repo_line(r)} (default branch {r.get('default_branch')})."


def _a_files(args, tok):
    repo = repo_arg(args)
    p = repo_path_arg(args, required=False)
    info, _ = api("GET", f"/repos/{repo}/contents/{_q(p)}" if p else f"/repos/{repo}/contents", tok,
                  params={"ref": str(args.get("ref") or args.get("branch") or "") or None})
    if isinstance(info, dict):
        return f"{info.get('path')} (file, {info.get('size')} bytes, sha {str(info.get('sha'))[:7]})"
    rows = sorted(info, key=lambda x: (x.get("type") != "dir", str(x.get("name")).lower()))
    return "\n".join(f"{'[dir] ' if x.get('type') == 'dir' else ''}{x.get('path')}"
                     + (f"  ({x.get('size')} bytes)" if x.get("type") == "file" else "") for x in rows) or "(empty)"


def _a_file_read(args, tok):
    repo, p = repo_arg(args), repo_path_arg(args)
    data, _ = api("GET", f"/repos/{repo}/contents/{_q(p)}", tok, raw=True, timeout=60,
                  params={"ref": str(args.get("ref") or args.get("branch") or "") or None})
    if b"\x00" in data[:4096]:
        return f"{p} is a binary file ({len(data)} bytes); download it with git_remote clone / pull instead."
    text = data.decode("utf-8", "replace")
    return _creds.clip(text, MAX_READ)


def _a_file_write(args, tok):
    repo, p = repo_arg(args), repo_path_arg(args)
    raw = _local_bytes(args)
    if raw is None:
        if args.get("content") is None:
            raise GhError(0, "give 'content' (the new text) or 'source' (a file on this PC to upload)")
        raw = str(args["content"]).encode("utf-8")
        if len(raw) > MAX_UPLOAD:
            raise GhError(0, "content too large for the contents API; use git_remote")
    branch = str(args.get("branch") or "").strip()
    sha = _file_sha(repo, p, branch, tok)
    body: Dict[str, Any] = {"message": str(args.get("message") or "").strip() or (f"Update {p}" if sha else f"Add {p}"),
                            "content": base64.b64encode(raw).decode("ascii")}
    if branch:
        body["branch"] = branch
    if sha:
        body["sha"] = sha
    r, _ = api("PUT", f"/repos/{repo}/contents/{_q(p)}", tok, json_body=body, timeout=120)
    c = (r or {}).get("commit") or {}
    return (f"{'Updated' if sha else 'Created'} {p} in {repo}"
            f"{' on ' + branch if branch else ''}: commit {str(c.get('sha'))[:7]} {c.get('html_url') or ''}".rstrip())


def _a_file_delete(args, tok):
    repo, p = repo_arg(args), repo_path_arg(args)
    branch = str(args.get("branch") or "").strip()
    sha = _file_sha(repo, p, branch, tok)
    if not sha:
        raise GhError(0, f"{p} does not exist in {repo}" + (f" on {branch}" if branch else ""))
    body: Dict[str, Any] = {"message": str(args.get("message") or "").strip() or f"Delete {p}", "sha": sha}
    if branch:
        body["branch"] = branch
    r, _ = api("DELETE", f"/repos/{repo}/contents/{_q(p)}", tok, json_body=body)
    c = (r or {}).get("commit") or {}
    return f"Deleted {p} from {repo}: commit {str(c.get('sha'))[:7]} (history keeps the old version)."


def _a_branches(args, tok):
    repo = repo_arg(args)
    rows, _ = api("GET", f"/repos/{repo}/branches", tok, params={"per_page": _limit(args, 50)})
    return "\n".join(f"{b['name']}{' (protected)' if b.get('protected') else ''}  {str(b['commit']['sha'])[:7]}"
                     for b in rows) or "No branches."


def _a_branch_create(args, tok):
    repo = repo_arg(args)
    name = _need(args, "name", "the new branch name")
    base = str(args.get("ref") or "").strip() or _default_branch(repo, tok)
    ref, _ = api("GET", f"/repos/{repo}/git/ref/heads/{_q(base)}", tok)
    sha = ref["object"]["sha"]
    api("POST", f"/repos/{repo}/git/refs", tok, json_body={"ref": f"refs/heads/{name}", "sha": sha})
    return f"Created branch {name} from {base} ({sha[:7]}) in {repo}."


def _a_commits(args, tok):
    repo = repo_arg(args)
    rows, _ = api("GET", f"/repos/{repo}/commits", tok,
                  params={"per_page": _limit(args, 15), "sha": str(args.get("branch") or args.get("ref") or "") or None,
                          "path": repo_path_arg(args, required=False) or None})
    out = []
    for c in rows:
        m = c.get("commit") or {}
        out.append(f"{str(c.get('sha'))[:7]} {str((m.get('author') or {}).get('date', ''))[:10]} "
                   f"{(m.get('author') or {}).get('name', '?')}: {_first_line(m.get('message'))}")
    return "\n".join(out) or "No commits."


def _a_prs(args, tok):
    repo = repo_arg(args)
    rows, _ = api("GET", f"/repos/{repo}/pulls", tok,
                  params={"state": str(args.get("state") or "open"), "per_page": _limit(args)})
    return "\n".join(f"#{p['number']} [{p['state']}{' draft' if p.get('draft') else ''}] {p['title'][:90]} "
                     f"({p['head']['ref']} -> {p['base']['ref']}) by {p['user']['login']}" for p in rows) or "No pull requests."


def _a_pr_get(args, tok):
    repo, n = repo_arg(args), _num(args)
    p, _ = api("GET", f"/repos/{repo}/pulls/{n}", tok)
    return (f"#{p['number']} {p['title']} [{p['state']}{', merged' if p.get('merged') else ''}]\n"
            f"{p['head']['label']} -> {p['base']['label']}; mergeable: {p.get('mergeable')}; "
            f"+{p.get('additions')} -{p.get('deletions')} in {p.get('changed_files')} files; {p.get('html_url')}\n"
            f"{_creds.clip(p.get('body') or '(no description)', 3000)}")


def _a_pr_create(args, tok):
    repo = repo_arg(args)
    head = _need(args, "head", "the branch with your changes, or user:branch from a fork")
    base = str(args.get("base") or "").strip() or _default_branch(repo, tok)
    body = {"title": _need(args, "title"), "head": head, "base": base, "body": str(args.get("body") or ""),
            "draft": bool(args.get("draft", False))}
    p, _ = api("POST", f"/repos/{repo}/pulls", tok, json_body=body)
    return f"Opened PR #{p['number']} {p['title']} ({head} -> {base}): {p['html_url']}"


def _a_pr_merge(args, tok):
    repo, n = repo_arg(args), _num(args)
    method = str(args.get("method") or "merge").lower()
    if method not in ("merge", "squash", "rebase"):
        raise GhError(0, "'method' must be merge, squash or rebase")
    body: Dict[str, Any] = {"merge_method": method}
    if args.get("title"):
        body["commit_title"] = str(args["title"])
    r, _ = api("PUT", f"/repos/{repo}/pulls/{n}/merge", tok, json_body=body)
    return f"PR #{n}: {(r or {}).get('message', 'merged')} (sha {str((r or {}).get('sha'))[:7]})."


def _a_issues(args, tok):
    repo = repo_arg(args)
    rows, _ = api("GET", f"/repos/{repo}/issues", tok,
                  params={"state": str(args.get("state") or "open"), "per_page": _limit(args)})
    rows = [i for i in rows if "pull_request" not in i]
    return "\n".join(f"#{i['number']} [{i['state']}] {i['title'][:100]} by {i['user']['login']}"
                     + (f" labels: {', '.join(l['name'] for l in i['labels'])}" if i.get("labels") else "")
                     for i in rows) or "No issues."


def _a_issue_get(args, tok):
    repo, n = repo_arg(args), _num(args)
    i, _ = api("GET", f"/repos/{repo}/issues/{n}", tok)
    out = [f"#{i['number']} {i['title']} [{i['state']}] by {i['user']['login']}\n{_creds.clip(i.get('body') or '(no text)', 3000)}"]
    if i.get("comments"):
        cs, _ = api("GET", f"/repos/{repo}/issues/{n}/comments", tok, params={"per_page": 8})
        out += [f"--- {c['user']['login']}: {_creds.clip(c.get('body') or '', 800)}" for c in cs]
    return "\n".join(out)


def _a_issue_create(args, tok):
    repo = repo_arg(args)
    body: Dict[str, Any] = {"title": _need(args, "title"), "body": str(args.get("body") or "")}
    labels = _creds.as_list(args.get("labels"))
    if labels:
        body["labels"] = labels
    i, _ = api("POST", f"/repos/{repo}/issues", tok, json_body=body)
    return f"Opened issue #{i['number']} {i['title']}: {i['html_url']}"


def _a_issue_comment(args, tok):
    repo, n = repo_arg(args), _num(args)
    c, _ = api("POST", f"/repos/{repo}/issues/{n}/comments", tok, json_body={"body": _need(args, "body")})
    return f"Commented on #{n}: {c.get('html_url')}"


def _a_issue_update(args, tok):
    repo, n = repo_arg(args), _num(args)
    body = {k: args[k] for k in ("title", "body", "state") if args.get(k) not in (None, "")}
    if body.get("state") not in (None, "open", "closed"):
        raise GhError(0, "'state' must be open or closed")
    if not body:
        raise GhError(0, "give at least one of: title, body, state")
    i, _ = api("PATCH", f"/repos/{repo}/issues/{n}", tok, json_body=body)       # works for pull requests too
    return f"#{i['number']} is now {i['state']}: {i['html_url']}"


def _a_releases(args, tok):
    repo = repo_arg(args)
    rows, _ = api("GET", f"/repos/{repo}/releases", tok, params={"per_page": _limit(args, 10)})
    return "\n".join(f"{r['tag_name']} {r.get('name') or ''} [{'draft' if r['draft'] else 'pre' if r['prerelease'] else 'release'}] "
                     f"{str(r.get('published_at') or '')[:10]}" for r in rows) or "No releases."


def _a_release_create(args, tok):
    repo = repo_arg(args)
    tag = str(args.get("tag") or args.get("name") or "").strip()
    if not tag:
        raise GhError(0, "'tag' is required, like v1.0.0")
    body = {"tag_name": tag, "name": str(args.get("title") or tag), "body": str(args.get("body") or ""),
            "draft": bool(args.get("draft", False)), "prerelease": bool(args.get("prerelease", False))}
    if args.get("branch"):
        body["target_commitish"] = str(args["branch"])
    r, _ = api("POST", f"/repos/{repo}/releases", tok, json_body=body)
    return f"Created release {r['tag_name']}: {r['html_url']}"


def _a_search(args, tok):
    kind = {"repo": "repositories", "repos": "repositories", "repositories": "repositories", "code": "code",
            "issue": "issues", "issues": "issues", "user": "users", "users": "users"}.get(str(args.get("kind") or "repos").lower())
    if not kind:
        raise GhError(0, "'kind' must be repos, code, issues or users")
    res, _ = api("GET", f"/search/{kind}", tok, params={"q": _need(args, "query"), "per_page": _limit(args, 10)})
    items = (res or {}).get("items") or []
    if kind == "repositories":
        lines = [_repo_line(r) for r in items]
    elif kind == "code":
        lines = [f"{r['repository']['full_name']}:{r['path']}" for r in items]
    elif kind == "issues":
        lines = [f"{r['repository_url'].split('/repos/')[-1]}#{r['number']} [{r['state']}] {r['title'][:90]}" for r in items]
    else:
        lines = [f"{r['login']} ({r['type']})" for r in items]
    return f"{(res or {}).get('total_count', 0)} results\n" + "\n".join(lines)


def _a_fork(args, tok):
    repo = repo_arg(args)
    body = {"organization": str(args["org"])} if args.get("org") else {}
    r, _ = api("POST", f"/repos/{repo}/forks", tok, json_body=body or None)
    return f"Fork requested: {r.get('full_name')} ({r.get('html_url')}). GitHub finishes it in the background."


def _a_workflow_runs(args, tok):
    repo = repo_arg(args)
    res, _ = api("GET", f"/repos/{repo}/actions/runs", tok, params={"per_page": _limit(args, 10), "branch": args.get("branch") or None})
    return "\n".join(f"#{r['run_number']} {r['name']} [{r['status']}/{r.get('conclusion') or '-'}] {r['head_branch']} {r['html_url']}"
                     for r in (res or {}).get("workflow_runs", [])) or "No workflow runs."


def _a_api_get(args, tok):
    data, _ = api("GET", _need(args, "endpoint", "like /repos/OWNER/REPO/actions/runs"), tok)
    return _creds.clip(json.dumps(data, indent=1, ensure_ascii=False) if not isinstance(data, str) else data, MAX_READ)


ACTIONS: Dict[str, Callable[[dict, str], str]] = {
    "whoami": _a_whoami, "repos": _a_repos, "repo_info": _a_repo_info, "repo_create": _a_repo_create,
    "repo_update": _a_repo_update, "files": _a_files, "file_read": _a_file_read, "file_write": _a_file_write,
    "file_delete": _a_file_delete, "branches": _a_branches, "branch_create": _a_branch_create, "commits": _a_commits,
    "prs": _a_prs, "pr_get": _a_pr_get, "pr_create": _a_pr_create, "pr_merge": _a_pr_merge, "issues": _a_issues,
    "issue_get": _a_issue_get, "issue_create": _a_issue_create, "issue_comment": _a_issue_comment,
    "issue_update": _a_issue_update, "releases": _a_releases, "release_create": _a_release_create,
    "search": _a_search, "fork": _a_fork, "workflow_runs": _a_workflow_runs, "api_get": _a_api_get,
}
# Their output is other people's text (issue bodies, READMEs, commit messages): framed as untrusted data.
READS = {"repos", "repo_info", "files", "file_read", "branches", "commits", "prs", "pr_get", "issues", "issue_get",
         "releases", "search", "workflow_runs", "api_get"}

SCHEMA = {
    "type": "function",
    "function": {
        "name": "github",
        "description": (
            "GitHub (API, uses the user's saved token). Actions: whoami (check login + token scopes), repos, repo_info, "
            "repo_create, repo_update, files (list a folder), file_read, file_write (create/update a file = a commit), "
            "file_delete, branches, branch_create, commits, prs, pr_get, pr_create, pr_merge, issues, issue_get, "
            "issue_create, issue_comment, issue_update (close/reopen issues and PRs), releases, release_create, search, "
            "fork, workflow_runs, api_get (any read-only endpoint). For clone/pull/push use git_remote. Deleting a repo/"
            "branch, force-push, making a repo public: hub_admin."),
        "parameters": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": list(ACTIONS), "description": "What to do."},
                "repo": {"type": "string", "description": "OWNER/NAME, or a github.com URL."},
                "repo_path": {"type": "string", "description": "A file or folder path INSIDE the repo, like src/app.py."},
                "content": {"type": "string", "description": "file_write: the new text of the file."},
                "source": {"type": "string", "description": "file_write: a file on this PC to upload instead of 'content'."},
                "message": {"type": "string", "description": "Commit message."},
                "branch": {"type": "string", "description": "Branch to read from / commit to (default: the repo's default)."},
                "ref": {"type": "string", "description": "Branch, tag or commit to read; for branch_create the branch to start from."},
                "name": {"type": "string", "description": "repo_create / branch_create: the new name."},
                "title": {"type": "string", "description": "Title of a PR, issue or release."},
                "body": {"type": "string", "description": "Text of a PR, issue, comment or release."},
                "number": {"type": "integer", "description": "Issue or PR number."},
                "head": {"type": "string", "description": "pr_create: the branch with the changes."},
                "base": {"type": "string", "description": "pr_create: the branch to merge into (default: the repo's default)."},
                "method": {"type": "string", "enum": ["merge", "squash", "rebase"], "description": "pr_merge style."},
                "state": {"type": "string", "enum": ["open", "closed", "all"], "description": "Filter (prs/issues) or new state (issue_update)."},
                "tag": {"type": "string", "description": "release_create: tag like v1.0.0."},
                "kind": {"type": "string", "enum": ["repos", "code", "issues", "users"], "description": "search: what to look for."},
                "query": {"type": "string", "description": "search text (GitHub search syntax works)."},
                "endpoint": {"type": "string", "description": "api_get: path starting with /, like /repos/OWNER/REPO/actions/runs."},
                "private": {"type": "boolean", "description": "repo_create: private (default true)."},
                "description": {"type": "string", "description": "repo_create / repo_update description."},
                "org": {"type": "string", "description": "Organisation (repo_create, fork)."},
                "owner": {"type": "string", "description": "repos: list another user's or organisation's repos."},
                "labels": {"type": "array", "items": {"type": "string"}, "description": "issue_create labels."},
                "draft": {"type": "boolean"}, "prerelease": {"type": "boolean"}, "auto_init": {"type": "boolean"},
                "limit": {"type": "integer", "description": "Max rows (default 20, max 100)."},
            },
            "required": ["action"],
        },
    },
}


def handler(args: dict, ctx) -> str:
    args = args or {}
    action = str(args.get("action") or "").strip().lower()
    fn = ACTIONS.get(action)
    if fn is None:
        return f"Error: unknown action {action!r}. Use one of: {', '.join(ACTIONS)}."
    tok, _src = _creds.get("github")
    if not tok:
        return _creds.missing("github")
    try:
        out = fn(args, tok)
    except GhError as e:
        return _creds.scrub(error_text(e) if e.status else f"Error: {e.message}", tok)
    out = _creds.scrub(out, tok)
    return _creds.untrusted(ctx, "github", out) if action in READS else out


TIER = "write"
LABEL = "github"
