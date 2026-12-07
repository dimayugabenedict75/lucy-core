"""PowerPoint tools (V5 B6: they had no tests): slide specs, the markdown deck format, and a real deck made, edited
and read back with python-pptx."""
from types import SimpleNamespace

import pytest

from lucy.tools import _office as O
from lucy.tools import pptx_tools as P


def test_norm_slide_picks_a_layout_from_the_content():
    assert P.norm_slide("Welcome", 1)["layout"] == "title"
    assert P.norm_slide({"title": "Plan", "bullets": ["a", "b"]}, 2)["layout"] == "bullets"
    assert P.norm_slide({"title": "Compare", "left": ["x"], "right": ["y"]}, 3)["layout"] == "two_column"
    assert P.norm_slide({"title": "Data", "table": [["a", "b"], ["1", "2"]]}, 4)["layout"] == "table"
    assert P.norm_slide({"title": "Part 2"}, 5)["layout"] == "section"
    assert P.norm_slide({"title": "X", "layout": "Title and Content", "text": "t"}, 6)["layout"] == "bullets"


def test_norm_slide_explains_bad_input():
    with pytest.raises(O.OfficeError):
        P.norm_slide(42, 1)
    with pytest.raises(O.OfficeError) as e:
        P.norm_slide({"layout": "table", "table": [["a"]]}, 3)
    assert "needs a 'title'" in str(e.value)
    with pytest.raises(O.OfficeError):
        P.norm_slide({"title": "c", "chart": "not json"}, 2)


def test_markdown_deck_splits_slides_titles_bullets_and_notes():
    md = "# Lucy update\nWhat changed this week\n\n---\n\n## Voice\n- no stutters\n- faster start\nNotes: say thanks\n\n---\n## Numbers\n| a | b |\n|---|---|\n| 1 | 2 |\n"
    slides = P.parse_deck_markdown(md)
    assert len(slides) == 3
    assert slides[0]["title"] == "Lucy update" and slides[0].get("subtitle") == "What changed this week"
    assert [b["text"] for b in slides[1]["bullets"]] == ["no stutters", "faster start"]
    assert slides[1]["notes"] == "say thanks"
    assert slides[2]["title"] == "Numbers" and slides[2]["table"]


@pytest.fixture
def files(tmp_path, monkeypatch):
    pytest.importorskip("pptx")
    from pathlib import Path
    monkeypatch.setattr(O, "resolve_path", lambda raw: Path(raw))          # no safe-root check in the test
    monkeypatch.setattr(O, "deliver", lambda target: f"delivered {Path(target).name}")
    return tmp_path


def _texts(path):
    import pptx
    prs = pptx.Presentation(str(path))
    out = []
    for slide in prs.slides:
        bits = [sh.text_frame.text for sh in slide.shapes if sh.has_text_frame and sh.text_frame.text.strip()]
        out.append(" | ".join(bits))
    return out


def test_create_then_edit_a_real_deck(files):
    ctx = SimpleNamespace(session_id="t")
    deck = files / "update.pptx"
    r = P._create({"path": str(deck), "slides": [{"title": "Lucy update", "subtitle": "December"},
                                                 {"title": "Voice", "bullets": ["no stutters", "faster start"]},
                                                 {"title": "Old slide", "bullets": ["remove me"]}]}, ctx)
    assert r == "delivered update.pptx", r
    t = _texts(deck)
    assert len(t) == 3 and "Lucy update" in t[0] and "no stutters" in t[1]
    r = P._edit({"path": str(deck), "ops": [{"op": "delete_slide", "slide": 3},
                                            {"op": "replace_text", "find": "faster start", "replace": "sooner first sound"}]}, ctx)
    assert r == "delivered update.pptx", r
    t = _texts(deck)
    assert len(t) == 2 and "sooner first sound" in t[1] and "remove me" not in " ".join(t)


def test_edit_errors_are_plain_words(files):
    ctx = SimpleNamespace(session_id="t")
    assert P._edit({"path": str(files / "missing.pptx"), "ops": [{"op": "delete_slide", "slide": 1}]}, ctx).startswith("Error: file not found")
    assert "must end with .pptx" in P._create({"path": str(files / "x.docx"), "slides": ["a"]}, ctx)
    P._create({"path": str(files / "d.pptx"), "slides": ["Only"]}, ctx)
    assert "'ops' is empty" in P._edit({"path": str(files / "d.pptx"), "ops": []}, ctx)
