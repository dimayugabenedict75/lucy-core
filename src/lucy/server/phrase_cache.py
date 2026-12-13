"""Instant voice for short phrases, and a small "Mm." while she reads (plan V6 phase C2).

Phrase cache: a short piece of a reply ("Sure!", "Hi Benny!", "One moment.") is spoken the normal way once; its audio
(the base64 PCM chunks exactly as lucy_audio sent them) is kept on disk, and the next time the same text comes up it
plays at once, without the ~1.4 s the voice needs to start. The key holds everything that changes the sound: the
text, the voice, the TTS model and the lucy_audio build (exe + server.json size and time), so a new voice or a
rebuild never plays old audio. Only finished, plausible audio is kept (not after a barge-in, not when the stream
stopped early: at least ~25 ms of sound per character). LRU on disk: runtime/cache/tts/<key>.json.

Fillers: when nothing of hers has been heard 1.2 s into a voice turn (the model is still reading, a tool runs), she
plays one short cached filler ("Hmm.", "Mm.", ...) so the wait does not feel dead. They are made during the voice
warm-up (voice_control._warm_up), never live, so they cost the reply nothing. LUCY_VOICE_FILLERS=0 turns them off.
Idea from the cielvox author's own harness (Xenna's notes, session 8).
"""
from __future__ import annotations

import hashlib
import json
import os
import random
import threading
import time
from pathlib import Path
from typing import Callable, Iterable, Optional

CACHEABLE_MAX_CHARS = 60          # short phrases only: a long sentence rarely repeats word for word
MIN_SEC_PER_CHAR = 0.025          # speech is ~0.055 s per character (voice bench): less = a cut-off stream
FILLERS = ("Hmm.", "Mm.", "Hmm, let me see.", "Let me think.")
FILLER_AFTER_S = 1.2
MAX_ITEMS = 400
MAX_BYTES = 60 * 1024 * 1024
RATE = 24000                      # s16LE mono


def norm(text: str) -> str:
    return " ".join(str(text or "").split())


def cacheable(text: str) -> bool:
    t = norm(text)
    return 0 < len(t) <= CACHEABLE_MAX_CHARS


def fillers_enabled(env=None) -> bool:
    env = os.environ if env is None else env
    return str(env.get("LUCY_VOICE_FILLERS", "1")).strip().lower() not in ("0", "off", "false", "no")


def _stat(p) -> str:
    try:
        st = Path(p).stat()
        return f"{st.st_size}:{int(st.st_mtime)}"
    except (OSError, TypeError, ValueError):
        return "-"


def signature(voice: str, model: str, exe=None, config=None, options: Optional[dict] = None) -> str:
    """What makes two recordings of the same text sound the same: voice, model, the engine build and its config."""
    opts = json.dumps(options or {}, sort_keys=True)
    return "|".join((str(voice or ""), str(model or ""), _stat(exe), _stat(config), opts))


def seconds_of(chunks: Iterable[str]) -> float:
    import base64
    n = 0
    for c in chunks:
        try:
            n += len(base64.b64decode(c))
        except Exception:                                      # noqa: BLE001
            return 0.0
    return n / 2 / RATE


def plausible(text: str, chunks: list) -> bool:
    """Finished audio, not a cut-off stream: enough sound for the text (and some at all)."""
    if not chunks:
        return False
    sec = seconds_of(chunks)
    return sec >= max(0.2, MIN_SEC_PER_CHAR * len(norm(text)))


class PhraseCache:
    def __init__(self, folder, max_items: int = MAX_ITEMS, max_bytes: int = MAX_BYTES):
        self.dir = Path(folder)
        self.max_items, self.max_bytes = max_items, max_bytes
        self._lock = threading.Lock()
        self.hits = self.misses = 0

    def key(self, text: str, sig: str) -> str:
        return hashlib.sha256((norm(text) + "\x00" + sig).encode("utf-8")).hexdigest()[:40]

    def _path(self, text: str, sig: str) -> Path:
        return self.dir / f"{self.key(text, sig)}.json"

    def get(self, text: str, sig: str) -> Optional[list]:
        p = self._path(text, sig)
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            chunks = data.get("chunks")
            if not isinstance(chunks, list) or not chunks or data.get("text") != norm(text):
                raise ValueError("bad entry")
            try:
                os.utime(p, None)                              # LRU: recently used
            except OSError:
                pass
            self.hits += 1
            return chunks
        except (OSError, ValueError):
            self.misses += 1
            return None

    def put(self, text: str, sig: str, chunks: list) -> bool:
        if not cacheable(text) or not plausible(text, chunks):
            return False
        p = self._path(text, sig)
        with self._lock:
            try:
                self.dir.mkdir(parents=True, exist_ok=True)
                tmp = p.with_suffix(".tmp")
                tmp.write_text(json.dumps({"text": norm(text), "sig": sig, "chunks": list(chunks),
                                           "made": int(time.time())}), encoding="utf-8")
                tmp.replace(p)
            except OSError:
                return False
            self._trim()
        return True

    def _trim(self) -> None:
        try:
            files = sorted(self.dir.glob("*.json"), key=lambda f: f.stat().st_mtime)
        except OSError:
            return
        total = sum(f.stat().st_size for f in files)
        while files and (len(files) > self.max_items or total > self.max_bytes):
            f = files.pop(0)                                   # least recently used first
            try:
                total -= f.stat().st_size
                f.unlink()
            except OSError:
                pass


_last_filler = {"text": None}


def pick_filler(cache: PhraseCache, sig: str, rng=random) -> Optional[tuple]:
    """(text, chunks) of a cached filler, never the same one twice in a row; None if none is cached yet."""
    ready = [(t, c) for t in FILLERS if (c := cache.get(t, sig))]
    if not ready:
        return None
    choices = [x for x in ready if x[0] != _last_filler["text"]] or ready
    text, chunks = rng.choice(choices)
    _last_filler["text"] = text
    return text, chunks


def warm_fillers(cache: PhraseCache, sig: str, synth: Callable[[str], Optional[list]]) -> int:
    """Make the fillers that are not cached yet (synth(text) -> base64 chunks or None). Returns how many were made."""
    made = 0
    for t in FILLERS:
        if cache.get(t, sig) is None:
            chunks = synth(t)
            if chunks and cache.put(t, sig, chunks):
                made += 1
    return made


def parse_sse_audio(lines: Iterable[str]) -> Optional[list]:
    """lucy_audio SSE lines -> the base64 audio chunks, or None if the stream did not finish cleanly."""
    chunks, done = [], False
    for line in lines:
        line = line.strip()
        if not line.startswith("data: "):
            continue
        payload = line[6:]
        if payload == "[DONE]":
            done = True
            break
        try:
            ev = json.loads(payload)
        except ValueError:
            continue
        kind = ev.get("type")
        if kind == "speech.audio.delta" and ev.get("audio"):
            chunks.append(ev["audio"])
        elif kind == "speech.audio.done":
            done = True
            break
        elif kind == "error":
            return None
    return chunks if done and chunks else None
