"""Source-text helpers for tests that check what the server code contains. api.py is being split into
server/routes_*.py (plan item C1), so "is X in the server code" must look at all of those files together."""
from pathlib import Path

SERVER = Path(__file__).resolve().parents[1] / "src" / "lucy" / "server"


def server_source() -> str:
    files = [SERVER / "api.py"] + sorted(SERVER.glob("routes_*.py"))
    return "\n".join(f.read_text(encoding="utf-8") for f in files)
