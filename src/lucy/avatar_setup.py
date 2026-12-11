"""`.\\lucy.ps1 avatar ...`: get Lucy Avatar (lucy_avatar, the built-in Live2D Bridge) ready (plan V4 phase 1).

    .\\lucy.ps1 avatar status             what is there, what is missing (and the fix)
    .\\lucy.ps1 avatar model <folder>     copy a Live2D model folder into lucy_avatar\\models\\ (e.g. 2wintails)
    .\\lucy.ps1 avatar textures           make the lighter 2048 px textures for phones (V6 A1; also runs on start)
    .\\lucy.ps1 avatar timeline           where the seconds go when Video opens (the last 5 openings, V6 D0)
    .\\lucy.ps1 avatar build              fetch the Cubism files (fetch_vendor.ps1, needs Node.js) and build the exe
                                         (cargo build --release, needs Rust); run it again after a lucy_avatar update

The Live2D Cubism Core is Live2D's proprietary runtime and the Framework is under the Live2D Open Software License:
fetch_vendor downloads them on THIS PC, which means you accept both. They never go into git or into a zip.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path


def _status() -> int:
    from lucy.server import avatar_control as A
    print(f"lucy_avatar folder : {A.AVATAR_DIR}")
    print(f"exe                : {A.exe_path()}  {'OK' if A.exe_path().is_file() else 'MISSING'}")
    print(f"Cubism files       : {'OK' if A.vendor_ok() else 'MISSING'}")
    m = A.find_model()
    print(f"model              : {m if m else 'MISSING'}")
    try:
        import websockets  # noqa: F401
        print("websockets package : OK")
    except ImportError:
        print("websockets package : MISSING  (.venv\\Scripts\\python.exe -m pip install websockets)")
    probs = A.problems()
    for p in probs:
        print("  -> " + p)
    if not probs:
        print("Ready: click Video in Lucy's page.")
    return 0 if not probs else 1


def _model(src: str) -> int:
    from lucy.server import avatar_control as A
    s = Path(src.strip('"')).expanduser()
    if s.is_file() and s.name.endswith(".model3.json"):
        s = s.parent
    if not s.is_dir() or not list(s.glob("*.model3.json")):
        print(f"No .model3.json in {s}. Point at the model folder (the one that holds the .model3.json file).")
        return 2
    dest = A.AVATAR_DIR / "models" / s.name
    if dest.exists():
        print(f"{dest} already exists; remove it first if you want to replace it.")
        return 2
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(s, dest)
    others = [p for p in dest.parent.iterdir() if p.is_dir() and p != dest]
    print(f"Copied to {dest}.")
    _textures(dest)
    if others:
        print("Note: Lucy uses the first model folder in alphabetical order (set LUCY_AVATAR_MODEL to choose): "
              + ", ".join(p.name for p in sorted(others + [dest])))
    return 0


TIMELINE_STEPS = (("click", "you clicked Video"), ("bridge_up", "avatar process up"), ("page_set", "renderer page set"),
                  ("renderer_boot", "renderer script running"), ("socket_open", "connected to the bridge"),
                  ("model_msg", "model files start"), ("engine_loaded", "model parsed + textures on the GPU"),
                  ("look_received", "her look handed over"), ("look_on", "look on (before the first frame)"),
                  ("first_frame", "first frame drawn"), ("model_ready", "expressions loaded"),
                  ("ready", "Lucy sees her ready"),
                  ("sync_after_look", "the bridge re-sent its state after the look"),
                  ("empty_values_after_look", "an empty value list came after the look (was the base-model flash)"))


def timeline_report(lines: list, last: int = 5) -> str:
    """V6 D0: the last openings of Video as a table: step, then ms since the click per opening."""
    import json
    rows = []
    for line in lines[-last:]:
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    if not rows:
        return "No Video openings recorded yet: open Video once (after .\\lucy.ps1 avatar build)."
    out = ["| step | " + " | ".join(r.get("at", "?")[5:16] for r in rows) + " |",
           "|---|" + "---|" * len(rows)]
    known = [k for k, _ in TIMELINE_STEPS]
    extra = sorted({k for r in rows for k in r.get("ms", {}) if k not in known})
    for key, label in list(TIMELINE_STEPS) + [(k, k) for k in extra]:
        vals = [r.get("ms", {}).get(key) for r in rows]
        if any(v is not None for v in vals):
            out.append(f"| {label} | " + " | ".join("-" if v is None else f"{v} ms" for v in vals) + " |")
    return "\n".join(out)


def _timeline() -> int:
    from lucy import paths
    p = paths.RUNTIME / "logs" / "avatar_timeline.jsonl"
    try:
        lines = p.read_text(encoding="utf-8").splitlines()
    except OSError:
        lines = []
    print(timeline_report(lines))
    return 0


def _textures(model_dir=None) -> int:
    """V6 A1: lighter texture copies for phones (lucy/avatar_textures.py). The model's own files stay as they are."""
    from lucy import avatar_textures
    from lucy.server import avatar_control as A
    m = Path(model_dir) if model_dir else A.find_model()
    if not m:
        print("No avatar model found (.\\lucy.ps1 avatar model <folder> first).")
        return 2
    print(f"Phone textures for {m} ...")
    try:
        rep = avatar_textures.build(m)
    except ImportError:
        print("Pillow is missing: .venv\\Scripts\\python.exe -m pip install pillow")
        return 2
    print(f"made {rep['made']}, up to date {rep['kept']}, already small {rep['small']}"
          + (f", FAILED {', '.join(rep['failed'])}" if rep["failed"] else ""))
    return 1 if rep["failed"] else 0


def _build() -> int:
    from lucy.server import avatar_control as A
    d = A.AVATAR_DIR
    if not (d / "Cargo.toml").is_file():
        print(f"{d} has no Cargo.toml: the lucy_avatar source is missing.")
        return 2
    if not A.vendor_ok():
        if os.name == "nt":
            cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(d / "fetch_vendor.ps1")]
        else:
            cmd = ["sh", str(d / "fetch_vendor.sh")]
        if not shutil.which("node"):
            print("fetch_vendor needs Node.js 18+ (https://nodejs.org). Install it, then run this again.")
            return 2
        print("Fetching the Live2D Cubism files (you accept Live2D's licences by doing this) ...")
        if subprocess.call(cmd, cwd=str(d)) != 0:
            print("fetch_vendor failed; see the output above.")
            return 1
    cargo = shutil.which("cargo")
    if not cargo:
        print("Rust is not installed: https://rustup.rs (MSVC toolchain + 'Desktop development with C++').")
        return 2
    print("Building lucy_avatar (the first build takes a few minutes) ...")
    code = subprocess.call([cargo, "build", "--release"], cwd=str(d))
    if code != 0:
        print("cargo build failed. Send the first error lines above to Claude.")
        return code
    print(f"Built {A.exe_path()}.")
    return _status()


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    sub = args[0] if args else "status"
    if sub == "status":
        return _status()
    if sub == "build":
        return _build()
    if sub == "textures":
        return _textures()
    if sub == "timeline":
        return _timeline()
    if sub == "model" and len(args) > 1:
        return _model(" ".join(args[1:]))
    print(__doc__)
    return 2
