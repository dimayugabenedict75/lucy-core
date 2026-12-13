"""hardware_info (plan V7 B2): real facts about this PC instead of guesses. Read tier: no approval card."""
from __future__ import annotations

import asyncio


async def _h_hardware_info(args, ctx):
    from lucy import hardware as H
    part = str(args.get("part") or "all").lower()
    try:
        return await asyncio.wait_for(asyncio.to_thread(H.report, part), timeout=45)
    except Exception as e:                                     # noqa: BLE001
        return (f"Failed: could not read the hardware ({type(e).__name__}: {e}). Tell the user you could not measure "
                "it; do not guess.")


_SCHEMA = {"type": "function", "function": {
    "name": "hardware_info",
    "description": ("Real facts about the PC you run on, measured now: CPU model, cores and load; RAM size and use; GPU "
                    "model, VRAM total / free, GPU load and temperature; drives, free space, health and temperature. "
                    "Use it for ANY question about the hardware, its specs, usage or health. Never answer such a "
                    "question from memory or by guessing, and never run shell commands for it. What the result "
                    "lists as 'not measured' you must report as not measured."),
    "parameters": {"type": "object", "properties": {
        "part": {"type": "string", "enum": ["all", "cpu", "ram", "gpu", "disk"],
                 "description": "which part (default all)"}}}}}

TOOLS = [{"schema": _SCHEMA, "handler": _h_hardware_info, "tier": "read", "label": "hardware info"}]
