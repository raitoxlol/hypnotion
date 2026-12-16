from datetime import datetime
import pytest
from conftest import hypnotion
from importlib import import_module

Schedule = import_module(hypnotion.__name__ + ".schedules").Schedule
NOW = datetime.fromisoformat("2026-12-11T13:59:00+00:00").timestamp()  # Friday


def times(rule, start=NOW, zone="UTC", count=3):
    schedule = Schedule.parse(rule, zone, start)
    return schedule.preview(schedule.after(start), count)


def test_named_days_ranges_lists_step_and_sunday():
    assert times("0,15 14-18/2 * DEC MON-FRI") == [
        "2026-12-11T14:00:00+00:00", "2026-12-11T14:15:00+00:00", "2026-12-11T16:00:00+00:00"]
    assert times("0 9 * * 7") == times("sun 09:00") == times("0 9 * * 0")
    assert times("fri-sun 09:00") == times("0 9 * * 5-7")
    assert times("weekdays at 09:00", zone="Asia/Tokyo") == [
        "2026-12-14T09:00:00+09:00", "2026-12-15T09:00:00+09:00", "2026-12-16T09:00:00+09:00"]
    assert times("weekends 09:00")[0] == "2026-12-12T09:00:00+00:00"
    assert times("@monthly")[1] == "2027-02-01T00:00:00+00:00"
    assert times("0 10 13 * FRI")[:2] == ["2026-12-13T10:00:00+00:00", "2026-12-18T10:00:00+00:00"]
    assert times("0 0 29 FEB *")[0] == "2028-02-29T00:00:00+00:00"
    assert times("*/15 * * * *")[1] == "2026-12-11T14:15:00+00:00"


def test_interval_and_once():
    t = Schedule.parse("every 2 hours", "UTC", NOW)
    assert t.after(NOW) == NOW + 7200
    assert t.after(NOW + 100000, NOW) == NOW + 7200 * 14
    assert times("in 20m") == ["2026-12-11T14:19:00+00:00"]
    assert times("2026-12-12 00:15", zone="Asia/Tokyo") == ["2026-12-12T00:15:00+09:00"]
    assert times("2026-12-12T00:15:00+09:00") == ["2026-12-11T15:15:00+00:00"]
    assert times("2025-10-01 16:00") == []


def test_dst_skip_gap_and_only_first_repeated_time():
    ny = "America/New_York"
    spring = datetime.fromisoformat("2026-03-07T02:00:00-05:00").timestamp()
    assert times("daily 02:30", spring, ny)[:2] == [
        "2026-03-07T02:30:00-05:00", "2026-03-09T02:30:00-04:00"]
    assert times("every 24h", spring, ny)[0] == "2026-03-08T03:00:00-04:00"
    fall = datetime.fromisoformat("2026-11-01T00:00:00-04:00").timestamp()
    assert times("30 1 * * *", fall, ny)[:2] == [
        "2026-11-01T01:30:00-04:00", "2026-11-02T01:30:00-05:00"]
    assert times("30 1 * * *", fall + 7200, ny)[0] == "2026-11-02T01:30:00-05:00"
    with pytest.raises(ValueError):
        times("2026-03-08 02:30", spring, ny)


@pytest.mark.parametrize("value", ["", "tomorrow", "60 * * * *", "99 12 * * *", "0 24 * * *",
    "* * 0 * *", "* * * * 8", "@never", "*/0 * * * *", "* 22-6 * * *", "* * * * sun-", "1,,4 * * * *",
    "0 0 31 FEB *", "0 0 * * * *", "daily 13:82", "every 0m", "every 2 seconds", "2026-02-30 12:09", None])
def test_bad_rule(value):
    with pytest.raises(ValueError):
        times(value)


def test_bad_zone_is_an_error():
    with pytest.raises(ValueError):
        times("@daily", zone="No/Such_Zone")


def test_relative_times_never_fire_early_and_roundtrip():
    clock = NOW + 0.87
    for text in ("every 2 hours", "in 120 minutes", "every 120m"):
        rule = Schedule.parse(text, "Asia/Tokyo", clock)
        assert rule.after(clock) == NOW + 7201
        assert Schedule.parse(rule.expression, rule.zone.key, clock) == rule
    with pytest.raises(ValueError):
        times("2027-05-01T09:00+04:99")
