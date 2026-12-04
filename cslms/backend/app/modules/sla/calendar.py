"""Calendar-aware business-time arithmetic (SLA-02, E2E-10).

Pure functions, no I/O. All inputs/outputs are timezone-aware UTC datetimes;
working windows are defined in the calendar's local timezone, so DST changes
are handled by zoneinfo when each local window is converted to UTC.
``calendar=None`` means 24x7 (wall-clock time).
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from zoneinfo import ZoneInfo

UTC = dt.UTC
_DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
_MAX_DAYS_SCAN = 3700   # ~10 years: guards against calendars with no working time


def _parse_hhmm(value: str) -> tuple[int, int]:
    h, m = value.split(":")
    hh, mm = int(h), int(m)
    if not (0 <= hh <= 24 and 0 <= mm < 60) or (hh == 24 and mm != 0):
        raise ValueError(f"invalid time {value!r}")
    return hh, mm


@dataclass(frozen=True)
class BusinessCalendar:
    tz: ZoneInfo
    # weekday (0=Mon) -> sorted, non-overlapping [(start_minute, end_minute)] in local time
    hours: dict[int, tuple[tuple[int, int], ...]]
    holidays: frozenset[dt.date] = frozenset()

    @classmethod
    def from_config(cls, timezone: str, working_hours: dict[str, list[list[str]]],
                    holidays: set[dt.date] | frozenset[dt.date] = frozenset()) -> BusinessCalendar:
        hours: dict[int, tuple[tuple[int, int], ...]] = {}
        for i, name in enumerate(_DAYS):
            spans = []
            for start, end in working_hours.get(name, []):
                sh, sm = _parse_hhmm(start)
                eh, em = _parse_hhmm(end)
                s, e = sh * 60 + sm, eh * 60 + em
                if e <= s:
                    raise ValueError(f"{name}: window end must be after start")
                spans.append((s, e))
            spans.sort()
            for (_, e1), (s2, _) in zip(spans, spans[1:], strict=False):
                if s2 < e1:
                    raise ValueError(f"{name}: overlapping windows")
            hours[i] = tuple(spans)
        if not any(hours.values()):
            raise ValueError("calendar has no working hours")
        return cls(tz=ZoneInfo(timezone), hours=hours, holidays=frozenset(holidays))

    def windows(self, day: dt.date) -> list[tuple[dt.datetime, dt.datetime]]:
        """Working windows of a local calendar day, as UTC instants."""
        if day in self.holidays:
            return []
        out = []
        for s, e in self.hours.get(day.weekday(), ()):
            # Build local wall-clock times, then convert (zoneinfo resolves DST).
            start = (dt.datetime.combine(day, dt.time(s // 60, s % 60), tzinfo=self.tz)).astimezone(UTC)
            end_local = (dt.datetime.combine(day + dt.timedelta(days=1), dt.time(0), tzinfo=self.tz) if e == 1440
                         else dt.datetime.combine(day, dt.time(e // 60, e % 60), tzinfo=self.tz))
            end = end_local.astimezone(UTC)
            if end > start:
                out.append((start, end))
        return out


def _check(*ts: dt.datetime) -> None:
    for t in ts:
        if t.tzinfo is None:
            raise ValueError("naive datetime not allowed")


def business_seconds_between(cal: BusinessCalendar | None, a: dt.datetime, b: dt.datetime) -> int:
    _check(a, b)
    if b <= a:
        return 0
    if cal is None:
        return int((b - a).total_seconds())
    total = 0.0
    day = a.astimezone(cal.tz).date() - dt.timedelta(days=1)
    last = b.astimezone(cal.tz).date() + dt.timedelta(days=1)
    while day <= last:
        for ws, we in cal.windows(day):
            s, e = max(ws, a), min(we, b)
            if e > s:
                total += (e - s).total_seconds()
        day += dt.timedelta(days=1)
    return int(total)


def add_business_seconds(cal: BusinessCalendar | None, start: dt.datetime, seconds: int) -> dt.datetime:
    """The instant at which ``seconds`` of business time have elapsed after ``start``."""
    _check(start)
    if seconds < 0:
        raise ValueError("seconds must be >= 0")
    if cal is None or seconds == 0:
        return start + dt.timedelta(seconds=seconds)
    remaining = float(seconds)
    day = start.astimezone(cal.tz).date() - dt.timedelta(days=1)
    for _ in range(_MAX_DAYS_SCAN):
        for ws, we in cal.windows(day):
            s = max(ws, start)
            if we <= s:
                continue
            avail = (we - s).total_seconds()
            if remaining <= avail:
                return s + dt.timedelta(seconds=remaining)
            remaining -= avail
        day += dt.timedelta(days=1)
    raise ValueError("calendar has no working time in range")
