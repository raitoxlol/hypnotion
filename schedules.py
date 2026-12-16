"""Minute-resolution schedules. Calendar rules use wall time, intervals use elapsed time."""
from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from math import ceil
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


_MONTHS = {name: i for i, name in enumerate("JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split(), 1)}
_DAYS = {name: i for i, name in enumerate("SUN MON TUE WED THU FRI SAT".split())}
_ALIASES = {"@hourly": "0 * * * *", "@daily": "0 0 * * *", "@midnight": "0 0 * * *",
            "@weekly": "0 0 * * 0", "@monthly": "0 0 1 * *", "@yearly": "0 0 1 1 *",
            "@annually": "0 0 1 1 *", "@weekdays": "0 9 * * MON-FRI"}


def timezone(name: str) -> ZoneInfo:
    if not isinstance(name, str) or not name.strip() or len(name) > 100:
        raise ValueError("Use an IANA timezone such as Asia/Tokyo.")
    try:
        return ZoneInfo(name.strip())
    except (ValueError, ZoneInfoNotFoundError):
        raise ValueError("Unknown timezone. Use an IANA name such as Asia/Tokyo.") from None


def stamp(at: float, zone: ZoneInfo) -> str:
    return datetime.fromtimestamp(at, zone).isoformat(timespec="seconds")


def _values(field, lo, hi, names=None):
    def number(word):
        if names and word in names:
            return names[word]
        if not re.fullmatch(r"[0-9]{1,2}", word) or not lo <= int(word) <= hi:
            raise ValueError(f"Expected a cron value from {lo} to {hi}, got {word!r}.")
        return int(word)

    values = set()
    for entry in field.split(","):
        span, slash, stride = entry.partition("/")
        if slash and (not re.fullmatch(r"[0-9]{1,2}", stride) or not 1 <= int(stride) <= hi - lo + 1):
            raise ValueError("Cron steps must be positive and fit the field.")
        if span == "*":
            first, last = lo, hi
        else:
            left, dash, right = span.partition("-")
            first = number(left)
            last = number(right) if dash else hi if slash else first
            if names is _DAYS and right == "SUN" and first > 0:
                last = 7  # FRI-SUN ends the week. SUN-THU starts at index zero.
            if first > last:
                raise ValueError("Cron ranges must run from low to high.")
        values.update(range(first, last + 1, int(stride or 1)))
    return values


@dataclass(frozen=True)
class Calendar:
    minutes: tuple[int, ...]
    days: set[int]
    months: set[int]
    weekdays: set[int]
    either_day: bool

    @classmethod
    def parse(cls, expr):
        parts = expr.split()
        if len(parts) != 5:
            raise ValueError("Use five cron fields, 'weekdays 09:00', 'every 2h' or a future ISO date and time.")
        minute, hour, day, month, weekday = parts
        minutes = _values(minute, 0, 59)
        hours = _values(hour, 0, 23)
        return cls(tuple(sorted(h * 60 + m for h in hours for m in minutes)),
                   _values(day, 1, 31), _values(month, 1, 12, _MONTHS),
                   {d % 7 for d in _values(weekday, 0, 7, _DAYS)},
                   not (day.startswith("*") or weekday.startswith("*")))

    def matches(self, day: date) -> bool:
        dom = day.day in self.days
        dow = day.isoweekday() % 7 in self.weekdays
        return day.month in self.months and ((dom or dow) if self.either_day else (dom and dow))

    def after(self, at: float, zone: ZoneInfo) -> float:
        local = datetime.fromtimestamp(at, zone)
        day = local.date()
        start = bisect_right(self.minutes, local.hour * 60 + local.minute)
        # Eight years covers the longest leap-day gap, even across a century.
        for _ in range(366 * 8 + 1):
            if self.matches(day):
                for minute in self.minutes[start:]:
                    h, m = divmod(minute, 60)
                    wall = datetime(day.year, day.month, day.day, h, m, tzinfo=zone)
                    candidate = wall.timestamp()
                    # Skip nonexistent minutes. The default fold chooses the first
                    # occurrence of a repeated minute, so it never runs twice.
                    if candidate > at and datetime.fromtimestamp(candidate, zone) == wall:
                        return candidate
            day += timedelta(days=1)
            start = 0
        raise ValueError("This calendar has no matching date. Check the day and month.")


@dataclass(frozen=True)
class Schedule:
    expression: str
    zone: ZoneInfo
    calendar: Calendar | None = None
    interval: int = 0
    once: float | None = None

    @classmethod
    def parse(cls, expression: str, zone_name: str, now: float) -> Schedule:
        zone = timezone(zone_name)
        if not isinstance(expression, str) or not expression.strip() or len(expression) > 180:
            raise ValueError("Provide a schedule up to 180 characters.")
        text = " ".join(expression.split()).lower()
        span = re.fullmatch(r"(every|in) ([0-9]{1,6}) ?(m(?:in(?:ute)?s?)?|h(?:ou)?rs?|h|d(?:ays?)?|w(?:eeks?)?)", text)
        if span:
            seconds = int(span[2]) * {"m": 60, "h": 3600, "d": 86400, "w": 604800}[span[3][0]]
            if not 60 <= seconds <= 366 * 86400:
                raise ValueError("Use an interval from one minute to 366 days.")
            if span[1] == "every":
                for unit, size in (("w", 604800), ("d", 86400), ("h", 3600), ("m", 60)):
                    if seconds % size == 0:
                        return cls(f"every {seconds // size}{unit}", zone, interval=seconds)
            text = stamp(ceil(now) + seconds, zone)
        if re.match(r"^(?:once |at )?[0-9]{4}-", text):
            raw = text.removeprefix("once ").removeprefix("at ").upper()
            if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}[ T][0-9]{2}:[0-9]{2}(:[0-9]{2})?(Z|[+-][0-9]{2}:[0-5][0-9])?", raw):
                raise ValueError("Specify a date and a time, for example 2027-03-01 09:00.")
            try:
                point = datetime.fromisoformat(raw)
                if point.tzinfo is None:
                    point = point.replace(tzinfo=zone)
                    if datetime.fromtimestamp(point.timestamp(), zone) != point:
                        raise ValueError
                at = point.timestamp()
                return cls(stamp(at, zone), zone, once=at)
            except (OverflowError, OSError, ValueError):
                raise ValueError("Use a valid date and a time that exists in this timezone.") from None

        clock = re.fullmatch(r"(daily|weekdays|weekends|[a-z]{3}(?:[,-][a-z]{3})*) (?:at )?([0-9]{1,2}):([0-9]{2})", text)
        if clock:
            days = {"daily": "*", "weekdays": "mon-fri", "weekends": "sat,sun"}.get(clock[1], clock[1])
            text = f"{int(clock[3])} {int(clock[2])} * * {days}"
        expr = _ALIASES.get(text, text).upper()
        return cls(expr, zone, calendar=Calendar.parse(expr))

    def after(self, now: float, anchor: float | None = None) -> float | None:
        """Coalesce downtime without changing an interval's original phase."""
        if self.calendar:
            return self.calendar.after(now, self.zone)
        if self.interval:
            if anchor is None:
                return ceil(now) + self.interval
            return anchor + (1 + int((now - anchor) // self.interval)) * self.interval
        return self.once if self.once is not None and self.once > now else None

    def preview(self, start: float | None, count: int = 3) -> list[str]:
        result = []
        while start is not None and len(result) < count:
            result.append(stamp(start, self.zone))
            start = self.after(start, start)
        return result
