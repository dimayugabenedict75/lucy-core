"""C1 / C2: ordinary sentences offer room_lights, and ordinary colour names work."""
import pytest

from lucy.room.lights import parse_color
from lucy.tools.routing import select_tools


@pytest.mark.parametrize("said", [
    "change rgb to red", "make my keyboard red", "change the color of my mouse to blue", "set my ram to green",
    "make everything purple", "turn the case blue", "i want my keyboard colour white",
    "make my graphics card red", "set the video card to green", "turn my motherboard blue",
])
def test_lights_are_offered(said):
    assert "room_lights" in select_tools(said)


@pytest.mark.parametrize("said", [
    "my red keyboard stopped typing", "how much ram does this pc have", "make a red button in the page",
    "my mouse is double clicking", "change the case of this text to upper",
])
def test_lights_are_not_offered(said):
    assert "room_lights" not in select_tools(said)


@pytest.mark.parametrize("name,rgb", [
    ("sky blue", (80, 180, 255)), ("Sky-Blue", (80, 180, 255)), ("navy", (0, 0, 128)), ("lime", (50, 255, 0)),
    ("#f00", (255, 0, 0)), ("light blue", (127, 127, 255)), ("dark red", (127, 0, 0)), ("ff8800", (255, 136, 0)),
])
def test_colour_names(name, rgb):
    assert parse_color(name) == rgb


def test_a_wrong_name_lists_close_ones():
    with pytest.raises(ValueError, match="purple"):
        parse_color("purpel")
    with pytest.raises(ValueError):
        parse_color("bad")                        # three hex letters without # are a word, not a colour


def test_profiles_listed_with_their_file_ending_are_still_found():
    from types import SimpleNamespace as NS
    from lucy.room.lights import _profile
    c = NS(profiles=[NS(name=n) for n in ("Purple.orp", "Lucy backup.orp", "Lucy backup")])
    assert _profile(c, "purple") == "Purple.orp"
    assert _profile(c, "Lucy backup") == "Lucy backup"
    assert _profile(c, "nope") == ""
