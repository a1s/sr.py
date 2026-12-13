"""strftime directives: a time to text, and text back to a time.

doc/expressions.md#date-formats gives every date format a template
spells the same eighteen directives: ``strftime``, a time's ``.format``,
``time.parse_time``, and the ``format`` of a ``date`` or ``datetime``
parameter or member.  Writing is C's ``strftime`` and reading is
Python's ``strptime``, with the two differences that keep a report
the same on every machine that builds it: the names are English
whatever the locale, and a digit is an ASCII digit.

Text outside a directive is literal, ``%%`` included, and a format
needs at least one directive.  One with none would write the same text
for every time, and a Go reference-time layout, which a template may
still carry from before, is such a format: ``02.01.2006`` is refused,
not written.

The module works in primitives, an aware :class:`~datetime.datetime`
and a nanosecond count, as :mod:`sr.expr.golayout` does, so that
``values`` may import it.

"""

from __future__ import annotations

import calendar
import re
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta, timezone, tzinfo
from functools import lru_cache
from typing import Final

from sr.errors import ExpressionError
from sr.expr.golayout import (
    LONG_MONTHS,
    LONG_WEEKDAYS,
    SHORT_MONTHS,
    SHORT_WEEKDAYS,
    UTC_NAMES,
    field_refusal,
    offset_text,
    zone_name,
)

__all__ = ["check_reading", "strftime", "strptime"]


def offset_seconds(moment: datetime) -> int:
    """Return a moment's offset east of UTC, in seconds.

    Args:
        moment: The time, as an aware datetime.

    """
    offset = moment.utcoffset() or timedelta(0)
    return int(offset.total_seconds())


# What each directive writes, from the moment and its nanoseconds.
# Each is computed only where a format asks for it: a report may write
# a date on every row, and a format asks for a few of the eighteen.
WRITERS: Final[dict[str, Callable[[datetime, int], str]]] = {
    "Y": lambda moment, nanosecond: f"{moment.year:04d}",
    "y": lambda moment, nanosecond: f"{moment.year % 100:02d}",
    "m": lambda moment, nanosecond: f"{moment.month:02d}",
    "d": lambda moment, nanosecond: f"{moment.day:02d}",
    "H": lambda moment, nanosecond: f"{moment.hour:02d}",
    "I": lambda moment, nanosecond: f"{moment.hour % 12 or 12:02d}",
    "M": lambda moment, nanosecond: f"{moment.minute:02d}",
    "S": lambda moment, nanosecond: f"{moment.second:02d}",
    "f": lambda moment, nanosecond: f"{nanosecond // 1000:06d}",
    "j": lambda moment, nanosecond: f"{moment.timetuple().tm_yday:03d}",
    "B": lambda moment, nanosecond: LONG_MONTHS[moment.month - 1],
    "b": lambda moment, nanosecond: SHORT_MONTHS[moment.month - 1],
    "A": lambda moment, nanosecond: LONG_WEEKDAYS[moment.weekday()],
    "a": lambda moment, nanosecond: SHORT_WEEKDAYS[moment.weekday()],
    "p": lambda moment, nanosecond: "PM" if moment.hour >= 12 else "AM",
    "Z": lambda moment, nanosecond: zone_name(moment, offset_seconds(moment)),
    "z": lambda moment, nanosecond: offset_text(
        offset_seconds(moment), parts=2, colon=False, iso=False
    ),
}


def names_pattern(directive: str, names: tuple[str, ...]) -> str:
    """Return the pattern that reads one of a set of names.

    The longest name is tried first, as Python's ``strptime`` tries it,
    so that no name stops short at a shorter one it begins with.

    Args:
        directive: The directive, which names the group.
        names: The names it reads.

    """
    ordered = sorted(names, key=len, reverse=True)
    return f"(?P<{directive}>{'|'.join(ordered)})"


# What each directive reads.  The numeric patterns are Python's own,
# alternatives and all, which take a number with its leading zero
# or without.  The flags make `\d` an ASCII digit and the names
# case-insensitive.
READERS: Final[dict[str, str]] = {
    "Y": r"(?P<Y>\d\d\d\d)",
    "y": r"(?P<y>\d\d)",
    "m": r"(?P<m>1[0-2]|0[1-9]|[1-9])",
    "d": r"(?P<d>3[01]|[12]\d|0[1-9]|[1-9]| [1-9])",
    "H": r"(?P<H>2[0-3]|[01]\d|\d| \d)",
    "I": r"(?P<I>1[0-2]|0[1-9]|[1-9]| [1-9])",
    "M": r"(?P<M>[0-5]\d|\d)",
    "S": r"(?P<S>6[01]|[0-5]\d|\d)",
    "f": r"(?P<f>\d{1,6})",
    "j": (
        r"(?P<j>36[0-6]|3[0-5]\d|[12]\d\d|0[1-9]\d|00[1-9]"
        r"|[1-9]\d|0[1-9]|[1-9])"
    ),
    "B": names_pattern("B", LONG_MONTHS),
    "b": names_pattern("b", SHORT_MONTHS),
    "A": names_pattern("A", LONG_WEEKDAYS),
    "a": names_pattern("a", SHORT_WEEKDAYS),
    "p": r"(?P<p>AM|PM)",
    "Z": r"(?P<Z>[A-Z]+)",
    # A capital `Z` alone is UTC.  Otherwise a sign, hours and minutes,
    # and optionally seconds, with a colon between all of them or none.
    "z": (
        r"(?P<z>(?-i:Z)"
        r"|[+-]\d\d(?P<colon>:?)[0-5]\d(?:(?P=colon)[0-5]\d)?)"
    ),
}

# What a number reads when another number touches it, before or after,
# with nothing between: its full width, leading zero and all.  Python's
# patterns would end it wherever the rest still matches, and so read
# `1012005` by `%d%m%Y` as 10 January, where the text is as likely
# the number 01012005 with its zero lost.  At full width it is refused.
# The last number of the run is held to it too: were it let off,
# `%H%M` would read `105`, which is 01:05 with its zero lost, as 10:05.
# A space still pads a day or an hour, which keeps it two wide.
FULL_WIDTH: Final[dict[str, str]] = {
    "Y": READERS["Y"],
    "y": READERS["y"],
    "m": r"(?P<m>1[0-2]|0[1-9])",
    "d": r"(?P<d>3[01]|[12]\d|0[1-9]| [1-9])",
    "H": r"(?P<H>2[0-3]|[01]\d| \d)",
    "I": r"(?P<I>1[0-2]|0[1-9]| [1-9])",
    "M": r"(?P<M>[0-5]\d)",
    "S": r"(?P<S>6[01]|[0-5]\d)",
    "f": r"(?P<f>\d{6})",
    "j": r"(?P<j>36[0-6]|3[0-5]\d|[12]\d\d|0[1-9]\d|00[1-9])",
}

# How many formats are kept split and compiled.  A report uses
# a handful, and reads or writes a time with one of them per value.
FORMATS_KEPT = 256

WHITESPACE = re.compile(r"(\s+)", re.ASCII)


@lru_cache(maxsize=FORMATS_KEPT)
def split_format(spec: str) -> tuple[tuple[str, str], ...]:
    """Return a format as a run of chunks, each a directive or literal text.

    A chunk is ``(kind, text)``.  A literal's kind is ``"literal"`` and
    its text is what to write or expect; ``%%`` is a literal ``%``.
    A directive's kind is its letter.

    Args:
        spec: The format.

    Raises:
        ExpressionError: A directive is not one of the eighteen,
            the format ends in a lone ``%``, or it has no directive.

    """
    chunks: list[tuple[str, str]] = []
    literal: list[str] = []
    index = 0
    while index < len(spec):
        character = spec[index]
        if character != "%":
            literal.append(character)
            index += 1
            continue
        if index + 1 >= len(spec):
            raise ExpressionError(f"a trailing % in {spec!r}")
        directive = spec[index + 1]
        index += 2
        if directive == "%":
            literal.append("%")
            continue
        if directive not in WRITERS:
            raise ExpressionError(f"unknown directive %{directive} in {spec!r}")
        if literal:
            chunks.append(("literal", "".join(literal)))
            literal = []
        chunks.append((directive, f"%{directive}"))
    if literal:
        chunks.append(("literal", "".join(literal)))
    if all(kind == "literal" for kind, _ in chunks):
        raise ExpressionError(
            f"no directive in {spec!r}: a date format names its fields,"
            " as %d.%m.%Y does"
        )
    return tuple(chunks)


def strftime(spec: str, moment: datetime, nanosecond: int) -> str:
    """Return a moment written the way a format spells it.

    Args:
        spec: The format.
        moment: The time to write, as an aware datetime already in the
            location it is to be written in.
        nanosecond: The sub-second part, in nanoseconds, which a datetime
            cannot hold at full precision.

    Raises:
        ExpressionError: A directive is not one of the eighteen,
            the format ends in a lone ``%``, or it has no directive.

    """
    written: list[str] = []
    for kind, text in split_format(spec):
        if kind == "literal":
            written.append(text)
        else:
            written.append(WRITERS[kind](moment, nanosecond))
    return "".join(written)


def literal_pattern(text: str) -> str:
    """Return the pattern that reads a format's literal text.

    A run of whitespace reads any run of whitespace, as it does in
    Python's ``strptime``, so ``%d %B`` reads a date that a column
    of fixed width padded.  Everything else reads itself.

    Args:
        text: The literal text.

    """
    pieces = WHITESPACE.split(text)
    return "".join(
        r"\s+" if position % 2 else re.escape(piece)
        for position, piece in enumerate(pieces)
    )


@lru_cache(maxsize=FORMATS_KEPT)
def reader(spec: str) -> re.Pattern[str]:
    """Return the pattern a format reads a time with.

    Args:
        spec: The format.

    Raises:
        ExpressionError: The format does not split, or names
            a directive twice, which a value cannot answer twice.

    """
    pieces: list[str] = []
    seen: set[str] = set()
    chunks = split_format(spec)
    # What comes before and after each chunk: nothing at either end.
    kinds = ["", *(kind for kind, _ in chunks), ""]
    for position, (kind, text) in enumerate(chunks):
        if kind == "literal":
            pieces.append(literal_pattern(text))
            continue
        if kind in seen:
            raise ExpressionError(
                f"%{kind} appears twice in {spec!r}, and a time is read once"
            )
        seen.add(kind)
        before, after = kinds[position], kinds[position + 2]
        if kind in FULL_WIDTH and (before in FULL_WIDTH or after in FULL_WIDTH):
            pieces.append(FULL_WIDTH[kind])
        else:
            pieces.append(READERS[kind])
    return re.compile("".join(pieces), re.ASCII | re.IGNORECASE)


def check_reading(spec: str) -> None:
    """Refuse a format that cannot read a time, without reading one.

    Args:
        spec: The format.

    Raises:
        ExpressionError: A directive is not one of the eighteen,
            the format ends in a lone ``%``, it has no directive,
            or it names a directive twice.

    """
    reader(spec)


def name_index(names: tuple[str, ...], found: str) -> int:
    """Return which of a set of names some text is, ignoring case.

    Args:
        names: The names the pattern read one of.
        found: What it read.

    """
    folded = found.lower()
    return next(index for index, name in enumerate(names) if name.lower() == folded)


def zone_offset(found: str) -> int:
    """Return the offset ``%z`` read, in seconds east of UTC.

    Args:
        found: What the ``%z`` pattern matched.

    """
    if found == "Z":
        return 0
    digits = found[1:].replace(":", "")
    hours, minutes = int(digits[0:2]), int(digits[2:4])
    seconds = int(digits[4:6] or "0")
    total = hours * 3600 + minutes * 60 + seconds
    return -total if found.startswith("-") else total


def strptime(spec: str, text: str, location: tzinfo) -> tuple[datetime, int]:
    """Return the moment a format reads out of some text.

    The result is an aware datetime and its nanoseconds.  A field the
    format does not read is Python's default for it: the year 1900,
    January, the first, and midnight.  A format with no zone directive
    leaves the text a wall clock, which is read in ``location``; one with
    ``%z`` takes the offset from the text, and one with ``%Z`` takes UTC
    from a name that spells it and the location from any other name.

    Args:
        spec: The format.
        text: The value to read.
        location: Where a time that names no zone of its own is.

    Raises:
        ExpressionError: The format cannot read a time, or the text
            is not what it describes.

    """
    found = reader(spec).match(text)
    if found is None:
        raise ExpressionError(
            f"cannot parse {text!r} as a time: it does not match {spec!r}"
        )
    if found.end() != len(text):
        rest = text[found.end() :]
        raise ExpressionError(f"cannot parse {text!r} as a time: {rest!r} is left over")
    fields = {
        key: value for key, value in found.groupdict().items() if value is not None
    }
    try:
        moment = assemble(fields, location)
    except ValueError as error:
        raise ExpressionError(f"cannot parse {text!r} as a time: {error}") from None
    return moment, moment.microsecond * 1000


def assemble(fields: dict[str, str], location: tzinfo) -> datetime:
    """Return the moment a format's fields spell.

    ``%f`` is a fraction, so the digits it read are the leading ones
    of six: ``5`` is half a second.

    Args:
        fields: What each directive the format named read.
        location: Where a time that names no zone of its own is.

    Raises:
        ValueError: The fields do not make a date, or an offset
            is a day or more.

    """
    year = 1900
    if "Y" in fields:
        year = int(fields["Y"])
    elif "y" in fields:
        two = int(fields["y"])
        year = 1900 + two if two >= 69 else 2000 + two
    month = 1
    if "m" in fields:
        month = int(fields["m"])
    elif "B" in fields:
        month = name_index(LONG_MONTHS, fields["B"]) + 1
    elif "b" in fields:
        month = name_index(SHORT_MONTHS, fields["b"]) + 1
    day = int(fields.get("d", "1"))
    hour = int(fields.get("H", "0"))
    if "I" in fields:
        afternoon = fields.get("p", "AM").upper() == "PM"
        hour = int(fields["I"]) % 12 + (12 if afternoon else 0)
    if "j" in fields:
        # Checked before it is counted: day 366 of 9999 is past
        # the last date there is, and counting to it would overflow.
        ordinal = int(fields["j"])
        if ordinal > 365 + calendar.isleap(year):
            raise ValueError(f"{year} has no day {ordinal}")
        try:
            start = date(year, 1, 1)
        except ValueError as error:
            raise ValueError(field_refusal(error, year, 1, 1)) from None
        reading = start + timedelta(days=ordinal - 1)
        month, day = reading.month, reading.day
    zone = location
    if "z" in fields:
        offset = zone_offset(fields["z"])
        if abs(offset) >= 86400:
            raise ValueError(f"the offset {fields['z']} is a day or more")
        zone = timezone(timedelta(seconds=offset))
    elif "Z" in fields and fields["Z"].upper() in UTC_NAMES:
        zone = UTC
    minute, second = int(fields.get("M", "0")), int(fields.get("S", "0"))
    microsecond = int(fields.get("f", "0").ljust(6, "0"))
    try:
        return datetime(
            year, month, day, hour, minute, second, microsecond, tzinfo=zone
        )
    except ValueError as error:
        reason = field_refusal(error, year, month, day, hour, minute, second)
        raise ValueError(reason) from None
