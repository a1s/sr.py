"""The library surface: what a build takes, and what it hands back.

doc/cli.md says the command line decides nothing, so the decisions
are here: which parameter value wins, what counts as a warning about
the document and what is only about the template, and which of those
a caller has to ask for.

"""

from __future__ import annotations

import decimal
import io
import json
import sqlite3
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from enum import Enum
from pathlib import Path
from typing import Any, NamedTuple

import pytest

from sr import api, settle
from sr.api import Options, build, build_records
from sr.errors import (
    BuildError,
    ParameterError,
    TemplateError,
    UnknownParameter,
)
from sr.fonts.hostenum import Catalog
from sr.fonts.resolve import Resolver
from sr.printout.model import Printout, Text
from sr.printout.write import write_jsonl
from sr.template import load, load_text, read
from sr.template.load import Options as LoadOptions

ROOT = Path(__file__).resolve().parents[2]
REGULAR = (ROOT / "example" / "fonts" / "Go-Regular.ttf").as_posix()
SAKILA = ROOT / "example" / "sakila"
ONE_ROW = '{"n":1}\n'

BODY = """
report name="Api" {
  font "body" file="FACE" size=10
PARAMETERS
  layout width=300 height=200 {
    style font="body" color="black"
    detail height=20 { field text="row" left=0 top=0 width=50 }
  }
}
"""


def written(tmp_path: Path, parameters: str = "") -> Path:
    """Write a template with the given declarations and return its path."""
    path = tmp_path / "api.kdl"
    path.write_text(
        BODY.replace("FACE", REGULAR).replace("PARAMETERS", parameters),
        encoding="utf-8",
    )
    return path


def rows(tmp_path: Path) -> Path:
    """Write one record and return its path."""
    path = tmp_path / "rows.jsonl"
    path.write_text(ONE_ROW, encoding="utf-8")
    return path


def result(tmp_path: Path, parameters: str = "", **options: Any) -> api.Result:
    """Build the template above and return the whole result."""
    asked = Options(build_time="2026-08-04T09:12:44Z", strict_fonts=True, **options)
    return build(written(tmp_path, parameters), rows(tmp_path), asked)


# -- parameters -------------------------------------------------------


def test_a_parameter_with_no_value_at_all_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(BuildError) as refused:
        result(tmp_path, '  parameter "period" type="date"')
    assert "period" in str(refused.value)


def test_a_given_value_wins_over_a_default(tmp_path: Path) -> None:
    printout = result(
        tmp_path,
        '  parameter "period" type="date" default="2005-01-01"',
        params={"period": "2006-02-03"},
    ).printout
    assert printout.pages  # it built; the value is exercised below


def test_a_value_that_will_not_parse_names_the_parameter_and_no_flag(
    tmp_path: Path,
) -> None:
    with pytest.raises(ParameterError) as refused:
        result(
            tmp_path,
            '  parameter "stamp" type="datetime"',
            params={"stamp": "yesterday"},
        )
    assert str(refused.value).startswith("parameter 'stamp': not a datetime: ")


def test_a_parameter_the_template_does_not_declare_names_no_flag(
    tmp_path: Path,
) -> None:
    with pytest.raises(UnknownParameter) as refused:
        result(tmp_path, params={"nosuch": "1"})
    said = str(refused.value)
    assert said.startswith("parameter 'nosuch': the template declares no such")
    assert said.endswith("; it declares: none")


def test_a_defaultexpr_may_read_build_time(tmp_path: Path) -> None:
    """doc/expressions.md: `BUILD_TIME` is constant for the whole run.

    It is the one predefined name a `defaultexpr` can read, because it
    is the only one that has a value before any data is.

    """
    built = result(
        tmp_path, '  parameter "as_of" type="datetime" defaultexpr="BUILD_TIME"'
    )
    assert built.printout.built == "2026-08-04T09:12:44Z"


SHOWN = """
report name="Shown" {
  font "body" file="FACE" size=10
  parameter "value" DECLARED
  layout width=400 height=200 {
    style font="body" color="black"
    detail height=20 { field expr=#"EXPR"# left=0 top=0 width=380 height=12 }
  }
}
"""

# A layout that writes a time with its offset, as RFC 3339 does.
STAMP = "2006-01-02T15:04:05Z07:00"

EAST = timezone(timedelta(hours=2))


def shown(tmp_path: Path, declared: str, expr: str, given: Any) -> list[str]:
    """Build a template that prints one parameter, and return the text.

    Args:
        tmp_path: Where to write the template.
        declared: The `parameter` node's properties.
        expr: What the one field prints, reading the parameter as ``value``.
        given: The value the build supplies for it.

    """
    path = tmp_path / "shown.kdl"
    text = SHOWN.replace("FACE", REGULAR).replace("DECLARED", declared)
    path.write_text(text.replace("EXPR", expr), encoding="utf-8")
    asked = Options(
        params={"value": given},
        build_time="2026-08-04T09:12:44Z",
        strict_fonts=True,
    )
    printout = build_records(path, [{}], asked).printout
    return [
        line
        for page in printout.pages
        for mark in page.marks
        if isinstance(mark, Text)
        for line in mark.lines
    ]


@dataclass(frozen=True)
class Person:
    """An object with fields, as a program holds one."""

    first: str
    last: str


class Unset(Enum):
    """An enumeration with a member that stands for no value."""

    NOTHING = None


class Broken(Mapping[str, Any]):
    """A mapping whose values cannot be read, as a driver's row can fail."""

    def __getitem__(self, key: str) -> Any:
        """Fail, as reading a closed cursor's row does."""
        raise RuntimeError("the connection is closed")

    def __iter__(self) -> Iterator[str]:
        """Return the one name the mapping claims to hold."""
        return iter(["name"])

    def __len__(self) -> int:
        """Return how many names the mapping claims to hold."""
        return 1


@pytest.mark.parametrize(
    ("declared", "expr", "given", "printed"),
    [
        # The format reads text, and a date is not text.
        (
            'type="date" format="02.01.2006" default="31.12.2005"',
            'value.format("2006-01-02")',
            date(2026, 1, 2),
            "2026-01-02",
        ),
        (
            'type="date" format="02.01.2006"',
            'value.format("2006-01-02")',
            "02.01.2026",
            "2026-01-02",
        ),
        # A number is written as text, which the format then reads.
        (
            'type="date" format="20060102"',
            'value.format("2006-01-02")',
            20260102,
            "2026-01-02",
        ),
        # A time is kept, and one with no zone is in UTC.
        (
            'type="datetime"',
            f'value.format("{STAMP}")',
            datetime(2026, 1, 2, 3, 4, 5),
            "2026-01-02T03:04:05Z",
        ),
        (
            'type="datetime"',
            f'value.format("{STAMP}")',
            datetime(2026, 1, 2, 3, 4, 5, tzinfo=EAST),
            "2026-01-02T03:04:05+02:00",
        ),
        (
            'type="datetime"',
            f'value.format("{STAMP}")',
            date(2026, 1, 2),
            "2026-01-02T00:00:00Z",
        ),
        # A `date` takes the start of the time's day, where it is read.
        (
            'type="date"',
            f'value.format("{STAMP}")',
            datetime(2026, 1, 2, 23, 30, tzinfo=EAST),
            "2026-01-02T00:00:00+02:00",
        ),
        (
            'type="decimal"',
            "str(value * 3)",
            decimal.Decimal("0.10"),
            "0.30",
        ),
        ('type="decimal"', "str(value * 3)", 7, "21"),
        ('type="int"', "str(value + 1)", 7, "8"),
        ('type="float"', "type(value)", 7, "float"),
        ('type="bool"', "str(value)", True, "True"),
        ('type="string"', "value", 7, "7"),
        (
            'type="object"',
            'value.name + " " + ",".join(value.tags)',
            {"name": "Alpha", "tags": ("x", "y")},
            "Alpha x,y",
        ),
        ('type="object"', "value.last", Person("Mary", "Smith"), "Smith"),
        # Text is JSON for an object, as on a command line.
        ('type="object"', "value.name", '{"name": "Alpha"}', "Alpha"),
        (
            'type="list"',
            '",".join([one.name for one in value])',
            [{"name": "Alpha"}, {"name": "Beta"}],
            "Alpha,Beta",
        ),
    ],
)
def test_a_value_of_the_program_s_own_is_read_by_the_declared_type(
    tmp_path: Path, declared: str, expr: str, given: Any, printed: str
) -> None:
    """doc/template.md#parameter-values-from-the-library.

    A value that is not text is read as a declared record member's is,
    and text is parsed as a ``--param`` value is.

    """
    assert shown(tmp_path, declared, expr, given) == [printed]


def test_text_is_still_read_by_the_format(tmp_path: Path) -> None:
    """Text has a layout, and the format is what reads it."""
    declared = 'type="date" format="02.01.2006"'
    with pytest.raises(ParameterError) as refused:
        shown(tmp_path, declared, "1", "2026-01-02")
    assert str(refused.value).startswith("parameter 'value': not a date: ")


@pytest.mark.parametrize("given", [None, Unset.NOTHING])
@pytest.mark.parametrize(
    ("declared", "remedy"),
    [
        (
            'type="date" default="2005-01-01"',
            "; leave the name out to take the default",
        ),
        ('type="date"', ", and this one has no default"),
    ],
)
def test_none_is_no_parameter_s_value(
    tmp_path: Path,
    declared: str,
    remedy: str,
    given: Any,
) -> None:
    """An ``Enum`` member is its value, and that may be ``None`` too."""
    with pytest.raises(ParameterError) as refused:
        shown(tmp_path, declared, "1", given)
    said = f"parameter 'value': a parameter is never None{remedy}"
    assert str(refused.value) == said


@pytest.mark.parametrize(
    ("declared", "given", "said"),
    [
        ('type="int"', 1.5, "not an integer: '1.5'"),
        ('type="string"', 1.5, "want text, got float"),
        ('type="list"', {"name": "Alpha"}, "want an array, got record"),
        ('type="int"', {1, 2}, "want a value a record can hold, got set"),
        (
            'type="decimal"',
            decimal.Decimal("NaN"),
            "not a finite decimal: NaN",
        ),
        # With no format, the text a number is written as is RFC 3339.
        (
            'type="date"',
            20260102,
            "not a date: '20260102' (cannot parse '20260102' as a time:"
            " wanted '-' at '0102')",
        ),
        (
            'type="int"',
            timedelta(days=1),
            "no parameter type holds a duration",
        ),
    ],
)
def test_a_value_that_will_not_read_names_the_parameter(
    tmp_path: Path, declared: str, given: Any, said: str
) -> None:
    with pytest.raises(ParameterError) as refused:
        shown(tmp_path, declared, "1", given)
    assert str(refused.value) == f"parameter 'value': {said}"


def test_what_a_value_raised_while_it_was_read_is_kept(tmp_path: Path) -> None:
    with pytest.raises(ParameterError) as refused:
        shown(tmp_path, 'type="object"', "1", Broken())
    said = "reading its fields raised RuntimeError: the connection is closed"
    assert str(refused.value) == f"parameter 'value': {said}"
    assert isinstance(refused.value.__cause__, RuntimeError)


# -- what comes back --------------------------------------------------


def test_a_template_warning_is_a_note_rather_than_a_header_warning(
    tmp_path: Path,
) -> None:
    """A band that collapses is about the template, not the document.

    doc/printout.md#header-line names four kinds of warning and this is
    none of them, so it reaches the caller and not the printout.

    """
    path = tmp_path / "collapse.kdl"
    path.write_text(
        'report name="Collapse" {\n'
        '  font "body" file="' + REGULAR + '" size=10\n'
        "  layout width=300 height=200 {\n"
        '    style font="body" color="black"\n'
        "    detail { line left=0 top=0 width=1 }\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )
    built = build(
        path,
        rows(tmp_path),
        Options(build_time="2026-08-04T09:12:44Z", strict_fonts=True),
    )
    assert built.printout.warnings == ()
    assert [one.message for one in built.notes] != []


def test_the_host_diagnostics_are_asked_for_rather_than_produced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`--verbose` is what carries them, and nothing else does.

    They are about the machine rather than the document,
    which is why they are neither warnings nor part of the printout.

    """
    catalog = Catalog()
    catalog.diagnostics.append("a face this machine skipped")

    def noisy(**asked: Any) -> Resolver:
        return Resolver(**asked, catalog=catalog)

    monkeypatch.setattr(settle, "Resolver", noisy)
    assert result(tmp_path).diagnostics == ()
    assert result(tmp_path, verbose=True).diagnostics == (
        "a face this machine skipped",
    )


# -- records from the caller ------------------------------------------


@dataclass(frozen=True)
class Customer:
    """The customer a payment row refers to, as an object."""

    first_name: str
    last_name: str


class Payment(NamedTuple):
    """One row of the sakila example, as a database driver fetches it.

    SQLAlchemy's ``Row`` is a named tuple as far as a build is concerned,
    and the values are what a driver hands back for the columns:
    a ``decimal.Decimal`` for a ``NUMERIC`` and a ``datetime``
    for a ``TIMESTAMP``.

    """

    customer_id: int
    amount: decimal.Decimal
    rental_date: datetime
    return_date: datetime | None
    customer: Customer
    film: dict[str, str]


def payments() -> list[Payment]:
    """Return the sakila example's records as a query would fetch them."""
    found = []
    text = (SAKILA / "payments.jsonl").read_text(encoding="utf-8")
    for line in text.splitlines():
        row = json.loads(line)
        returned = row["return_date"]
        found.append(
            Payment(
                customer_id=row["customer_id"],
                amount=decimal.Decimal(row["amount"]),
                rental_date=datetime.fromisoformat(row["rental_date"]),
                return_date=None
                if returned is None
                else datetime.fromisoformat(returned),
                customer=Customer(**row["customer"]),
                film=row["film"],
            )
        )
    return found


def serialized(printout: Printout) -> str:
    """Return a printout as the bytes its NDJSON form holds."""
    out = io.StringIO()
    write_jsonl(printout, out, SAKILA)
    return out.getvalue()


def test_records_from_the_caller_print_as_their_json_does() -> None:
    """A decimal, a time, and an object lose nothing by skipping JSON.

    The example's records each carry a decimal, two times, one of them
    nullable, and two objects, which the template groups by, sums and
    prints, so the two printouts agree only if every value does.

    """
    template = SAKILA / "sakila.kdl"
    asked = Options(build_time="2026-08-04T09:12:44Z", strict_fonts=True)
    from_json = build(template, SAKILA / "payments.jsonl", asked)
    from_rows = build_records(template, payments(), asked)
    assert serialized(from_rows.printout) == serialized(from_json.printout)


FIELD = """
report name="Rows" {
  font "body" file="FACE" size=10
  records {
    member "name" type="string"
  }
  layout width=300 height=200 {
    style font="body" color="black"
    detail height=20 { field expr="name" left=0 top=0 width=250 height=12 }
  }
}
"""


def printed(tmp_path: Path, records: Any) -> list[str]:
    """Build a template that prints each record's name, and return the text."""
    path = tmp_path / "rows.kdl"
    path.write_text(FIELD.replace("FACE", REGULAR), encoding="utf-8")
    asked = Options(build_time="2026-08-04T09:12:44Z", strict_fonts=True)
    printout = build_records(path, records, asked).printout
    return [
        line
        for page in printout.pages
        for mark in page.marks
        if isinstance(mark, Text)
        for line in mark.lines
    ]


def test_a_query_result_is_passed_as_it_is(tmp_path: Path) -> None:
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    try:
        cursor = connection.execute(
            "select 'ACADEMY DINOSAUR' as name union all select 'ACE GOLDFINGER'"
        )
        lines = printed(tmp_path, cursor)
    finally:
        connection.close()
    assert lines == ["ACADEMY DINOSAUR", "ACE GOLDFINGER"]


def test_no_records_is_an_empty_sequence(tmp_path: Path) -> None:
    assert printed(tmp_path, []) == []


def test_a_record_that_is_not_one_is_refused_by_its_index(tmp_path: Path) -> None:
    with pytest.raises(BuildError) as refused:
        printed(tmp_path, [{"name": "x"}, "y"])
    assert str(refused.value) == "record 1: want a mapping or an object, got str"


# -- a template loaded once -------------------------------------------

UNKNOWN = '  garnish "parsley"'


def test_a_loaded_template_prints_as_its_path_does() -> None:
    """One load serves every build that is given it.

    Both ways of passing the records take it, and the second round
    prints what the first did, so a build leaves nothing behind
    on the load it was given.

    """
    template = SAKILA / "sakila.kdl"
    data = SAKILA / "payments.jsonl"
    asked = Options(build_time="2026-08-04T09:12:44Z", strict_fonts=True)
    expected = serialized(build(template, data, asked).printout)
    loaded = load(template)
    for _ in range(2):
        assert serialized(build(loaded, data, asked).printout) == expected
        from_rows = build_records(loaded, payments(), asked)
        assert serialized(from_rows.printout) == expected


def test_a_loaded_template_is_not_read_again(tmp_path: Path) -> None:
    """A build given the load prints the version that was loaded.

    A program loads a template to learn the parameters it declares,
    and then builds it.  The file may change in between, and the build
    does not see the change.

    """
    path = written(tmp_path)
    loaded = load(path)
    path.write_text("not a template", encoding="utf-8")
    asked = Options(build_time="2026-08-04T09:12:44Z", strict_fonts=True)
    assert build(loaded, rows(tmp_path), asked).printout.pages


def test_a_loaded_template_keeps_the_warnings_of_its_load(
    tmp_path: Path,
) -> None:
    """An unknown name reaches the header however the template came.

    It is found while the template is read, so it is the load that holds
    it, and the reason a build takes the load rather than its report.

    """
    path = written(tmp_path, UNKNOWN)
    asked = Options(build_time="2026-08-04T09:12:44Z", strict_fonts=True)
    from_path = build(path, rows(tmp_path), asked)
    from_load = build(load(path), rows(tmp_path), asked)
    assert [one.kind for one in from_path.printout.warnings] == ["unknown"]
    assert from_load.printout.warnings == from_path.printout.warnings
    assert from_load.notes == from_path.notes


def test_a_load_judges_names_as_the_build_would(tmp_path: Path) -> None:
    """A caller asks of its own load what a build asks of the one it makes.

    ``accepted`` takes the unknown name in silence either way,
    and ``strict`` refuses it either way.

    """
    path = written(tmp_path, UNKNOWN)
    named = frozenset({"garnish"})
    asked = Options(build_time="2026-08-04T09:12:44Z", strict_fonts=True)
    quiet = Options(
        build_time="2026-08-04T09:12:44Z", strict_fonts=True, accepted=named
    )
    strict = Options(
        build_time="2026-08-04T09:12:44Z", strict_fonts=True, strict_names=True
    )
    assert build(path, rows(tmp_path), quiet).printout.warnings == ()
    silenced = load(path, LoadOptions(accepted=named))
    assert build(silenced, rows(tmp_path), asked).printout.warnings == ()
    with pytest.raises(TemplateError):
        build(path, rows(tmp_path), strict)
    with pytest.raises(TemplateError):
        build(load(path, LoadOptions(strict=True)), rows(tmp_path), asked)


@pytest.mark.parametrize(
    ("given", "named"),
    [
        ({"strict_names": True}, "strict_names"),
        ({"accepted": frozenset({"garnish"})}, "accepted"),
    ],
)
def test_the_name_options_are_refused_beside_a_loaded_template(
    tmp_path: Path, given: dict[str, Any], named: str
) -> None:
    """They would go nowhere: the load has judged the names already.

    Taken in silence, they would leave the unknown name in the header,
    or build a template the caller asked to have refused.

    """
    loaded = load(written(tmp_path, UNKNOWN))
    asked = Options(
        build_time="2026-08-04T09:12:44Z",
        strict_fonts=True,
        **given,
    )
    with pytest.raises(ValueError) as refused:
        build(loaded, rows(tmp_path), asked)
    assert str(refused.value).startswith(f"Options.{named} does not reach")


def test_a_report_without_its_load_is_refused(tmp_path: Path) -> None:
    """A report alone has lost the warnings its load raised.

    It is what ``sr.template.read`` returns, so the error says what
    to pass instead, rather than leave ``Path`` to refuse it.

    """
    report = read(written(tmp_path, UNKNOWN))
    with pytest.raises(TypeError) as refused:
        build(report, rows(tmp_path))  # type: ignore[arg-type]
    assert "pass what sr.template.load returned" in str(refused.value)


def test_a_template_from_text_finds_its_files_where_it_loaded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A relative path in it means the working directory of the load.

    A build may run after the program has moved elsewhere,
    and the font it names is still found where the template meant.

    """
    text = BODY.replace("FACE", "fonts/Go-Regular.ttf")
    monkeypatch.chdir(ROOT / "example")
    loaded = load_text(text.replace("PARAMETERS", ""))
    monkeypatch.chdir(tmp_path)
    asked = Options(build_time="2026-08-04T09:12:44Z", strict_fonts=True)
    assert build(loaded, rows(tmp_path), asked).printout.pages


def test_a_load_that_found_errors_does_not_build(tmp_path: Path) -> None:
    loaded = load_text('report name="Broken" {\n  layout\n}\n')
    with pytest.raises(TemplateError) as refused:
        build(loaded, rows(tmp_path))
    assert refused.value.diagnostics == loaded.errors


def test_a_nul_in_a_font_file_is_a_template_error(tmp_path: Path) -> None:
    """It was a bare ValueError from the build, naming no node.

    KDL spells a NUL as a backslash, then ``u{0}``.

    """
    path = tmp_path / "api.kdl"
    face = REGULAR + chr(92) + "u{0}"
    text = BODY.replace("FACE", face).replace("PARAMETERS", "")
    path.write_text(text, encoding="utf-8")
    with pytest.raises(TemplateError) as refused:
        build(path, rows(tmp_path))
    first = refused.value.diagnostics[0]
    assert first.message == "a path cannot hold a NUL character"
    assert (str(first.location.path), first.location.prop) == (
        'report > font "body"',
        "file",
    )
