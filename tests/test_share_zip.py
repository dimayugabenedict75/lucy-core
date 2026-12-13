"""V7 G6: the zip for Claude holds source only: nothing under runtime/, no secrets, caches, models or node_modules."""
import zipfile

from lucy import share_zip as S


def test_only_source_goes_in(tmp_path):
    for rel in ("src/lucy/a.py", "ui/chat.js", "docs/x.md", "config.yaml", "CLAUDE.md",
                "runtime/sessions.sqlite", "runtime/data/approval_pin.json", "runtime/data/activity.sqlite",
                "src/lucy/__pycache__/a.cpython-312.pyc", "desktop/node_modules/x/index.js", "google_client_secret.json",
                "models/lucy.gguf", "desktop_shell/target/release/lucy_shell.exe", "src/lucy/tools_user/w.py",
                "docs/runtime/oops.txt", "tests/js/node_modules/p/i.js", ".coverage", "random.txt"):
        f = tmp_path / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("x", encoding="utf-8")
    dest = S.build(tmp_path, tmp_path / "out.zip")
    names = set(zipfile.ZipFile(dest).namelist())
    assert names == {"Lucy_Core/src/lucy/a.py", "Lucy_Core/ui/chat.js", "Lucy_Core/docs/x.md",
                     "Lucy_Core/config.yaml", "Lucy_Core/CLAUDE.md"}


def test_nothing_private_can_ever_pass():
    for rel in ("runtime/x.py", "src/runtime/y.py", "src/lucy/x.sqlite", "ui/google_token.json", "src/.env",
                "docs/my_secret_notes.md", "tests/x.log"):
        assert not S.allowed(rel), rel
