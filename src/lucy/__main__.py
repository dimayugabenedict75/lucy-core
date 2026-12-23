"""`python -m lucy <command>`: one entry point for Lucy's maintenance commands (also `.\\lucy.ps1 <command>`).

    doctor [--json]               check the whole setup (PASS / WARN / FAIL with a fix for each)
    secrets [status|migrate]      the encrypted secret store (Google sign-in, connector tokens)
    backup [run|list|verify|restore NAME]
    disk [--json]                 what takes space in runtime/
    db [--fix] [--json]           database integrity and compaction
    pin [set|clear]               the approval PIN
    status                        API key strength, PIN, session length, allowed hosts
    scrub-logs                    remove API keys from old log files
    test [pytest args]            run the test suite
    coverage                      run the tests and show which code no test touches (needs: pip install pytest-cov)
    lint                          static checks with ruff (needs: pip install ruff)
    skills [approve [FILE...]]    review changes to skills and self-written tools (Y6)
    evals [--model 4b|12b]        run the behaviour evals against the running Lucy (Q1)
    speed [--turns N|--last N]    how long "Reading..." takes and why: prep, llama, cache, disk (V6 B0)
    room                          room lights: which OpenRGB Lucy finds, its devices, or the exact error (V6 F)
    update ZIP [--dry-run]        apply an update zip safely: backup, tests, automatic rollback (D5)
    update rollback | list        undo the last update / show past updates
    avatar [status|build|model F|textures|timeline]  Lucy Avatar: status, build, model, phone textures, open times
    voice-bench [--quick|--attach] measure the voice: speed, first-sound time, stutters (voice mode off first; V5 A1)
    llama [status|fetch|bench|use TAG|rollback|speed]  newer llama.cpp side by side, measured (V5 A6)
    moe [status|on|off|probe]     put the MoE model in the 12B slot, or back; probe = ask it in a few ways and say which Reasoning-off setup answers
    audio [build|status]          rebuild the voice server (lucy_audio, C++) after a code change (V5 A2)
    share-zip                     the code zip for Claude: source only, never runtime/ or secrets (V7 G6)
"""
from __future__ import annotations

import os
import subprocess
import sys
from importlib.util import find_spec
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _pytest(extra: list[str]) -> int:
    return subprocess.call([sys.executable, "-m", "pytest", *extra], cwd=ROOT)


def _coverage(extra: list[str]) -> int:
    if find_spec("pytest_cov") is None:
        print("Coverage needs the pytest-cov package:  .venv\\Scripts\\python.exe -m pip install pytest-cov")
        return 1
    out = ROOT / "runtime" / "coverage"
    os.environ["LUCY_TESTS_CODE_FROM_SRC"] = "1"           # real file names in the report (see tests/conftest.py)
    code = _pytest(["-q", "-p", "no:cacheprovider", "--cov=lucy", "--cov-report=term:skip-covered",
                    f"--cov-report=html:{out}", *extra])
    print(f"\nDetailed report: {out / 'index.html'} (open it in a browser). Send the table above to Claude.")
    return code


def _lint(extra: list[str]) -> int:
    if find_spec("ruff") is None:
        print("Lint needs ruff:  .venv\\Scripts\\python.exe -m pip install ruff")
        return 1
    return subprocess.call([sys.executable, "-m", "ruff", "check", "src", "tests", "tools", *extra], cwd=ROOT)


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help", "help"):
        print(__doc__)
        return 0
    cmd, rest = args[0], args[1:]
    if cmd == "doctor":
        from lucy import doctor
        return doctor.main(rest)
    if cmd == "secrets":
        from lucy import secret_store
        return secret_store.main(rest or ["status"])
    if cmd == "backup":
        from lucy import backup
        return backup.main(rest or ["run"])
    if cmd == "disk":
        from lucy import disk
        return disk.main(rest)
    if cmd == "share-zip":
        from lucy import share_zip
        return share_zip.main(rest)
    if cmd == "db":
        from lucy import dbcare
        return dbcare.main(rest)
    if cmd in ("pin", "status", "scrub-logs"):
        from lucy.server import netguard
        if cmd == "pin":
            sub = (rest or ["status"])[0]
            return netguard.main([{"set": "set-pin", "clear": "clear-pin"}.get(sub, "status")])
        return netguard.main([cmd])
    if cmd == "skills":
        from lucy import skill_guard
        return skill_guard.main(rest)
    if cmd == "update":
        from lucy import updater
        return updater.main(rest)
    if cmd == "avatar":
        from lucy import avatar_setup
        return avatar_setup.main(rest)
    if cmd == "audio":
        from lucy import audio_setup
        return audio_setup.main(rest)
    if cmd == "llama":
        from lucy import llama_update
        return llama_update.main(rest)
    if cmd == "moe":
        from lucy import moe_setup
        return moe_setup.main(rest)
    if cmd == "voice-bench":
        from lucy import voice_bench
        return voice_bench.main(rest)
    if cmd == "evals":
        from lucy import evals
        return evals.main(rest)
    if cmd == "speed":
        from lucy import speed_report
        return speed_report.main(rest)
    if cmd == "room":                                     # V6 F: what Lucy finds for the lights, and the exact error
        from lucy.room import get_lights
        from lucy.room import lights as LG
        L = get_lights()
        st = L.settings.load()
        print(f"OpenRGB.exe found: {LG.find_exe(st.get('openrgb_exe', '')) or 'NOT FOUND'}")
        print(f"OpenRGB running:   {LG.running_openrgb() or 'no'}")
        print(f"SDK port {st['port']}:     {'answers' if L._port_open(st) else 'closed'}")
        try:
            out = L.status()
            for d in out["devices"]:
                zones, modes = ", ".join(d["zones"]) or "-", ", ".join(d["modes"][:8])
                print(f"  {d['name']} ({d['type']}): zones {zones}; modes {modes}")
            profs, scenes = ", ".join(out["openrgb_profiles"]) or "-", ", ".join(out["scenes"]) or "-"
            print(f"OpenRGB profiles: {profs}; her scenes: {scenes}")
            return 0
        except Exception as e:                            # noqa: BLE001
            print(f"ERROR: {e}")
            return 1
    if cmd == "test":
        return _pytest(rest or ["-q"])
    if cmd == "coverage":
        return _coverage(rest)
    if cmd == "lint":
        return _lint(rest)
    print(f"Unknown command: {cmd}\n")
    print(__doc__)
    return 2


if __name__ == "__main__":
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    sys.exit(main())
