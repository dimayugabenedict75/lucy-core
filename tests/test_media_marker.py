"""send_file / office tools answer "MEDIA:<path>[ caption]". A path can contain spaces ("Project Plan.docx")."""
import asyncio

from lucy import paths
from lucy.server import agent_loop as AL
from lucy.tools import registry as R


def _mk(tmp_path, monkeypatch, name):
    monkeypatch.setattr(paths, "SAFE_ROOT", tmp_path)
    f = tmp_path / "runtime" / "downloads" / name
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(b"x")
    return f


def test_path_with_spaces_survives(tmp_path, monkeypatch):
    f = _mk(tmp_path, monkeypatch, "Project Plan.docx")
    assert AL.media_path_of("MEDIA:runtime/downloads/Project Plan.docx") == "runtime/downloads/Project Plan.docx"
    assert AL.media_path_of(f"MEDIA:{f.as_posix()}") == f.as_posix()                   # absolute


def test_caption_is_not_part_of_the_path(tmp_path, monkeypatch):
    _mk(tmp_path, monkeypatch, "Project Plan.docx")
    assert AL.media_path_of("MEDIA:runtime/downloads/Project Plan.docx here you go, it has 3 pages") == "runtime/downloads/Project Plan.docx"
    _mk(tmp_path, monkeypatch, "plan.docx")
    assert AL.media_path_of("MEDIA:runtime/downloads/plan.docx hello there") == "runtime/downloads/plan.docx"


def test_unchanged_behaviour_for_simple_and_unknown_paths(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "SAFE_ROOT", tmp_path)
    assert AL.media_path_of("MEDIA:stickers/Happy.png") == "stickers/Happy.png"       # no space: as before
    assert AL.media_path_of("MEDIA:nope/missing file.png caption") == "nope/missing"     # nothing exists: old first-word fallback


def test_send_file_then_parse_end_to_end(tmp_path, monkeypatch):
    f = _mk(tmp_path, monkeypatch, "Q3 Budget Report.docx")
    reg = R.Registry()
    reg.discover("lucy.tools")
    res = asyncio.run(reg.run("send_file", {"file_path": f.as_posix(), "caption": "the report"}))
    assert res.startswith("MEDIA:")
    assert (tmp_path / AL.media_path_of(res)).is_file()
