"""Deterministic business-time tests (SLA-02, E2E-10)."""

import datetime as dt
import random
from zoneinfo import ZoneInfo

import pytest

from app.modules.sla.calendar import BusinessCalendar, add_business_seconds, business_seconds_between

UTC = dt.UTC
NINE_TO_FIVE = {d: [["09:00", "17:00"]] for d in ("mon", "tue", "wed", "thu", "fri")}
LON = ZoneInfo("Europe/London")


def local(y, mo, d, h, mi, tz=LON):
    return dt.datetime(y, mo, d, h, mi, tzinfo=tz).astimezone(UTC)


def test_e2e_10_friday_late_with_monday_holiday():
    # Fri 4 Dec 2026 16:55 London; Monday 7 Dec is a holiday; 1 business hour target.
    cal = BusinessCalendar.from_config("Europe/London", NINE_TO_FIVE, {dt.date(2026, 12, 7)})
    start = local(2026, 12, 4, 16, 55)
    due = add_business_seconds(cal, start, 3600)
    assert due == local(2026, 12, 8, 9, 55)         # 5 min Friday + 55 min Tuesday
    assert business_seconds_between(cal, start, due) == 3600


def test_submission_outside_hours_starts_next_window():
    cal = BusinessCalendar.from_config("Europe/London", NINE_TO_FIVE)
    sat = local(2026, 12, 5, 11, 0)
    assert add_business_seconds(cal, sat, 1800) == local(2026, 12, 7, 9, 30)
    assert business_seconds_between(cal, sat, local(2026, 12, 7, 8, 59)) == 0


def test_dst_spring_forward_keeps_local_working_hours():
    # UK clocks go forward Sun 29 Mar 2026. Mon 30 Mar 09:00 BST == 08:00 UTC.
    cal = BusinessCalendar.from_config("Europe/London", NINE_TO_FIVE)
    fri = local(2026, 3, 27, 16, 0)                 # 16:00 GMT == 16:00 UTC
    due = add_business_seconds(cal, fri, 2 * 3600)
    assert due == dt.datetime(2026, 3, 30, 9, 0, tzinfo=UTC)   # 10:00 BST Monday
    assert due.astimezone(LON).hour == 10


def test_multiple_windows_and_lunch_break():
    cal = BusinessCalendar.from_config("UTC", {"mon": [["09:00", "12:00"], ["13:00", "17:00"]]})
    start = dt.datetime(2026, 11, 23, 11, 30, tzinfo=UTC)   # Monday
    assert add_business_seconds(cal, start, 3600) == dt.datetime(2026, 11, 23, 13, 30, tzinfo=UTC)


def test_24x7_when_no_calendar():
    s = dt.datetime(2026, 1, 1, tzinfo=UTC)
    assert add_business_seconds(None, s, 90) == s + dt.timedelta(seconds=90)
    assert business_seconds_between(None, s, s + dt.timedelta(hours=2)) == 7200


def test_add_and_between_are_inverse_randomised():
    cal = BusinessCalendar.from_config("America/New_York", NINE_TO_FIVE, {dt.date(2026, 11, 26)})
    rnd = random.Random(42)
    for _ in range(200):
        start = dt.datetime(2026, 1, 1, tzinfo=UTC) + dt.timedelta(minutes=rnd.randrange(0, 525_600))
        secs = rnd.randrange(0, 40 * 3600)
        assert business_seconds_between(cal, start, add_business_seconds(cal, start, secs)) == secs


def test_invalid_calendars_rejected():
    with pytest.raises(ValueError):
        BusinessCalendar.from_config("UTC", {"mon": [["10:00", "09:00"]]})
    with pytest.raises(ValueError):
        BusinessCalendar.from_config("UTC", {"mon": [["09:00", "12:00"], ["11:00", "13:00"]]})
    with pytest.raises(ValueError):
        BusinessCalendar.from_config("UTC", {})
    with pytest.raises(ValueError):
        add_business_seconds(None, dt.datetime(2026, 1, 1), 1)   # naive
