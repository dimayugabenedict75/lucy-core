"""Presence (plan V7 E): where Lucy is in the user's day and room. One short LATE line each, only when useful.

E1 time passed. Lucy: "Instead of just knowing what time it is, I want to know how long it's been since we last talked."
    time_note(now, last_here, last_any) -> "" or one line: the gap since the last message in THIS chat (from 45 min on),
    or since the user last talked to her at all (a new chat after hours or days), with the part of the day.
E2 the room as her mood (input direction; V6 F built the output: her mood -> lights). Lucy: "if the room is 'Cool
    Blue', my personality should subtly lean toward a calmer, more focused state."
    room_note(state, table) -> "" or one line from the scene / colour / fan profile the USER chose. Never from a scene
    the mood link set (her own choice): that loop (her mood -> lights -> her mood) would feed itself.
Both are hints for tone, never facts to report; the time line uses real timestamps (no guessing, like B2).
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Optional

NOTE = "[Harness note - internal, do not mention or quote it] "

# E2: words in a scene / profile name or a colour -> a tone. Users can override in runtime/data/room.json "tone_map".
TONE_MAP = {"focus": "calm and focused", "work": "calm and focused", "code": "calm and focused",
            "night": "soft and quiet", "sleep": "soft and quiet", "relax": "relaxed and warm", "chill": "relaxed and warm",
            "break": "relaxed and a little playful", "party": "playful and bright", "game": "energetic and playful",
            "quiet": "calm", "silent": "calm", "performance": "energetic",
            "blue": "calm and focused", "cyan": "calm and focused", "teal": "calm and focused",
            "purple": "playful", "pink": "playful", "magenta": "playful",
            "red": "warm and energetic", "orange": "warm and energetic", "amber": "warm and cosy", "warm": "warm and cosy",
            "green": "fresh and easy-going"}


def _period(dt: datetime) -> str:
    h = dt.hour
    return "night" if h < 5 or h >= 22 else "morning" if h < 12 else "afternoon" if h < 17 else "evening"


def _span(seconds: float) -> str:
    m = seconds / 60
    if m < 90:
        return f"about {round(m)} minutes"
    h = m / 60
    if h < 36:
        return f"about {round(h)} hours"
    d = h / 24
    return f"about {round(d)} days" if d < 14 else f"about {round(d / 7)} weeks"


def time_note(now: float, last_here: Optional[float], last_any: Optional[float]) -> str:
    """One line about time passed, or "" when nothing is worth saying (a normal back-and-forth)."""
    period = _period(datetime.fromtimestamp(now))
    if last_here and now - last_here >= 45 * 60:
        return (NOTE + f"Time passed: {_span(now - last_here)} since the user's last message in this chat; it is "
                f"{period} now. Pick up naturally (a long gap is different from a few minutes); do not recite this.")
    if not last_here and last_any and now - last_any >= 3 * 3600:
        return (NOTE + f"Time passed: {_span(now - last_any)} since the user last talked with you; it is {period} now.")
    return ""


def tone_for(name: str, table: Optional[dict] = None) -> str:
    t = {**TONE_MAP, **(table or {})}
    low = str(name or "").lower()
    for word, tone in t.items():
        if re.search(rf"\b{re.escape(word.lower())}", low):
            return tone
    return ""


def room_note(state: dict, table: Optional[dict] = None) -> str:
    """state: {"scene", "scene_by" ("user" | "mood"), "color", "fan_profile", "enabled"}. One line or ""."""
    if not state or state.get("enabled") is False:
        return ""
    parts, tone = [], ""
    if state.get("scene_by") == "user" and (state.get("scene") or state.get("color")):
        label = state.get("scene") or state.get("color")
        from lucy.untrusted import clean_line                       # names come from OpenRGB (I1)
        parts.append(f"lights '{clean_line(label, 40)}'")
        tone = tone_for(label, table) or tone_for(state.get("color", ""), table)
    if state.get("fan_profile"):
        from lucy.untrusted import clean_line
        parts.append(f"fans '{clean_line(state['fan_profile'], 40)}'")
        tone = tone or tone_for(state["fan_profile"], table)
    if not tone:
        return ""
    return (NOTE + f"The room right now (the user's choice): {', '.join(parts)}. Let it colour your tone a little "
            f"({tone}); never your facts, and do not mention it unless asked.")
