"""V6 B3: the launch settings that make her read faster. Flash attention is a Settings switch, OFF by default (the
session 8 bench on the user's RX 9060 XT: the 12B read 1043 vs 744 t/s empty and 629 vs 199 t/s with 8k tokens in the
chat); with it off the cache is f16 (a quantized V cache needs flash attention). A model that does not load that
way is loaded with it on, and Lucy says so. The 4B runs with --swa-full (Gemma's sliding-window cache could only be
resumed from 2048-token checkpoints: each chat-title call cost it a ~6 s re-read)."""
import asyncio
import json
from pathlib import Path

import pytest

from lucy.server import llm_manager as LM

ROOT = Path(__file__).resolve().parents[1]


def mk(tmp_path, state=None):
    rt = tmp_path / "runtime"
    (rt / "data").mkdir(parents=True)
    exe = tmp_path / "llama-server.exe"
    exe.write_bytes(b"x")
    for n in ("big.gguf", "small.gguf"):
        (tmp_path / n).write_bytes(b"GGUF")
    cfg = {"llama_server": exe.as_posix(), "context_length": 32768, "models": [
        {"id": "big", "label": "Big", "port": 18080, "temperature": 0.7, "gguf": (tmp_path / "big.gguf").as_posix()},
        {"id": "small", "label": "Small", "port": 18081, "temperature": 0.5, "swa_full": True,
         "gguf": (tmp_path / "small.gguf").as_posix()}]}
    (rt / "data" / "llm_models.json").write_text(json.dumps(cfg), encoding="utf-8")
    (rt / "data" / "llm_state.json").write_text(json.dumps(state or {"active": "big"}), encoding="utf-8")
    return LM.LLMManager(runtime=rt)


def _flag(argv, name):
    return argv[argv.index(name) + 1]


def test_flash_attention_is_off_by_default_with_an_f16_cache(tmp_path):
    m = mk(tmp_path)
    argv = m._build_argv(m.models["big"])
    assert _flag(argv, "--flash-attn") == "off"
    assert _flag(argv, "--cache-type-k") == "f16" and _flag(argv, "--cache-type-v") == "f16"
    assert LM.DEFAULT_STATE["flash_attn"] == "off"


def test_an_older_state_file_without_the_setting_gets_fast_reading(tmp_path):
    m = mk(tmp_path, {"active": "big", "kv_cache": "q8_0"})                 # the user's file from before V6
    assert m.state["flash_attn"] == "off" and m._fa_for(m.models["big"]) == "off"


def test_flash_attention_on_uses_the_kv_setting(tmp_path):
    m = mk(tmp_path, {"active": "big", "flash_attn": "on", "kv_cache": "q4_0"})
    argv = m._build_argv(m.models["big"])
    assert _flag(argv, "--flash-attn") == "on" and _flag(argv, "--cache-type-v") == "q4_0"


def test_swa_full_only_for_the_model_that_asks_for_it(tmp_path):
    m = mk(tmp_path)
    assert "--swa-full" in m._build_argv(m.models["small"])
    assert "--swa-full" not in m._build_argv(m.models["big"])
    four = next(x for x in LM.DEFAULT_MODELS_CFG["models"] if x["id"] == "lucy-4b")
    twelve = next(x for x in LM.DEFAULT_MODELS_CFG["models"] if x["id"] == "lucy-12b")
    assert four.get("swa_full") is True and not twelve.get("swa_full")


def test_the_settings_switch_reloads_and_rejects_nonsense(tmp_path):
    m = mk(tmp_path)
    assert m.update({"flash_attn": "on"}) == ["restart"]
    assert json.loads(m.state_path.read_text(encoding="utf-8"))["flash_attn"] == "on"
    assert m.update({"flash_attn": "on"}) == []                                # no change: no reload
    assert m.update({"flash_attn": False}) == ["restart"] and m.state["flash_attn"] == "off"
    with pytest.raises(ValueError):
        m.update({"flash_attn": "maybe"})


def test_the_memory_planner_learns_each_mode_apart(tmp_path):
    m = mk(tmp_path, {"active": "big", "flash_attn": "on", "kv_cache": "q8_0"})
    assert m._vram_key(m.models["big"]) == "big:32768:q8_0"                  # unchanged: what it learned stays valid
    m.update({"flash_attn": "off"})
    assert m._vram_key(m.models["big"]) == "big:32768:f16:fa-off"
    assert m._vram_key(m.models["small"]) == "small:32768:f16:fa-off:swa-full"


class _Proc:
    returncode = None

    def poll(self):
        return None


def test_a_model_that_does_not_load_with_flash_attention_off_loads_with_it_on(tmp_path, monkeypatch):
    m = mk(tmp_path)
    launched = []

    def launch(target):
        launched.append(m._build_argv(target))
        return _Proc()

    async def wait_ready(target, proc):
        if _flag(launched[-1], "--flash-attn") == "off":
            raise RuntimeError("Big exited with code 1; see runtime/logs/llama_big.log")   # e.g. out of GPU memory

    async def healthy(port):
        return False

    async def fit(target):
        m.fallback_note = ""
        return target, None

    async def learn(target, free):
        return None
    monkeypatch.setattr(m, "_launch", launch)
    monkeypatch.setattr(m, "_wait_ready", wait_ready)
    monkeypatch.setattr(m, "_healthy", healthy)
    monkeypatch.setattr(m, "_fit_target", fit)
    monkeypatch.setattr(m, "_learn_vram", learn)
    monkeypatch.setattr(LM, "stop_port", lambda port: None)
    asyncio.run(m.ensure_active())
    assert [_flag(a, "--flash-attn") for a in launched] == ["off", "on"]
    assert _flag(launched[1], "--cache-type-v") == "q8_0"                     # back to the KV setting
    assert m.phase == "idle" and "flash attention on" in m.fallback_note and "Big" in m.message
    assert m.state["flash_attn"] == "off"                                      # the choice is kept...
    assert m._fa_for(m.models["big"]) == "on" and m._fa_for(m.models["small"]) == "off"   # ...only Big runs on
    # choosing Fast again in Settings tries again
    assert m.update({"flash_attn": "off"}) == ["restart"] and m._fa_for(m.models["big"]) == "off"


def test_status_tells_the_page_the_setting_and_what_runs(tmp_path, monkeypatch):
    m = mk(tmp_path)

    async def healthy(port):
        return False
    monkeypatch.setattr(m, "_healthy", healthy)
    st = asyncio.run(m.status())
    assert st["flash_attn"] == "off" and st["flash_attn_now"] == "off" and st["kv_now"] == "f16"


def test_the_settings_page_has_the_switch():
    html = (ROOT / "ui" / "chat.html").read_text(encoding="utf-8")
    js = (ROOT / "ui" / "chat.js").read_text(encoding="utf-8")
    assert '<select id="flashAttnSelect">' in html and '<option value="off" selected>Fast' in html
    assert "{id: 'flashAttnSelect', key: 'flash_attn'}" in js and "key === 'flash_attn'" in js
    assert "st.flash_attn_now === 'on'" in js                                  # tells when Fast did not fit
