"""Live drawing (plan V9 I): she draws by writing SVG inside a ```canvas block, and the chat page draws each shape as
it arrives (ui/chat.js, LucyDrawing). The drawing is part of the reply, so it is saved, replayed and synced with it.

These instructions are only added when a drawing is wanted, so every other prompt stays as it was.
"""
import re

_ASKS = re.compile(r"\b(draw|sketch|doodle|illustrate)\b|\bdrawing of\b|\blive canvas\b", re.IGNORECASE)

HINT = (
    "[LIVE DRAWING]: to draw in the chat, write one short line, then the picture as SVG in a ```canvas block, then a "
    "one-line caption. The user watches it appear shape by shape. The picture itself needs no tool or file (stickers still go through their tool).\n"
    "```canvas\n"
    '<svg viewBox="0 0 400 300">\n'
    '<rect width="400" height="300" fill="#0b1d3a"/>\n'
    '<circle cx="320" cy="60" r="28" fill="#fdf6c9"/>\n'
    "</svg>\n"
    "```\n"
    "One complete shape per line, from the back (sky, ground) to the front (details). Allowed: rect, circle, ellipse, "
    "line, polyline, polygon, path, text, g, linearGradient, radialGradient, stop. Plain attributes only: no style, "
    "script, links or images. Use 20 to 80 shapes. To change a drawing, send the whole new one."
)


def hint(user_message: str, last_reply: str = "") -> str:
    """The instructions, or "" when this message is not about a drawing."""
    return HINT if _ASKS.search(user_message or "") or "```canvas" in (last_reply or "") else ""
