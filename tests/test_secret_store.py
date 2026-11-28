"""G5: Google sign-in, Google client secret and connector tokens live in the encrypted store; plain files and plain
table values move in and are removed only after the stored copy reads back."""
import json
import os
import sqlite3
from pathlib import Path

import pytest

from lucy import secret_store as S


@pytest.fixture(autouse=True)
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("LUCY_SECRET_DIR", str(tmp_path / "secrets"))
    if os.name != "nt":
        monkeypatch.setenv("LUCY_SECRET_BACKEND", "file")
    return tmp_path / "secrets"


def test_roundtrip_delete_and_names(store):
    S.put("google_token", '{"a": 1}')
    assert S.get("google_token") == '{"a": 1}' and S.names() == ["google_token"]
    assert S.get("missing") is None
    assert S.delete("google_token") and not S.delete("google_token") and S.get("google_token") is None
    for bad in ("..", "", ".hidden"):
        with pytest.raises(S.SecretStoreError):
            S._file(bad)


@pytest.mark.skipif(os.name != "nt", reason="DPAPI exists only on Windows")
def test_windows_dpapi_encrypts(store, monkeypatch):
    monkeypatch.setenv("LUCY_SECRET_BACKEND", "dpapi")
    S.put("connector_github", "ghp_" + "x" * 36)
    raw = (store / "connector_github.bin").read_bytes()
    assert b"ghp_" not in raw and not raw.startswith(b"LUCY-PLAIN")
    assert S.get("connector_github") == "ghp_" + "x" * 36


def test_migrate_file_deletes_only_after_verified(tmp_path, monkeypatch):
    f = tmp_path / "google_token.json"
    f.write_text('{"refresh_token": "r"}', encoding="utf-8")
    assert S.migrate_file("google_token", f) and not f.exists()
    assert S.get("google_token") == '{"refresh_token": "r"}'
    assert S.migrate_file("google_token", f) is False                       # nothing left to move
    g = tmp_path / "google_client_secret.json"
    g.write_text('{"installed": {}}', encoding="utf-8")
    monkeypatch.setattr(S, "get", lambda name: "something else")           # the copy does not read back
    with pytest.raises(S.SecretStoreError):
        S.migrate_file("google_client_secret", g)
    assert g.exists()                                                       # kept


def test_connectors_move_into_the_store_and_resolve(tmp_path):
    db = tmp_path / "sessions.sqlite"
    c = sqlite3.connect(str(db))
    c.execute("CREATE TABLE connectors (connector_id INTEGER PRIMARY KEY, name TEXT UNIQUE, token TEXT)")
    c.executemany("INSERT INTO connectors (name, token) VALUES (?, ?)",
                  [("github", "ghp_" + "a" * 36), ("huggingface", ""), ("My Service", "tok-1234567890abcdefghij")])
    c.commit()
    assert S.migrate_connectors(c) == 2 and S.migrate_connectors(c) == 0
    rows = dict(c.execute("SELECT name, token FROM connectors").fetchall())
    assert rows["huggingface"] == "" and all(v.startswith(S.MARK) for k, v in rows.items() if k != "huggingface")
    assert S.resolve(rows["github"]) == "ghp_" + "a" * 36 and S.resolve(rows["My Service"]) == "tok-1234567890abcdefghij"
    assert S.resolve("plain-value") == "plain-value" and S.resolve(S.MARK + "gone") == ""
    assert b"ghp_" not in db.read_bytes()                                   # no token left in the database file
    c.close()


def test_google_token_and_client_secret_use_the_store(tmp_path, monkeypatch):
    from lucy.tools import _google_auth as ga
    token, client = tmp_path / "google_token.json", tmp_path / "google_client_secret.json"
    monkeypatch.setattr(ga, "TOKEN_PATH", token)
    monkeypatch.setattr(ga, "CLIENT_SECRET", client)
    with pytest.raises(ga.GoogleToolError, match="not signed in"):
        ga._read_token_info()
    token.write_text(json.dumps({"refresh_token": "r", "scopes": ga.SCOPES}), encoding="utf-8")
    assert ga._read_token_info()["refresh_token"] == "r" and not token.exists()   # moved in on first use

    class Creds:
        def to_json(self):
            return json.dumps({"refresh_token": "r2"})
    token.write_text("old plain copy", encoding="utf-8")
    ga._save(Creds())
    assert not token.exists() and json.loads(S.get("google_token"))["refresh_token"] == "r2"
    with pytest.raises(ga.GoogleToolError, match="missing"):
        ga._client_config()
    client.write_text(json.dumps({"installed": {"client_id": "x"}}), encoding="utf-8")
    assert ga._client_config()["installed"]["client_id"] == "x" and not client.exists()
    assert ga._client_config()["installed"]["client_id"] == "x"             # now from the store
    client.write_text(json.dumps({"installed": {"client_id": "rotated"}}), encoding="utf-8")   # H1: new download
    assert ga._client_config()["installed"]["client_id"] == "rotated" and not client.exists()


def test_creds_reads_connector_references(tmp_path, monkeypatch):
    # Its own runtime folder: the shared test runtime's sessions.sqlite is held open by api.py in the same process
    # (Windows then refuses to delete it: WinError 32 in the 2026-11-28 run).
    from lucy import paths
    from lucy.tools import _creds
    monkeypatch.setattr(paths, "RUNTIME", tmp_path)
    db = tmp_path / "sessions.sqlite"
    c = sqlite3.connect(str(db))
    c.execute("CREATE TABLE IF NOT EXISTS connectors (connector_id INTEGER PRIMARY KEY, name TEXT UNIQUE, token TEXT)")
    c.execute("INSERT OR REPLACE INTO connectors (name, token) VALUES ('github', ?)",
              (S.store_connector_token("github", "ghp_" + "c" * 36),))
    c.commit()
    c.close()
    assert _creds._from_connectors("github") == "ghp_" + "c" * 36


def test_status_and_migrate_cli(tmp_path, capsys, monkeypatch):
    assert S.main(["status"]) == 0 and "Backend:" in capsys.readouterr().out
    assert S.main(["migrate"]) == 0 and "Moved into encrypted storage" in capsys.readouterr().out
