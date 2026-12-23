"""`.\\lucy.ps1 moe probe`: ask the running MoE server the same small question in a few ways and say which way answers.

Why: with Reasoning OFF the MoE gave no answer in the chat. That can have three different causes, and each has a different fix:
  1. the model keeps starting a "thought" and Lucy's launch flag `--reasoning-budget 0` forces it closed again, forever (the same pattern the 12B showed in the
     speech test: `<|channel>thought<channel|>` repeated). Fix: launch with `--reasoning off` only (`moe on --off-mode flag-only`).
  2. the chat template only switches thinking off per request (`chat_template_kwargs: {"enable_thinking": false}`). Fix: `moe on --off-mode template`.
  3. nothing is wrong with thinking: the first word is just slow because the model reads Lucy's long prompt at the speed of experts-in-RAM. Fix: more experts on the GPU,
     a smaller prompt, a smaller `-ub`; not a flag.
The probe sends one request per variant to the server on port 47821 (it must be loaded: say hello to Lucy first), measures time, tokens and speeds, recognises the
failure patterns and prints a plain verdict. It changes nothing.

Everything that decides is a pure function (classify, verdict), tested with a fake server in tests/test_moe_probe.py; what could not be tested here is the real MoE.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.error
import urllib.request
from typing import Any, Callable, Optional

DEFAULT_PORT = 47821
SYSTEM = "You are Lucy, a friendly companion. Answer briefly."
QUESTION = "hello, introduce yourself in one sentence"
_MARKER = re.compile(r"<\|?channel\|?>|<\|?think\|?>|</?think>|<\|?turn\|?>", re.I)
_CHANNEL = re.compile(r"<\|?channel\|?>", re.I)


# ------------------------------------------------------------------------------------------ http (replaceable in tests)
def http_get(url: str, timeout: float) -> dict[str, Any]:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return {"ok": True, "status": r.status, "json": json.loads(r.read().decode("utf-8", "replace") or "null"), "error": ""}
    except urllib.error.HTTPError as e:
        return {"ok": False, "status": e.code, "json": None, "error": f"HTTP {e.code}"}
    except Exception as e:                                                     # noqa: BLE001: a refused connection, a timeout, bad JSON
        return {"ok": False, "status": 0, "json": None, "error": f"{type(e).__name__}: {e}"}


def http_post(url: str, body: dict, timeout: float) -> dict[str, Any]:
    t0 = time.time()
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8", "replace") or "null")
            return {"ok": True, "status": r.status, "json": data, "error": "", "seconds": time.time() - t0}
    except urllib.error.HTTPError as e:
        return {"ok": False, "status": e.code, "json": None, "error": f"HTTP {e.code}: {e.read()[:200].decode('utf-8', 'replace')}", "seconds": time.time() - t0}
    except Exception as e:                                                     # noqa: BLE001
        return {"ok": False, "status": 0, "json": None, "error": f"{type(e).__name__}: {e}", "seconds": time.time() - t0}


# ------------------------------------------------------------------------------------------ pure helpers
def summarize_template(text: Any) -> dict[str, Any]:
    t = text if isinstance(text, str) else ""
    return {"present": bool(t), "chars": len(t), "enable_thinking": "enable_thinking" in t, "think_token": bool(re.search(r"<\|?think\|?>", t)),
            "channel_tokens": bool(_CHANNEL.search(t)), "thought_word": "thought" in t.lower()}


def parse_result(post: dict[str, Any]) -> dict[str, Any]:
    """One request's answer reduced to what matters."""
    if not post.get("ok") or not isinstance(post.get("json"), dict):
        return {"error": post.get("error") or "no answer", "seconds": round(float(post.get("seconds") or 0), 1)}
    j = post["json"]
    try:
        choice = j["choices"][0]
        msg = choice.get("message") or {}
    except (KeyError, IndexError, TypeError, AttributeError):
        return {"error": "the server's answer had no choices", "seconds": round(float(post.get("seconds") or 0), 1)}
    content = msg.get("content")
    if isinstance(content, list):
        content = " ".join(p.get("text", "") for p in content if isinstance(p, dict))
    tm = j.get("timings") if isinstance(j.get("timings"), dict) else {}
    usage = j.get("usage") if isinstance(j.get("usage"), dict) else {}
    return {"error": "", "seconds": round(float(post.get("seconds") or 0), 1), "finish": choice.get("finish_reason") or "",
            "content": content if isinstance(content, str) else "", "reasoning": msg.get("reasoning_content") if isinstance(msg.get("reasoning_content"), str) else "",
            "completion_tokens": int(usage.get("completion_tokens") or tm.get("predicted_n") or 0), "prompt_tokens": int(usage.get("prompt_tokens") or tm.get("prompt_n") or 0),
            "gen_tps": round(float(tm.get("predicted_per_second") or 0), 1), "prompt_tps": round(float(tm.get("prompt_per_second") or 0), 1)}


def classify(r: dict[str, Any]) -> str:
    """ok | marker-loop | empty | only-thinking | thinks-first | error"""
    if r.get("error"):
        return "error"
    content, reasoning = r.get("content") or "", r.get("reasoning") or ""
    stripped = _MARKER.sub("", content)
    words = re.sub(r"thought", "", stripped, flags=re.I).strip()               # no word boundary: stripped markers glue the word together ("thoughtthought")
    if len(_CHANNEL.findall(content)) >= 4 and len(words) < 20:
        return "marker-loop"
    if not words:
        return "only-thinking" if (reasoning.strip() and r.get("finish") == "length") else "empty"
    if len(reasoning) > 3 * max(len(content), 40):
        return "thinks-first"
    return "ok"


def prompt_text(tokens: int) -> str:
    return ("The quick brown fox jumps over the lazy dog. " * (max(1, tokens) // 9 + 1))[: max(1, tokens) * 4]


def verdict(variants: dict[str, str], speed_tps: float, reasoning_state: Optional[bool], lucy_prompt_tokens: int = 8000) -> dict[str, Any]:
    """{"lines": [plain sentences], "recommend": None | "template" | "flag-only"}. `variants` maps A/B/C to a classify() result."""
    a, b = variants.get("A", "error"), variants.get("B", "error")
    bad = {"marker-loop", "empty", "only-thinking"}
    lines: list[str] = []
    rec: Optional[str] = None
    if a == "error" and b == "error":
        return {"lines": ["The server did not answer the questions at all (see the errors above). Is the model loaded? Say hello to Lucy first, then run the probe again."], "recommend": None}
    state = {True: "ON", False: "OFF", None: "unknown"}[reasoning_state]
    lines.append(f"Reasoning in Lucy's Settings is {state}. (A) is the request as Lucy sends it; (B) adds the template switch that turns thinking off for one request.")
    if a == "ok" and b == "ok":
        lines.append("Both ways answer at the server. A missing answer in the chat is then not a thinking-flag problem.")
    elif a in bad and b == "ok":
        rec = "template"
        lines.append(f"(A) fails ({a}) but (B) answers: this model only turns thinking off through the template. Use: moe on --off-mode template, restart Lucy Core.")
    elif a == "ok" and b in bad:
        lines.append(f"(A) answers; (B) fails ({b}). Keep the current setup: the template switch does not help this model.")
    elif a in bad and b in bad:
        if "marker-loop" in (a, b):
            rec = "flag-only"
            lines.append("Both loop on thought markers: the typical sign of the forced thinking budget (`--reasoning-budget 0`) fighting a model that wants to think. "
                         "Use: moe on --off-mode flag-only, restart Lucy Core, run the probe again.")
        else:
            lines.append(f"Neither way gets an answer ({a} / {b}). The model spends its tokens thinking. Try a cap instead of off: moe on --on-budget 512 and Reasoning ON; "
                         "or ask the model's author for a non-thinking chat template.")
    elif "thinks-first" in (a, b):
        lines.append("The model answers but only after long thinking even where it should not. If Reasoning is OFF, the launch flag is not taking effect on this model's template: try moe on --off-mode template.")
        if a == "thinks-first" and b == "ok" and reasoning_state is False:
            rec = "template"
    if speed_tps and speed_tps < 600:
        t8, t16 = lucy_prompt_tokens / speed_tps, 2 * lucy_prompt_tokens / speed_tps
        lines.append(f"Reading speed is {speed_tps:.0f} tokens/s: a {lucy_prompt_tokens:,}-token prompt takes about {t8:.0f} s before the first word, {2 * lucy_prompt_tokens:,} tokens about {t16:.0f} s. "
                     "That, not thinking, is what 'Reading...' in the chat is waiting for. Lower --n-cpu-moe (more experts on the GPU) reads faster; so does a smaller prompt.")
    elif speed_tps:
        lines.append(f"Reading speed is {speed_tps:.0f} tokens/s: fast enough that reading Lucy's prompt is not the delay.")
    return {"lines": lines, "recommend": rec}


# ------------------------------------------------------------------------------------------ the probe
def run_probe(port: int = DEFAULT_PORT, *, timeout: float = 180.0, prompt_tokens: int = 4000, extras: Optional[dict] = None,
              get: Callable = http_get, post: Callable = http_post) -> dict[str, Any]:
    base = f"http://127.0.0.1:{port}"
    extras = dict(extras or {"cache_prompt": True})
    health = get(base + "/health", 5.0)
    if not health["ok"]:
        return {"up": False, "error": health["error"], "port": port}
    props = get(base + "/props", 10.0)
    tpl = summarize_template((props.get("json") or {}).get("chat_template") if isinstance(props.get("json"), dict) else "")
    msgs = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": QUESTION}]

    def ask(extra: dict, max_tokens: int, messages=None):
        body = {"messages": messages or msgs, "max_tokens": max_tokens, "temperature": 0.7, "stream": False, **extras, **extra}
        return parse_result(post(base + "/v1/chat/completions", body, timeout))
    res = {
        "A": ask({}, 200),
        "B": ask({"chat_template_kwargs": {"enable_thinking": False}}, 200),
        "C": ask({"chat_template_kwargs": {"enable_thinking": True}}, 300),
    }
    speed = ask({"cache_prompt": False}, 1, [{"role": "user", "content": prompt_text(prompt_tokens)}])
    return {"up": True, "port": port, "template": tpl, "results": res, "classes": {k: classify(v) for k, v in res.items()}, "speed": speed,
            "speed_tps": speed.get("prompt_tps") or 0.0}


def _line(label: str, name: str, r: dict[str, Any], cls: str) -> str:
    if cls == "error":
        return f"  {label} {name}: ERROR {r.get('error')} ({r.get('seconds')} s)"
    text = (r.get("content") or "").replace("\n", " ").strip()
    text = (text[:90] + "...") if len(text) > 90 else text
    return (f"  {label} {name}: {cls.upper():<13} {r.get('seconds')} s, {r.get('completion_tokens')} tokens ({r.get('gen_tps')} tokens/s), "
            f"thinking text {len(r.get('reasoning') or '')} chars, finish={r.get('finish')}\n        said: {text or '(nothing)'}")


def render(report: dict[str, Any], reasoning_state: Optional[bool], lucy_prompt_tokens: int = 8000) -> tuple[str, dict[str, Any]]:
    if not report.get("up"):
        return (f"No model answers on port {report['port']} ({report.get('error')}). Start Lucy Core, choose the MoE in Settings > Core > Model, "
                "say hello and wait for the answer, then run the probe again.\n"), {"lines": [], "recommend": None}
    t = report["template"]
    out = ["MoE probe", f"  chat template: {'found' if t['present'] else 'NOT reported'}; enable_thinking in it: {t['enable_thinking']}; <think> token: {t['think_token']}; "
           f"channel/thought markers: {t['channel_tokens'] or t['thought_word']}"]
    out.append(_line("A", "as Lucy sends it           ", report["results"]["A"], report["classes"]["A"]))
    out.append(_line("B", "template: thinking off     ", report["results"]["B"], report["classes"]["B"]))
    out.append(_line("C", "template: thinking on (info)", report["results"]["C"], report["classes"]["C"]))
    sp = report["speed"]
    out.append(f"  reading speed: {report['speed_tps']} tokens/s on a {sp.get('prompt_tokens')}-token prompt ({sp.get('seconds')} s)" if not sp.get("error")
               else f"  reading speed: ERROR {sp['error']}")
    v = verdict(report["classes"], float(report["speed_tps"] or 0), reasoning_state, lucy_prompt_tokens)
    out.append("Verdict:")
    out += [f"  - {x}" for x in v["lines"]]
    if v["recommend"]:
        out.append(f"Suggested: .\\lucy.ps1 moe on --off-mode {v['recommend']}   (then restart Lucy Core and run this probe again)")
    return "\n".join(out) + "\n", v


def main(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser(prog="lucy moe probe", description="Ask the running MoE server in a few ways and say which setup answers (changes nothing).")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--timeout", type=float, default=180.0, help="seconds to wait for each answer")
    ap.add_argument("--prompt-tokens", type=int, default=4000, help="size of the reading-speed test")
    ap.add_argument("--lucy-prompt-tokens", type=int, default=8000, help="the prompt_n of a real Lucy turn (Settings > Overview > Health) for the reading-time estimate")
    ns = ap.parse_args(argv or [])
    extras: dict[str, Any] = {"cache_prompt": True}
    state: Optional[bool] = None
    try:                                                                       # the same extras Lucy adds to every request, and her Reasoning setting
        from lucy.server import llm_manager
        extras = llm_manager.llm.request_extras()
        state = bool(llm_manager.llm.reasoning)
    except Exception:                                                          # noqa: BLE001: the probe also works without Lucy's modules
        pass
    rep = run_probe(ns.port, timeout=ns.timeout, prompt_tokens=ns.prompt_tokens, extras=extras)
    text, _ = render(rep, state, ns.lucy_prompt_tokens)
    sys.stdout.write(text)
    return 0 if rep.get("up") else 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
