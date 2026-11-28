"""What takes space in Lucy's runtime/ folder (plan item G6). Reads only; deletes nothing.

    python -m lucy.disk            folders by size, the 15 biggest files, logs total
    python -m lucy.disk --json

Log files: runtime/lucy_core.log rotates by itself (2 MB x 3), agent_trace.jsonl at 5 MB, start_lucy.log and
backup.log at 5 MB (in their .ps1 scripts). Undo snapshots are capped in .core/permissions.yaml (backups.max_total_mb).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path


def _size(p: Path) -> int:
    try:
        return p.stat().st_size
    except OSError:
        return 0


def report(runtime: Path, top: int = 15) -> dict:
    runtime = Path(runtime)
    folders: dict[str, int] = {}
    files: list[tuple[int, str]] = []
    logs = 0
    total = 0
    if runtime.is_dir():
        for p in runtime.rglob("*"):
            if not p.is_file():
                continue
            n = _size(p)
            total += n
            rel = p.relative_to(runtime)
            key = rel.parts[0] if len(rel.parts) > 1 else "(top level)"
            folders[key] = folders.get(key, 0) + n
            files.append((n, rel.as_posix()))
            if ".log" in p.name or p.name.endswith(".jsonl") or p.name.endswith(".jsonl.1"):
                logs += n
    files.sort(reverse=True)
    return {"runtime": str(runtime), "total_bytes": total, "logs_bytes": logs,
            "folders": sorted(({"name": k, "bytes": v} for k, v in folders.items()), key=lambda d: -d["bytes"]),
            "biggest": [{"path": f, "bytes": n} for n, f in files[:top]]}


def _mb(n: int) -> str:
    return f"{n / 1e6:9.1f} MB"


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    from lucy import paths
    r = report(Path(paths.RUNTIME))
    if "--json" in argv:
        print(json.dumps(r, indent=1))
        return 0
    print(f"{r['runtime']}: {_mb(r['total_bytes']).strip()} in total, logs {_mb(r['logs_bytes']).strip()}\n")
    print("Folders:")
    for d in r["folders"]:
        print(f"  {_mb(d['bytes'])}  {d['name']}")
    print("\nBiggest files:")
    for f in r["biggest"]:
        print(f"  {_mb(f['bytes'])}  {f['path']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
