"""Internal model calls can demand a JSON schema (llama.cpp grammar), so small models cannot return broken JSON:
api._proactive_llm_complete(opts["json_schema"]) with a fallback, and the reflection job's REFLECT_SCHEMA."""
import asyncio
import json
import time

import pytest

from lucy.persona import reflect as RF
from lucy.persona.self_store import SelfStore

def _valid(obj, schema):
    """A tiny validator for the subset REFLECT_SCHEMA uses (type, enum, required, items, maxItems, min/max)."""
    t = schema.get("type")
    if t == "object":
        assert isinstance(obj, dict)
        for k in schema.get("required", []):
            assert k in obj, k
        for k, v in obj.items():
            if k in schema.get("properties", {}):
                _valid(v, schema["properties"][k])
    elif t == "array":
        assert isinstance(obj, list) and len(obj) <= schema.get("maxItems", 10 ** 9)
        for x in obj:
            _valid(x, schema["items"])
    elif t == "string":
        assert isinstance(obj, str)
    elif t == "integer":
        assert isinstance(obj, int) and schema.get("minimum", obj) <= obj <= schema.get("maximum", obj)
    if "enum" in schema:
        assert obj in schema["enum"], obj


def test_reflect_schema_matches_the_prompt():
    good = {"self": [{"section": "speaking", "op": "add", "text": "Lead with the answer", "reason": "asked twice"}],
            "memories": [{"text": "Build server is Gremlin", "category": "fact", "importance": 3}], "learned": "x"}
    _valid(good, RF.REFLECT_SCHEMA)
    _valid({"self": [], "memories": [], "learned": ""}, RF.REFLECT_SCHEMA)
    props = RF.REFLECT_SCHEMA["properties"]
    for name in props["self"]["items"]["properties"]["section"]["enum"]:
        assert name in RF.SYSTEM_PROMPT, name
    for name in props["memories"]["items"]["properties"]["category"]["enum"]:
        assert name in RF.SYSTEM_PROMPT, name
    with pytest.raises(AssertionError):
        _valid({"self": [{"section": "rules", "op": "add", "text": "x"}], "memories": [], "learned": ""},
               RF.REFLECT_SCHEMA)


def test_reflection_asks_for_the_schema(tmp_path):
    from lucy.memory.manager import MemoryManager
    from lucy.rag.conductor import Conductor
    seen = []
    clock = [time.mktime((2026, 10, 19, 12, 0, 0, 0, 0, -1))]
    mem = MemoryManager.__new__(MemoryManager)
    mem.conductor = Conductor(store_path=tmp_path / "k.sqlite", json_path=tmp_path / "none.json")
    msgs = [{"id": i + 1, "session_id": "s", "role": "user" if i % 2 == 0 else "assistant", "content": f"m {i}"}
            for i in range(8)]

    async def llm(messages, opts):
        seen.append(opts)
        return json.dumps({"self": [], "memories": [], "learned": ""})

    async def ready():
        return True
    r = RF.Reflector(store=SelfStore(tmp_path / "self.md", clock=lambda: clock[0]), memory=mem,
                     fetch_messages=lambda after, limit: [m for m in msgs if m["id"] > after][-limit:],
                     llm_complete=llm, llm_ready=ready, state_path=tmp_path / "state.json",
                     notes_dir=tmp_path / "learned", trace_path=tmp_path / "trace.jsonl", clock=lambda: clock[0])
    asyncio.run(r.run_once(reason="manual"))
    assert seen and seen[0].get("json_schema") is RF.REFLECT_SCHEMA


def test_completion_sends_response_format_and_falls_back(monkeypatch):
    pytest.importorskip("fastapi")
    from lucy.server import api
    posts = []

    class Resp:
        def __init__(self, code, body):
            self.status_code, self._b = code, body

        def json(self):
            return self._b

    class Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, json):
            posts.append(dict(json))
            if "response_format" in json and refuse:
                return Resp(400, {})
            return Resp(200, {"choices": [{"message": {"content": '{"ok": true}'}}]})
    monkeypatch.setattr(api.httpx, "AsyncClient", Client)
    refuse = False
    out = asyncio.run(api._proactive_llm_complete([{"role": "user", "content": "x"}], {"json_schema": {"type": "object"}}))
    assert out == '{"ok": true}' and posts[0]["response_format"]["type"] == "json_schema"
    posts.clear()
    refuse = True
    out = asyncio.run(api._proactive_llm_complete([{"role": "user", "content": "x"}], {"json_schema": {"type": "object"}}))
    assert out == '{"ok": true}' and len(posts) == 2 and "response_format" not in posts[1]
    posts.clear()
    asyncio.run(api._proactive_llm_complete([{"role": "user", "content": "x"}], {}))
    assert "response_format" not in posts[0]                                  # plain calls unchanged
