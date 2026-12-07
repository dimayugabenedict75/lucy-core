"""avatar_act: Lucy changes her own avatar's face and pose (plan V4 phase 2). Shown only while Lucy Avatar is open.

Everyday feelings go in the reply as tags ([emotion:happy], [gesture:nod]; see server/avatar_tags.py). This tool is
for what tags cannot do: switching an expression toggle on or off (Crying, Blush, Heart Eyes, Gaming Toggle, Waving
Toggle ...), holding an emotion for a long time, looking somewhere, or going back to neutral.
"""
from __future__ import annotations

import json

from lucy.server import avatar_tags as _T

SCHEMA = {
    "type": "function",
    "function": {
        "name": "avatar_act",
        "description": (
            "Change your avatar (the animated character the user sees) right now. Use the [emotion:x] / [gesture:y] "
            "tags in your reply for normal feelings; use this tool only for: an expression toggle that should stay "
            "(expression + expression_action on/off/toggle, e.g. Crying, Blush, Heart Eyes, Tongue Out, Gaming Toggle, "
            "Waving Toggle), an emotion held longer (seconds, 0 = until changed), where you look (look), "
            "reset=true to go back to your normal face, or outfit=<name> to change into one of the looks the user "
            "saved (clothes / hair). Change your outfit ONLY when the user asks you to, never on your own."),
        "parameters": {
            "type": "object",
            "properties": {
                "emotion": {"type": "string", "enum": list(_T.EMOTIONS)},
                "seconds": {"type": "number", "description": "How long the emotion stays (default 6; 0 = until changed)."},
                "intensity": {"type": "number", "description": "0.2 subtle ... 1.0 full (default 1)."},
                "gesture": {"type": "string", "enum": list(_T.GESTURES)},
                "expression": {"type": "string", "description": "An expression toggle of the model, e.g. Blush, Crying, Gaming Toggle."},
                "expression_action": {"type": "string", "enum": ["on", "off", "toggle"]},
                "look": {"type": "string", "enum": ["left", "right", "up", "down", "user", "cursor"],
                         "description": "user = at the viewer, cursor = follow the mouse again."},
                "reset": {"type": "boolean", "description": "Back to the normal face (clears emotions, gestures, toggles)."},
                "outfit": {"type": "string", "description": "The name of a look the user saved (V5 C). Only when asked."},
            },
        },
    },
}
_BASE_EXPRESSION_HELP = SCHEMA["function"]["parameters"]["properties"]["expression"]["description"]


def set_expression_names(names: list) -> None:
    """Called when the avatar starts: the tool then names the model's real expression toggles (V5 C polish). The
    registry holds this same dict, so the next turn's tool list shows it."""
    names = [str(n) for n in names if str(n).strip()][:40]
    prop = SCHEMA["function"]["parameters"]["properties"]["expression"]
    prop["description"] = (f"One of this model's expression toggles: {', '.join(names)}." if names
                           else _BASE_EXPRESSION_HELP)


TIER = "read"
LABEL = "avatar"


async def handler(args, ctx):
    from lucy.server import avatar_control as A
    outfit = str(args.get("outfit") or "").strip()
    if outfit:                                        # V5 C (E4): one of the looks the user saved, by name
        store = A.looks_store()
        names = [x["name"] for x in store.list()]
        match = next((n for n in names if n.lower() == outfit.lower()), None)
        if not match:
            return (f"Avatar: there is no saved look called '{outfit}'. "
                    + (f"Saved looks: {', '.join(names)}." if names else "The user has not saved any looks yet."))
        res = await A.apply_look(match)
        if not res.get("ok"):
            return "Avatar: " + res.get("error", "the look could not be applied")
        if not any(args.get(k) for k in ("emotion", "gesture", "expression", "look", "reset")):
            return f"Avatar: now wearing '{match}'."
    if not any(args.get(k) for k in ("emotion", "gesture", "expression", "look", "reset")):
        return "Nothing to do: give an emotion, gesture, expression, look, outfit or reset=true."
    res = await A.act(dict(args))
    if not res.get("ok"):
        errs = [v.get("error") for v in res.values() if isinstance(v, dict) and v.get("error")]
        return "Avatar: " + ("; ".join(errs) if errs else res.get("error", "did not work"))
    done = [k for k in ("reset", "emotion", "gesture", "expression", "look") if k in res]
    return "Avatar: done (" + ", ".join(done) + "). Do not mention it; just carry on."


def describe(res: dict) -> str:                       # small helper for logs
    return json.dumps(res)[:200]
