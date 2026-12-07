"""`.\\lucy.ps1 audio build` (V5 A2): lucy_audio's own build script, the server target, and never while it runs."""
from pathlib import Path

from lucy import audio_setup as A

ROOT = Path(__file__).resolve().parents[1]


def test_build_argv_uses_the_vulkan_server_target(tmp_path):
    argv = A.build_argv(tmp_path)
    assert argv[:2] == ["powershell.exe", "-NoProfile"]
    assert argv[argv.index("-Preset") + 1] == "windows-vulkan-release"
    assert argv[argv.index("-Target") + 1] == "lucy_audio_server"
    assert argv[argv.index("-File") + 1].endswith("build_windows.ps1")


def test_the_target_and_preset_exist_in_lucy_audio():
    cmake = (ROOT / "lucy_audio" / "CMakeLists.txt")
    script = (ROOT / "lucy_audio" / "scripts" / "build_windows.ps1")
    if not cmake.is_file():                       # the plugin is copied in separately
        return
    assert "add_executable(lucy_audio_server" in cmake.read_text(encoding="utf-8", errors="replace")
    assert '"windows-vulkan-release"' in script.read_text(encoding="utf-8", errors="replace")


def test_build_refuses_while_the_voice_server_runs(monkeypatch, tmp_path, capsys):
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "build_windows.ps1").write_text("x")
    monkeypatch.setenv("LUCY_AUDIO_DIR", str(tmp_path))
    monkeypatch.setattr(A, "_running", lambda: True)
    called = []
    monkeypatch.setattr(A.subprocess, "call", lambda *a, **k: called.append(a) or 0)
    assert A.main(["build"]) == 2 and not called
    monkeypatch.setattr(A, "_running", lambda: False)
    assert A.main(["build"]) == 0 and called


def test_cli_dispatches_audio(monkeypatch):
    import lucy.__main__ as M
    seen = []
    monkeypatch.setattr(A, "main", lambda a: seen.append(list(a)) or 0)
    assert M.main(["audio", "build"]) == 0 and seen == [["build"]]


def test_a_build_folder_copied_from_another_pc_is_set_aside(monkeypatch, tmp_path):
    adir = tmp_path / "lucy_audio"
    bdir = adir / "build" / "windows-vulkan-release"
    (bdir / "bin").mkdir(parents=True)
    (bdir / "bin" / "lucy_audio_server.exe").write_bytes(b"MZ")
    (adir / "scripts").mkdir()
    (adir / "scripts" / "build_windows.ps1").write_text("x")
    (bdir / "CMakeCache.txt").write_text("# cache\nCMAKE_HOME_DIRECTORY:INTERNAL=D:/AI/stelnet_audio_final\nX:BOOL=ON\n")
    monkeypatch.setenv("LUCY_AUDIO_DIR", str(adir))
    monkeypatch.setattr(A, "_running", lambda: False)
    assert A.stale_cache(bdir, adir) == "D:/AI/stelnet_audio_final"
    monkeypatch.setattr(A.subprocess, "call", lambda *a, **k: 0)
    assert A.main(["build"]) == 0
    kept = [p for p in (adir / "build").iterdir() if p.name.startswith("windows-vulkan-release.old-")]
    assert len(kept) == 1 and (kept[0] / "bin" / "lucy_audio_server.exe").is_file()   # the old exe is kept
    assert not bdir.exists()                                                          # the build starts clean


def test_a_matching_cache_is_left_alone(tmp_path):
    adir = tmp_path / "lucy_audio"
    bdir = adir / "build" / "windows-vulkan-release"
    bdir.mkdir(parents=True)
    (bdir / "CMakeCache.txt").write_text(f"CMAKE_HOME_DIRECTORY:INTERNAL={adir.resolve().as_posix().upper()}\n")
    assert A.stale_cache(bdir, adir) is None                                          # case and slashes don't matter
    assert A.stale_cache(tmp_path / "nothing", adir) is None
