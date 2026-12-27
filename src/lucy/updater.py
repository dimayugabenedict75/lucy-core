"""Safe update with automatic rollback (plan V3 item D5; old plan item O7).

    .\\lucy.ps1 update Lucy_Core_phaseD.zip            check, back up, apply, run the quick tests, roll back on failure
    .\\lucy.ps1 update Lucy_Core_phaseD.zip --dry-run  only show what would change
    .\\lucy.ps1 update Lucy_Core_phaseD.zip --tests full|quick|none   (default quick, about a minute)
    .\\lucy.ps1 update rollback                          undo the last update (or: rollback <name>)
    .\\lucy.ps1 update list                              past updates

What it does, in order:
  1. Lucy must be stopped (her files are about to change). --force skips that check.
  2. Reads the zip and refuses it if any path is unsafe (absolute, "..", a drive letter) or points at your data or
     secrets (runtime/, .venv/, models/, lucy_audio/, google_client_secret.json, .env, constitution.lock ...).
  3. Shows new / changed / unchanged files and which SEALED safety files it touches.
  4. Backs up: a data backup (the same as `.\\lucy.ps1 backup`) and a code snapshot of every file it will replace,
     in runtime/backups/updates/<name>.zip. Nothing is changed before both exist.
  5. Writes the files (each one atomically) and deletes the files the zip lists in lucy-update.json ("delete").
  6. Runs the tests (they run on a throw-away copy, see tests/conftest.py). If they fail, everything is put back
     exactly as it was and the failures are printed.
  7. If sealed files changed: tells you to run seal.bat (Lucy refuses tools until you do).
Database changes are not done here: Lucy applies them herself on her next start (db_migrate, with its own backup).

lucy-update.json (optional, inside the zip): {"note": "...", "delete": ["tests/test_old_name.py", ...]}
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path, PurePosixPath
from typing import Dict, List, Optional

MANIFEST_NAME = "lucy-update.json"
ALLOWED_TOP = {"src", "ui", "tests", "tools", "docs", ".core", "evals", "desktop_tauri", "mobile_tauri", "assets", "lucy_avatar"}
# inside lucy_avatar/: the build output, the fetched Cubism files and the model are the user's, never in a zip
FORBIDDEN_SUB = ("lucy_avatar/target/", "lucy_avatar/models/", "lucy_avatar/web/vendor/", "lucy_avatar/renderer/node_modules/")
ALLOWED_ROOT_FILES_SUFFIX = (".ps1", ".bat", ".md", ".txt", ".toml", ".ini", ".lock", ".yaml")
FORBIDDEN_TOP = {"runtime", ".venv", "venv", "models", "lucy_audio", "cache", ".git", "node_modules"}
FORBIDDEN_NAMES = {"google_client_secret.json", "google_token.json", "approval_pin.json", ".env",
                   "constitution.lock", "requirements.lock.tmp"}
QUICK_TESTS = ["tests/test_repo_hygiene.py", "tests/test_route_auth.py", "tests/test_api_smoke.py",
               "tests/test_db_migrate.py", "tests/test_chat_engine_split.py", "tests/test_e2e_chat.py",
               "tests/test_winbox.py", "tests/test_safety.py"]


class UpdateError(RuntimeError):
    pass


# ---------------------------------------------------------------------------------------------- checks
def check_path(name: str) -> Optional[str]:
    """None if a zip entry may be written into the project, else why not."""
    if not name or name.endswith("/"):
        return None
    if "\\" in name:
        return "backslash in path"
    p = PurePosixPath(name)
    if p.is_absolute() or (p.parts and p.parts[0].endswith(":")):
        return "absolute path"
    if any(part in ("..", "") for part in p.parts):
        return "'..' in path"
    if p.parts[0] in FORBIDDEN_TOP:
        return f"{p.parts[0]}/ holds your data or environment"
    if any(name.startswith(f) for f in FORBIDDEN_SUB) and not name.endswith("README.txt"):
        return "built, downloaded or model files stay on your PC"
    if p.name in FORBIDDEN_NAMES or p.name.endswith(".sqlite"):
        return "a secret or data file"
    if len(p.parts) == 1:
        if p.name in (MANIFEST_NAME, ".gitignore") or p.name.endswith(ALLOWED_ROOT_FILES_SUFFIX):
            return None
        return "not a project file"
    if p.parts[0] not in ALLOWED_TOP:
        return f"unknown folder {p.parts[0]}/"
    return None


def sealed_paths(root: Path) -> set:
    """Project-relative paths (posix) of every sealed file (lucy/safety/constitution.py decides which)."""
    from lucy.safety import constitution as C
    out = set()
    lucy_dir = Path(C.__file__).resolve().parents[1]
    for p in C.code_files():
        try:
            out.add("src/" + p.resolve().relative_to(lucy_dir.parent).as_posix())
        except ValueError:
            continue
    for p in C.config_files(root):
        try:
            out.add(p.resolve().relative_to(root.resolve()).as_posix())
        except ValueError:
            continue
    return out


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def plan(zpath: Path, root: Path) -> dict:
    """What the update would do. Raises UpdateError if the zip is not acceptable."""
    if not zpath.is_file():
        raise UpdateError(f"no such file: {zpath}")
    try:
        z = zipfile.ZipFile(zpath)
    except zipfile.BadZipFile:
        raise UpdateError("not a zip file")
    with z:
        names = [i.filename for i in z.infolist() if not i.is_dir()]
        bad = [(n, why) for n in names if (why := check_path(n))]
        if bad:
            raise UpdateError("refused: " + "; ".join(f"{n} ({w})" for n, w in bad[:8]))
        meta = {}
        if MANIFEST_NAME in names:
            try:
                meta = json.loads(z.read(MANIFEST_NAME).decode("utf-8"))
            except ValueError:
                raise UpdateError(f"{MANIFEST_NAME} is not valid JSON")
        new, changed, same = [], [], []
        for n in names:
            if n == MANIFEST_NAME:
                continue
            target = root / n
            if not target.exists():
                new.append(n)
            elif _sha(target.read_bytes()) != _sha(z.read(n)):
                changed.append(n)
            else:
                same.append(n)
    delete = []
    for d in meta.get("delete") or []:
        why = check_path(str(d))
        if why or str(d) in names:
            raise UpdateError(f"refused delete entry {d!r}: {why or 'it is also in the zip'}")
        if (root / d).is_file():
            delete.append(str(d))
    sealed = sealed_paths(root)
    touched = sorted(set(new + changed + delete) & sealed)
    return {"zip": str(zpath), "new": sorted(new), "changed": sorted(changed), "same": sorted(same),
            "delete": sorted(delete), "sealed": touched, "note": str(meta.get("note") or "")}


# ---------------------------------------------------------------------------------------------- apply / undo
def updates_dir(root: Path) -> Path:
    return root / "runtime" / "backups" / "updates"


def snapshot(p: dict, root: Path, name: str) -> Path:
    """Copies of every file the update replaces or deletes, plus the list of files it adds."""
    d = updates_dir(root)
    d.mkdir(parents=True, exist_ok=True)
    out = d / f"{name}.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for rel in p["changed"] + p["delete"]:
            z.write(root / rel, rel)
        z.writestr("_update.json", json.dumps({"name": name, "plan": p, "created": time.strftime("%Y-%m-%d %H:%M:%S")},
                                              indent=1))
    return out


def _write(target: Path, data: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".update-tmp")
    tmp.write_bytes(data)
    os.replace(tmp, target)


def apply(p: dict, root: Path) -> None:
    with zipfile.ZipFile(p["zip"]) as z:
        for rel in p["new"] + p["changed"]:
            _write(root / rel, z.read(rel))
    for rel in p["delete"]:
        (root / rel).unlink(missing_ok=True)


def rollback(snap: Path, root: Path) -> dict:
    """Put back every replaced/deleted file and remove every file the update added."""
    with zipfile.ZipFile(snap) as z:
        info = json.loads(z.read("_update.json"))
        p = info["plan"]
        for rel in p["changed"] + p["delete"]:
            _write(root / rel, z.read(rel))
    for rel in p["new"]:
        (root / rel).unlink(missing_ok=True)
    return {"restored": len(p["changed"]) + len(p["delete"]), "removed": len(p["new"]), "name": info["name"]}


def run_tests(root: Path, which: str) -> tuple[int, str]:
    if which == "none":
        return 0, "tests skipped (--tests none)"
    args = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-x"]
    if which == "quick":
        args += [t for t in QUICK_TESTS if (root / t).is_file()]
    r = subprocess.run(args, cwd=str(root), capture_output=True, text=True, encoding="utf-8", errors="replace",
                       env={**os.environ, "PYTHONPATH": str(root / "src"), "LUCY_ROOT": str(root)})
    out = (r.stdout or "") + (r.stderr or "")
    return r.returncode, out[-4000:]


def _log(root: Path, entry: dict) -> None:
    d = updates_dir(root)
    d.mkdir(parents=True, exist_ok=True)
    with open(d / "history.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({"ts": time.strftime("%Y-%m-%d %H:%M:%S"), **entry}, ensure_ascii=False) + "\n")


def update(zpath: Path, root: Path, tests: str = "quick", force: bool = False, dry_run: bool = False,
           data_backup: bool = True, say=print) -> int:
    from lucy import backup as _backup
    p = plan(zpath, root)
    say(f"Update {zpath.name}: {len(p['new'])} new, {len(p['changed'])} changed, {len(p['same'])} unchanged, "
        f"{len(p['delete'])} to delete")
    if p["note"]:
        say("Note: " + p["note"])
    for label in ("new", "changed", "delete"):
        for rel in p[label]:
            say(f"  {label:8} {rel}")
    if p["sealed"]:
        say("SEALED safety files in this update (you run seal.bat afterwards): " + ", ".join(p["sealed"]))
    if dry_run:
        return 0
    if not (p["new"] or p["changed"] or p["delete"]):
        say("Nothing to do: every file is already up to date.")
        return 0
    if _backup.lucy_is_running() and not force:
        raise UpdateError("Lucy Core is running. Stop her first (Settings > Stop, or the tray), then run this again.")
    name = time.strftime("update-%Y%m%d-%H%M%S")
    if data_backup:
        say("Backing up your data ...")
        say("  " + str(_backup.make_backup(root, _backup.default_dest(), label="pre-update")))
    snap = snapshot(p, root, name)
    say(f"Code snapshot: {snap}")
    try:
        apply(p, root)
    except Exception as e:                                         # noqa: BLE001 - half an update is never left behind
        rollback(snap, root)
        _log(root, {"name": name, "zip": zpath.name, "result": "rolled back", "why": f"apply failed: {e}"})
        raise UpdateError(f"could not write the files ({e}); everything was put back")
    say(f"Applied. Running the {tests} tests ...")
    code, out = run_tests(root, tests)
    if code != 0:
        r = rollback(snap, root)
        _log(root, {"name": name, "zip": zpath.name, "result": "rolled back", "why": "tests failed"})
        say(out)
        say(f"TESTS FAILED: rolled back ({r['restored']} files restored, {r['removed']} new files removed). "
            "Your Lucy is exactly as before. Send the output above to Claude.")
        return 1
    _log(root, {"name": name, "zip": zpath.name, "result": "ok", "files": len(p["new"]) + len(p["changed"]),
                "deleted": len(p["delete"]), "sealed": p["sealed"]})
    say(out.strip().splitlines()[-1] if out.strip() else "tests passed")
    say(f"Done. Undo with: .\\lucy.ps1 update rollback {name}")
    if p["sealed"]:
        say("Now run seal.bat: sealed safety files changed, Lucy runs no tools until you seal them.")
    return 0


def history(root: Path) -> List[dict]:
    f = updates_dir(root) / "history.jsonl"
    if not f.is_file():
        return []
    out = []
    for ln in f.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(ln))
        except ValueError:
            continue
    return out


def find_snapshot(root: Path, name: str = "") -> Path:
    d = updates_dir(root)
    if name:
        p = d / (name if name.endswith(".zip") else name + ".zip")
        if not p.is_file():
            raise UpdateError(f"no update snapshot called {name}")
        return p
    ok = [h["name"] for h in history(root) if h.get("result") == "ok" and (d / f"{h['name']}.zip").is_file()]
    if not ok:
        raise UpdateError("no update to roll back")
    return d / f"{ok[-1]}.zip"


def main(argv: Optional[List[str]] = None) -> int:
    from lucy import backup as _backup
    from lucy import paths
    ap = argparse.ArgumentParser(prog="lucy update", description="safe update with automatic rollback")
    ap.add_argument("target", help="the update zip, or: rollback | list")
    ap.add_argument("name", nargs="?", default="", help="rollback: which update (default: the last one)")
    ap.add_argument("--tests", choices=["quick", "full", "none"], default="quick")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--force", action="store_true", help="do not check that Lucy is stopped")
    ap.add_argument("--no-data-backup", action="store_true")
    a = ap.parse_args(argv)
    root = Path(paths.ROOT)
    try:
        if a.target == "list":
            for h in history(root):
                print(f"{h['ts']}  {h['name']}  {h.get('zip', '')}  {h['result']}")
            return 0
        if a.target == "rollback":
            if _backup.lucy_is_running() and not a.force:
                raise UpdateError("Lucy Core is running. Stop her first.")
            snap = find_snapshot(root, a.name)
            r = rollback(snap, root)
            _log(root, {"name": r["name"], "result": "rolled back by hand"})
            print(f"Rolled back {r['name']}: {r['restored']} files restored, {r['removed']} new files removed.")
            print("If that update changed sealed files, run seal.bat again.")
            return 0
        return update(Path(a.target), root, tests=a.tests, force=a.force, dry_run=a.dry_run,
                      data_backup=not a.no_data_backup)
    except UpdateError as e:
        print("Update stopped: " + str(e))
        return 2


if __name__ == "__main__":
    sys.exit(main())
