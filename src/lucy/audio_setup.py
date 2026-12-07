"""lucy_audio (the voice server, C++): build it after a code change (plan V5 A2).

    .\\lucy.ps1 audio build      rebuild lucy_audio_server.exe (Vulkan, release) with lucy_audio's own build script
    .\\lucy.ps1 audio status     where the exe is, when it was built, its version line

Turn voice mode OFF first: Windows cannot replace an exe that is running. Needs Visual Studio (C++ workload), CMake
and the Vulkan SDK, the same as the first build of lucy_audio.
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Optional

PRESET = "windows-vulkan-release"
TARGET = "lucy_audio_server"


def audio_dir() -> Path:
    from lucy import paths
    return Path(os.environ.get("LUCY_AUDIO_DIR", paths.ROOT / "lucy_audio"))


def exe_path() -> Path:
    return Path(os.environ.get("LUCY_AUDIO_EXE") or audio_dir() / "build" / PRESET / "bin" / "lucy_audio_server.exe")


def build_argv(adir: Path) -> list:
    return ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
            str(adir / "scripts" / "build_windows.ps1"), "-Preset", PRESET, "-Target", TARGET]


def build_dir() -> Path:
    return audio_dir() / "build" / PRESET


def _norm(p: str) -> str:
    return str(p).strip().replace("\\", "/").rstrip("/").lower()


def stale_cache(bdir: Path, src: Path) -> Optional[str]:
    """The folder CMake's cache was made for, when it is NOT `src` (e.g. the build folder was copied from another PC:
    CMake then refuses to run). None when the cache is fine or missing."""
    try:
        text = (bdir / "CMakeCache.txt").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    for line in text.splitlines():
        if line.startswith("CMAKE_HOME_DIRECTORY:"):
            home = line.split("=", 1)[1] if "=" in line else ""
            return None if _norm(home) == _norm(src.resolve().as_posix()) else home
    return None


def set_aside(bdir: Path) -> Path:
    """Rename the build folder to <name>.old-<time> (its exe stays there as a fallback). Returns the new path."""
    dest = bdir.with_name(f"{bdir.name}.old-{time.strftime('%Y%m%d-%H%M')}")
    bdir.rename(dest)
    return dest


def _running() -> bool:
    from lucy import ports
    from lucy.voice_bench import _port_alive
    return _port_alive(ports.AUDIO)


def cmd_build() -> int:
    adir = audio_dir()
    if not (adir / "scripts" / "build_windows.ps1").is_file():
        print(f"lucy_audio's build script not found in {adir}")
        return 1
    if _running():
        print("The voice server is running: turn voice mode OFF in Lucy first (the exe is locked while it runs).")
        return 2
    bdir = build_dir()
    other = stale_cache(bdir, adir)
    if other:
        # copied from another PC (the friend's D:/AI/... folder): CMake refuses that cache, so start a clean build
        try:
            old = set_aside(bdir)
        except OSError as e:
            print(f"The build folder was made for {other} and could not be renamed ({e}).\n"
                  f"Close anything using {bdir} and try again.")
            return 1
        print(f"The old build folder was made on another PC ({other}).\nKept it as {old} (its exe still works: rename "
              f"it back if the new build fails).\nFirst clean build: this compiles everything once (can take 20+ min).")
    print(f"Building {TARGET} ({PRESET}) in {adir} ... (only changed files are recompiled after the first build)")
    code = subprocess.call(build_argv(adir), cwd=str(adir))
    if code == 0:
        print(f"Done: {exe_path()}\nNext: .\\lucy.ps1 voice-bench  (then send the report to Claude)")
    else:
        print(f"Build failed (exit {code}). Send the last 40 lines above to Claude.")
    return code


def cmd_status() -> int:
    exe = exe_path()
    if not exe.is_file():
        print(f"not built: {exe}")
        return 1
    built = time.strftime("%Y-%m-%d %H:%M", time.localtime(exe.stat().st_mtime))
    try:
        ver = subprocess.run([str(exe), "--version"], capture_output=True, text=True, timeout=30,
                             creationflags=0x08000000 if sys.platform == "win32" else 0).stdout.strip().splitlines()[:1]
    except Exception as e:                                      # noqa: BLE001
        ver = [f"unknown ({e})"]
    print(f"{exe}\nbuilt {built}\n{ver[0] if ver else ''}")
    return 0


def main(argv: Optional[list] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    cmd = argv[0] if argv else "status"
    if cmd == "build":
        return cmd_build()
    if cmd == "status":
        return cmd_status()
    print(__doc__)
    return 0 if cmd in ("help", "-h", "--help") else 2


if __name__ == "__main__":
    sys.exit(main())
