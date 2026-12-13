"""`.\\lucy.ps1 speed`: how long "Reading..." takes, and why (plan V6 phase B0, measuring only).

    .\\lucy.ps1 speed              5 short turns in one test chat, then one turn that uses a tool, on the loaded model
    .\\lucy.ps1 speed --turns 8    more turns (a longer chat shows whether the history stays cached)
    .\\lucy.ps1 speed --last 30    no test chat: the last 30 model calls of your real chats, from the trace

Lucy must be running (like evals: DEV_API_KEY in this window). Switch the model in Settings first and run it once
per model. The test chat is an "eval-" chat: throwaway memory, deleted afterwards.

For every model call it prints Lucy's prep time, llama's reading time, how much of the prompt llama reused from its
cache, WHERE the prompt changed since the call before (that part and everything after it is read again), other
model calls in between (a chat title, speech-to-text...) and the disk activity while reading. Below that: how often
llama threw its whole cache away ("forcing full prompt re-processing" in its log) and its launch flags.
Saved to runtime/logs/speed/<time>-<model>.md: paste that file to Claude.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Optional

TURNS = ["Hi Lucy! How are you today?",
         "What is 12 times 7?",
         "Tell me one fun fact about octopuses, in one sentence.",
         "Nice! Now one about cats, also one sentence.",
         "Which of the two facts was weirder? One sentence.",
         "Thanks. What day comes after Tuesday?",
         "Name three colours of the rainbow.",
         "Last one: what is the capital of Japan?"]
TOOL_TURN = "List three file names in the folder {root}/docs (use your file tool, just the names)."
REPROCESS = re.compile(r"forcing full prompt re-processing", re.I)
FLAG_WORDS = re.compile(r"(?:^|\s)(-c|--ctx-size|-b|--batch-size|-ub|--ubatch-size|-fa|--flash-attn|-ctk|-ctv|"
                        r"--cache-type-k|--cache-type-v|--swa-full|--cache-reuse|--ctx-checkpoints|-ngl|"
                        r"--n-gpu-layers|-np|--parallel|--mlock|--no-mmap|-t|--threads|--jinja|--reasoning\S*|"
                        r"--slot-save-path|--kv-unified|-kvu)(?=\s|$)(\s+(?!-)\S+)?")
LOG_WORDS = re.compile(r"n_ctx|n_batch|n_ubatch|flash_attn|type_k|type_v|swa|offloaded|n_seq_max|cache_reuse|"
                       r"checkpoint|mmap", re.I)


# ------------------------------------------------------------------------------------------- reading the trace
def speed_rows(trace: Path, session: Optional[str] = None, since_bytes: int = 0, last: Optional[int] = None) -> list:
    rows = []
    try:
        with open(trace, "rb") as f:
            f.seek(since_bytes)
            for raw in f:
                try:
                    ev = json.loads(raw)
                except ValueError:
                    continue
                if ev.get("event") == "speed" and (session is None or ev.get("session") == session):
                    rows.append(ev)
    except OSError:
        pass
    return rows[-last:] if last else rows


def _pct(a: float, b: float) -> Optional[int]:
    return round(100 * a / b) if b else None


def _disk(d: dict) -> str:
    if not d:
        return "-"
    return ", ".join(f"{n}: {v.get('read_mb', 0)} MB read, {v.get('busy_pct', 0)}% busy" for n, v in d.items())


def table(rows: list) -> list:
    out = ["| # | round | prep ms | first word ms | read | reused | reused % | llama read ms | read t/s | tools |"
           " changed since the call before | side calls | disk while reading |",
           "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for i, r in enumerate(rows, 1):
        reused, read = r.get("cache_n", 0), r.get("prompt_n", 0)
        prep = r.get("prep_ms")
        if prep is not None and r.get("marks"):
            prep = f"{prep} ({', '.join(f'{k} {v}' for k, v in r['marks'].items())})"
        changed = str(r.get("changed", "?"))
        if r.get("same_chars"):
            changed += f" after {r['same_chars']} same chars"
        if r.get("tools_changed"):
            changed += "; tool list changed"
        out.append(f"| {i} | {r.get('round', '?')} | {prep if prep is not None else '-'} | "
                   f"{r.get('first_token_ms', '-')} | {read} | {reused} | {_pct(reused, reused + read) or 0} | "
                   f"{r.get('prompt_ms', 0):.0f} | {r.get('prompt_tps', 0):.0f} | {r.get('tools_n', 0)} | {changed} | "
                   f"{', '.join(r.get('side') or []) or '-'} | {_disk(r.get('disk') or {})} |")
    return out


def summary(rows: list) -> list:
    """Plain-language findings. Follow-up calls (not the first of the run) are the ones that SHOULD be cached."""
    if not rows:
        return ["No model calls were recorded (is this Lucy new enough? the trace has no \"speed\" lines)."]
    follow = rows[1:]
    L = []
    preps = [r["prep_ms"] for r in rows if isinstance(r.get("prep_ms"), (int, float))]
    reads = [r.get("prompt_ms", 0) for r in rows]
    firsts = [r["first_token_ms"] for r in rows if isinstance(r.get("first_token_ms"), (int, float))]
    if preps:
        L.append(f"- Lucy's own prep (memory, tools, building the prompt): average {sum(preps) / len(preps):.0f} ms, "
                 f"worst {max(preps):.0f} ms.")
    L.append(f"- llama reading the prompt: average {sum(reads) / len(reads):.0f} ms, worst {max(reads):.0f} ms.")
    if firsts:
        L.append(f"- First word after the request was sent: average {sum(firsts) / len(firsts):.0f} ms.")
    if follow:
        tot_read = sum(r.get("prompt_n", 0) for r in follow)
        tot_reuse = sum(r.get("cache_n", 0) for r in follow)
        L.append(f"- Follow-up calls reused {_pct(tot_reuse, tot_read + tot_reuse) or 0}% of their prompt from the "
                 f"cache (good: 90% or more).")
        bad = [r for r in follow if r.get("prompt_n", 0) > r.get("cache_n", 0)]
        if bad:
            where: dict = {}
            for r in bad:
                k = re.sub(r"\d+", "N", str(r.get("changed", "?")).split(" (was")[0])
                where[k] = where.get(k, 0) + 1
            L.append(f"- {len(bad)} of {len(follow)} follow-up calls read more than they reused. Where the prompt "
                     "changed first: " + ", ".join(f"{k} x{n}" for k, n in sorted(where.items(), key=lambda x: -x[1])))
        tl = sum(1 for r in follow if r.get("tools_changed"))
        if tl:
            L.append(f"- The tool list changed in {tl} of {len(follow)} follow-up calls (re-read if the template puts "
                     "tools before the history).")
        sides = [s for r in follow for s in (r.get("side") or [])]
        if sides:
            L.append("- Other model calls in between (each can push the chat out of llama's cache): "
                     + ", ".join(sorted(set(sides))))
    busy = [(n, v) for r in rows for n, v in (r.get("disk") or {}).items() if v.get("read_mb", 0) >= 50]
    if busy:
        top = max(busy, key=lambda x: x[1]["read_mb"])
        L.append(f"- The disk was reading while llama read the prompt ({top[0]}: up to {top[1]['read_mb']} MB, "
                 f"{top[1]['busy_pct']}% busy): model files may be paged in from disk.")
    else:
        L.append("- The disk stayed quiet while llama read the prompt (the model is in memory).")
    return L


# ------------------------------------------------------------------------------------------- the llama log
def llama_log_report(text_since: str, whole: str) -> dict:
    """text_since: the log written during this run; whole: the log (its last start block has the launch line)."""
    starts = [m.start() for m in re.finditer(r"^==== ", whole, re.M)]
    block = whole[starts[-1]:] if starts else whole[-20000:]
    first = block.splitlines()[0] if block else ""
    flags = [m.group(0).strip() for m in FLAG_WORDS.finditer(first)]
    details = []
    for line in block.splitlines()[1:400]:
        if LOG_WORDS.search(line) and len(details) < 25:
            details.append(line.strip()[:160])
    return {"reprocess": len(REPROCESS.findall(text_since)), "flags": flags, "details": details,
            "started": first[5:24] if first.startswith("==== ") else ""}


# ------------------------------------------------------------------------------------------- the run
def _size(p: Path) -> int:
    try:
        return p.stat().st_size
    except OSError:
        return 0


def _read_from(p: Path, at: int) -> str:
    try:
        with open(p, "rb") as f:
            f.seek(at)
            return f.read().decode("utf-8", "replace")
    except OSError:
        return ""


def honesty_rows(trace: Path, last: int = 200) -> dict:
    """V7 B1 / B4 numbers from the last `last` turns of the trace: claims caught, hardware guesses caught, and how much
    she says before her first tool call (per model)."""
    out = {"turns": 0, "claims": 0, "hardware": 0, "models": {}}
    try:
        with open(trace, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 6_000_000))
            lines = f.read().decode("utf-8", "ignore").splitlines()
    except OSError:
        return out
    evs = []
    for ln in lines:
        try:
            ev = json.loads(ln)
        except ValueError:
            continue
        if ev.get("event") in ("narration", "unbacked_claim", "hardware_nudge"):
            evs.append(ev)
    every = [i for i, e in enumerate(evs) if e["event"] == "narration"]
    turns = every[-last:]
    if not turns:
        return out
    start = every[len(every) - len(turns) - 1] + 1 if len(every) > len(turns) else 0   # the events of the first turn too
    for e in evs[start:]:
        if e["event"] == "unbacked_claim":
            out["claims"] += 1
        elif e["event"] == "hardware_nudge":
            out["hardware"] += 1
    for i in turns:
        e = evs[i]
        m = out["models"].setdefault(str(e.get("model") or "?"), {"turns": 0, "words": 0, "tool_turns": 0, "before": 0})
        m["turns"] += 1
        m["words"] += int(e.get("words") or 0)
        if e.get("words_before_tool") is not None:
            m["tool_turns"] += 1
            m["before"] += int(e["words_before_tool"])
    out["turns"] = len(turns)
    return out


def honesty_lines(h: dict) -> list:
    if not h.get("turns"):
        return ["- No turns with these numbers yet (they are logged from V7 on)."]
    md = [f"- Last {h['turns']} turns: {h['claims']} claim(s) of an action without its tool result were caught, "
          f"{h['hardware']} hardware answer(s) given without measuring were sent back to measure."]
    for name, m in sorted(h["models"].items()):
        avg = round(m["words"] / max(1, m["turns"]))
        before = f", {round(m['before'] / m['tool_turns'])} words before the first tool call" if m["tool_turns"] else ""
        md.append(f"- {name}: {m['turns']} turns, {avg} words per reply on average{before} "
                  f"({m['tool_turns']} turns used tools)")
    return md


def report(label: str, rows: list, log: Optional[dict], note: str = "", honesty: Optional[dict] = None) -> list:
    md = [f"# Lucy reading speed {time.strftime('%Y-%m-%d %H:%M')}", "", f"model: {label}", ""]
    if note:
        md += [note, ""]
    md += ["## Findings", ""] + summary(rows)
    if honesty is not None:
        md += ["", "## Honesty and narration (V7 B1 / B4)", ""] + honesty_lines(honesty)
    md += ["", "## Every model call", ""] + table(rows)
    if log:
        md += ["", "## llama-server", "",
               f"- \"forcing full prompt re-processing\" during this run: {log['reprocess']} time(s)",
               f"- started {log['started'] or '?'} with: {' '.join(log['flags']) or '(no notable flags)'}", ""]
        if log["details"]:
            md += ["```"] + log["details"] + ["```"]
    return md


def main(argv=None) -> int:
    import argparse
    from lucy import paths
    from lucy import evals as E
    ap = argparse.ArgumentParser(prog="lucy speed")
    ap.add_argument("--turns", type=int, default=5)
    ap.add_argument("--no-tool", action="store_true")
    ap.add_argument("--last", type=int, help="no test chat: the last N model calls from the trace")
    ap.add_argument("--base", default=E.DEFAULT_BASE)
    a = ap.parse_args(argv)
    trace = Path(paths.RUNTIME) / "logs" / "agent_trace.jsonl"
    key = os.environ.get("DEV_API_KEY") or os.environ.get("LUCY_API_KEY")
    label, model_id = "?", None
    import httpx
    if key:
        try:
            st = httpx.get(f"{a.base}/api/llm/status", headers={"X-API-Key": key}, timeout=10).json()
            label, model_id = E.active_label(st) or "?", st.get("active")
        except Exception:                                            # noqa: BLE001
            pass
    log_path = Path(paths.RUNTIME) / "logs" / f"llama_{model_id}.log" if model_id else None
    if a.last:
        rows = speed_rows(trace, last=a.last)
        whole = _read_from(log_path, 0) if log_path else ""
        md = report(label, rows, llama_log_report("", whole) if whole else None,
                    f"From the trace: the last {len(rows)} model calls of real chats.", honesty=honesty_rows(trace))
    else:
        if not key:
            print("DEV_API_KEY is not set in this window.")
            return 1
        if model_id is None:
            print(f"Lucy is not answering on {a.base}. Start her first.")
            return 1
        session = f"eval-speed-{time.strftime('%Y%m%d-%H%M%S')}"
        t_at, l_at = _size(trace), _size(log_path) if log_path else 0
        prompts = (TURNS * 3)[:max(1, a.turns)]
        if not a.no_tool:
            prompts = prompts + [TOOL_TURN.format(root=Path(paths.ROOT).as_posix())]
        print(f"Measuring {label}: {len(prompts)} turns in one test chat ...")
        note = ""
        with httpx.Client() as client:
            try:
                for i, p in enumerate(prompts, 1):
                    _, secs = E._chat(client, a.base, key, p, session, 180)
                    print(f"  turn {i}/{len(prompts)}: {secs:.1f} s")
            except E.ApprovalNeeded as e:
                note = f"The tool turn stopped at an approval card ({e.tool}); its numbers are missing."
            except Exception as e:                                   # noqa: BLE001
                note = f"The run stopped early: {type(e).__name__}: {e}"
            finally:
                try:
                    client.delete(f"{a.base}/api/sessions/{session}", headers={"X-API-Key": key})
                except Exception:                                    # noqa: BLE001
                    pass
        time.sleep(0.5)                                              # the last trace line is written after the reply
        rows = speed_rows(trace, session, t_at)
        log = llama_log_report(_read_from(log_path, l_at), _read_from(log_path, 0)) if log_path else None
        md = report(label, rows, log, note)
    out = Path(paths.RUNTIME) / "logs" / "speed"
    out.mkdir(parents=True, exist_ok=True)
    tag = re.sub(r"[^\w.-]+", "_", label.lower()).strip("_") or "model"
    f = out / f"{time.strftime('%Y%m%d-%H%M%S')}-{tag}.md"
    f.write_text("\n".join(md) + "\n", encoding="utf-8")
    print("\n".join(md))
    print(f"\nSaved: {f}  (paste it to Claude)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
