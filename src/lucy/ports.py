"""Every port Lucy uses, in ONE place (user's block 47820-47829, 2026-12-01). Change a number here, or set the
environment variable, and everything follows: the server, the model and plugin launchers, the doctor, the CLI.

    47820  CORE     Lucy Core: the web UI and API (the only one reachable from the phone, over Tailscale)
    47821  LLM_12B  Lucy 12B (llama.cpp)          \\
    47822  LLM_4B   Lucy 4B (llama.cpp)            > local models
    47823  STELLA   Stella embeddings (llama.cpp)  /
    47824  AUDIO    lucy_audio (voice server)      \\  plugins
    47825  AVATAR   lucy_avatar (Live2D, plan V4)  /
    47826  ASR      speech-to-text llama-server (optional, plan V5 A6)
    47827  WAKE     tools/waker.py, the phone's "turn on Lucy" helper (47828-47829 free)

Before 2026-12-01 they were 8090 / 8080 / 8081 / 8092 / 8091 (OLD below): saved settings that still name an old
default port are moved to the new one when they are read (llm_manager, embed_manager).
Overrides: LUCY_PORT (Core, as before), LUCY_PORT_12B, LUCY_PORT_4B, LUCY_PORT_STELLA, LUCY_PORT_AUDIO, LUCY_PORT_AVATAR, LUCY_PORT_ASR.
"""
from __future__ import annotations

import os


def _p(env: str, default: int) -> int:
    try:
        v = int(str(os.environ.get(env, "")).strip() or default)
        return v if 1 <= v <= 65535 else default
    except ValueError:
        return default


CORE = _p("LUCY_PORT", 47820)
LLM_12B = _p("LUCY_PORT_12B", 47821)
LLM_4B = _p("LUCY_PORT_4B", 47822)
STELLA = _p("LUCY_PORT_STELLA", 47823)
AUDIO = _p("LUCY_PORT_AUDIO", 47824)
AVATAR = _p("LUCY_PORT_AVATAR", 47825)
ASR = _p("LUCY_PORT_ASR", 47826)

ALL = {"core": CORE, "12b": LLM_12B, "4b": LLM_4B, "stella": STELLA, "audio": AUDIO, "avatar": AVATAR, "asr": ASR}

# old default -> new port (for settings files written before the move)
OLD = {8090: CORE, 8080: LLM_12B, 8081: LLM_4B, 8092: STELLA, 8091: AUDIO}


def migrate(port, *, owner: str = "") -> int:
    """A port read from a saved settings file: an OLD default becomes the new one; anything else stays."""
    try:
        p = int(port)
    except (TypeError, ValueError):
        return port
    return OLD.get(p, p)


def core_url(host: str = "127.0.0.1") -> str:
    return f"http://{host}:{CORE}"
