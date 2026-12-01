"""TestClients that look like a browser on this PC, or like a phone over the network (docs/NETWORK_AND_LOGIN.md).

local_client: loopback source address and Host (127.0.0.1:47820) -> signed in automatically on pages.
remote_client: a Tailscale-style address and host name -> must sign in with /login (or send the key).
Both do NOT follow redirects, so tests can see 303s to /login.
"""
from fastapi.testclient import TestClient

LOCAL_BASE = "http://127.0.0.1:47820"
REMOTE_BASE = "http://lucy-pc:47820"


def local_client(app, **kw):
    return TestClient(app, base_url=LOCAL_BASE, client=("127.0.0.1", 50000), follow_redirects=False, **kw)


def remote_client(app, **kw):
    return TestClient(app, base_url=REMOTE_BASE, client=("100.64.0.7", 50000), follow_redirects=False, **kw)
