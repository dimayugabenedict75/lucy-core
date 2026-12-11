"""llama.cpp up to date, side by side and measured (plan V5 A6).

    .\\lucy.ps1 llama status          which llama-server Lucy uses, its version, whether a newer build is pinned
    .\\lucy.ps1 llama fetch [TAG]     download the newest Windows Vulkan release that is at least 14 days old (or TAG)
                                     NEXT TO the current one: %LOCALAPPDATA%\\Lucy\\llama.cpp\\<tag>\\ (nothing replaced)
    .\\lucy.ps1 llama bench [TAG]     llama-bench, current build vs TAG (default: the newest fetched one), same model:
                                     prompt reading (pp2048) and writing (tg32), flash attention on/off, KV f16/q8_0.
                                     Close Lucy first (the GPU must be free, or the numbers lie).
    .\\lucy.ps1 llama bench TAG --model 12b   the same for the 12B (slower: a few minutes per build)
    .\\lucy.ps1 llama use TAG         point Lucy at that build (runtime\\data\\llama_exe.json); restart Lucy after
    .\\lucy.ps1 llama rollback        back to the old build (deletes llama_exe.json); restart Lucy after
    .\\lucy.ps1 llama speed           prompt-reading and writing speed INSIDE Lucy, from the llama-server logs

Rule: a release must be at least 14 days old (fresh releases can carry mistakes nobody has caught yet).
Bench reports: runtime\\logs\\llama_bench\\<time>.md (paste to Claude).
No FastAPI here (urllib + subprocess), so the parsing is tested anywhere (tests/test_llama_update.py).
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
import zipfile
from pathlib import Path
from typing import Optional

API = "https://api.github.com/repos/ggml-org/llama.cpp/releases"
MIN_AGE_DAYS = 14
_NOWIN = 0x08000000 if sys.platform == "win32" else 0


# ---------------------------------------------------------------------------------------------------------------
# pure helpers (tested)
# ---------------------------------------------------------------------------------------------------------------
def vulkan_asset(release: dict) -> Optional[dict]:
    """The Windows x64 Vulkan zip of a GitHub release ({name, browser_download_url, ...}), or None."""
    for a in release.get("assets") or []:
        n = str(a.get("name", "")).lower()
        if n.endswith(".zip") and "win" in n and "vulkan" in n and "x64" in n and "cudart" not in n:
            return a
    return None


def pick_release(releases: list, now: Optional[_dt.datetime] = None, tag: Optional[str] = None,
                 min_age_days: int = MIN_AGE_DAYS) -> Optional[dict]:
    """The release to install: `tag` if given (still only if old enough), else the newest one with a Windows Vulkan
    zip that was published at least `min_age_days` ago. Drafts are skipped. Pre-releases are NOT: llama.cpp marks
    every build (b12345) as a pre-release; since v1.0.0 (2026-11) its binaries are published only that way (session 8:
    skipping them meant nothing was ever found). The 14-day age is the safety rule."""
    now = now or _dt.datetime.now(_dt.timezone.utc)
    best = None
    for r in releases:
        if r.get("draft") or not vulkan_asset(r):
            continue
        try:
            when = _dt.datetime.fromisoformat(str(r.get("published_at", "")).replace("Z", "+00:00"))
        except ValueError:
            continue
        if (now - when).days < min_age_days:
            continue
        if tag and r.get("tag_name") != tag:
            continue
        if best is None or when > best[0]:
            best = (when, r)
    return best[1] if best else None


def parse_bench(text: str) -> list:
    """llama-bench markdown table -> [{fa, type_k, type_v, test, tps}] (tps = tokens per second, float)."""
    rows, header = [], None
    for line in (text or "").splitlines():
        line = line.strip()
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if "t/s" in cells and "test" in cells:         # a (new) table: llama-bench adds type_k / type_v columns only
            header = cells                              # when they are not the default (session 8: q8_0 rows lost)
            continue
        if header is None:
            continue
        if set("".join(cells)) <= set("-: "):
            continue
        if len(cells) != len(header):
            continue
        row = dict(zip(header, cells))
        m = re.match(r"([\d.]+)", row.get("t/s", ""))
        if not m:
            continue
        rows.append({"fa": row.get("fa", "?"), "type_k": row.get("type_k", "f16"), "type_v": row.get("type_v", "f16"),
                     "test": row.get("test", "?"), "tps": float(m.group(1))})
    return rows


def bench_table(old: list, new: list, old_name: str, new_name: str) -> list:
    """Markdown lines comparing two parse_bench results row by row (same fa / KV / test)."""
    def key(r):
        return (r["test"], r["fa"], r["type_k"], r["type_v"])
    nmap = {key(r): r for r in new}
    lines = [f"| test | flash attn | KV | {old_name} t/s | {new_name} t/s | change |", "|---|---|---|---|---|---|"]
    for r in old:
        n = nmap.get(key(r))
        if not n:
            continue
        ch = (n["tps"] - r["tps"]) / r["tps"] * 100 if r["tps"] else 0.0
        lines.append(f"| {r['test']} | {r['fa']} | {r['type_k']}/{r['type_v']} | {r['tps']:.1f} | {n['tps']:.1f} | "
                     f"{ch:+.0f}% |")
    return lines


_PROMPT = re.compile(r"prompt eval time\s*=\s*([\d.]+)\s*ms\s*/\s*(\d+)\s*tokens.*?([\d.]+)\s*tokens per second")
_GEN = re.compile(r"(?<!prompt )eval time\s*=\s*([\d.]+)\s*ms\s*/\s*(\d+)\s*(?:tokens|runs).*?([\d.]+)\s*tokens per second")


def log_speeds(text: str, last: int = 20, min_tokens: int = 200) -> dict:
    """Prompt-reading and writing speed from a llama-server log: medians over the last `last` requests (prompt reads
    of at least `min_tokens` tokens, so tiny cached tails don't hide a slow read)."""
    import statistics
    pp = [float(m.group(3)) for m in _PROMPT.finditer(text or "") if int(m.group(2)) >= min_tokens][-last:]
    tg = [float(m.group(3)) for m in _GEN.finditer(text or "") if int(m.group(2)) >= 16][-last:]
    return {"prompt_tps": round(statistics.median(pp), 1) if pp else None, "prompt_n": len(pp),
            "gen_tps": round(statistics.median(tg), 1) if tg else None, "gen_n": len(tg)}


def version_build(text: str) -> Optional[int]:
    """'version: 1.0.0 (build 12290, commit ...)' or 'version: 11829 (184f65360)' -> the build number."""
    m = re.search(r"build\s+(\d+)", text or "") or re.search(r"version:\s*(\d{4,})", text or "")
    return int(m.group(1)) if m else None


# ---------------------------------------------------------------------------------------------------------------
# paths
# ---------------------------------------------------------------------------------------------------------------
def builds_dir() -> Path:
    base = os.environ.get("LUCY_LLAMA_BUILDS") or os.path.join(
        os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local"), "Lucy", "llama.cpp")
    return Path(base)


def _runtime() -> Path:
    from lucy import paths
    return paths.RUNTIME


def current_exe() -> Path:
    """What Lucy launches: runtime\\data\\llama_exe.json, else llm_models.json, else the default in llm_manager."""
    rt = _runtime()
    for f in (rt / "data" / "llama_exe.json", rt / "data" / "llm_models.json"):
        try:
            p = json.loads(f.read_text(encoding="utf-8")).get("llama_server")
            if p:
                return Path(p)
        except (OSError, ValueError):
            pass
    from lucy.server.llm_manager import DEFAULT_MODELS_CFG
    return Path(DEFAULT_MODELS_CFG["llama_server"])


def configured_exe_without_pin() -> Path:
    rt = _runtime()
    try:
        p = json.loads((rt / "data" / "llm_models.json").read_text(encoding="utf-8")).get("llama_server")
        if p:
            return Path(p)
    except (OSError, ValueError):
        pass
    from lucy.server.llm_manager import DEFAULT_MODELS_CFG
    return Path(DEFAULT_MODELS_CFG["llama_server"])


def fetched_builds() -> list:
    d = builds_dir()
    if not d.is_dir():
        return []
    out = [p for p in d.iterdir() if (p / "llama-server.exe").is_file() or (p / "llama-server").is_file()]
    return sorted(out, key=lambda p: p.stat().st_mtime)


def _exe_in(folder: Path, name: str = "llama-server") -> Path:
    for n in (name + ".exe", name):
        if (folder / n).is_file():
            return folder / n
    return folder / (name + ".exe")


def _version(exe: Path) -> str:
    try:
        p = subprocess.run([str(exe), "--version"], capture_output=True, text=True, timeout=60, cwd=str(exe.parent),
                           creationflags=_NOWIN)
        for line in (p.stdout + p.stderr).splitlines():
            if line.strip().lower().startswith("version"):
                return line.strip()
        return (p.stdout + p.stderr).strip().splitlines()[0][:200] if (p.stdout + p.stderr).strip() else "unknown"
    except Exception as e:                                      # noqa: BLE001
        return f"unknown ({e})"


def _model_for_bench(which: Optional[str] = None) -> Optional[str]:
    """The GGUF to bench: the model whose id or label has `which` ("12b"), else the 4B's (fast to bench), else the
    first model in Lucy's model list."""
    rt = _runtime()
    try:
        cfg = json.loads((rt / "data" / "llm_models.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cfg = {}
    models = cfg.get("models")
    if not models:                                  # the file may only hold a few overrides (context_length ...)
        from lucy.server.llm_manager import DEFAULT_MODELS_CFG
        models = DEFAULT_MODELS_CFG["models"]
    want = str(which or "4b").lower()
    if which:
        models = [m for m in models if want in (str(m.get("id", "")) + " " + str(m.get("label", ""))).lower()]
    for m in sorted(models, key=lambda m: 0 if want in str(m.get("id", "")).lower() else 1):
        if m.get("gguf") and Path(m["gguf"]).is_file():
            return m["gguf"]
        if m.get("model") and Path(m["model"]).is_file():
            return m["model"]
    return None


# ---------------------------------------------------------------------------------------------------------------
# commands
# ---------------------------------------------------------------------------------------------------------------
def cmd_status() -> int:
    cur = current_exe()
    pin = _runtime() / "data" / "llama_exe.json"
    print(f"Lucy uses : {cur}  ({'found' if cur.is_file() else 'MISSING'})")
    print(f"version   : {_version(cur) if cur.is_file() else '-'}")
    print(f"pinned    : {'yes (llama_exe.json)' if pin.exists() else 'no (the default path)'}")
    builds = fetched_builds()
    print(f"fetched   : {', '.join(p.name for p in builds) or 'none'}  in {builds_dir()}")
    return 0


def _get_json(url: str):
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json", "User-Agent": "lucy-core"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))


RELEASE_PAGES = 8                                                # 800 releases: llama.cpp makes several a day


def find_release(get, tag: Optional[str] = None, now: Optional[_dt.datetime] = None,
                 max_pages: int = RELEASE_PAGES) -> tuple[Optional[dict], int]:
    """Page back through the releases (100 per page, newest first) until one fits pick_release. llama.cpp publishes
    several builds a day, so the newest 100 can all be younger than 14 days (session 8: fetch found nothing).
    Returns (release or None, how many releases were looked at)."""
    seen = 0
    for page in range(1, max_pages + 1):
        batch = get(f"{API}?per_page=100&page={page}") or []
        seen += len(batch)
        rel = pick_release(batch, now=now, tag=tag)
        if rel:
            return rel, seen
        if len(batch) < 100:                                    # the last page
            break
    return None, seen


def cmd_fetch(tag: Optional[str]) -> int:
    print("Looking up llama.cpp releases ...")
    rel, seen = find_release(_get_json, tag=tag)
    if not rel:
        print(f"No release {'named ' + tag + ' ' if tag else ''}with a Windows Vulkan zip that is "
              f"{MIN_AGE_DAYS}+ days old was found in the last {seen} releases.")
        return 1
    asset = vulkan_asset(rel)
    dest = builds_dir() / rel["tag_name"]
    if (dest / "llama-server.exe").is_file():
        print(f"{rel['tag_name']} is already here: {dest}")
        return 0
    dest.mkdir(parents=True, exist_ok=True)
    zpath = dest.parent / asset["name"]
    print(f"Downloading {asset['name']} ({rel['tag_name']}, published {rel['published_at'][:10]}) ...")
    urllib.request.urlretrieve(asset["browser_download_url"], zpath)
    with zipfile.ZipFile(zpath) as z:
        z.extractall(dest)
    zpath.unlink(missing_ok=True)
    nested = [p for p in dest.rglob("llama-server.exe")]
    if nested and nested[0].parent != dest:                   # some zips have a top folder
        for item in nested[0].parent.iterdir():
            shutil.move(str(item), str(dest / item.name))
    exe = _exe_in(dest)
    print(f"Installed next to the old one: {dest}")
    print(f"version: {_version(exe)}")
    print(f"Next: close Lucy, then  .\\lucy.ps1 llama bench {rel['tag_name']}")
    return 0


# V6 B: a quantized V cache needs flash attention. Asking for every mix in one run (-fa 0,1 with q8_0) made llama-bench
# stop at the first impossible mix, so only the f16 rows came out (session 8). Two runs: f16 with flash off and on,
# then q8_0 with flash on.
BENCH_RUNS = (["-fa", "0,1", "-ctk", "f16", "-ctv", "f16"], ["-fa", "1", "-ctk", "q8_0", "-ctv", "q8_0"])
# Inside Lucy the 12B read at ~270 t/s with 10-14k tokens of chat, the bench said ~700 on an empty context: reading
# slows down as the context fills. -d 0,8192 measures both (an empty context and 8k tokens already there).
BENCH_DEPTH = ["-d", "0,8192"]


def _run_bench(bench_exe: Path, model: str) -> str:
    out = []
    for extra in BENCH_RUNS:
        argv = [str(bench_exe), "-m", model, "-p", "2048", "-n", "32", *extra, *BENCH_DEPTH, "-ngl", "999", "-r", "3",
                "-o", "md"]
        p = subprocess.run(argv, capture_output=True, text=True, timeout=1800, cwd=str(bench_exe.parent),
                           creationflags=_NOWIN)
        out.append(p.stdout + ("\n" + p.stderr if p.returncode else ""))
    return "\n".join(out)


def cmd_bench(tag: Optional[str], which: Optional[str] = None) -> int:
    builds = fetched_builds()
    new_dir = (builds_dir() / tag) if tag else (builds[-1] if builds else None)
    if not new_dir or not _exe_in(new_dir).is_file():
        print("No fetched build to compare. Run:  .\\lucy.ps1 llama fetch")
        return 1
    old_exe = configured_exe_without_pin()
    model = _model_for_bench(which)
    if not model:
        print(f"Could not find {'the ' + which + ' ' if which else 'a '}model GGUF in Lucy's model list "
              "(runtime\\data\\llm_models.json).")
        return 1
    old_bench, new_bench = _exe_in(old_exe.parent, "llama-bench"), _exe_in(new_dir, "llama-bench")
    for b in (old_bench, new_bench):
        if not b.is_file():
            print(f"llama-bench not found: {b}")
            return 1
    print(f"Model: {model}\nOld: {old_exe.parent}\nNew: {new_dir}\nThis takes a few minutes per build ...")
    old_txt = _run_bench(old_bench, model)
    new_txt = _run_bench(new_bench, model)
    old_rows, new_rows = parse_bench(old_txt), parse_bench(new_txt)
    old_name = f"old ({version_build(_version(old_exe)) or '?'})"
    new_name = f"new ({new_dir.name})"
    md = [f"# llama.cpp bench {time.strftime('%Y-%m-%d %H:%M')}", "", f"model: {Path(model).name}", ""]
    md += bench_table(old_rows, new_rows, old_name, new_name) if old_rows and new_rows else [
        "Could not read one of the bench outputs:", "", "```", old_txt[-1500:], new_txt[-1500:], "```"]
    out = _runtime() / "logs" / "llama_bench"
    out.mkdir(parents=True, exist_ok=True)
    f = out / (time.strftime("%Y%m%d-%H%M%S") + ".md")
    f.write_text("\n".join(md) + "\n", encoding="utf-8")
    print("\n".join(md))
    print(f"\nSaved: {f}  (paste it to Claude)")
    return 0


def cmd_use(tag: str) -> int:
    exe = _exe_in(builds_dir() / tag) if not tag.lower().endswith(".exe") else Path(tag)
    if not exe.is_file():
        print(f"Not found: {exe}  (fetch it first:  .\\lucy.ps1 llama fetch {tag})")
        return 1
    pin = _runtime() / "data" / "llama_exe.json"
    pin.parent.mkdir(parents=True, exist_ok=True)
    pin.write_text(json.dumps({"llama_server": exe.as_posix()}, indent=1), encoding="utf-8")   # no BOM
    print(f"Lucy will use {exe}\n{_version(exe)}\nRestart Lucy. Roll back any time:  .\\lucy.ps1 llama rollback")
    return 0


def cmd_rollback() -> int:
    pin = _runtime() / "data" / "llama_exe.json"
    if pin.exists():
        pin.unlink()
        print(f"Removed {pin}. Lucy goes back to {configured_exe_without_pin()} after a restart.")
    else:
        print("Nothing pinned: Lucy already uses the default build.")
    return 0


def cmd_speed() -> int:
    logs = _runtime() / "logs"
    found = False
    for f in sorted(logs.glob("llama_lucy-*.log")):
        try:
            text = f.read_text(encoding="utf-8", errors="replace")[-400_000:]
        except OSError:
            continue
        s = log_speeds(text)
        found = True
        print(f"{f.stem}: reading {s['prompt_tps']} t/s (median of {s['prompt_n']} prompts of 200+ tokens), "
              f"writing {s['gen_tps']} t/s ({s['gen_n']} replies)")
    if not found:
        print(f"No llama_lucy-*.log in {logs}")
    return 0


def main(argv: Optional[list] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    cmd, rest = (argv[0] if argv else "status"), argv[1:]
    if cmd in ("-h", "--help", "help"):
        print(__doc__)
        return 0
    if cmd == "status":
        return cmd_status()
    if cmd == "fetch":
        return cmd_fetch(rest[0] if rest else None)
    if cmd == "bench":                                       # bench [TAG] [--model 12b]
        which = None
        if "--model" in rest:
            i = rest.index("--model")
            which = rest[i + 1] if i + 1 < len(rest) else None
            rest = rest[:i] + rest[i + 2:]
        return cmd_bench(rest[0] if rest else None, which)
    if cmd == "use" and rest:
        return cmd_use(rest[0])
    if cmd == "rollback":
        return cmd_rollback()
    if cmd == "speed":
        return cmd_speed()
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
