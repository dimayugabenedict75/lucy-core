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
        if self._task is not None and not self._task.done():
            self._task.cancel()
        if self.started and self.end_stream:
            try:
                self.end_stream()
            except Exception:                          # noqa: BLE001
                pass
