"""V8 I: the n-gram switch file."""
from types import SimpleNamespace

from lucy.server.llm_manager import LLMManager


def test_only_the_known_word_turns_it_on(tmp_path):
    me = SimpleNamespace(data_dir=tmp_path)
    assert LLMManager._spec_args(me) == []
    for text, want in [("ngram-mod\r\n", ["--spec-type", "ngram-mod"]), ("--host 0.0.0.0", []), ("", [])]:
        (tmp_path / "spec.txt").write_text(text, encoding="utf-8-sig")
        assert LLMManager._spec_args(me) == want
