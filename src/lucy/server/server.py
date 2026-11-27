"""
Lucy Core Startup Script.

This script launches the Lucy Core API server. Where it listens depends on LUCY_HOST / LUCY_PORT and on
whether DEV_API_KEY is strong (see resolve_bind below and docs/NETWORK_AND_LOGIN.md).
"""

import sys
import os
import logging
from pathlib import Path

# --- Critical: Insert Lucy_Core src BEFORE any other path so that
# the Hermes venv's editable install of 'lucy' (agents-harness)
# does not shadow our package. ---
LUCY_CORE_SRC = str(Path(__file__).resolve().parents[2])  # <root>/src
if LUCY_CORE_SRC not in sys.path:
    sys.path.insert(0, LUCY_CORE_SRC)

# Force-import the Lucy Core modules explicitly to lock in the right path
from lucy.server.api import app  # noqa: E402
import uvicorn  # noqa: E402

# --- Server Configuration ---
# LUCY_HOST / LUCY_PORT choose where to listen (docs/NETWORK_AND_LOGIN.md).
#   - LUCY_HOST not set: all interfaces (phone over Tailscale works) when DEV_API_KEY is strong,
#     this PC only (127.0.0.1) when the key is missing or weak.
#   - LUCY_HOST set to a network address with a weak key: refuse to start (exit code 2, the launcher stops).
from lucy.server.netguard import EXIT_WEAK_KEY, key_is_weak, resolve_bind  # noqa: E402


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    logger = logging.getLogger("lucy.core.server")
    HOST, PORT, problem = resolve_bind()
    if problem:
        logger.error(problem)
        print(problem, file=sys.stderr)
        sys.exit(EXIT_WEAK_KEY)
    if key_is_weak(os.environ.get("DEV_API_KEY")):
        logger.warning("DEV_API_KEY is missing or weak: listening on this PC only (127.0.0.1). "
                       "Set a strong key to use Lucy from your phone.")
    logger.info(f"Starting Lucy Core API on {HOST}:{PORT}")

    # Run the server
    uvicorn.run(app, host=HOST, port=PORT, log_level="info")
