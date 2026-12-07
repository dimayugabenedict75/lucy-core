"""Care for Lucy's SQLite databases (plan item V5). Nothing here deletes your data.

    python -m lucy.dbcare            report: size, wasted space, integrity of every database in runtime/
    python -m lucy.dbcare --fix      also: PRAGMA optimize, and VACUUM (compact) where over 25% of the file is
                                     free pages. Best with Lucy stopped; a database that is busy is skipped.

`check_all()` feeds `python -m lucy.doctor` ("Databases") and GET /api/disk. Indexes for the chat database are
created by api.py at start (messages.session_id, sessions.updated_at, summaries.session_id).
"""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

SKIP_DIRS = {"backups", "cache", "tmp", "temp", "logs"}
VACUUM_RATIO = 0.25
MIN_VACUUM_BYTES = 1_000_000


def _is_sqlite(p: Path) -> bool:
    try:
        with open(p, "rb") as f:
            return f.read(16) == b"SQLite format 3\x00"
    except OSError:
        return False


def databases(runtime: Path) -> list[Path]:
    runtime = Path(runtime)
    if not runtime.is_dir():
        return []
    out = []
    for p in runtime.rglob("*"):
        if p.is_file() and not (set(p.relative_to(runtime).parts[:-1]) & SKIP_DIRS) and _is_sqlite(p):
            out.append(p)
    return sorted(out)


def check(path: Path) -> dict:
    """Size, free pages, integrity (quick_check). Read-only; a locked database reports 'busy'."""
    path = Path(path)
    info = {"path": str(path), "name": path.name, "bytes": path.stat().st_size if path.exists() else 0}
    try:
        c = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, timeout=2)
        try:
            pages = c.execute("PRAGMA page_count").fetchone()[0]
            free = c.execute("PRAGMA freelist_count").fetchone()[0]
            info.update(pages=pages, free_pages=free, wasted=round(free / pages, 3) if pages else 0.0,
                        integrity=c.execute("PRAGMA quick_check").fetchone()[0],
                        journal=c.execute("PRAGMA journal_mode").fetchone()[0])
        finally:
            c.close()
    except sqlite3.OperationalError as e:
        info["integrity"] = "busy" if "locked" in str(e) or "busy" in str(e) else f"error: {e}"
    except sqlite3.DatabaseError as e:
        info["integrity"] = f"damaged: {e}"
    return info


def maintain(path: Path, vacuum_ratio: float = VACUUM_RATIO) -> dict:
    """PRAGMA optimize, then VACUUM if worth it. Returns what was done."""
    before = check(path)
    done = {"name": Path(path).name, "optimized": False, "vacuumed": False, "note": ""}
    if before.get("integrity") != "ok":
        done["note"] = f"skipped: integrity {before.get('integrity')}"
        return done
    try:
        c = sqlite3.connect(str(path), timeout=2)
        try:
            c.execute("PRAGMA optimize")
            done["optimized"] = True
            if before.get("wasted", 0) >= vacuum_ratio and before["bytes"] >= MIN_VACUUM_BYTES:
                c.execute("VACUUM")
                done["vacuumed"] = True
                # VACUUM may renumber rowids of tables without an INTEGER PRIMARY KEY. messages has one since db
                # migration 6 (V5 B1), so its numbers stay; rebuilding the chat search index anyway is cheap and
                # also covers a database that has not been migrated yet (C3)
                if c.execute("SELECT 1 FROM sqlite_master WHERE name = 'chat_fts'").fetchone():
                    c.execute("INSERT INTO chat_fts(chat_fts) VALUES ('rebuild')")
                    c.commit()
        finally:
            c.close()
    except sqlite3.OperationalError as e:
        done["note"] = f"busy, try with Lucy stopped ({e})"
    after = check(path)
    done["bytes_before"], done["bytes_after"] = before["bytes"], after["bytes"]
    return done


def check_all(runtime: Path) -> list[dict]:
    return [check(p) for p in databases(runtime)]


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    from lucy import paths
    runtime = Path(paths.RUNTIME)
    if "--fix" in argv:
        rows = [maintain(p) for p in databases(runtime)]
        if "--json" in argv:
            print(json.dumps(rows, indent=1))
        for r in rows if "--json" not in argv else []:
            saved = (r.get("bytes_before", 0) - r.get("bytes_after", 0)) / 1e6
            print(f"{r['name']:<28} optimize {'ok' if r['optimized'] else '-'}  "
                  f"vacuum {'saved %.1f MB' % saved if r['vacuumed'] else '-'}  {r['note']}")
        return 0
    rows = check_all(runtime)
    if "--json" in argv:
        print(json.dumps(rows, indent=1))
        return 0
    bad = 0
    for r in rows:
        ok = r.get("integrity") == "ok"
        bad += not ok and r.get("integrity") != "busy"
        print(f"{r['name']:<28} {r['bytes'] / 1e6:8.1f} MB  wasted {r.get('wasted', 0) * 100:4.0f}%  "
              f"{r.get('integrity')}")
    if not rows:
        print(f"No databases in {runtime}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
