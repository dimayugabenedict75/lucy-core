"""`.\\lucy.ps1 share-zip`: the code zip to give Claude (plan V7 G6). Source only, never private state.

Earlier zips held `runtime/` (104 MB): login sessions, the approval PIN hash, the awareness timeline (which apps were
used when), jobs, thoughts. This builds the zip from an ALLOW list of folders and files and refuses anything under
`runtime/`, secrets, caches, models, build output and node_modules, even if it sits inside an allowed folder.

    .\\lucy.ps1 share-zip            -> Lucy_Core_share_<date>.zip in the Lucy_Core folder (and a summary)
"""
from __future__ import annotations

import sys
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ALLOW_DIRS = ("src", "ui", "tests", "tools", "docs", "desktop_tauri", "mobile_tauri", "evals", ".core", "assets/logo")
ALLOW_FILES = ("config.yaml", "requirements.txt", "requirements.lock", "pytest.ini", "ruff.toml", "CLAUDE.md",
               "lucy.ps1", "start_lucy.ps1", "seal.bat", ".gitignore")
DENY_PARTS = {"runtime", "node_modules", "__pycache__", ".pytest_cache", "target", ".venv", "venv", "models", "dist",
              "build", ".git", "lucy_audio", "tools_user"}
DENY_NAMES = {".coverage", "google_client_secret.json", "google_token.json", "approval_pin.json", ".env",
              "auth_sessions.sqlite", "sessions.sqlite", "Cargo.lock",
              "google-services.json", "fcm_service_account.json"}
DENY_SUFFIX = (".sqlite", ".sqlite-wal", ".sqlite-shm", ".db", ".gguf", ".pyc", ".log", ".jsonl", ".zip", ".exe", ".dll")


def allowed(rel: str) -> bool:
    p = Path(rel)
    parts = set(p.parts)
    if parts & DENY_PARTS or p.name in DENY_NAMES or p.name.lower().endswith(DENY_SUFFIX):
        return False
    if "secret" in p.name.lower() or "token" in p.name.lower() and p.suffix == ".json":
        return False
    return rel in ALLOW_FILES or any(rel == d or rel.startswith(d + "/") for d in ALLOW_DIRS)


def files(root: Path = ROOT) -> list:
    out = []
    for f in sorted(root.rglob("*")):
        if not f.is_file():
            continue
        rel = f.relative_to(root).as_posix()
        if allowed(rel):
            out.append(rel)
    return out


def build(root: Path = ROOT, dest: Path | None = None) -> Path:
    dest = dest or root / f"Lucy_Core_share_{time.strftime('%Y%m%d')}.zip"
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
        for rel in files(root):
            z.write(root / rel, f"Lucy_Core/{rel}")
    return dest


def main(argv=None) -> int:
    dest = build()
    with zipfile.ZipFile(dest) as z:
        names = z.namelist()
    size = dest.stat().st_size / 1e6
    print(f"Made {dest.name}: {len(names)} files, {size:.1f} MB. No runtime\\, no secrets, no models, no node_modules.")
    print("Attach it together with the plan and the handover. The voice (lucy_audio) and avatar (lucy_avatar) sources "
          "are separate zips as before.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
