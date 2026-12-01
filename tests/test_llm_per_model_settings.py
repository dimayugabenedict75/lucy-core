"""Each model keeps its own temperature and reasoning setting across switches and restarts (llm_manager "per_model")."""
import json

from lucy.server.llm_manager import LLMManager

def test_each_model_remembers_its_own_temperature_and_reasoning(tmp_path):
    m = LLMManager(runtime=tmp_path)
    big, small = m.cfg["models"][0]["id"], m.cfg["models"][1]["id"]
    m.update({"model": big})
    m.update({"temperature": 0.9})
    m.update({"reasoning": True})
    assert m.update({"model": small}) == ["switch"]
    assert m.state["temperature"] == m.models[small]["temperature"]          # first visit: the model's preset
    m.update({"temperature": 0.35})
    m.update({"model": big})
    assert m.state["temperature"] == 0.9 and m.state["reasoning"] is True    # back: its own choices again
    again = LLMManager(runtime=tmp_path)                                      # survives a restart
    again.update({"model": small})
    assert again.state["temperature"] == 0.35


def test_a_broken_per_model_entry_is_ignored(tmp_path):
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "llm_state.json").write_text(json.dumps({"per_model": {"ghost": {}, "lucy-4b": "x"}}))
    m = LLMManager(runtime=tmp_path)
    assert m.state["per_model"] == {}
