"""V7 A: long chats fold their oldest messages into one running summary before the context overflows, and the agent
loop never sends a request it knows is too big (A0: an 85K-character reply among the last 4 messages made the old
pruner give up, llama answered 400 and the user saw "Failed to connect to brain")."""
import asyncio
import json
import sqlite3
import threading

from lucy.server import compaction as C

count = lambda s: max(1, len(s) // 4)          # noqa: E731 - a fake token counter: 4 characters = 1 token


def _chat(n, size=400, start=1):
    out = []
    for i in range(n):
        role = "user" if i % 2 == 0 else "assistant"
        out.append({"role": role, "content": f"{role} {start + i}: " + "x" * size, "_rid": start + i})
    return out


def _db():
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    conn.execute("CREATE TABLE messages (session_id TEXT, role TEXT, content TEXT)")
    lock = threading.RLock()
    C.ensure_schema(conn, lock)
    C.ensure_schema(conn, lock)                                  # safe to repeat
    return conn, lock


def test_short_chats_are_left_alone():
    msgs = [{"role": "system", "content": "sys"}] + _chat(8) + [{"role": "user", "content": "new"}]
    assert C.choose(msgs, count, budget=10000) is None


def test_compaction_folds_the_oldest_into_one_summary_and_keeps_the_recent_words():
    msgs = [{"role": "system", "content": "sys"}] + _chat(40) + [{"role": "user", "content": "new question"}]
    budget = 4000
    seen = []

    async def complete(req, opts):
        seen.append(req)
        return "- The user decided to use port 47820.\n- Open task: write the docs."
    conn, lock = _db()
    for m in msgs[1:-1]:
        conn.execute("INSERT INTO messages (rowid, session_id, role, content) VALUES (?, 's', ?, ?)",
                     (m["_rid"], m["role"], m["content"]))
    conn.execute("INSERT INTO messages (rowid, session_id, role, content) VALUES (41, 's', 'user', 'new question')")
    info = asyncio.run(C.maybe_compact(msgs, session_id="s", ctx_tokens=budget, reply_tokens=0, tools_tokens=0,
                                       count=count, complete=complete, conn=conn, lock=lock))
    fit = C.fits(budget, 0, 0)
    assert info and info["before"] > C.TRIGGER * fit and info["after"] <= C.TARGET * fit + 200
    assert sum(1 for m in msgs if m.get("_summary")) == 1 and msgs[1]["_summary"]
    assert "port 47820" in msgs[1]["content"]
    assert msgs[-1]["content"] == "new question"
    kept = [m for m in msgs if m.get("_rid")]
    assert len(kept) >= C.KEEP_LAST and kept[0]["role"] == "user"       # history after the summary starts with the user
    assert "DATA" in seen[0][0]["content"]                              # injected text is not an order to the summarizer
    s = C.latest(conn, lock, "s")
    assert s["upto_rid"] == info["upto_rid"] and s["at_rid"] == 41 and not s["mechanical"]
    assert [h["at_rid"] for h in C.history(conn, lock, "s")] == [41]


def test_the_next_compaction_folds_the_old_summary_in():
    msgs = ([{"role": "system", "content": "sys"},
             {"role": "system", "content": C.SUMMARY_HEAD + "\n- OLD FACT: the cat is called Miso.", "_summary": True}]
            + _chat(40, start=100) + [{"role": "user", "content": "q"}])
    got = []

    async def complete(req, opts):
        got.append(req[1]["content"])
        return "- the cat is called Miso\n- newer things happened, quite a few of them"
    asyncio.run(C.maybe_compact(msgs, session_id=None, ctx_tokens=4000, reply_tokens=0, tools_tokens=0, count=count,
                                complete=complete))
    assert "PREVIOUS SUMMARY:\n- OLD FACT: the cat is called Miso." in got[0]
    assert sum(1 for m in msgs if m.get("_summary")) == 1 and "Miso" in msgs[1]["content"]


def test_without_the_model_a_mechanical_note_is_kept_never_an_invented_summary():
    msgs = [{"role": "system", "content": "sys"}] + _chat(40) + [{"role": "user", "content": "q"}]

    async def broken(req, opts):
        raise RuntimeError("model asleep")
    info = asyncio.run(C.maybe_compact(msgs, session_id=None, ctx_tokens=4000, reply_tokens=0, tools_tokens=0,
                                       count=count, complete=broken))
    assert info["mechanical"] and "Not summarised" in info["summary"] and "user 1:" in info["summary"]


def test_a_chat_three_times_the_limit_always_fits_after_compaction_and_pruning():
    """120 messages of 1,200 characters on a 4,000-token context: compaction, then the loop's last line of defence."""
    from lucy.server.agent_loop import AgentLoop, LoopConfig
    msgs = [{"role": "system", "content": "sys " * 50}] + _chat(120, size=1200) + [{"role": "user", "content": "q"}]
    assert sum(C.msg_tokens(m, count) for m in msgs) > 3 * 4000 * C.SAFETY

    async def complete(req, opts):
        return "- summary line " * 20
    asyncio.run(C.maybe_compact(msgs, session_id=None, ctx_tokens=4000, reply_tokens=256, tools_tokens=0,
                                count=count, complete=complete))
    loop = AgentLoop(brain=None, tools=[], execute=None, count_tokens=count, activity_for=lambda n, a: n, temperature=0.5,
                     cfg=LoopConfig(ctx_tokens=4000, max_tokens=256))
    loop._prune(msgs)
    budget = int(4000 * 0.75) - 256 - loop._tools_tokens
    assert sum(loop._msg_tokens(m) for m in msgs) <= budget


def test_the_pruner_no_longer_gives_up_on_one_giant_recent_message():
    """A0 exactly: an 85K-character reply among the last 4 messages."""
    from lucy.server.agent_loop import AgentLoop, LoopConfig
    msgs = [{"role": "system", "content": "sys"}, {"role": "user", "content": "review the tools"},
            {"role": "assistant", "content": "I've reviewed... " + "y" * 85440},
            {"role": "user", "content": "your compaction is not working?"}, {"role": "user", "content": "hello"}]
    loop = AgentLoop(brain=None, tools=[], execute=None, count_tokens=count, activity_for=lambda n, a: n, temperature=0.5,
                     cfg=LoopConfig(ctx_tokens=32768, max_tokens=4096))
    loop._prune(msgs)
    budget = int(32768 * 0.75) - 4096 - loop._tools_tokens
    assert sum(loop._msg_tokens(m) for m in msgs) <= budget
    assert msgs[2]["content"].startswith("I've reviewed") and "left out" in msgs[2]["content"]
    assert msgs[-1]["content"] == "hello" and msgs[-2]["content"] == "your compaction is not working?"


def test_overflow_error_names_the_real_cause():
    import sys, pathlib
    sys.path.insert(0, str(pathlib.Path(__file__).parent))
    from _loop_helpers import run
    from lucy.server.agent_loop import LoopConfig
    big = {"status": 400, "body": "request (90000 tokens) exceeds the available context size (32768 tokens)"}
    r = run([big, big], cfg=LoopConfig(ctx_tokens=3000, max_tokens=256))
    assert r.errors and "too long for the model's context" in r.errors[0]["error"]
    assert "Failed to connect to brain" not in r.errors[0]["error"]


def test_a_long_chat_of_short_messages_is_summarised_before_the_400_ceiling():
    from lucy.server import compaction as C
    msgs = [{"role": "user" if i % 2 == 0 else "assistant", "content": "ok", "_rid": i + 1} for i in range(302)]
    take = C.choose(msgs, len, 1_000_000)
    assert take and len(msgs) - len(take) <= C.KEEP_AFTER and take == list(range(len(take)))
    assert C.choose(msgs[:300], len, 1_000_000) is None
