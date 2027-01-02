"""V9 J: the journal, facts by rule with one value per slot, and the recall limits."""
import pytest

from lucy.memory import facts, journal
from lucy.memory.consolidate import consolidate
from lucy.rag.conductor import Conductor


def slots(text):
    return {f["slot"]: f["text"] for f in facts.extract(text)}


@pytest.mark.parametrize("said, slot, value", [
    ("My name is Sam.", "name", "Sam"),
    ("Hey Lucy, I live in New York now", "home", "New York"),
    ("I work at Accenture", "work", "Accenture"),
    ("by the way my favourite colour is dark blue.", "favorite_color" , "dark blue"),
    ("My dog's name is Biscuit!", "dog", "Biscuit"),
    ("my mum is called Ana", "mom", "Ana"),
    ("My birthday is on 3rd of March", "birthday", "3rd of March"),
    ("I'm from Cavite", "from", "Cavite"),
])
def test_plain_statements_become_facts(said, slot, value):
    found = slots(said)
    assert value in found[slot]


@pytest.mark.parametrize("said", [
    "Is my name is Sam?", "If I live in Tokyo, what is the time?", "I don't work at Google", "I used to live in Cebu",
    'The email says "my name is Bob"', "> my name is Bob", "I work at night", "I'm from the future",
    "Call me tomorrow", "my favorite part is the ending", "What is my dog's name?", "Imagine my name is Zed",
    "my wife is amazing", "x " * 400 + "my name is Sam",
])
def test_everything_else_is_left_alone(said):
    assert slots(said) == {}


def test_two_facts_in_one_message():
    assert set(slots("My name is Sam and I live in Manila.")) == {"name", "home"}


def store(tmp_path):
    return Conductor(store_path=tmp_path / "k.sqlite", json_path=tmp_path / "none.json", neural=None)


def test_one_value_per_slot_newest_wins_and_survives_a_restart(tmp_path):
    memory = store(tmp_path)
    assert memory.set_fact("home", "The user lives in Cebu.")["status"] == "saved"
    assert memory.set_fact("home", "The user lives in Cebu.")["status"] == "duplicate"
    assert memory.set_fact("home", "The user lives in Manila.")["status"] == "updated"
    again = store(tmp_path)
    assert [(d["slot"], d["text"]) for d in again.all()] == [("home", "The user lives in Manila.")]
    assert [r["text"] for r in again.review_queue()] == ["The user lives in Manila."], "he can see and reject it"


def test_an_old_database_gets_the_slot_column(tmp_path):
    import sqlite3
    db = sqlite3.connect(tmp_path / "k.sqlite")
    db.execute("CREATE TABLE memories (id INTEGER PRIMARY KEY, text TEXT NOT NULL, category TEXT, importance INTEGER,"
               " created TEXT, updated TEXT, last_used TEXT, uses INTEGER, source TEXT, status TEXT DEFAULT 'active',"
               " flag TEXT, merged_into INTEGER, decayed_at TEXT)")
    db.execute("INSERT INTO memories(id, text, category, importance) VALUES (1, 'likes tea', 'fact', 3)")
    db.commit()
    db.close()
    memory = store(tmp_path)
    memory.set_fact("name", "The user's name is Sam.", 5)
    assert {d["text"] for d in store(tmp_path).all()} == {"likes tea", "The user's name is Sam."}


def test_the_nightly_tidy_never_merges_two_slots(tmp_path):
    memory = store(tmp_path)
    memory.set_fact("wife", "The user's wife is called Alex.")
    memory.set_fact("daughter", "The user's daughter is called Alex.")
    consolidate(memory)
    assert len(memory.all()) == 2


def test_recall_takes_four_hits_and_does_not_wait_for_a_slow_embedder(tmp_path):
    memory = store(tmp_path)
    for n, drink in enumerate(["green", "black", "mint", "lemon", "ginger", "oolong"]):
        memory.knowledge_store.append({"id": n + 1, "text": f"tea shelf {drink} box number {n}", "category": "fact",
                                       "importance": 3, "uses": 0})
    assert len(memory.retrieve_context("tea shelf box").splitlines()) == 4

    waited = []

    class Slow:
        def model_id(self):
            return "m"

        def embed_texts(self, texts, kind, timeout=None, background=False):
            waited.append(timeout)
            return None                                  # not in time: keyword search answers instead

    memory.neural = Slow()
    assert memory.retrieve_context("mint tea")
    assert waited and waited[0] == 0.9


def test_the_journal_reads_the_chat_database():
    import sqlite3
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY, session_id TEXT, role TEXT, content TEXT, created_at TEXT)")
    for i, (role, text) in enumerate([("user", "I live in Cebu"), ("assistant", "my name is Lucy"),
                                      ("user", "I live in Manila")]):
        db.execute("INSERT INTO messages VALUES (?, 's', ?, ?, '2027-01-02')", (i + 1, role, text))
    rows = journal.read(db)
    assert [r["id"] for r in rows] == [1, 2, 3]
    assert [f["text"] for f in facts.scan(rows)] == ["The user lives in Manila."], "her words never become his facts"


def test_a_chat_message_keeps_the_fact_and_a_temporary_chat_does_not(monkeypatch):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    from lucy.server import api

    async def awake():
        return True

    async def reply(messages, **_kw):
        yield 'data: {"content": "ok"}\n\n'

    monkeypatch.setattr(api.llm, "wake", awake)
    monkeypatch.setattr(api, "_stream_response", reply)
    conductor = api._memory_manager.conductor
    with TestClient(api.app) as client:
        for session, town in (("facts-real", "Baguio"), (api.TEMP_PREFIX + "x", "Davao")):
            client.post("/api/chat", headers={"X-API-Key": api.DEV_API_KEY},
                        json={"message": f"I live in {town}", "session_id": session, "stream": True})
    homes = [d for d in conductor.all() if d.get("slot") == "home"]
    assert [d["text"] for d in homes] == ["The user lives in Baguio."]
    conductor.forget(homes[0]["id"])


def test_the_prompt_takes_only_what_stands_out_but_asking_stays_lenient(tmp_path):
    import numpy as np

    memory = store(tmp_path)
    for text in ("near", "middling"):
        memory.set_fact(text, text)
    scores = {"near": 0.75, "middling": 0.68}

    class Stella:
        def model_id(self):
            return "m"

        def embed_texts(self, texts, kind, timeout=None, background=False):
            return np.array([[1.0, 0.0]])

    memory.neural = Stella()
    memory.store.fresh_vectors = lambda model, docs: {
        d["id"]: np.array([scores[d["text"]], (1 - scores[d["text"]] ** 2) ** 0.5]) for d in docs}
    assert memory.retrieve_context("anything") == "- near"
    assert [d["text"] for d in memory.search("anything")] == ["near", "middling"]
    why = memory.explain("anything")
    assert why["floor"] == 0.71 and [r["in_prompt"] for r in why["rows"]] == [True, False]
