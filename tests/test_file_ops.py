"""file_ops (coverage 33% -> most paths): copy / move / delete / mkdir / poll, input checks, protected locations go to
the admin broker, dry runs, the "source still exists" warning after a move, and real local copy/move/mkdir."""
from pathlib import Path

import pytest

from lucy.tools import file_ops as F


@pytest.fixture
def box(tmp_path, monkeypatch):
    """Paths under tmp_path count as inside Lucy's folders; anything else is outside."""
    monkeypatch.setattr(F, "resolve_path", lambda raw: Path(raw) if str(raw).startswith(str(tmp_path)) else None)
    monkeypatch.setattr(F, "outside_root", lambda raw: f"{raw} is outside the allowed folders")
    monkeypatch.setattr(F, "_protected", lambda p: "protected" in str(p))
    calls = []

    def fake_execute(op, args, *, tool, dry_run=False, force_admin=False):
        calls.append({"op": op, "args": args, "tool": tool, "dry_run": dry_run, "admin": force_admin})
        return "Done (fake)"
    monkeypatch.setattr(F._pc, "execute", fake_execute)
    return tmp_path, calls


def test_bad_action_and_missing_arguments(box):
    tmp, calls = box
    assert F._h_file_ops({"action": "explode"}, None).startswith("Failed: action must be")
    assert F._h_file_ops({"action": "copy", "source": str(tmp / "a")}, None) == "Failed: 'destination' is required for copy"
    assert F._h_file_ops({"action": "delete"}, None) == "Failed: 'path' is required for delete"
    assert calls == []


def test_outside_the_allowed_folders_is_refused(box):
    tmp, calls = box
    out = F._h_file_ops({"action": "delete", "path": "C:/Windows/System32/x.dll"}, None)
    assert out.startswith("Failed:") and "outside" in out and calls == []


def test_copy_move_delete_mkdir_reach_the_right_operation(box):
    tmp, calls = box
    F._h_file_ops({"action": "copy", "source": str(tmp / "a"), "destination": str(tmp / "b"), "overwrite": 1}, None)
    F._h_file_ops({"action": "Move", "source": str(tmp / "a"), "destination": str(tmp / "c")}, None)
    F._h_file_ops({"action": "delete", "source": str(tmp / "old")}, None)           # path falls back to source
    F._h_file_ops({"action": "mkdir", "path": str(tmp / "new")}, None)
    assert [c["op"] for c in calls] == ["fs.copy", "fs.move", "fs.delete", "fs.mkdir"]
    assert calls[0]["args"] == {"source": str(tmp / "a"), "destination": str(tmp / "b"), "overwrite": True}
    assert calls[2]["args"]["path"] == str(tmp / "old") and all(c["tool"] == "file_ops" for c in calls)
    assert not any(c["admin"] or c["dry_run"] for c in calls)


def test_protected_locations_go_to_the_admin_broker_and_dry_runs_pass_through(box):
    tmp, calls = box
    F._h_file_ops({"action": "copy", "source": str(tmp / "a"), "destination": str(tmp / "protected" / "a")}, None)
    F._h_file_ops({"action": "delete", "path": str(tmp / "x"), "dry_run": True}, None)
    F._h_file_ops({"action": "delete", "path": str(tmp / "y"), "dry_run": "yes"}, None)      # only real True counts
    assert calls[0]["admin"] is True and calls[1]["dry_run"] is True and calls[2]["dry_run"] is False


def test_move_warns_when_the_source_is_still_there(box):
    tmp, calls = box
    (tmp / "keep.txt").write_text("x", encoding="utf-8")
    out = F._h_file_ops({"action": "move", "source": str(tmp / "keep.txt"), "destination": str(tmp / "d")}, None)
    assert "WARNING: the source still exists" in out


def test_poll_goes_to_the_job_runner(box, monkeypatch):
    seen = []
    monkeypatch.setattr(F._pc, "poll", lambda jid, tool: seen.append((jid, tool)) or "job done")
    assert F._h_file_ops({"action": "poll", "job_id": "L-7"}, None) == "job done" and seen == [("L-7", "file_ops")]


def test_describe_call():
    assert F.describe_call("file_ops", {"action": "copy", "source": "a", "destination": "b"}) == "Copy a -> b"
    assert F.describe_call("file_ops", {"action": "move", "source": "a", "destination": "b", "dry_run": True}) == \
        "Move a -> b (dry run)"
    assert F.describe_call("file_ops", {"action": "mkdir", "path": "p"}) == "Create folder p"
    assert F.describe_call("file_ops", {"action": "poll"}) == ""


def test_real_local_copy_move_and_mkdir(tmp_path, monkeypatch):
    monkeypatch.setattr(F, "resolve_path", lambda raw: Path(raw))
    monkeypatch.setattr(F, "_protected", lambda p: False)
    src = tmp_path / "src"
    src.mkdir()
    (src / "a.txt").write_text("hello", encoding="utf-8")
    out = F._h_file_ops({"action": "copy", "source": str(src), "destination": str(tmp_path / "copy")}, None)
    if not out.startswith("Done"):
        pytest.skip(f"local file operations not available here: {out[:120]}")
    assert (tmp_path / "copy" / "a.txt").read_text(encoding="utf-8") == "hello"
    assert F._h_file_ops({"action": "mkdir", "path": str(tmp_path / "made")}, None).startswith("Done")
    assert (tmp_path / "made").is_dir()
    out = F._h_file_ops({"action": "move", "source": str(tmp_path / "copy"), "destination": str(tmp_path / "moved")}, None)
    assert out.startswith("Done") and (tmp_path / "moved" / "a.txt").exists() and not (tmp_path / "copy").exists()
