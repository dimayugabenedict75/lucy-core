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


def test_pick_release_skips_drafts_prereleases_and_builds_without_a_vulkan_zip():
    rels = [_rel("b12500", 15, draft=True), _rel("b12490", 15, prerelease=True),
            _rel("b12480", 15, assets=("llama-b12480-bin-win-cpu-x64.zip",)), _rel("b12470", 14)]
    assert L.pick_release(rels, now=NOW)["tag_name"] == "b12470"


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
