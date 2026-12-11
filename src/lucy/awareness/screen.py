"""Seeing the screen (plan V6 phase H): grab, a tiny fingerprint, and "look, describe, delete".

  grab()            the whole virtual screen (an ultrawide or several monitors), shrunk to MAX_W pixels wide
  fingerprint(img)  a 64-bit difference hash: two pictures that look alike give nearly the same number
  changed(a, b)     True when the screen really changed (not a blinking cursor or a clock)
  look(...)         save the picture to runtime/tmp, ask the model what is on it, DELETE the picture, return the text

The user's decisions (session 8): on demand ("what's on my screen?") plus an optional watch mode; no app is excluded;
pictures are never kept, only her words about them. Watch mode pauses while a fullscreen game runs (the GPU belongs to
the game) and while the model is busy or asleep (it never wakes the model).
"""
from __future__ import annotations

import time
import uuid
from pathlib import Path
from typing import Awaitable, Callable, Optional

MAX_W = 1600                       # an ultrawide 3440x1440 becomes 1600x670: enough to read windows, cheap to see
CHANGE_BITS = 10                   # of 64: below this the screen counts as unchanged

ASK_PROMPT = ("This is the user's screen right now (it may be an ultrawide used as two screens). Describe what is on "
              "it: the apps, what is in them, what the user seems to be doing. Be concrete and short.")
WATCH_PROMPT = ("This is the user's screen right now. In ONE short sentence: what is the user doing? Name the main "
                "apps and what is in them (e.g. 'Coding api.py in VS Code with a YouTube video on the right'). If you "
                "cannot tell, say 'unclear'.")


def grab(max_w: int = MAX_W):
    """PIL image of every monitor together, shrunk to max_w wide. Raises on systems without a screen."""
    from PIL import ImageGrab
    img = ImageGrab.grab(all_screens=True)
    if img.width > max_w:
        img = img.resize((max_w, max(1, round(img.height * max_w / img.width))))
    return img.convert("RGB")


def fingerprint(img) -> int:
    """64-bit dHash: grayscale 9x8, one bit per left/right brightness step."""
    small = img.convert("L").resize((9, 8))
    px = list(small.tobytes())                                # one byte per pixel (mode L)
    bits = 0
    for row in range(8):
        for col in range(8):
            bits = (bits << 1) | (1 if px[row * 9 + col] > px[row * 9 + col + 1] else 0)
    return bits


def changed(a: Optional[int], b: int, bits: int = CHANGE_BITS) -> bool:
    return a is None or bin(a ^ b).count("1") >= bits


async def look(describe: Callable[[str, str], Awaitable[str]], tmp_dir: Path, prompt: str = ASK_PROMPT,
               img=None, grabber: Optional[Callable] = None) -> str:
    """Grab (unless given), ask the model, and always delete the picture afterwards."""
    import asyncio
    if img is None:
        img = await asyncio.to_thread(grabber or grab)         # looked up now (tests replace grab)
    tmp_dir = Path(tmp_dir)
    tmp_dir.mkdir(parents=True, exist_ok=True)
    path = tmp_dir / f"look-{time.strftime('%H%M%S')}-{uuid.uuid4().hex[:6]}.jpg"
    try:
        img.save(path, format="JPEG", quality=85)
        return str(await describe(str(path), prompt) or "").strip()
    finally:
        try:
            path.unlink()                                         # never kept (the user's choice)
        except OSError:
            pass
