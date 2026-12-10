from datetime import datetime, timedelta, timezone

import pytest

from tgpull.when import parse_when

TZ = timezone(timedelta(hours=5))
NOW = datetime(2026, 12, 10, 11, 30, tzinfo=TZ)


def test_clock_today():
    assert parse_when("01:52", NOW) == datetime(2026, 12, 10, 1, 52, tzinfo=TZ)


def test_clock_in_the_future_means_yesterday():
    assert parse_when("23:10", NOW) == datetime(2026, 12, 9, 23, 10, tzinfo=TZ)


def test_durations():
    assert parse_when("2h", NOW) == NOW - timedelta(hours=2)
    assert parse_when("30m", NOW) == NOW - timedelta(minutes=30)
    assert parse_when("1d", NOW) == NOW - timedelta(days=1)


def test_dates():
    assert parse_when("2026-12-09", NOW) == datetime(2026, 12, 9, tzinfo=TZ)
    assert parse_when("2026-12-09 14:05", NOW) == datetime(2026, 12, 9, 14, 5, tzinfo=TZ)


def test_day_words():
    assert parse_when("today", NOW) == datetime(2026, 12, 10, tzinfo=TZ)
    assert parse_when("Yesterday", NOW) == datetime(2026, 12, 9, tzinfo=TZ)


@pytest.mark.parametrize("bad", ["last week", "25:00", "12-09"])
def test_rejects_unknown(bad):
    with pytest.raises(ValueError):
        parse_when(bad, NOW)
