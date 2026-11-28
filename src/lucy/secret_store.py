"""Secrets kept encrypted for your Windows account instead of in plain files (plan item G5).

What lives here: the Google sign-in token, the Google OAuth client secret, and connector tokens (GitHub, Hugging Face,
...). Each secret is one file in runtime/secrets/, encrypted with Windows DPAPI (CryptProtectData): only YOUR Windows
account on THIS PC can read it. A zip of the project, a backup, or another user cannot. (Lucy's own tools run as you,
so this protects against leaks, not against Lucy herself; the safety layer also denies runtime/secrets to her file
tools.) New PC or reset Windows profile: sign in again (google_auth.bat, re-enter connector tokens).

    python -m lucy.secret_store status     what is stored, and any plain-text secrets still lying around
    python -m lucy.secret_store migrate    move plain-text secrets in now (they also move on first use)

Backends: "dpapi" (Windows, default there), "file" (NOT encrypted: tests and non-Windows only; chosen with
LUCY_SECRET_BACKEND=file or automatically off Windows). LUCY_SECRET_DIR overrides the folder.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import sys
from pathlib import Path

MARK = "@secret-store:"                       # what the connectors table holds instead of a token
_PLAIN_HEADER = b"LUCY-PLAIN-1\n"
_ENTROPY = b"lucy-core-secret-store-v1"


class SecretStoreError(Exception):
    pass


def backend() -> str:
    b = (os.environ.get("LUCY_SECRET_BACKEND") or "").strip().lower()
    if b in ("dpapi", "file"):
        return b
    return "dpapi" if os.name == "nt" else "file"


def folder() -> Path:
    env = os.environ.get("LUCY_SECRET_DIR")
    if env:
        return Path(env)
    from lucy import paths
    return Path(paths.RUNTIME) / "secrets"


def _file(name: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", name.strip().lower())
    if not safe or safe.startswith("."):
        raise SecretStoreError(f"bad secret name {name!r}")
    return folder() / f"{safe}.bin"


# ------------------------------------------------------------------------------------------------ Windows DPAPI
def _dpapi(data: bytes, protect: bool) -> bytes:
    import ctypes
    from ctypes import wintypes

    class BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    def blob(b: bytes):
        buf = ctypes.create_string_buffer(b, len(b))
        return BLOB(len(b), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf

    crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    data_in, _keep1 = blob(data)
    entropy, _keep2 = blob(_ENTROPY)
    out = BLOB()
    flags = 0x1                                                   # CRYPTPROTECT_UI_FORBIDDEN
    if protect:
        crypt32.CryptProtectData.argtypes = [ctypes.POINTER(BLOB), wintypes.LPCWSTR, ctypes.POINTER(BLOB),
                                             ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(BLOB)]
        ok = crypt32.CryptProtectData(ctypes.byref(data_in), "Lucy Core", ctypes.byref(entropy), None, None, flags,
                                      ctypes.byref(out))
    else:
        crypt32.CryptUnprotectData.argtypes = [ctypes.POINTER(BLOB), ctypes.c_void_p, ctypes.POINTER(BLOB),
                                               ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(BLOB)]
        ok = crypt32.CryptUnprotectData(ctypes.byref(data_in), None, ctypes.byref(entropy), None, None, flags,
                                        ctypes.byref(out))
    if not ok:
        raise SecretStoreError(f"Windows could not {'encrypt' if protect else 'decrypt'} the secret "
                               f"(error {ctypes.GetLastError()}); was it saved by another "
                               "Windows user or on another PC?")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(out.pbData)


def _seal(text: str) -> bytes:
    raw = text.encode("utf-8")
    return _dpapi(raw, True) if backend() == "dpapi" else _PLAIN_HEADER + raw


def _open(data: bytes) -> str:
    if data.startswith(_PLAIN_HEADER):
        if backend() == "dpapi":
            raise SecretStoreError("an unencrypted test secret was found in the Windows store; save it again")
        return data[len(_PLAIN_HEADER):].decode("utf-8")
    if backend() != "dpapi":
        raise SecretStoreError("this secret is encrypted for Windows and cannot be read here")
    return _dpapi(data, False).decode("utf-8")


# ------------------------------------------------------------------------------------------------ API
def put(name: str, value: str) -> None:
    p = _file(name)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_bytes(_seal(value))
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, p)


def get(name: str) -> str | None:
    p = _file(name)
    try:
        data = p.read_bytes()
    except FileNotFoundError:
        return None
    except OSError as e:
        raise SecretStoreError(f"cannot read {p.name}: {e}") from e
    return _open(data)


def delete(name: str) -> bool:
    try:
        _file(name).unlink()
        return True
    except FileNotFoundError:
        return False


def names() -> list[str]:
    d = folder()
    return sorted(p.stem for p in d.glob("*.bin")) if d.is_dir() else []


def migrate_file(name: str, path: Path) -> bool:
    """Move a plain-text secret file into the store. The file is deleted only after the stored copy reads back
    identical. Returns True if something was moved."""
    path = Path(path)
    if not path.is_file():
        return False
    value = path.read_text(encoding="utf-8")
    put(name, value)
    if get(name) != value:
        raise SecretStoreError(f"the encrypted copy of {path.name} did not read back; the plain file was kept")
    path.unlink()
    return True


# ------------------------------------------------------------------------------------------------ connectors
def connector_key(name: str) -> str:
    return "connector_" + re.sub(r"[^a-z0-9]+", "_", (name or "").strip().lower()).strip("_")


def resolve(value):
    """A connectors.token value -> the real token (looks up MARK references; plain values pass through)."""
    if isinstance(value, str) and value.startswith(MARK):
        try:
            return get(value[len(MARK):]) or ""
        except SecretStoreError:
            return ""
    return value


def store_connector_token(name: str, token: str) -> str:
    """Save a connector token; returns what the connectors table should hold ('' stays '')."""
    token = (token or "").strip()
    if not token:
        return ""
    key = connector_key(name)
    put(key, token)
    return MARK + key


def migrate_connectors(conn: sqlite3.Connection) -> int:
    """Move plain tokens in the connectors table into the store (verified), leaving references. Returns the count."""
    moved = 0
    rows = conn.execute("SELECT name, token FROM connectors").fetchall()
    for name, token in rows:
        if not token or str(token).startswith(MARK):
            continue
        ref = store_connector_token(name, str(token))
        if resolve(ref) != str(token).strip():
            raise SecretStoreError(f"the encrypted copy of the {name} token did not read back; kept as it was")
        conn.execute("UPDATE connectors SET token = ? WHERE name = ?", (ref, name))
        moved += 1
    if moved:
        conn.commit()
    return moved


# ------------------------------------------------------------------------------------------------ CLI
def _plain_leftovers(root: Path, runtime: Path) -> list[str]:
    out = [str(p) for p in (runtime / "google_token.json", root / "google_client_secret.json") if p.is_file()]
    db = runtime / "sessions.sqlite"
    if db.is_file():
        try:
            c = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True, timeout=2)
            try:
                n = c.execute(f"SELECT COUNT(*) FROM connectors WHERE token != '' AND token NOT LIKE '{MARK}%'").fetchone()[0]
            finally:
                c.close()
            if n:
                out.append(f"{n} connector token(s) in sessions.sqlite")
        except sqlite3.Error:
            pass
    return out


def migrate_all(root: Path, runtime: Path) -> list[str]:
    done = []
    if migrate_file("google_token", runtime / "google_token.json"):
        done.append("Google sign-in token")
    if migrate_file("google_client_secret", root / "google_client_secret.json"):
        done.append("Google client secret")
    db = runtime / "sessions.sqlite"
    if db.is_file():
        c = sqlite3.connect(str(db), timeout=5)
        try:
            n = migrate_connectors(c)
        finally:
            c.close()
        if n:
            done.append(f"{n} connector token(s)")
    return done


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    from lucy import paths
    root, runtime = Path(paths.ROOT), Path(paths.RUNTIME)
    cmd = argv[0] if argv else "status"
    if cmd == "migrate":
        try:
            done = migrate_all(root, runtime)
        except SecretStoreError as e:
            print(f"Stopped: {e}")
            return 1
        print("Moved into encrypted storage: " + (", ".join(done) if done else "nothing to move"))
        return 0
    if cmd == "status":
        print(f"Backend: {backend()}{'' if backend() == 'dpapi' else '  (NOT encrypted: tests / non-Windows)'}")
        print(f"Folder: {folder()}")
        print("Stored: " + (", ".join(names()) or "(none)"))
        left = _plain_leftovers(root, runtime)
        print("Plain-text secrets left: " + ("; ".join(left) if left else "none"))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
