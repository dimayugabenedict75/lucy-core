"""Checks run before every git commit (plan item G3). Installed by tools/install_hooks.py; skip once with
`git commit --no-verify`.

Refuses the commit when a staged file:
  * is private data or a secret file (runtime/, .venv/, models/, *.sqlite, .env, Google credentials, PIN file, keys);
  * contains something that looks like an API key, token, password or private key (lucy/secret_scan.py);
  * is Python that does not compile.
Then runs the fast code-health tests (undefined names, duplicate names, lock file, route auth), a few seconds.
"""
from __future__ import annotations

import fnmatch
import py_compile
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BLOCKED = ["runtime/*", ".venv/*", "venv/*", "models/*", "lucy_audio/*", "cache/*", "*.sqlite", "*.sqlite-*", "*.sqlite3",
           "*.db", ".env", ".env.*", "*/.env", "google_client_secret.json", "*google_token.json", "*approval_pin.json",
           "*.pem", "*.key", "*.pfx", "*.p12", "node_modules/*", "*/node_modules/*"]
SCAN_SKIP = ["tests/*", "*.md", "ui/vendor/*", "*.lock", "*.png", "*.jpg", "*.webp", "*.ico", "*.woff2", "*.gif"]
FAST_TESTS = ["tests/test_repo_hygiene.py", "tests/test_route_auth.py", "tests/test_pages.py"]


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", check=True).stdout


def staged(repo: Path) -> list[str]:
    out = _git(repo, "diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z")
    return [p for p in out.split("\0") if p]


def _matches(path: str, patterns: list[str]) -> bool:
    return any(fnmatch.fnmatch(path, p) or fnmatch.fnmatch("/" + path, "*/" + p) for p in patterns)


def problems(repo: Path) -> list[str]:
    sys.path.insert(0, str(ROOT / "src"))
    from lucy import secret_scan
    found = []
    for path in staged(repo):
        if _matches(path, BLOCKED):
            found.append(f"{path}: private data or a secret file; it must never be committed (add it to .gitignore)")
            continue
        try:
            data = subprocess.run(["git", "show", f":{path}"], cwd=repo, capture_output=True, check=True).stdout
        except subprocess.CalledProcessError:
            continue
        if b"\x00" not in data[:8192] and not _matches(path, SCAN_SKIP):
            kinds = sorted({k for k, _, _ in secret_scan.find(data.decode("utf-8", errors="replace"))})
            if kinds:
                found.append(f"{path}: looks like it contains {', '.join(kinds)}")
        if path.endswith(".py"):
            with tempfile.NamedTemporaryFile("wb", suffix=".py", delete=False) as f:
                f.write(data)
            try:
                py_compile.compile(f.name, doraise=True)
            except py_compile.PyCompileError as e:
                found.append(f"{path}: does not compile: {str(e.msg).strip().splitlines()[-1]}")
            finally:
                Path(f.name).unlink(missing_ok=True)
    return found


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    found = problems(ROOT)
    if found:
        print("Commit stopped (tools/precommit.py):")
        for p in found:
            print("  - " + p)
        print("Fix these, or skip the check once with: git commit --no-verify")
        return 1
    if "--no-tests" not in argv:
        tests = [t for t in FAST_TESTS if (ROOT / t).exists()]
        r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--durations=0",
                            "-o", "addopts=", *tests], cwd=ROOT)
        if r.returncode != 0:
            print("Commit stopped: the fast code-health tests failed (see above).")
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
