"""The MoE model in the 12B slot (plan V8, the user's "bonus phase"): safe, reversible, one command.

    .\\lucy.ps1 moe status                       what is in the big slot now, the MoE files found, the flags, the learned GPU memory
    .\\lucy.ps1 moe on [--n-cpu-moe 4] ...       put the MoE in the 12B slot (id lucy-12b, port 47821): writes runtime\\data\\llm_models.json
    .\\lucy.ps1 moe off                          put the 12B back exactly as it was
    .\\lucy.ps1 moe probe                        ask the running MoE server in a few ways and say which Reasoning-off setup answers (src/lucy/moe_probe.py)
    Restart Lucy Core after `on` / `off` (the model files are read at start).

Why the slot keeps the id `lucy-12b` and only the label changes: the big tool set, the default model, the light logo, the avatar look,
the evals and many tests are tied to that id. A new id would touch about 70 files for no gain, and a third model would need a third logo.
What stays yours: Settings > Core > Model (Temperature, Reasoning, Reading speed, KV cache) keep working for the MoE like for the 12B:
Lucy adds the reasoning, flash-attention and cache flags itself from those settings.

What this writes (only the big slot's entry; every other key of the file, such as context_length, is left alone):
    label, gguf, mmproj, port 47821, temperature 0.7 (the 12B preset),
    extra_args  [--n-cpu-moe N] [--no-mmproj-offload] -t 8 -tb 16 -b 2048 -ub 512 [extra_args...]
    reasoning_off_args / reasoning_off_request   how Reasoning OFF is done for this model (see --off-mode below)
    vram_mib    the first guess of the GPU memory (so the loader does not think a 10 GB file needs 10 GB and load the 4B instead);
                after the first successful load Lucy replaces the guess with the measured number.
The undo information is kept inside the same file (`_before_moe`) and in runtime\\data\\llm_models.json.before-moe.
No FastAPI here: tested anywhere (tests/test_moe_setup.py).
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Optional, Sequence

SLOT_ID = "lucy-12b"
DEFAULT_FOLDER_NAME = "Lucy-MOE"
DEFAULT_LABEL = "Lucy MoE"
DEFAULT_N_CPU_MOE = 8               # no-TTS throughput sweep starting point (test 6 -> 4 -> 2 -> 0)
DEFAULT_VRAM_MIB = 12500            # headroom guess for lower CPU-MoE offload; replaced after first load
DEFAULT_THREADS = 8                 # physical cores
DEFAULT_THREADS_BATCH = 16          # SMT threads
_NOT_THE_MAIN_MODEL = re.compile(r"mmproj|dspark|draft|spark", re.I)
# How Reasoning OFF reaches a thinking model (V8): Lucy's default launch flags are `--reasoning off --reasoning-budget 0`. A model that insists on starting a
# thought can loop on that budget (the server closes every thought at once, the model opens the next) and never answers, as the 12B did in the speech test.
OFF_MODES = ("lucy", "flag-only", "template")
DEFAULT_OFF_MODE = "template"       # least likely to loop: no forced budget, and the template is told per request (`moe probe` says which works)


class SetupError(Exception):
    """Something the user can fix; the message says what."""


def find_files(folder: Path) -> dict[str, Any]:
    """{"model": Path, "mmproj": Path | None, "other": [Path]} from a folder of GGUF files."""
    folder = Path(folder)
    if not folder.is_dir():
        raise SetupError(f"The folder {folder} does not exist. Put the MoE's .gguf files in it (the main model and the mmproj file).")
    ggufs = sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() == ".gguf")
    if not ggufs:
        raise SetupError(f"There is no .gguf file in {folder}.")
    mmprojs = [p for p in ggufs if "mmproj" in p.name.lower()]
    others = [p for p in ggufs if p not in mmprojs and _NOT_THE_MAIN_MODEL.search(p.name)]
    mains = [p for p in ggufs if p not in mmprojs and p not in others]
    if not mains:
        raise SetupError(f"{folder} has no main model: only vision or helper files ({', '.join(p.name for p in ggufs)}).")
    model = max(mains, key=lambda p: p.stat().st_size)
    mm = max(mmprojs, key=lambda p: p.stat().st_size) if mmprojs else None
    return {"model": model, "mmproj": mm, "other": others + [p for p in mains if p != model] + [p for p in mmprojs if p != mm]}


def build_entry(
    model: Path,
    mmproj: Optional[Path],
    *,
    label: str = DEFAULT_LABEL,
    port: Optional[int] = None,
    n_cpu_moe: int = DEFAULT_N_CPU_MOE,
    vram_mib: int = DEFAULT_VRAM_MIB,
    temperature: float = 0.7,
    threads: int = DEFAULT_THREADS,
    threads_batch: int = DEFAULT_THREADS_BATCH,
    keep_mmproj_in_ram: bool = True,
    extra_args: Sequence[str] = (),
    off_mode: str = DEFAULT_OFF_MODE,
    on_budget: Optional[int] = None,
) -> dict[str, Any]:
    """The models-list entry for the big slot. Paths use forward slashes (the file is JSON)."""
    if port is None:
        from lucy import ports
        port = int(ports.LLM_12B)
    if n_cpu_moe < 0:
        raise SetupError("--n-cpu-moe can not be negative (0 puts every expert on the GPU).")
    extra: list[str] = []
    if n_cpu_moe > 0:
        extra += ["--n-cpu-moe", str(int(n_cpu_moe))]
    if mmproj is not None and keep_mmproj_in_ram:
        extra += ["--no-mmproj-offload"]
    extra += ["-t", str(int(threads)), "-tb", str(int(threads_batch)), "-b", "2048", "-ub", "512"]
    if extra_args:
        extra += [str(x) for x in extra_args]
    if off_mode not in OFF_MODES:
        raise SetupError(f"--off-mode must be one of: {', '.join(OFF_MODES)}.")
    entry: dict[str, Any] = {
        "id": SLOT_ID,
        "label": label,
        "port": int(port),
        "temperature": float(temperature),
        "gguf": Path(model).as_posix(),
        "mmproj": Path(mmproj).as_posix() if mmproj is not None else "",
        "extra_args": extra,
        "vram_mib": int(vram_mib),
    }
    if off_mode in ("flag-only", "template"):
        entry["reasoning_off_args"] = ["--reasoning", "off"]                         # no --reasoning-budget 0
    if off_mode == "template":
        entry["reasoning_off_request"] = {"chat_template_kwargs": {"enable_thinking": False}}
    if on_budget is not None:
        if on_budget < 0:
            raise SetupError("--on-budget can not be negative (leave it out for unlimited thinking).")
        entry["reasoning_on_args"] = ["--reasoning", "on", "--reasoning-budget", str(int(on_budget))]     # a cap, so ON does not think for minutes
    return entry


def models_path(runtime: Path) -> Path:
    return Path(runtime) / "data" / "llm_models.json"


def read_cfg(path: Path) -> dict[str, Any]:
    """The override file as a dict ({} when there is none). A damaged file is refused, never overwritten."""
    try:
        raw = Path(path).read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return {}
    try:
        d = json.loads(raw)
    except ValueError as e:
        raise SetupError(f"{path} is not valid JSON ({e}). Fix or rename it first; nothing was changed.") from None
    if not isinstance(d, dict):
        raise SetupError(f"{path} does not hold a JSON object. Nothing was changed.")
    return d


def _write(path: Path, cfg: dict[str, Any]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def apply(runtime: Path, entry: dict[str, Any], default_models: list[dict[str, Any]]) -> dict[str, Any]:
    """Put `entry` in the big slot of runtime/data/llm_models.json. Idempotent on first undo snapshot."""
    path = models_path(runtime)
    cfg = read_cfg(path)
    if "_before_moe" not in cfg:
        backup = path.with_name(path.name + ".before-moe")
        if path.exists() and not backup.exists():
            backup.write_text(path.read_text(encoding="utf-8-sig"), encoding="utf-8")
        cfg["_before_moe"] = {"models": copy.deepcopy(cfg.get("models"))}
    models = copy.deepcopy(cfg.get("models") or default_models)
    replaced = False
    for i, m in enumerate(models):
        if isinstance(m, dict) and m.get("id") == SLOT_ID:
            models[i] = entry
            replaced = True
    if not replaced:
        models.insert(0, entry)
    cfg["models"] = models
    _write(path, cfg)
    return {"path": str(path), "replaced": replaced, "models": [m.get("id") for m in models]}


def revert(runtime: Path) -> dict[str, Any]:
    path = models_path(runtime)
    cfg = read_cfg(path)
    if "_before_moe" not in cfg:
        raise SetupError("Nothing to undo: the MoE was not put in the big slot by this command.")
    before = cfg.pop("_before_moe")
    prev = before.get("models") if isinstance(before, dict) else None
    if prev is None:
        cfg.pop("models", None)
    else:
        cfg["models"] = prev
    _write(path, cfg)
    return {"path": str(path), "restored": "your earlier models list" if prev is not None else "the built-in defaults"}


def n_cpu_moe_of(entry: dict[str, Any]) -> str:
    a = [str(x) for x in entry.get("extra_args") or []]
    for i, x in enumerate(a):
        if x in ("--cpu-moe", "-cmoe"):
            return "all"
        if x in ("--n-cpu-moe", "-ncmoe") and i + 1 < len(a):
            return a[i + 1]
    return ""


def status(runtime: Path, default_models: list[dict[str, Any]], folder: Optional[Path] = None) -> dict[str, Any]:
    cfg = read_cfg(models_path(runtime))
    models = cfg.get("models") or default_models
    slot = next((m for m in models if isinstance(m, dict) and m.get("id") == SLOT_ID), None)
    out: dict[str, Any] = {
        "moe_on": "_before_moe" in cfg,
        "slot": slot,
        "context_length": cfg.get("context_length"),
        "n_cpu_moe": n_cpu_moe_of(slot) if slot else "",
        "files": None,
        "learned": {},
        "problems": [],
    }
    if slot:
        for key in ("gguf", "mmproj"):
            if slot.get(key) and not Path(slot[key]).is_file():
                out["problems"].append(f"{key} not found: {slot[key]}")
    if folder is not None:
        try:
            f = find_files(folder)
            out["files"] = {
                "model": f["model"].name,
                "mmproj": f["mmproj"].name if f["mmproj"] else None,
                "unused": [p.name for p in f["other"]],
            }
        except SetupError as e:
            out["problems"].append(str(e))
    try:
        st = read_cfg(Path(runtime) / "data" / "llm_state.json")
        out["learned"] = {k: v for k, v in (st.get("vram_learned") or {}).items() if str(k).startswith(SLOT_ID + ":")}
    except SetupError:
        pass
    return out


def _defaults() -> tuple[Path, Path, list[dict[str, Any]]]:
    from lucy import paths
    from lucy.server import llm_manager
    return Path(paths.RUNTIME), Path(paths.ROOT) / "models" / "LLM" / DEFAULT_FOLDER_NAME, llm_manager.DEFAULT_MODELS_CFG["models"]


def main(argv: Optional[list] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "probe":
        from lucy import moe_probe
        return moe_probe.main(argv[1:])
    ap = argparse.ArgumentParser(prog="lucy moe", description="Put the MoE model in the 12B slot (reversible).")
    sub = ap.add_subparsers(dest="cmd")
    for name in ("status", "on", "off"):
        p = sub.add_parser(name)
        p.add_argument("--runtime", type=Path, help=argparse.SUPPRESS)
        p.add_argument("--folder", type=Path, help="the folder with the MoE .gguf files (default: models\\LLM\\Lucy-MOE)")
        if name == "on":
            p.add_argument("--n-cpu-moe", type=int, default=DEFAULT_N_CPU_MOE, help="layers whose experts stay in RAM (lower = faster, more VRAM)")
            p.add_argument("--vram-mib", type=int, default=DEFAULT_VRAM_MIB, help="first guess of the GPU memory it needs (Lucy measures the real number)")
            p.add_argument("--label", default=DEFAULT_LABEL)
            p.add_argument("--threads", type=int, default=DEFAULT_THREADS)
            p.add_argument("--threads-batch", type=int, default=DEFAULT_THREADS_BATCH)
            p.add_argument("--off-mode", choices=OFF_MODES, default=DEFAULT_OFF_MODE,
                           help="how Reasoning OFF is done: lucy = her default flags, flag-only = --reasoning off without the budget, template = that plus the per-request template switch")
            p.add_argument("--on-budget", type=int, default=None, help="cap the thinking when Reasoning is ON (tokens), e.g. 512; default unlimited")
            p.add_argument("--allow-mmproj-offload", action="store_true", help="allow vision projector onto GPU if you want it off RAM")
            p.add_argument("--extra-arg", action="append", default=[], help="repeatable extra llama-server arg (e.g. --extra-arg=--moe-cache-mib)")
            p.add_argument("--dry-run", action="store_true", help="show the entry, change nothing")
    ns = ap.parse_args(argv or ["status"])
    cmd = ns.cmd or "status"
    runtime, folder, defaults = _defaults()
    runtime = ns.runtime or runtime
    folder = getattr(ns, "folder", None) or folder
    try:
        if cmd == "status":
            s = status(runtime, defaults, folder)
            slot = s["slot"] or {}
            print(f"Big slot ({SLOT_ID}): {slot.get('label', '?')}  {'<- the MoE (moe on)' if s['moe_on'] else '(the normal 12B setup)'}")
            print(f"  model:  {slot.get('gguf', '?')}")
            print(f"  vision: {slot.get('mmproj') or 'none'}")
            print(f"  --n-cpu-moe: {s['n_cpu_moe'] or '(not used)'}    vram_mib hint: {slot.get('vram_mib', '(none)')}    context_length override: {s['context_length'] or '(default)'}")
            print(f"  Reasoning OFF: flags {slot.get('reasoning_off_args', '(Lucy default: --reasoning off --reasoning-budget 0)')}  request {slot.get('reasoning_off_request', '(none)')}")
            print(f"  Reasoning ON:  flags {slot.get('reasoning_on_args', '(Lucy default: --reasoning on --reasoning-budget -1)')}  request {slot.get('reasoning_on_request', '(none)')}")
            if s["files"]:
                print(f"  found in {folder}: model {s['files']['model']}, vision {s['files']['mmproj']}" + (f", left alone: {', '.join(s['files']['unused'])}" if s["files"]["unused"] else ""))
            for k, v in s["learned"].items():
                print(f"  Lucy measured: {k} = {v} MiB")
            for p in s["problems"]:
                print(f"  PROBLEM: {p}")
            return 1 if s["problems"] and s["moe_on"] else 0
        if cmd == "on":
            f = find_files(folder)
            entry = build_entry(
                f["model"],
                f["mmproj"],
                label=ns.label,
                n_cpu_moe=ns.n_cpu_moe,
                vram_mib=ns.vram_mib,
                threads=ns.threads,
                threads_batch=ns.threads_batch,
                keep_mmproj_in_ram=not ns.allow_mmproj_offload,
                extra_args=ns.extra_arg,
                off_mode=ns.off_mode,
                on_budget=ns.on_budget,
            )
            if ns.dry_run:
                print(json.dumps(entry, indent=2))
                return 0
            r = apply(runtime, entry, defaults)
            print(f"The MoE is now Lucy's big model ({entry['label']}, port {entry['port']}).")
            print(f"  model {f['model'].name}  |  vision {f['mmproj'].name if f['mmproj'] else 'none'}  |  --n-cpu-moe {ns.n_cpu_moe}  |  first guess {ns.vram_mib} MiB  |  Reasoning OFF: {ns.off_mode}")
            if f["other"]:
                print(f"  left alone (not loaded): {', '.join(p.name for p in f['other'])}")
            print(f"  written to {r['path']} (undo: .\\lucy.ps1 moe off)")
            print("Restart Lucy Core now. Settings > Core > Model still controls Temperature, Reasoning, Reading speed and KV cache.")
            print("Then say hello once and run  .\\lucy.ps1 moe probe  to see which Reasoning-off setup answers on your machine.")
            return 0
        r = revert(runtime)
        print(f"The 12B slot is back to {r['restored']}. Restart Lucy Core.")
        return 0
    except SetupError as e:
        print(f"moe: {e}")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())