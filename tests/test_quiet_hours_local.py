"""K6: quiet hours use the PC's local clock time, not UTC (checked for a UTC+8 user)."""
from datetime import datetime, timedelta, timezone

from lucy.proactive.config import in_quiet_hours, quiet_ends_at

UTC8 = timezone(timedelta(hours=8))


def test_quiet_hours_follow_the_local_clock_utc_plus_8():
    late = datetime(2026, 11, 28, 23, 30, tzinfo=UTC8)              # 15:30 UTC: NOT quiet in UTC terms
    morning = datetime(2026, 11, 29, 8, 0, tzinfo=UTC8)             # 00:00 UTC: would be quiet in UTC terms
    assert in_quiet_hours(late, "23:00", "07:00") is True
    assert in_quiet_hours(morning, "23:00", "07:00") is False
    assert in_quiet_hours(datetime(2026, 11, 29, 6, 59, tzinfo=UTC8), "23:00", "07:00") is True
    assert in_quiet_hours(late, "07:00", "07:00") is False                   # empty window
    end = quiet_ends_at(late, "07:00")
    assert (end.hour, end.minute, end.tzinfo) == (7, 0, UTC8) and end.date() == morning.date()


def test_engine_clock_is_local_not_utc():
    import inspect
    from lucy.proactive import engine
    src = inspect.getsource(engine)
    assert "datetime.fromtimestamp(self.clock() if ts is None else ts, self.tz())" in src
    assert "utcnow" not in src and "utcfromtimestamp" not in src
