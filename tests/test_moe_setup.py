"""The MoE in the 12B slot (`.\\lucy.ps1 moe on|off|status`): finding the files, the entry it writes, the reversible change to
runtime\\data\\llm_models.json, and that Lucy's loader really builds the launch command from it.
What could not be run here: llama-server with the real MoE (GPU memory, speed, the flags on your llama.cpp build). Those are your measurements."""
import json
from pathlib import Path

import pytest

from lucy import moe_setup as M

DEFAULTS = [{"id": "lucy-12b", "label": "Lucy 12B", "port": 47821, "temperature": 0.7, "gguf": "x/12b.gguf", "mmproj": "x/12b-mm.gguf", "extra_args": []},
            {"id": "lucy-4b", "label": "Lucy 4B", "port": 47822, "temperature": 0.5, "gguf": "x/4b.gguf", "mmproj": "x/4b-mm.gguf", "extra_args": ["--reasoning", "off"], "swa_full": True}]


def folder_like_the_users(tmp_path, names=None):
    d = tmp_path / "models" / "LLM" / "Lucy-MOE"
    d.mkdir(parents=True, exist_ok=True)
    for n, size in (names or (("Epsilon-a4b-26b-dspark-Q8_0.gguf", 385), ("Epsilon-a4b-26b-IQ3_S.gguf", 10600), ("Epsilon-a4b-26b-mmproj-Q8_0.gguf", 329))):
        (d / n).write_bytes(b"x" * size)
    return d


# ------------------------------------------------------------------------------------------ finding the files
def test_the_users_folder_picks_the_main_model_and_vision_file_and_leaves_the_dspark_file_alone(tmp_path):
    f = M.find_files(folder_like_the_users(tmp_path))
    assert f["model"].name == "Epsilon-a4b-26b-IQ3_S.gguf" and f["mmproj"].name == "Epsilon-a4b-26b-mmproj-Q8_0.gguf"
    assert [p.name for p in f["other"]] == ["Epsilon-a4b-26b-dspark-Q8_0.gguf"]


def test_the_largest_main_model_wins_and_extras_are_reported(tmp_path):
    d = folder_like_the_users(tmp_path, (("a-Q4.gguf", 500), ("a-Q8.gguf", 900), ("a-mmproj-f16.gguf", 300), ("a-mmproj-Q8_0.GGUF", 100), ("notes.txt", 5)))
    f = M.find_files(d)
    assert f["model"].name == "a-Q8.gguf" and f["mmproj"].name == "a-mmproj-f16.gguf"
    assert sorted(p.name for p in f["other"]) == ["a-Q4.gguf", "a-mmproj-Q8_0.GGUF"]


def test_a_folder_without_a_vision_file_is_fine(tmp_path):
    f = M.find_files(folder_like_the_users(tmp_path, (("only.gguf", 50),)))
    assert f["model"].name == "only.gguf" and f["mmproj"] is None


@pytest.mark.parametrize("names,message", [((), "no .gguf"), ((("a-mmproj.gguf", 5),), "no main model"), ((("a-dspark.gguf", 5), ("b-mmproj.gguf", 5)), "no main model")])
def test_a_folder_without_a_main_model_says_what_is_missing(tmp_path, names, message):
    d = folder_like_the_users(tmp_path, names or (("readme.txt", 1),))
    with pytest.raises(M.SetupError, match=message):
        M.find_files(d)


def test_a_missing_folder_is_an_error_with_the_fix(tmp_path):
    with pytest.raises(M.SetupError, match="does not exist"):
        M.find_files(tmp_path / "nope")


# ------------------------------------------------------------------------------------------ the entry
def test_the_entry_has_the_flags_the_user_tuned(tmp_path):
    f = M.find_files(folder_like_the_users(tmp_path))
    e = M.build_entry(f["model"], f["mmproj"])
    assert e["id"] == "lucy-12b" and e["port"] == 47821 and e["label"] == "Lucy MoE" and e["temperature"] == 0.7
    assert e["extra_args"] == ["--n-cpu-moe", str(M.DEFAULT_N_CPU_MOE), "--no-mmproj-offload", "-t", str(M.DEFAULT_THREADS), "-tb", str(M.DEFAULT_THREADS_BATCH), "-b", "2048", "-ub", "512"]
    assert e["vram_mib"] == M.DEFAULT_VRAM_MIB and e["gguf"].endswith("Epsilon-a4b-26b-IQ3_S.gguf") and e["mmproj"].endswith("mmproj-Q8_0.gguf")
    assert "\\" not in e["gguf"]                                                   # forward slashes: the file is JSON


def test_settings_owned_flags_are_never_written_into_the_entry(tmp_path):
    f = M.find_files(folder_like_the_users(tmp_path))
    args = " ".join(M.build_entry(f["model"], f["mmproj"])["extra_args"])
    for owned in ("--flash-attn", "-fa", "--cache-type", "-ctk", "-ctv", "--reasoning", "-c ", "-ngl", "--parallel", "--jinja", "--port", "--host"):
        assert owned not in args + " ", owned                                     # Lucy adds these from Settings, so they keep working
    assert "--reasoning" not in args                                              # the Reasoning-off flags are their own entry fields, not extra_args


def test_options_change_the_entry(tmp_path):
    f = M.find_files(folder_like_the_users(tmp_path))
    e = M.build_entry(f["model"], f["mmproj"], n_cpu_moe=14, vram_mib=7000, label="Epsilon 26B", threads=6, threads_batch=12)
    assert e["extra_args"][:2] == ["--n-cpu-moe", "14"] and e["vram_mib"] == 7000 and e["label"] == "Epsilon 26B" and "-t" in e["extra_args"] and e["extra_args"][e["extra_args"].index("-t") + 1] == "6"
    zero = M.build_entry(f["model"], f["mmproj"], n_cpu_moe=0)
    assert "--n-cpu-moe" not in zero["extra_args"]                                # 0 = every expert on the GPU
    novis = M.build_entry(f["model"], None)
    assert "--no-mmproj-offload" not in novis["extra_args"] and novis["mmproj"] == ""
    with pytest.raises(M.SetupError):
        M.build_entry(f["model"], f["mmproj"], n_cpu_moe=-1)


def test_paths_with_spaces_and_brackets_survive(tmp_path):
    d = tmp_path / "My Models (new)" / "Lucy-MOE"
    d.mkdir(parents=True)
    (d / "m [IQ3].gguf").write_bytes(b"x" * 10)
    e = M.build_entry(M.find_files(d)["model"], None)
    assert Path(e["gguf"]).is_file()


# ------------------------------------------------------------------------------------------ the change to llm_models.json
def entry(tmp_path):
    f = M.find_files(folder_like_the_users(tmp_path))
    return M.build_entry(f["model"], f["mmproj"])


def test_on_without_an_existing_file_replaces_only_the_12b_and_keeps_the_4b(tmp_path):
    rt = tmp_path / "runtime"
    r = M.apply(rt, entry(tmp_path), DEFAULTS)
    cfg = json.loads((rt / "data" / "llm_models.json").read_text(encoding="utf-8"))
    assert [m["id"] for m in cfg["models"]] == ["lucy-12b", "lucy-4b"] and cfg["models"][0]["label"] == "Lucy MoE" and cfg["models"][1] == DEFAULTS[1]
    assert cfg["_before_moe"] == {"models": None} and r["replaced"] is True
    assert not (rt / "data" / "llm_models.json.before-moe").exists()              # there was nothing to back up


def test_on_keeps_every_other_key_and_remembers_your_own_models_list(tmp_path):
    rt = tmp_path / "runtime"
    (rt / "data").mkdir(parents=True)
    mine = [dict(DEFAULTS[0], label="My 12B tweak"), DEFAULTS[1]]
    original = {"context_length": 32800, "vram_margin_mib": 900, "models": mine}
    (rt / "data" / "llm_models.json").write_text(json.dumps(original), encoding="utf-8")
    M.apply(rt, entry(tmp_path), DEFAULTS)
    cfg = json.loads((rt / "data" / "llm_models.json").read_text(encoding="utf-8"))
    assert cfg["context_length"] == 32800 and cfg["vram_margin_mib"] == 900 and cfg["_before_moe"] == {"models": mine}
    assert json.loads((rt / "data" / "llm_models.json.before-moe").read_text(encoding="utf-8")) == original      # a copy of the file as it was
    M.revert(rt)
    assert json.loads((rt / "data" / "llm_models.json").read_text(encoding="utf-8")) == original              # exactly as before


def test_off_without_an_earlier_list_removes_the_list_and_keeps_the_rest(tmp_path):
    rt = tmp_path / "runtime"
    (rt / "data").mkdir(parents=True)
    (rt / "data" / "llm_models.json").write_text(json.dumps({"context_length": 32800}), encoding="utf-8")
    M.apply(rt, entry(tmp_path), DEFAULTS)
    r = M.revert(rt)
    assert json.loads((rt / "data" / "llm_models.json").read_text(encoding="utf-8")) == {"context_length": 32800} and "built-in" in r["restored"]


def test_running_on_twice_keeps_the_first_undo_data(tmp_path):
    rt = tmp_path / "runtime"
    (rt / "data").mkdir(parents=True)
    (rt / "data" / "llm_models.json").write_text(json.dumps({"models": DEFAULTS}), encoding="utf-8")
    M.apply(rt, entry(tmp_path), DEFAULTS)
    M.apply(rt, dict(entry(tmp_path), vram_mib=7000), DEFAULTS)                      # a second run with other numbers
    cfg = json.loads((rt / "data" / "llm_models.json").read_text(encoding="utf-8"))
    assert cfg["_before_moe"] == {"models": DEFAULTS} and cfg["models"][0]["vram_mib"] == 7000 and len(cfg["models"]) == 2
    M.revert(rt)
    assert json.loads((rt / "data" / "llm_models.json").read_text(encoding="utf-8")) == {"models": DEFAULTS}


def test_a_list_without_the_12b_gets_the_moe_added(tmp_path):
    rt = tmp_path / "runtime"
    (rt / "data").mkdir(parents=True)
    (rt / "data" / "llm_models.json").write_text(json.dumps({"models": [DEFAULTS[1]]}), encoding="utf-8")
    r = M.apply(rt, entry(tmp_path), DEFAULTS)
    assert r["replaced"] is False and r["models"] == ["lucy-12b", "lucy-4b"]


def test_off_when_nothing_was_done_is_a_plain_message(tmp_path):
    with pytest.raises(M.SetupError, match="Nothing to undo"):
        M.revert(tmp_path / "runtime")
    (tmp_path / "runtime" / "data").mkdir(parents=True)
    (tmp_path / "runtime" / "data" / "llm_models.json").write_text(json.dumps({"context_length": 1}), encoding="utf-8")
    with pytest.raises(M.SetupError, match="Nothing to undo"):
        M.revert(tmp_path / "runtime")


def test_a_damaged_file_is_refused_and_left_untouched(tmp_path):
    rt = tmp_path / "runtime"
    (rt / "data").mkdir(parents=True)
    p = rt / "data" / "llm_models.json"
    p.write_text("{ not json", encoding="utf-8")
    with pytest.raises(M.SetupError, match="not valid JSON"):
        M.apply(rt, entry(tmp_path), DEFAULTS)
    assert p.read_text(encoding="utf-8") == "{ not json"
    p.write_text("[1, 2]", encoding="utf-8")
    with pytest.raises(M.SetupError, match="JSON object"):
        M.apply(rt, entry(tmp_path), DEFAULTS)


def test_a_file_saved_by_powershell_with_a_bom_is_read_and_written_without_one(tmp_path):
    rt = tmp_path / "runtime"
    (rt / "data").mkdir(parents=True)
    p = rt / "data" / "llm_models.json"
    p.write_bytes(b"\xef\xbb\xbf" + json.dumps({"context_length": 65536}).encode("utf-8"))
    M.apply(rt, entry(tmp_path), DEFAULTS)
    assert not p.read_bytes().startswith(b"\xef\xbb\xbf") and json.loads(p.read_text(encoding="utf-8"))["context_length"] == 65536


# ------------------------------------------------------------------------------------------ the command line
def test_cli_dry_run_changes_nothing_then_on_status_off(tmp_path, capsys):
    folder = folder_like_the_users(tmp_path)
    rt = tmp_path / "runtime"
    assert M.main(["on", "--runtime", str(rt), "--folder", str(folder), "--dry-run"]) == 0
    assert '"label": "Lucy MoE"' in capsys.readouterr().out and not (rt / "data" / "llm_models.json").exists()
    assert M.main(["on", "--runtime", str(rt), "--folder", str(folder), "--n-cpu-moe", "11", "--vram-mib", "8800"]) == 0
    out = capsys.readouterr().out
    assert "Restart Lucy Core" in out and "dspark" in out and "--n-cpu-moe 11" in out and "moe off" in out
    assert M.main(["status", "--runtime", str(rt), "--folder", str(folder)]) == 0
    out = capsys.readouterr().out
    assert "Lucy MoE" in out and "the MoE (moe on)" in out and "--n-cpu-moe: 11" in out and "8800" in out
    assert M.main(["off", "--runtime", str(rt)]) == 0
    assert "back to" in capsys.readouterr().out
    assert M.main(["off", "--runtime", str(rt)]) == 2 and "Nothing to undo" in capsys.readouterr().out


def test_cli_errors_are_plain_and_exit_2(tmp_path, capsys):
    assert M.main(["on", "--runtime", str(tmp_path / "rt"), "--folder", str(tmp_path / "missing")]) == 2
    assert "does not exist" in capsys.readouterr().out


def test_status_shows_what_lucy_measured_for_the_slot(tmp_path, capsys):
    rt = tmp_path / "runtime"
    (rt / "data").mkdir(parents=True)
    (rt / "data" / "llm_state.json").write_text(json.dumps({"vram_learned": {"lucy-12b:65536:q8_0:fa-off:moe9": 9100, "lucy-4b:65536:q8_0": 4000}}), encoding="utf-8")
    assert M.main(["status", "--runtime", str(rt), "--folder", str(tmp_path / "none")]) == 0
    out = capsys.readouterr().out
    assert "9100 MiB" in out and "4000" not in out


# ------------------------------------------------------------------------------------------ Reasoning OFF modes and the other options
def files(tmp_path):
    f = M.find_files(folder_like_the_users(tmp_path))
    return f["model"], f["mmproj"]


def test_the_default_turns_reasoning_off_without_the_forced_budget_and_asks_the_template(tmp_path):
    e = M.build_entry(*files(tmp_path))
    assert e["reasoning_off_args"] == ["--reasoning", "off"] and "--reasoning-budget" not in e["reasoning_off_args"]
    assert e["reasoning_off_request"] == {"chat_template_kwargs": {"enable_thinking": False}} and "reasoning_on_args" not in e and "reasoning_on_request" not in e


def test_each_off_mode(tmp_path):
    m, mm = files(tmp_path)
    lucy = M.build_entry(m, mm, off_mode="lucy")
    assert "reasoning_off_args" not in lucy and "reasoning_off_request" not in lucy           # Lucy's own default flags (budget 0)
    flag = M.build_entry(m, mm, off_mode="flag-only")
    assert flag["reasoning_off_args"] == ["--reasoning", "off"] and "reasoning_off_request" not in flag
    with pytest.raises(M.SetupError, match="--off-mode"):
        M.build_entry(m, mm, off_mode="nonsense")


def test_a_thinking_cap_for_reasoning_on(tmp_path):
    m, mm = files(tmp_path)
    assert M.build_entry(m, mm, on_budget=512)["reasoning_on_args"] == ["--reasoning", "on", "--reasoning-budget", "512"]
    assert M.build_entry(m, mm, on_budget=0)["reasoning_on_args"][-1] == "0"
    with pytest.raises(M.SetupError, match="--on-budget"):
        M.build_entry(m, mm, on_budget=-1)


def test_mmproj_offload_and_extra_args_options(tmp_path):
    m, mm = files(tmp_path)
    e = M.build_entry(m, mm, keep_mmproj_in_ram=False, extra_args=["--moe-cache-mib", "1024"])
    assert "--no-mmproj-offload" not in e["extra_args"] and e["extra_args"][-2:] == ["--moe-cache-mib", "1024"]


def test_cli_options_reach_the_entry_and_status_shows_the_reasoning_setup(tmp_path, capsys):
    folder = folder_like_the_users(tmp_path)
    rt = tmp_path / "runtime"
    assert M.main(["on", "--runtime", str(rt), "--folder", str(folder), "--off-mode", "flag-only", "--on-budget", "256", "--allow-mmproj-offload",
                   "--extra-arg=--moe-cache-mib", "--extra-arg=512", "--n-cpu-moe", "6"]) == 0
    out = capsys.readouterr().out
    assert "Reasoning OFF: flag-only" in out and ".\\lucy.ps1 moe probe" in out.replace("\\\\", "\\")
    cfg = json.loads((rt / "data" / "llm_models.json").read_text(encoding="utf-8"))
    e = cfg["models"][0]
    assert e["reasoning_off_args"] == ["--reasoning", "off"] and "reasoning_off_request" not in e and e["reasoning_on_args"][-1] == "256"
    assert "--no-mmproj-offload" not in e["extra_args"] and e["extra_args"][:2] == ["--n-cpu-moe", "6"] and e["extra_args"][-2:] == ["--moe-cache-mib", "512"]
    assert M.main(["status", "--runtime", str(rt), "--folder", str(folder)]) == 0
    out = capsys.readouterr().out
    assert "Reasoning OFF: flags ['--reasoning', 'off']" in out and "Reasoning ON:  flags ['--reasoning', 'on', '--reasoning-budget', '256']" in out


def test_probe_is_a_subcommand_of_moe(monkeypatch):
    from lucy import moe_probe
    seen = {}
    monkeypatch.setattr(moe_probe, "main", lambda argv: seen.setdefault("argv", argv) and 0)
    assert M.main(["probe", "--port", "5", "--timeout", "9"]) == 0
    assert seen["argv"] == ["--port", "5", "--timeout", "9"]
