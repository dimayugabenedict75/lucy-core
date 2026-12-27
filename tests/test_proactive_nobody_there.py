"""V8 R: no greeting or check-in into a window nobody is sitting at."""
from types import SimpleNamespace as NS

import pytest

from lucy.proactive.watchers import _nobody_there


def ctx(state, open_for=600):
    aware = None if state is None else NS(picture=lambda now: NS(state=state))
    return NS(awareness=aware, ui_connected_for=open_for, now=0.0)


@pytest.mark.parametrize("state,open_for,expected", [
    ("away", 600, True), ("steady", 600, False), ("flow", 600, False),
    ("away", 30, False),        # just opened, maybe from the phone
    (None, 600, False),         # noticing switched off
])
def test_nobody_there(state, open_for, expected):
    assert _nobody_there(ctx(state, open_for)) is expected


def test_paused_noticing_changes_nothing():
    assert not _nobody_there(NS(awareness=NS(picture=lambda now: None), ui_connected_for=600, now=0.0))
