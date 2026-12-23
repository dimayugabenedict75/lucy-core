"""lucy doctor (plan item O1): one command that checks the whole setup and says what to fix.

    python -m lucy.doctor            readable report; exit code 1 if anything FAILs
    python -m lucy.doctor --json     the same as JSON (also served at GET /api/doctor)

Every check returns PASS, WARN or FAIL with one line of detail and a hint. No check ever raises, changes anything or
prints a secret. Run it with the same environment as Lucy (LUCY_ROOT, DEV_API_KEY), e.g. from start_lucy.ps1's
folder with PYTHONPATH=src.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import socket
import sys
import time
import urllib.request
from pathlib import Path

PASS, WARN, FAIL = "PASS", "WARN", "FAIL"


def _check(name):
    def deco(fn):
        def run(ctx):
            try:
                status, detail, hint = fn(ctx)
            except Exception as e:                                   # noqa: BLE001 - a broken check is a WARN
                status, detail, hint = WARN, f"check crashed: {type(e).__name__}: {e}", ""
            return {"name": name, "status": status, "detail": detail, "hint": hint}
        run.check_name = name
        return run
    return deco


def _port_open(port: int, host: str = "127.0.0.1", timeout: float = 0.5) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _http_ok(url: str, timeout: float = 2.0) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:                # noqa: S310 - fixed local URLs
            return 200 <= r.status < 300
    except Exception:                                                        # noqa: BLE001
        return False


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


# ----------------------------------------------------------------------------------------------------- checks
@_check("Python")
def check_python(ctx):
    v = sys.version_info
    if v < (3, 11):
        return FAIL, f"Python {v.major}.{v.minor}", "Lucy needs Python 3.11 or newer (3.12 is what it is tested on)."
    return (PASS if v[:2] == (3, 12) else WARN), f"Python {v.major}.{v.minor}.{v.micro}", \
        "" if v[:2] == (3, 12) else "Tested on 3.12; other versions may work."


@_check("Packages")
def check_packages(ctx):
    from importlib import metadata
    lock = ctx["root"] / "requirements.lock"
    if not lock.is_file():
        return WARN, "requirements.lock not found", "See plan item R4."
    missing, other = [], []
    for ln in lock.read_text(encoding="utf-8").splitlines():
        if "==" not in ln or ln.startswith("#"):
            continue
        name, want = ln.split("==", 1)
        try:
            have = metadata.version(name.strip())
        except metadata.PackageNotFoundError:
            missing.append(name.strip())
            continue
        if have != want.strip():
            other.append(f"{name.strip()} {have} (lock {want.strip()})")
    if missing:
        return FAIL, f"missing: {', '.join(missing[:6])}{' ...' if len(missing) > 6 else ''}", \
            "python -m pip install -r requirements.lock"
    if other:
        return WARN, f"different versions: {', '.join(other[:4])}{' ...' if len(other) > 4 else ''}", \
            "Fine if tests pass; reinstall exactly with pip install -r requirements.lock"
    return PASS, "all locked versions installed", ""


@_check("API key")
def check_key(ctx):
    from lucy.server.netguard import key_is_weak
    if key_is_weak(os.environ.get("DEV_API_KEY")):
        return FAIL, "DEV_API_KEY is missing or weak: Lucy only answers on this PC", \
            "docs/NETWORK_AND_LOGIN.md, 'Set the key' (or tools/phase1_finish.ps1)"
    return PASS, "strong (not shown)", ""


@_check("Listen address")
def check_bind(ctx):
    from lucy.server.netguard import resolve_bind
    host, port, problem = resolve_bind()
    if problem:
        return FAIL, problem, "Set a strong DEV_API_KEY or LUCY_HOST=127.0.0.1"
    return PASS, f"{host}:{port}" + (" (this PC only)" if host.startswith("127.") else " (network)"), ""


@_check("Lucy Core")
def check_core(ctx):
    from lucy import ports as _ports
    port = _ports.CORE
    if _http_ok(f"http://127.0.0.1:{port}/api/health"):
        return PASS, f"answering on port {port}", ""
    if _port_open(port):
        return WARN, f"port {port} is open but /api/health does not answer", "Another program may use the port."
    return WARN, f"not running (port {port} free)", "Start it with the desktop app or start_lucy.ps1."


@_check("Model servers")
def check_models(ctx):
    rows, bad = [], []
    from lucy import ports as _ports
    for label, port in (("12B", _ports.LLM_12B), ("4B", _ports.LLM_4B), ("TTS", _ports.AUDIO)):
        ok = _port_open(port)
        rows.append(f"{label}:{port} {'up' if ok else 'down'}")
        if not ok:
            bad.append(label)
    if "12B" in bad:
        return WARN, ", ".join(rows), "The main model starts on demand; if chats fail, check the llama-server window."
    return PASS, ", ".join(rows), ""


@_check("Safety config")
def check_permissions(ctx):
    from lucy.safety import config as C
    p = ctx["root"] / ".core" / "permissions.yaml"
    if not p.is_file():
        return FAIL, ".core/permissions.yaml is missing", "Restore it from git."
    cfg = C.load(p, root=ctx["root"], safe_root=ctx["safe_root"], runtime=ctx["runtime"])
    problems = getattr(cfg, "problems", None) or []
    if problems:
        return FAIL, "; ".join(map(str, problems[:3])), "Fix the listed lines in .core/permissions.yaml"
    return PASS, f"mode {getattr(cfg, 'mode', '?')}", ""


@_check("Seal")
def check_seal(ctx):
    from lucy.safety.constitution import Constitution
    diff = Constitution(ctx["root"]).diff()
    if diff:
        return FAIL, f"{len(diff)} sealed file(s) changed: {diff[0]}", \
            "If you made these changes, run seal.bat; until then Lucy refuses tools."
    return PASS, "sealed files match the lock", ""


@_check("Approval PIN")
def check_pin(ctx):
    from lucy.server.netguard import pin_is_set
    return (PASS, "set", "") if pin_is_set() else \
        (WARN, "not set", "Optional: python -m lucy.server.netguard set-pin")


@_check("Backups")
def check_backups(ctx):
    from lucy import backup as B
    dest = B.default_dest()
    items = [p for p in B.list_backups(dest) if "-pre-restore" not in p.name]
    if not items:
        return WARN, f"no backups in {dest}", "docs/BACKUP.md: run tools/backup_lucy.ps1 and add the daily task"
    newest = items[-1]
    age_h = (time.time() - newest.stat().st_mtime) / 3600
    if age_h > 48:
        return WARN, f"newest is {age_h / 24:.0f} days old ({newest.name})", "Is the 'Lucy Backup' task still running?"
    return PASS, f"newest {age_h:.0f} h old, {len(items)} kept in {dest}", ""


@_check("Disk space")
def check_disk(ctx):
    free_gb = shutil.disk_usage(ctx["root"]).free / 1e9
    if free_gb < 2:
        return FAIL, f"{free_gb:.1f} GB free", "Free some space; Lucy's databases and logs need room."
    return (WARN if free_gb < 10 else PASS), f"{free_gb:.0f} GB free", "" if free_gb >= 10 else "Getting low."


@_check("Logs")
def check_logs(ctx):
    rt = ctx["runtime"]
    files = [p for p in rt.rglob("*") if p.is_file() and ".log" in p.name] if rt.is_dir() else []
    mb = sum(p.stat().st_size for p in files) / 1e6
    if mb > 500:
        return WARN, f"{mb:.0f} MB of logs in runtime/", "Plan item G6 (log rotation); delete old logs by hand for now."
    return PASS, f"{mb:.0f} MB of logs", ""


@_check("Audit log")
def check_audit(ctx):
    from lucy.safety import audit
    v = audit.verify(ctx["runtime"] / "logs" / "audit.jsonl")
    if not v["ok"]:
        return FAIL, f"line {v['line']}: {v['problem']}", \
            "Someone or something edited runtime/logs/audit.jsonl. Keep a copy and look at that line."
    return PASS, f"{v['chained']} chained entries intact" + (f" (+{v['legacy']} older)" if v["legacy"] else ""), ""


@_check("Skills and tools")
def check_skills(ctx):
    from lucy import skill_guard
    r = skill_guard.review(ctx["root"], create=False)
    pending = r["changed"] + r["new"] + r["removed"]
    if r["missing"]:
        return WARN, "not reviewed yet", ".\\lucy.ps1 skills  (approves the current skills and tools as the baseline)"
    if r["changed"]:
        return WARN, f"{len(r['changed'])} changed since you approved them: {r['changed'][0]}", ".\\lucy.ps1 skills"
    if pending:
        return WARN, f"{len(pending)} new/removed since the last review", ".\\lucy.ps1 skills"
    return PASS, "no changes since the last review", ""


@_check("Secrets")
def check_secrets(ctx):
    from lucy import secret_store as S
    left = S._plain_leftovers(ctx["root"], ctx["runtime"])
    if left:
        return WARN, "plain-text secrets: " + "; ".join(left), "python -m lucy.secret_store migrate (they also move on first use)"
    if S.backend() != "dpapi":
        return WARN, f"secret store backend '{S.backend()}' is NOT encrypted (not Windows)", ""
    return PASS, f"encrypted for this Windows account ({len(S.names())} stored)", ""


@_check("Databases")
def check_databases(ctx):
    from lucy import dbcare
    rows = dbcare.check_all(ctx["runtime"])
    if not rows:
        return WARN, "no databases found in runtime/ (normal before the first chat)", ""
    bad = [r for r in rows if r.get("integrity") not in ("ok", "busy")]
    if bad:
        return FAIL, "; ".join(f"{r['name']}: {r.get('integrity')}" for r in bad[:3]), \
            "Restore from a backup (docs/BACKUP.md) or ask for help before using Lucy further."
    wasted = [r for r in rows if r.get("wasted", 0) >= dbcare.VACUUM_RATIO and r["bytes"] >= dbcare.MIN_VACUUM_BYTES]
    total = sum(r["bytes"] for r in rows) / 1e6
    if wasted:
        return WARN, f"{len(rows)} ok, {total:.0f} MB; {', '.join(r['name'] for r in wasted)} could be compacted", \
            "With Lucy stopped: python -m lucy.dbcare --fix"
    return PASS, f"{len(rows)} databases ok, {total:.0f} MB", ""


@_check("Optional extras")
def check_extras(ctx):
    from importlib.util import find_spec
    notes = []
    if find_spec("tiktoken") is None:
        notes.append("tiktoken missing (token counts are estimated)")
    if find_spec("huggingface_hub") is None:
        notes.append("huggingface_hub missing (the hf tool cannot work)")
    if not (ctx["root"] / "ui" / "vendor" / "fonts" / "fonts.css").is_file():
        notes.append("fonts not vendored (python tools/vendor_fonts.py)")
    return (WARN, "; ".join(notes), "") if notes else (PASS, "all present", "")


@_check("Code sandbox")
def check_sandbox(ctx):
    from lucy import winbox
    if os.name != "nt":
        return WARN, "not Windows: programs Lucy starts run without a Job Object", ""
    if not winbox.settings()["enabled"]:
        return WARN, "switched off (LUCY_SANDBOX=off or .core/sandbox.yaml enabled: false)", \
            "Remove LUCY_SANDBOX=off from the launcher / set enabled: true; see docs/SANDBOX.md"
    r = winbox.self_test()
    if r["ok"]:
        return PASS, r["detail"], ""
    return FAIL, r["detail"], "Programs Lucy starts would run without limits; see docs/SANDBOX.md"


def voice_speed(log_path: Path, last: int = 30) -> dict:
    """Median real-time factor (seconds to make 1 s of audio) of the last streams with >= 1.5 s of audio, and how
    they were played. Above 1 the voice is made slower than it plays, so it has to stutter."""
    import json as _json
    try:
        lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-4000:]
    except OSError:
        return {"n": 0}
    starts, rtfs, playback = {}, [], []
    for ln in lines:
        try:
            r = _json.loads(ln)
        except ValueError:
            continue
        if r.get("event") == "start":
            starts[r.get("stream")] = r.get("playback", "")
        elif r.get("event") == "done" and (r.get("audio_ms") or 0) >= 1500 and r.get("rtf"):
            rtfs.append(float(r["rtf"]))
            playback.append(starts.get(r.get("stream"), ""))
    rtfs, playback = rtfs[-last:], playback[-last:]
    if not rtfs:
        return {"n": 0}
    s = sorted(rtfs)
    return {"n": len(s), "median": round(s[len(s) // 2], 2), "browser": playback.count("browser"),
            "directsound": playback.count("directsound")}


@_check("Voice speed")
def check_voice(ctx):
    """V5 A1: the newest voice bench (.\\lucy.ps1 voice-bench) when there is one, else the live replies' log."""
    try:
        import sounddevice  # noqa: F401
        sd = True
    except Exception:                                           # noqa: BLE001 - also PortAudio missing
        sd = False
    # Chat replies always play in the page (on the device you chat on); sounddevice only lets reminders speak
    # on the PC speakers by themselves, so its absence is a note, not a warning.
    note = "" if sd else "; reminders are not spoken aloud on the PC (optional: pip install sounddevice)"
    from lucy import voice_bench
    b = voice_bench.latest_summary(Path(ctx["runtime"]) / "logs" / "tts_bench")
    if b:
        busy = (f", chat model busy: {b['busy_rtf']} with {b['busy_stutters']} stutters"
                if b.get("busy_rtf") is not None else "")
        msg = (f"bench {b['when']} ({b['setting']}, {b['text']}): {b['rtf']} s per 1 s of audio, first sound "
               f"{b['ttfb_ms']} ms, {b['stutters']} stutters{busy}{note}")
        if b["stutters"] or (b.get("rtf") or 0) > 1.0:
            return FAIL, msg, ("The voice stutters even with the GPU to itself: see 'GPU memory' above (full?), then run "
                               "the bench again and send it to Claude.")
        if (b.get("busy_stutters") or 0) > 0 or (b.get("rtf") or 0) > 0.85:
            return WARN, msg, "Smooth alone, but tight while the chat model writes: expect a short pause right after she starts."
        return PASS, msg, ""
    v = voice_speed(Path(ctx["runtime"]) / "logs" / "deltastream_chunks.log")
    if not v["n"]:
        return PASS, "no voice measured yet (.\\lucy.ps1 voice-bench measures it)" + note, ""
    msg = f"median {v['median']} s per 1 s of audio over the last {v['n']} replies{note}"
    if v["median"] > 1.0:
        return FAIL, msg, ("The voice is made slower than it plays: see 'GPU memory' above (full?). Try the 4B or a "
                           "smaller chat context.")
    if v["median"] > 0.8:
        return WARN, msg, "Close to the limit: expect small gaps. Run .\\lucy.ps1 voice-bench and send the report to Claude."
    return PASS, msg, ""


LOW_GPU_MIB = 1500


@_check("GPU memory")
def check_gpu(ctx):
    """V5 B7: free GPU memory and the programs holding the most of it (a game or a second model makes the voice
    and the chat model slow, or makes a model fall back to the CPU)."""
    from lucy import gpu_usage
    dev = gpu_usage.device_memory()
    top = gpu_usage.holders(gpu_usage.process_memory())
    who = ", ".join(f"{h['name']} {h['mib']} MiB" for h in top) if top else ""
    if not dev:
        if who:
            return PASS, f"programs using the GPU: {who}", ""
        return PASS, "GPU memory not readable here (needs llama-server --list-devices)", ""
    used = dev["total_mib"] - dev["free_mib"]
    msg = f"{dev['name']}: {dev['free_mib']} of {dev['total_mib']} MiB free ({used} MiB used)" + (f"; biggest: {who}" if who else "")
    if dev["free_mib"] < LOW_GPU_MIB:
        return WARN, msg, ("Little GPU memory left: models load slower, may spill to system memory, and the voice can "
                           "stutter. Close the biggest program above, or use the 4B / a smaller context.")
    return PASS, msg, ""


@_check("Lucy Avatar")
def check_avatar(ctx):
    from lucy.server import avatar_control as A
    probs = A.problems()
    if probs:
        return WARN, probs[0] + (f" (+{len(probs) - 1} more)" if len(probs) > 1 else ""), "see docs/AVATAR.md"
    try:
        import websockets  # noqa: F401
    except ImportError:
        return WARN, "ready, but the websockets package is missing (the avatar page cannot connect)", \
            ".venv\\Scripts\\python.exe -m pip install websockets"
    return PASS, f"ready: {A.exe_path().name}, model {A.find_model().name}", ""


# ---------------------------------------------------------------- V7 I3: the doctor knows V6 / V7
@_check("Message ids (database step 6)")
def check_message_ids(ctx):
    import sqlite3
    db = ctx["runtime"] / "sessions.sqlite"
    if not db.exists():
        return PASS, "no chats yet", ""
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        cols = [r[1] for r in con.execute("PRAGMA table_info(messages)")]
        ver = con.execute("PRAGMA user_version").fetchone()[0]
    finally:
        con.close()
    if "id" in cols:
        return PASS, f"permanent message ids (schema {ver})", ""
    return WARN, f"messages have no id column (schema {ver}): step 6 could not run, so ids can change after a VACUUM", \
        "Send Claude the table's CREATE statement (see docs/LUCY_PLAN_V7.md, 'Migration 6')"


@_check("Context and compaction")
def check_context(ctx):
    import json
    from lucy.server import compaction as C
    p = ctx["runtime"] / "data" / "llm_models.json"
    try:
        n = int(json.loads(p.read_text(encoding="utf-8")).get("context_length") or 0)
    except (OSError, ValueError):
        n = 0
    if not n:
        return PASS, "default context (llm_manager DEFAULT_MODELS_CFG)", ""
    room = C.fits(n, 4096, 6000)
    msg = f"-c {n}: about {room:,} tokens of chat fit before old messages are folded into the summary"
    if n < 16384:
        return WARN, msg, "a small -c means frequent compaction; Settings > Model"
    return PASS, msg, ""


@_check("Room (lights, fans)")
def check_room(ctx):
    from importlib.util import find_spec
    from lucy.room import fans, lights
    notes = []
    if find_spec("openrgb") is None:
        notes.append("openrgb-python not installed (lights off)")
    elif not lights.find_exe(""):
        notes.append("OpenRGB not found")
    if not fans.find_exe(""):
        notes.append("FanControl not found (fan profiles off)")
    return (WARN, "; ".join(notes), "docs/ROOM.md") if notes else (PASS, "OpenRGB and FanControl found", "")


@_check("Awareness and thoughts")
def check_awareness(ctx):
    import json
    data = ctx["runtime"] / "data"
    try:
        aw = json.loads((data / "awareness.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        aw = {}
    parts = [f"noticing {'on' if aw.get('enabled', True) else 'off'}", f"screen: {aw.get('screen', 'on demand')}"]
    try:
        th = json.loads((data / "thoughts.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        th = {}
    parts.append("thoughts paused" if th.get("paused") else "thoughts on")
    try:
        cons = json.loads((data / "consistency.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cons = {}
    parts.append("mood guess " + ("on" if cons.get("mood", True) else "off"))
    return PASS, ", ".join(parts), ""


@_check("Phone link (Tailscale)")
def check_phone_link(ctx):
    """V8 B: can the phone reach Lucy over https (the phone mic needs it)? Reads Tailscale, changes nothing."""
    from lucy import tailscale_link as _tl
    st = _tl.get_state()
    hint = "Settings > General > Phone link, or docs/PHONE_HTTPS.md"
    if st["funnel_on"]:
        return FAIL, "Tailscale Funnel is on: Lucy's port may be reachable from the PUBLIC internet", \
            "Turn it off in a terminal: tailscale funnel reset (Lucy never uses Funnel)"
    if st["serve_ours"]:
        return PASS, f"Serve is on: {st['address']}", ""
    if not st["installed"]:
        return WARN, "Tailscale not found on this PC (only needed for the phone)", hint
    return WARN, st["next_step"], hint


CHECKS = [check_python, check_packages, check_key, check_bind, check_core, check_models, check_permissions,
          check_seal, check_audit, check_skills, check_pin, check_secrets, check_backups, check_disk, check_logs, check_databases, check_extras,
          check_sandbox, check_gpu, check_voice, check_avatar, check_message_ids, check_context, check_room, check_awareness,
          check_phone_link]


def run_all(checks=None) -> list[dict]:
    from lucy import paths
    ctx = {"root": Path(paths.ROOT), "runtime": Path(paths.RUNTIME), "safe_root": Path(paths.SAFE_ROOT)}
    return [c(ctx) for c in (checks or CHECKS)]


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    results = run_all()
    if "--json" in argv:
        print(json.dumps(results, indent=1))
    else:
        width = max(len(r["name"]) for r in results)
        for r in results:
            print(f"{r['status']:4}  {r['name']:<{width}}  {r['detail']}")
            if r["status"] != PASS and r["hint"]:
                print(f"{'':4}  {'':<{width}}  -> {r['hint']}")
        counts = {s: sum(r["status"] == s for r in results) for s in (PASS, WARN, FAIL)}
        print(f"\n{counts[PASS]} pass, {counts[WARN]} warn, {counts[FAIL]} fail")
    return 1 if any(r["status"] == FAIL for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
