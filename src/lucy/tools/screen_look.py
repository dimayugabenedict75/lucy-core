"""look_at_screen (plan V6 phase H): she looks at the whole screen when asked ("what's on my screen?", "can you see
this?"), tells what is there, and the picture is deleted right away (the user's choice: never kept). No app is
excluded (the user's choice); read tier: no approval card. The model must be loaded (it is: she is answering)."""
from __future__ import annotations

import logging

from lucy import paths as _paths

log = logging.getLogger("lucy.core.screen")


async def _describe(path: str, prompt: str) -> str:
    from lucy.tools.media import _analyze_image
    return await _analyze_image(path, prompt)


async def _h_look_at_screen(args, ctx):
    from lucy.awareness import screen as S
    question = str(args.get("question") or "").strip()
    prompt = S.ASK_PROMPT + (f" The user asks: {question}" if question else "")
    try:
        text = await S.look(_describe, _paths.RUNTIME / "tmp", prompt)
    except Exception as e:                                     # noqa: BLE001 - no screen (a service session), no rights
        log.warning("look_at_screen failed: %s", e)
        return f"Failed: could not see the screen ({type(e).__name__}: {e})."
    if not text:
        return "Failed: the screen picture could not be described (is the model loaded?)."
    return "What is on the user's screen right now (the picture was not kept):\n" + text


_SCHEMA = {"type": "function", "function": {
    "name": "look_at_screen",
    "description": ("Look at the user's whole screen right now and get a description of what is on it (apps, text, "
                    "what they are doing). Use it when they ask what is on their screen, whether you can see "
                    "something, or for help with what they are looking at. The picture is not kept."),
    "parameters": {"type": "object", "properties": {
        "question": {"type": "string", "description": "optional: what to look for (e.g. 'the error message')"}}}}}

TOOLS = [{"schema": _SCHEMA, "handler": _h_look_at_screen, "tier": "read", "label": "look at screen"}]
