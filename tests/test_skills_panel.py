"""V5 B2: Settings > Skills works: add, switch on/off (kept but never matched), remove."""
import pytest

from lucy.skills.skills_db import SkillsDatabase


def _db(tmp_path):
    db = SkillsDatabase(str(tmp_path / "skills.sqlite"))
    db.load_all_to_cache()
    db.learn_skill("Web search", "search, look up, google", "Use web_search.", ["web_search"], source="imported")
    db.learn_skill("Calendar", "meeting, appointment", "Use the calendar tool.", [], source="learned")
    return db


def test_a_switched_off_skill_is_kept_but_never_matched(tmp_path):
    db = _db(tmp_path)
    assert [s["name"] for s in db.get_relevant_skills("please search the news")] == ["Web search"]
    assert db.set_enabled("Web search", False)
    assert db.get_relevant_skills("please search the news") == []
    assert db.get_by_name("Web search") is not None                       # still there
    # the switch survives a restart (a fresh cache from the database) and re-learning the skill
    db2 = SkillsDatabase(str(tmp_path / "skills.sqlite"))
    db2.load_all_to_cache()
    assert db2.get_relevant_skills("please search the news") == []
    db2.learn_skill("Web search", "search, look up", "Use web_search (v2).", ["web_search"], source="imported")
    assert db2.get_relevant_skills("please search the news") == []
    assert db2.set_enabled("Web search", True)
    assert [s["name"] for s in db2.get_relevant_skills("please search the news")] == ["Web search"]
    assert db2.set_enabled("Nope", True) is False


def test_remove_deletes_the_skill(tmp_path):
    db = _db(tmp_path)
    assert db.delete("Calendar") is True
    assert db.get_by_name("Calendar") is None and db.get_relevant_skills("book a meeting") == []
    assert db.delete("Calendar") is False
    db2 = SkillsDatabase(str(tmp_path / "skills.sqlite"))
    assert db2.load_all_to_cache() == 1


def test_routes_for_the_panel(monkeypatch):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    from lucy.server import api
    c = TestClient(api.app)
    h = {"X-API-Key": api.DEV_API_KEY}
    try:
        r = c.post("/api/skills", headers=h, json={"name": "B2 test haiku", "trigger": "haiku, poem",
                                                    "instructions": "Write a three-line haiku."})
        assert r.status_code == 200
        skills = c.get("/api/skills", headers=h).json()["skills"]
        mine = next(s for s in skills if s["name"] == "B2 test haiku")
        assert mine["enabled"] is True and mine["source"] == "user"
        assert c.post(f"/api/skills/{mine['id']}/enabled", headers=h, json={"enabled": False}).status_code == 200
        mine = next(s for s in c.get("/api/skills", headers=h).json()["skills"] if s["name"] == "B2 test haiku")
        assert mine["enabled"] is False
        assert not [s for s in api._skills_manager.get_relevant_skills("write me a haiku") if s["name"] == "B2 test haiku"]
        assert c.post("/api/skills", headers=h, json={"name": "x"}).status_code == 400
        assert c.delete(f"/api/skills/{mine['id']}", headers=h).status_code == 200
        assert c.delete(f"/api/skills/{mine['id']}", headers=h).status_code == 404
    finally:
        api._skills_manager._db.delete("B2 test haiku")
