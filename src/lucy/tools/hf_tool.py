"""hf: the Hugging Face Hub (models, datasets, spaces) as ONE tool with an `action`.

Search, inspect, read, download, create repos, upload files and folders (each upload is a commit), delete files,
branches and tags. Irreversible things (delete a repo / branch / tag, make a repo public, raw write calls) live in
`hub_admin`, which asks the user first. git-style clone / push of a Hub repo also works through `git_remote`.

Uses the official `huggingface_hub` package (it handles LFS / Xet for big model files); the token is passed to it
explicitly from Settings > Connectors (row `huggingface`, see _creds.py) and never put in the environment.
Uploads and downloads can take minutes: they run on a worker thread, and if they outlast the tool timeout the result
says "still running as op #N", which the model follows with action 'status'.

TIER is "write" (like github): the policy would otherwise scan every text argument for localhost-style URLs.
"""
from __future__ import annotations

import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from lucy import paths as _paths

from . import _creds
from ._common import outside_root, resolve_path

BASE = "https://huggingface.co"
UA = "Lucy-Core"
KINDS = {"model": "model", "models": "model", "dataset": "dataset", "datasets": "dataset", "space": "space", "spaces": "space"}
_LOOP_MARGIN = 10
_BIG_READ = 2 * 1024 * 1024
_REPO = re.compile(r"^[A-Za-z0-9_.\-]+(/[A-Za-z0-9_.\-]+)?$")


class HfToolError(Exception):
    def __init__(self, message: str, status: int = 0):
        super().__init__(message)
        self.status = status


# --------------------------------------------------------------------------------------- plumbing
def _hub():
    try:
        import huggingface_hub                                                          # noqa: F401
        return huggingface_hub
    except ImportError as e:
        raise HfToolError("the 'huggingface_hub' package is not installed in Lucy's Python. Install it with: "
                          f"\"{sys.executable}\" -m pip install -U huggingface_hub") from e


def _api(tok: str):
    return _hub().HfApi(token=tok)


def _status_of(e: BaseException) -> int:
    resp = getattr(e, "response", None)
    return int(getattr(resp, "status_code", 0) or 0)


def error_text(e: BaseException) -> str:
    if isinstance(e, HfToolError):
        return f"Error: {e}"
    status, name, msg = _status_of(e), type(e).__name__, str(e).splitlines()[0][:300] if str(e) else ""
    if status == 401 or name == "LocalTokenNotFoundError":
        return _creds.rejected("huggingface", 401)
    if name == "GatedRepoError" or (status == 403 and "gated" in str(e).lower()):
        return ("Error: this is a gated repository: the user must accept its terms on the model page "
                "(huggingface.co/<repo>) with the account that owns the token, then retry.")
    if status == 403:
        return _creds.rejected("huggingface", 403) + f" Hub says: {msg}"
    if name in ("RepositoryNotFoundError", "RevisionNotFoundError", "EntryNotFoundError") or status == 404:
        return (f"Error: not found on the Hub ({name}). Check the repo id / kind / path / revision; a private repo "
                f"is only visible with a token that has access. {msg}")
    return f"Error: {name}: {msg}"


def _kind(args: dict, default: str = "model") -> str:
    k = str(args.get("kind") or default).strip().lower()
    if k not in KINDS:
        raise HfToolError("'kind' must be model, dataset or space")
    return KINDS[k]


def _repo_id(args: dict, api=None, create: bool = False) -> str:
    r = str(args.get("repo") or "").strip()
    m = re.match(r"^(?:https?://huggingface\.co/)?(?:datasets/|spaces/)?([^/\s]+(?:/[^/\s]+)?)/?$", r)
    if m:
        r = m.group(1)
    if not r or not _REPO.match(r):
        raise HfToolError("'repo' is required, like username/model-name")
    if "/" not in r:
        if not (create and api):
            raise HfToolError("'repo' must be username/name")
        r = f"{api.whoami()['name']}/{r}"
    return r


def _rev(args: dict, key: str = "ref") -> Optional[str]:
    v = str(args.get(key) or args.get("branch") or "").strip()
    return v or None


def _rpath(args: dict, required: bool = True) -> str:
    p = str(args.get("repo_path") or "").strip().replace("\\", "/").strip("/")
    if required and not p:
        raise HfToolError("'repo_path' is required: the file's path inside the repo, like config.json")
    if ".." in p.split("/"):
        raise HfToolError("'repo_path' must not contain '..'")
    return p


def _limit(args: dict, default: int = 20) -> int:
    try:
        return max(1, min(int(args.get("limit") or default), 100))
    except (TypeError, ValueError):
        return default


def _local(args: dict, key: str) -> Path:
    raw = str(args.get(key) or "").strip()
    if not raw:
        raise HfToolError(f"'{key}' is required")
    p = resolve_path(raw)
    if p is None:
        raise HfToolError(outside_root(raw).removeprefix("Error: "))
    return p


def _fmt_size(n: Optional[int]) -> str:
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return ""


def _tree_size(p: Path) -> Tuple[int, int]:
    if p.is_file():
        return 1, p.stat().st_size
    files = [f for f in p.rglob("*") if f.is_file() and ".cache" not in f.parts]
    return len(files), sum(f.stat().st_size for f in files)


# --------------------------------------------------------------------------------------- background ops
_OPS: Dict[int, dict] = {}
_OPS_LOCK = threading.Lock()
_OP_IDS = iter(range(1, 10 ** 9))


def _cap() -> float:
    """How long a foreground call waits before an operation is handed over to the background."""
    return max(5.0, float(os.environ.get("LUCY_TOOL_TIMEOUT", "120")) - _LOOP_MARGIN)


def run_bg(label: str, fn: Callable[[], str], tok: str) -> str:
    """Run fn on a worker thread; wait up to the tool timeout; else hand back an op id for action 'status'."""
    with _OPS_LOCK:
        oid = next(_OP_IDS)
        op = {"id": oid, "label": label, "started": time.time(), "done": threading.Event(), "result": None}
        _OPS[oid] = op
        for k in [k for k, v in _OPS.items() if v["done"].is_set() and time.time() - v["started"] > 3600]:
            _OPS.pop(k, None)

    def work():
        try:
            op["result"] = fn()
        except BaseException as e:                                                      # noqa: BLE001
            op["result"] = error_text(e)
        finally:
            op["result"] = _creds.scrub(str(op["result"]), tok)
            op["done"].set()

    threading.Thread(target=work, daemon=True, name=f"hf-op-{oid}").start()
    if op["done"].wait(_cap()):
        return op["result"]
    return (f"Still running as op #{oid} ({label}). It continues in the background: check it with action 'status' "
            f"(op_id {oid}).")


def _a_status(args, tok):
    if not args.get("op_id"):
        rows = [f"#{o['id']} [{'done' if o['done'].is_set() else 'running ' + str(int(time.time() - o['started'])) + 's'}] {o['label']}"
                for o in _OPS.values()]
        return "\n".join(rows) or "No background operations."
    try:
        op = _OPS.get(int(args["op_id"]))
    except (TypeError, ValueError):
        op = None
    if not op:
        raise HfToolError(f"no operation #{args.get('op_id')}. Use action 'status' without op_id to list them.")
    op["done"].wait(min(30, max(0, int(args.get("wait") or 0))))
    if not op["done"].is_set():
        return f"Op #{op['id']} ({op['label']}) is still running ({int(time.time() - op['started'])}s)."
    return f"Op #{op['id']} finished:\n{op['result']}"


# --------------------------------------------------------------------------------------- actions
def _a_whoami(args, tok):
    me = _api(tok).whoami()
    orgs = ", ".join(o.get("name", "?") for o in me.get("orgs", []) or []) or "none"
    tk = ((me.get("auth") or {}).get("accessToken") or {})
    role = tk.get("role") or ("fine-grained" if tk.get("fineGrained") else "unknown")
    return f"Logged in as {me.get('name')} ({me.get('type', 'user')}); orgs: {orgs}; token role: {role}."


def _a_search(args, tok):
    api, kind, q = _api(tok), _kind(args), str(args.get("query") or "").strip()
    if not q:
        raise HfToolError("'query' is required")
    fn = {"model": api.list_models, "dataset": api.list_datasets, "space": api.list_spaces}[kind]
    rows = []
    for i, m in enumerate(fn(search=q, limit=_limit(args, 10))):
        rows.append(f"{m.id}  downloads {getattr(m, 'downloads', '-')}  likes {getattr(m, 'likes', '-')}"
                    + (f"  [{getattr(m, 'pipeline_tag', '')}]" if getattr(m, "pipeline_tag", None) else ""))
        if i >= _limit(args, 10):
            break
    return "\n".join(rows) or "No results."


def _a_repo_info(args, tok):
    api, kind = _api(tok), _kind(args)
    rid = _repo_id(args)
    i = api.repo_info(rid, repo_type=kind, revision=_rev(args))
    files = [s.rfilename for s in (getattr(i, "siblings", None) or [])]
    return (f"{i.id} [{kind}, {'private' if i.private else 'public'}{', gated' if getattr(i, 'gated', False) else ''}]\n"
            f"sha {str(i.sha)[:7]}; updated {getattr(i, 'last_modified', '?')}; downloads {getattr(i, 'downloads', '-')}; "
            f"likes {getattr(i, 'likes', '-')}\ntags: {', '.join((getattr(i, 'tags', None) or [])[:12])}\n"
            f"{len(files)} files: {', '.join(files[:25])}{' ...' if len(files) > 25 else ''}")


def _a_files(args, tok):
    api, kind = _api(tok), _kind(args)
    names = api.list_repo_files(_repo_id(args), repo_type=kind, revision=_rev(args))
    prefix = _rpath(args, required=False)
    if prefix:
        names = [n for n in names if n == prefix or n.startswith(prefix.rstrip("/") + "/")]
    shown = names[:200]
    return "\n".join(shown) + (f"\n[... {len(names) - 200} more ...]" if len(names) > 200 else "") if names else "No files."


def _a_file_read(args, tok):
    hub, api, kind = _hub(), _api(tok), _kind(args)
    rid, p, rev = _repo_id(args), _rpath(args), _rev(args)
    try:
        info = api.get_paths_info(rid, [p], repo_type=kind, revision=rev)
        size = getattr(info[0], "size", None) if info else None
    except Exception:                                                                    # noqa: BLE001
        size = None
    if size and size > _BIG_READ:
        return f"{p} is {_fmt_size(size)}: too big to read here. Use action 'download' to save it to disk."
    path = hub.hf_hub_download(rid, p, repo_type=kind, revision=rev, token=tok)
    data = Path(path).read_bytes()[:_BIG_READ]
    if b"\x00" in data[:4096]:
        return f"{p} is a binary file ({_fmt_size(len(data))}); use action 'download'."
    return _creds.clip(data.decode("utf-8", "replace"), 12000)


def _a_download(args, tok):
    hub, kind = _hub(), _kind(args)
    rid, rev = _repo_id(args), _rev(args)
    raw = str(args.get("dest") or "").strip()
    dest = resolve_path(raw) if raw else _paths.SAFE_ROOT / "Downloads" / "hf_cache" / rid.replace("/", "__")
    if dest is None:
        raise HfToolError(outside_root(raw).removeprefix("Error: "))
    p = _rpath(args, required=False)
    allow, ignore = _creds.as_list(args.get("allow")), _creds.as_list(args.get("ignore"))

    def job() -> str:
        if p:
            out = hub.hf_hub_download(rid, p, repo_type=kind, revision=rev, local_dir=str(dest), token=tok)
            where = Path(out)
        else:
            out = hub.snapshot_download(rid, repo_type=kind, revision=rev, local_dir=str(dest), token=tok,
                                        allow_patterns=allow or None, ignore_patterns=ignore or None)
            where = Path(out)
        n, size = _tree_size(where)
        return f"Downloaded {rid}{'/' + p if p else ''} to {where.as_posix()} ({n} file{'s' if n != 1 else ''}, {_fmt_size(size)})."

    return run_bg(f"download {rid}", job, tok)


def _a_repo_create(args, tok):
    api, kind = _api(tok), _kind(args)
    rid = _repo_id(args, api, create=True)
    kw: Dict[str, Any] = {"repo_type": kind, "private": bool(args.get("private", True)), "exist_ok": bool(args.get("exist_ok", False))}
    if kind == "space":
        kw["space_sdk"] = str(args.get("space_sdk") or "gradio")
    url = api.create_repo(rid, **kw)
    return f"Created {kind} repo {rid} ({'private' if kw['private'] else 'public'}): {url}"


def _a_upload(args, tok):
    api, kind = _api(tok), _kind(args)
    rid, src = _repo_id(args), _local(args, "source")
    if not src.exists():
        raise HfToolError(f"not found: {args.get('source')}")
    rev = str(args.get("branch") or "").strip() or None
    msg = str(args.get("message") or "").strip() or f"Upload {src.name} with Lucy"
    pr = bool(args.get("create_pr", False))
    allow, ignore = _creds.as_list(args.get("allow")), _creds.as_list(args.get("ignore"))
    in_repo = _rpath(args, required=False)
    n, size = _tree_size(src)

    def job() -> str:
        if src.is_dir():
            res = api.upload_folder(folder_path=str(src), path_in_repo=in_repo or None, repo_id=rid, repo_type=kind,
                                    revision=rev, commit_message=msg, create_pr=pr,
                                    allow_patterns=allow or None, ignore_patterns=(ignore or []) + [".git/*", "__pycache__/*"])
        else:
            res = api.upload_file(path_or_fileobj=str(src), path_in_repo=in_repo or src.name, repo_id=rid, repo_type=kind,
                                  revision=rev, commit_message=msg, create_pr=pr)
        return f"Uploaded {n} file{'s' if n != 1 else ''} ({_fmt_size(size)}) to {kind} {rid}: {getattr(res, 'commit_url', res)}"

    return run_bg(f"upload {src.name} -> {rid}", job, tok)


def _a_file_delete(args, tok):
    api, kind = _api(tok), _kind(args)
    rid, p = _repo_id(args), _rpath(args)
    rev = str(args.get("branch") or "").strip() or None
    msg = str(args.get("message") or "").strip() or f"Delete {p}"
    if args.get("is_folder"):
        api.delete_folder(p, repo_id=rid, repo_type=kind, revision=rev, commit_message=msg)
    else:
        api.delete_file(p, repo_id=rid, repo_type=kind, revision=rev, commit_message=msg)
    return f"Deleted {p} from {rid} (the repo history keeps the earlier version)."


def _a_branches(args, tok):
    refs = _api(tok).list_repo_refs(_repo_id(args), repo_type=_kind(args))
    return ("branches: " + ", ".join(b.name for b in refs.branches)) + ("\ntags: " + ", ".join(t.name for t in refs.tags) if refs.tags else "")


def _a_branch_create(args, tok):
    name = str(args.get("name") or "").strip()
    if not name:
        raise HfToolError("'name' is required (the new branch)")
    _api(tok).create_branch(_repo_id(args), branch=name, revision=_rev(args), repo_type=_kind(args))
    return f"Created branch {name} in {args.get('repo')}."


def _a_tag_create(args, tok):
    tag = str(args.get("tag") or args.get("name") or "").strip()
    if not tag:
        raise HfToolError("'tag' is required, like v1.0")
    _api(tok).create_tag(_repo_id(args), tag=tag, revision=_rev(args), tag_message=str(args.get("message") or "") or None,
                         repo_type=_kind(args))
    return f"Created tag {tag} in {args.get('repo')}."


def _a_commits(args, tok):
    rows = _api(tok).list_repo_commits(_repo_id(args), repo_type=_kind(args), revision=_rev(args))
    return "\n".join(f"{c.commit_id[:7]} {str(c.created_at)[:10]} {c.title[:90]}" for c in rows[:_limit(args, 15)]) or "No commits."


def hf_url(endpoint: str) -> str:
    ep = str(endpoint or "").strip()
    if not ep.startswith("/") or ep.startswith("//") or re.search(r"[\s\\@]|://", ep):
        raise HfToolError(f"bad endpoint {endpoint!r}: give a path that starts with '/', like /api/models/USER/NAME")
    url = BASE + ep
    if urllib.parse.urlsplit(url).netloc != "huggingface.co":
        raise HfToolError("bad endpoint (wrong host)")
    return url


def _send(method: str, url: str, tok: str, body: Optional[bytes]) -> Tuple[int, bytes]:
    """The only raw network call of this module (tests replace it)."""
    h = {"Authorization": f"Bearer {tok}", "User-Agent": UA, "Accept": "application/json"}
    if body is not None:
        h["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:                               # noqa: S310
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read() or b""
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise HfToolError(f"network error talking to the Hub: {getattr(e, 'reason', e)}") from e


def raw_api(method: str, endpoint: str, tok: str, json_body: Any = None) -> str:
    status, data = _send(method.upper(), hf_url(endpoint), tok, json.dumps(json_body).encode("utf-8") if json_body is not None else None)
    text = data.decode("utf-8", "replace")
    if status >= 400:
        raise HfToolError(f"the Hub returned {status}: {text[:300]}", status)
    try:
        return _creds.clip(json.dumps(json.loads(text), indent=1, ensure_ascii=False), 12000) if text.strip() else f"OK ({status})"
    except ValueError:
        return _creds.clip(text, 12000)


def _a_api_get(args, tok):
    ep = str(args.get("endpoint") or "").strip()
    if not ep:
        raise HfToolError("'endpoint' is required, like /api/models/USER/NAME")
    return raw_api("GET", ep, tok)


ACTIONS: Dict[str, Callable[[dict, str], str]] = {
    "whoami": _a_whoami, "search": _a_search, "repo_info": _a_repo_info, "files": _a_files, "file_read": _a_file_read,
    "download": _a_download, "repo_create": _a_repo_create, "upload": _a_upload, "file_delete": _a_file_delete,
    "branches": _a_branches, "branch_create": _a_branch_create, "tag_create": _a_tag_create, "commits": _a_commits,
    "status": _a_status, "api_get": _a_api_get,
}
READS = {"search", "repo_info", "files", "file_read", "branches", "commits", "api_get"}

SCHEMA = {
    "type": "function",
    "function": {
        "name": "hf",
        "description": (
            "Hugging Face Hub (models, datasets, spaces) with the user's saved token. Actions: whoami, search, repo_info, "
            "files, file_read, download (a file or the whole repo to disk), repo_create, upload (a file or folder from this "
            "PC = a commit), file_delete, branches, branch_create, tag_create, commits, status (follow a long upload/download), "
            "api_get (read-only endpoint). Deleting a repo/branch/tag, making a repo public: hub_admin."),
        "parameters": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": list(ACTIONS), "description": "What to do."},
                "repo": {"type": "string", "description": "username/name (a bare name means the token owner's namespace when creating)."},
                "kind": {"type": "string", "enum": ["model", "dataset", "space"], "description": "Repo type (default model)."},
                "repo_path": {"type": "string", "description": "A file or folder path INSIDE the repo; for upload, where it goes."},
                "source": {"type": "string", "description": "upload: file or folder on this PC."},
                "dest": {"type": "string", "description": "download: local folder (default <home>/Downloads/hf_cache/<repo>)."},
                "message": {"type": "string", "description": "Commit message (upload, file_delete, tag_create)."},
                "branch": {"type": "string", "description": "Branch to commit to (default main)."},
                "ref": {"type": "string", "description": "Branch, tag or commit to read; branch_create / tag_create: where to start."},
                "name": {"type": "string", "description": "branch_create / tag_create: the new name."},
                "tag": {"type": "string"},
                "query": {"type": "string", "description": "search text."},
                "private": {"type": "boolean", "description": "repo_create: private (default true)."},
                "space_sdk": {"type": "string", "enum": ["gradio", "streamlit", "docker", "static"], "description": "repo_create for spaces."},
                "allow": {"type": "string", "description": "download / upload: only files matching these patterns, comma separated (e.g. *.gguf,*.json)."},
                "ignore": {"type": "string", "description": "download / upload: skip files matching these patterns."},
                "is_folder": {"type": "boolean", "description": "file_delete: repo_path is a folder."},
                "create_pr": {"type": "boolean", "description": "upload: open a pull request instead of committing directly."},
                "endpoint": {"type": "string", "description": "api_get: path like /api/models/USER/NAME."},
                "op_id": {"type": "integer", "description": "status: the operation number."},
                "limit": {"type": "integer", "description": "Max rows (default 20)."},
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
    tok, _src = _creds.get("huggingface")
    if not tok:
        return _creds.missing("huggingface")
    try:
        out = fn(args, tok)
    except BaseException as e:                                                           # noqa: BLE001
        if isinstance(e, (KeyboardInterrupt, SystemExit)):
            raise
        return _creds.scrub(error_text(e), tok)
    out = _creds.scrub(str(out), tok)
    return _creds.untrusted(ctx, "huggingface", out) if action in READS else out


TIER = "write"
LABEL = "hugging face"
