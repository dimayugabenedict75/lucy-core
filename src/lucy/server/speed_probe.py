"""Reading speed, measured (plan V6 phase B0). No fixes here: only numbers.

"Reading..." in the chat is two things one after the other:
  1. Lucy's own prep: waking the model, recalling memories (embeddings), choosing tools, building the prompt;
  2. llama-server reading the prompt (prompt processing) before the first word.
llama-server only re-reads the part of the prompt that changed since its last request, counted from the START. So
for every model call this records:

  prep_ms        message arrived -> request sent (Lucy's part; first round of a turn only)
  first_token_ms request sent -> first word / tool call / reasoning (llama's part, as Lucy sees it)
  prompt_n       prompt tokens llama had to read   (timings.prompt_n)
  cache_n        prompt tokens llama reused         (timings.cache_n)
  prompt_ms      llama's own reading time           (timings.prompt_ms)
  changed        WHERE this prompt first differs from the previous one sent to the same model: "tools", or
                 "msg 7 (system)" with how many characters before it were the same. That is what forced the re-read.
  disk           per disk: MB read / written and how busy it was while llama was reading (the model files may be
                 paged in from disk; the user may move them from the SSD to the NVMe)

Each call becomes one line {"event": "speed", ...} in runtime/logs/agent_trace.jsonl. `.\\lucy.ps1 speed` drives a
short test chat and prints the table (lucy/speed_report.py).
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
from typing import Optional

_lock = threading.Lock()
_arrivals: dict = {}           # session -> {"t0": monotonic, "marks": {name: ms}}
_last: dict = {}               # model -> the previous request's segments (to find what changed)
_side: list = []               # other model calls since the last chat call (title, stt, proactive, ...)
SNIPPET = 40


# --------------------------------------------------------------------------------------- Lucy's prep (per turn)
def clock() -> float:
    """time.monotonic(), for the callers' first timestamp."""
    return time.monotonic()


def turn_started(session_id: Optional[str], t0: Optional[float] = None) -> None:
    """The chat endpoint got a message. t0: time.monotonic() taken first thing (the session id is only known after
    the body is read)."""
    with _lock:
        _arrivals[str(session_id)] = {"t0": time.monotonic() if t0 is None else t0, "marks": {}}
        if len(_arrivals) > 200:                                   # never grows without bound
            for k in list(_arrivals)[:100]:
                _arrivals.pop(k, None)


def mark(session_id: Optional[str], name: str) -> None:
    """A step of the prep finished (e.g. "wake", "built"): ms since the message arrived."""
    with _lock:
        a = _arrivals.get(str(session_id))
        if a is not None:
            a["marks"][name] = round((time.monotonic() - a["t0"]) * 1000)


def take_prep(session_id: Optional[str]) -> Optional[dict]:
    """{"prep_ms": .., "marks": {..}} for the turn's FIRST model call (then forgotten), else None."""
    with _lock:
        a = _arrivals.pop(str(session_id), None)
    if not a:
        return None
    return {"prep_ms": round((time.monotonic() - a["t0"]) * 1000), "marks": a["marks"]}


def side_call(kind: str) -> None:
    """Another request used the chat model (a chat title, speech-to-text, a proactive message, an image
    description...). llama-server keeps ONE cached prompt per slot, so such a call can push the chat out of the
    cache: the next chat call lists it ("side": ["title"])."""
    with _lock:
        _side.append(str(kind)[:24])
        del _side[:-20]


# --------------------------------------------------------------------------------------- what changed in the prompt
def _text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):                                 # multimodal: text parts + a stand-in per image
        out = []
        for part in content:
            if isinstance(part, dict) and part.get("type") == "text":
                out.append(str(part.get("text", "")))
            elif isinstance(part, dict):
                raw = json.dumps(part, sort_keys=True).encode()
                out.append("[image " + hashlib.sha1(raw).hexdigest()[:10] + "]")
        return "\n".join(out)
    return "" if content is None else json.dumps(content, sort_keys=True)


def segments(messages: list, tools: Optional[list]) -> list:
    """The request as labelled pieces in a template-independent way: the tool list, then each message (role,
    content and any tool calls). Labels: "tools", "msg 3 (user)"."""
    segs = [("tools", json.dumps(tools or [], ensure_ascii=False))]
    for i, m in enumerate(messages or []):
        m = m if isinstance(m, dict) else {}
        body = _text(m.get("content"))
        if m.get("tool_calls"):
            body += "\n" + json.dumps(m["tool_calls"], ensure_ascii=False, sort_keys=True)
        segs.append((f"msg {i} ({m.get('role', '?')})", body))
    return segs


def first_change(prev: Optional[list], cur: list) -> dict:
    """Where `cur` stops matching `prev`, ignoring the tool list (reported apart: its place in the prompt depends on
    the chat template). {"changed": label | "nothing" | "first request", "same_chars": n, "tools_changed": bool,
    "old": snippet, "new": snippet, "messages": n}."""
    out = {"messages": len(cur) - 1}
    if prev is None:
        return {**out, "changed": "first request", "same_chars": 0, "tools_changed": None}
    out["tools_changed"] = prev[0][1] != cur[0][1]
    same = 0
    for (pl, pt), (cl, ct) in zip(prev[1:], cur[1:]):
        if pl == cl and pt == ct:
            same += len(ct)
            continue
        k = 0
        while k < min(len(pt), len(ct)) and pt[k] == ct[k]:
            k += 1
        was = pl.split("(", 1)[-1].rstrip(")")                       # the role it had at this place
        return {**out, "changed": cl if pl == cl else f"{cl} (was {was})", "same_chars": same + k,
                "old": _snip(pt, k), "new": _snip(ct, k)}
    if len(cur) > len(prev):
        return {**out, "changed": "added at the end", "same_chars": same}
    if len(cur) < len(prev):
        return {**out, "changed": f"{len(prev) - len(cur)} message(s) dropped at the end", "same_chars": same}
    return {**out, "changed": "nothing", "same_chars": same}


def _snip(text: str, at: int) -> str:
    s = text[max(0, at - 8):at + SNIPPET].replace("\n", " ")
    try:
        from lucy.secret_scan import mask                         # a key in a prompt never lands in the trace
        s = mask(s)
    except Exception:                                             # noqa: BLE001
        pass
    return s


# --------------------------------------------------------------------------------------- the disk while reading
def disk_snapshot():
    try:
        import psutil
        return time.monotonic(), psutil.disk_io_counters(perdisk=True) or {}
    except Exception:                                             # noqa: BLE001 - no psutil / no permission
        return time.monotonic(), {}


def disk_delta(before, after, min_mb: float = 0.5) -> dict:
    """Per disk with real activity: {"PhysicalDrive1": {"read_mb": .., "write_mb": .., "busy_pct": ..}}.
    busy_pct = the disk's read + write time over the wall time (can pass 100 with parallel requests)."""
    (t0, a), (t1, b) = before, after
    wall_ms = max(1.0, (t1 - t0) * 1000)
    out = {}
    for name, x in b.items():
        y = a.get(name)
        if y is None:
            continue
        rd = (x.read_bytes - y.read_bytes) / 1e6
        wr = (x.write_bytes - y.write_bytes) / 1e6
        busy = (getattr(x, "read_time", 0) - getattr(y, "read_time", 0)
                + getattr(x, "write_time", 0) - getattr(y, "write_time", 0)) / wall_ms * 100
        if rd >= min_mb or wr >= min_mb or busy >= 20:
            out[name] = {"read_mb": round(rd, 1), "write_mb": round(wr, 1), "busy_pct": round(busy)}
    return out


# --------------------------------------------------------------------------------------- one model call
class Call:
    """One request to llama-server, from send to the end of the stream."""

    def __init__(self, model: str, messages: list, tools: Optional[list], session_id: Optional[str] = None,
                 round_no: int = 0):
        self.model, self.round = str(model or "?"), round_no
        segs = segments(messages, tools)
        with _lock:
            prev = _last.get(self.model)
            _last[self.model] = segs
            self.side = list(_side)
            _side.clear()
        self.change = first_change(prev, segs)
        self.prep = take_prep(session_id) if round_no <= 1 else None
        self.tools_n = len(tools or [])
        self.t_send = time.monotonic()
        self.t_first: Optional[float] = None
        self.timings: dict = {}
        self._disk0 = disk_snapshot()
        self._disk1 = None

    def first_token(self) -> None:
        if self.t_first is None:
            self.t_first = time.monotonic()
            self._disk1 = disk_snapshot()                         # the reading part ends here

    def got_timings(self, timings) -> None:
        if isinstance(timings, dict):
            self.timings = timings

    def result(self) -> dict:
        t = self.timings

        def num(k):
            try:
                return round(float(t.get(k) or 0), 1)
            except (TypeError, ValueError):
                return 0.0
        row = {"event": "speed", "model": self.model, "round": self.round, "tools_n": self.tools_n,
               "first_token_ms": round((self.t_first - self.t_send) * 1000) if self.t_first else None,
               "prompt_n": int(num("prompt_n")), "cache_n": int(num("cache_n")), "prompt_ms": num("prompt_ms"),
               "prompt_tps": num("prompt_per_second"), "gen_n": int(num("predicted_n")),
               "gen_tps": num("predicted_per_second"), "side": self.side, **self.change}
        if self.prep:
            row.update(self.prep)
        row["disk"] = disk_delta(self._disk0, self._disk1 or disk_snapshot())
        return row


def reset() -> None:
    """Tests: forget every earlier request and turn."""
    with _lock:
        _arrivals.clear()
        _last.clear()
        _side.clear()
