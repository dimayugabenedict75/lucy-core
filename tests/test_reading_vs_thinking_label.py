"""The wait before Lucy's first word is labelled honestly (2026-12-05): "Reading..." while the model reads the prompt
(chat, persona, tools), "Thinking..." only when it really reasons (llama.cpp streams reasoning_content). With
reasoning off the user saw "Thinking..." for 20-40 s that was all prompt reading."""
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_a_reasoning_model_is_announced_once_and_its_reasoning_is_never_shown():
    pytest.importorskip("httpx")
    from _loop_helpers import ANS, run
    r = run([{"reasoning": ["Let me think ", "about this."], "content": ["Hello!"], "finish": "stop"}])
    assert r.activities.count("reasoning") == 1
    assert r.text == "Hello!" and "think about" not in r.text


def test_no_reasoning_no_thinking_label():
    pytest.importorskip("httpx")
    from _loop_helpers import ANS, run
    r = run([ANS("Hi there.")])
    assert "reasoning" not in r.activities and "think" in r.activities


def test_the_page_says_reading_for_think_and_thinking_for_reasoning():
    js = (ROOT / "ui" / "chat.js").read_text(encoding="utf-8")
    assert "<span>Reading...</span>" in js and "<span>Thinking...</span>" not in js
    assert "'think': 'Reading...'" in js and "'reasoning': 'Thinking...'" in js
