"""strftime directives, written and read: doc/expressions.md#date-formats."""

from __future__ import annotations

from datetime import UTC, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from sr.errors import ExpressionError
from sr.expr.strftime import check_reading, strftime, strptime

# Tuesday 24 May 2005, 22:53:30 and a little, in UTC.
MOMENT = datetime(2005, 5, 24, 22, 53, 30, 123456, tzinfo=UTC)
NANOSECOND = 123_456_789

RIGA = ZoneInfo("Europe/Riga")


def written(spec: str, moment: datetime = MOMENT) -> str:
    """Return the moment written by a format.

    Args:
        spec: The format.
        moment: The time to write.

    """
    return strftime(spec, moment, NANOSECOND)


def read(spec: str, text: str) -> datetime:
    """Return the moment a format reads, in UTC where it names no zone.

    Args:
        spec: The format.
        text: The value to read.

    """
    return strptime(spec, text, UTC)[0]


# -- writing ------------------------------------------------------------


def test_every_directive_is_written() -> None:
    assert written("%d.%m.%Y") == "24.05.2005"
    assert written("%Y-%m-%dT%H:%M:%S") == "2005-05-24T22:53:30"
    assert written("%A %a %B %b") == "Tuesday Tue May May"
    assert written("%I%p %j %y") == "10PM 144 05"
    assert written("%Z %z") == "UTC +0000"
    assert written("%d: 100%%") == "24: 100%"


def test_a_fraction_is_six_digits_and_truncated() -> None:
    """`%f` is Python's: microseconds, so nanoseconds are dropped."""
    assert written("%S.%f") == "30.123456"
    assert strftime("%f", MOMENT, 999_999_999) == "999999"
    assert strftime("%f", MOMENT, 0) == "000000"


def test_a_zone_is_written_where_the_time_is_read() -> None:
    assert written("%H:%M %z %Z", MOMENT.astimezone(RIGA)) == "01:53 +0300 EEST"


def test_a_fixed_offset_writes_its_offset_for_a_name() -> None:
    east = MOMENT.astimezone(timezone(timedelta(hours=2)))
    assert written("%Z", east) == "+0200"


@pytest.mark.parametrize("spec", ["02.01.2006", "", "100%%", "Mon Jan 2"])
def test_a_format_with_no_directive_is_refused(spec: str) -> None:
    """It would write the same text for every time, as a Go layout does."""
    with pytest.raises(ExpressionError, match="no directive in"):
        written(spec)
    with pytest.raises(ExpressionError, match="no directive in"):
        read(spec, spec)


@pytest.mark.parametrize(
    ("spec", "message"),
    [
        ("%Q", "unknown directive %Q in '%Q'"),
        ("%-d", "unknown directive %- in '%-d'"),
        ("50%", "a trailing % in '50%'"),
    ],
)
def test_a_format_that_is_not_one_is_refused(spec: str, message: str) -> None:
    with pytest.raises(ExpressionError, match=message):
        written(spec)


# -- reading ------------------------------------------------------------


def test_every_numeric_directive_is_read() -> None:
    moment = read("%Y-%m-%d %H:%M:%S.%f", "2005-05-24 22:53:30.5")
    assert moment == datetime(2005, 5, 24, 22, 53, 30, 500000, tzinfo=UTC)


def test_what_is_written_is_read_back() -> None:
    spec = "%Y-%m-%dT%H:%M:%S.%f%z"
    in_riga = MOMENT.astimezone(RIGA)
    assert read(spec, written(spec, in_riga)) == MOMENT


def test_the_nanoseconds_are_what_the_fraction_read() -> None:
    assert strptime("%S.%f", "30.25", UTC)[1] == 250_000_000


def test_a_field_not_read_is_python_s_default() -> None:
    """1 January 1900, at midnight, as Python's ``strptime`` has it."""
    assert read("%H:%M", "22:53") == datetime(1900, 1, 1, 22, 53, tzinfo=UTC)


def test_a_number_may_leave_out_its_leading_zero() -> None:
    assert read("%d.%m.%Y", "5.6.2005") == datetime(2005, 6, 5, tzinfo=UTC)
    assert read("%d.%m.%Y", " 5.6.2005") == datetime(2005, 6, 5, tzinfo=UTC)


def test_a_number_another_follows_is_read_at_its_full_width() -> None:
    assert read("%Y%m%d", "20260102") == datetime(2026, 1, 2, tzinfo=UTC)
    assert read("%d%m%Y", "01012005") == datetime(2005, 1, 1, tzinfo=UTC)
    assert read("%H%M%S", "092305").time() == time(9, 23, 5)
    assert read("%S%f", "05123456").microsecond == 123456


@pytest.mark.parametrize(
    ("spec", "text"),
    [
        # Python's `strptime` reads this as 10 January.  It is as likely
        # 01012005 written as a number, which lost its leading zero.
        ("%d%m%Y", "1012005"),
        # And this as 31 January, since no month is 13.
        ("%m%d", "131"),
        ("%H%M", "930"),
        ("%j%Y", "322005"),
        # The last of a run is held to its width too: each of these
        # is a number that lost its leading zero, every digit one field
        # to the left, and the last field left with what remains.
        ("%H%M", "105"),
        ("%m%d", "101"),
        ("%d%m", "101"),
        ("%Y%m%d", "2026011"),
        ("%S%f", "055"),
    ],
)
def test_a_number_another_follows_is_not_short(spec: str, text: str) -> None:
    with pytest.raises(ExpressionError, match="does not match"):
        read(spec, text)


def test_a_number_on_its_own_may_still_be_short() -> None:
    """A separator says where it ends, so the leading zero is not needed."""
    assert read("%m%d %H", "0101 9") == datetime(1900, 1, 1, 9, tzinfo=UTC)
    assert read("%S.%f", "05.5").microsecond == 500000


def test_a_space_still_pads_a_number_another_follows() -> None:
    assert read("%d%m%Y", " 1012005") == datetime(2005, 1, 1, tzinfo=UTC)


def test_a_name_is_read_in_any_case() -> None:
    assert read("%d %B %Y", "24 MAY 2005").month == 5
    assert read("%d %b %Y", "24 sep 2005").month == 9
    assert read("%a %d %b %Y", "tue 24 May 2005").day == 24


def test_a_weekday_is_read_and_not_checked() -> None:
    """Python's rule: a weekday decides nothing without a week number."""
    assert read("%A %Y-%m-%d", "Friday 2005-05-24").day == 24


@pytest.mark.parametrize(
    ("text", "hour"),
    [("12AM", 0), ("1AM", 1), ("12PM", 12), ("1pm", 13), ("11 PM", 23)],
)
def test_a_twelve_hour_clock_is_read_with_its_half(text: str, hour: int) -> None:
    spec = "%I %p" if " " in text else "%I%p"
    assert read(spec, text).hour == hour


def test_a_twelve_hour_clock_with_no_half_is_the_morning() -> None:
    assert read("%I:%M", "12:30").hour == 0


def test_a_half_with_a_twenty_four_hour_clock_changes_nothing() -> None:
    assert read("%H %p", "10 PM").hour == 10


@pytest.mark.parametrize(("text", "year"), [("68", 2068), ("69", 1969)])
def test_a_two_digit_year_pivots_where_python_s_does(text: str, year: int) -> None:
    assert read("%y", text).year == year


def test_a_day_of_the_year_is_the_date() -> None:
    assert read("%Y %j", "2005 144") == datetime(2005, 5, 24, tzinfo=UTC)
    assert read("%Y %j", "2004 366") == datetime(2004, 12, 31, tzinfo=UTC)


def test_a_day_past_the_end_of_the_year_is_refused() -> None:
    with pytest.raises(ExpressionError, match="2005 has no day 366"):
        read("%Y %j", "2005 366")


def test_a_day_past_the_last_date_there_is_is_refused_the_same_way() -> None:
    """Counting to it would overflow, which is not what went wrong."""
    with pytest.raises(ExpressionError, match="9999 has no day 366"):
        read("%Y %j", "9999 366")
    assert read("%Y %j", "9999 365") == datetime(9999, 12, 31, tzinfo=UTC)


@pytest.mark.parametrize(
    ("text", "offset"),
    [
        ("Z", 0),
        ("+0300", 3 * 3600),
        ("+03:00", 3 * 3600),
        ("-0530", -(5 * 3600 + 30 * 60)),
        ("+03:00:30", 3 * 3600 + 30),
        ("+030030", 3 * 3600 + 30),
    ],
)
def test_an_offset_is_read_in_each_of_its_spellings(text: str, offset: int) -> None:
    moment = read("%H:%M%z", f"22:53{text}")
    assert moment.utcoffset() == timedelta(seconds=offset)


@pytest.mark.parametrize("text", ["z", "+03:0030", "+3", "+2400"])
def test_an_offset_that_is_not_one_is_refused(text: str) -> None:
    with pytest.raises(ExpressionError, match="cannot parse"):
        read("%H:%M%z", f"22:53{text}")


def test_a_wall_clock_is_read_in_the_location() -> None:
    moment, _ = strptime("%Y-%m-%d %H:%M", "2005-05-24 22:53", RIGA)
    assert moment.utcoffset() == timedelta(hours=3)


def test_an_offset_in_the_text_wins_over_the_location() -> None:
    moment, _ = strptime("%Y-%m-%d %H:%M %z", "2005-05-24 22:53 +0000", RIGA)
    assert moment.utcoffset() == timedelta(0)


@pytest.mark.parametrize("name", ["UTC", "GMT", "UT", "utc"])
def test_a_zone_name_that_spells_utc_is_utc(name: str) -> None:
    moment, _ = strptime("%H:%M %Z", f"22:53 {name}", RIGA)
    assert moment.utcoffset() == timedelta(0)


def test_any_other_zone_name_leaves_the_location() -> None:
    moment, _ = strptime("%Y-%m-%d %H:%M %Z", "2005-01-24 22:53 EET", RIGA)
    assert moment.utcoffset() == timedelta(hours=2)


def test_a_run_of_whitespace_reads_any_run_of_whitespace() -> None:
    assert read("%d %B", "24  May").month == 5
    assert read("%d %B", "24\tMay").month == 5


def test_literal_text_is_read_in_any_case() -> None:
    """As Python's ``strptime`` reads it."""
    assert read("%Y-%m-%dT%H", "2005-05-24t22").hour == 22


def test_text_left_over_is_refused() -> None:
    with pytest.raises(ExpressionError, match="' and more' is left over"):
        read("%Y-%m-%d", "2005-05-24 and more")


def test_a_fraction_reads_at_most_six_digits() -> None:
    with pytest.raises(ExpressionError, match="'7' is left over"):
        read("%S.%f", "30.1234567")


def test_a_date_that_does_not_exist_is_refused() -> None:
    """In the engine's words, which Python's own change from 3.13 to 3.14."""
    with pytest.raises(ExpressionError, match=r"February 2005 has no day 30$"):
        read("%Y-%m-%d", "2005-02-30")
    with pytest.raises(ExpressionError, match=r"year 0 is outside 1 to 9999$"):
        read("%Y %j", "0000 001")


def test_a_leap_second_is_refused() -> None:
    with pytest.raises(ExpressionError, match=r"second 60 is outside 0 to 59$"):
        read("%H:%M:%S", "23:59:60")


def test_a_digit_is_an_ascii_digit() -> None:
    arabic_two = chr(0x0662)
    with pytest.raises(ExpressionError, match="does not match"):
        read("%Y", arabic_two * 4)


def test_a_directive_named_twice_cannot_be_read() -> None:
    with pytest.raises(ExpressionError, match="%d appears twice"):
        check_reading("%d %d")
    # Writing one twice is fine.
    assert written("%d %d") == "24 24"


@pytest.mark.parametrize("spec", ["%Q", "50%"])
def test_a_format_that_is_not_one_is_refused_before_a_value(spec: str) -> None:
    with pytest.raises(ExpressionError):
        check_reading(spec)
