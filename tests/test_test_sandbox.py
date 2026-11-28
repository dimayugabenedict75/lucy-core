"""The G2 test sandbox itself (tests/conftest.py): code, data and seal all come from the same throw-away mirror."""
from pathlib import Path


def test_code_and_root_come_from_the_mirror():
    import lucy
    import lucy.paths as p
    assert "lucy_test_root_" in lucy.__file__ and "lucy_test_root_" in str(p.ROOT)
    assert Path(p.RUNTIME).is_dir()


def test_mirror_seal_is_clean():
    # Seal keys are paths relative to the root; an absolute key means code and config came from different trees
    # (that broke every tool call in the 2026-11-27 run: "safety files were changed without being sealed").
    import lucy.paths as p
    from lucy.safety.constitution import Constitution
    c = Constitution(p.ROOT)
    assert c.diff() == [], c.diff()[:5]
    assert not [k for k in c.current() if Path(k).is_absolute()]


def test_temp_files_go_into_this_runs_folder(tmp_path):
    import os
    import tempfile
    import conftest
    run = str(conftest.RUN_TEMP)
    assert tempfile.gettempdir() == run and os.environ["TEMP"] == run and os.environ["TMP"] == run
    assert str(tmp_path).startswith(run)
    assert tempfile.mkdtemp().startswith(run)
