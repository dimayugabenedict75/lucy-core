"""Dev workspace for a project whose folder is a git repo (plan V3 D2): desk/devspace.py (read-only changes, the
review message, the dev rules in the project prompt) and GET /api/projects/{pid}/changes."""
import shutil
import subprocess

import pytest

from lucy.desk import devspace as D

needs_git = pytest.mark.skipif(not shutil.which("git"), reason="git is not installed")


def _repo(path):
    path.mkdir(parents=True, exist_ok=True)
    run = lambda *a: subprocess.run(["git", *a], cwd=path, check=True, capture_output=True)   # noqa: E731
    run("init", "-q")
    run("config", "user.email", "t@example.com")
    run("config", "user.name", "Test")
    (path / "app.py").write_text("def add(a, b):\n    return a + b\n")
    run("add", "app.py")
    run("commit", "-q", "-m", "first")
    return path


@needs_git
def test_changes_of_a_clean_and_a_dirty_repo(tmp_path):
    repo = _repo(tmp_path / "r")
    ch = D.changes(repo)
    assert ch["repo"] and ch["clean"] and ch["branch"] and ch["error"] == ""
    (repo / "app.py").write_text("def add(a, b):\n    return a - b\n")
    (repo / "notes.txt").write_text("todo\n")
    ch = D.changes(repo)
    assert not ch["clean"] and ch["files"] == [{"status": "M", "path": "app.py"}] and ch["untracked"] == ["notes.txt"]
    assert "-    return a + b" in ch["diff"] and "+    return a - b" in ch["diff"] and "app.py" in ch["stat"]
    msg = D.review_prompt("Calc", ch)
    assert "```diff" in msg and "notes.txt" in msg and "Do not edit files" in msg


@needs_git
def test_a_big_diff_is_cut(tmp_path):
    repo = _repo(tmp_path / "r")
    (repo / "app.py").write_text("x = 1\n" * 20000)
    ch = D.changes(repo, diff_max=1000)
    assert ch["truncated"] and len(ch["diff"]) == 1000
    assert "was cut" in D.review_prompt("Calc", ch)


@needs_git
def test_looking_changes_nothing(tmp_path):
    repo = _repo(tmp_path / "r")
    (repo / "app.py").write_text("changed\n")
    before = subprocess.run(["git", "status", "--porcelain"], cwd=repo, capture_output=True, text=True).stdout
    D.changes(repo)
    after = subprocess.run(["git", "status", "--porcelain"], cwd=repo, capture_output=True, text=True).stdout
    assert before == after and not (repo / ".git" / "index.lock").exists()


def test_not_a_repo(tmp_path):
    assert not D.is_repo(tmp_path) and not D.is_repo(None) and not D.is_repo(tmp_path / "missing")
    ch = D.changes(tmp_path)
    assert not ch["repo"] and ch["error"]


@needs_git
def test_project_prompt_gets_the_dev_rules_only_for_a_repo(tmp_path):
    import sqlite3
    import threading
    from lucy.desk import db as desk_db
    from lucy.desk.projects import Projects
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    conn.row_factory = sqlite3.Row
    lock = threading.RLock()
    desk_db.ensure_schema(conn, lock)
    pr = Projects(conn, lock)
    repo = _repo(tmp_path / "r")
    plain = tmp_path / "plain"
    plain.mkdir()
    a = pr.create("Code", folder=str(repo))
    b = pr.create("Notes", folder=str(plain))
    assert D.DEV_RULES in pr.prompt_block(a["id"])
    assert D.DEV_RULES not in pr.prompt_block(b["id"])


@needs_git
def test_route(tmp_path):
    pytest.importorskip("fastapi")
    from lucy.server import api
    from _net_helpers import local_client
    c = local_client(api.app, headers={"X-API-Key": api.DEV_API_KEY})
    repo = _repo(tmp_path / "r")
    (repo / "app.py").write_text("changed\n")
    p = c.post("/api/projects", json={"name": "D2 test", "folder": str(repo)}).json()
    try:
        r = c.get(f"/api/projects/{p['id']}/changes").json()
        assert r["repo"] and not r["clean"] and "```diff" in r["review_message"]
        assert c.get("/api/projects/nope/changes").status_code == 404
    finally:
        c.delete(f"/api/projects/{p['id']}")
