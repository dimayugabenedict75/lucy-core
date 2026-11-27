"""hub_admin: the irreversible / far-reaching GitHub and Hugging Face actions, kept apart on purpose.

`github`, `hf` and `git_remote` do everything a developer does all day (create, commit, push, upload, merge ...)
without asking. THIS tool is for what can't be undone or can expose things, so it runs at tier "exec": the
user gets the approval card (with "Always allow this session") before each call:

    delete a repository / branch / tag / release      force-push (overwrites remote history)
    make a repository public or private               raw API calls with any method (POST/PUT/PATCH/DELETE ...)

Complete access is still here, it just goes through one confirmation. To switch the confirmation off for good:
add `hub_admin: auto` under `tools:` in .core/permissions.yaml and run seal.bat (that file is hash-locked).

Same token handling as the other hub tools (Settings > Connectors, scrubbed from output, only ever sent to
api.github.com / huggingface.co).
"""
from __future__ import annotations

import json
from typing import Any, Callable, Dict

from . import _creds
from . import github_tool as gh
from . import hf_tool as hf
from .git_remote import GitRemoteError, _remote_host, _remote_name, _repo_dir, _REF, run_git

SERVICES = ("github", "hf")
METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")


class AdminError(Exception):
    pass


def _need(args: dict, key: str, what: str = "") -> str:
    v = str(args.get(key) or "").strip()
    if not v:
        raise AdminError(f"'{key}' is required" + (f" ({what})" if what else ""))
    return v


def _visibility(args: dict) -> bool:
    v = str(args.get("visibility") or "").strip().lower()
    if v not in ("public", "private"):
        raise AdminError("'visibility' must be public or private")
    return v == "private"


# --------------------------------------------------------------------------------------- GitHub
def _gh_repo_delete(args, tok):
    repo = gh.repo_arg(args)
    gh.api("DELETE", f"/repos/{repo}", tok)
    return f"Deleted GitHub repository {repo}. (GitHub keeps deleted repos restorable for a while: Settings > Deleted repositories.)"


def _gh_branch_delete(args, tok):
    repo, name = gh.repo_arg(args), _need(args, "name", "the branch")
    gh.api("DELETE", f"/repos/{repo}/git/refs/heads/{gh._q(name)}", tok)
    return f"Deleted branch {name} from {repo}."


def _gh_tag_delete(args, tok):
    repo, tag = gh.repo_arg(args), _need(args, "tag")
    gh.api("DELETE", f"/repos/{repo}/git/refs/tags/{gh._q(tag)}", tok)
    return f"Deleted tag {tag} from {repo}."


def _gh_release_delete(args, tok):
    repo, tag = gh.repo_arg(args), _need(args, "tag", "the release's tag")
    rel, _ = gh.api("GET", f"/repos/{repo}/releases/tags/{gh._q(tag)}", tok)
    gh.api("DELETE", f"/repos/{repo}/releases/{rel['id']}", tok)
    return f"Deleted release {tag} from {repo} (the git tag itself stays; use tag_delete to remove it)."


def _gh_visibility(args, tok):
    repo, private = gh.repo_arg(args), _visibility(args)
    gh.api("PATCH", f"/repos/{repo}", tok, json_body={"private": private})
    return f"{repo} is now {'private' if private else 'PUBLIC'}."


def _gh_force_push(args, tok):
    repo, remote = _repo_dir(args), _remote_name(args)
    b = str(args.get("branch") or "").strip()
    if not b or not _REF.match(b):
        raise AdminError("'branch' is required (plain branch name) for force_push")
    return run_git(["push", "--force-with-lease", "-u", remote, b], repo, _remote_host(repo, remote),
                   f"git push --force-with-lease {remote} {b}", args)


def _gh_api(args, tok):
    method = str(args.get("method") or "GET").upper()
    if method not in METHODS:
        raise AdminError(f"'method' must be one of {', '.join(METHODS)}")
    data, _ = gh.api(method, _need(args, "endpoint", "like /repos/OWNER/REPO/hooks"), tok, json_body=args.get("body"))
    return _creds.clip(json.dumps(data, indent=1, ensure_ascii=False) if data is not None and not isinstance(data, str) else (data or f"OK ({method})"), 12000)


# --------------------------------------------------------------------------------------- Hugging Face
def _hf_repo_delete(args, tok):
    rid, kind = hf._repo_id(args), hf._kind(args)
    hf._api(tok).delete_repo(rid, repo_type=kind)
    return f"Deleted {kind} repo {rid} from the Hub. This cannot be undone."


def _hf_branch_delete(args, tok):
    rid, kind, name = hf._repo_id(args), hf._kind(args), _need(args, "name", "the branch")
    hf._api(tok).delete_branch(rid, branch=name, repo_type=kind)
    return f"Deleted branch {name} from {rid}."


def _hf_tag_delete(args, tok):
    rid, kind, tag = hf._repo_id(args), hf._kind(args), _need(args, "tag")
    hf._api(tok).delete_tag(rid, tag=tag, repo_type=kind)
    return f"Deleted tag {tag} from {rid}."


def _hf_visibility(args, tok):
    rid, kind, private = hf._repo_id(args), hf._kind(args), _visibility(args)
    api = hf._api(tok)
    try:
        api.update_repo_settings(repo_id=rid, private=private, repo_type=kind)
    except AttributeError:                                                    # older huggingface_hub
        api.update_repo_visibility(repo_id=rid, private=private, repo_type=kind)
    return f"{rid} is now {'private' if private else 'PUBLIC'}."


def _hf_api(args, tok):
    method = str(args.get("method") or "GET").upper()
    if method not in METHODS:
        raise AdminError(f"'method' must be one of {', '.join(METHODS)}")
    return hf.raw_api(method, _need(args, "endpoint", "like /api/repos/create"), tok, args.get("body"))


DISPATCH: Dict[str, Dict[str, Callable[[dict, str], str]]] = {
    "github": {"repo_delete": _gh_repo_delete, "branch_delete": _gh_branch_delete, "tag_delete": _gh_tag_delete,
               "release_delete": _gh_release_delete, "set_visibility": _gh_visibility, "force_push": _gh_force_push,
               "api": _gh_api},
    "hf": {"repo_delete": _hf_repo_delete, "branch_delete": _hf_branch_delete, "tag_delete": _hf_tag_delete,
           "set_visibility": _hf_visibility, "api": _hf_api},
}
ALL_ACTIONS = sorted({a for d in DISPATCH.values() for a in d})
TOKEN_SERVICE = {"github": "github", "hf": "huggingface"}

SCHEMA = {
    "type": "function",
    "function": {
        "name": "hub_admin",
        "description": (
            "IRREVERSIBLE or far-reaching GitHub / Hugging Face actions (the user approves each call): repo_delete, "
            "branch_delete, tag_delete, release_delete (github only), set_visibility (public/private), force_push (github, "
            "overwrites remote history), api (a raw request with any method: POST/PUT/PATCH/DELETE). Normal creating, "
            "committing, pushing and uploading are the github / hf / git_remote tools and need no approval."),
        "parameters": {
            "type": "object",
            "properties": {
                "service": {"type": "string", "enum": list(SERVICES), "description": "github or hf (Hugging Face)."},
                "action": {"type": "string", "enum": ALL_ACTIONS},
                "repo": {"type": "string", "description": "OWNER/NAME (GitHub) or username/name (Hugging Face)."},
                "kind": {"type": "string", "enum": ["model", "dataset", "space"], "description": "Hugging Face repo type."},
                "name": {"type": "string", "description": "Branch name (branch_delete)."},
                "tag": {"type": "string", "description": "Tag (tag_delete) or release tag (release_delete)."},
                "visibility": {"type": "string", "enum": ["public", "private"], "description": "set_visibility."},
                "cwd": {"type": "string", "description": "force_push: folder of the local repository."},
                "branch": {"type": "string", "description": "force_push: the branch to overwrite on the remote."},
                "remote": {"type": "string", "description": "force_push: remote name (default origin)."},
                "method": {"type": "string", "enum": list(METHODS), "description": "api: HTTP method (default GET)."},
                "endpoint": {"type": "string", "description": "api: path starting with /, like /repos/OWNER/REPO/hooks or /api/repos/create."},
                "body": {"type": "object", "description": "api: JSON body."},
            },
            "required": ["service", "action"],
        },
    },
}


def handler(args: dict, ctx) -> str:
    args = args or {}
    service = str(args.get("service") or "").strip().lower()
    service = {"huggingface": "hf", "hugging face": "hf", "git": "github"}.get(service, service)
    action = str(args.get("action") or "").strip().lower()
    if service not in DISPATCH:
        return f"Error: 'service' must be github or hf (got {service!r})."
    fn = DISPATCH[service].get(action)
    if fn is None:
        return f"Error: {service} has no action {action!r}. Use one of: {', '.join(DISPATCH[service])}."
    tok, _src = _creds.get(TOKEN_SERVICE[service])
    if not tok:
        return _creds.missing(TOKEN_SERVICE[service])
    try:
        out = fn(args, tok)
    except AdminError as e:
        return f"Error: {e}"
    except GitRemoteError as e:
        return f"Error: {e}"
    except gh.GhError as e:
        msg = gh.error_text(e) if e.status else f"Error: {e.message}"
        if e.status in (403, 404) and action == "repo_delete":
            msg += " (Deleting a repository needs the 'delete_repo' scope on the token.)"
        return _creds.scrub(msg, tok)
    except BaseException as e:                                                # noqa: BLE001
        if isinstance(e, (KeyboardInterrupt, SystemExit)):
            raise
        return _creds.scrub(hf.error_text(e), tok)
    return _creds.scrub(str(out), tok)


TIER = "exec"
LABEL = "run"
