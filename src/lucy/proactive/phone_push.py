"""Phone notifications through Firebase (plan V8 P2). Off until runtime/data/fcm_service_account.json exists (a secret
downloaded from the Firebase console). The phone app listens on the topic "lucy"; only the holder of that key can send.

Google can read what passes through, so only the kind of message is sent unless runtime/data/push_show_text exists."""
import json
import logging

from lucy import paths as _paths

logger = logging.getLogger("lucy.push")
SCOPE = "https://www.googleapis.com/auth/firebase.messaging"
TOPIC = "lucy"


def _key_file():
    return _paths.RUNTIME / "data" / "fcm_service_account.json"


def enabled() -> bool:
    return _key_file().is_file()


def message(title: str, text: str) -> dict:
    show = (_paths.RUNTIME / "data" / "push_show_text").exists()
    body = " ".join((text or "").split())[:180] if show else "Open Lucy to read it."
    return {"message": {"topic": TOPIC, "notification": {"title": title or "Lucy", "body": body},
                        "android": {"priority": "high", "ttl": "86400s"}}}


def send(title: str, text: str) -> str:
    """Send one notification. Returns "" or what went wrong (never raises: a push must not break a reminder)."""
    if not enabled():
        return "no key file"
    try:
        from google.auth.transport.requests import AuthorizedSession
        from google.oauth2 import service_account

        info = json.loads(_key_file().read_text(encoding="utf-8-sig"))
        creds = service_account.Credentials.from_service_account_info(info, scopes=[SCOPE])
        with AuthorizedSession(creds) as session:
            r = session.post(f"https://fcm.googleapis.com/v1/projects/{info['project_id']}/messages:send",
                             json=message(title, text), timeout=15)
        if r.status_code == 200:
            return ""
        problem = f"Firebase answered {r.status_code}: {r.text[:200]}"
    except Exception as e:                                       # noqa: BLE001
        problem = f"{type(e).__name__}: {e}"
    logger.warning("phone notification failed: %s", problem)
    return problem
