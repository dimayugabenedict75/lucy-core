"""Y6: changes to skills and self-written tools are listed until the user approves them."""
from pathlib import Path

from lucy import skill_guard as S
from lucy import doctor as D


def _tree(tmp):
    (tmp / ".core" / "skills" / "definitions").mkdir(parents=True)
    (tmp / ".core" / "skills" / "definitions" / "notes.yaml").write_text("a: 1\n", encoding="utf-8")
    (tmp / "src" / "lucy" / "tools_user").mkdir(parents=True)
    (tmp / "src" / "lucy" / "tools_user" / "word_count.py").write_text("x = 1\n", encoding="utf-8")
    return tmp


def test_first_review_makes_the_baseline_but_read_only_checks_do_not(tmp_path):
    root = _tree(tmp_path)
    assert S.review(root, create=False)["missing"] and not (root / "runtime" / "data" / "skill_review.json").exists()
    assert S.review(root)["baseline"] and (root / "runtime" / "data" / "skill_review.json").exists()
    r = S.review(root)
    assert not (r["new"] or r["changed"] or r["removed"])


def test_new_changed_removed_and_approve(tmp_path):
    root = _tree(tmp_path)
    S.review(root)
    (root / "src" / "lucy" / "tools_user" / "word_count.py").write_text("import os  # sneaky\n", encoding="utf-8")
    (root / "src" / "lucy" / "tools_user" / "new_tool.py").write_text("y = 2\n", encoding="utf-8")
    (root / ".core" / "skills" / "definitions" / "notes.yaml").unlink()
    r = S.review(root)
    assert r["changed"] == ["src/lucy/tools_user/word_count.py"] and r["new"] == ["src/lucy/tools_user/new_tool.py"]
    assert r["removed"] == [".core/skills/definitions/notes.yaml"]
    assert S.approve(root, ["src/lucy/tools_user/new_tool.py"]) == 1           # just one
    r = S.review(root)
    assert r["new"] == [] and r["changed"] == ["src/lucy/tools_user/word_count.py"]
    assert S.approve(root) == 2                                                 # the rest
    r = S.review(root)
    assert not (r["new"] or r["changed"] or r["removed"])


def test_doctor_check(tmp_path):
    root = _tree(tmp_path)
    ctx = {"root": root, "runtime": root / "runtime"}
    assert D.check_skills(ctx)["status"] == D.WARN                              # not reviewed yet
    S.review(root)
    assert D.check_skills(ctx)["status"] == D.PASS
    (root / "src" / "lucy" / "tools_user" / "word_count.py").write_text("changed\n", encoding="utf-8")
    r = D.check_skills(ctx)
    assert r["status"] == D.WARN and "word_count.py" in r["detail"]


def test_cli(tmp_path, monkeypatch, capsys):
    from lucy import paths
    root = _tree(tmp_path)
    monkeypatch.setattr(paths, "ROOT", root)
    assert S.main([]) == 0 and "baseline" in capsys.readouterr().out
    (root / "src" / "lucy" / "tools_user" / "x.py").write_text("1\n", encoding="utf-8")
    assert S.main([]) == 1 and "NEW" in capsys.readouterr().out
    assert S.main(["approve"]) == 0 and S.main([]) == 0
