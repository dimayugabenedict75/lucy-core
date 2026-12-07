"""Lucy controls her face (plan V4 phase 2): emotion / gesture tags in her replies, and the prompt that teaches them.

    [emotion:happy]   [gesture:nod]

The tags are cut out of the reply on the live token stream (AvatarTagFilter), so they are never shown and never
spoken; each one becomes an action ({"emotion": "happy"} / {"gesture": "nod"}) that fires when the part of the reply
that holds it starts to PLAY (speech_pipeline marks the piece; chat.js times it to the audio). Unknown names are
mapped to the nearest emotion she has, or dropped. The `avatar_act` tool covers what tags do not (expression
toggles, holding an emotion, where she looks). No FastAPI here; tests run anywhere.
"""
from __future__ import annotations

import re
from typing import List, Optional, Tuple

# the bridge's built-in emotions and gestures (lucy_avatar/src/config.rs default_emotions, api.rs GESTURES)
EMOTIONS = ("neutral", "happy", "joy", "laugh", "sad", "cry", "angry", "surprised", "shy", "love", "dizzy",
            "playful", "pout", "smug", "thinking")
GESTURES = ("nod", "shake", "tilt", "bounce", "jump", "think", "lookaway", "wave")
# what small models write instead
SYNONYMS = {
    "excited": "joy", "glad": "happy", "smile": "happy", "smiling": "happy", "cheerful": "happy", "content": "happy",
    "laughing": "laugh", "lol": "laugh", "amused": "laugh", "crying": "cry", "tears": "cry", "upset": "sad",
    "sorry": "sad", "mad": "angry", "annoyed": "pout", "grumpy": "pout", "sulky": "pout", "shocked": "surprised",
    "surprise": "surprised", "wow": "surprised", "scared": "surprised", "embarrassed": "shy", "blush": "shy",
    "blushing": "shy", "flustered": "shy", "loving": "love", "affectionate": "love", "heart": "love",
    "confused": "dizzy", "teasing": "playful", "cheeky": "playful", "proud": "smug", "confident": "smug",
    "curious": "thinking", "thoughtful": "thinking", "hmm": "thinking", "calm": "neutral", "normal": "neutral",
    "nodding": "nod", "yes": "nod", "no": "shake", "headshake": "shake", "waving": "wave", "hello": "wave",
    "bye": "wave", "hop": "bounce", "look away": "lookaway", "look_away": "lookaway",
}
# "sticker" too (V5 C): with the avatar open there are no stickers, and a sticker she writes out as text
# ("[sticker:happy]") becomes that face instead of showing up in the chat.
_TAG = re.compile(r"\[\s*(emotion|gesture|emote|mood|sticker)\s*[:=]\s*([A-Za-z _\-]{1,24}?)\s*\]", re.IGNORECASE)
_MAX_TAG = 40                      # an "[" that does not close within this many characters is just text


def normalize(kind: str, name: str) -> Optional[str]:
    n = re.sub(r"[\s_\-]+", " ", (name or "").strip().lower())
    n = SYNONYMS.get(n, n).replace(" ", "")
    if kind == "gesture":
        n = SYNONYMS.get(n, n)
        return n if n in GESTURES else None
    return n if n in EMOTIONS else None


def _action(kind: str, name: str) -> Optional[dict]:
    kind = kind.lower()
    if kind in ("emotion", "emote", "mood", "sticker"):
        n = normalize("emotion", name)
        return {"emotion": n} if n else None
    n = normalize("gesture", name)
    if n:
        return {"gesture": n}
    e = normalize("emotion", name)                     # "[gesture:happy]": she meant an emotion
    return {"emotion": e} if e else None


class AvatarTagFilter:
    """Cuts tags out of a token stream. feed(delta) -> (text to show/speak, actions); flush() at the end.
    A tag split over several tokens ("[emo" "tion:ha" "ppy]") is held back until it closes."""

    def __init__(self) -> None:
        self.hold = ""

    def feed(self, delta: str) -> Tuple[str, List[dict]]:
        if not delta:
            return "", []
        buf = self.hold + delta
        self.hold = ""
        out, acts, i = [], [], 0
        while i < len(buf):
            j = buf.find("[", i)
            if j < 0:
                out.append(buf[i:])
                break
            out.append(buf[i:j])
            k = buf.find("]", j)
            if k < 0:
                tail = buf[j:]
                if len(tail) < _MAX_TAG and "\n" not in tail:
                    self.hold = tail                    # maybe a tag still arriving
                else:
                    out.append(tail)
                break
            m = _TAG.fullmatch(buf[j:k + 1])
            if m:
                a = _action(m.group(1), m.group(2))
                if a:
                    acts.append(a)
                i = k + 1
                done = "".join(out)
                if i < len(buf) and buf[i] == " " and (done == "" or done.endswith((" ", "\n"))):
                    i += 1                              # "Yay! [emotion:joy] Let's" -> one space, not two
            else:
                out.append(buf[j])                      # an ordinary "[": keep it, look further
                i = j + 1
        return "".join(out), acts

    def flush(self) -> Tuple[str, List[dict]]:
        text, self.hold = self.hold, ""
        m = _TAG.fullmatch(text.strip()) if text else None
        if m:
            a = _action(m.group(1), m.group(2))
            return "", [a] if a else []
        return text, []


def strip_tags(text: str) -> str:
    """Remove every tag from a finished text (history, titles, the saved message)."""
    return _TAG.sub("", text or "")


def prompt_block(model_id: str = "") -> str:
    """The system note shown while Lucy Avatar is open. The 4B ("the rebel") is told to be livelier."""
    lively = "4b" in (model_id or "").lower()
    how_often = ("Show your feelings freely: most replies can carry one emotion tag, and a gesture when it fits."
                 if lively else
                 "Use a tag when the moment really has a feeling in it; many plain answers need none.")
    return (
        "LUCY AVATAR: the user can SEE you right now as an animated character, and your voice moves her lips. "
        "You can change your face while you talk by writing a tag at the point where the feeling starts:\n"
        f"  [emotion:NAME]  NAME = {', '.join(EMOTIONS)}\n"
        f"  [gesture:NAME]  NAME = {', '.join(GESTURES)}\n"
        "The tags are never shown or spoken. At most one emotion and one gesture per reply, placed right before "
        "the words they go with (\"[emotion:surprised] Wait, really?\"). " + how_often + " "
        "For things tags cannot do (crying or blushing that stays, Gaming or Waving toggles, holding an emotion, "
        "looking somewhere, back to neutral) use the avatar_act tool. Never describe the tags or the avatar "
        "mechanics in words; just be expressive.")
