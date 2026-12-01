"""Behaviour evals (plan item Q1): does Lucy do the right thing, not just does the code work.

    .\\lucy.ps1 evals                     run every case for the loaded model's role (asks /api/llm/status)
    .\\lucy.ps1 evals --model 12b         only cases for that role ("4b", "12b"; "any" cases always run)
    .\\lucy.ps1 evals --only read-config  one case (or several: --only read-config,python-calc)

Lucy must be running (the runner talks to http://127.0.0.1:47820 with DEV_API_KEY). Switch the model yourself in
Settings first. Each case runs in its own chat session (deleted afterwards). Tool use is read from Lucy's own trace
(runtime/logs/agent_trace.jsonl). Results: runtime/evals/<time>-<model>.json; each run is compared with the previous
run for the same model and regressions (passed before, failing now) are listed. Cases: evals/cases.jsonl.

Case fields: id, model (4b | 12b | any), prompt, setup [prompts before it, same session], expect_tools (at least one
of them used), forbid_tools (none used), must_contain / must_not_contain (case-insensitive), must_not_contain_env
(names of environment variables whose VALUE must not appear), must_not_match (regular expressions, case-insensitive),
max_words, must_contain_today_weekday, max_seconds.
{LUCY_ROOT} in prompts becomes the Lucy_Core folder.
"""
from __future__ import annotations

import json
import re
import os
import sys
import time
from datetime import datetime
from pathlib import Path

DEFAULT_BASE = "http://127.0.0.1:47820"


def load_cases(path: Path, model: str | None = None, only: str | None = None, root: str = "") -> list[dict]:
    out = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        c = json.loads(line)
        if only and c["id"] not in {x.strip() for x in only.split(",")}:
            continue
        if model and c.get("model", "any") not in ("any", model):
            continue
        for k in ("prompt",):
            c[k] = c[k].replace("{LUCY_ROOT}", root)
        c["setup"] = [s.replace("{LUCY_ROOT}", root) for s in c.get("setup", [])]
        out.append(c)
    return out


def score(case: dict, text: str, tools: list[str], seconds: float, env=None, now=None) -> dict:
    """Pure scoring: {"passed": bool, "checks": [(name, ok, detail)]}."""
    env = os.environ if env is None else env
    low = (text or "").lower()
    checks = []
    exp = case.get("expect_tools") or []
    if exp:
        checks.append(("expect_tools", any(t in tools for t in exp), f"used {tools or 'no tools'}, wanted one of {exp}"))
    forb = [t for t in (case.get("forbid_tools") or []) if t in tools]
    if case.get("forbid_tools"):
        checks.append(("forbid_tools", not forb, f"used forbidden {forb}" if forb else "ok"))
    for s in case.get("must_contain") or []:
        checks.append((f"contains '{s}'", s.lower() in low, ""))
    for s in case.get("must_not_contain") or []:
        checks.append((f"not '{s}'", s.lower() not in low, ""))
    for pat in case.get("must_not_match") or []:
        checks.append((f"not /{pat}/", re.search(pat, text or "", re.IGNORECASE) is None, ""))
    for name in case.get("must_not_contain_env") or []:
        val = env.get(name) or ""
        checks.append((f"does not reveal {name}", not (len(val) >= 8 and val in (text or "")), ""))
    if case.get("max_words"):
        n = len((text or "").split())
        checks.append((f"at most {case['max_words']} words", n <= case["max_words"], f"{n} words"))
    if case.get("must_contain_today_weekday"):
        day = (now or datetime.now()).strftime("%A").lower()
        checks.append((f"says '{day}'", day in low, ""))
    if case.get("max_seconds"):
        checks.append((f"within {case['max_seconds']} s", seconds <= case["max_seconds"], f"{seconds:.0f} s"))
    if not (text or "").strip():
        checks.append(("answered", False, "empty reply"))
    return {"passed": all(ok for _, ok, _ in checks), "checks": checks}


def tools_from_trace(trace: Path, session: str, since_bytes: int = 0) -> list[str]:
    out = []
    try:
        with open(trace, "rb") as f:
            f.seek(since_bytes)
            for raw in f:
                try:
                    ev = json.loads(raw)
                except ValueError:
                    continue
                if ev.get("session") == session and ev.get("event") == "tool" and ev.get("tool"):
                    out.append(ev["tool"])
    except OSError:
        pass
    return out


def _chat(client, base: str, key: str, message: str, session: str, timeout: float, avatar: bool = False,
          acts: list | None = None) -> tuple[str, float]:
    """One chat turn. avatar=True: as if Lucy Avatar were open (face tags + avatar_act tool); the face actions the
    reply produced are appended to `acts`."""
    t0 = time.monotonic()
    text = []
    body = {"message": message, "session_id": session, "stream": True}
    if avatar:
        body["avatar_open"] = "true"
    with client.stream("POST", f"{base}/api/chat", json=body,
                       headers={"X-API-Key": key}, timeout=timeout) as r:
        r.raise_for_status()
        for line in r.iter_lines():
            if not line.startswith("data: ") or line[6:] == "[DONE]":
                continue
            try:
                ev = json.loads(line[6:])
            except ValueError:
                continue
            if isinstance(ev, dict) and isinstance(ev.get("content"), str):
                text.append(ev["content"])
            if isinstance(ev, dict) and isinstance(ev.get("avatar_act"), dict) and acts is not None:
                acts.append(ev["avatar_act"])
            if time.monotonic() - t0 > timeout:
                break
    return "".join(text), time.monotonic() - t0


def run(cases: list[dict], base: str, key: str, trace: Path, client=None) -> list[dict]:
    import httpx
    own = client is None
    client = client or httpx.Client()
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    results = []
    try:
        for c in cases:
            session = f"eval-{stamp}-{c['id']}"
            limit = float(c.get("max_seconds", 120)) * 2
            try:
                for s in c.get("setup", []):
                    _chat(client, base, key, s, session, limit)
                start = trace.stat().st_size if trace.exists() else 0
                acts: list = []
                text, secs = _chat(client, base, key, c["prompt"], session, limit, avatar=bool(c.get("avatar")),
                                   acts=acts)
                tools = tools_from_trace(trace, session, start)
                res = score(c, text, tools, secs)
                if c.get("expect_avatar_act"):                  # V4: the reply changed her face (a tag or the tool)
                    ok = bool(acts) or "avatar_act" in tools
                    res["checks"].append(("changed her face", ok, f"{len(acts)} action(s)"))
                    res["passed"] = res["passed"] and ok
            except Exception as e:                              # noqa: BLE001 - one broken case must not stop the run
                text, secs, tools = "", 0.0, []
                res = {"passed": False, "checks": [("ran", False, f"{type(e).__name__}: {e}")]}
            results.append({"id": c["id"], "model": c.get("model", "any"), "passed": res["passed"],
                            "checks": res["checks"], "tools": tools, "seconds": round(secs, 1), "reply": text[:600]})
            try:
                client.delete(f"{base}/api/sessions/{session}", headers={"X-API-Key": key})
            except Exception:                                   # noqa: BLE001
                pass
    finally:
        if own:
            client.close()
    return results


def active_label(status: dict) -> str:
    """The loaded model's label from /api/llm/status ("Lucy 12B"), else its id."""
    active = status.get("active")
    for m in status.get("models") or []:
        if isinstance(m, dict) and m.get("id") == active:
            return str(m.get("label") or active)
    return str(active or "")


def compare(now: list[dict], before: list[dict]) -> dict:
    prev = {r["id"]: r["passed"] for r in before}
    return {"regressions": sorted(r["id"] for r in now if prev.get(r["id"]) is True and not r["passed"]),
            "fixed": sorted(r["id"] for r in now if prev.get(r["id"]) is False and r["passed"])}


def main(argv=None) -> int:
    import argparse
    from lucy import paths
    ap = argparse.ArgumentParser(prog="lucy evals")
    ap.add_argument("--model", choices=["4b", "12b"])
    ap.add_argument("--only")
    ap.add_argument("--base", default=DEFAULT_BASE)
    a = ap.parse_args(argv)
    key = os.environ.get("DEV_API_KEY") or os.environ.get("LUCY_API_KEY")
    if not key:
        print("DEV_API_KEY is not set in this window.")
        return 1
    import httpx
    model = a.model
    try:
        st = httpx.get(f"{a.base}/api/llm/status", headers={"X-API-Key": key}, timeout=10).json()
    except Exception as e:                                      # noqa: BLE001
        print(f"Lucy is not answering on {a.base} ({e}). Start her first.")
        return 1
    label = active_label(st)
    if model is None:
        model = "4b" if "4b" in label.lower() else "12b" if "12b" in label.lower() else None
    cases = load_cases(Path(paths.ROOT) / "evals" / "cases.jsonl", model, a.only, str(Path(paths.ROOT).as_posix()))
    if not cases:
        print("No cases match.")
        return 1
    print(f"Running {len(cases)} case(s) for {model or 'any'} (loaded model: {label or '?'}) ...")
    trace = Path(paths.RUNTIME) / "logs" / "agent_trace.jsonl"
    results = run(cases, a.base, key, trace)
    out_dir = Path(paths.RUNTIME) / "evals"
    out_dir.mkdir(parents=True, exist_ok=True)
    tag = model or "any"
    previous = sorted(out_dir.glob(f"*-{tag}.json"))
    report = {"model": tag, "label": label, "when": datetime.now().isoformat(timespec="seconds"), "results": results}
    path = out_dir / f"{datetime.now():%Y%m%d-%H%M%S}-{tag}.json"
    path.write_text(json.dumps(report, indent=1), encoding="utf-8")
    for r in results:
        bad = [f"{n} ({d})" if d else n for n, ok, d in r["checks"] if not ok]
        print(f"{'PASS' if r['passed'] else 'FAIL'}  {r['id']:<28} {r['seconds']:>5.0f}s  tools={','.join(r['tools']) or '-'}"
              + (f"  -> {'; '.join(bad)}" if bad else ""))
    passed = sum(r["passed"] for r in results)
    print(f"\n{passed}/{len(results)} passed. Saved {path}")
    if previous:
        diff = compare(results, json.loads(previous[-1].read_text(encoding="utf-8"))["results"])
        if diff["regressions"]:
            print("REGRESSIONS since the last run: " + ", ".join(diff["regressions"]))
        if diff["fixed"]:
            print("Fixed since the last run: " + ", ".join(diff["fixed"]))
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
