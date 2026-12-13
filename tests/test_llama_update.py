"""llama.cpp side by side (V5 A6): which release is picked (14-day rule), llama-bench parsing and comparison, the
speed inside Lucy from llama-server logs, and pin / roll back through runtime/data/llama_exe.json."""
import datetime as dt
import json

from lucy import llama_update as L

NOW = dt.datetime(2026, 12, 5, 12, 0, tzinfo=dt.timezone.utc)


def _rel(tag, day, assets=("llama-{t}-bin-win-vulkan-x64.zip", "llama-{t}-bin-win-cuda-12.4-x64.zip"), **kw):
    return {"tag_name": tag, "published_at": f"2026-11-{day:02d}T10:00:00Z",
            "assets": [{"name": a.format(t=tag), "browser_download_url": "https://x/" + a.format(t=tag)} for a in assets],
            **kw}


def test_pick_release_takes_the_newest_one_old_enough():
    rels = [_rel("b12822", 28), _rel("b12626", 22), _rel("b12602", 21), _rel("v1.0.0", 13), _rel("b12000", 1)]
    assert L.pick_release(rels, now=NOW)["tag_name"] == "b12602"          # 14 days; b12626 is only 13
    assert L.pick_release(rels, now=NOW, tag="v1.0.0")["tag_name"] == "v1.0.0"
    assert L.pick_release(rels, now=NOW, tag="b12822") is None              # named, but too fresh


def test_pick_release_skips_drafts_and_builds_without_a_vulkan_zip():
    rels = [_rel("b12500", 15, draft=True), _rel("b12480", 15, assets=("llama-b12480-bin-win-cpu-x64.zip",)),
            _rel("b12470", 14)]
    assert L.pick_release(rels, now=NOW)["tag_name"] == "b12470"


def test_pick_release_takes_builds_marked_pre_release():
    """Real llama.cpp (session 8): EVERY build (b10566, b10621, ...) is marked pre-release, and since v1.0.0 that is
    the only way its Windows zips are published. Skipping pre-releases found nothing on the user's PC."""
    rels = [_rel("b12900", 30, prerelease=True), _rel("b12850", 20, prerelease=True),
            _rel("b12800", 18, prerelease=True)]
    assert L.pick_release(rels, now=NOW)["tag_name"] == "b12850"          # newest one 14+ days old (b12900: 5)
    assert L.pick_release(rels, now=NOW, tag="b12800")["tag_name"] == "b12800"


def test_vulkan_asset_ignores_cudart_and_other_platforms():
    r = _rel("b1", 1, assets=("cudart-llama-bin-win-cu12.4-x64.zip", "llama-b1-bin-ubuntu-vulkan-x64.zip",
                              "llama-b1-bin-win-vulkan-x64.zip"))
    assert L.vulkan_asset(r)["name"] == "llama-b1-bin-win-vulkan-x64.zip"


BENCH = """
| model                          |       size |     params | backend    | ngl | fa | type_k | type_v |            test |                  t/s |
| ------------------------------ | ---------: | ---------: | ---------- | --: | -: | -----: | -----: | --------------: | -------------------: |
| gemma4 E4B Q4_K - Medium       |   4.20 GiB |     7.52 B | Vulkan     | 999 |  0 |    f16 |    f16 |          pp2048 |      2543.10 ± 12.20 |
| gemma4 E4B Q4_K - Medium       |   4.20 GiB |     7.52 B | Vulkan     | 999 |  0 |    f16 |    f16 |            tg32 |         61.20 ± 0.30 |
| gemma4 E4B Q4_K - Medium       |   4.20 GiB |     7.52 B | Vulkan     | 999 |  1 |   q8_0 |   q8_0 |          pp2048 |      1766.00 ± 5.00 |

build: 184f65360 (11829)
"""


def test_parse_bench_reads_the_table():
    rows = L.parse_bench(BENCH)
    assert len(rows) == 3
    assert rows[0] == {"fa": "0", "type_k": "f16", "type_v": "f16", "test": "pp2048", "tps": 2543.1}
    assert rows[2]["fa"] == "1" and rows[2]["type_k"] == "q8_0" and rows[2]["tps"] == 1766.0


def test_bench_table_shows_the_change_per_row():
    old = L.parse_bench(BENCH)
    new = [dict(r, tps=r["tps"] * (1.5 if r["fa"] == "1" else 1.0)) for r in old]
    lines = L.bench_table(old, new, "old", "new")
    assert lines[0].startswith("| test |") and len(lines) == 2 + 3
    assert any("| pp2048 | 1 | q8_0/q8_0 | 1766.0 | 2649.0 | +50% |" in x for x in lines)


LOG = """
slot launch_slot_: id  0 | task 12 | processing task
prompt eval time =    3900.00 ms /  7000 tokens (    0.56 ms per token,  1794.87 tokens per second)
       eval time =    2000.00 ms /    64 tokens (   31.25 ms per token,    32.00 tokens per second)
prompt eval time =      20.00 ms /    12 tokens (    1.67 ms per token,   600.00 tokens per second)
       eval time =    1000.00 ms /    40 tokens (   25.00 ms per token,    40.00 tokens per second)
prompt eval time =   30000.00 ms /  7000 tokens (    4.29 ms per token,   233.33 tokens per second)
"""


def test_log_speeds_ignores_tiny_cached_reads():
    s = L.log_speeds(LOG)
    assert s["prompt_n"] == 2 and s["prompt_tps"] == round((1794.87 + 233.33) / 2, 1)   # the 12-token read is left out
    assert s["gen_n"] == 2 and s["gen_tps"] == 36.0


def test_version_build_both_formats():
    assert L.version_build("version: 1.0.0 (build 12290, commit abc)") == 12290
    assert L.version_build("version: 11829 (184f65360)") == 11829
    assert L.version_build("nonsense") is None


def test_use_and_rollback_write_and_remove_the_pin(tmp_path, monkeypatch, capsys):
    rt = tmp_path / "runtime"
    builds = tmp_path / "builds"
    (builds / "b12602").mkdir(parents=True)
    (builds / "b12602" / "llama-server.exe").write_bytes(b"MZ")
    monkeypatch.setattr(L, "_runtime", lambda: rt)
    monkeypatch.setenv("LUCY_LLAMA_BUILDS", str(builds))
    monkeypatch.setattr(L, "_version", lambda exe: "version: 1.0.0 (build 12602)")
    assert L.main(["use", "b12602"]) == 0
    pin = rt / "data" / "llama_exe.json"
    raw = pin.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf")                            # no BOM (Lucy's JSON reader chokes)
    assert json.loads(raw)["llama_server"].endswith("b12602/llama-server.exe")
    assert L.current_exe().name == "llama-server.exe" and "b12602" in str(L.current_exe())
    assert L.main(["use", "nope"]) == 1
    assert L.main(["rollback"]) == 0 and not pin.exists()
    assert L.main(["rollback"]) == 0                                       # nothing pinned: still fine
    assert [p.name for p in L.fetched_builds()] == ["b12602"]


def test_model_for_bench_falls_back_to_the_default_list_when_the_config_only_has_overrides(tmp_path, monkeypatch):
    rt = tmp_path / "runtime"
    (rt / "data").mkdir(parents=True)
    (rt / "data" / "llm_models.json").write_text('{"context_length": 32768}', encoding="utf-8")
    gguf = tmp_path / "Lucy-4B.gguf"
    gguf.write_bytes(b"GGUF")
    monkeypatch.setattr(L, "_runtime", lambda: rt)
    import types
    import sys
    fake = types.SimpleNamespace(DEFAULT_MODELS_CFG={"llama_server": "x", "models": [
        {"id": "lucy-12b", "gguf": str(tmp_path / "missing.gguf")}, {"id": "lucy-4b", "gguf": str(gguf)}]})
    monkeypatch.setitem(sys.modules, "lucy.server.llm_manager", fake)
    assert L._model_for_bench() == str(gguf)


def test_cli_dispatches_llama(monkeypatch):
    import lucy.__main__ as M
    seen = []
    monkeypatch.setattr(L, "main", lambda a: seen.append(list(a)) or 0)
    assert M.main(["llama", "fetch"]) == 0 and seen == [["fetch"]]


def test_fetch_looks_further_back_when_the_newest_100_are_all_too_fresh():
    """Session 8 on the user's PC: llama.cpp makes several builds a day, so the newest 100 releases were all under 14
    days old and fetch gave up. It must page back until it finds one old enough."""
    def page(n):                                                 # 100 releases per page, ~8 a day, newest first
        start = (n - 1) * 100
        out = []
        for i in range(100):
            k = start + i
            when = NOW - dt.timedelta(hours=3 * k)                # every 3 hours
            out.append({"tag_name": f"b{20000 - k}", "published_at": when.strftime("%Y-%m-%dT%H:%M:%SZ"),
                        "prerelease": True,                          # like every real llama.cpp build
                        "assets": [{"name": f"llama-b{20000 - k}-bin-win-vulkan-x64.zip", "browser_download_url": "x"}]})
        return out
    asked = []

    def get(url):
        asked.append(url)
        n = int(url.rsplit("&page=", 1)[1])
        return page(n) if n <= 5 else []
    rel, seen = L.find_release(get, now=NOW)
    assert rel is not None, "found nothing (the session 8 bug)"
    when = dt.datetime.fromisoformat(rel["published_at"].replace("Z", "+00:00"))
    assert (NOW - when).days >= 14 and (NOW - when).days < 15          # the NEWEST one that is old enough
    assert len(asked) == 2 and seen == 200 and asked[0].endswith("per_page=100&page=1")   # 14 days = 112 builds
    # nothing old enough at all: stops at the last page, says how many it saw
    rel, seen = L.find_release(lambda url: page(1) if url.endswith("page=1") else [], now=NOW)
    assert rel is None and seen == 100
    # a named tag on an older page is found too
    rel, _ = L.find_release(get, tag="b19700", now=NOW)
    assert rel and rel["tag_name"] == "b19700"


def test_bench_never_asks_for_a_quantized_cache_without_flash_attention(monkeypatch, tmp_path):
    """Session 8: one run with every mix stopped at "q8_0 + flash off" (impossible), so no q8_0 rows came out."""
    calls = []

    class P:
        returncode, stderr = 0, ""
        stdout = "| model | fa | type_k | type_v | test | t/s |\n|---|---|---|---|---|---|\n| m | 1 | q8_0 | q8_0 | pp2048 | 3000.0 |"

    def fake_run(argv, **kw):
        calls.append(argv)
        return P()
    monkeypatch.setattr(L.subprocess, "run", fake_run)
    out = L._run_bench(tmp_path / "llama-bench.exe", "m.gguf")
    assert len(calls) == 2
    for argv in calls:
        fa = argv[argv.index("-fa") + 1]
        kv = {argv[argv.index("-ctk") + 1], argv[argv.index("-ctv") + 1]}
        assert not ("q8_0" in kv and "0" in fa.split(",")), argv        # never q8_0 with flash off
    assert any("q8_0" in a for a in calls[1]) and len(L.parse_bench(out)) == 2


def test_bench_can_pick_the_12b(tmp_path, monkeypatch):
    """V6 B: the 12B read at ~300 t/s inside Lucy; `llama bench TAG --model 12b` benches it instead of the 4B."""
    rt = tmp_path / "runtime"
    (rt / "data").mkdir(parents=True)
    g4, g12 = tmp_path / "Lucy-4B.gguf", tmp_path / "Lux-Plus-M12B.gguf"
    g4.write_bytes(b"GGUF")
    g12.write_bytes(b"GGUF")
    (rt / "data" / "llm_models.json").write_text(json.dumps({"models": [
        {"id": "lucy-12b", "label": "Lucy 12B", "gguf": str(g12)}, {"id": "lucy-4b", "label": "Lucy 4B", "gguf": str(g4)}]}),
        encoding="utf-8")
    monkeypatch.setattr(L, "_runtime", lambda: rt)
    assert L._model_for_bench() == str(g4)                    # default: the quick one
    assert L._model_for_bench("12b") == str(g12)
    assert L._model_for_bench("70b") is None
    seen = []
    monkeypatch.setattr(L, "cmd_bench", lambda tag, which=None: seen.append((tag, which)) or 0)
    assert L.main(["bench", "b12681", "--model", "12b"]) == 0 and seen[-1] == ("b12681", "12b")
    assert L.main(["bench", "--model", "12b"]) == 0 and seen[-1] == (None, "12b")


def test_parse_bench_reads_every_table_even_when_the_columns_differ():
    """Session 8: llama-bench adds type_k / type_v columns only for a non-default cache; the parser kept the first
    table's columns and dropped every q8_0 row."""
    f16 = ("| model | size | params | backend | ngl | fa | test | t/s |\n|---|---|---|---|---|---|---|---|\n"
           "| m | 7 GiB | 12 B | Vulkan | 999 | 0 | pp2048 | 1028.9 ± 3.1 |\n"
           "| m | 7 GiB | 12 B | Vulkan | 999 | 0 | pp2048 @ d8192 | 610.2 ± 1.0 |\n")
    q8 = ("| model | size | params | backend | ngl | type_k | type_v | fa | test | t/s |\n"
          "|---|---|---|---|---|---|---|---|---|---|\n"
          "| m | 7 GiB | 12 B | Vulkan | 999 | q8_0 | q8_0 | 1 | pp2048 | 650.0 ± 2.0 |\n"
          "| m | 7 GiB | 12 B | Vulkan | 999 | q8_0 | q8_0 | 1 | pp2048 @ d8192 | 280.5 ± 2.0 |\n")
    rows = L.parse_bench(f16 + "\n" + q8)
    assert len(rows) == 4
    q = [r for r in rows if r["type_k"] == "q8_0"]
    assert len(q) == 2 and q[1]["test"] == "pp2048 @ d8192" and q[1]["tps"] == 280.5 and q[1]["fa"] == "1"


def test_bench_measures_with_a_filled_context_too():
    assert L.BENCH_DEPTH == ["-d", "0,8192"]
    src = open(L.__file__, encoding="utf-8").read()
    assert "*BENCH_DEPTH" in src[src.index("def _run_bench("):]
