"""V9 O: approve or decline from the phone notification."""
import asyncio
import time

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402
from lucy import safety  # noqa: E402
from lucy.proactive import phone_push  # noqa: E402
from lucy.server import api, netguard, phone_cards  # noqa: E402

KEY = {"X-API-Key": api.DEV_API_KEY}


@pytest.fixture
def pushed(monkeypatch):
    sent = []
    monkeypatch.setattr(phone_push, "enabled", lambda: True)
    monkeypatch.setattr(phone_push, "send_data", lambda data, ttl: sent.append((data, ttl)))
    monkeypatch.setattr(netguard, "pin_is_set", lambda: False)
    return sent


def _until(condition):
    end = time.time() + 5
    while not condition():
        assert time.time() < end
        time.sleep(0.01)


def run_card(pushed, payload, use):
    """Open a card, hand its push to `use(client, id, token)`, and return what the waiting step got."""
    async def go():
        broker = safety.get().broker
        aid = broker.create("s", payload)
        waiting = asyncio.create_task(broker.wait(aid, 30))
        await asyncio.to_thread(_until, lambda: pushed)
        data, ttl = pushed[0]
        assert data["kind"] == "card" and data["id"] == aid and ttl == 30
        assert set(data) == {"kind", "id", "token"}, "nothing about the step goes through Google"
        with TestClient(api.app) as client:
            await asyncio.to_thread(use, client, aid, data["token"])
        decision = await asyncio.wait_for(waiting, 5)
        await asyncio.to_thread(_until, lambda: len(pushed) > 1)
        assert pushed[-1][0] == {"kind": "clear", "id": aid}
        return decision

    return asyncio.run(go())


def test_approve_once_with_sign_in_and_token(pushed):
    def use(client, aid, token):
        url, good = f"/api/safety/phone/{aid}", {**KEY, "X-Card-Token": token}
        assert client.get(url, headers={"X-Card-Token": token}).status_code == 401
        assert client.post(url, headers={"X-Card-Token": token}, json={"decision": "approve"}).status_code == 401
        assert client.get(url, headers={**KEY, "X-Card-Token": "wrong"}).status_code == 404
        assert client.post(url, headers=KEY, json={"decision": "approve"}).status_code == 404
        card = client.get(url, headers=good).json()
        assert card["text"] == "Run: echo hi" and card["complete"]
        assert client.post(url, headers=good, json={"decision": "always"}).status_code == 400
        assert client.post(url, headers=good, json={"decision": "approve"}).status_code == 200
        _until(lambda: client.get(url, headers=good).status_code == 404)

    assert run_card(pushed, {"tool": "run_shell_command", "summary": "Run: echo hi"}, use) == "approve"


def test_a_long_step_can_only_be_declined_from_the_notification(pushed):
    def use(client, aid, token):
        url, good = f"/api/safety/phone/{aid}", {**KEY, "X-Card-Token": token}
        assert client.get(url, headers=good).json()["complete"] is False
        assert client.post(url, headers=good, json={"decision": "approve"}).status_code == 409
        assert client.post(url, headers=good, json={"decision": "deny"}).status_code == 200

    assert run_card(pushed, {"summary": "Write a file", "details": "line\n" * 50}, use) == "deny"


def test_approving_still_needs_the_pin(pushed, monkeypatch):
    monkeypatch.setattr(netguard, "pin_is_set", lambda: True)

    def use(client, aid, token):
        url, good = f"/api/safety/phone/{aid}", {**KEY, "X-Card-Token": token}
        assert client.get(url, headers=good).json()["pin_required"] is True
        assert client.post(url, headers=good, json={"decision": "approve"}).status_code == 403
        assert client.post(url, headers=good, json={"decision": "deny"}).status_code == 200

    assert run_card(pushed, {"summary": "Run: x"}, use) == "deny"


def test_no_phone_set_up_means_no_push(monkeypatch):
    monkeypatch.setattr(phone_push, "enabled", lambda: False)
    phone_cards._changed("open", {"id": "ap_x", "payload": {}}, 10)
    assert phone_cards.payload_for("ap_x", "anything") is None


def test_a_data_push_has_no_visible_notification():
    sent = phone_push.data_message({"kind": "card", "id": "ap_1"}, 600)["message"]
    assert "notification" not in sent and sent["android"] == {"priority": "high", "ttl": "600s"}
