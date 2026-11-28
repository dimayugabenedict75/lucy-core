"""Review state for skills and self-written tools (plan item Y6).

Files watched: everything in .core/skills/ and the *.py files in src/lucy/tools_user/. Their SHA-256 at the time the
user approved them is kept in runtime/data/skill_review.json. The first check creates that baseline (trust on first
use). After that, new, changed and removed files are listed until the user approves them:

    .\\lucy.ps1 skills                 list what changed since the last approval
    .\\lucy.ps1 skills approve         approve everything listed
    .\\lucy.ps1 skills approve FILE..  approve only these (paths as listed)

`python -m lucy.doctor` shows pending changes; the 6-hourly alert (proactive/watchers.py) reports CHANGED files only
(new tools already pass self-development's own approval).
"""
from __future__ import annotations

import hashlib
import json
import sys
import time
from pathlib import Path


def _files(root: Path) -> dict:
    root = Path(root)
    out = {}
    skills = root / ".core" / "skills"
    if skills.is_dir():
        for p in skills.rglob("*"):
            if p.is_file() and "__pycache__" not in p.parts:
                out[p.relative_to(root).as_posix()] = p
    tools = root / "src" / "lucy" / "tools_user"
    if tools.is_dir():
        for p in tools.glob("*.py"):
            out[p.relative_to(root).as_posix()] = p
    return out


def scan(root: Path) -> dict:
    return {k: hashlib.sha256(p.read_bytes()).hexdigest() for k, p in sorted(_files(root).items())}


def _state_path(root: Path) -> Path:
    return Path(root) / "runtime" / "data" / "skill_review.json"


def _load(root: Path) -> dict | None:
    try:
        return json.loads(_state_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _save(root: Path, approved: dict) -> None:
    p = _state_path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps({"approved": approved, "updated": time.strftime("%Y-%m-%d %H:%M:%S")}, indent=1),
                   encoding="utf-8")
    tmp.replace(p)


def review(root: Path, create: bool = True) -> dict:
    """{"new", "changed", "removed": [...], "baseline": bool, "missing": bool}. With create=True the first call makes
    the baseline (`.\\lucy.ps1 skills`); the doctor and the alerts call it with create=False (they never write)."""
    now = scan(root)
    state = _load(root)
    if state is None:
        if not create:
            return {"new": [], "changed": [], "removed": [], "baseline": False, "missing": True}
        _save(root, now)
        return {"new": [], "changed": [], "removed": [], "baseline": True, "missing": False}
    old = state.get("approved", {})
    return {"new": sorted(k for k in now if k not in old),
            "changed": sorted(k for k in now if k in old and old[k] != now[k]),
            "removed": sorted(k for k in old if k not in now), "baseline": False, "missing": False}


def approve(root: Path, paths: list[str] | None = None) -> int:
    """Approve all pending changes (or only `paths`). Returns how many entries changed."""
    now = scan(root)
    state = _load(root) or {"approved": {}}
    old = dict(state.get("approved", {}))
    pick = set(paths) if paths else None
    n = 0
    for k in set(now) | set(old):
        if pick is not None and k not in pick:
            continue
        if now.get(k) != old.get(k):
            if k in now:
                old[k] = now[k]
            else:
                old.pop(k, None)
            n += 1
    _save(root, old)
    return n


def main(argv=None) -> int:
    from lucy import paths
    argv = list(sys.argv[1:] if argv is None else argv)
    root = Path(paths.ROOT)
    if argv and argv[0] == "approve":
        n = approve(root, argv[1:] or None)
        print(f"Approved {n} change(s).")
        return 0
    r = review(root)
    if r["baseline"]:
        print("First check: the current skills and tools are now the approved baseline.")
        return 0
    if not (r["new"] or r["changed"] or r["removed"]):
        print("No changes to skills or self-written tools since the last approval.")
        return 0
    for kind in ("changed", "new", "removed"):
        for k in r[kind]:
            print(f"{kind.upper():8} {k}")
    print("\nLook at them (git diff, or open the files), then:  .\\lucy.ps1 skills approve")
    return 1
