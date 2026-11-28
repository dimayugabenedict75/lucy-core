"""O3: Lucy warns when sealed safety files changed, a database is damaged, or backups stopped; checks run at most
every few hours and respect the alert cooldown."""
import os
import sqlite3
import time
from datetime import datetime
from pathlib import Path

from lucy import paths
from lucy.proactive import watchers as W


class _Store:
    def __init__(self):
        self.kv = {}

    def kv_get(self, key, default=None):
        return self.kv.get(key, default)


def _ctx(now, root, runtime, state, cfg=None, store=None):
    cfg = cfg or {"alerts": {"enabled": True, "model_error": False, "model_error_after_seconds": 90,
                             "disk_free_gb": 0, "log_mb": 10 ** 6, "cooldown_hours": 6}}
    return W.Ctx(now=now, dt=datetime.now(), cfg=cfg, store=store or _Store(), policy=None, ui_clients=0,
                 ui_connected_for=0.0, last_user_ts=0.0, session=None, recent=lambda s, n: [], health={},
                 root=Path(root), runtime=Path(runtime), memory=lambda q: "", state=state)


def test_healthy_setup_gives_no_alerts(tmp_path, monkeypatch):
    monkeypatch.setenv("LUCY_BACKUP_DIR", str(tmp_path / "none"))
    assert W.deep_checks(paths.ROOT, tmp_path, {}, time.time()) == {}


def test_changed_sealed_file_alerts(monkeypatch, tmp_path):
    from lucy.safety.constitution import Constitution
    monkeypatch.setenv("LUCY_BACKUP_DIR", str(tmp_path / "none"))
    persona = Path(paths.ROOT) / ".core" / "personas" / "lucy.md"
    old = persona.read_text(encoding="utf-8")
    try:
        persona.write_text(old + "\nchanged\n", encoding="utf-8")
        found = W.deep_checks(paths.ROOT, tmp_path, {}, time.time())
        assert "seal" in found and "seal.bat" in found["seal"]
        assert "seal" not in W.deep_checks(paths.ROOT, tmp_path, {"seal": False}, time.time())
    finally:
        persona.write_text(old, encoding="utf-8")
        Constitution(paths.ROOT).seal(by="tests (mirror)")


def test_damaged_database_alerts(tmp_path, monkeypatch):
    monkeypatch.setenv("LUCY_BACKUP_DIR", str(tmp_path / "none"))
    p = tmp_path / "rt" / "sessions.sqlite"
    p.parent.mkdir()
    c = sqlite3.connect(str(p))
    c.execute("CREATE TABLE t (x BLOB)")
    c.executemany("INSERT INTO t VALUES (?)", [(b"y" * 2000,)] * 50)
    c.commit()
    c.close()
    raw = bytearray(p.read_bytes())
    raw[4096:8192] = b"\xff" * 4096
    p.write_bytes(bytes(raw))
    found = W.deep_checks(paths.ROOT, p.parent, {}, time.time())
    assert "database" in found and "sessions.sqlite" in found["database"]


def test_stale_backups_alert_only_once_backups_exist(tmp_path, monkeypatch):
    dest = tmp_path / "bk"
    monkeypatch.setenv("LUCY_BACKUP_DIR", str(dest))
    assert "backup" not in W.deep_checks(paths.ROOT, tmp_path, {}, time.time())       # never set up: quiet
    dest.mkdir()
    old = dest / "lucy-backup-20261101-030000.zip"
    old.write_bytes(b"z")
    week_ago = time.time() - 7 * 86400
    os.utime(old, (week_ago, week_ago))
    found = W.deep_checks(paths.ROOT, tmp_path, {"backup_days": 2}, time.time())
    assert "backup" in found and "7 days" in found["backup"]
    assert "backup" not in W.deep_checks(paths.ROOT, tmp_path, {"backup_days": 0}, time.time())


def test_alerts_rate_limit_deep_checks_and_respect_cooldown(tmp_path, monkeypatch):
    T0 = 1_800_000_000.0
    calls = []
    monkeypatch.setattr(W, "deep_checks", lambda root, rt, a, now: calls.append(now) or {"backup": "old backup"})
    state, store = {}, _Store()
    out = W.alerts(_ctx(T0, tmp_path, tmp_path, state, store=store))
    assert [c.key for c in out] == ["backup"] and calls == [T0]
    W.alerts(_ctx(T0 + 3600, tmp_path, tmp_path, state, store=store))                 # 1 h later: no new check
    assert calls == [T0]
    store.kv["cool:alert:backup"] = T0 + 7 * 3600                                     # just sent: cooling down
    assert W.alerts(_ctx(T0 + 3 * 3600, tmp_path, tmp_path, state, store=store)) == []
    W.alerts(_ctx(T0 + 6 * 3600 + 1, tmp_path, tmp_path, state, store=store))         # 6 h later: checks again
    assert len(calls) == 2


def test_a_bare_folder_gets_no_deep_alerts(tmp_path):
    """Tests and fresh copies have no .core/: no seal to check, so no false "safety files changed" alarm."""
    (tmp_path / "rt").mkdir()
    assert W.deep_checks(tmp_path, tmp_path / "rt", {"backup_days": 2}, time.time()) == {}


def test_tests_never_see_the_real_backup_folder():
    from lucy import backup
    assert "backups-for-tests" in str(backup.default_dest())


def test_edited_audit_log_alerts(tmp_path, monkeypatch):
    from lucy.safety.audit import AuditLog
    monkeypatch.setenv("LUCY_BACKUP_DIR", str(tmp_path / "none"))
    log = tmp_path / "rt" / "logs" / "audit.jsonl"
    a = AuditLog(log)
    a.write(tool="x", decision="denied")
    a.write(tool="y", decision="denied")
    log.write_text(log.read_text(encoding="utf-8").replace('"denied"', '"approved"', 1), encoding="utf-8")
    found = W.deep_checks(paths.ROOT, tmp_path / "rt", {}, time.time())
    assert "audit" in found and "line 1" in found["audit"]
