"""Go reference-time layouts, written out and read back."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone, tzinfo

import pytest

from sr.errors import ExpressionError
from sr.expr import golayout
from sr.expr.golayout import (
    RFC3339,
    format_layout,
    parse_layout,
    shortcut,
    split_layout,
)

# The reference moment itself: 15:04:05 on Monday 2 January 2006, -0700.
# Every token is a digit of this, which is what makes a layout an example
# rather than a set of directives.
REFERENCE = datetime(2006, 1, 2, 15, 4, 5, tzinfo=timezone(timedelta(hours=-7)))

# The engine's own layouts other than RFC 3339, as sr.template.model
# spells them: a date, and a timestamp with its offset left off.
DATE = "2006-01-02"
NO_OFFSET = "2006-01-02T15:04:05"

# Somewhere a time that names no zone of its own is read,
# other than UTC, so that a reader that ignored it would show.
EAST = timezone(timedelta(hours=3))

# Text for each of the engine's own layouts: the usual shapes, which
# the shortcut reads, and their near misses, which it leaves alone.
SHAPES = [
    (RFC3339, "2005-05-24T22:53:30Z"),
    (RFC3339, "2005-05-24T22:53:30.6Z"),
    (RFC3339, "2005-05-24T22:53:30.123456789+03:00"),
    (RFC3339, "2005-05-24T22:53:30.1234567891Z"),
    (RFC3339, "2005-05-24T22:53:30.000000001-07:00"),
    (RFC3339, "2005-05-24T00:00:00-00:00"),
    (RFC3339, "2005-05-24T23:59:59+23:59"),
    (RFC3339, "2005-05-24T23:59:59-23:59"),
    (RFC3339, "2004-02-29T00:00:00Z"),
    (RFC3339, "0001-01-01T00:00:00Z"),
    (RFC3339, "9999-12-31T23:59:59.999999999Z"),
    (RFC3339, "2005-05-24T22:53:30+05:75"),
    (RFC3339, "2005-05-24T22:53:30,5Z"),
    (RFC3339, "2005-05-24T2:53:30Z"),
    (RFC3339, "2005-05-24T24:00:00Z"),
    (RFC3339, "2005-05-24T22:60:00Z"),
    (RFC3339, "2005-05-24T22:53:60Z"),
    (RFC3339, "2005-02-29T00:00:00Z"),
    (RFC3339, "2005-13-01T00:00:00Z"),
    (RFC3339, "0000-01-01T00:00:00Z"),
    (RFC3339, "2005-05-24t22:53:30Z"),
    (RFC3339, "2005-05-24T22:53:30z"),
    (RFC3339, "2005-05-24T22:53:30"),
    (RFC3339, "2005-05-24T22:53:30Z\n"),
    (RFC3339, "2005-05-24T22:53:30+24:00"),
    (RFC3339, "2005-05-24 22:53:30Z"),
    (RFC3339, "२००५-05-24T22:53:30Z"),
    (DATE, "2005-05-24"),
    (DATE, "2004-02-29"),
    (DATE, "2005-02-29"),
    (DATE, "2005-5-24"),
    (DATE, "20050524"),
    (DATE, "2005-05-24T00:00:00"),
    (NO_OFFSET, "2005-05-24T22:53:30"),
    (NO_OFFSET, "2005-05-24T22:53:30.5"),
    (NO_OFFSET, "2005-05-24T22:53:30,5"),
    (NO_OFFSET, "2005-05-24T2:53:30"),
    (NO_OFFSET, "2005-05-24T24:00:00"),
    (NO_OFFSET, "2005-05-24T22:53:30Z"),
]


def outcome(layout: str, text: str, location: tzinfo) -> tuple[str, int] | str:
    """Return what a layout reads, or what its refusal says.

    A moment is compared by its ``repr``, which shows its wall clock
    and its zone, where ``==`` would show only the instant.

    """
    try:
        moment, nanosecond = parse_layout(layout, text, location)
    except ExpressionError as refused:
        return str(refused)
    return repr(moment), nanosecond


def written(layout: str, nanosecond: int = 0) -> str:
    """Return the reference moment written by a layout."""
    return format_layout(layout, REFERENCE, nanosecond)


@pytest.mark.parametrize(
    ("layout", "shown"),
    [
        ("2006-01-02", "2006-01-02"),
        ("02.01.2006", "02.01.2006"),
        ("2/1/06", "2/1/06"),
        ("January 2, 2006", "January 2, 2006"),
        ("Jan _2 15:04:05", "Jan  2 15:04:05"),
        ("Monday, Mon", "Monday, Mon"),
        ("3:04PM", "3:04PM"),
        ("03:04pm", "03:04pm"),
        ("15:04:05", "15:04:05"),
        ("002", "002"),
        ("-0700", "-0700"),
        ("-07:00", "-07:00"),
        ("-07", "-07"),
        ("-070000", "-070000"),
        ("Z07:00", "-07:00"),
        ("MST", "-0700"),
    ],
)
def test_every_token_writes_the_reference_moment_back(layout: str, shown: str) -> None:
    assert written(layout) == shown


def test_a_layout_is_scanned_longest_token_first() -> None:
    """`2006` is a year, not a `2` and then `006`, which would give `2006`."""
    assert [kind for kind, _ in split_layout("2006")] == ["long-year"]
    assert [kind for kind, _ in split_layout("20060102")] == [
        "long-year",
        "zero-month",
        "zero-day",
    ]


def test_a_padded_fraction_keeps_its_zeros_and_a_trimmed_one_drops_them() -> None:
    assert written(".000", 120_000_000) == ".120"
    assert written(".999", 120_000_000) == ".12"
    assert written(".000000000", 1) == ".000000001"


def test_a_trimmed_fraction_of_nothing_takes_its_point_with_it() -> None:
    assert written("05.999", 0) == "05"
    assert written("05.000", 0) == "05.000"


def test_the_zone_abbreviation_falls_back_to_the_offset() -> None:
    """A fixed offset has no name, which is what a parsed `-0700` leaves."""
    assert written("MST") == "-0700"


def test_the_iso_zone_writes_z_for_no_offset() -> None:
    moment = REFERENCE.astimezone(UTC)
    assert format_layout("Z07:00", moment, 0) == "Z"
    assert format_layout("-07:00", moment, 0) == "+00:00"


def test_rfc3339_reads_what_it_writes() -> None:
    moment, nanosecond = parse_layout(RFC3339, "2005-05-24T22:53:30Z", UTC)
    assert format_layout(RFC3339, moment, nanosecond) == "2005-05-24T22:53:30Z"


def test_a_parsed_offset_is_kept_rather_than_normalized_away() -> None:
    moment, _ = parse_layout(RFC3339, "2005-05-24T22:53:30+03:00", UTC)
    assert moment.hour == 22
    assert moment.utcoffset() == timedelta(hours=3)


def test_a_layout_with_no_zone_reads_in_the_location_given() -> None:
    riga = timezone(timedelta(hours=3))
    moment, _ = parse_layout("2006-01-02 15:04:05", "2005-05-24 22:53:30", riga)
    assert moment.utcoffset() == timedelta(hours=3)


def test_a_twelve_hour_clock_reads_its_meridiem() -> None:
    moment, _ = parse_layout("3:04PM", "3:04PM", UTC)
    assert moment.hour == 15
    morning, _ = parse_layout("3:04PM", "3:04AM", UTC)
    assert morning.hour == 3


def test_a_two_digit_year_splits_at_sixty_nine() -> None:
    assert parse_layout("06", "68", UTC)[0].year == 2068
    assert parse_layout("06", "69", UTC)[0].year == 1969


def test_a_month_name_is_read_whatever_its_case() -> None:
    assert parse_layout("Jan 2 2006", "MAY 24 2005", UTC)[0].month == 5
    assert parse_layout("January 2 2006", "may 24 2005", UTC)[0].month == 5


def test_an_optional_fraction_may_be_absent_or_present() -> None:
    layout = "2006-01-02T15:04:05.999Z07:00"
    assert parse_layout(layout, "2005-05-24T22:53:30Z", UTC)[1] == 0
    assert parse_layout(layout, "2005-05-24T22:53:30.5Z", UTC)[1] == 500_000_000


def test_a_seconds_token_takes_a_fraction_the_layout_never_mentions() -> None:
    """Go's rule, and what lets plain RFC 3339 read `22:53:30.6Z`."""
    moment, nanosecond = parse_layout(RFC3339, "2005-05-24T22:53:30.6Z", UTC)
    assert (moment.second, nanosecond) == (30, 600_000_000)
    assert parse_layout(RFC3339, "2005-05-24T22:53:30,6Z", UTC)[1] == 600_000_000
    assert parse_layout(RFC3339, "2005-05-24T22:53:30Z", UTC)[1] == 0


def test_a_layout_that_names_its_fraction_still_reads_it_itself() -> None:
    """A fixed-width token stays a requirement rather than an option."""
    layout = "15:04:05.000"
    assert parse_layout(layout, "22:53:30.600", UTC)[1] == 600_000_000
    with pytest.raises(ExpressionError, match="cannot parse"):
        parse_layout(layout, "22:53:30", UTC)


def test_a_fixed_fraction_wants_exactly_the_digits_it_spells() -> None:
    """Three is three: two are too few, and the fourth is not its own."""
    layout = "15:04:05.000"
    with pytest.raises(ExpressionError, match="3 digits"):
        parse_layout(layout, "22:53:30.12", UTC)
    with pytest.raises(ExpressionError, match="the end of the value"):
        parse_layout(layout, "22:53:30.12345", UTC)


def test_a_fraction_longer_than_nine_digits_keeps_the_first_nine() -> None:
    """Go takes the whole run and truncates it; it does not stop at nine.

    Both readers do it: the one a layout names, and the one
    a seconds token takes without being asked.

    """
    layout = "2006-01-02T15:04:05.999999999Z07:00"
    value = "2005-05-24T22:53:30.1234567891Z"
    assert parse_layout(layout, value, UTC)[1] == 123_456_789
    assert parse_layout(RFC3339, value, UTC)[1] == 123_456_789
    twelve = "2005-05-24T22:53:30.999999999999Z"
    assert parse_layout(RFC3339, twelve, UTC)[1] == 999_999_999


def test_text_that_is_not_the_layout_is_refused() -> None:
    with pytest.raises(ExpressionError, match="cannot parse"):
        parse_layout(RFC3339, "24 May 2005", UTC)


def test_trailing_text_is_refused_rather_than_ignored() -> None:
    with pytest.raises(ExpressionError, match="the end of the value"):
        parse_layout("2006-01-02", "2005-05-24 and more", UTC)


def test_a_date_that_does_not_exist_is_refused() -> None:
    with pytest.raises(ExpressionError, match="cannot parse"):
        parse_layout("2006-01-02", "2005-02-30", UTC)


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("0000-05-24T22:53:30Z", "year 0 is outside 1 to 9999"),
        ("2005-13-24T22:53:30Z", "month 13 is outside 1 to 12"),
        ("2005-02-29T22:53:30Z", "February 2005 has no day 29"),
        ("2005-05-00T22:53:30Z", "May 2005 has no day 0"),
        ("2005-05-24T24:53:30Z", "hour 24 is outside 0 to 23"),
        ("2005-05-24T22:60:30Z", "minute 60 is outside 0 to 59"),
        ("2005-05-24T22:53:60Z", "second 60 is outside 0 to 59"),
        ("2005-05-24T22:53:30+24:00", "its offset is a day or more"),
    ],
)
def test_refusals_read_alike_on_every_python(text: str, reason: str) -> None:
    """Python's own wording changed in 3.14; this engine's does not."""
    with pytest.raises(ExpressionError) as refused:
        parse_layout(RFC3339, text, UTC)
    assert str(refused.value) == f"cannot parse {text!r} as a time: {reason}"


def test_only_ascii_digits_are_digits() -> None:
    """Python says the Devanagari digits are digits; a timestamp does not."""
    with pytest.raises(ExpressionError, match="cannot parse"):
        parse_layout("2006", "२०२०", UTC)


def test_an_offset_of_a_day_is_refused_as_text_that_is_no_time() -> None:
    """Python's own refusal, wrapped like every other the reader gives."""
    with pytest.raises(ExpressionError, match="cannot parse"):
        parse_layout(RFC3339, "2005-05-24T00:00:00+24:00", UTC)


@pytest.mark.parametrize(("layout", "text"), SHAPES)
def test_the_shortcut_reads_what_the_long_way_reads(
    monkeypatch: pytest.MonkeyPatch, layout: str, text: str
) -> None:
    """Same moment, same zone, same nanoseconds, and the same refusals."""
    quick = outcome(layout, text, EAST)
    monkeypatch.setattr(golayout, "SHORTCUTS", {})
    assert quick == outcome(layout, text, EAST)


@pytest.mark.parametrize(
    ("layout", "text"),
    [
        (RFC3339, "2005-05-24T22:53:30Z"),
        (RFC3339, "2005-05-24T22:53:30.123456789+03:00"),
        (DATE, "2005-05-24"),
        (NO_OFFSET, "2005-05-24T22:53:30.5"),
    ],
)
def test_the_usual_shapes_take_the_shortcut(layout: str, text: str) -> None:
    """Without this, the comparison above could pass with no shortcut."""
    assert shortcut(layout, text, EAST) is not None


@pytest.mark.parametrize(
    ("layout", "text"),
    [
        (RFC3339, "2005-05-24T24:00:00Z"),
        (RFC3339, "2005-05-24T22:53:30,5Z"),
        (RFC3339, "2005-05-24T2:53:30Z"),
        (RFC3339, "2005-02-29T00:00:00Z"),
        (DATE, "20050524"),
        ("02.01.2006", "24.05.2005"),
    ],
)
def test_other_text_and_other_layouts_go_the_long_way(
    layout: str,
    text: str,
) -> None:
    assert shortcut(layout, text, EAST) is None


def test_a_time_with_no_offset_is_read_where_it_is_told() -> None:
    moment, nanosecond = parse_layout(NO_OFFSET, "2005-05-24T22:53:30.5", EAST)
    assert moment.utcoffset() == timedelta(hours=3)
    assert (moment.microsecond, nanosecond) == (500_000, 500_000_000)
