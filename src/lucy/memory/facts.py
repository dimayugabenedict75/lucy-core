"""Facts he states about himself, picked up by rules, without a model (plan V9 J). One value per slot, newest wins.

Only HIS typed words go in: never her replies, mail, web pages or files. The rules are deliberately narrow. A missed
fact costs little (she can still `remember` it); a wrong one is repeated to him as if he had said it.
"""
import re

# A proper name or place: starts with a capital. Case matters here even where the lead-in does not.
_NAME = r"([A-Z][\w'’.&-]*(?: (?:of |de |del )?[A-Z][\w'’.&-]*){0,3})"
_RELATIVES = r"(wife|husband|girlfriend|boyfriend|partner|son|daughter|mom|mum|mother|dad|father|brother|sister|dog|cat)"
_RULES = [
    ("name", rf"(?i:my name is) {_NAME}", "The user's name is {0}.", 5),
    ("home", rf"(?i:i live in) {_NAME}(?: now)?", "The user lives in {0}.", 3),
    ("from", rf"(?i:i(?:'m| am) (?:originally )?from) {_NAME}", "The user is from {0}.", 3),
    ("work", rf"(?i:i work (?:at|for)) {_NAME}(?: now)?", "The user works at {0}.", 3),
    ("birthday", r"(?i:my birthday is(?: on)?) ((?i:(?:\d{1,2}(?:st|nd|rd|th)? (?:of )?)?(?:january|february|march|april|"
                 r"may|june|july|august|september|october|november|december)(?: \d{1,2}(?:st|nd|rd|th)?)?))",
     "The user's birthday is {0}.", 3),
    ("favorite", r"(?i:my favou?rite) ([a-z]+(?: [a-z]+)?) (?i:is) ([^.!?,;:]{2,60}?)", "The user's favourite {0} is {1}.", 3),
    ("relative", rf"(?i:my) (?i:{_RELATIVES})(?:(?i:'s name is)| (?i:is (?:named|called))) {_NAME}",
     "The user's {0} is called {1}.", 3),
]
_LEAD = re.compile(r"^(?:(?:hey|hi|ok|okay|so|and|also|oh|well|lucy|btw|by the way|actually|remember that|fyi)\b[,\s]*)+",
                   re.IGNORECASE)
# Anything that is not a plain statement of his own.
_UNSURE = re.compile(r"[\"“”?`]|^(?:if|when|maybe|imagine|suppose|pretend|say)\b|\b(?:not|never|no longer|used to)\b|n't\b",
                     re.IGNORECASE)
_NOT_A_THING = {"part", "thing", "one", "bit", "of", "is"}


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower().replace("colour", "color")).strip("_")


def extract(message: str) -> list:
    """[{slot, text, importance}] for what this message states. At most one per slot, the last one said."""
    found = {}
    if len(message or "") > 600:                      # long messages are mostly pasted text, not him talking
        return []
    for sentence in re.split(r"(?<=[.!?])\s+|\n+|\s*(?:,? and |,? but |; )(?=(?i:my|i) )", message or ""):
        s = _LEAD.sub("", sentence.strip()).rstrip(" .!")
        if not s or sentence.lstrip().startswith(">") or _UNSURE.search(sentence):
            continue
        for kind, pattern, template, importance in _RULES:
            m = re.fullmatch(pattern, s)
            if not m:
                continue
            values = [v.strip() for v in m.groups()]
            slot = kind
            if kind == "favorite":
                if set(values[0].lower().split()) & _NOT_A_THING:
                    continue
                slot = f"favorite_{_slug(values[0])}"
                values[0] = values[0].lower()
            elif kind == "relative":
                values[0] = values[0].lower()
                slot = _slug(values[0].replace("mum", "mom").replace("mother", "mom").replace("father", "dad"))
            found[slot] = {"slot": slot, "text": template.format(*values), "importance": importance}
    return list(found.values())


def scan(messages: list) -> list:
    """Facts stated across journal rows (oldest first): the newest value of each slot."""
    latest = {}
    for m in messages:
        if m.get("role") == "user":
            for fact in extract(m.get("content") or ""):
                latest[fact["slot"]] = dict(fact, session_id=m.get("session_id"))
    return list(latest.values())
