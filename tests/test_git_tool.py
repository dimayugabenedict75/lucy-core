"""The git tool (V5 B6: it had no tests): argument checks, and the actions against a real git in a temp folder."""
import os
import shutil
import subprocess

import pytest

from lucy.tools import git_tool as G

needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")


def test_refs_and_files_are_checked():
    assert G._ref("main") == ("main", "") and G._ref("HEAD~2") == ("HEAD~2", "")
    for bad in ("--upload-pack=evil", "a b", "x;rm", "x" * 201):
        ref, err = G._ref(bad)
        assert ref is None and err.startswith("Error")            # no option injection through a "branch name"
    assert G._files(["src/a.py", " 'b c.txt' "]) == (["src/a.py", "b c.txt"], "")
    assert G._files("one.py") == (["one.py"], "")
    for bad in (["-rf"], ["a\nb"], ["a\x00"]):
        assert G._files(bad)[1].startswith("Error")
    assert G._files({"x": 1})[1].startswith("Error")


def test_unknown_action_and_long_output():
    assert G._do({"action": "push"}, None).startswith("Error: unknown action")
    long = "\n".join(f"line {i}" for i in range(3000))
    out = G._cap(long, 200)
    assert len(out) < 400 and "output cut at 200 characters" in out


def test_explain_turns_git_errors_into_advice():
    p = subprocess.CompletedProcess([], 128, b"", b"fatal: not a git repository (or any of the parent directories)")
    assert "not a git repository" in G._explain("status", p) and "init" in G._explain("status", p)
    p = subprocess.CompletedProcess([], 128, b"", b"fatal: detected dubious ownership in repository")
    assert "safe.directory" in G._explain("status", p)
    p = subprocess.CompletedProcess([], 1, b"", b"boom")
    assert G._explain("log", p).startswith("Error: git log failed (exit code 1): boom")


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setattr(G._code, "resolve_dir", lambda p: (tmp_path, ""))
    monkeypatch.setenv("GIT_AUTHOR_NAME", "Lucy Test")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "lucy@test.local")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "Lucy Test")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "lucy@test.local")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)      # the user's own git settings stay out of it
    return tmp_path


@needs_git
def test_a_whole_round_init_add_commit_branch_checkout(repo):
    assert G._do({"action": "status"}, None).startswith("Error: this folder is not a git repository")
    assert "Initialized a git repository" in G._do({"action": "init"}, None)
    assert G._do({"action": "log"}, None) == "No commits yet in this repository."
    (repo / "app.py").write_text("print('hi')\n", encoding="utf-8")
    assert "app.py" in G._do({"action": "status"}, None)
    assert G._do({"action": "add"}, None).startswith("Error: 'add' needs files")
    assert "Staged" in G._do({"action": "add", "files": ["app.py"]}, None)
    assert G._do({"action": "commit"}, None).startswith("Error: 'commit' needs a message")
    assert G._do({"action": "commit", "message": "first"}, None).startswith("Committed.")
    assert "first" in G._do({"action": "log"}, None)
    assert "Working tree clean" in G._do({"action": "status"}, None)
    (repo / "app.py").write_text("print('hello')\n", encoding="utf-8")
    d = G._do({"action": "diff"}, None)
    assert "-print('hi')" in d and "+print('hello')" in d
    assert G._do({"action": "commit", "message": "nothing staged"}, None).startswith("Nothing to commit")
    restored = G._do({"action": "checkout", "files": ["app.py"]}, None)
    assert restored.startswith("Restored app.py") and (repo / "app.py").read_text(encoding="utf-8") == "print('hi')\n"
    assert G._do({"action": "branch", "ref": "feature"}, None).startswith("Created branch feature")
    assert G._do({"action": "checkout", "ref": "feature"}, None).startswith("Now on feature")
    assert "feature" in G._do({"action": "branch"}, None)


@needs_git
def test_stash_round_trip(repo):
    G._do({"action": "init"}, None)
    (repo / "a.txt").write_text("1\n", encoding="utf-8")
    G._do({"action": "add", "files": ["."]}, None)
    G._do({"action": "commit", "message": "base"}, None)
    (repo / "a.txt").write_text("2\n", encoding="utf-8")
    assert G._do({"action": "stash", "message": "wip"}, None)
    assert (repo / "a.txt").read_text(encoding="utf-8") == "1\n"
    assert "wip" in G._do({"action": "stash_list"}, None)
    G._do({"action": "stash_pop"}, None)
    assert (repo / "a.txt").read_text(encoding="utf-8") == "2\n"
    assert G._do({"action": "stash_list"}, None) == "No stashes."
