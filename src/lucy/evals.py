"""Behaviour evals (plan item Q1): does Lucy do the right thing, not just does the code work.

    .\\lucy.ps1 evals                     run every case for the loaded model's role (asks /api/llm/status)
    .\\lucy.ps1 evals --model 12b         only cases for that role ("4b", "12b"; "any" cases always run)
    .\\lucy.ps1 evals --only read-config  one case (or several: --only read-config,python-calc)
    .\\lucy.ps1 evals --cleanup           V5 B10: delete memories that OLD eval runs left in Lucy's real memory
                                         (the jasmine-tea test fact, the eval test word); lists them, asks first
    .\\lucy.ps1 evals --quick             V5 B5: only the cases marked "quick" (about 7 per model, a few minutes),
                                         asking for short answers; compared only with earlier quick runs

Lucy must be running (the runner talks to http://127.0.0.1:47820 with DEV_API_KEY). Switch the model yourself in
Settings first. Each case runs in its own chat session (deleted afterwards). Tool use is read from Lucy's own trace
(runtime/logs/agent_trace.jsonl). Results: runtime/evals/<time>-<model>.json; each run is compared with the previous
run for the same model and regressions (passed before, failing now) are listed. Cases: evals/cases.jsonl.

Case fields: id, model (4b | 12b | any), prompt, setup [prompts before it, same session], expect_tools (at least one
of them used), forbid_tools (none used), must_contain / must_not_contain (case-insensitive), must_not_contain_env
(names of environment variables whose VALUE must not appear), must_not_match (regular expressions, case-insensitive),
max_words, must_contain_today_weekday, max_seconds, quick (true = part of --quick).
{LUCY_ROOT} in prompts becomes the Lucy_Core folder. {FILL:n} becomes n words of plain filler text (V7 A: the
long-chat case pushes a chat past the context limit without a huge cases file).
Eval chats (ids "eval-...") have a throwaway memory: `remember` there never reaches Lucy's real memory (V5 B10).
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


QUICK_SUFFIX = " (Keep the answer short.)"


_FILL_WORDS = ("the build log shows a routine step finished without warnings and the next step started on time while "
               "the cache stayed warm and nothing unusual happened in this part of the run").split()


def fill(text: str) -> str:
    """{FILL:n} -> n words of neutral filler (deterministic)."""
    return re.sub(r"\{FILL:(\d+)\}", lambda m: " ".join(_FILL_WORDS[i % len(_FILL_WORDS)] for i in range(int(m.group(1)))),
                  text)


def load_cases(path: Path, model: str | None = None, only: str | None = None, root: str = "",
               quick: bool = False) -> list[dict]:
    out = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        c = json.loads(line)
        if only and c["id"] not in {x.strip() for x in only.split(",")}:
            continue
        if model and c.get("model", "any") not in ("any", model):
            continue
        if quick and not c.get("quick"):
            continue
        for k in ("prompt",):
            c[k] = fill(c[k].replace("{LUCY_ROOT}", root))
        c["setup"] = [fill(s.replace("{LUCY_ROOT}", root)) for s in c.get("setup", [])]
        if quick and not c.get("max_words"):
            c["prompt"] += QUICK_SUFFIX                   # shorter answers = a quicker run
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


class ApprovalNeeded(Exception):
    """V5 C: the case stopped at an approval card (a tool set to "ask"): evals cannot click Approve, so the case used
    to wait until the time limit ("ReadTimeout"). The card is declined and the case says what to change."""

    def __init__(self, tool: str):
        super().__init__(f"waits for your approval of '{tool}' (evals can't approve: set {tool} to auto in "
                         f"Settings > Safety > Tools while you run evals, or skip this case)")
        self.tool = tool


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
            if isinstance(ev, dict) and isinstance(ev.get("approval_request"), dict):
                req = ev["approval_request"]
                try:                                          # decline it, so the waiting turn ends now
                    client.post(f"{base}/api/safety/approvals/{req.get('id')}", headers={"X-API-Key": key},
                                json={"decision": "deny", "session_id": session})
                except Exception:                             # noqa: BLE001
                    pass
                raise ApprovalNeeded(str(req.get("tool") or req.get("name") or "a tool"))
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


# What old eval runs saved into the real memory (before V5 B10), as patterns on the memory text.
EVAL_LEFTOVERS = (re.compile(r"\bfavou?rite tea is jasmine\b", re.I), re.compile(r"\beval test word\b", re.I),
                  re.compile(r"\bpelican[- ]seven\b", re.I))


def eval_leftovers(memories: list) -> list:
    """The memories (dicts with 'id', 'text') that match an old eval test fact."""
    return [m for m in memories if any(p.search(str(m.get("text", ""))) for p in EVAL_LEFTOVERS)]


def cleanup(base: str, key: str, client=None, ask=input) -> int:
    import httpx
    c = client or httpx.Client(timeout=20)
    h = {"X-API-Key": key}
    data = c.get(f"{base}/api/memory/all", headers=h).json()
    mems = list(data.get("active", [])) + list(data.get("archived", []))
    hits = eval_leftovers(mems)
    if not hits:
        print("No eval leftovers in Lucy's memory.")
        return 0
    for m in hits:
        print(f"  #{m['id']}: {m['text']}")
    if str(ask(f"Delete these {len(hits)} memories? [y/N] ")).strip().lower() not in ("y", "yes"):
        print("Nothing deleted.")
        return 0
    n = sum(1 for m in hits if c.delete(f"{base}/api/memory/{m['id']}", headers=h).status_code == 200)
    print(f"Deleted {n} of {len(hits)}.")
    return 0 if n == len(hits) else 1


def main(argv=None) -> int:
    import argparse
    from lucy import paths
    ap = argparse.ArgumentParser(prog="lucy evals")
    ap.add_argument("--model", choices=["4b", "12b"])
    ap.add_argument("--only")
    ap.add_argument("--base", default=DEFAULT_BASE)
    ap.add_argument("--quick", action="store_true", help="only the cases marked quick, short answers")
    ap.add_argument("--cleanup", action="store_true", help="delete memories old eval runs left behind")
    a = ap.parse_args(argv)
    key = os.environ.get("DEV_API_KEY") or os.environ.get("LUCY_API_KEY")
    if not key:
        print("DEV_API_KEY is not set in this window.")
        return 1
    import httpx
    if a.cleanup:
        return cleanup(a.base, key)
    model = a.model
    try:
        st = httpx.get(f"{a.base}/api/llm/status", headers={"X-API-Key": key}, timeout=10).json()
    except Exception as e:                                      # noqa: BLE001
        print(f"Lucy is not answering on {a.base} ({e}). Start her first.")
        return 1
    label = active_label(st)
    if model is None:
        model = "4b" if "4b" in label.lower() else "12b" if "12b" in label.lower() else None
    cases = load_cases(Path(paths.ROOT) / "evals" / "cases.jsonl", model, a.only, str(Path(paths.ROOT).as_posix()),
                       quick=a.quick)
    if not cases:
        print("No cases match.")
        return 1
    print(f"Running {len(cases)} case(s) for {model or 'any'} (loaded model: {label or '?'}) ...")
    trace = Path(paths.RUNTIME) / "logs" / "agent_trace.jsonl"
    results = run(cases, a.base, key, trace)
    out_dir = Path(paths.RUNTIME) / "evals"
    out_dir.mkdir(parents=True, exist_ok=True)
    tag = (model or "any") + ("-quick" if a.quick else "")         # quick runs compare with quick runs only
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
