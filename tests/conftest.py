"""Tests never start the real Stella embed server: memory falls back to TF-IDF unless a test injects its own embedder.

DEV_API_KEY is set to a strong test value BEFORE lucy.server.api is imported: with a weak key the server only
answers requests from this PC, and TestClient's default client ("testclient") counts as remote.
Use tests/_net_helpers.py (local_client / remote_client) when the difference matters.
"""
import os

os.environ.setdefault("LUCY_EMBED", "0")
os.environ["DEV_API_KEY"] = "lucy-test-key-0123456789abcdef0123456789abcdef"
os.environ.pop("LUCY_ALLOWED_HOSTS", None)
os.environ.pop("LUCY_LOCAL_AUTOLOGIN", None)
