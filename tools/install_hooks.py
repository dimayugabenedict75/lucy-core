"""Install the git pre-commit hook (plan item G3): every `git commit` first runs tools/precommit.py.

    python tools\\install_hooks.py          (run once, with the venv's python, from the Lucy_Core folder)

The hook uses the same python that ran this script, so it finds pytest and Lucy's packages.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def install(root: Path = ROOT, python: str = sys.executable) -> Path:
    hooks = root / ".git" / "hooks"
    if not hooks.parent.is_dir():
        raise SystemExit("No .git folder here: run this from the Lucy_Core git checkout.")
    hooks.mkdir(exist_ok=True)
    hook = hooks / "pre-commit"
    py = Path(python).as_posix()
    hook.write_text("#!/bin/sh\n# Installed by tools/install_hooks.py (plan item G3). Skip once: git commit --no-verify\n"
                    f'exec "{py}" tools/precommit.py "$@"\n', encoding="utf-8", newline="\n")
    try:
        hook.chmod(0o755)
    except OSError:
        pass
    return hook


if __name__ == "__main__":
    print(f"Installed {install()}")
