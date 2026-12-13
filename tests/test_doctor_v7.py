"""V7 I3: the doctor knows V6 / V7: message ids (migration 6), context vs compaction, room, awareness and thoughts."""
import json
import sqlite3

from lucy import doctor as D


def _ctx(tmp_path):
    (tmp_path / "data").mkdir(parents=True, exist_ok=True)
    return {"root": tmp_path, "runtime": tmp_path, "safe_root": tmp_path}


def test_message_ids_warn_when_step_6_never_ran(tmp_path):
    ctx = _ctx(tmp_path)
    con = sqlite3.connect(tmp_path / "sessions.sqlite")
    con.execute("CREATE TABLE messages (session_id TEXT, role TEXT, content TEXT)")
    con.commit(); con.close()
    r = D.check_message_ids(ctx)
    assert r["status"] == "WARN" and "CREATE statement" in r["hint"]


def test_context_line_says_how_much_chat_fits(tmp_path):
    ctx = _ctx(tmp_path)
    (tmp_path / "data" / "llm_models.json").write_text(json.dumps({"context_length": 32768}), encoding="utf-8")
    r = D.check_context(ctx)
    assert r["status"] == "PASS" and "-c 32768" in r["detail"] and "tokens of chat fit" in r["detail"]
    (tmp_path / "data" / "llm_models.json").write_text(json.dumps({"context_length": 8192}), encoding="utf-8")
    assert D.check_context(ctx)["status"] == "WARN"


def test_awareness_and_thoughts_line(tmp_path):
    ctx = _ctx(tmp_path)
    (tmp_path / "data" / "thoughts.json").write_text(json.dumps({"paused": True}), encoding="utf-8")
    r = D.check_awareness(ctx)
    assert "thoughts paused" in r["detail"] and "mood guess on" in r["detail"]
    assert D.check_message_ids in D.CHECKS and D.check_room in D.CHECKS


def test_backups_keep_the_v6_v7_stores_and_leave_out_caches(tmp_path):
    """V7 I2: what Lucy knows now lives in new files; a backup must carry them (and still no caches / secrets)."""
    from lucy import backup as B
    keep = ["runtime/data/thoughts.sqlite", "runtime/data/why.json", "runtime/data/consistency.json",
            "runtime/data/friction.json", "runtime/data/activity.sqlite", "runtime/data/awareness.json",
            "runtime/data/room.json", "runtime/data/rgb_scenes.json"]
    drop = ["runtime/cache/tts/a.wav", "runtime/logs/agent_trace.jsonl", "runtime/approval_pin.json"]
    for rel in keep + drop:
        f = tmp_path / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("x", encoding="utf-8")
    got = {arc for _p, arc in B.collect(tmp_path)}
    for rel in keep:
        assert any(a.endswith(rel.split("runtime/")[1]) for a in got), rel
    for rel in drop:
        assert not any(a.endswith(rel.split("runtime/")[1]) for a in got), rel
