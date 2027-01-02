"""Memory: SQLite + FTS5 store, consolidation (merge / flag / decay / archive), history search, the Stella embeddings integration
(fail-open to TF-IDF, vector freshness, negation guard), the Memory screen backends and semantic search over chats / files / pictures."""
import json, pathlib, sqlite3, sys, threading, time

import numpy as np

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "src"))
from lucy.rag.conductor import Conductor  # noqa: E402
from lucy.memory import consolidate as C  # noqa: E402
from lucy.memory import history  # noqa: E402
from lucy.memory.manager import MemoryManager  # noqa: E402
from lucy.memory.semantic import SemanticIndex, chunk_text  # noqa: E402
from lucy.server.embed_manager import EmbedServer, DEFAULT_EMBED_CFG  # noqa: E402


# ====================================================================================================
# store, consolidation, history
# ====================================================================================================

def mk_mem(tmp_path, legacy=None):
    d = pathlib.Path(tmp_path)
    jp = d / "knowledge_store.json"
    if legacy is not None:
        jp.write_text(json.dumps(legacy), encoding="utf-8")
    return Conductor(store_path=d / "k.sqlite", json_path=jp), jp


def ago(days):
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - days * 86400))


def put(c, text, **kw):
    """Insert a row directly (bypasses add_to_knowledge's own duplicate check) so consolidation has work to do."""
    d = {"id": c._next_id(), "text": text, "category": "fact", "importance": 3, "created": ago(1), "updated": ago(1),
         "last_used": None, "uses": 0, "source": None, "flag": None, "merged_into": None, "decayed_at": None}
    d.update(kw)
    c.knowledge_store.append(d)
    c._save()
    return d["id"]


def by_id(c, i):
    return next((d for d in c.all() if d["id"] == i), None)


# ------------------------------------------------------------------------------------------ migration + storage
def test_json_is_imported_once_and_never_touched(tmp_path):
    legacy = [{"text": "Benny likes tea"}, {"id": 9, "text": "Thursday is rest day", "category": "preference", "importance": 4}]
    jp = pathlib.Path(tmp_path) / "knowledge_store.json"
    jp.write_text(json.dumps(legacy), encoding="utf-8")
    raw = jp.read_bytes()
    c, _ = mk_mem(tmp_path)
    assert {d["text"] for d in c.all()} == {"Benny likes tea", "Thursday is rest day"}
    assert by_id(c, 9)["category"] == "preference" and by_id(c, 9)["importance"] == 4
    assert jp.read_bytes() == raw and (jp.with_name(jp.name + ".pre-sqlite.bak")).read_bytes() == raw
    tea = next(d["id"] for d in c.all() if d["text"] == "Benny likes tea")
    assert tea == 10                                                     # ids continue after the highest old id
    assert c.forget(tea)
    c2, _ = mk_mem(tmp_path)                                                 # reopen: NOT re-imported, so not resurrected
    assert [d["id"] for d in c2.all()] == [9]


def test_survives_reopen_updates_and_forget_really_deletes(tmp_path):
    c, _ = mk_mem(tmp_path)
    r = c.add_to_knowledge("Lucy runs on an AMD GPU", category="fact", importance=2)
    c.add_to_knowledge("Lucy runs on an AMD RX GPU card", importance=4, replaces_id=r["id"])
    c2, _ = mk_mem(tmp_path)
    assert by_id(c2, r["id"])["text"].endswith("card") and by_id(c2, r["id"])["importance"] == 4
    assert c2.forget(r["id"]) and mk_mem(tmp_path)[0].all() == []
    assert c2.store.fts_search("GPU") == []                              # the index forgot it too


def test_ids_of_archived_memories_are_never_reused(tmp_path):
    c, _ = mk_mem(tmp_path)
    a = c.add_to_knowledge("First memory about apples")["id"]
    assert c.archive(a)
    b = c.add_to_knowledge("Second memory about pears")["id"]
    assert b > a and [d["id"] for d in c.archived()] == [a]
    assert c.unarchive(a) and {d["id"] for d in c.all()} == {a, b}


def test_fts_keeps_in_step_and_fills_in_when_tfidf_finds_nothing(tmp_path):
    c, _ = mk_mem(tmp_path)
    i = c.add_to_knowledge("Benny enjoys oolong in the evening")["id"]
    assert c.store.fts_search("oolo") == [i]                             # prefix match, the TF-IDF rank has no such word
    assert [d["id"] for d in c.search("oolo", 3)] == [i]
    c.add_to_knowledge("Benny enjoys jasmine in the evening", replaces_id=i)
    assert c.store.fts_search("oolong") == [] and c.store.fts_search("jasmine") == [i]


def test_old_search_behaviour_is_unchanged_for_normal_queries(tmp_path):
    c, _ = mk_mem(tmp_path)
    c.add_to_knowledge("Benny likes tea")
    c.add_to_knowledge("Lucy runs on an AMD GPU")
    assert c.search("gpu", 3)[0]["text"] == "Lucy runs on an AMD GPU"
    assert "- Benny likes tea" in c.retrieve_context("what about tea")


# ------------------------------------------------------------------------------------------ consolidation
def test_near_duplicates_merge_and_the_loser_is_archived_not_deleted(tmp_path):
    c, _ = mk_mem(tmp_path)
    a = put(c, "Benny likes his tea hot in the morning", importance=2, uses=2)
    b = put(c, "Benny likes his tea hot in the morning mostly", importance=4, uses=3)
    rep = C.consolidate(c)
    assert rep["merged"] == [(a, b)]
    assert by_id(c, a) is None and by_id(c, b)["importance"] == 4 and by_id(c, b)["uses"] == 5
    assert c.archived()[0]["id"] == a and c.archived()[0]["merged_into"] == b
    assert c.unarchive(a) and by_id(c, a) is not None


def test_contradictions_are_flagged_not_merged_and_the_flag_clears_when_fixed(tmp_path):
    c, _ = mk_mem(tmp_path)
    a = put(c, "Benny likes tea")
    b = put(c, "Benny doesn't like tea")
    d1 = put(c, "Thursday is the rest day")
    d2 = put(c, "Friday is the rest day")
    rep = C.consolidate(c)
    assert rep["merged"] == [] and {tuple(sorted(p)) for p in rep["flagged"]} == {(a, b), (d1, d2)}
    assert by_id(c, a)["flag"] == f"may conflict with #{b}" and {x["id"] for x in c.flagged()} == {a, b, d1, d2}
    c.add_to_knowledge("Benny used to like tea but stopped last year", replaces_id=a)      # the user's correction clears it
    assert by_id(c, a)["flag"] is None
    c.forget(b)
    C.consolidate(c)
    assert by_id(c, a)["flag"] is None                                   # flags are recomputed every run


def test_decay_happens_once_per_period_and_skips_pinned_and_five(tmp_path):
    c, _ = mk_mem(tmp_path)
    old = dict(created=ago(60), updated=ago(60))
    x = put(c, "The router lives in the hall cupboard", **old)
    pref = put(c, "Keep answers short", category="preference", **old)
    five = put(c, "Benny's name is Ben", importance=5, **old)
    fresh = put(c, "Lucy shipped the new office tools")
    rep = C.consolidate(c)
    assert rep["decayed"] == [x] and by_id(c, x)["importance"] == 2
    assert by_id(c, pref)["importance"] == 3 and by_id(c, five)["importance"] == 5 and by_id(c, fresh)["importance"] == 3
    assert C.consolidate(c)["decayed"] == []                             # not again the next night


def test_stale_importance_one_is_archived_and_dry_run_changes_nothing(tmp_path):
    c, _ = mk_mem(tmp_path)
    s = put(c, "An old forgotten detail about a printer", importance=1, created=ago(400), updated=ago(400))
    before = json.dumps(c.all(), sort_keys=True)
    rep = C.consolidate(c, dry_run=True)
    assert rep["archived"] == [s] and json.dumps(c.all(), sort_keys=True) == before and c.archived() == []
    C.consolidate(c)
    assert by_id(c, s) is None and c.archived()[0]["id"] == s


def test_consolidating_twice_is_a_no_op_and_summaries_read_well(tmp_path):
    c, _ = mk_mem(tmp_path)
    put(c, "Benny likes tea")
    put(c, "Benny doesn't like tea")
    first = C.consolidate(c)
    assert "possible conflict" in " ".join(C.summarize(first, c))
    second = C.consolidate(c)
    assert second["merged"] == [] and second["decayed"] == [] and len(second["flagged"]) == 1


def test_manager_passthroughs(tmp_path):
    m = MemoryManager.__new__(MemoryManager)
    m.conductor, _ = mk_mem(tmp_path)
    put(m.conductor, "Benny likes tea")
    put(m.conductor, "Benny doesn't like tea")
    m.consolidate()
    assert len(m.flagged()) == 2


# ------------------------------------------------------------------------------------------ conversation search (regression)
def test_search_conversations_works_on_the_real_messages_schema():
    """history.py used a column (`rowid_ref`) that the messages table never had: every real search raised."""
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("CREATE TABLE sessions (session_id TEXT PRIMARY KEY, title TEXT, updated_at TEXT)")
    conn.execute("CREATE TABLE messages (session_id TEXT NOT NULL, role TEXT NOT NULL, content TEXT NOT NULL, created_at TEXT, attachments TEXT)")
    conn.execute("INSERT INTO sessions VALUES ('s1', 'Fruit chat', '2026-01-01')")
    conn.execute("INSERT INTO messages VALUES ('s1', 'user', 'I bought a banana yesterday', '2026-01-01', NULL)")
    conn.execute("INSERT INTO messages VALUES ('s1', 'assistant', 'Bananas are great', '2026-01-01', NULL)")
    lock = threading.RLock()
    res = history.search_history(conn, lock, "banana")
    assert {r["role"] for r in res} == {"user", "assistant"} and res[0]["title"] == "Fruit chat"
    conn.execute("INSERT INTO messages VALUES ('s1', 'user', 'and a cherry later', '2026-01-02', NULL)")
    assert [r["snippet"] for r in history.search_history(conn, lock, "cherry")] == ["and a cherry later"]    # incremental index
    assert [m["role"] for m in history.read_session(conn, lock, "s1")] == ["user", "assistant", "user"]

# ====================================================================================================
# Stella embeddings: fail-open, freshness, negation guard, the server
# ====================================================================================================

class FakeServer:
    cfg = {"model": "m.snq"}


class FakeNeural:
    """Deterministic unit vectors from a word table; `down=True` mimics a dead server."""
    def __init__(self, table=None, down=False):
        self.table, self.down, self.calls = table or {}, down, 0
        self.mid = "fake#768"

    def model_id(self):
        return self.mid

    def embed_texts(self, texts, prefix, timeout=15.0, background=False):
        self.calls += 1
        if self.down:
            return None
        out = []
        for t in texts:
            t = t.lower()
            v = np.zeros(8, dtype=np.float32)
            for k, i in self.table.items():
                if k in t:
                    v[i] += 1
            if not v.any():
                v[7] = 1
            out.append(v / np.linalg.norm(v))
        return np.stack(out)


def mk(tmp_path, neural):
    return Conductor(store_path=tmp_path / "k.sqlite", json_path=tmp_path / "none.json", neural=neural)


def test_no_neural_in_tests_by_default(tmp_path):
    c = Conductor(store_path=tmp_path / "k.sqlite", json_path=tmp_path / "none.json")
    assert c.neural is None                                  # a custom store never starts llama-server


def test_server_down_falls_back_to_tfidf(tmp_path):
    c = mk(tmp_path, FakeNeural(down=True))
    c.add_to_knowledge("my gpu has 16 gb of vram")
    hits = c.search("how much vram does my gpu have")
    assert hits and hits[0]["text"].startswith("my gpu")


def test_neural_search_and_all_or_nothing(tmp_path):
    n = FakeNeural({"tea": 0, "gpu": 1})
    c = mk(tmp_path, n)
    c._bf_lock.acquire()                              # block the background backfill so the test controls the vectors
    a = c.add_to_knowledge("dima drinks green tea")["id"]
    b = c.add_to_knowledge("the gpu is an rx 9060 xt")["id"]
    c.store.put_vector(a, c.knowledge_store[0]["text"], n.mid, n.embed_texts(["tea"], "")[0])
    # only one of two memories has a vector -> must NOT use neural scores (floor is the TF-IDF one)
    _, floor = c._rank("tea", n.embed_texts(["tea"], ""))
    assert floor == c.MIN_RELEVANCE
    c.store.put_vector(b, c.knowledge_store[1]["text"], n.mid, n.embed_texts(["gpu"], "")[0])
    ranked, floor = c._rank("tea", n.embed_texts(["tea"], ""))
    assert floor == c.MIN_COSINE and c.knowledge_store[ranked[0][1]]["id"] == a


def test_stale_vector_after_edit_and_model_change(tmp_path):
    n = FakeNeural({"tea": 0})
    c = mk(tmp_path, n)
    i = c.add_to_knowledge("likes tea")["id"]
    doc = c.knowledge_store[0]
    c.store.put_vector(i, doc["text"], n.mid, n.embed_texts(["tea"], "")[0])
    assert len(c.store.fresh_vectors(n.mid, c.knowledge_store)) == 1
    assert len(c.store.fresh_vectors("other-model", c.knowledge_store)) == 0           # model changed
    c.add_to_knowledge("likes coffee now", replaces_id=i)                                # text edited
    assert len(c.store.fresh_vectors(n.mid, c.knowledge_store)) == 0


def test_negation_never_overwrites(tmp_path):
    n = FakeNeural({"tea": 0})                       # "likes tea" and "doesn't like tea" -> cosine 1.0
    c = mk(tmp_path, n)
    c.add_to_knowledge("dima likes tea")
    c.backfill_vectors()                             # duplicate check reads the stored vectors
    r = c.add_to_knowledge("dima does not like tea")
    assert r["status"] == "saved" and len(c.knowledge_store) == 2


def test_close_non_conflicting_text_is_merged(tmp_path):
    n = FakeNeural({"tea": 0})
    c = mk(tmp_path, n)
    c.add_to_knowledge("dima likes tea")
    c.backfill_vectors()
    r = c.add_to_knowledge("dima enjoys tea")
    assert r["status"] == "updated" and len(c.knowledge_store) == 1


def test_lookup_does_not_hold_lock_during_network_call(tmp_path):
    import threading
    class Probe(FakeNeural):
        locked = None
        def embed_texts(self, texts, prefix, timeout=15.0, background=False):
            ok = c._lock.acquire(blocking=False)     # RLock from another thread would fail if it were held
            if ok: c._lock.release()
            Probe.locked = not ok
            return super().embed_texts(texts, prefix)
    n = Probe({"tea": 0})
    c = mk(tmp_path, n)
    c._bf_lock.acquire()
    c.add_to_knowledge("likes tea")
    box = {}
    t = threading.Thread(target=lambda: box.update(r=c.retrieve_context("tea")))
    t.start(); t.join(5)
    assert Probe.locked is False


def test_orphan_vectors_ignored_and_archive_roundtrip(tmp_path):
    n = FakeNeural({"tea": 0})
    c = mk(tmp_path, n)
    i = c.add_to_knowledge("likes tea")["id"]
    c.store.put_vector(i, "likes tea", n.mid, n.embed_texts(["tea"], "")[0])
    c.archive(i)
    assert c.store.fresh_vectors(n.mid, c.knowledge_store) == {}
    c.unarchive(i)
    assert len(c.store.fresh_vectors(n.mid, c.knowledge_store)) == 1
    c.forget(i)
    assert c.store.vacuum_vectors() == 1


def test_backfill(tmp_path):
    n = FakeNeural({"tea": 0})
    c = mk(tmp_path, n)
    c.add_to_knowledge("likes tea"); c.add_to_knowledge("owns a cat")
    c.backfill_vectors()
    assert len(c.store.fresh_vectors(n.mid, c.knowledge_store)) == 2


def test_build_argv(tmp_path):
    s = EmbedServer(runtime=tmp_path)
    a = s.build_argv()
    assert a[a.index("--port") + 1] == "47823" and "--mmproj" not in a
    assert a[a.index("-c") + 1] == a[a.index("-b") + 1] == a[a.index("-ub") + 1]
    s.cfg["use_mmproj"], s.cfg["image_tokens"] = True, 560
    a = s.build_argv()
    assert "--mmproj" in a and a[a.index("-c") + 1] == str(s.cfg["media_ctx"]) and "--image-max-tokens" in a


def test_isolated_from_chat_models():
    from lucy.server.llm_manager import llm
    assert DEFAULT_EMBED_CFG["port"] not in (m["port"] for m in llm.models.values())
    from lucy import ports
    assert DEFAULT_EMBED_CFG["port"] == ports.STELLA and len(set(ports.ALL.values())) == len(ports.ALL)
    assert "winget" in llm.cfg["llama_server"].lower() or llm.models_path.exists()


def test_message_timestamps_follow_pc_clock():
    from _source import server_source
    src = server_source()                                  # api.py + routes_*.py (C1 split)
    assert "INSERT INTO messages (session_id, role, content, created_at, attachments)" in src   # never the column default
    assert "toISOString" not in (HERE.parent / "ui" / "chat.js").read_text(encoding="utf-8").replace("// \"YYYY", "")


def test_embed_server_cooldown_after_failed_start(tmp_path):
    s = EmbedServer(runtime=tmp_path)
    s.cfg["llama_server"] = str(tmp_path / "missing.exe")
    starts = []
    s._start_orig = s._start
    s.is_ready = lambda: False
    assert s.ensure_up() is False
    for _ in range(50):                               # background thread finishes quickly (files missing)
        if s._retry_at: break
        __import__("time").sleep(0.05)
    assert s._retry_at > 0
    t = s._retry_at
    s.ensure_up()
    assert s._retry_at == t                           # no new start attempt during the cooldown

# ====================================================================================================
# Memory screen backends + consolidation with Stella
# ====================================================================================================

def two_facts(tmp_path, neural):
    c = mk(tmp_path, neural)
    c._bf_lock.acquire()                                  # no background backfill: the test controls vectors
    a = c.add_to_knowledge("dima drinks green tea", category="fact")["id"]
    b = c.add_to_knowledge("the gpu is an rx 9060 xt", category="fact")["id"]
    return c, a, b


def test_edit_changes_fields_clears_flag_and_stales_the_vector(tmp_path):
    n = FakeNeural({"tea": 0})
    c, a, _ = two_facts(tmp_path, n)
    c.backfill_vectors()
    assert c.vector_status()["mode"] == "neural"
    r = c.edit(a, text="dima drinks black tea now", category="preference", importance=5)
    assert r["status"] == "updated" and r["memory"]["category"] == "preference" and r["memory"]["importance"] == 5
    assert c.vector_status() == {"mode": "tfidf", "have": 1, "total": 2, "model": n.mid}        # edited text -> vector is stale
    assert c.edit(a, text="  ")["status"] == "error"
    assert c.edit(a, category="nonsense")["status"] == "error"
    assert c.edit(999, text="x")["status"] == "error"
    assert c.edit(a, importance=99)["memory"]["importance"] == 5                               # clamped 1-5


def test_explain_shows_mode_scores_and_what_goes_in_the_prompt(tmp_path):
    n = FakeNeural({"tea": 0, "gpu": 1})
    c, a, b = two_facts(tmp_path, n)
    c.add_to_knowledge("always answer briefly", category="instruction")
    c.backfill_vectors()
    r = c.explain("what tea does dima like")
    assert r["mode"] == "neural" and r["floor"] == c.PROMPT_COSINE
    tea = next(x for x in r["rows"] if x["id"] == a)
    assert tea["in_prompt"] and tea["above_floor"] and tea["score"] > 0.9
    pin = next(x for x in r["rows"] if x["text"].startswith("always"))
    assert pin["pinned"] and pin["in_prompt"]                                                   # pinned ones go in whatever the query is
    assert not next(x for x in r["rows"] if x["id"] == b)["in_prompt"]
    assert c.explain("   ")["rows"][0]["pinned"]                                                # blank query: still shows the pins


def test_explain_falls_back_to_keywords_and_says_so(tmp_path):
    c, a, _ = two_facts(tmp_path, FakeNeural(down=True))
    r = c.explain("green tea")
    assert r["mode"] == "tfidf" and "Keyword" in r["note"]


def test_consolidation_merges_paraphrases_tfidf_misses_when_stella_is_ready(tmp_path):
    n = FakeNeural({"tea": 0, "kitten": 1, "cat": 1})
    c = mk(tmp_path, n)
    c._bf_lock.acquire()
    a = c.add_to_knowledge("dima enjoys green tea in the morning")["id"]
    b = c.add_to_knowledge("my beverage of choice is tea")["id"]                                # same fact, no shared words
    c.backfill_vectors()
    sub = tmp_path / "plain"
    sub.mkdir()
    assert C.consolidate(mk(sub, None), dry_run=True)["mode"] == "tfidf"
    rep = C.consolidate(c)
    assert rep["mode"] == "neural+tfidf" and len(rep["merged"]) == 1
    assert len(c.all()) == 1 and len(c.archived()) == 1                                         # loser archived, never deleted


def test_consolidation_flags_a_paraphrased_conflict_instead_of_merging(tmp_path):
    n = FakeNeural({"tea": 0})
    c = mk(tmp_path, n)
    c._bf_lock.acquire()
    c.add_to_knowledge("dima likes tea")
    c.add_to_knowledge("dima does not like tea")
    c.backfill_vectors()
    rep = C.consolidate(c)
    assert rep["merged"] == [] and len(rep["flagged"]) == 1 and len(c.all()) == 2


def test_consolidation_without_all_vectors_is_exactly_the_old_behaviour(tmp_path):
    n = FakeNeural({"tea": 0})
    c = mk(tmp_path, n)
    c._bf_lock.acquire()
    c.add_to_knowledge("dima likes tea")
    c.add_to_knowledge("my beverage of choice is tea")                                           # no vectors yet
    rep = C.consolidate(c)
    assert rep["mode"] == "tfidf" and rep["merged"] == []

# ====================================================================================================
# search by meaning
# ====================================================================================================

AXES = {"gpu": 0, "graphics": 0, "vulkan": 0, "driver": 0, "tea": 1, "coffee": 1, "drink": 1, "cat": 2, "kitten": 2,
        "invoice": 3, "budget": 3}


class SemSrv:
    def __init__(self, ready=True, mm=False):
        self.ready, self.cfg = ready, {"use_mmproj": mm}

    def is_ready(self):
        return self.ready


class SemFakeNeural:
    def __init__(self, ready=True, mm=False, mid="fake#8"):
        self.srv, self.mid, self.calls = SemSrv(ready, mm), mid, []

    def model_id(self):
        return self.mid

    def _vec(self, text):
        v = np.zeros(8, dtype=np.float32)
        for w in text.lower().replace("\n", " ").split():
            if w.strip(".,!?") in AXES:
                v[AXES[w.strip(".,!?")]] += 1
        if not v.any():
            v[7] = 1
        return v / np.linalg.norm(v)

    def embed_texts(self, texts, prefix, timeout=15.0, background=False):
        self.calls.append(("texts", background))
        if not self.srv.ready:
            return None
        return np.stack([self._vec(t) for t in texts])

    def embed_image(self, data, mime="image/png", timeout=60.0, background=True):
        self.calls.append(("image", background))
        if not self.srv.ready or not self.srv.cfg["use_mmproj"]:
            return None
        return self._vec("cat" if data == b"CAT" else "invoice")


def sem_sessions(msgs):
    c = sqlite3.connect(":memory:", check_same_thread=False)
    c.row_factory = sqlite3.Row
    c.execute("CREATE TABLE sessions (session_id TEXT PRIMARY KEY, title TEXT, updated_at TEXT)")
    c.execute("CREATE TABLE messages (session_id TEXT, role TEXT, content TEXT, created_at TEXT, attachments TEXT)")
    for sid, role, text in msgs:
        c.execute("INSERT OR IGNORE INTO sessions VALUES (?, ?, '2026-10-24 10:00:00')", (sid, f"title {sid}"))
        c.execute("INSERT INTO messages VALUES (?, ?, ?, '2026-10-24 10:00:00', NULL)", (sid, role, text))
    c.commit()
    return c


class SemFakeLib:
    """Just the parts SemanticIndex reads: lock, conn with library tables, abs_path."""
    def __init__(self, tmp_path, sconn, files):
        self.lock, self.conn, self.root = threading.RLock(), sconn, tmp_path
        sconn.execute("CREATE TABLE library_items (sha TEXT PRIMARY KEY, category TEXT, mime TEXT, size INTEGER, rel_path TEXT, created_at TEXT)")
        sconn.execute("CREATE TABLE library_refs (ref_id INTEGER PRIMARY KEY AUTOINCREMENT, sha TEXT, session_id TEXT, message_rowid INTEGER, origin TEXT, name TEXT, created_at TEXT)")
        for sha, name, data in files:
            (tmp_path / name).write_bytes(data)
            sconn.execute("INSERT INTO library_items VALUES (?, 'Documents', '', ?, ?, '')", (sha, len(data), name))
            sconn.execute("INSERT INTO library_refs(sha, session_id, message_rowid, origin, name, created_at) VALUES (?, 's1', 1, 'user', ?, '2026-10-24 10:00:00')", (sha, name))
        sconn.commit()

    def abs_path(self, rel):
        return self.root / rel


def mk_sem(tmp_path, msgs, neural=None, files=()):
    sc = sem_sessions(msgs)
    lib = SemFakeLib(tmp_path, sc, files) if files else None
    idx = SemanticIndex(tmp_path / "sem.sqlite", neural if neural is not None else SemFakeNeural(), sc, threading.RLock(), library=lib)
    return idx, sc


MSGS = [("s1", "user", "my graphics driver keeps crashing with vulkan on the new card"),
        ("s2", "assistant", "you drink green tea every morning before work starts"),
        ("s3", "user", "hi"),                                                    # too short: skipped, cursor still advances
        ("s3", "user", "remind me about the invoice budget for next quarter please")]


def test_indexes_new_messages_and_finds_them_by_meaning(tmp_path):
    idx, _ = mk_sem(tmp_path, MSGS)
    done = idx.index_pending()
    assert done["msg"] == 3 and idx.counts() == {"msg": 3}
    hits = idx.search("gpu problems", limit=3)
    assert hits and hits[0]["session_id"] == "s1" and hits[0]["semantic"] and hits[0]["score"] > 0.9
    assert all(h["kind"] == "msg" for h in hits)
    assert idx.index_pending()["msg"] == 0                                          # nothing new: cursor moved on


def test_incremental_new_messages_only(tmp_path):
    idx, sc = mk_sem(tmp_path, MSGS)
    idx.index_pending()
    sc.execute("INSERT INTO messages VALUES ('s9', 'user', 'my kitten knocked the coffee over again today', '2026-10-24 11:00:00', NULL)")
    sc.commit()
    assert idx.index_pending()["msg"] == 1 and idx.counts()["msg"] == 4


def test_indexing_never_starts_or_wakes_the_server(tmp_path):
    n = SemFakeNeural(ready=False)
    idx, _ = mk_sem(tmp_path, MSGS, neural=n)
    assert idx.index_pending() == {"msg": 0, "file": 0, "image": 0}
    assert idx.counts() == {} and all(bg is True for _, bg in n.calls)               # background=True: no launch, no idle reset
    n.srv.ready = True
    assert idx.index_pending()["msg"] == 3                                           # picks up where it left off


def test_server_down_means_empty_search_not_an_error(tmp_path):
    n = SemFakeNeural()
    idx, _ = mk_sem(tmp_path, MSGS, neural=n)
    idx.index_pending()
    n.srv.ready = False
    assert idx.search("gpu") == []


def test_filters_and_deleted_messages(tmp_path):
    idx, sc = mk_sem(tmp_path, MSGS)
    idx.index_pending()
    assert idx.search("gpu", exclude_session="s1") == []
    assert idx.search("gpu", session_id="s2") == []
    assert idx.search("gpu", session_id="s1")
    sc.execute("DELETE FROM messages WHERE session_id = 's1'")
    sc.commit()
    assert idx.search("gpu") == []                                                   # deleted chats never come back


def test_unrelated_query_below_cutoff_returns_nothing(tmp_path):
    idx, _ = mk_sem(tmp_path, MSGS)
    idx.index_pending()
    assert idx.search("zebra stripes", limit=5) == []


def test_model_change_rebuilds_the_index(tmp_path):
    n = SemFakeNeural(mid="old#8")
    idx, _ = mk_sem(tmp_path, MSGS, neural=n)
    idx.index_pending()
    assert idx.counts()["msg"] == 3
    n.mid = "new#8"
    assert idx.search("gpu") == []                                                   # old vectors are ignored at once
    idx.index_pending()
    assert idx.counts()["msg"] == 3 and idx.search("gpu")


def test_files_are_chunked_indexed_and_resolved_to_their_chat(tmp_path):
    files = [("a" * 64, "gpu_notes.md", b"my vulkan driver notes: the graphics card crashes on startup"),
             ("b" * 64, "big.bin", b"\x00" * 10), ("c" * 64, "empty.txt", b"   ")]
    idx, _ = mk_sem(tmp_path, MSGS, files=files)
    done = idx.index_pending()
    assert done["file"] == 1 and idx.counts().get("file") == 1
    hits = [h for h in idx.search("gpu driver", kinds=("file",))]
    assert hits and hits[0]["name"] == "gpu_notes.md" and hits[0]["session_id"] == "s1" and hits[0]["role"] == "file"
    assert idx.index_pending()["file"] == 0                                          # not re-embedded


def test_pictures_only_when_the_sensor_is_on(tmp_path):
    files = [("d" * 64, "cat.png", b"CAT"), ("e" * 64, "inv.png", b"INV")]
    idx, _ = mk_sem(tmp_path, [], neural=SemFakeNeural(mm=False), files=files)
    assert idx.index_pending()["image"] == 0
    sub = tmp_path / "sensor_on"
    sub.mkdir()
    idx2, _ = mk_sem(sub, [], neural=SemFakeNeural(mm=True), files=files)
    assert idx2.index_pending()["image"] == 2
    hits = idx2.search("a kitten", kinds=("image",), limit=2)
    assert hits and hits[0]["name"] == "cat.png"


def test_chunking():
    assert chunk_text("   ") == []
    c = chunk_text("word " * 1000)
    assert 1 < len(c) <= 40 and all(len(x) <= 900 for x in c)


def test_the_avatar_mini_chat_is_never_indexed(tmp_path):
    """V5 B3: temporary means temporary: the avatar's mini chat never lands in the semantic index."""
    from lucy.memory import semantic
    msgs = MSGS + [("avatar-tmp-abc", "user", "my graphics driver keeps crashing with vulkan again today")]
    idx, _ = mk_sem(tmp_path, msgs)
    assert idx.index_pending()["msg"] == 3 and idx.counts() == {"msg": 3}
    assert all(not h["session_id"].startswith("avatar-tmp-") for h in idx.search("gpu problems", limit=5))
    src = (pathlib.Path(__file__).resolve().parents[1] / "src/lucy/server/sessions_db.py").read_text(encoding="utf-8")
    assert f'HIDDEN_PREFIX = "{semantic.TEMP_SESSION_PREFIX}"' in src         # the two prefixes stay the same
