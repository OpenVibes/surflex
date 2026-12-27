"""The time words every list, search and `changes` understand."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from surflex.timewords import BadTime, iso, span, within, zone

UTC = timezone.utc


def at(text: str) -> float:
    return datetime.fromisoformat(text).timestamp()


def said(a: float | None, b: float | None, tz=UTC) -> tuple[str | None, str | None]:
    return iso(a, tz), iso(b, tz)


@pytest.mark.parametrize("words, first, after", [
    ("today", "2026-12-26", "2026-12-27"),
    ("yesterday", "2026-12-25", "2026-12-26"),
    ("last 7 days", "2026-12-20", "2026-12-27"),
    ("Last_7_Days", "2026-12-20", "2026-12-27"),
    ("last 1 day", "2026-12-26", "2026-12-27"),
    ("this week", "2026-12-21", "2026-12-28"),
    ("last week", "2026-12-14", "2026-12-21"),
    ("this month", "2026-12-01", "2027-01-01"),
    ("last month", "2026-11-01", "2026-12-01"),
    ("2026-12-12", "2026-12-12", None),
])
def test_words_in_from_alone(words, first, after):
    a, b = span(words, None, UTC, at("2026-12-26T15:00:00+00:00"))
    assert said(a, b) == (first + "T00:00:00+00:00", after and after + "T00:00:00+00:00")


def test_last_24_hours_is_a_moving_window():
    now = at("2026-12-26T15:00:00+00:00")
    a, b = span("last 24 hours", None, UTC, now)
    assert a == now - 86400 and b > now
    assert span("last 24 hours", None, zone("Asia/Kolkata"), now) == (a, b)


def test_from_alone_to_alone_and_both():
    now = at("2026-12-26T15:00:00+00:00")
    assert span(None, None, UTC, now) == (None, None) == span("", "  ", UTC, now)
    assert said(*span("2026-12-01", None, UTC, now)) == ("2026-12-01T00:00:00+00:00", None)
    assert said(*span(None, "2026-12-01", UTC, now)) == (None, "2026-12-02T00:00:00+00:00")   # the whole day
    assert said(*span(None, "yesterday", UTC, now)) == (None, "2026-12-26T00:00:00+00:00")
    assert said(*span("last week", "yesterday", UTC, now)) == ("2026-12-14T00:00:00+00:00", "2026-12-26T00:00:00+00:00")
    assert said(*span("2026-12-12", "2026-12-12", UTC, now)) == ("2026-12-12T00:00:00+00:00", "2026-12-13T00:00:00+00:00")
    with pytest.raises(BadTime, match="after"):
        span("today", "yesterday", UTC, now)


def test_times_with_and_without_offset():
    kolkata = zone("Asia/Kolkata")
    a, b = span("2026-12-12T10:00", "2026-12-12T10:00:00+00:00", kolkata, 0)
    assert a == at("2026-12-12T10:00:00+05:30") and b == at("2026-12-12T10:00:01+00:00")     # that second is included
    assert span("2026-12-12T10:00:00Z", None, kolkata, 0)[0] == at("2026-12-12T10:00:00+00:00")
    assert span("2026-12-12 10:00", None, kolkata, 0)[0] == a
    assert span("2026-12-12T10:00:00 05:30", None, UTC, 0)[0] == a                           # an unescaped + in an address


def test_the_day_is_the_one_in_the_apps_zone():
    now = at("2026-12-25T20:00:00+00:00")                                                    # the 26th, 01:30 in Kolkata
    a, b = span("today", None, zone("Asia/Kolkata"), now)
    assert said(a, b, zone("Asia/Kolkata")) == ("2026-12-26T00:00:00+05:30", "2026-12-27T00:00:00+05:30")


@pytest.mark.parametrize("now, words, first, after", [
    ("2027-01-01T00:00:00+00:00", "yesterday", "2026-12-31", "2027-01-01"),
    ("2027-01-01T00:00:00+00:00", "last month", "2026-12-01", "2027-01-01"),
    ("2027-01-01T00:00:00+00:00", "last week", "2026-12-21", "2026-12-28"),
    ("2027-01-01T00:00:00+00:00", "last 7 days", "2026-12-26", "2027-01-02"),
    ("2027-01-31T23:59:59+00:00", "this month", "2027-01-01", "2027-02-01"),
    ("2027-03-31T12:00:00+00:00", "last month", "2027-02-01", "2027-03-01"),
    ("2028-03-01T12:00:00+00:00", "yesterday", "2028-02-29", "2028-03-01"),
])
def test_ends_of_months_and_years(now, words, first, after):
    assert said(*span(words, None, UTC, at(now))) == (first + "T00:00:00+00:00", after + "T00:00:00+00:00")


def test_the_nights_the_clock_changes():
    berlin = zone("Europe/Berlin")
    a, b = span("2026-03-29", "2026-03-29", berlin, 0)
    assert b - a == 23 * 3600 and said(a, b, berlin) == ("2026-03-29T00:00:00+01:00", "2026-03-30T00:00:00+02:00")
    a, b = span("yesterday", None, berlin, at("2026-10-26T08:00:00+01:00"))
    assert b - a == 25 * 3600 and said(a, b, berlin) == ("2026-10-25T00:00:00+02:00", "2026-10-26T00:00:00+01:00")
    a, b = span("last 7 days", None, berlin, at("2026-03-29T12:00:00+02:00"))
    assert b - a == 7 * 86400 - 3600
    a, b = span("2026-10-25T02:30", "2026-10-25T02:30", berlin, 0)                           # this time comes twice
    assert b - a == 3601
    a, _ = span("2026-04-24", None, zone("Africa/Cairo"), 0)                                 # midnight itself is skipped
    assert iso(a, zone("Africa/Cairo")) == "2026-04-24T01:00:00+03:00"


@pytest.mark.parametrize("words", ["soon", "last year or so", "2026-13-01", "2026-02-30", "0001-01-01", "9999-12-31",
                                   "last days", "12/25/2026", "last 7 days please", "2026-12-25T25:00"])
def test_nonsense_says_what_works(words):
    with pytest.raises(BadTime) as e:
        span(words, None, UTC, 1e9)
    assert words in str(e.value) and "last 7 days" in str(e.value) and "2026-12-25" in str(e.value)
    with pytest.raises(BadTime):
        span(None, words, UTC, 1e9)


def test_zones():
    assert zone("") is zone(None) is zone("utc") is UTC
    with pytest.raises(BadTime, match="Asia/Kolkata"):
        zone("Mars/Base")


def test_a_range_as_sql():
    assert within(None, None) == ([], []) == within(None, None, "updated")
    assert within("2026-12-12", "2026-12-12") == (["created_at>=?", "created_at<?"],
                                                  [at("2026-12-12T00:00:00+00:00"), at("2026-12-13T00:00:00+00:00")])
    assert within(None, "2026-12-12", "updated", updated="p.changed") == (["p.changed<?"], [at("2026-12-13T00:00:00+00:00")])
    with pytest.raises(BadTime, match="created or updated"):
        within("today", None, "name")
