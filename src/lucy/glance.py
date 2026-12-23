"""Show her (plan V8 phase H): one camera frame goes to the vision model, once, and is gone.

The normal attachment route saves every file it receives (runtime/tmp, the Library, the chat history). A camera frame must
never be saved, so it has its own path: the frame arrives as a data URL, is checked in memory, goes into ONE request to the
model and is dropped. This module has no file, database, library or session access on purpose (tests/test_glance.py reads the
source to make sure it stays that way) and never logs the picture, only how big it was.

Pure logic here (checking, message building, reading the answer); the HTTP route is src/lucy/server/routes_vision.py.
"""
from __future__ import annotations

import base64
import binascii
import re
from typing import Any

MAX_IMAGE_BYTES = 2_500_000                     # a 960 px JPEG frame is about 100 KB; this is far above any real frame
MAX_DATA_URL_CHARS = int(MAX_IMAGE_BYTES * 4 / 3) + 200
MAX_QUESTION_CHARS = 500
DEFAULT_QUESTION = "This is a picture from my camera right now. Tell me briefly what you see."
_DATA_URL = re.compile(r"^data:(image/(?:jpeg|png|webp));base64,([A-Za-z0-9+/=\s]+)$")

_MAGIC = {
    "image/jpeg": lambda b: b[:3] == b"\xff\xd8\xff",
    "image/png": lambda b: b[:8] == b"\x89PNG\r\n\x1a\n",
    "image/webp": lambda b: b[:4] == b"RIFF" and b[8:12] == b"WEBP",
}


class BadImage(ValueError):
    """The picture is not something to send to the model. The message is safe to show to the user."""


def check_image(data_url: Any) -> str:
    """Return the data URL (unchanged, whitespace removed) if it is a real, small JPEG / PNG / WebP, else raise BadImage."""
    if not isinstance(data_url, str) or not data_url:
        raise BadImage("No picture was sent.")
    if len(data_url) > MAX_DATA_URL_CHARS:
        raise BadImage("The picture is too big. Camera frames are scaled down before they are sent; try again.")
    m = _DATA_URL.match(data_url.strip())
    if not m:
        raise BadImage("Only JPEG, PNG or WebP pictures can be shown.")
    mime, payload = m.group(1), re.sub(r"\s+", "", m.group(2))
    try:
        raw = base64.b64decode(payload, validate=True)
    except (binascii.Error, ValueError):
        raise BadImage("The picture could not be read (bad encoding).") from None
    if len(raw) > MAX_IMAGE_BYTES:
        raise BadImage("The picture is too big. Camera frames are scaled down before they are sent; try again.")
    if len(raw) < 12 or not _MAGIC[mime](raw):
        raise BadImage("The picture is not a real " + mime.split("/")[1].upper() + " image.")
    return f"data:{mime};base64,{payload}"


def clean_question(q: Any) -> str:
    """The optional question, trimmed to one short plain text; the default when empty."""
    text = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", " ", q if isinstance(q, str) else "").strip()
    return text[:MAX_QUESTION_CHARS] if text else DEFAULT_QUESTION


def build_messages(persona: str, question: str, data_url: str) -> list[dict[str, Any]]:
    system = (persona.strip() + "\n\n" if persona else "") + (
        "[Harness note - internal] The user pressed \"Show her\": the picture comes from their camera right now. Answer what they "
        "asked about it, briefly and in your own voice. The picture is not saved anywhere and is not part of any chat; "
        "do not claim to remember it later.")
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": [{"type": "text", "text": question}, {"type": "image_url", "image_url": {"url": data_url}}]},
    ]


def reply_text(resp_json: Any) -> str:
    """The model's answer from an OpenAI-style response, or '' when there is none."""
    try:
        msg = resp_json["choices"][0]["message"]
        content = msg.get("content")
    except (KeyError, IndexError, TypeError, AttributeError):
        return ""
    if isinstance(content, list):                                   # some servers answer with parts
        content = " ".join(p.get("text", "") for p in content if isinstance(p, dict))
    return content.strip() if isinstance(content, str) else ""
