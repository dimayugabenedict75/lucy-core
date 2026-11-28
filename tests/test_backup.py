"""lucy.backup (plan item G4): backups of runtime/ and .core/, safe while databases are open, no secrets,
verified, pruned, restorable."""
import sqlite3
import sys
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from lucy import backup as bk  # noqa: E402


def _db(path, rows, wal=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(path))
    if wal:
        c.execute("PRAGMA journal_mode=WAL")
    c.execute("CREATE TABLE IF NOT EXISTS messages (id INTEGER PRIMARY KEY, text TEXT)")
    c.executemany("INSERT INTO messages (text) VALUES (?)", [(r,) for r in rows])
    c.commit()
    return c


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setattr(bk, "lucy_is_running", lambda port=None: False)
    root, dest = tmp_path / "Lucy_Core", tmp_path / "backups"
    rt = root / "runtime"
    c = _db(rt / "sessions.sqlite", ["hello", "world"], wal=True)          # stays open, like a running Lucy
    c.execute("CREATE TABLE connectors (connector_id INTEGER PRIMARY KEY, name TEXT UNIQUE, token TEXT)")
    c.execute("INSERT INTO connectors (name, token) VALUES ('github', 'ghp_REALTOKEN123')")
    c.commit()
    _db(rt / "data" / "knowledge.sqlite", ["I like tea"]).close()
    (rt / "data" / "notes.json").write_text('{"a": 1}', encoding="utf-8")
    (rt / "google_token.json").write_text("SECRET", encoding="utf-8")
    (rt / "approval_pin.json").write_text("SECRET", encoding="utf-8")
    (rt / "lucy_core.log").write_text("log", encoding="utf-8")
    (rt / "logs").mkdir()
    (rt / "logs" / "x.txt").write_text("log", encoding="utf-8")
    (rt / "backups" / "db").mkdir(parents=True)
    (rt / "backups" / "db" / "old.sqlite").write_bytes(b"x")
    (root / ".core" / "personas").mkdir(parents=True)
    (root / ".core" / "personas" / "lucy.md").write_text("I am Lucy.", encoding="utf-8")
    (root / ".core" / ".env").write_text("SECRET", encoding="utf-8")
    yield root, dest, c
    c.close()


def test_backup_contents_and_no_secrets(world):
    root, dest, live = world
    z = bk.make_backup(root, dest)
    assert z.name.startswith(bk.PREFIX) and z.suffix == ".zip" and not list(dest.glob("*.partial"))
    names = set(zipfile.ZipFile(z).namelist())
    assert {"runtime/sessions.sqlite", "runtime/data/knowledge.sqlite", "runtime/data/notes.json",
            ".core/personas/lucy.md", "manifest.json"} <= names
    for bad in ("runtime/google_token.json", "runtime/approval_pin.json", "runtime/lucy_core.log",
                "runtime/logs/x.txt", "runtime/backups/db/old.sqlite", ".core/.env"):
        assert bad not in names, bad
    raw = b"".join(zipfile.ZipFile(z).read(n) for n in names)
    assert b"ghp_REALTOKEN123" not in raw and b"SECRET" not in raw
    assert bk.verify(z) == []


def test_backup_sees_committed_rows_of_an_open_wal_database(world, tmp_path):
    root, dest, live = world
    live.execute("INSERT INTO messages (text) VALUES ('written while running')")
    live.commit()                                                       # still only in the -wal file
    z = bk.make_backup(root, dest)
    out = tmp_path / "s.sqlite"
    out.write_bytes(zipfile.ZipFile(z).read("runtime/sessions.sqlite"))
    rows = [r[0] for r in sqlite3.connect(str(out)).execute("SELECT text FROM messages")]
    assert rows == ["hello", "world", "written while running"]


def test_verify_catches_damage(world, tmp_path):
    root, dest, _ = world
    z = bk.make_backup(root, dest)
    bad = tmp_path / (bk.PREFIX + "20000101-000000.zip")
    with zipfile.ZipFile(z) as src, zipfile.ZipFile(bad, "w") as out:
        for n in src.namelist():
            data = src.read(n)
            out.writestr(n, b"not a database at all" if n == "runtime/data/knowledge.sqlite" else data)
    assert any("knowledge.sqlite" in p for p in bk.verify(bad))
    assert bk.verify(tmp_path / "missing.zip")


def test_restore_puts_data_back_and_keeps_todays_tokens(world):
    root, dest, live = world
    z = bk.make_backup(root, dest)
    live.execute("INSERT INTO messages (text) VALUES ('after the backup')")
    live.execute("UPDATE connectors SET token = 'ghp_NEWTOKEN456'")
    live.commit()
    live.close()
    (root / ".core" / "personas" / "lucy.md").write_text("broken persona", encoding="utf-8")
    r = bk.restore(z, root, dest)
    assert r["restored"] >= 4 and "-pre-restore" in r["pre_restore"].name
    c = sqlite3.connect(str(root / "runtime" / "sessions.sqlite"))
    assert [t for (t,) in c.execute("SELECT text FROM messages")] == ["hello", "world"]
    assert c.execute("SELECT token FROM connectors WHERE name='github'").fetchone()[0] == "ghp_NEWTOKEN456"
    c.close()
    assert (root / ".core" / "personas" / "lucy.md").read_text(encoding="utf-8") == "I am Lucy."
    assert (root / "runtime" / "google_token.json").read_text(encoding="utf-8") == "SECRET"   # untouched


def test_restore_refuses_while_lucy_runs(world, monkeypatch):
    root, dest, _ = world
    z = bk.make_backup(root, dest)
    monkeypatch.setattr(bk, "lucy_is_running", lambda port=None: True)
    with pytest.raises(RuntimeError, match="running"):
        bk.restore(z, root, dest)


def test_restore_refuses_unsafe_paths(world, tmp_path):
    root, dest, _ = world
    z = bk.make_backup(root, dest)
    evil = tmp_path / (bk.PREFIX + "20000101-000001.zip")
    with zipfile.ZipFile(z) as src, zipfile.ZipFile(evil, "w") as out:
        m = bk.read_manifest(z)
        m["files"]["../outside.txt"] = {"sha256": __import__("hashlib").sha256(b"x").hexdigest(), "size": 1, "kind": "file"}
        for n in src.namelist():
            if n != "manifest.json":
                out.writestr(n, src.read(n))
        out.writestr("../outside.txt", b"x")
        out.writestr("manifest.json", __import__("json").dumps(m))
    before = (root / ".core" / "personas" / "lucy.md").read_text(encoding="utf-8")
    with pytest.raises(RuntimeError, match="unsafe"):
        bk.restore(evil, root, dest)
    assert not (root.parent / "outside.txt").exists()
    assert (root / ".core" / "personas" / "lucy.md").read_text(encoding="utf-8") == before   # nothing was written
    assert not list(dest.glob("*pre-restore*"))                                            # refused before starting


def test_prune_keeps_daily_and_weekly(tmp_path):
    now = datetime(2026, 11, 27, 12, 0, 0)
    for d in range(60):                                                # two backups a day for 60 days
        for h in (3, 15):
            t = now - timedelta(days=d, hours=12 - h)
            (tmp_path / f"{bk.PREFIX}{t:%Y%m%d-%H%M%S}.zip").write_bytes(b"z")
    (tmp_path / f"{bk.PREFIX}20250101-000000-pre-restore.zip").write_bytes(b"z")
    bk.prune(tmp_path, keep_daily=7, keep_weekly=4, now=now)
    left = bk.list_backups(tmp_path)
    regular = [p for p in left if "pre-restore" not in p.name]
    assert any("pre-restore" in p.name for p in left)                 # never pruned
    assert len(regular) <= 7 + 4 and len(regular) >= 7
    assert max(p.name for p in regular).startswith(f"{bk.PREFIX}20261127-15")   # newest kept


def test_find_and_cli(world, capsys):
    root, dest, _ = world
    z1 = bk.make_backup(root, dest, now=datetime(2026, 11, 1, 3, 0, 0))
    z2 = bk.make_backup(root, dest, now=datetime(2026, 11, 2, 3, 0, 0))
    assert bk.find(dest, "latest") == z2 and bk.find(dest, "20261101-030000") == z1
    with pytest.raises(FileNotFoundError):
        bk.find(dest, "nope")
    assert bk.main(["list", "--dest", str(dest)]) == 0
    assert z2.name in capsys.readouterr().out
    assert bk.main(["verify", "latest", "--dest", str(dest)]) == 0


def test_default_dest(monkeypatch, tmp_path):
    monkeypatch.setenv("LUCY_BACKUP_DIR", str(tmp_path / "x"))
    assert bk.default_dest() == tmp_path / "x"
    monkeypatch.delenv("LUCY_BACKUP_DIR")
    assert bk.default_dest().name == "LucyBackups"
