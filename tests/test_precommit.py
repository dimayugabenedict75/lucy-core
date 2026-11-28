"""G3: the pre-commit check stops secret files, leaked keys and broken Python; lets normal commits through."""
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import precommit  # noqa: E402
import install_hooks  # noqa: E402

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")


@pytest.fixture
def repo(tmp_path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    return tmp_path


def _stage(repo, rel, content):
    p = repo / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
    subprocess.run(["git", "add", "-f", rel], cwd=repo, check=True)


def test_clean_commit_passes(repo):
    _stage(repo, "src/a.py", "x = 1\n")
    _stage(repo, "docs/readme.md", "Set DEV_API_KEY to a long random value.\n")
    assert precommit.problems(repo) == []


def test_secret_files_and_private_data_are_refused(repo):
    for rel in ("runtime/sessions.sqlite", ".env", "google_client_secret.json", "runtime/google_token.json",
                ".venv/lib/x.py", "certs/server.key"):
        _stage(repo, rel, "data")
    found = "\n".join(precommit.problems(repo))
    for rel in ("runtime/sessions.sqlite", ".env", "google_client_secret.json", "runtime/google_token.json",
                ".venv/lib/x.py", "certs/server.key"):
        assert rel in found, rel


def test_leaked_keys_and_broken_python_are_refused(repo):
    _stage(repo, "src/config.py", 'GITHUB_TOKEN = "ghp_' + "a" * 36 + '"\n')
    _stage(repo, "src/broken.py", "def f(:\n")
    _stage(repo, "tests/fixture.py", 'FAKE = "ghp_' + "b" * 36 + '"\n')          # test fixtures are not scanned
    found = precommit.problems(repo)
    assert any("src/config.py" in f and "GitHub token" in f for f in found)
    assert any("src/broken.py" in f and "does not compile" in f for f in found)
    assert not any("tests/fixture.py" in f for f in found)


def test_install_hook_writes_an_executable_hook(repo):
    hook = install_hooks.install(repo, python="C:/venv/Scripts/python.exe")
    text = hook.read_text(encoding="utf-8")
    assert text.startswith("#!/bin/sh") and '"C:/venv/Scripts/python.exe" tools/precommit.py' in text
