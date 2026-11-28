"""O1: lucy doctor. Every check returns PASS/WARN/FAIL with a detail, never raises, never prints the key."""
import json
import os

import pytest

from lucy import doctor as D


@pytest.fixture(autouse=True)
def no_real_network(monkeypatch):
    """Connecting to a closed local port takes ~2 s on Windows; the checks' logic does not need real ports."""
    monkeypatch.setattr(D, "_port_open", lambda port, host="127.0.0.1", timeout=0.5: False)
    monkeypatch.setattr(D, "_http_ok", lambda url, timeout=2.0: False)


def test_every_check_returns_a_result():
    results = D.run_all()
    assert len(results) == len(D.CHECKS)
    for r in results:
        assert set(r) == {"name", "status", "detail", "hint"} and r["status"] in (D.PASS, D.WARN, D.FAIL), r


def test_the_key_is_never_shown(monkeypatch, capsys):
    monkeypatch.setenv("DEV_API_KEY", "k" * 48)
    D.main([])
    D.main(["--json"])
    assert "k" * 48 not in capsys.readouterr().out


def test_weak_key_fails_and_sets_the_exit_code(monkeypatch, capsys):
    monkeypatch.setenv("DEV_API_KEY", "dev-harness")
    rows = {r["name"]: r for r in json.loads((D.main(["--json"]), capsys.readouterr().out)[1])}
    assert rows["API key"]["status"] == D.FAIL
    assert D.main([]) == 1


def test_a_crashing_check_becomes_a_warning():
    @D._check("Broken")
    def broken(ctx):
        raise RuntimeError("boom")
    r = D.run_all([broken])[0]
    assert r["status"] == D.WARN and "boom" in r["detail"]


def test_seal_check_sees_a_changed_file(tmp_path, monkeypatch):
    from lucy import paths
    from lucy.safety.constitution import Constitution
    p = os.path.join(str(paths.ROOT), ".core", "personas", "lucy.md")
    original = open(p, encoding="utf-8").read()
    try:
        with open(p, "a", encoding="utf-8") as f:
            f.write("\nchanged by test\n")
        r = D.run_all([D.check_seal])[0]
        assert r["status"] == D.FAIL and "lucy.md" in r["detail"]
    finally:
        with open(p, "w", encoding="utf-8") as f:
            f.write(original)
        Constitution(paths.ROOT).seal(by="tests (mirror)")
    assert D.run_all([D.check_seal])[0]["status"] == D.PASS


def test_audit_check(tmp_path):
    from lucy.safety.audit import AuditLog
    log = tmp_path / "logs" / "audit.jsonl"
    AuditLog(log).write(tool="t")
    assert D.check_audit({"runtime": tmp_path})["status"] == D.PASS
    log.write_text(log.read_text(encoding="utf-8").replace('"t"', '"u"'), encoding="utf-8")
    r = D.check_audit({"runtime": tmp_path})
    assert r["status"] == D.FAIL and "line 1" in r["detail"]
