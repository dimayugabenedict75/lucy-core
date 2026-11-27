"""One clock: the PC's local time. Fails if UTC helpers, UTC SQL defaults or a timezone setting come back (that was the 8-hour bug)."""
import pathlib, re, sys

import pytest

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "src"))

from lucy import clock  # noqa: E402


# ====================================================================================================
# no UTC anywhere
# ====================================================================================================

SKIP = {"install_proactive.py"}


def test_no_utc_helpers_in_python_code():
    bad = []
    for f in (ROOT / "src" / "lucy").rglob("*.py"):
        if f.name in SKIP or "__pycache__" in f.parts:
            continue
        for n, line in enumerate(f.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            code = line.split("#", 1)[0]
            if re.search(r"utcnow\(|time\.gmtime\(|datetime\.now\(\s*(datetime\.)?timezone\.utc", code):
                bad.append(f"{f.relative_to(ROOT)}:{n}")
            if re.search(r"strftime\('%Y-%m-%d %H:%M:%S',\s*'now'\s*\)", code):         # SQLite default = UTC
                bad.append(f"{f.relative_to(ROOT)}:{n} (SQL 'now' without 'localtime')")
    assert not bad, bad


def test_ui_does_not_stamp_times_in_utc():
    for name in ("chat.js", "health.html", "memory.html"):
        text = (ROOT / "ui" / name).read_text(encoding="utf-8")
        assert "toISOString" not in text.replace("(not UTC", ""), name


def test_clock_roundtrip_and_label():
    s = clock.now_str(1_700_000_000)
    assert re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d", s)
    assert abs(clock.parse(s) - 1_700_000_000) < 1
    assert clock.parse("garbage") is None and clock.parse(None) is None
    assert re.search(r"\(UTC[+-]\d\d:\d\d\)$", clock.tz_label())
    assert "localtime" in clock.SQL_NOW

# ====================================================================================================
# no timezone setting
# ====================================================================================================

def test_no_code_path_resolves_timezones_over_the_network_or_through_zoneinfo():
    for f in (ROOT / "src" / "lucy").rglob("*.py"):
        if f.name == "install_proactive.py":           # old one-off installer, not loaded by the app
            continue
        text = f.read_text(encoding="utf-8", errors="replace")
        assert "timeapi" not in text.lower(), f
        assert "zoneinfo" not in text and "tz_config" not in text, f


def test_ui_has_no_timezone_selector():
    html = (ROOT / "ui" / "chat.html").read_text(encoding="utf-8")
    js = (ROOT / "ui" / "chat.js").read_text(encoding="utf-8")
    assert "timezoneSelect" not in html + js and "/api/settings/timezone" not in js


def test_tzdata_is_no_longer_required():
    assert not re.search(r"^\s*tzdata\b", (ROOT / "requirements.txt").read_text(encoding="utf-8"), re.M)


def test_timezone_endpoints_are_gone_and_stored_times_use_the_pc_clock():
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    from lucy.server import api
    h = {"X-API-Key": api.DEV_API_KEY}
    c = TestClient(api.app)
    assert c.get("/api/settings/timezone", headers=h).status_code in (404, 405)
    assert c.post("/api/settings/timezone", headers=h, json={"timezone": "utc"}).status_code in (404, 405)
    assert api._get_tz_modifier() == "localtime"
