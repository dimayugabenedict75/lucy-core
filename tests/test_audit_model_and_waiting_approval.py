"""G7 (plan V7): every audit row of a tool call names the model that asked for it, and an approval nobody answered
(the user is away) is reported as "waiting for your OK", not as a denial."""
import asyncio
import json

from _safety_helpers import Env  # noqa: E402
from lucy.safety import audit as A  # noqa: E402


def test_audit_rows_carry_the_model(tmp_path):
    log = A.AuditLog(tmp_path / "audit.jsonl")

    async def call():
        A.MODEL.set("Lucy 12B")
        log.write(session="s1", tool="run_shell_command", tier="exec", decision="auto", by="policy", args={"command": "dir"})
    asyncio.run(call())
    log.write(event="mode", mode="full_auto", by="user")                    # not a tool row, outside the turn
    rows = [json.loads(x) for x in (tmp_path / "audit.jsonl").read_text(encoding="utf-8").splitlines()]
    assert rows[0]["model"] == "Lucy 12B" and "model" not in rows[1]
    assert A.verify(tmp_path / "audit.jsonl")["ok"]                         # the hash chain covers the new field


def test_agent_loop_sets_the_model_before_each_tool_call():
    import pathlib
    src = (pathlib.Path(__file__).resolve().parents[1] / "src/lucy/server/agent_loop.py").read_text(encoding="utf-8")
    start = src.index("async def _execute_one")
    assert "_audit.MODEL.set(" in src[start:start + 400]


def test_unanswered_approval_says_waiting_not_denied(monkeypatch):
    e = Env("ask_for_risky", monkeypatch)
    try:
        e.layer.cfg.approval_timeout_s = 0.05
        cards = []
        out = asyncio.run(e.layer.gate("run_shell_command", {"command": "del a.txt"},
                                       lambda kind, data: cards.append(kind), "s1"))
        assert "approval_request" in cards
        assert out.startswith("Not run yet") and "NOT a denial" in out and "go ahead" in out
        assert "DENIED" not in out
    finally:
        e.close()
