"""Voice benchmark (plan V5 A1): how fast and how smoothly lucy_audio speaks on THIS PC, with numbers.

    .\\lucy.ps1 voice-bench            full run (~8-12 min): every stream setting, short / medium / 60 s texts,
                                      a whole-reply simulation, the chat model busy vs idle, an engine time breakdown
    .\\lucy.ps1 voice-bench --quick    ~3 min: fewer settings, no 60 s story
    .\\lucy.ps1 voice-bench --attach   use the voice server that is already running (no restarts, no breakdown)
    .\\lucy.ps1 voice-bench --stt      speech-to-text round trip: Lucy speaks known sentences, each engine (the chat
                                      model's ears, the dedicated ASR server if runtime/data/asr.json is set up)
                                      writes them down; time per sentence + word error rate (V5 A6)

Turn voice mode OFF first (the bench starts its own lucy_audio on the voice port and stops it at the end).
Report: runtime/logs/tts_bench/<time>.json + .md (the .md is what to paste to Claude), compared with the last run.

What is measured per stream (one /v1/audio/speech SSE request):
  ttfb_ms      request sent -> first sound arrives
  first_ms     how much audio the first event carries (a tiny first event = a chop right after the start)
  rtf          seconds of work per second of audio (above 1 = it cannot keep up, below 1 = spare time)
  underruns    a simulated player (pre-buffer P, the same rule as the page) runs dry: one count = one stutter
  join_snr_db  how clean the joins between events are vs. the same speech decoded in one go (higher = cleaner;
               only when the GPU gives identical codes for the same seed, else n/a)
No FastAPI or httpx here: plain http.client, so the analysis runs anywhere (tests/test_voice_bench.py).
"""
from __future__ import annotations

import base64
import http.client
import json
import math
import os
import statistics
import struct
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Optional

RATE = 24000                      # Cielvox output: 24 kHz mono s16LE
FRAME_MS = 80.0                   # one codec frame = 1920 samples = 80 ms
PREBUFFERS_MS = (300, 500, 800, 1200)

# Text set: fixed so runs compare. The story is ~60 s of speech.
TEXTS = {
    "short": "Sure, I can do that for you.",
    "medium": ("I looked through the folder you mentioned. There are three drafts of the report, and the newest one "
               "is from Tuesday. It still has the old numbers in the second table, so I would start from that one "
               "and fix the totals first."),
    "story": ("Once upon a time, in a village between two quiet hills, there lived a girl who collected lost things. "
              "She found buttons in the grass, keys in the river, and letters that the wind had stolen from open "
              "windows. Every evening she sat by the fire and tried to imagine who had lost them. One night she found "
              "a small silver bell that rang by itself, very softly, even when nobody touched it. She followed the "
              "sound out of the village, across the old bridge, and into the forest, where the trees were so tall that "
              "the stars looked like sparks caught in their branches. At the end of the path stood a tiny house with a "
              "blue door. An old man opened it before she could knock. He smiled, held out his hand, and said that he "
              "had been waiting for his bell for forty years. In return he gave her a map of every place where lost "
              "things gather, and from that day on, nobody in the village ever lost anything for long."),
}

# Stream settings to compare: (label, frames_per_event, lookahead). None = the engine's built-in default, which is
# 16 / 12 in session.cpp (NOT the 8 / 8 the model spec advertises: the spec defaults are never applied).
SETTINGS_FULL = [("engine-default", None, None), ("8/8", 8, 8), ("8/2", 8, 2), ("16/4", 16, 4), ("16/2", 16, 2),
                 ("24/2", 24, 2), ("32/2", 32, 2), ("16/0", 16, 0)]
SETTINGS_QUICK = [("engine-default", None, None), ("16/4", 16, 4), ("16/2", 16, 2), ("32/2", 32, 2)]
# V6 C0: the setting the cielvox author runs himself (fixed chunks of 6 frames, lookahead 12), measured next to Lucy's,
# idle AND while the chat model writes (where the user hears her first word cut off).
XENNA = ("6/12 (Xenna)", 6, 12)
SETTINGS_FULL.append(XENNA)
SETTINGS_QUICK.append(XENNA)
# (label, frames_per_event, lookahead[, first event frames])


def lucy_setting() -> tuple:
    """The setting Lucy sends with every piece (speech_pipeline.TTS_*), as a bench row label + numbers
    (label, frames_per_event, lookahead, first_frames)."""
    from lucy.server.speech_pipeline import TTS_FIRST_FRAMES, TTS_FRAMES_PER_EVENT, TTS_LOOKAHEAD
    label = f"{TTS_FRAMES_PER_EVENT}/{TTS_LOOKAHEAD}" + (f"+{TTS_FIRST_FRAMES}" if TTS_FIRST_FRAMES else "")
    return (label, TTS_FRAMES_PER_EVENT, TTS_LOOKAHEAD, TTS_FIRST_FRAMES)


# The C++ speed-ups of V5 A2 can be switched off with these (lucy_audio reads them at start); the bench measures the
# same text with them off and on, so the gain is proven in one run.
SPEEDUPS_OFF = {"LUCY_AUDIO_PROJECTION_CACHE": "0", "LUCY_AUDIO_DECODER_GRAPH_CACHE": "0", "LUCY_AUDIO_RELEASE_GRAPHS": "1",
                "LUCY_AUDIO_DEPTH_SINGLE": "0", "LUCY_AUDIO_GPU_PRIORITY": "normal"}
# The variants compared at the end of a full run (each idle AND with the chat model writing): everything off,
# everything on but normal GPU priority, everything on (= what Lucy runs: high GPU priority).
SPEEDUP_VARIANTS = (("off", SPEEDUPS_OFF), ("on, normal GPU priority", {"LUCY_AUDIO_GPU_PRIORITY": "normal"}),
                    ("on", {}))


# ---------------------------------------------------------------------------------------------------------------
# pure analysis (tested)
# ---------------------------------------------------------------------------------------------------------------
@dataclass
class Stream:
    """One TTS request as seen by the client: when each audio event arrived and how long it plays."""
    label: str = ""
    text_chars: int = 0
    t_request: float = 0.0
    arrivals: list = field(default_factory=list)      # seconds since t_request
    samples: list = field(default_factory=list)       # samples per event
    t_end: float = 0.0                                # done event, seconds since t_request
    pcm: bytes = b""
    error: str = ""

    @property
    def audio_s(self) -> float:
        return sum(self.samples) / RATE


def simulate_playback(arrivals: list, durations: list, prebuffer_s: float, resume_s: Optional[float] = None) -> dict:
    """A player like the page's: starts `prebuffer_s` after the first chunk; chunks play back to back; when a chunk
    arrives after the queue ran dry, that is one underrun (a stutter) and playback restarts `resume_s` later.
    arrivals / durations in seconds. Returns underruns, total silent seconds inside the speech, and the start delay."""
    resume_s = prebuffer_s if resume_s is None else resume_s
    if not arrivals:
        return {"underruns": 0, "stall_s": 0.0, "start_s": None}
    play_end = arrivals[0] + prebuffer_s          # when the queued audio runs out
    start = play_end
    underruns, stall = 0, 0.0
    first = True
    for t, d in zip(arrivals, durations):
        if first:
            play_end += d
            first = False
            continue
        if t > play_end:                          # ran dry before this chunk came
            underruns += 1
            restart = t + resume_s
            stall += restart - play_end
            play_end = restart + d
        else:
            play_end += d
    return {"underruns": underruns, "stall_s": round(stall, 3), "start_s": round(start, 3)}


def summarize(s: Stream) -> dict:
    """The numbers of one stream (see the module doc)."""
    if s.error or not s.arrivals:
        return {"label": s.label, "error": s.error or "no audio"}
    durs = [n / RATE for n in s.samples]
    gaps = [b - a for a, b in zip(s.arrivals, s.arrivals[1:])]
    gen_s = (s.t_end or s.arrivals[-1]) - s.arrivals[0]
    after_first = sum(durs[1:])
    out = {
        "label": s.label, "chars": s.text_chars, "events": len(s.arrivals),
        "audio_s": round(sum(durs), 2),
        "ttfb_ms": round(s.arrivals[0] * 1000),
        "first_ms": round(durs[0] * 1000),
        "second_gap_ms": round(gaps[0] * 1000) if gaps else None,
        "max_gap_ms": round(max(gaps) * 1000) if gaps else None,
        "event_ms": round(statistics.median(durs) * 1000),
        "rtf": round(gen_s / after_first, 3) if after_first > 0 else None,     # steady speed after the first sound
        "rtf_total": round((s.t_end or s.arrivals[-1]) / max(sum(durs), 1e-6), 3),
    }
    for p in PREBUFFERS_MS:
        out[f"underruns@{p}"] = simulate_playback(s.arrivals, durs, p / 1000)["underruns"]
    return out


def min_safe_prebuffer(arrivals: list, durations: list, step_ms: int = 50, cap_ms: int = 4000) -> Optional[int]:
    """Smallest pre-buffer (ms, in `step_ms` steps) with zero underruns, or None above `cap_ms`."""
    for p in range(0, cap_ms + 1, step_ms):
        if simulate_playback(arrivals, durations, p / 1000)["underruns"] == 0:
            return p
    return None


def pcm_to_floats(pcm: bytes) -> list:
    n = len(pcm) // 2
    return [v / 32768.0 for v in struct.unpack(f"<{n}h", pcm[:n * 2])]


def join_snr_db(stream_pcm: bytes, ref_pcm: bytes, boundaries: list, window: int = 960) -> Optional[float]:
    """Signal-to-error ratio (dB) of the streamed audio vs. the one-go reference, measured only around the event
    boundaries (+-window samples), where streaming artifacts live. None when the two are not the same speech (GPU
    gave different codes: lengths differ by > 2 % or the overall correlation is low)."""
    a, b = pcm_to_floats(stream_pcm), pcm_to_floats(ref_pcm)
    if not a or not b or abs(len(a) - len(b)) > 0.02 * max(len(a), len(b)):
        return None
    n = min(len(a), len(b))
    dot = sum(a[i] * b[i] for i in range(0, n, 7))
    ea = sum(a[i] * a[i] for i in range(0, n, 7))
    eb = sum(b[i] * b[i] for i in range(0, n, 7))
    if ea <= 0 or eb <= 0 or dot / math.sqrt(ea * eb) < 0.9:
        return None
    sig = err = 0.0
    for bd in boundaries:
        for i in range(max(0, bd - window), min(n, bd + window)):
            sig += b[i] * b[i]
            d = a[i] - b[i]
            err += d * d
    if sig <= 0:
        return None
    return round(99.0 if err == 0 else 10 * math.log10(sig / err), 1)


def parse_engine_timing(lines: Iterable[str]) -> list:
    """lucy_audio --log-file lines ('[TIMING ts=..] name value') -> one dict per TTS request: prompt / prefill /
    decode totals, and the codec-decoder time of every event (spikes = the decoder graph being rebuilt)."""
    reqs, cur = [], None
    for ln in lines:
        if not ln.startswith("[TIMING"):
            continue
        try:
            _, rest = ln.split("] ", 1)
            name, value = rest.rsplit(" ", 1)
            v = float(value)
        except ValueError:
            continue
        if name == "cielvox_2_6.generate.prompt_ms":
            cur = {"prompt_ms": v, "decoder_event_ms": []}
            reqs.append(cur)
            continue
        if cur is None:
            continue
        short = name.replace("cielvox_2_6.", "")
        if short == "speech_decoder.streaming_ms":
            cur["decoder_event_ms"].append(round(v, 1))
        elif short in ("ar.total_ms", "ar.backbone_cond_prefill_ms", "ar.backbone_cond_decode_ms",
                       "speech_decoder.streaming_total_ms", "reference_encode_ms") or name == "session.wall_ms" \
                or short.startswith("lucy."):
            cur[short] = round(v, 1)
    return reqs


def split_like_pipeline(text: str) -> list:
    """Cut a reply into the pieces Lucy's speech pipeline would speak (same rules, imported, so they stay in step)."""
    from lucy.server.speech_pipeline import SpeechPipeline

    class _P(SpeechPipeline):
        def _queue(self, piece):                      # collect instead of starting the async worker
            if piece:
                self.pieces.append(piece)
                self.started = True

    p = _P(lambda t: iter(()))
    for i in range(0, len(text), 7):                  # stream it in like model tokens
        p.feed(text[i:i + 7])
    p.flush()
    return p.pieces


def simulate_reply(streams: list, prebuffer_s: float) -> dict:
    """Pieces spoken one after another (the worker starts piece N+1 when N's stream ends) into ONE player that never
    re-buffers between pieces: the timeline of a whole spoken reply. Each Stream's arrivals are relative to its own
    request, which starts at the previous stream's end."""
    arrivals, durs, t0 = [], [], 0.0
    joins = []
    for s in streams:
        if not s.arrivals:
            continue
        joins.append(len(arrivals))
        arrivals += [t0 + a for a in s.arrivals]
        durs += [n / RATE for n in s.samples]
        t0 += s.t_end or s.arrivals[-1]
    sim = simulate_playback(arrivals, durs, prebuffer_s)
    # which underruns happened at a piece join (first chunk of a piece) vs inside a piece
    at_joins = 0
    if arrivals:
        play_end = arrivals[0] + prebuffer_s + durs[0]
        for i in range(1, len(arrivals)):
            if arrivals[i] > play_end:
                at_joins += i in joins
                play_end = arrivals[i] + prebuffer_s + durs[i]
            else:
                play_end += durs[i]
    return {**sim, "underruns_at_joins": at_joins, "pieces": len(joins), "audio_s": round(sum(durs), 1),
            "min_safe_prebuffer_ms": min_safe_prebuffer(arrivals, durs)}


def latest_summary(out_dir: Path) -> Optional[dict]:
    """The newest bench report reduced to what the doctor shows: Lucy's setting on the 60 s story (or medium), idle
    and with the chat model busy. None if there is no report."""
    reports = sorted(f for f in Path(out_dir).glob("*.json") if not f.name.startswith("stt-")) \
        if Path(out_dir).is_dir() else []
    for f in reversed(reports):
        try:
            rep = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        label = rep.get("lucy_setting") or lucy_setting()[0]
        rows = [r for r in rep.get("streams", []) if r.get("label") == label and "error" not in r]
        row = next((r for r in rows if r.get("text") == "story"), None) or next(
            (r for r in rows if r.get("text") == "medium"), None)
        if not row:
            continue
        busy = next((r for r in rep.get("under_load", []) if r.get("label") == label and "error" not in r), None)
        return {"when": rep.get("when"), "setting": label, "text": row["text"], "rtf": row.get("rtf"),
                "ttfb_ms": row.get("ttfb_ms"), "stutters": row.get("underruns@800"),
                "busy_rtf": busy.get("rtf") if busy else None, "busy_stutters": busy.get("underruns@800") if busy else None}
    return None


KEEP_REPORTS = 10


def trim_reports(out_dir: Path, keep: int = KEEP_REPORTS) -> int:
    """Keep the newest `keep` voice-bench reports and the newest `keep` speech-to-text reports (.json + .md each);
    delete older ones. Returns how many files were removed."""
    removed = 0
    d = Path(out_dir)
    if not d.is_dir():
        return 0
    for is_stt in (False, True):
        stamps = sorted({f.stem for f in d.glob("*.json") if f.name.startswith("stt-") == is_stt}
                        | {f.stem for f in d.glob("*.md") if f.name.startswith("stt-") == is_stt})
        for stem in stamps[:-keep] if keep > 0 else stamps:
            for ext in (".json", ".md"):
                f = d / (stem + ext)
                if f.exists():
                    try:
                        f.unlink()
                        removed += 1
                    except OSError:
                        pass
    return removed


def compare(new: dict, old: dict) -> list:
    """Lines saying what got better or worse since the last report (same setting + text)."""
    out = []
    old_rows = {(r.get("label"), r.get("text")): r for r in old.get("streams", [])}
    for r in new.get("streams", []):
        o = old_rows.get((r.get("label"), r.get("text")))
        if not o or "error" in r or "error" in o:
            continue
        for k in ("ttfb_ms", "rtf", "underruns@800"):
            a, b = o.get(k), r.get(k)
            if isinstance(a, (int, float)) and isinstance(b, (int, float)) and a != b:
                worse = b > a
                out.append(f"{r['label']} {r['text']}: {k} {a} -> {b} ({'worse' if worse else 'better'})")
    return out


# ---------------------------------------------------------------------------------------------------------------
# talking to lucy_audio (plain http.client, SSE)
# ---------------------------------------------------------------------------------------------------------------
def stream_tts(host: str, port: int, text: str, options: Optional[dict] = None, label: str = "",
               model: str = "cielvox26", keep_pcm: bool = False, timeout: float = 300.0) -> Stream:
    body = {"model": model, "input": text, "response_format": "pcm", "stream_format": "sse", "sample_rate": RATE}
    if options:
        body["options"] = options
    s = Stream(label=label, text_chars=len(text))
    pcm = bytearray()
    conn = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        s.t_request = time.monotonic()
        conn.request("POST", "/v1/audio/speech", body=json.dumps(body),
                     headers={"Content-Type": "application/json", "Accept": "text/event-stream"})
        r = conn.getresponse()
        if r.status != 200:
            s.error = f"HTTP {r.status}: {r.read(300)!r}"
            return s
        while True:
            line = r.readline()
            if not line:
                break
            line = line.strip()
            if not line.startswith(b"data: "):
                continue
            payload = line[6:]
            if payload == b"[DONE]":
                break
            try:
                ev = json.loads(payload)
            except ValueError:
                continue
            kind = ev.get("type")
            if kind == "speech.audio.delta" and ev.get("audio"):
                raw = base64.b64decode(ev["audio"])
                s.arrivals.append(time.monotonic() - s.t_request)
                s.samples.append(len(raw) // 2)
                if keep_pcm:
                    pcm += raw
            elif kind == "speech.audio.done":
                s.t_end = time.monotonic() - s.t_request
            elif kind == "error":
                s.error = str(ev.get("error"))[:300]
                break
        if not s.t_end and s.arrivals:
            s.t_end = time.monotonic() - s.t_request
    except OSError as e:
        s.error = f"{type(e).__name__}: {e}"
    finally:
        conn.close()
    s.pcm = bytes(pcm)
    return s


def _opts(fpe, la, extra: Optional[dict] = None, first=None) -> dict:
    o = dict(extra or {})
    if fpe is not None:
        o["stream_frames_per_event"] = fpe
    if la is not None:
        o["stream_lookahead_margin"] = la
    if first:
        o["stream_first_frames_per_event"] = first
    return o


def _setting_opts(setting: tuple) -> dict:
    """(label, fpe, la[, first]) -> request options."""
    return _opts(setting[1], setting[2], first=setting[3] if len(setting) > 3 else None)


def busy_check(tokens: int, seconds: float) -> dict:
    """How busy the chat model really was during one busy row. Below ~10 tokens/s it was not writing for most of the
    row (the load stopped or failed): such a row must not be read as "the voice under load"."""
    tps = tokens / seconds if seconds > 0 else 0.0
    return {"chat_tokens_during": int(tokens), "chat_tps_during": round(tps, 1), "busy_valid": tps >= 10.0}


class ChatLoad:
    """Keeps the chat model busy (one long streamed completion after another) while the voice is measured: the real
    situation, since Lucy speaks while the model is still writing."""

    def __init__(self, port: int):
        self.port, self._stop, self.tokens, self.error = port, threading.Event(), 0, ""
        self.requests, self.failed = 0, 0           # V6 C0: a load that quietly stops made 2 of 3 busy rows look idle
        self._t = threading.Thread(target=self._run, daemon=True, name="voice-bench-chatload")

    def __enter__(self):
        self._t.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        self._t.join(timeout=30)

    def _run(self):
        body = json.dumps({"messages": [{"role": "user", "content": "Write a long, detailed story about a lighthouse "
                                                                     "keeper. Do not stop early."}],
                           "max_tokens": 600, "stream": True, "temperature": 0.7}).encode()
        while not self._stop.is_set():
            conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=120)
            try:
                conn.request("POST", "/v1/chat/completions", body=body, headers={"Content-Type": "application/json"})
                r = conn.getresponse()
                self.requests += 1
                if r.status != 200:                 # e.g. 400 / 503: say so, and do not hammer the server
                    self.failed += 1
                    self.error = f"HTTP {r.status}: {r.read(300).decode('utf-8', 'replace')}"[:200]
                    self._stop.wait(1)
                    continue
                while not self._stop.is_set():
                    line = r.readline()
                    if not line:
                        break
                    if line.startswith(b"data: {"):
                        self.tokens += 1
            except OSError as e:
                self.error = str(e)[:200]
                self._stop.wait(2)
            finally:
                conn.close()


def _port_alive(port: int, path: str = "/health") -> bool:
    try:
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=1.5)
        c.request("GET", path)
        ok = c.getresponse().status < 500
        c.close()
        return ok
    except OSError:
        return False


def _gpu_memory() -> list:
    """GPU total / free memory via llama-server --list-devices (same exe Lucy uses), [] if unknown."""
    try:
        from lucy import paths as _paths
        from lucy.server import llama_check, llm_manager
        exe = llm_manager.llama_exe_override(_paths.RUNTIME)
        if not exe:
            try:
                exe = json.loads((_paths.RUNTIME / "data" / "llm_models.json").read_text(encoding="utf-8")).get("llama_server")
            except (OSError, ValueError):
                exe = None
        exe = exe or llm_manager.DEFAULT_MODELS_CFG.get("llama_server")
        return llama_check.devices(exe, 0) if exe else []
    except Exception:                                               # noqa: BLE001 - nice to have
        return []


# ---------------------------------------------------------------------------------------------------------------
# the voice server the bench starts itself
# ---------------------------------------------------------------------------------------------------------------
def _audio_paths(root: Path) -> tuple:
    adir = Path(os.environ.get("LUCY_AUDIO_DIR", root / "lucy_audio"))
    exe = os.environ.get("LUCY_AUDIO_EXE") or str(adir / "build" / "windows-vulkan-release" / "bin" / "lucy_audio_server.exe")
    cfg = os.environ.get("LUCY_AUDIO_CONFIG") or str(adir / "server.json")
    return adir, exe, cfg


class BenchServer:
    def __init__(self, root: Path, port: int, log_file: Optional[Path] = None, env: Optional[dict] = None):
        self.root, self.port, self.log_file, self.proc = root, port, log_file, None
        self.env = env

    def __enter__(self):
        adir, exe, cfg = _audio_paths(self.root)
        if not Path(exe).exists():
            raise SystemExit(f"lucy_audio_server.exe not found: {exe} (build lucy_audio first)")
        argv = [exe, "--config", cfg, "--port", str(self.port), "--host", "127.0.0.1", "--backend", "vulkan",
                "--device", "0", "--threads", "8", "--idle-unload-ms", "0", "--no-ui"]
        if self.log_file:
            self.log_file.parent.mkdir(parents=True, exist_ok=True)
            if self.log_file.exists():
                self.log_file.unlink()
            argv += ["--log-file", str(self.log_file)]
        flags = 0x08000000 if sys.platform == "win32" else 0
        from lucy.server.speech_pipeline import audio_env
        env = audio_env(dict(os.environ, **(self.env or {})))      # the same GPU priority as Lucy's voice server
        self.proc = subprocess.Popen(argv, cwd=str(adir), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                     creationflags=flags, env=env)
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                raise SystemExit(f"lucy_audio_server exited with code {self.proc.returncode}")
            if _port_alive(self.port):
                return self
            time.sleep(0.5)
        raise SystemExit("lucy_audio_server did not become healthy in 60 s")

    def __exit__(self, *exc):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(10)
            except subprocess.TimeoutExpired:
                self.proc.kill()


# ---------------------------------------------------------------------------------------------------------------
# the run
# ---------------------------------------------------------------------------------------------------------------
def _say(msg: str) -> None:
    print(msg, flush=True)


def _measure(port: int, settings: list, texts: list, ref: bool, say: Callable = _say) -> tuple:
    rows, raw = [], {}
    for name in texts:
        text = TEXTS[name]
        reference = None
        if ref:                                       # the same speech decoded in one go (one event = no joins)
            reference = stream_tts("127.0.0.1", port, text, _opts(1500, 0), label="reference", keep_pcm=True)
        for setting in settings:
            label = setting[0]
            say(f"  {name:6s} {label:14s} ...")
            s = stream_tts("127.0.0.1", port, text, _setting_opts(setting), label=label, keep_pcm=ref)
            row = {"text": name, **summarize(s)}
            if ref and reference is not None and not reference.error and s.pcm:
                bounds, acc = [], 0
                for n in s.samples[:-1]:
                    acc += n
                    bounds.append(acc)
                row["join_snr_db"] = join_snr_db(s.pcm, reference.pcm, bounds)
            durs = [n / RATE for n in s.samples]
            row["min_safe_prebuffer_ms"] = min_safe_prebuffer(s.arrivals, durs) if s.arrivals else None
            rows.append(row)
            raw[(name, label)] = s
            s.pcm = b""
    return rows, raw


def _reply_sim(port: int, setting: tuple, say: Callable = _say) -> dict:
    label = setting[0]
    pieces = split_like_pipeline(TEXTS["story"])
    say(f"  whole reply ({len(pieces)} pieces, {label}) ...")
    streams = [stream_tts("127.0.0.1", port, p, _setting_opts(setting), label=label) for p in pieces]
    out = {"setting": label, "piece_chars": [len(p) for p in pieces],
           "piece_ttfb_ms": [round(s.arrivals[0] * 1000) if s.arrivals else None for s in streams]}
    for p in (500, 800, 1200):
        out[f"@{p}"] = simulate_reply(streams, p / 1000)
    return out


def _chat_port() -> Optional[int]:
    from lucy import ports
    for p in (ports.LLM_4B, ports.LLM_12B):
        if _port_alive(p, "/health"):
            return p
    return None


def _v(x) -> str:
    return "-" if x is None else str(x)


def _md(report: dict) -> str:
    L = [f"# Voice bench {report['when']}", "", f"mode: {report['mode']}  |  GPU: {report.get('gpu') or 'unknown'}", ""]
    if report.get("chat_note"):
        L += [f"**Note:** {report['chat_note']}.", ""]
    L.append("| text | setting | ttfb ms | first ms | 2nd gap ms | rtf | events | safe prebuffer ms | "
             "underruns @500/@800/@1200 | join SNR dB |")
    L.append("|---|---|---|---|---|---|---|---|---|---|")
    for r in report["streams"]:
        if "error" in r:
            L.append(f"| {r['text']} | {r['label']} | error: {r['error'][:60]} |||||||||")
            continue
        L.append(f"| {r['text']} | {r['label']} | {r['ttfb_ms']} | {r['first_ms']} | {_v(r['second_gap_ms'])} "
                 f"| {_v(r['rtf'])} | {r['events']} | {_v(r.get('min_safe_prebuffer_ms'))} | {r['underruns@500']}/"
                 f"{r['underruns@800']}/{r['underruns@1200']} | {_v(r.get('join_snr_db'))} |")
    for title, key in (("Chat model busy (same settings, medium text)", "under_load"),):
        if report.get(key):
            L += ["", f"## {title}", "", f"chat port {report.get('chat_port')}, tokens streamed meanwhile: "
                  f"{report.get('chat_tokens')}", "",
                  "| setting | ttfb ms | rtf | underruns @800 | chat model writing (tokens/s) | valid |",
                  "|---|---|---|---|---|---|"]
            for r in report[key]:
                busy = (f"{r.get('chat_tps_during')} | {'yes' if r.get('busy_valid') else 'NO: it was not writing'}"
                        if "busy_valid" in r else "? | ?")
                L.append(f"| {r['label']} | {r.get('ttfb_ms')} | {r.get('rtf')} | {r.get('underruns@800')} | {busy} |"
                         if "error" not in r else f"| {r['label']} | error {r['error'][:60]} |||||")
            cl = report.get("chat_load") or {}
            if cl.get("failed"):
                L.append(f"\nThe chat model refused {cl['failed']} of {cl['requests']} requests: {cl.get('error')}")
    for sim in report.get("reply", []):
        L += ["", f"## Whole 60 s reply as pieces ({sim['setting']})", "",
              f"piece sizes {sim['piece_chars']}, piece ttfb ms {sim['piece_ttfb_ms']}"]
        for p in (500, 800, 1200):
            r = sim[f"@{p}"]
            L.append(f"- prebuffer {p} ms: {r['underruns']} stutters ({r['underruns_at_joins']} at piece joins), "
                     f"{r['stall_s']} s silent; needs {r['min_safe_prebuffer_ms']} ms to be stutter-free")
    if report.get("engine"):
        L += ["", "## Engine time breakdown (one medium request per setting, --log-file)", ""]
        for label, e in report["engine"].items():
            ev = e.get("decoder_event_ms", [])
            L.append(f"- {label}: prompt {e.get('prompt_ms')} ms, prefill {e.get('ar.backbone_cond_prefill_ms')} ms, "
                     f"frames (AR) {e.get('ar.total_ms')} ms, codec {e.get('speech_decoder.streaming_total_ms')} ms, "
                     f"wall {e.get('session.wall_ms')} ms; codec per event {ev[:8]}{' ...' if len(ev) > 8 else ''}")
            if e.get("lucy.frames"):
                n = e["lucy.frames"]
                parts = [("backbone", e.get("ar.backbone_cond_decode_ms")), ("depth steps", e.get("lucy.depth_decode_ms")),
                         ("depth start", e.get("lucy.depth_prefill_ms")), ("heads", e.get("lucy.head_ms")),
                         ("sampling", e.get("lucy.sample_ms")), ("projection", e.get("lucy.project_ms"))]
                L.append("  per 80 ms frame: " + ", ".join(f"{k} {round(v / n, 1)} ms" for k, v in parts if v is not None))
    if report.get("speedups"):
        L += ["", "## lucy_audio speed-ups compared (medium text + whole reply, Lucy's setting)", "",
              "| speed-ups | ttfb ms | rtf | stutters @800 | reply piece ttfb ms | reply stutters @800 | chat busy rtf | "
              "chat busy stutters @800 |", "|---|---|---|---|---|---|---|---|"]
        for name, x in report["speedups"].items():
            m, r, b = x.get("medium", {}), x.get("reply", {}), x.get("busy", {})
            L.append(f"| {name} | {m.get('ttfb_ms')} | {m.get('rtf')} | {m.get('underruns@800')} | "
                     f"{r.get('piece_ttfb_ms')} | {(r.get('@800') or {}).get('underruns')} | {_v(b.get('rtf'))} | "
                     f"{_v(b.get('underruns@800'))} |")
    if report.get("changes"):
        L += ["", "## Since the last run", ""] + [f"- {c}" for c in report["changes"]]
    return "\n".join(L) + "\n"


# Spoken by lucy_audio, then transcribed: no numbers (one engine writes digits, another words: not a real error).
STT_SENTENCES = [
    "Can you remind me to call the dentist tomorrow morning?",
    "Open the second report and fix the totals in the last table.",
    "I think the new drivers broke my game because it keeps crashing.",
    "Play something calm while I finish reading this chapter.",
    "What is the weather like in Berlin this weekend?",
    "Move the photos from my downloads into the holiday folder.",
]
_STT_PROMPT_FALLBACK = ("Transcribe the following speech segment in its original language. Only output the "
                        "transcription, with no newlines and no commentary. When transcribing numbers, write the digits. "
                        "If there is no speech, output nothing.")


def _post_chat(port: int, body: dict, timeout: float = 180.0) -> str:
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        c.request("POST", "/v1/chat/completions", body=json.dumps(body), headers={"Content-Type": "application/json"})
        r = c.getresponse()
        raw = r.read()
    finally:
        c.close()
    if r.status != 200:
        raise RuntimeError(f"HTTP {r.status}: {raw[:200]!r}")
    return json.loads(raw)["choices"][0]["message"].get("content") or ""


def stt_rows(results: dict) -> list:
    """{engine: [(reference, hypothesis, seconds) | (reference, error)]} -> one summary row per engine."""
    from lucy import asr_server
    rows = []
    for engine, items in results.items():
        ok = [x for x in items if len(x) == 3]
        errs = [x for x in items if len(x) == 2]
        if not ok:
            rows.append({"engine": engine, "error": errs[0][1] if errs else "no result"})
            continue
        w = [asr_server.wer(r, h) for r, h, _ in ok]
        worst = max(ok, key=lambda x: asr_server.wer(x[0], x[1]))
        rows.append({"engine": engine, "sentences": len(ok), "errors": len(errs),
                     "median_ms": round(statistics.median(t for _, _, t in ok) * 1000),
                     "wer": round(sum(w) / len(w), 3), "worst": {"said": worst[0], "heard": worst[1]}})
    return rows


def run_stt(argv: list) -> int:
    from lucy import asr_server, paths as _paths, ports
    attach = "--attach" in argv
    port = ports.AUDIO
    if not attach and _port_alive(port):
        _say("The voice server is running. Turn voice mode OFF in Lucy first (or use --attach).")
        return 2
    out_dir = _paths.RUNTIME / "logs" / "tts_bench"
    out_dir.mkdir(parents=True, exist_ok=True)
    lucy = lucy_setting()
    clips = []

    def speak():
        stream_tts("127.0.0.1", port, "Okay.", label="warmup")
        for text in STT_SENTENCES:
            s = stream_tts("127.0.0.1", port, text, _setting_opts(lucy), keep_pcm=True)
            if s.pcm:
                clips.append((text, asr_server.wav_16k(s.pcm)))
    _say("Lucy speaks the test sentences ...")
    if attach:
        speak()
    else:
        with BenchServer(_paths.ROOT, port):
            speak()
    if not clips:
        _say("lucy_audio produced no audio; nothing to transcribe.")
        return 1
    results: dict = {}
    cp = _chat_port()
    if cp:
        try:
            from lucy.server.stt import STT_PROMPT as prompt
        except Exception:                                       # noqa: BLE001 - FastAPI missing: same words
            prompt = _STT_PROMPT_FALLBACK
        name = f"llm (chat model on {cp})"
        results[name] = []
        _say(f"Engine {name} ...")
        for text, wav in clips:
            t0 = time.monotonic()
            try:
                heard = asr_server.clean(_post_chat(cp, asr_server.payload(wav, prompt)))
                results[name].append((text, heard, time.monotonic() - t0))
            except (OSError, RuntimeError, ValueError, KeyError) as e:
                results[name].append((text, str(e)[:200]))
    else:
        _say("No chat model running: the llm engine is skipped (start Lucy to include it).")
    report = {"when": time.strftime("%Y-%m-%d %H:%M"), "kind": "stt"}
    probs = asr_server.problems(asr_server.config())
    if probs:
        _say("Dedicated ASR engine skipped: " + "; ".join(probs))
        report["asr_setup"] = probs
    else:
        g0 = _gpu_memory()
        _say("Engine asr: starting its llama-server ...")
        started_here = not asr_server.running()
        try:
            t0 = time.monotonic()
            asr_server.ensure_running()
            report["asr_start_s"] = round(time.monotonic() - t0, 1)
            g1 = _gpu_memory()
            if g0 and g1:
                report["asr_vram_mib"] = max(x["free_mib"] for x in g0) - max(x["free_mib"] for x in g1)
            results["asr"] = []
            for text, wav in clips:
                t0 = time.monotonic()
                try:
                    results["asr"].append((text, asr_server.transcribe(wav), time.monotonic() - t0))
                except RuntimeError as e:
                    results["asr"].append((text, str(e)[:200]))
        except RuntimeError as e:
            results["asr"] = [("", str(e)[:300])]
        finally:
            if started_here:
                asr_server.stop()
    report["engines"] = stt_rows(results)
    L = [f"# Speech-to-text round trip {report['when']}", "", "Lucy (lucy_audio) speaks 6 known sentences (16 kHz WAV, "
         "like the mic); each engine writes them down.", "", "| engine | sentences | median ms | word error rate | worst |",
         "|---|---|---|---|---|"]
    for r in report["engines"]:
        if "error" in r:
            L.append(f"| {r['engine']} | error: {r['error'][:80]} |||| ")
        else:
            L.append(f"| {r['engine']} | {r['sentences']} | {r['median_ms']} | {r['wer']} | "
                     f"said \"{r['worst']['said']}\" heard \"{r['worst']['heard']}\" |")
    if report.get("asr_vram_mib") is not None:
        L.append(f"\nASR server: ready in {report.get('asr_start_s')} s, about {report['asr_vram_mib']} MiB of GPU memory.")
    if report.get("asr_setup"):
        L.append("\nASR engine not set up: " + "; ".join(report["asr_setup"]) + " (docs/VOICE.md, speech-to-text)")
    md = "\n".join(L) + "\n"
    stamp = time.strftime("%Y%m%d-%H%M%S")
    (out_dir / f"stt-{stamp}.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    (out_dir / f"stt-{stamp}.md").write_text(md, encoding="utf-8")
    trim_reports(out_dir)
    _say("\n" + md + f"Saved: {out_dir / ('stt-' + stamp + '.md')}  (paste it to Claude)")
    return 0


def run(argv: list) -> int:
    from lucy import paths as _paths, ports
    quick, attach = "--quick" in argv, "--attach" in argv
    root = _paths.ROOT
    out_dir = _paths.RUNTIME / "logs" / "tts_bench"
    out_dir.mkdir(parents=True, exist_ok=True)
    port = ports.AUDIO
    if not attach and _port_alive(port):
        _say("The voice server is running. Turn voice mode OFF in Lucy first (or use --attach).")
        return 2
    if attach and not _port_alive(port):
        _say(f"--attach: nothing answers on {port}. Turn voice mode ON first.")
        return 2
    settings = list(SETTINGS_QUICK if quick else SETTINGS_FULL)
    lucy = lucy_setting()
    if lucy[0] not in [x[0] for x in settings]:
        settings.insert(1, lucy)
    texts = ["short", "medium"] + ([] if quick else ["story"])
    report = {"when": time.strftime("%Y-%m-%d %H:%M"), "mode": "quick" if quick else "full",
              "attach": attach, "gpu": "", "streams": [], "lucy_setting": lucy[0]}
    if not _chat_port():
        report["chat_note"] = "no chat model was loaded: the 'chat model busy' measurements were skipped"
        _say("Note: no chat model is loaded, so the 'chat model busy' parts are skipped. Load a model in Lucy "
             "(send her a message) before the bench for the full picture.")
    gpu = _gpu_memory()
    if gpu:
        g = max(gpu, key=lambda x: x["total_mib"])
        report["gpu"] = f"{g['name']}: {g['free_mib']} of {g['total_mib']} MiB free before the bench"

    def body():
        _say("Warm-up ...")
        stream_tts("127.0.0.1", port, "Okay.", label="warmup")
        _say("1/4 stream settings")
        rows, _ = _measure(port, settings, texts, ref=True)
        report["streams"] = rows
        good = [r for r in rows if r.get("text") == "medium" and "error" not in r and r.get("rtf")]
        best = min(good, key=lambda r: (r["underruns@800"], r["ttfb_ms"])) if good else None
        report["best_medium"] = best["label"] if best else None
        best_setting = lucy                           # the whole-reply and busy runs use what Lucy really sends
        g2 = _gpu_memory()
        if g2:
            report["gpu_with_voice"] = max(g2, key=lambda x: x["total_mib"])["free_mib"]
        _say("2/4 whole reply")
        report["reply"] = [_reply_sim(port, settings[0])] + ([] if best_setting == settings[0]
                                                              else [_reply_sim(port, best_setting)])
        cp = _chat_port()
        if cp:
            _say(f"3/4 chat model busy (port {cp})")
            with ChatLoad(cp) as load:
                time.sleep(2)
                busy_settings = []
                for st in (settings[0], best_setting, XENNA):              # engine default, Lucy's, Xenna's
                    if st[0] not in [b[0] for b in busy_settings]:
                        busy_settings.append(st)
                rows2 = []
                for st in busy_settings:            # one at a time: each row says how busy the chat model really was
                    t0, at0 = load.tokens, time.monotonic()
                    one, _ = _measure(port, [st], ["medium"], ref=False)
                    for r in one:
                        r.update(busy_check(load.tokens - t0, time.monotonic() - at0))
                    rows2 += one
                report["chat_load"] = {"requests": load.requests, "failed": load.failed, "error": load.error}
            report["under_load"], report["chat_port"], report["chat_tokens"] = rows2, cp, load.tokens
        else:
            _say("3/4 skipped: no chat model running (start Lucy to measure the voice while the model writes)")

    if attach:
        body()
    else:
        with BenchServer(root, port):
            body()
        _say("4/4 engine breakdown (restart with --log-file)")
        log = out_dir / "engine_timing.log"
        with BenchServer(root, port, log_file=log):
            stream_tts("127.0.0.1", port, "Okay.", label="warmup")
            engine = {}
            for setting in (settings[0], lucy, ("32/2", 32, 2)):
                label = setting[0]
                before = log.stat().st_size if log.exists() else 0
                stream_tts("127.0.0.1", port, TEXTS["medium"], _setting_opts(setting), label=label)
                time.sleep(0.3)
                with open(log, "r", encoding="utf-8", errors="replace") as f:
                    f.seek(before)
                    reqs = parse_engine_timing(f.read().splitlines())
                if reqs:
                    engine[label] = reqs[-1]
            report["engine"] = engine
        try:                                          # read once, after the server let go of it; it is large
            log.unlink()
        except OSError:
            pass
        if not quick:
            _say("5/5 the lucy_audio speed-ups off vs on (same text, Lucy's setting)")
            onoff = {}
            cp2 = _chat_port()
            for name, env in SPEEDUP_VARIANTS:
                with BenchServer(root, port, env=env):
                    stream_tts("127.0.0.1", port, "Okay.", label="warmup")
                    rows3, _ = _measure(port, [lucy], ["medium"], ref=False)
                    onoff[name] = {"medium": rows3[0], "reply": _reply_sim(port, lucy)}
                    if cp2:                              # the case that still stutters: the chat model writing
                        with ChatLoad(cp2):
                            time.sleep(2)
                            rows4, _ = _measure(port, [lucy], ["medium"], ref=False)
                        onoff[name]["busy"] = rows4[0]
            report["speedups"] = onoff
    prev = sorted(f for f in out_dir.glob("*.json") if not f.name.startswith("stt-"))
    if prev:
        try:
            report["changes"] = compare(report, json.loads(prev[-1].read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass
    stamp = time.strftime("%Y%m%d-%H%M%S")
    (out_dir / f"{stamp}.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    md = _md(report)
    (out_dir / f"{stamp}.md").write_text(md, encoding="utf-8")
    trim_reports(out_dir)
    _say("\n" + md)
    _say(f"Saved: {out_dir / (stamp + '.md')}  (paste that file to Claude)")
    return 0


def main(argv: Optional[list] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] in ("-h", "--help", "help"):
        print(__doc__)
        return 0
    if "--stt" in argv:
        return run_stt(argv)
    return run(argv)


if __name__ == "__main__":
    sys.exit(main())
