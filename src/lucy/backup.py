"""Backups of Lucy's own data (plan item G4). Code lives in git; this is what git does not have:
chats, memories, persona, skills, settings, audit log, learned notes - runtime/ and .core/.

    python -m lucy.backup run [--dest DIR]         make one backup now (safe while Lucy is running)
    python -m lucy.backup list [--dest DIR]
    python -m lucy.backup verify NAME|latest       re-check a backup (hashes + every database opens)
    python -m lucy.backup restore NAME|latest      put a backup back (Lucy must be stopped; current data is
                                                   backed up first as a "pre-restore" backup)

Where: --dest, else LUCY_BACKUP_DIR, else E:\\LucyBackups if drive E: exists, else <home>/LucyBackups.
Keep: the newest backup of each of the last KEEP_DAILY days and of each of the last KEEP_WEEKLY weeks
(LUCY_BACKUP_KEEP_DAILY / LUCY_BACKUP_KEEP_WEEKLY, default 7 and 4); "pre-restore" backups are never pruned.

What is in a backup (one .zip + manifest.json inside):
  - every SQLite database under runtime/ (copied with SQLite's online backup API, so no torn copies), with the
    connector tokens in sessions.sqlite BLANKED (secrets never go into backups; a restore keeps today's tokens);
  - the other files under runtime/ and .core/, except logs, caches, the safety layer's file backups, self-dev
    scratch copies, and secret files (Google token, approval PIN, .env, *secret*, *token*).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import socket
import sqlite3
import sys
import tempfile
import time
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

FORMAT = 1
PREFIX = "lucy-backup-"
DB_SUFFIXES = (".sqlite", ".sqlite3", ".db")
SKIP_SUFFIXES = (".log", ".tmp", ".pyc", ".lock-tmp", "-wal", "-shm", "-journal")
SKIP_DIRS = {"logs", "backups", "cache", "tmp", "temp", "__pycache__", "selfdev_work", "lane_b", "worktrees",
             "uploads_tmp", "node_modules", "secrets"}      # secrets: G5 encrypted store, tied to this Windows account
SECRET_NAMES = {"google_token.json", "google_client_secret.json", "approval_pin.json", ".env",
                "auth_sessions.sqlite"}       # sign-ins: a restore must not bring back a signed-out browser
SECRET_WORDS = ("secret", "token", "credential", "password", ".pem", ".key")
TOKEN_COLUMNS = {"sessions.sqlite": [("connectors", "token")]}


# ---------------------------------------------------------------------------------------------- where and what
def default_dest() -> Path:
    env = os.environ.get("LUCY_BACKUP_DIR")
    if env:
        return Path(env)
    if os.name == "nt" and Path("E:/").exists():
        return Path("E:/LucyBackups")
    return Path.home() / "LucyBackups"


def _is_secret(name: str) -> bool:
    n = name.lower()
    return n in SECRET_NAMES or n.startswith(".env") or any(w in n for w in SECRET_WORDS)


def collect(root: Path) -> list[tuple[Path, str]]:
    """(absolute path, name inside the zip) for everything that goes into a backup."""
    out = []
    for top in ("runtime", ".core"):
        base = root / top
        if not base.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [d for d in dirnames if d.lower() not in SKIP_DIRS and not d.startswith(".git")]
            for fn in filenames:
                low = fn.lower()
                if low.endswith(SKIP_SUFFIXES) or _is_secret(fn) or ".log." in low:
                    continue
                p = Path(dirpath) / fn
                out.append((p, p.relative_to(root).as_posix()))
    return sorted(out, key=lambda t: t[1])


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _copy_db(src: Path, dst: Path) -> None:
    """Online-safe copy (works while Lucy writes), then blank known secret columns."""
    s = sqlite3.connect(str(src))                                # the backup API only reads from it
    d = sqlite3.connect(str(dst))
    try:
        s.backup(d)
        for table, col in TOKEN_COLUMNS.get(src.name, []):
            try:
                d.execute(f"UPDATE {table} SET {col} = NULL")
            except sqlite3.OperationalError:
                pass                                            # table not there (older or newer schema)
        d.commit()
    finally:
        s.close()
        d.close()


def _is_db(path: Path) -> bool:
    if path.suffix.lower() not in DB_SUFFIXES:
        return False
    try:
        with open(path, "rb") as f:
            return f.read(16) == b"SQLite format 3\x00"
    except OSError:
        return False


# ---------------------------------------------------------------------------------------------- make / verify
def make_backup(root: Path, dest: Path, label: str = "", now: datetime | None = None) -> Path:
    now = now or datetime.now()
    dest.mkdir(parents=True, exist_ok=True)
    name = PREFIX + now.strftime("%Y%m%d-%H%M%S") + (f"-{label}" if label else "")
    final = dest / f"{name}.zip"
    n = 1
    while final.exists():                                       # two backups in the same second
        final = dest / f"{name}-{n}.zip"
        n += 1
    partial = final.with_name(final.name + ".partial")
    manifest = {"format": FORMAT, "created": now.isoformat(timespec="seconds"), "label": label,
                "root": str(root), "files": {}}
    with tempfile.TemporaryDirectory(prefix="lucy_bk_") as tmp:
        with zipfile.ZipFile(partial, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as z:
            for path, arc in collect(root):
                try:
                    if _is_db(path):
                        copy = Path(tmp) / (hashlib.md5(arc.encode()).hexdigest() + ".sqlite")
                        _copy_db(path, copy)
                        source, kind = copy, "sqlite"
                    else:
                        source, kind = path, "file"
                    digest, size = _sha256(source), source.stat().st_size
                    z.write(source, arc)
                except (OSError, sqlite3.Error) as e:             # file vanished or locked: note it, keep going
                    manifest.setdefault("skipped", {})[arc] = str(e)
                    continue
                manifest["files"][arc] = {"sha256": digest, "size": size, "kind": kind}
            z.writestr("manifest.json", json.dumps(manifest, indent=1))
    problems = verify(partial)
    if problems:
        partial.unlink(missing_ok=True)
        raise RuntimeError("backup failed its own check: " + "; ".join(problems[:5]))
    os.replace(partial, final)
    return final


def read_manifest(zpath: Path) -> dict:
    with zipfile.ZipFile(zpath) as z:
        return json.loads(z.read("manifest.json"))


def verify(zpath: Path) -> list[str]:
    """Problems found (empty list = good): every file is there with the right hash, every database opens and
    passes PRAGMA integrity_check."""
    problems = []
    try:
        with zipfile.ZipFile(zpath) as z, tempfile.TemporaryDirectory(prefix="lucy_bkv_") as tmp:
            m = json.loads(z.read("manifest.json"))
            if m.get("format") != FORMAT:
                return [f"unknown backup format {m.get('format')}"]
            for arc, info in m["files"].items():
                data = z.read(arc)
                if hashlib.sha256(data).hexdigest() != info["sha256"]:
                    problems.append(f"{arc}: wrong hash")
                    continue
                if info.get("kind") == "sqlite":
                    p = Path(tmp) / "check.sqlite"
                    p.write_bytes(data)
                    c = sqlite3.connect(str(p))
                    try:
                        res = c.execute("PRAGMA integrity_check").fetchone()[0]
                        if res != "ok":
                            problems.append(f"{arc}: integrity_check says {res}")
                    except sqlite3.Error as e:
                        problems.append(f"{arc}: does not open ({e})")
                    finally:
                        c.close()
                        p.unlink()
    except (OSError, KeyError, ValueError, zipfile.BadZipFile) as e:
        problems.append(f"cannot read backup: {e}")
    return problems


# ---------------------------------------------------------------------------------------------- list / prune
def list_backups(dest: Path) -> list[Path]:
    if not dest.is_dir():
        return []
    return sorted((p for p in dest.glob(PREFIX + "*.zip")), key=lambda p: p.name)


def _stamp(p: Path) -> datetime | None:
    try:
        return datetime.strptime(p.name[len(PREFIX):len(PREFIX) + 15], "%Y%m%d-%H%M%S")
    except ValueError:
        return None


def prune(dest: Path, keep_daily: int = 7, keep_weekly: int = 4, now: datetime | None = None) -> list[Path]:
    """Delete backups outside the keep rules. Returns what was deleted."""
    now = now or datetime.now()
    regular = [(p, _stamp(p)) for p in list_backups(dest) if "-pre-restore" not in p.name]
    regular = [(p, t) for p, t in regular if t is not None]
    keep = set()
    newest_per_day, newest_per_week = {}, {}
    for p, t in regular:
        day = t.date()
        week = t.isocalendar()[:2]
        if day not in newest_per_day or t > newest_per_day[day][1]:
            newest_per_day[day] = (p, t)
        if week not in newest_per_week or t > newest_per_week[week][1]:
            newest_per_week[week] = (p, t)
    for day in sorted(newest_per_day, reverse=True)[:keep_daily]:
        keep.add(newest_per_day[day][0])
    for week in sorted(newest_per_week, reverse=True)[:keep_weekly]:
        keep.add(newest_per_week[week][0])
    if regular:                                                  # never delete the newest one
        keep.add(max(regular, key=lambda pt: pt[1])[0])
    deleted = []
    for p, _ in regular:
        if p not in keep:
            p.unlink(missing_ok=True)
            deleted.append(p)
    return deleted


def find(dest: Path, name: str) -> Path:
    backups = list_backups(dest)
    if not backups:
        raise FileNotFoundError(f"no backups in {dest}")
    if name == "latest":
        return [b for b in backups if "-pre-restore" not in b.name][-1] if any(
            "-pre-restore" not in b.name for b in backups) else backups[-1]
    for b in backups:
        if b.name == name or b.stem == name or b.stem == PREFIX + name or b.stem.startswith(PREFIX + name):
            return b
    raise FileNotFoundError(f"no backup called {name} in {dest}")


# ---------------------------------------------------------------------------------------------- restore
def lucy_is_running(port: int | None = None) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port or int(os.environ.get("LUCY_PORT", "47820"))), timeout=0.5):
            return True
    except OSError:
        return False


def _current_tokens(db: Path) -> list[tuple[str, str, str]]:
    """(table, name, token) rows to carry over, because backups have them blanked."""
    rows = []
    if not db.is_file():
        return rows
    c = sqlite3.connect(str(db))
    try:
        for table, col in TOKEN_COLUMNS.get(db.name, []):
            try:
                rows += [(table, n, t) for n, t in c.execute(f"SELECT name, {col} FROM {table}") if t]
            except sqlite3.Error:
                pass
    finally:
        c.close()
    return rows


def restore(zpath: Path, root: Path, dest: Path, force: bool = False) -> dict:
    """Put a backup back into root/. Makes a pre-restore backup first. Files not in the backup are left alone
    (secrets, logs, caches). Returns {"restored": n, "pre_restore": path}."""
    if lucy_is_running() and not force:
        raise RuntimeError("Lucy Core is running. Stop it first (or pass --force if you are sure it is not Lucy).")
    problems = verify(zpath)
    if problems:
        raise RuntimeError("this backup does not pass its check: " + "; ".join(problems[:5]))
    m = read_manifest(zpath)
    base = root.resolve()
    for arc in m["files"]:                                      # check EVERY path before writing anything
        if base not in (root / arc).resolve().parents:
            raise RuntimeError(f"unsafe path in backup: {arc}")
    pre = make_backup(root, dest, label="pre-restore")
    n = 0
    with zipfile.ZipFile(zpath) as z:
        for arc, info in m["files"].items():
            target = (root / arc).resolve()
            target.parent.mkdir(parents=True, exist_ok=True)
            keep_tokens = _current_tokens(target) if info.get("kind") == "sqlite" else []
            tmp = target.with_name(target.name + ".restore-tmp")
            with z.open(arc) as src, open(tmp, "wb") as out:
                shutil.copyfileobj(src, out)
            for suffix in ("-wal", "-shm", "-journal"):
                Path(str(target) + suffix).unlink(missing_ok=True)
            os.replace(tmp, target)
            if keep_tokens:
                c = sqlite3.connect(str(target))
                try:
                    for table, name, token in keep_tokens:
                        col = dict(TOKEN_COLUMNS[target.name])[table]
                        c.execute(f"UPDATE {table} SET {col} = ? WHERE name = ?", (token, name))
                    c.commit()
                finally:
                    c.close()
            n += 1
    return {"restored": n, "pre_restore": pre}


# ---------------------------------------------------------------------------------------------- CLI
def _root() -> Path:
    from lucy import paths
    return Path(paths.ROOT)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m lucy.backup", description=__doc__.split("\n\n")[0])
    ap.add_argument("cmd", choices=["run", "list", "verify", "restore"])
    ap.add_argument("name", nargs="?", default="latest")
    ap.add_argument("--dest", type=Path, default=None)
    ap.add_argument("--force", action="store_true", help="restore even if something answers on Lucy's port")
    a = ap.parse_args(argv)
    dest = a.dest or default_dest()
    try:
        if a.cmd == "run":
            t0 = time.time()
            z = make_backup(_root(), dest)
            m = read_manifest(z)
            gone = prune(dest, int(os.environ.get("LUCY_BACKUP_KEEP_DAILY", "7")),
                         int(os.environ.get("LUCY_BACKUP_KEEP_WEEKLY", "4")))
            print(f"Backup OK: {z} ({len(m['files'])} files, {z.stat().st_size / 1e6:.1f} MB, "
                  f"{time.time() - t0:.0f} s). Checked: every database opens.")
            for arc, why in (m.get("skipped") or {}).items():
                print(f"  skipped {arc}: {why}")
            if gone:
                print(f"Removed {len(gone)} old backup(s).")
        elif a.cmd == "list":
            items = list_backups(dest)
            if not items:
                print(f"No backups in {dest}.")
            for z in items:
                print(f"{z.name}  {z.stat().st_size / 1e6:8.1f} MB")
        elif a.cmd == "verify":
            z = find(dest, a.name)
            problems = verify(z)
            print(f"{z.name}: " + ("OK" if not problems else "PROBLEMS\n  " + "\n  ".join(problems)))
            return 0 if not problems else 1
        elif a.cmd == "restore":
            z = find(dest, a.name)
            r = restore(z, _root(), dest, force=a.force)
            print(f"Restored {r['restored']} files from {z.name}. Your data from before is in {r['pre_restore'].name}.")
    except (RuntimeError, FileNotFoundError, OSError) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
