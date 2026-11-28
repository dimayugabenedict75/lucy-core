"""`python -m lucy <command>` / lucy.ps1: every command reaches the right module."""
import pytest

import lucy.__main__ as M


def test_help_and_unknown(capsys):
    assert M.main([]) == 0 and "doctor" in capsys.readouterr().out
    assert M.main(["nope"]) == 2 and "Unknown command" in capsys.readouterr().out


@pytest.mark.parametrize("argv,module,attr,expect", [
    (["doctor", "--json"], "lucy.doctor", "main", ["--json"]),
    (["secrets"], "lucy.secret_store", "main", ["status"]),
    (["secrets", "migrate"], "lucy.secret_store", "main", ["migrate"]),
    (["backup"], "lucy.backup", "main", ["run"]),
    (["backup", "list"], "lucy.backup", "main", ["list"]),
    (["disk"], "lucy.disk", "main", []),
    (["db", "--fix"], "lucy.dbcare", "main", ["--fix"]),
    (["pin", "set"], "lucy.server.netguard", "main", ["set-pin"]),
    (["pin", "clear"], "lucy.server.netguard", "main", ["clear-pin"]),
    (["pin"], "lucy.server.netguard", "main", ["status"]),
    (["scrub-logs"], "lucy.server.netguard", "main", ["scrub-logs"]),
])
def test_dispatch(monkeypatch, argv, module, attr, expect):
    import importlib
    mod = importlib.import_module(module)
    seen = []
    monkeypatch.setattr(mod, attr, lambda a: seen.append(list(a)) or 0)
    assert M.main(argv) == 0 and seen == [expect]


def test_coverage_and_lint_explain_missing_packages(monkeypatch, capsys):
    monkeypatch.setattr(M, "find_spec", lambda name: None)
    assert M.main(["coverage"]) == 1 and "pip install pytest-cov" in capsys.readouterr().out
    assert M.main(["lint"]) == 1 and "pip install ruff" in capsys.readouterr().out
