"""Safe update with automatic rollback (plan V3 D5): lucy/updater.py (`.\\lucy.ps1 update <zip>`)."""
import json
import zipfile

import pytest

from lucy import updater as U


def _tree(tmp_path):
    root = tmp_path / "Lucy_Core"
    (root / "src" / "lucy" / "safety").mkdir(parents=True)
    (root / "ui").mkdir()
    (root / "tests").mkdir()
    (root / "src" / "lucy" / "a.py").write_text("A = 1\n")
    (root / "ui" / "chat.js").write_bytes(b"old();\r\n")
    (root / "tests" / "test_old_name.py").write_text("def test_x():\n    pass\n")
    (root / "runtime").mkdir()
    return root


def _zip(tmp_path, files, name="up.zip"):
    z = tmp_path / name
    with zipfile.ZipFile(z, "w") as f:
        for n, data in files.items():
            f.writestr(n, data)
    return z


@pytest.mark.parametrize("bad", ["../evil.py", "/etc/x", "C:/x.py", "runtime/sessions.sqlite", ".venv/x.py",
                                 "google_client_secret.json", "src/x\\..\\y.py", "foo/bar.py", "src/lucy/data.sqlite",
                                 ".core/constitution.lock", "random.exe", "lucy_avatar/target/release/lucy_avatar.exe",
                                 "lucy_avatar/models/2wintails/x.moc3", "lucy_avatar/web/vendor/live2d-engine.js"])
def test_unsafe_entries_refuse_the_whole_zip(tmp_path, bad):
    root = _tree(tmp_path)
    z = _zip(tmp_path, {"src/lucy/a.py": "A = 2\n", bad: "x"})
    with pytest.raises(U.UpdateError):
        U.plan(z, root)


def test_plan_sorts_new_changed_same_and_deletes(tmp_path):
    root = _tree(tmp_path)
    z = _zip(tmp_path, {"src/lucy/a.py": "A = 2\n", "ui/chat.js": b"old();\r\n", "tests/test_new_name.py": "x = 1\n",
                        U.MANIFEST_NAME: json.dumps({"note": "phase D", "delete": ["tests/test_old_name.py",
                                                                                     "tests/gone_already.py"]})})
    p = U.plan(z, root)
    assert p["new"] == ["tests/test_new_name.py"] and p["changed"] == ["src/lucy/a.py"]
    assert p["same"] == ["ui/chat.js"] and p["delete"] == ["tests/test_old_name.py"] and p["note"] == "phase D"
    bad = _zip(tmp_path, {U.MANIFEST_NAME: json.dumps({"delete": ["runtime/sessions.sqlite"]})}, "bad.zip")
    with pytest.raises(U.UpdateError):
        U.plan(bad, root)


def test_apply_then_rollback_restores_every_byte(tmp_path):
    root = _tree(tmp_path)
    before = {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}
    z = _zip(tmp_path, {"src/lucy/a.py": "A = 2\n", "ui/chat.js": b"new();\r\n", "src/lucy/b.py": "B = 1\n",
                        U.MANIFEST_NAME: json.dumps({"delete": ["tests/test_old_name.py"]})})
    p = U.plan(z, root)
    snap = U.snapshot(p, root, "update-test")
    U.apply(p, root)
    assert (root / "src/lucy/a.py").read_text() == "A = 2\n" and (root / "src/lucy/b.py").is_file()
    assert (root / "ui/chat.js").read_bytes() == b"new();\r\n" and not (root / "tests/test_old_name.py").exists()
    U.rollback(snap, root)
    after = {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()
             and "backups" not in p.parts}
    assert after == before


def test_failed_tests_roll_back_automatically(tmp_path, monkeypatch):
    root = _tree(tmp_path)
    from lucy import backup
    monkeypatch.setattr(backup, "lucy_is_running", lambda *a, **k: False)
    monkeypatch.setattr(U, "run_tests", lambda r, w: (1, "1 failed"))
    z = _zip(tmp_path, {"src/lucy/a.py": "A = 2\n", "src/lucy/b.py": "B = 1\n"})
    lines = []
    assert U.update(z, root, data_backup=False, say=lines.append) == 1
    assert (root / "src/lucy/a.py").read_text() == "A = 1\n" and not (root / "src/lucy/b.py").exists()
    assert any("rolled back" in ln for ln in lines)
    assert U.history(root)[-1]["result"] == "rolled back"


def test_success_is_logged_and_can_be_undone_by_hand(tmp_path, monkeypatch):
    root = _tree(tmp_path)
    from lucy import backup
    monkeypatch.setattr(backup, "lucy_is_running", lambda *a, **k: False)
    monkeypatch.setattr(U, "run_tests", lambda r, w: (0, "3 passed"))
    z = _zip(tmp_path, {"src/lucy/a.py": "A = 2\n"})
    assert U.update(z, root, data_backup=False, say=lambda *_: None) == 0
    assert (root / "src/lucy/a.py").read_text() == "A = 2\n" and U.history(root)[-1]["result"] == "ok"
    U.rollback(U.find_snapshot(root), root)
    assert (root / "src/lucy/a.py").read_text() == "A = 1\n"


def test_refuses_while_lucy_runs_and_dry_run_changes_nothing(tmp_path, monkeypatch):
    root = _tree(tmp_path)
    from lucy import backup
    z = _zip(tmp_path, {"src/lucy/a.py": "A = 2\n"})
    assert U.update(z, root, dry_run=True, say=lambda *_: None) == 0
    assert (root / "src/lucy/a.py").read_text() == "A = 1\n"
    monkeypatch.setattr(backup, "lucy_is_running", lambda *a, **k: True)
    with pytest.raises(U.UpdateError):
        U.update(z, root, data_backup=False, say=lambda *_: None)


def test_sealed_files_are_named(tmp_path):
    from lucy import paths
    sealed = U.sealed_paths(paths.ROOT)
    assert "src/lucy/safety/policy.py" in sealed and ".core/permissions.yaml" in sealed
    assert "src/lucy/tools/registry.py" in sealed and "src/lucy/server/api.py" not in sealed


def test_lucy_avatar_code_is_accepted(tmp_path):
    root = _tree(tmp_path)
    z = _zip(tmp_path, {"lucy_avatar/src/main.rs": "fn main() {}\n", "lucy_avatar/web/renderer.js": "//\n",
                        "lucy_avatar/web/vendor/README.txt": "fetched\n"})
    p = U.plan(z, root)
    assert sorted(p["new"]) == ["lucy_avatar/src/main.rs", "lucy_avatar/web/renderer.js", "lucy_avatar/web/vendor/README.txt"]
