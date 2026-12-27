"""`from` and `to` as people and agents say them: `yesterday`, `last 7 days`, `2026-12-12`, a date-time.

One file, standard library only, copied unchanged into each app (see docs/CHANGES.md). Times come out as UTC
seconds, the end not included: `start <= t < end`. A side that wasn't given is None.
"""

from __future__ import annotations

import re
import time
from datetime import date, datetime, timedelta, timezone, tzinfo
from zoneinfo import ZoneInfo

__all__ = ["BadTime", "WORDS", "iso", "span", "within", "zone"]

WORDS = ("today, yesterday, last 7 days, last 24 hours, this week, last week, this month, last month, "
         "a date like 2026-12-25 or a time like 2026-12-25T13:05:00+05:30")


class BadTime(ValueError):
    """Something that can't be read as a time. The message is written for the person or agent who asked."""


def zone(name: str | None) -> tzinfo:
    """The time zone called `name`; UTC when there is none."""
    name = (name or "").strip()
    if not name or name.upper() == "UTC":
        return timezone.utc
    try:
        return ZoneInfo(name)
    except (LookupError, ValueError, OSError):
        raise BadTime(f"Unknown time zone {name!r}. Use a name like Asia/Kolkata or UTC.") from None


def iso(t: float | None, tz: tzinfo = timezone.utc) -> str | None:
    """UTC seconds as ISO 8601 with the offset of `tz`, in whole seconds."""
    return None if t is None else datetime.fromtimestamp(t, tz).isoformat(timespec="seconds")


def span(start: str | None, end: str | None = None, tz: tzinfo = timezone.utc,
         now: float | None = None) -> tuple[float | None, float | None]:
    """`from` and `to` as UTC seconds. A word such as `yesterday` in `start` alone gives both ends."""
    now = time.time() if now is None else now
    a = b = None
    if _given(start):
        words = _words(start, tz, now)
        a = words[0] if words else _moment(start, tz, last=False)
        if words and not _given(end):
            b = words[1]
    if _given(end):
        words = _words(end, tz, now)
        b = words[1] if words else _moment(end, tz, last=True)
    if a is not None and b is not None and a >= b:
        raise BadTime("`from` is after `to`.")
    return a, b


def within(start: str | None, end: str | None, by: str | None = None, tz: tzinfo = timezone.utc,
           created: str = "created_at", updated: str = "updated_at", now: float | None = None) -> tuple[list[str], list[float]]:
    """The range as SQL conditions and their arguments, for a table that keeps its times as UTC seconds.

    `created` and `updated` are SQL written by the app, never by the caller.
    """
    by = (by or "created").strip().lower()
    if by not in ("created", "updated"):
        raise BadTime("`by` is created or updated.")
    column = created if by == "created" else updated
    a, b = span(start, end, tz, now)
    return ([f"{column}{sign}?" for sign, t in ((">=", a), ("<", b)) if t is not None],
            [t for t in (a, b) if t is not None])


def _given(text: str | None) -> bool:
    return bool(text and str(text).strip())


def _midnight(d: date, tz: tzinfo) -> float:
    return datetime(d.year, d.month, d.day, tzinfo=tz).timestamp()


def _words(text: str, tz: tzinfo, now: float) -> tuple[float, float] | None:
    said = " ".join(str(text).lower().replace("_", " ").split())
    hours = re.fullmatch(r"last (\d{1,5}) hours?", said)
    if hours:
        return now - 3600 * int(hours[1]), now + 1
    today = datetime.fromtimestamp(now, tz).date()
    days = re.fullmatch(r"last (\d{1,4}) days?", said)
    monday, first = today - timedelta(days=today.weekday()), today.replace(day=1)
    if days:
        first_day, after = today - timedelta(days=max(1, int(days[1])) - 1), today + timedelta(days=1)
    elif said == "today":
        first_day, after = today, today + timedelta(days=1)
    elif said == "yesterday":
        first_day, after = today - timedelta(days=1), today
    elif said == "this week":
        first_day, after = monday, monday + timedelta(days=7)
    elif said == "last week":
        first_day, after = monday - timedelta(days=7), monday
    elif said == "this month":
        first_day, after = first, (first + timedelta(days=32)).replace(day=1)
    elif said == "last month":
        first_day, after = (first - timedelta(days=1)).replace(day=1), first
    else:
        return None
    return _midnight(first_day, tz), _midnight(after, tz)


def _moment(text: str, tz: tzinfo, last: bool) -> float:
    """A date is its first moment, or as an end the whole day. A time as an end includes that second."""
    said = str(text).strip()
    try:
        day = date.fromisoformat(said)
    except ValueError:
        day = None
    try:
        if day:
            _likely(day)
            return _midnight(day + timedelta(days=1) if last else day, tz)
        # A `+` that wasn't escaped in a web address arrives as a space.
        got = datetime.fromisoformat(re.sub(r"(T[\d:.]+) (\d\d:?\d\d)$", r"\1+\2", said))
        _likely(got)
        if got.tzinfo is None:                          # the hour that comes twice in autumn is meant as a whole
            got = got.replace(tzinfo=tz, fold=1 if last else 0)
        return got.timestamp() + (1 if last and not got.microsecond else 0)
    except (ValueError, OverflowError):
        raise BadTime(f"Can't read {said[:60]!r} as a time. Use {WORDS}.") from None


def _likely(got: date) -> None:
    if not 1900 <= got.year <= 2200:
        raise ValueError("year")
