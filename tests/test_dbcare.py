"""V5: database care finds every database, reports integrity and wasted space, compacts only when worth it, never
touches damaged or busy files, and feeds the doctor."""
import sqlite3

from lucy import dbcare
from lucy import doctor as D


def _db(path, rows=0, blob=b""):
    path.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(path))
    c.execute("CREATE TABLE IF NOT EXISTS t (x BLOB)")
    c.executemany("INSERT INTO t VALUES (?)", [(blob,)] * rows)
    c.commit()
    return c


def test_finds_databases_but_not_backups_or_other_files(tmp_path):
    _db(tmp_path / "sessions.sqlite").close()
    _db(tmp_path / "data" / "knowledge.sqlite").close()
    _db(tmp_path / "backups" / "db" / "old.sqlite").close()
    (tmp_path / "notes.sqlite").write_text("not really sqlite")
    names = [p.name for p in dbcare.databases(tmp_path)]
    assert names == ["knowledge.sqlite", "sessions.sqlite"]


def test_check_and_vacuum_when_much_space_is_wasted(tmp_path):
    p = tmp_path / "big.sqlite"
    c = _db(p, rows=400, blob=b"x" * 8000)
    c.execute("DELETE FROM t")
    c.commit()
    c.close()
    info = dbcare.check(p)
    assert info["integrity"] == "ok" and info["wasted"] > 0.5 and info["bytes"] > dbcare.MIN_VACUUM_BYTES
    done = dbcare.maintain(p)
    assert done["optimized"] and done["vacuumed"] and done["bytes_after"] < done["bytes_before"]
    assert dbcare.check(p)["wasted"] < 0.1


def test_small_or_tidy_databases_are_not_vacuumed(tmp_path):
    p = tmp_path / "small.sqlite"
    _db(p, rows=5, blob=b"x").close()
    done = dbcare.maintain(p)
    assert done["optimized"] and not done["vacuumed"]


def test_damaged_database_is_reported_and_left_alone(tmp_path):
    p = tmp_path / "bad.sqlite"
    _db(p, rows=50, blob=b"y" * 2000).close()
    raw = bytearray(p.read_bytes())
    raw[4096:8192] = b"\xff" * 4096                                    # wreck a page, keep the header
    p.write_bytes(bytes(raw))
    info = dbcare.check(p)
    assert info["integrity"] != "ok"
    assert "skipped" in dbcare.maintain(p)["note"]
    assert p.read_bytes() == bytes(raw)                               # untouched


def test_doctor_databases_check(tmp_path):
    ctx = {"runtime": tmp_path}
    assert D.check_databases(ctx)["status"] == D.WARN                # none yet
    _db(tmp_path / "sessions.sqlite", rows=3, blob=b"z").close()
    assert D.check_databases(ctx)["status"] == D.PASS
