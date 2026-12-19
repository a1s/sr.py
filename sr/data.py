"""Records: JSON in, coerced values out.

doc/template.md#data-input is two sentences long, and both are load
bearing.  Records come from **either** a single JSON array document
**or** NDJSON with one record per line, and the engine buffers the
whole dataset because ``DATA_COUNT``, report-scoped aggregates and
keep-together lookahead all need the full sequence.

What turns JSON into values is the template's
[`records`](doc/template.md#records) declaration.  A declared
member is coerced once, here, and is what an expression reaches
as a bare name; an undeclared member is passed through as JSON
gave it and stays reachable as ``THIS["name"]``.

Coercion is **by the declared type, not by the JSON type**.  That is
the point of declaring: `"19.99"` in the data is an exact decimal
because the template says `type="decimal"`, and a JSON number in the
same member is one too.  So a value that arrives as a string is read
by the same reader a `parameter` default is read by, and one that
arrives as a number, a boolean or ``null`` is converted to the text
that spells it and read the same way.  One reader per type, one answer
per type.

A JSON ``null`` is ``None`` in a `nullable` member and an error
in any other, naming the member and the record index, which is
the one coercion rule doc/template.md#records writes out.

The same coercion turns the elements of
a [subreport](doc/layout.md#names-and-values)'s data into its records,
and those can arrive typed rather than as JSON gave them, since the data
is an expression: a decimal the host computed, a time, a list built by
a comprehension.  A value is written as text and read by the declared type,
as JSON's scalars are: a decimal as its digits and a time as RFC 3339,
without fractions of a second.  Three exceptions keep a value as it is:
a time in a `date` or `datetime` member, which a `date` takes at the start
of its day; a record or a dict in an `object` member; and a list or a tuple
in a `list` member.

A host program can skip JSON and hand the records over as Python values:
mappings, or objects whose fields have names, such as the rows a database
query fetches.  Those values are typed too, so they are coerced the way
a subreport's elements are, once the host's own types have become this
engine's: a ``decimal.Decimal`` an exact decimal, a ``datetime`` a time,
and so on, as :func:`sr.host.host_value` lists them.  An undeclared member
keeps its type, which JSON could not have given it: a decimal is still exact.

"""

from __future__ import annotations

import codecs
import json
from collections.abc import Iterable, Mapping
from collections.abc import Set as AbstractSet
from pathlib import Path
from typing import Any, TextIO

from sr.errors import BadValue, BuildError, Location
from sr.expr.values import (
    Decimal,
    Duration,
    FrozenDict,
    FrozenList,
    Record,
    Time,
    go_shortest,
    json_without_surrogates,
    type_name,
    without_surrogates,
)
from sr.host import fields_of, host_type, host_value, name_of, unread
from sr.template.model import Member, Records, freeze, parse_text

__all__ = [
    "coerce",
    "read_records",
    "records_from",
    "records_given",
    "records_in",
    "typed",
]

# A byte order mark, which doc/template.md#data-input skips at the start
# of a JSON text: the whole document, and each line of NDJSON.
MARK = "\N{BYTE ORDER MARK}"

# A UTF-16 byte order mark, little-endian or big, as reading the records
# as UTF-8 with ``surrogateescape`` leaves it: two bytes that are not UTF-8.
UTF16_MARKS = tuple(
    mark.decode("utf-8", "surrogateescape")
    for mark in (codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)
)

# The records and lists that values rows hold directly became,
# by the identity of each value: the value, kept so that no other
# takes its identity while it is a key, and what it became.
Shared = dict[int, tuple[Any, Any]]


def read_records(
    source: Path | str | TextIO, declared: Records | None, name: str | None = None
) -> tuple[Record, ...]:
    """Return the records a JSON or NDJSON source holds.

    doc/template.md#data-input: the JSON is UTF-8, and a byte that is
    not part of a valid sequence reads as U+FFFD, one per byte, as the
    reference reads it.  ``surrogateescape`` keeps each such byte apart
    as a surrogate, and the surrogates are replaced before anything
    parses the text.  A stream is decoded by whoever opened it, which
    for standard input is the command line, with the same two settings.

    Records in UTF-16 are refused in words that say so.  Read as UTF-8
    they open with two bytes that are not UTF-8, and the JSON parser
    would say only that it expected a value.  Windows PowerShell 5.1
    writes UTF-16 for a ``>`` and for ``Out-File``, so this is the likely
    way to have such a file.  Byte order marks are :func:`json_rows`'s.

    Args:
        source: A path to read, or an open stream such as standard input.
        declared: The template's `records` node, where it has one.
        name: What to call the source in a diagnostic;
            the path otherwise.

    Raises:
        BuildError: The source is not JSON, or a member will not coerce.

    """
    if isinstance(source, Path | str):
        where = str(source) if name is None else name
        path = Path(source)
        text = path.read_text(encoding="utf-8", errors="surrogateescape")
        remedy = "save it as UTF-8"
    else:
        where = "standard input" if name is None else name
        text = source.read()
        remedy = "send it as UTF-8"
    # Past any UTF-8 marks: Windows PowerShell 5.1 puts one in front of
    # what it pipes when the console's input encoding is UTF-8 with one,
    # whatever ``$OutputEncoding`` encodes the records in.
    if text.lstrip(MARK).startswith(UTF16_MARKS):
        raise BuildError(
            f"not JSON: it is UTF-16; {remedy}", Location(file=where, line=1)
        )
    return records_from(without_surrogates(text), declared, where)


def records_from(
    text: str, declared: Records | None, where: str | None = None
) -> tuple[Record, ...]:
    """Return the records a JSON or NDJSON document holds.

    Args:
        text: The document.
        declared: The template's `records` node, where it has one.
        where: What to call the document in a diagnostic.

    Raises:
        BuildError: The text is not JSON, or a member will not coerce.

    """
    return records_in(rows_in(text, where), declared, where)


def rows_in(text: str, where: str | None) -> list[Any]:
    """Return the JSON objects a document holds, in order.

    Which of the two shapes it is decided by the first character that
    is not a space: an array document opens with ``[`` and NDJSON with
    the first record's ``{``.  Nothing else distinguishes them, and
    guessing by extension would read a ``.json`` file of NDJSON wrongly.

    Args:
        text: The document.
        where: What to call it in a diagnostic.

    Raises:
        BuildError: The text is not JSON, or does not hold objects.

    """
    rows = json_rows(text, where)
    if "\\u" in text:
        # Only an escape spells a lone surrogate.
        return [json_without_surrogates(row) for row in rows]
    return rows


def json_rows(text: str, where: str | None) -> list[Any]:
    """Return the JSON values a document holds, in order, as parsed.

    Byte order marks at the start of a JSON text are skipped, as many as
    there are, as RFC 8259 allows and the reference does not.  Windows
    PowerShell 5.1 can pipe two: one when the console's input encoding
    is UTF-8, whatever ``$OutputEncoding`` says, and a second when
    ``$OutputEncoding`` is UTF-8 with one of its own.  Each NDJSON line
    is a JSON text, so marks at the start of a line are skipped too,
    and files that each open with one can be joined.  Elsewhere outside
    a string a mark is a stray character, and the parser refuses it;
    inside one it is a character like any other.

    Args:
        text: The document.
        where: What to call it in a diagnostic.

    Raises:
        BuildError: The text is not JSON, or is not an array document.

    """
    stripped = text.lstrip(MARK).lstrip()
    if not stripped:
        return []
    if stripped[0] == "[":
        try:
            document = json.loads(stripped)
        except ValueError as refused:
            raise BuildError(f"not JSON: {refused}", Location(file=where)) from None
        if not isinstance(document, list):
            raise BuildError(
                f"want an array of records, got {type(document).__name__}",
                Location(file=where),
            )
        return document
    rows: list[Any] = []
    for index, written in enumerate(text.split("\n")):
        line = written.lstrip(MARK)
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except ValueError as refused:
            raise BuildError(
                f"not JSON: {refused}", Location(file=where, line=index + 1)
            ) from None
    return rows


def records_in(
    rows: list[Any], declared: Records | None, where: str | None = None
) -> tuple[Record, ...]:
    """Return one record per row, with declared members coerced.

    Args:
        rows: What the JSON held, one entry per record.
        declared: The template's `records` node, where it has one.
        where: What to call the source in a diagnostic.

    Raises:
        BuildError: A row is not an object, or a member will not coerce.

    """
    members = () if declared is None else declared.members
    found = []
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            raise BuildError(
                f"want an object, got {type(row).__name__}",
                Location(file=where, record=index),
            )
        found.append(record_of(row, members, index, where))
    return tuple(found)


def record_of(
    row: dict[str, Any],
    members: tuple[Member, ...],
    index: int,
    where: str | None,
) -> Record:
    """Return one record, its declared members coerced.

    The members keep the order the data gave them, and a declared member
    the data does not carry is simply absent: an expression that reads
    it fails with the name, which is a better diagnostic than a column
    of empty cells.

    Args:
        row: The JSON object.
        members: What the template declares.
        index: Which record this is, from zero.
        where: What to call the source in a diagnostic.

    Raises:
        BuildError: A member will not coerce.

    """
    declared = {member.name: member for member in members}
    fields: dict[str, Any] = {}
    for name, value in row.items():
        member = declared.get(name)
        if member is None:
            fields[name] = freeze(value)
            continue
        try:
            fields[name] = coerce(value, member)
        except BadValue as refused:
            raise BuildError(
                f"member {member.name!r}: {refused}",
                Location(file=where, path=member.path, record=index),
            ) from None
    return Record(fields)


def records_given(
    rows: Iterable[Any], declared: Records | None, where: str | None = None
) -> tuple[Record, ...]:
    """Return one record per row a host program gave, its members coerced.

    A row is a value :func:`fields_of` reads fields from.
    Its values become this engine's by :func:`host_value`,
    and a declared member's is then coerced by :func:`typed`,
    as a subreport's element is: the host computed it,
    and no JSON spelled it.

    Where the rows are a list or a tuple, an object or a list that
    several of them hold directly, such as one heading every row
    refers to, is converted once for all of them rather than once
    for each, by :func:`given_value`.  Rows an iterator gives are
    each converted as they arrive, since the program may change
    an object between them, as it does a buffer it refills.

    Args:
        rows: The records, in order: any iterable, read once.
        declared: The template's `records` node, where it has one.
        where: What to call the rows in a diagnostic.

    Raises:
        BuildError: The rows are not a sequence, a row has no named
            fields or will not give them, or a value has no counterpart
            here or will not coerce.

    """
    unordered = ", which has no order" if isinstance(rows, AbstractSet) else ""
    refused = BuildError(
        f"want a sequence of records, got {host_type(rows)}{unordered}",
        Location(file=where),
    )
    # Text, bytes, and a mapping iterate, but over characters, numbers,
    # and names, and a set in no order that a report could keep.
    if isinstance(rows, str | bytes | bytearray | memoryview | Mapping):
        raise refused
    if isinstance(rows, AbstractSet):
        raise refused
    try:
        given = iter(rows)
    except TypeError:
        raise refused from None
    members = {} if declared is None else {one.name: one for one in declared.members}
    # Rows a list or a tuple holds all exist before the first is read.
    shared: Shared | None = {} if isinstance(rows, list | tuple) else None
    found = []
    for index, row in enumerate(given):
        try:
            fields = fields_of(row)
        except BadValue as refusal:
            raise BuildError(
                str(refusal), Location(file=where, record=index)
            ) from refusal.__cause__
        if fields is None:
            got = host_type(row) + unread(row)
            raise BuildError(
                f"want a mapping or an object, got {got}",
                Location(file=where, record=index),
            )
        found.append(record_given(fields, members, index, where, shared))
    return tuple(found)


def record_given(
    fields: Mapping[Any, Any],
    members: Mapping[str, Member],
    index: int,
    where: str | None,
    shared: Shared | None,
) -> Record:
    """Return one record of a host's, its declared members coerced.

    The members keep the order the row gave them, and a declared member
    the row does not carry is absent, as :func:`record_of` leaves it.

    Args:
        fields: The row's fields, by name.
        members: What the template declares, by name.
        index: Which record this is, from zero.
        where: What to call the rows in a diagnostic.
        shared: What the rows before this one hold directly became,
            which this one reads and adds to, where they may share it.

    Raises:
        BuildError: A name is not a string, or a value has no counterpart
            here or will not coerce.

    """
    found: dict[str, Any] = {}
    for key, value in fields.items():
        try:
            name = name_of(key)
        except BadValue as refusal:
            raise BuildError(
                str(refusal),
                Location(file=where, record=index),
            ) from None
        member = members.get(name)
        try:
            held = given_value(value, shared)
            found[name] = held if member is None else typed(held, member)
        except BadValue as refusal:
            raise BuildError(
                f"member {name!r}: {refusal}",
                Location(
                    file=where,
                    path=None if member is None else member.path,
                    record=index,
                ),
            ) from refusal.__cause__
    return Record(found)


def given_value(value: Any, shared: Shared | None) -> Any:
    """Return a value a row holds directly as this engine holds it.

    A record or a list made earlier of the same value is what it is,
    and is shared: it is frozen, and a row's value has no container
    around it, so it is made in the same place each time and the same
    loop and depth checks hold for it.  Coercing it by a declared member
    stays per row, and keeps a record in an `object` member and a list
    in a `list` member as they are.

    Args:
        value: What the row holds.
        shared: What values rows held before became, which this one
            reads and adds to; ``None`` where nothing is shared.

    Raises:
        BadValue: As :func:`host_value` refuses the value.

    """
    if shared is None:
        return host_value(value)
    key = id(value)
    earlier = shared.get(key)
    if earlier is not None:
        return earlier[1]
    made = host_value(value)
    # By exact type: a record is a mapping, which `isinstance` checks
    # slowly enough to cost a build of many rows a few per cent.
    if type(made) in (Record, FrozenList):
        shared[key] = (value, made)
    return made


def coerce(value: Any, member: Member) -> Any:
    """Return one JSON value as the type its `member` declares.

    Args:
        value: What the JSON held.
        member: The declaration.

    Raises:
        BadValue: The value is not of that type, or is a ``null``
            in a member that is not `nullable`.

    """
    if value is None:
        if member.nullable:
            return None
        raise BadValue("null in a member that is not nullable")
    if member.kind == "object":
        if isinstance(value, Record):
            return value
        if not isinstance(value, dict | FrozenDict):
            raise BadValue(f"want an object, got {type_name(value)}")
        return freeze(dict(value))
    if member.kind == "list":
        if isinstance(value, FrozenList):
            return value
        if not isinstance(value, list | tuple):
            raise BadValue(f"want an array, got {type_name(value)}")
        return FrozenList(freeze(item) for item in value)
    if isinstance(value, Time) and member.kind in ("date", "datetime"):
        return value if member.kind == "datetime" else start_of_day(value)
    return parse_text(member.kind, as_text(value), member.format)


def typed(value: Any, member: Member) -> Any:
    """Return a value the host computed as the type its `member` declares.

    The input file's coercion, and two refusals more: a `string`
    member takes no float, since a float the host computed has
    no one spelling as text, and no member takes a duration,
    since no member type is one.  A subreport's elements are
    such values, and so are the rows a host program hands
    :func:`records_given`.

    Args:
        value: The field's value.
        member: Its declaration.

    Raises:
        BadValue: The value is not of that type.

    """
    if member.kind == "string" and isinstance(value, float):
        raise BadValue(f"want text, got {type_name(value)}")
    if isinstance(value, Duration):
        raise BadValue("no member type holds a duration; leave it undeclared")
    return coerce(value, member)


def start_of_day(moment: Time) -> Time:
    """Return the first instant of a time's day, where it is read.

    Args:
        moment: The time.

    """
    midnight = moment.moment.replace(hour=0, minute=0, second=0, microsecond=0)
    return Time.from_datetime(midnight, 0)


def as_text(value: Any) -> str:
    """Return a scalar as the text that spells it.

    A string is itself.  Everything else is written the way JSON writes
    it, so that one reader per declared type covers both the data that
    quotes its numbers and the data that does not.  A decimal is written
    as its digits and a time as RFC 3339, without fractions of a second:
    those reach here only from a subreport's data.

    Args:
        value: A JSON scalar, or a decimal or a time.

    Raises:
        BadValue: The value is an object or an array, which no scalar
            type takes.

    """
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return go_shortest(value)
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, Time):
        return value.rfc3339()
    raise BadValue(f"want a value, got {type_name(value)}")
