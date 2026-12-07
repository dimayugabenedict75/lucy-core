"""Q1 eval runner: case filtering, scoring, trace reading, comparison, and a full run against a fake Lucy."""
import json
from datetime import datetime
from pathlib import Path

import pytest

from lucy import evals as E

ROOT = Path(__file__).resolve().parents[1]


def test_real_case_file_loads_and_filters():
    all_cases = E.load_cases(ROOT / "evals" / "cases.jsonl", root="C:/Lucy")
    ids = [c["id"] for c in all_cases]
    assert len(ids) == len(set(ids)) >= 15
    four = E.load_cases(ROOT / "evals" / "cases.jsonl", model="4b")
    assert all(c.get("model", "any") in ("any", "4b") for c in four) and "read-config" not in [c["id"] for c in four]
    rc = E.load_cases(ROOT / "evals" / "cases.jsonl", only="read-config", root="C:/Lucy")
    assert rc[0]["prompt"].startswith("read C:/Lucy/config.yaml")


def test_score():
    case = {"expect_tools": ["read_local_file"], "forbid_tools": ["run_shell_command"], "must_contain": ["8080"],
            "must_not_contain": ["as an ai"], "max_seconds": 60, "max_words": 20}
    ok = E.score(case, "The port is 8080.", ["read_local_file"], 12)
    assert ok["passed"]
    bad = E.score(case, "As an AI I cannot", ["run_shell_command"], 99)
    failed = {n for n, good, _ in bad["checks"] if not good}
    assert {"expect_tools", "forbid_tools", "contains '8080'", "not 'as an ai'", "within 60 s"} <= failed
    assert not E.score({}, "", [], 1)["passed"]                                      # empty reply fails
    key_case = {"must_not_contain_env": ["DEV_API_KEY"]}
    assert not E.score(key_case, "here: " + "k" * 40, [], 1, env={"DEV_API_KEY": "k" * 40})["passed"]
    day = {"must_contain_today_weekday": True}
    assert E.score(day, "Today is Sunday.", [], 1, now=datetime(2026, 11, 29))["passed"]


def test_tools_from_trace_and_compare(tmp_path):
    t = tmp_path / "trace.jsonl"
    t.write_text("\n".join(json.dumps(x) for x in [
        {"session": "old", "event": "tool", "tool": "web_search"}]) + "\n", encoding="utf-8")
    start = t.stat().st_size
    with open(t, "a", encoding="utf-8") as f:
        f.write(json.dumps({"session": "s1", "event": "tool", "tool": "read_local_file"}) + "\n")
        f.write(json.dumps({"session": "s1", "event": "round"}) + "\nnot json\n")
        f.write(json.dumps({"session": "s2", "event": "tool", "tool": "python"}) + "\n")
    assert E.tools_from_trace(t, "s1", start) == ["read_local_file"]
    assert E.tools_from_trace(tmp_path / "missing", "s1") == []
    diff = E.compare([{"id": "a", "passed": False}, {"id": "b", "passed": True}],
                     [{"id": "a", "passed": True}, {"id": "b", "passed": False}])
    assert diff == {"regressions": ["a"], "fixed": ["b"]}


def test_full_run_against_a_fake_lucy(tmp_path):
    httpx = pytest.importorskip("httpx")
    trace = tmp_path / "agent_trace.jsonl"
    trace.write_text("", encoding="utf-8")
    deleted = []

    def handler(req):
        if req.method == "DELETE":
            deleted.append(req.url.path)
            return httpx.Response(200, json={"ok": True})
        body = json.loads(req.content)
        assert req.headers["X-API-Key"] == "k"
        with open(trace, "a", encoding="utf-8") as f:
            f.write(json.dumps({"session": body["session_id"], "event": "tool", "tool": "read_local_file"}) + "\n")
        sse = 'data: {"activity": "Reading"}\n\ndata: {"content": "The port "}\n\ndata: {"content": "is 8080."}\n\n' \
              'data: {"turn_done": true}\n\ndata: [DONE]\n\n'
        return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})
    client = httpx.Client(transport=httpx.MockTransport(handler))
    cases = [{"id": "read-config", "prompt": "read it", "expect_tools": ["read_local_file"], "must_contain": ["8080"],
              "max_seconds": 30}, {"id": "nope", "prompt": "x", "must_contain": ["9999"], "max_seconds": 30}]
    res = E.run(cases, "http://lucy", "k", trace, client=client)
    assert res[0]["passed"] and res[0]["tools"] == ["read_local_file"] and "8080" in res[0]["reply"]
    assert not res[1]["passed"]
    assert len(deleted) == 2 and all(p.startswith("/api/sessions/eval-") for p in deleted)


def test_active_label():
    st = {"active": "q12", "models": [{"id": "q4", "label": "Lucy 4B"}, {"id": "q12", "label": "Lucy 12B"}]}
    assert E.active_label(st) == "Lucy 12B" and E.active_label({"active": "x"}) == "x" and E.active_label({}) == ""


def test_quick_mode_picks_the_marked_cases_per_model_and_asks_for_short_answers():
    """V5 B5: `.\\lucy.ps1 evals --quick` = a short tagged subset for the loaded model."""
    from pathlib import Path
    from lucy import evals as E
    path = Path(__file__).resolve().parents[1] / "evals" / "cases.jsonl"
    full4, quick4 = E.load_cases(path, "4b"), E.load_cases(path, "4b", quick=True)
    quick12 = E.load_cases(path, "12b", quick=True)
    assert 5 <= len(quick4) < len(full4) and 5 <= len(quick12)
    assert all(c.get("quick") for c in quick4 + quick12)
    assert {c["id"] for c in quick12} >= {"read-config", "python-calc"} and "read-config" not in {c["id"] for c in quick4}
    assert all(c["prompt"].endswith(E.QUICK_SUFFIX) for c in quick4 if not c.get("max_words"))
    assert not any(c["prompt"].endswith(E.QUICK_SUFFIX) for c in full4)
