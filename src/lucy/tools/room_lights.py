"""room_lights and fan_profile (plan V6 phase F): Lucy controls the RGB through OpenRGB (headless) like the OpenRGB
app: devices, colours, modes, her own scenes, the user's profiles, all off; and switches FanControl profiles."""
from __future__ import annotations

import asyncio
import json

TIMEOUT_S = 40.0          # includes starting OpenRGB headless once (it scans the devices)


async def _in_thread(fn, *a, **k):
    return await asyncio.wait_for(asyncio.to_thread(fn, *a, **k), timeout=TIMEOUT_S)


async def _h_room_lights(args, ctx):
    from lucy.room import get_lights
    L = get_lights()
    a = str(args.get("action") or "status").lower()
    try:
        if a == "status":
            return json.dumps(await _in_thread(L.status), ensure_ascii=False)[:6000]
        if a == "set":
            return await _in_thread(L.set, color=args.get("color"), device=args.get("device") or "",
                                    zone=args.get("zone") or "", mode=args.get("mode") or "",
                                    brightness=args.get("brightness"), speed=args.get("speed"))
        if a == "off":
            return await _in_thread(L.off, args.get("device") or "")
        if a == "save":
            spec = args.get("scene") or {}
            if isinstance(spec, str):
                spec = json.loads(spec)
            return await _in_thread(L.save_scene, args.get("name") or "", spec)
        if a == "load":
            return await _in_thread(L.load, args.get("name") or "")
        if a == "list":
            st = await _in_thread(L.status)
            return (f"Her scenes: {', '.join(st['scenes']) or 'none yet'}. OpenRGB profiles: "
                    f"{', '.join(st['openrgb_profiles']) or 'none'}.")
        if a == "delete":
            return await _in_thread(L.delete, args.get("name") or "")
        if a == "restore":
            return await _in_thread(L.restore)
        return "Error: action must be status, set, off, save, load, list, delete or restore."
    except asyncio.TimeoutError:
        L.drop()
        return "Error: OpenRGB did not answer in time (is it starting up? try again in a moment)."
    except (ValueError, RuntimeError) as e:
        return f"Error: {e}"


async def _h_fan_profile(args, ctx):
    from lucy.room import fans, get_lights
    s = get_lights().settings
    a = str(args.get("action") or "list").lower()
    try:
        if a == "list":
            exe = fans.find_exe(s.load().get("fancontrol_exe", ""))
            profs = fans.profiles(exe)
            if not exe:
                return "FanControl is not installed yet (docs/ROOM.md has the setup)."
            cur = s.load().get("fan_profile") or "unknown"
            return f"FanControl profiles: {', '.join(profs) or 'none saved yet'}. Last switched to: {cur}."
        if a == "switch":
            return await _in_thread(fans.switch, args.get("name") or "", s)
        return "Error: action must be list or switch."
    except (ValueError, RuntimeError) as e:
        return f"Error: {e}"


_LIGHTS = {"type": "function", "function": {
    "name": "room_lights",
    "description": (
        "Control the room's RGB lighting through OpenRGB (every device and zone it knows). status = devices, their "
        "modes and zones, your scenes and the OpenRGB profiles. set = a colour (#rrggbb or a name) and/or a mode "
        "(e.g. Breathing, Rainbow Wave) on all devices or one device / zone, with optional brightness 0-100. off = "
        "lights off. save = make one of YOUR OWN scenes that portrays what you want (colours per device / zone, "
        "modes) and turn it on. load = one of your scenes or an OpenRGB profile by name. list, delete (your scenes). "
        "restore = the user's own lighting back. Use it when they ask, or when it fits your mood; keep it gentle. "
        "If it fails, tell the user the exact error text (it says what to fix)."),
    "parameters": {"type": "object", "properties": {
        "action": {"type": "string", "enum": ["status", "set", "off", "save", "load", "list", "delete", "restore"]},
        "color": {"type": "string", "description": "set: #rrggbb or a name (warm white, purple, amber...)"},
        "device": {"type": "string", "description": "set / off: part of a device name or a type (keyboard, dram)"},
        "zone": {"type": "string", "description": "set: part of a zone name"},
        "mode": {"type": "string", "description": "set: a mode name from status (Static, Breathing, ...)"},
        "brightness": {"type": "integer", "description": "0-100"},
        "speed": {"type": "integer", "description": "set: mode speed, if the mode has one"},
        "name": {"type": "string", "description": "save / load / delete: the scene or profile name"},
        "scene": {"type": "object", "description": (
            "save: {\"all\": \"#ff8800\", \"mode\": \"Breathing\"} or {\"devices\": {\"<device>\": {\"color\": "
            "\"#..\", \"mode\": \"..\", \"zones\": {\"<zone>\": \"#..\"}}}}")}},
        "required": ["action"]}}}
_FANS = {"type": "function", "function": {
    "name": "fan_profile",
    "description": ("Switch the PC fans between the profiles the user saved in FanControl (e.g. Quiet, Balanced, "
                    "Performance). list = the profiles; switch = one by name. You never change fan curves."),
    "parameters": {"type": "object", "properties": {
        "action": {"type": "string", "enum": ["list", "switch"]},
        "name": {"type": "string", "description": "switch: the profile name"}}, "required": ["action"]}}}

TOOLS = [{"schema": _LIGHTS, "handler": _h_room_lights, "tier": "read", "label": "room lights"},
         {"schema": _FANS, "handler": _h_fan_profile, "tier": "system", "label": "fan profile"}]
