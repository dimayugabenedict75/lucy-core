"""Voice mode without gaps: the reply's text and its speech run side by side (plan: voice streaming, session 6).

Before: every finished sentence was spoken INSIDE the text loop. While one sentence was being synthesized the text
stopped streaming, the next sentence's synthesis could only start after that, and the player was told "end of
speech" after every sentence, so it went silent and had to pre-buffer again. Each sentence also paid the TTS
start-up cost (text encoding + the first audio frames) while nothing was playing: that is the choppiness.

Now:
  * feed(text) only collects text; finished pieces go into a queue and the text keeps streaming.
  * ONE worker speaks the queue in order (one TTS stream at a time, so the GPU is not split further). While piece N
    plays, piece N+1 is already being synthesized, so it is ready before N ends.
  * Pieces are bigger: the first is the first sentence (starts talking quickly), later ones gather sentences until
    MIN_CHARS (fewer start-ups, more natural sentence melody).
  * The player hears "end of speech" once, after the last piece, so it never re-buffers between sentences.
  * A barge-in (is_hushed) drops whatever is still queued.
  * mark(action) (V4 phase 2: an avatar emotion / gesture) rides along at its place in the text; when the piece that
    holds it is about to be spoken, the action comes out of pending()/finish() as a dict, right before that piece's
    audio, so the face changes with the words.
No FastAPI here: chat_engine passes the synth / end functions (tests pass fakes).
"""
from __future__ import annotations

import asyncio
import logging
import re
from typing import AsyncIterator, Callable, List, Optional

log = logging.getLogger("lucy.core.speech")

# Measured on this PC (2026-12-01 log): every piece costs ~1.9 s before its first sound plus a slow second event
# (~2.4 s of no progress), while steady synthesis runs at 0.73x real time (gains only ~0.25 s per second of audio).
# So a piece has to be long (~200+ characters) to earn back its start-up; short pieces = a chop at every join.
# Stream settings sent to lucy_audio with every piece (V5 A2, voice bench 2026-12-05 on the RX 9060 XT): 16 codec frames
# (1.28 s of audio) per event, 2 held back (the decoder is causal; 16/2 needed only 50 ms of lead after the C++ fixes),
# and a FIRST event of 12 frames with nothing held back: the same 0.96 s first chunk as 16/4 (which needed ~400 ms of
# lead), about 4 frames (~0.25 s) sooner. 16/2+10 (bench 3) came 0.35 s sooner but needed 700-1050 ms of lead: its
# 0.64 s first chunk ran dry before the second one. Used by api._tts_stream_options and the voice bench / doctor.
TTS_FRAMES_PER_EVENT = 16
TTS_LOOKAHEAD = 0
TTS_FIRST_FRAMES = 12


def audio_gpu_priority(env=None) -> str:
    """GGML_VK_QUEUE_PRIORITY for lucy_audio (V5 A3): "high" = the voice's GPU work goes ahead of the chat model's
    (Vulkan global priority, if the driver allows it; lucy_audio falls back to normal by itself). LUCY_AUDIO_GPU_PRIORITY
    = normal / high / realtime."""
    import os
    env = os.environ if env is None else env
    v = str(env.get("LUCY_AUDIO_GPU_PRIORITY") or "high").strip().lower()
    return v if v in ("high", "realtime") else ""


def audio_env(env=None) -> dict:
    """The environment lucy_audio is started with (Lucy's voice server and the voice bench)."""
    import os
    out = dict(os.environ if env is None else env)
    out["GGML_VK_QUEUE_PRIORITY"] = audio_gpu_priority(out)
    return out


def tts_stream_options(env=None) -> dict:
    """The "options" sent with every piece: Lucy's setting, or LUCY_TTS_FRAMES_PER_EVENT / LUCY_TTS_LOOKAHEAD."""
    import os
    env = os.environ if env is None else env
    out = {"stream_frames_per_event": TTS_FRAMES_PER_EVENT, "stream_lookahead_margin": TTS_LOOKAHEAD,
           "stream_first_frames_per_event": TTS_FIRST_FRAMES}
    for key, name in (("stream_frames_per_event", "LUCY_TTS_FRAMES_PER_EVENT"),
                      ("stream_lookahead_margin", "LUCY_TTS_LOOKAHEAD"),
                      ("stream_first_frames_per_event", "LUCY_TTS_FIRST_FRAMES")):
        v = str(env.get(name) or "").strip()
        if v.isdigit() and (key != "stream_frames_per_event" or int(v) > 0):
            out[key] = int(v)
    if not out["stream_first_frames_per_event"]:          # 0 = all events the same size: don't send it
        out.pop("stream_first_frames_per_event")
    return out


MIN_CHARS = 240          # later pieces: gather sentences until at least this long
MAX_CHARS = 560          # ... cut at a comma / space beyond this (the server splits text above 600 itself)
FIRST_MIN_CHARS = 2      # the first piece: the first sentence, however short ("Sure!")
# a sentence ends at . ! ? (and the CJK ones) FOLLOWED by whitespace: "3." of "3.14" is not an end, and the last
# sentence of a reply is spoken by flush() / finish() anyway
_MARK = re.compile(r"\x00(\d+)\x00")
_END = re.compile(r"[。．！？.!?…]+[\"'”’)\]]*(?=\s)|\n")


def _last_end(text: str) -> int:
    """Index just after the last sentence end in text, or -1."""
    last = -1
    for m in _END.finditer(text):
        last = m.end()
    return last


def _first_end(text: str) -> int:
    m = _END.search(text)
    return m.end() if m else -1


async def with_idle_ticks(source, interval: float = 0.05):
    """Yield the items of the async iterable `source`, plus None whenever `interval` seconds pass without one.

    V5 A2: the voice's audio chunks used to leave the server only when the chat loop had something else to send (new
    text). While a tool ran or the model re-read the prompt, finished audio waited on the server and the page ran dry
    (a stutter). With the ticks the chat loop can hand out the audio that is ready at any moment. The source runs in
    its own task (started here, cancelled when the caller stops early), so its items keep their order."""
    q: asyncio.Queue = asyncio.Queue()
    done = object()

    async def pump():
        try:
            async for item in source:
                q.put_nowait((item, None))
        except asyncio.CancelledError:
            raise
        except Exception as e:                         # noqa: BLE001 - handed to the caller below
            q.put_nowait((done, e))
            return
        q.put_nowait((done, None))

    task = asyncio.ensure_future(pump())
    try:
        while True:
            try:
                item, err = await asyncio.wait_for(q.get(), timeout=interval)
            except asyncio.TimeoutError:
                yield None
                continue
            if item is done:
                if err is not None:
                    raise err
                return
            yield item
    finally:
        if not task.done():
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        closer = getattr(source, "aclose", None)
        if closer is not None:
            try:
                await closer()
            except Exception:                          # noqa: BLE001
                pass


def media_line(m: str) -> str:
    """One SSE line for a piece of the voice: inline PCM ("PCM:<base64>", V5 A2), the FIRST chunk of a piece
    ("PCMS:<chars>:<base64>" -> {"pcm", "piece": chars}, V5 B0: the page may wait there, between sentences, when the
    voice is running behind), or a media path (older callers). "pcm" is always the first key (routes_chat's fast path)."""
    import json
    if isinstance(m, str) and m.startswith("PCMS:"):
        chars, _, b64 = m[5:].partition(":")
        return f"data: {json.dumps({'pcm': b64, 'piece': int(chars) if chars.isdigit() else 0})}\n\n"
    if isinstance(m, str) and m.startswith("PCM:"):
        return f"data: {json.dumps({'pcm': m[4:]})}\n\n"
    return f"data: {json.dumps({'media': m})}\n\n"


class SpeechPipeline:
    def __init__(self, synth: Callable[[str], AsyncIterator[str]], *, end_stream: Callable[[], None] | None = None,
                 is_hushed: Callable[[], bool] = lambda: False, min_chars: int = MIN_CHARS,
                 max_chars: int = MAX_CHARS) -> None:
        self.synth, self.end_stream, self.is_hushed = synth, end_stream, is_hushed
        self.min_chars, self.max_chars = min_chars, max_chars
        self.buffer = ""
        self.pieces: List[str] = []                   # what was queued (for tests and logs)
        self._q: asyncio.Queue = asyncio.Queue()
        self._media: asyncio.Queue = asyncio.Queue()
        self._task: Optional[asyncio.Task] = None
        self.started = False
        self._acts: dict = {}
        self._next_act = 0
        self._filler_task: Optional[asyncio.Task] = None
        self.filler_played: Optional[str] = None        # V6 C2: the filler's text, if one was played

    # -- V6 C2: a short cached "Hmm." while she is still reading -----------------------------------------------------
    def start_filler_timer(self, get_filler: Callable[[], Optional[tuple]], after: float) -> None:
        """After `after` seconds, if no piece has gone to the voice yet (she is still reading, or a tool runs) and no
        barge-in happened, put one filler's audio first. get_filler() -> (text, [media lines]) or None."""
        async def later():
            try:
                await asyncio.sleep(after)
                if self.started or self.is_hushed():
                    return
                got = get_filler()
                if not got or self.started:
                    return
                text, media = got
                for m in media:
                    self._media.put_nowait(m)
                self.filler_played = text
            except asyncio.CancelledError:
                pass
        self._filler_task = asyncio.ensure_future(later())

    def _stop_filler(self) -> None:
        if self._filler_task is not None and not self._filler_task.done():
            self._filler_task.cancel()

    # -- text side --------------------------------------------------------------------------------------------------
    def feed(self, text: str) -> None:
        if not text:
            return
        self.buffer += text
        while True:
            piece = self._take()
            if piece is None:
                return
            self._queue(piece)

    def mark(self, action: dict) -> None:
        """An avatar action at the current place in the text (spoken with the piece that holds it)."""
        self._next_act += 1
        self._acts[self._next_act] = action
        self.buffer += f"\x00{self._next_act}\x00"

    def flush(self) -> None:
        """A round ended (tools are about to run): speak what is pending even if it is short."""
        piece = self.buffer.strip()
        self.buffer = ""
        if piece:
            self._queue(piece)

    def _take(self) -> Optional[str]:
        buf = self.buffer
        if not self.started:
            cut = _first_end(buf)
            if cut > 0 and len(buf[:cut].strip()) >= FIRST_MIN_CHARS:
                self.buffer = buf[cut:]
                return buf[:cut].strip()
        else:
            cut = _last_end(buf)
            if cut > 0 and len(buf[:cut].strip()) >= self.min_chars:
                self.buffer = buf[cut:]
                return buf[:cut].strip()
        if len(buf) > self.max_chars:                  # a very long sentence: cut at a comma or a space
            window = buf[:self.max_chars]
            cut = max(window.rfind(", "), window.rfind("; "), window.rfind(": "))
            cut = cut + 1 if cut > self.max_chars // 3 else window.rfind(" ")
            if cut > 0:
                self.buffer = buf[cut:]
                return buf[:cut].strip()
        return None

    def _queue(self, piece: str) -> None:
        if not piece:
            return
        self.pieces.append(piece)
        self.started = True
        self._stop_filler()                              # her own words are coming: no filler any more
        self._q.put_nowait(piece)
        if self._task is None:
            self._task = asyncio.ensure_future(self._work())

    # -- speech side ------------------------------------------------------------------------------------------------
    async def _work(self) -> None:
        while True:
            piece = await self._q.get()
            if piece is None:
                return
            if self.is_hushed():
                continue                               # barge-in: drop the rest
            for n in _MARK.findall(piece):             # avatar actions first: they start with this piece
                act = self._acts.pop(int(n), None)
                if act:
                    self._media.put_nowait(act)
            piece = " ".join(_MARK.sub(" ", piece).split())
            if not piece:
                continue
            try:
                async for media in self.synth(piece):
                    if media:
                        self._media.put_nowait(media)
            except Exception as e:                     # noqa: BLE001 - a TTS hiccup must not end the reply
                log.warning(f"speech piece failed: {e}")

    def pending(self) -> list:
        """Media paths (browser playback mode) and avatar actions (dicts) produced so far, without waiting."""
        out = []
        while not self._media.empty():
            out.append(self._media.get_nowait())
        return out

    async def finish(self) -> AsyncIterator[str]:
        """End of the reply: speak the rest, yield media until the worker is done, then end the speech once."""
        self.flush()
        self._stop_filler()
        if self._task is None:
            for m in self.pending():                     # a filler that played although nothing else was said
                yield m
        if self._task is not None:
            self._q.put_nowait(None)
            while not self._task.done():
                try:
                    yield await asyncio.wait_for(self._media.get(), timeout=0.1)
                except asyncio.TimeoutError:
                    continue
            for m in self.pending():
                yield m
        if self.started and self.end_stream:
            try:
                self.end_stream()
            except Exception as e:                     # noqa: BLE001
                log.debug(f"end_stream failed: {e}")

    def cancel(self) -> None:
        """The reply stopped early (error): drop the queue and stop the worker."""
        self._stop_filler()
        if self._task is not None and not self._task.done():
            self._task.cancel()
        if self.started and self.end_stream:
            try:
                self.end_stream()
            except Exception:                          # noqa: BLE001
                pass
