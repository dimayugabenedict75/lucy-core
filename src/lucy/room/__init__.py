"""Lucy's physical presence (plan V6 phase F): room lights (OpenRGB) and fan profiles (FanControl). docs/ROOM.md."""
from __future__ import annotations

_LIGHTS = None


def get_lights():
    """The one Lights instance of this process."""
    global _LIGHTS
    if _LIGHTS is None:
        from lucy import paths
        from .lights import Lights
        _LIGHTS = Lights(paths.RUNTIME)
    return _LIGHTS
