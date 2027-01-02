"""Approve or Decline from the phone's notification (plan V9 O).

The push carries only a card number and a one-time token. The phone fetches the card's text from Lucy over Tailscale
and answers there with its sign-in AND the token, so what Google relays can neither show nor approve anything.
"""
import hmac
import secrets
from concurrent.futures import ThreadPoolExecutor
from typing import Optional

from lucy.proactive import phone_push
from lucy.safety import approvals

# More than a notification shows: then there is no Approve button, so nothing is approved half-read.
MAX_CHARS, MAX_LINES = 400, 10

_cards: dict = {}                                  # approval id -> {token, payload}
_out = ThreadPoolExecutor(max_workers=1)           # one at a time: a card always leaves before its "clear"


def card_text(payload: dict) -> tuple:
    """(what the phone shows, whether that is all of it)."""
    parts = [str(payload.get(k) or "").strip() for k in ("summary", "details")]
    if parts[1] and parts[1] in parts[0]:
        parts[1] = ""
    full = "\n".join(p for p in parts if p) or str(payload.get("tool") or "a step")
    short = "\n".join(full.splitlines()[:MAX_LINES])[:MAX_CHARS]
    return short, short == full


def _changed(event: str, item: dict, ttl: float) -> None:
    aid = item["id"]
    if event == "open" and phone_push.enabled():
        token = secrets.token_urlsafe(24)
        _cards[aid] = {"token": token, "payload": item["payload"]}
        _out.submit(phone_push.send_data, {"kind": "card", "id": aid, "token": token}, int(ttl))
    elif event == "close" and _cards.pop(aid, None) is not None:
        _out.submit(phone_push.send_data, {"kind": "clear", "id": aid}, int(ttl))


def payload_for(aid: str, token: Optional[str]) -> Optional[dict]:
    card = _cards.get(aid)
    if card is None or not token or not hmac.compare_digest(card["token"].encode(), token.encode()):
        return None
    return card["payload"]


def install() -> None:
    if _changed not in approvals.LISTENERS:
        approvals.LISTENERS.append(_changed)
