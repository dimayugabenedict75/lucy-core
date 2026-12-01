"""Source-text helpers for tests that check what the server code contains. api.py is being split into
server/routes_*.py (plan item C1), so "is X in the server code" must look at all of those files together."""
from pathlib import Path

SERVER = Path(__file__).resolve().parents[1] / "src" / "lucy" / "server"


def server_source() -> str:
    # + modules split off the chat engine (plan V3 item A4): sessions_db.py, chat_engine.py
    extra = [SERVER / n for n in ("sessions_db.py", "chat_engine.py") if (SERVER / n).is_file()]
    files = [SERVER / "api.py"] + sorted(SERVER.glob("routes_*.py")) + extra
    return "\n".join(f.read_text(encoding="utf-8") for f in files)
