"""Memory review queue (plan V3 C1) and memory health report (C4): rag/conductor.py + memory/store.py."""
import time

import pytest

from lucy.rag.conductor import Conductor


@pytest.fixture
def c(tmp_path):
    return Conductor(store_path=tmp_path / "k.sqlite", json_path=tmp_path / "none.json", neural=None)


def test_memories_lucy_saves_are_queued_with_their_chat_and_used_right_away(c):
    r = c.add_to_knowledge("Benny's build server is called Gremlin", source="agent", session_id="chat-1")
    c.add_to_knowledge("Benny likes rainy days", source="user")                    # the user's own: no review
    c.add_to_knowledge("Lucy should lead with the answer", source="reflection")
    q = c.review_queue()
    assert [m["text"] for m in q] == ["Lucy should lead with the answer", "Benny's build server is called Gremlin"]
    assert q[1]["session_id"] == "chat-1" and q[0]["session_id"] is None
    assert any(d["id"] == r["id"] for d in c.all())                                # already active


def test_an_exact_duplicate_is_not_queued_again(c):
    r = c.add_to_knowledge("The cat is called Miso", source="agent")
    c.review(r["id"], "accept")
    assert c.add_to_knowledge("The cat is called Miso", source="agent")["status"] == "duplicate"
    assert c.review_queue() == []


def test_an_update_by_lucy_queues_it_again(c):
    r = c.add_to_knowledge("The cat is called Miso", source="agent")
    c.review(r["id"], "accept")
    c.add_to_knowledge("The cat is called Mochi", source="agent", replaces_id=r["id"], session_id="chat-2")
    q = c.review_queue()
    assert len(q) == 1 and q[0]["text"] == "The cat is called Mochi" and q[0]["session_id"] == "chat-2"


def test_accept_edit_reject(c):
    a = c.add_to_knowledge("Benny drinks oolong", source="agent")["id"]
    b = c.add_to_knowledge("Benny's car is blue", source="agent")["id"]
    d = c.add_to_knowledge("Benny hates mornings", source="agent")["id"]
    assert c.review(a, "accept")["status"] == "ok"
    assert c.review(b, "edit", text="Benny's car is dark blue", category="fact")["status"] == "ok"
    assert c.review(d, "reject")["status"] == "ok"
    assert c.review_queue() == []
    texts = {m["text"] for m in c.all()}
    assert "Benny's car is dark blue" in texts and "Benny hates mornings" not in texts
    assert any(m["id"] == d for m in c.archived())                                  # rejected = archived, restorable
    assert c.store.review_info(d)["state"] == "rejected"


def test_merge_keeps_the_target_and_its_higher_importance(c):
    keep = c.add_to_knowledge("Benny's server is called Gremlin", importance=2, source="user")["id"]
    c.add_to_knowledge("The cat sleeps on the sofa", source="user")
    new = c.add_to_knowledge("Benny named his home server Gremlin", importance=4, source="agent")["id"]
    assert new != keep
    q = c.review_queue()
    assert q and q[0]["similar"] and q[0]["similar"]["id"] == keep                  # the hint points at it
    assert c.review(new, "merge", merge_into=keep)["status"] == "ok"
    target = next(m for m in c.all() if m["id"] == keep)
    assert target["importance"] == 4 and not any(m["id"] == new for m in c.all())
    assert next(m for m in c.archived() if m["id"] == new)["merged_into"] == keep


def test_bad_review_requests_are_refused(c):
    a = c.add_to_knowledge("Benny drinks oolong", source="agent")["id"]
    assert c.review(a, "explode")["status"] == "error"
    assert c.review(a, "merge", merge_into=a)["status"] == "error"
    assert c.review(a, "merge", merge_into=999)["status"] == "error"
    assert c.review(999, "accept")["status"] == "error"
    assert c.review(a, "edit", text="   ")["status"] == "error"


def test_forgotten_memories_leave_the_queue(c):
    a = c.add_to_knowledge("Temporary thing", source="agent")["id"]
    c.forget(a)
    assert c.review_queue() == []


def test_health_report_is_a_dry_run(c):
    old = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - 200 * 86400))
    c.add_to_knowledge("Benny drinks oolong tea every evening", source="agent")
    c.add_to_knowledge("The garage door code changed last spring", source="user")
    c.knowledge_store[-1]["updated"] = c.knowledge_store[-1]["created"] = old
    before = [dict(d) for d in c.all()]
    h = c.health()
    for key in ("total", "pending_review", "flagged", "would_merge", "would_decay", "would_archive",
                "stale_unused", "stale_days", "tonight"):
        assert key in h, key
    assert h["total"] == 2 and h["pending_review"] == 1 and h["stale_unused"] == 1
    assert [d["text"] for d in c.all()] == [d["text"] for d in before]               # nothing changed
