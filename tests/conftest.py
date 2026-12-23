r"""Shared test setup. Runs before any test file is imported.

1. G2: tests never touch your real data. LUCY_ROOT points at a throw-away MIRROR of the project (src, ui, .core,
   assets, config files, and an EMPTY runtime/) in the temp folder, and lucy.paths is imported right here so every
   test file sees the mirror, whatever it sets later. Lucy's code is imported FROM THE MIRROR too: the seal check
   (safety/constitution.py) hashes the code next to itself and the config under LUCY_ROOT, so both must be in the
   same tree. The mirror is then sealed as it is, so tests do not depend on whether you ran seal.bat (Lucy herself
   still checks the real seal when she runs). At the end, the real runtime/ databases are compared with how
   they looked at the start: if a test changed one, the run FAILS and names the file.
   Escape hatch (do not use for normal runs): LUCY_TESTS_REAL_ROOT=1.
2. Tests never start the real Stella embed server: memory falls back to TF-IDF unless a test injects its own embedder.
3. DEV_API_KEY is a strong test value: with a weak key the server only answers requests from this PC, and
   TestClient's default client ("testclient") counts as remote. See tests/_net_helpers.py.
4. Temp files: EVERYTHING a test run writes to the temp folder (tmp_path, tempfile.mkdtemp, the mirror, child
   processes) goes into one folder, %TEMP%\lucy-pytest\run-<time>-<pid>, which is deleted when the run ends.
   Folders left by runs that crashed or were stopped are deleted at the start of the next run.
"""
import gc
import os
import shutil
import stat
import sys
import tempfile
import time
from pathlib import Path

# ------------------------------------------------------------------------------- 4. one temp folder per run
_SYSTEM_TEMP = Path(tempfile.gettempdir())
TEMP_BASE = _SYSTEM_TEMP / "lucy-pytest"
RUN_TEMP = TEMP_BASE / f"run-{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}"


def _force_rmtree(path: Path, tries: int = 4) -> bool:
    """Delete a folder; on Windows retry for files that are still being closed or are read-only."""
    def onerror(func, p, _exc):
        try:
            os.chmod(p, stat.S_IWRITE)
            func(p)
        except OSError:
            pass
    for i in range(tries):
        if not path.exists():
            return True
        shutil.rmtree(path, onerror=onerror)
        if not path.exists():
            return True
        gc.collect()                                    # closes forgotten sqlite connections / file handles
        time.sleep(0.5 * (i + 1))
    return not path.exists()


def _pid_alive(pid: int) -> bool:
    try:
        import psutil
        return psutil.pid_exists(pid)
    except Exception:                                   # noqa: BLE001 - no psutil: only age decides
        return True


def _purge_old_runs() -> None:
    """Remove leftovers of earlier runs: our run-* folders whose process is gone (or older than 12 h), and the
    lucy_test_root_* mirrors that older versions of this file put directly into %TEMP%."""
    now = time.time()
    for d in list(TEMP_BASE.glob("run-*")) if TEMP_BASE.is_dir() else []:
        try:
            pid = int(d.name.rsplit("-", 1)[1])
        except ValueError:
            pid = -1
        if (pid > 0 and not _pid_alive(pid)) or now - d.stat().st_mtime > 12 * 3600:
            _force_rmtree(d, tries=1)
    for d in _SYSTEM_TEMP.glob("lucy_test_root_*"):
        if now - d.stat().st_mtime > 600:
            _force_rmtree(d, tries=1)


_purge_old_runs()
RUN_TEMP.mkdir(parents=True, exist_ok=True)
for _var in ("TMP", "TEMP", "TMPDIR", "PYTEST_DEBUG_TEMPROOT"):
    os.environ[_var] = str(RUN_TEMP)                    # child processes inherit it too
tempfile.tempdir = str(RUN_TEMP)

REAL_ROOT = Path(__file__).resolve().parents[1]
REAL_RUNTIME = REAL_ROOT / "runtime"
_MIRROR_DIRS = ("src", "ui", ".core", "assets/logo", "tools", "docs")   # not assets/stickers (27 MB; tests make their own)
_MIRROR_FILES = ("config.yaml", "requirements.txt", "requirements-dev.txt")
_DB_SUFFIXES = (".sqlite", ".sqlite3", ".db")

os.environ.setdefault("LUCY_EMBED", "0")
os.environ.setdefault("LUCY_PC_STATE", "off")     # E4: a laptop on battery / a full-screen app must not hold back test jobs
os.environ.setdefault("LUCY_AWARENESS", "off")    # V6 E: the suite never samples the real desktop (tests pass fakes)
os.environ.setdefault("LUCY_TAILSCALE", "off")       # V8 B: the suite never asks the real Tailscale (tests pass a fake command)
os.environ["DEV_API_KEY"] = "lucy-test-key-0123456789abcdef0123456789abcdef"
os.environ.pop("LUCY_ALLOWED_HOSTS", None)
os.environ.pop("LUCY_SECRET_BACKEND", None)
os.environ.pop("LUCY_SECRET_DIR", None)
os.environ.pop("LUCY_LOCAL_AUTOLOGIN", None)


def _fingerprint(root: Path) -> dict:
    """(size, mtime) of every database file under the real runtime/ (cheap, no reading)."""
    out = {}
    if root.is_dir():
        for p in root.rglob("*"):
            if p.suffix.lower() in _DB_SUFFIXES or p.name.endswith(("-wal", "-journal")):
                try:
                    st = p.stat()
                    out[str(p.relative_to(root))] = (st.st_size, st.st_mtime_ns)
                except OSError:
                    pass
    return out


def _make_mirror() -> Path:
    tmp = Path(tempfile.mkdtemp(prefix="lucy_test_root_"))          # inside RUN_TEMP (see 4.)
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", "node_modules", ".pytest_cache")
    for name in _MIRROR_DIRS:
        if (REAL_ROOT / name).is_dir():
            shutil.copytree(REAL_ROOT / name, tmp / name, ignore=ignore)
    (tmp / "assets" / "stickers" / "User").mkdir(parents=True, exist_ok=True)
    for name in _MIRROR_FILES:
        if (REAL_ROOT / name).is_file():
            shutil.copy2(REAL_ROOT / name, tmp / name)
    (tmp / "runtime").mkdir()
    return tmp


USE_MIRROR = os.environ.get("LUCY_TESTS_REAL_ROOT") != "1"
TEST_ROOT = _make_mirror() if USE_MIRROR else REAL_ROOT
_REAL_DB_BEFORE = _fingerprint(REAL_RUNTIME)
if USE_MIRROR:
    os.environ["LUCY_ROOT"] = str(TEST_ROOT)
    os.environ["LUCY_BACKUP_DIR"] = str(TEST_ROOT / "backups-for-tests")    # never the real E:\LucyBackups
    os.environ.pop("LUCY_CACHE_DIR", None)
    # Coverage runs (`.\lucy.ps1 coverage`) load the code from the real src/ so the report shows real file names; the
    # mirror is sealed below either way, so the seal check stays consistent.
    CODE_ROOT = REAL_ROOT if os.environ.get("LUCY_TESTS_CODE_FROM_SRC") == "1" else TEST_ROOT
    sys.path.insert(0, str(CODE_ROOT / "src"))
    import lucy.paths as _lucy_paths  # noqa: E402,F401  - locks every test onto the mirror
    from lucy.safety.constitution import Constitution as _Constitution  # noqa: E402
    _Constitution(TEST_ROOT).seal(by="tests (mirror)")


def _lucy_is_running() -> bool:
    import socket
    try:
        with socket.create_connection(("127.0.0.1", int(os.environ.get("LUCY_PORT", "47820"))), timeout=0.3):
            return True
    except OSError:
        return False


def pytest_sessionfinish(session, exitstatus):
    if not USE_MIRROR:
        return
    problems = []
    paths = sys.modules.get("lucy.paths")
    if paths is not None and Path(paths.ROOT).resolve() == REAL_ROOT:
        problems.append(f"lucy.paths.ROOT is the real project ({REAL_ROOT})")
    after = _fingerprint(REAL_RUNTIME)
    for name in sorted(set(_REAL_DB_BEFORE) | set(after)):
        if _REAL_DB_BEFORE.get(name) != after.get(name):
            problems.append(f"real runtime/{name} changed during the tests")
    if problems:
        lucy_running = _lucy_is_running()
        # Lucy Core itself writes its databases while it runs: then a change is not a test's fault, only warn.
        msg = ("\nG2 GUARD: tests must not touch your real data:\n  " + "\n  ".join(problems) +
               ("\n  Lucy Core is running, so this may be Lucy herself: stop her and run again to be sure.\n"
                if lucy_running else "\n"))
        sys.stderr.write(msg)
        tr = session.config.pluginmanager.get_plugin("terminalreporter")
        if tr is not None:
            tr.write_line(msg, red=True)
        if not lucy_running:
            session.exitstatus = 1


def pytest_unconfigure(config):
    """Last thing pytest does: delete this run's temp folder (mirror, tmp_path folders, everything)."""
    if _force_rmtree(RUN_TEMP):
        return
    left = sum(f.stat().st_size for f in RUN_TEMP.rglob("*") if f.is_file()) / 1e6 if RUN_TEMP.exists() else 0
    sys.stderr.write(f"\nNote: {left:.0f} MB in {RUN_TEMP} could not be deleted yet (files still in use); "
                     "the next test run removes it.\n")
