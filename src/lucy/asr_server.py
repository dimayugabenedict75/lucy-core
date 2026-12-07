"""A dedicated speech-to-text model in its own llama-server (plan V5 A6): the mic button's optional "asr" engine.

Recent llama.cpp (v1.0+, Nov 2026) runs speech-recognition GGUFs through its multimodal path: an audio encoder
(mmproj) plus a small decoder, e.g. Qwen3-ASR (ggml-org/Qwen3-ASR-1.7B-GGUF). The recording goes in as an
input_audio part of a chat completion, the transcript comes back as the reply.

Setup (after `.\\lucy.ps1 llama fetch` + `use`, so the build is new enough):
  1. download the ASR GGUF and its mmproj (e.g. into models\\ASR\\)
  2. runtime\\data\\asr.json  {"gguf": "C:/.../Qwen3-ASR-1.7B-Q8_0.gguf", "mmproj": "C:/.../mmproj-Qwen3-ASR-1.7B-Q8_0.gguf"}
     (optional: "exe" to use another llama-server, "gpu_layers", "ctx", "prompt")
  3. compare it with today's engine: `.\\lucy.ps1 voice-bench --stt`  (speed + word error rate on known sentences)
  4. if it wins: set LUCY_STT_ENGINE=asr for Lucy (the server is started on the first voice message, port 47826)

No FastAPI or httpx here (urllib), so it is tested anywhere (tests/test_asr_engine.py).
"""
from __future__ import annotations

import base64
import http.client
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Optional

_NOWIN = 0x08000000 if sys.platform == "win32" else 0
_lock = threading.Lock()
_proc: Optional[subprocess.Popen] = None


def _runtime() -> Path:
    from lucy import paths
    return paths.RUNTIME


def port() -> int:
    from lucy import ports
    return ports.ASR


def config() -> dict:
    """runtime/data/asr.json, or {} when the engine is not set up."""
    try:
        cfg = json.loads((_runtime() / "data" / "asr.json").read_text(encoding="utf-8-sig"))
        return cfg if isinstance(cfg, dict) else {}
    except (OSError, ValueError):
        return {}


def problems(cfg: dict) -> list:
    """What is missing before the ASR server can start (empty list = ready)."""
    out = []
    if not cfg:
        out.append("runtime/data/asr.json is missing (see docs/VOICE.md: speech-to-text)")
        return out
    for key in ("gguf", "mmproj"):
        if not cfg.get(key):
            out.append(f"asr.json has no \"{key}\"")
        elif not Path(cfg[key]).is_file():
            out.append(f"{key} not found: {cfg[key]}")
    return out


def exe_for(cfg: dict) -> str:
    if cfg.get("exe"):
        return str(cfg["exe"])
    from lucy.llama_update import current_exe
    return str(current_exe())


def argv(cfg: dict, exe: str, listen_port: int) -> list:
    return [exe, "-m", str(cfg["gguf"]), "--mmproj", str(cfg["mmproj"]),
            "-ngl", str(int(cfg.get("gpu_layers", 999))), "-c", str(int(cfg.get("ctx", 4096))),
            "--parallel", "1", "--host", "127.0.0.1", "--port", str(listen_port)]


_MARKERS = re.compile(r"<\|[^|>]*\|>")
_LANG_PREFIX = re.compile(r"^\s*language\s+[A-Za-z_-]+\s*(?:<asr_text>)?\s*", re.I)


def clean(text: str) -> str:
    """Qwen3-ASR answers 'language English<asr_text>the words'; other models may add <|...|> tags or quotes."""
    t = text or ""
    if "<asr_text>" in t:
        t = t.split("<asr_text>", 1)[1]
    t = _LANG_PREFIX.sub("", t)
    t = _MARKERS.sub("", t).replace("</asr_text>", "")
    t = " ".join(t.split())
    if len(t) >= 2 and t[0] in "\"'\u201c" and t[-1] in "\"'\u201d":
        t = t[1:-1].strip()
    return t


def payload(wav: bytes, prompt: str = "") -> dict:
    content = [{"type": "input_audio", "input_audio": {"data": base64.b64encode(wav).decode("ascii"), "format": "wav"}}]
    if prompt:
        content.append({"type": "text", "text": prompt})
    return {"messages": [{"role": "user", "content": content}], "temperature": 0, "max_tokens": 512, "stream": False}


def _healthy(p: int) -> bool:
    try:
        c = http.client.HTTPConnection("127.0.0.1", p, timeout=1.5)
        c.request("GET", "/health")
        ok = c.getresponse().status == 200                      # llama-server answers 503 while loading
        c.close()
        return ok
    except OSError:
        return False


def running() -> bool:
    return _healthy(port())


def ensure_running(timeout_s: float = 180.0) -> None:
    """Start the ASR llama-server if nothing answers on its port; wait until it is ready. Raises RuntimeError."""
    global _proc
    p = port()
    if _healthy(p):
        return
    cfg = config()
    probs = problems(cfg)
    if probs:
        raise RuntimeError("; ".join(probs))
    with _lock:
        if _proc is None or _proc.poll() is not None:
            log = _runtime() / "logs" / "llama_asr.log"
            log.parent.mkdir(parents=True, exist_ok=True)
            exe = exe_for(cfg)
            fh = open(log, "a", encoding="utf-8", errors="replace")
            fh.write(f"\n==== {time.strftime('%Y-%m-%d %H:%M:%S')} {' '.join(argv(cfg, exe, p))}\n")
            fh.flush()
            _proc = subprocess.Popen(argv(cfg, exe, p), stdout=fh, stderr=subprocess.STDOUT,
                                     cwd=str(Path(exe).parent) if Path(exe).is_absolute() else None,
                                     creationflags=_NOWIN)
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if _proc is not None and _proc.poll() is not None:
            raise RuntimeError(f"the ASR llama-server exited (code {_proc.returncode}); see runtime/logs/llama_asr.log")
        if _healthy(p):
            return
        time.sleep(0.5)
    raise RuntimeError("the ASR llama-server did not become ready in time; see runtime/logs/llama_asr.log")


def stop() -> bool:
    """Stop the ASR server Lucy started (frees its GPU memory). True if one was running."""
    global _proc
    with _lock:
        if _proc is None or _proc.poll() is not None:
            _proc = None
            return False
        _proc.terminate()
        try:
            _proc.wait(10)
        except subprocess.TimeoutExpired:
            _proc.kill()
        _proc = None
        return True


def transcribe(wav: bytes, timeout: float = 120.0) -> str:
    """WAV bytes -> text through the ASR server (started if needed). Raises RuntimeError with a readable message."""
    ensure_running()
    cfg = config()
    body = json.dumps(payload(wav, str(cfg.get("prompt") or os.environ.get("LUCY_ASR_PROMPT") or ""))).encode()
    c = http.client.HTTPConnection("127.0.0.1", port(), timeout=timeout)
    try:
        c.request("POST", "/v1/chat/completions", body=body, headers={"Content-Type": "application/json"})
        r = c.getresponse()
        raw = r.read()
    except OSError as e:
        raise RuntimeError(f"could not reach the ASR server: {e}")
    finally:
        c.close()
    if r.status != 200:
        raise RuntimeError(f"ASR server HTTP {r.status}: {raw[:200]!r}")
    try:
        content = json.loads(raw)["choices"][0]["message"].get("content") or ""
    except (ValueError, KeyError, IndexError):
        raise RuntimeError("the ASR server sent an unreadable reply")
    return clean(content if isinstance(content, str) else "")


# ---------------------------------------------------------------------------------------------------------------
# helpers for the round-trip bench (voice_bench --stt)
# ---------------------------------------------------------------------------------------------------------------
def wav_16k(pcm24k: bytes) -> bytes:
    """24 kHz s16LE mono (lucy_audio) -> a 16 kHz mono WAV like the mic button sends (linear resampling)."""
    import struct
    n = len(pcm24k) // 2
    src = struct.unpack(f"<{n}h", pcm24k[:n * 2])
    m = n * 2 // 3
    out = []
    for i in range(m):
        x = i * 1.5
        j = int(x)
        f = x - j
        a = src[j]
        b = src[j + 1] if j + 1 < n else a
        out.append(int(a + (b - a) * f))
    data = struct.pack(f"<{m}h", *out)
    hdr = b"RIFF" + struct.pack("<I", 36 + len(data)) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 1, 16000, 32000, 2, 16)
    return hdr + b"data" + struct.pack("<I", len(data)) + data


def _words(text: str) -> list:
    return re.findall(r"[a-z0-9']+", (text or "").lower().replace("\u2019", "'"))


def wer(reference: str, hypothesis: str) -> float:
    """Word error rate: (substitutions + deletions + insertions) / reference words."""
    r, h = _words(reference), _words(hypothesis)
    if not r:
        return 0.0 if not h else 1.0
    prev = list(range(len(h) + 1))
    for i, rw in enumerate(r, 1):
        cur = [i] + [0] * len(h)
        for j, hw in enumerate(h, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (rw != hw))
        prev = cur
    return round(prev[-1] / len(r), 3)
