"""Internal consistency (plan V7 F): the "why" layer, the "Benny" metric, the self-correction loop. Rules only.

F1 why        At DECISION time, the words she said right before a tool call are recorded as her reason (with the
              tool and a short version of its arguments). When the user asks "why did you do that?", the recorded
              reasons of this chat ride along late, and she answers from them; if none was recorded she says so
              instead of making one up afterwards (a reason invented later is a phantom, B1). The user's choice:
              only on request, no button.
F2 mood       A soft guess at the user's mood from his own messages: length vs his usual, "!!!" / "???", CAPS, how
              fast he answers, corrections, and the emotion stickers / emoji he sends to react to what she does.
              It may change TONE and LENGTH only, never facts, advice or honesty (the note says so). On by default
              (the user's choice), switch and reset in Settings > Thoughts, the current guess is shown there.
F3 checking   When he disputes something ("that's wrong", "that's outdated", "not anymore"), one harness note asks
              her to check the source now, say which she trusts and why, and update or mark the memory as disputed
              (memory tools) - never a silent overwrite. At most once per turn; skipped under heavy load (F4).
"""
from __future__ import annotations

import json
import re
import threading
import time
from collections import deque
from pathlib import Path
from typing import Deque, Dict, List, Optional

NOTE = "[Harness note - internal, do not mention or quote it] "

# ------------------------------------------------------------------------------------------------ F1 why
_WHY_ASK = re.compile(r"\b(why (did|do|would|are|were) you|why'?d you|what made you|how come you|why (that|this|"
                      r"those|it)\b|what was your reason|why not)\b", re.IGNORECASE)
_SENT_END = re.compile(r"(?<=[.!?])\s+")
MAX_WHY = 40


def reason_from(said: str) -> str:
    """The last one or two sentences she said before the call (her reason in her own words), or ""."""
    s = " ".join(str(said or "").split())
    if not s:
        return ""
    parts = [p for p in _SENT_END.split(s) if p.strip()]
    out = " ".join(parts[-2:])
    return out[-300:]


class WhyLog:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.Lock()

    def _load(self) -> dict:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def add(self, session: Optional[str], tool: str, args: str, reason: str, ts: Optional[float] = None) -> None:
        if not session:
            return
        with self._lock:
            d = self._load()
            items = d.setdefault(session, [])
            items.append({"ts": ts or time.time(), "tool": str(tool)[:60], "args": str(args or "")[:120],
                          "reason": str(reason or "")[:300]})
            d[session] = items[-MAX_WHY:]
            if len(d) > 200:                                   # keep the newest 200 chats
                for k in sorted(d, key=lambda k: d[k][-1]["ts"] if d[k] else 0)[:len(d) - 200]:
                    d.pop(k, None)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(d), encoding="utf-8")

    def recent(self, session: Optional[str], n: int = 6) -> List[dict]:
        return list((self._load().get(session or "") or [])[-n:])


def why_note(question: str, entries: List[dict]) -> str:
    if not _WHY_ASK.search(question or ""):
        return ""
    if not entries:
        return (NOTE + "The user asks why you did something. You recorded no reason in this chat; say honestly that you "
                "did not note one at the time, and do not invent one now.")
    lines = []
    for e in entries:
        when = time.strftime("%H:%M", time.localtime(e["ts"]))
        said = e["reason"] or "(you said nothing before it)"
        lines.append(f"- {when} {e['tool']}({e['args']}): \"{said}\"")
    return (NOTE + "The user asks why you did something. These are the reasons you gave AT THE TIME (your own words, "
            "newest last). Answer from them in your own voice; where a step has no reason, say so instead of inventing "
            "one:\n" + "\n".join(lines))


# ------------------------------------------------------------------------------------------------ F2 mood
STICKER_MOOD = {"angry": "frustrated", "annoyed": "frustrated", "disgusted": "frustrated", "disappointed": "frustrated",
                "jealous": "frustrated", "happy": "happy", "excited": "happy", "grateful": "happy", "loving": "happy",
                "relieved": "happy", "confident": "happy", "smug": "playful", "silly": "playful", "sneaky": "playful",
                "cozy": "relaxed", "hopeful": "relaxed", "shy": "relaxed", "sad": "down", "lonely": "down",
                "tired": "tired", "bored": "tired", "confused": "confused", "panicked": "stressed",
                "scared": "stressed", "shocked": "surprised"}
EMOJI_MOOD = {"😂": "happy", "🤣": "happy", "😆": "happy", "😄": "happy", "😊": "happy", "👍": "happy", "❤": "happy",
              "🥰": "happy", "😍": "happy", "😡": "frustrated", "😠": "frustrated", "🤬": "frustrated", "😤": "frustrated",
              "🙄": "frustrated", "😑": "frustrated", "😢": "down", "😭": "down", "😞": "down", "😴": "tired",
              "🥱": "tired", "🤔": "confused", "😅": "stressed", "😰": "stressed", "😏": "playful", "😜": "playful"}
_STICKER = re.compile(r"^\s*\[sticker:\s*([^\]\n]+?)\.png\s*\]\s*$", re.IGNORECASE)
_CORR = re.compile(r"^\s*(no[,.!]|nope\b|wrong\b|not that\b|i said\b|i meant\b|that'?s not\b|ugh\b)", re.IGNORECASE)
TONE = {"frustrated": "be direct and calm, no fluff, no jokes; fix the problem first",
        "rushed": "be brief and get to the point",
        "happy": "you can be warm and a bit playful", "playful": "you can be playful",
        "relaxed": "a relaxed, friendly tone fits", "down": "be gentle and kind",
        "tired": "keep it short and easy", "confused": "explain step by step, simply",
        "stressed": "be calm and steady, one step at a time", "surprised": "acknowledge it, then explain"}


class MoodMeter:
    """Per chat: the last few messages -> a guess with a confidence. In memory; Settings shows and resets it."""

    def __init__(self, clock=time.time):
        self.clock = clock
        self._msgs: Dict[str, Deque[tuple]] = {}
        self._avg_len: Dict[str, float] = {}
        self.last: Dict[str, dict] = {}

    def reset(self) -> None:
        self._msgs.clear()
        self._avg_len.clear()
        self.last.clear()

    def observe(self, session: Optional[str], text: str) -> dict:
        key = session or "_"
        now, t = self.clock(), str(text or "")
        q = self._msgs.setdefault(key, deque(maxlen=6))
        gap = now - q[-1][0] if q else None
        q.append((now, t))
        votes: Dict[str, float] = {}
        why: List[str] = []
        m = _STICKER.match(t)
        if m:
            name = m.group(1).strip().lower()
            mood = STICKER_MOOD.get(name) or STICKER_MOOD.get(name.split("_")[0])
            if mood:
                votes[mood] = votes.get(mood, 0) + 2.0
                why.append(f"sent the '{m.group(1)}' sticker")
        for ch, mood in EMOJI_MOOD.items():
            if ch in t:
                votes[mood] = votes.get(mood, 0) + 1.0
                why.append(f"used {ch}")
        if not m:
            avg = self._avg_len.get(key)
            ln = len(t)
            self._avg_len[key] = ln if avg is None else avg * 0.8 + ln * 0.2
            if t.count("!") >= 2 and _CORR.search(t):
                votes["frustrated"] = votes.get("frustrated", 0) + 1.5
                why.append("a sharp correction")
            elif _CORR.search(t):
                votes["frustrated"] = votes.get("frustrated", 0) + 0.8
                why.append("corrected you")
            if re.search(r"\?{2,}|!{3,}", t):
                votes["frustrated"] = votes.get("frustrated", 0) + 0.7
                why.append("'???' / '!!!'")
            letters = [c for c in t if c.isalpha()]
            if len(letters) >= 8 and sum(c.isupper() for c in letters) / len(letters) > 0.7:
                votes["frustrated"] = votes.get("frustrated", 0) + 1.0
                why.append("CAPS")
            if avg and ln < avg * 0.35 and gap is not None and gap < 25:
                votes["rushed"] = votes.get("rushed", 0) + 1.0
                why.append("short, quick replies")
        if not votes:
            guess = {"mood": "neutral", "confidence": 0.0, "why": []}
        else:
            mood, score = max(votes.items(), key=lambda kv: kv[1])
            guess = {"mood": mood, "confidence": round(min(0.9, 0.3 + 0.2 * score), 2), "why": why[:4]}
        prev = self.last.get(key)
        if guess["mood"] == "neutral" and prev and now - prev.get("at", 0) < 600:
            guess = dict(prev, confidence=round(prev["confidence"] * 0.7, 2))   # a mood fades, it does not vanish
        guess["at"] = now
        self.last[key] = guess
        return guess


def mood_note(guess: dict) -> str:
    if not guess or guess.get("mood") in (None, "neutral") or guess.get("confidence", 0) < 0.45:
        return ""
    return (NOTE + f"A soft guess at the user's mood right now: {guess['mood']} (confidence {guess['confidence']}; "
            f"from: {', '.join(guess.get('why') or [])}). Let it shape your TONE and LENGTH only: "
            f"{TONE.get(guess['mood'], 'match it lightly')}. Never change facts, advice or your honesty to please "
            "him, and do not mention this guess.")


# ------------------------------------------------------------------------------------------------ F3 checking
_DISPUTE = re.compile(r"\b(that'?s (not true|wrong|outdated|old|incorrect)|(it|this|that) (is|was) (wrong|outdated)|"
                      r"not anymore|no longer (true|the case)|you('re| are) wrong|out of date|that changed|"
                      r"you remembered (it )?wrong|wrong (info|information|memory))\b", re.IGNORECASE)


def dispute_note(text: str) -> str:
    if not _DISPUTE.search(text or ""):
        return ""
    return (NOTE + "The user says something you said or remembered is wrong or outdated. Check it now: look at the "
            "source again (a tool, the file, recall_memory), then say plainly which you now trust and why. If a stored "
            "memory was wrong, fix it with forget + remember (or remember it again marked \"disputed: ...\" when you "
            "cannot tell) - never change a memory silently, and never just agree without checking.")


# ------------------------------------------------------------------------------------------------ settings + singletons
_why: Optional[WhyLog] = None
_mood = MoodMeter()


def settings_path() -> Path:
    from lucy import paths
    return Path(paths.RUNTIME) / "data" / "consistency.json"


def mood_enabled() -> bool:
    try:
        return bool(json.loads(settings_path().read_text(encoding="utf-8")).get("mood", True))
    except (OSError, ValueError):
        return True                                            # on from the start (the user's choice)


def set_mood_enabled(on: bool) -> None:
    p = settings_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"mood": bool(on)}), encoding="utf-8")
    if not on:
        _mood.reset()


def why_log() -> WhyLog:
    global _why
    if _why is None:
        from lucy import paths
        _why = WhyLog(Path(paths.RUNTIME) / "data" / "why.json")
    return _why


def mood() -> MoodMeter:
    return _mood
