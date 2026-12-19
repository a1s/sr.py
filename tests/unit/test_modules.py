"""Application modules: a program's functions and constants in expressions.

doc/template.md#modules-from-the-library and
doc/expressions.md#application-modules are what these check.

"""

from __future__ import annotations

import decimal
import functools
import json
import subprocess
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import Enum
from pathlib import Path
from typing import Any

import pytest

from sr.api import Options, build_records
from sr.errors import BuildError, ExpressionError
from sr.expr import (
    FrozenDict,
    FrozenList,
    Namespace,
    Record,
    Set,
    compile_expression,
    runtime_with,
)
from sr.expr.compile import RUNTIME
from sr.host import host_modules
from sr.printout.model import Page, Text
from sr.template import Loaded, load
from sr.template import Options as LoadOptions

ROOT = Path(__file__).resolve().parents[2]
REGULAR = (ROOT / "example" / "fonts" / "Go-Regular.ttf").as_posix()

HEAD = """
report name="Modules" {
  font "body" file="FACE" size=5
MEMBERS
  layout width=200 height=60 leftmargin=5 rightmargin=5 topmargin=5 bottommargin=5 {
    style font="body" color="black"
BANDS
  }
}
"""

# How many of a unit one kilogram is.
FACTORS = {"lb": decimal.Decimal("2.20462262"), "g": decimal.Decimal(1000)}


def convert(amount: Any, unit: str) -> decimal.Decimal:
    """Return an exact weight in kilograms in another unit."""
    return decimal.Decimal(amount.value) * FACTORS[unit]


def twice(number: Any) -> Any:
    """Return a number doubled."""
    return number * 2


def call(function: Any) -> Any:
    """Return what a function the template passed returns."""
    return function()


UNITS = {
    "units": {
        "convert": convert,
        "twice": twice,
        "call": call,
        "DEFAULT": "lb",
        "KINDS": ("mass", "length"),
    },
}


def loaded_with(
    tmp_path: Path,
    bands: str,
    modules: dict[str, Any],
    *,
    members: str = "",
    files: dict[str, str] | None = None,
) -> Loaded:
    """Write a report and load it with modules.

    Args:
        tmp_path: Where to write the templates.
        bands: What goes under `layout`, after its style.
        modules: What the program gives the load.
        members: What goes between the font and the layout.
        files: Other templates to write beside it, by file name.

    """
    for name, text in (files or {}).items():
        (tmp_path / name).write_bytes(text.replace("FACE", REGULAR).encode("utf-8"))
    template = tmp_path / "report.kdl"
    text = HEAD.replace("FACE", REGULAR).replace("MEMBERS", members)
    template.write_bytes(text.replace("BANDS", bands).encode("utf-8"))
    return load(template, LoadOptions(modules=modules))


def built(loaded: Loaded, rows: list[dict[str, Any]] | None = None) -> list[list[str]]:
    """Build a loaded report and return the first line of every text, by page.

    Args:
        loaded: The report.
        rows: The records, or ``None`` for one record nothing reads.

    """
    asked = Options(build_time="2026-08-04T09:12:44Z", strict_fonts=True)
    printout = build_records(loaded, [{}] if rows is None else rows, asked).printout
    return [texts(page) for page in printout.pages]


def texts(page: Page) -> list[str]:
    """Return the first line of every text mark on a page, in paint order."""
    return [mark.lines[0] for mark in page.marks if isinstance(mark, Text)]


def printed(
    tmp_path: Path,
    bands: str,
    rows: list[dict[str, Any]] | None = None,
    *,
    members: str = "",
    files: dict[str, str] | None = None,
    modules: dict[str, Any] | None = None,
) -> list[list[str]]:
    """Load a report with :data:`UNITS` and build it.

    Args:
        tmp_path: Where to write the templates.
        bands: What goes under `layout`, after its style.
        rows: The records, or ``None`` for one record nothing reads.
        members: What goes between the font and the layout.
        files: Other templates to write beside it, by file name.
        modules: The modules, :data:`UNITS` where none are given.

    """
    loaded = loaded_with(
        tmp_path,
        bands,
        UNITS if modules is None else modules,
        members=members,
        files=files,
    )
    assert loaded.ok, loaded.errors
    return built(loaded, rows)


def evaluated(source: str, modules: dict[str, Any], **names: Any) -> Any:
    """Compile an expression against modules and evaluate it.

    Args:
        source: The expression.
        modules: What a program would give the load.
        **names: The environment.

    """
    runtime = runtime_with(host_modules(modules))
    return compile_expression(source, runtime=runtime).evaluate(names)


def detail(expr: str, extra: str = "") -> str:
    """Return a detail band of one field.

    Args:
        expr: The field's expression.
        extra: More of the field's properties.

    """
    field = f'field expr="{expr}" left=0 top=0 width=150 height=6 {extra}'
    return f"    detail height=6 {{ {field} }}\n"


WEIGHT = '  records { member "weight" type="decimal" }'


# -- where a module reaches ------------------------------------------------


def test_a_function_and_a_constant_reach_a_band(tmp_path: Path) -> None:
    bands = detail("units.convert(weight, units.DEFAULT)")
    rows = [{"weight": "1.5"}, {"weight": "2"}]
    found = printed(tmp_path, bands, rows, members=WEIGHT)
    assert found == [["3.306933930", "4.40924524"]]


def test_a_defaultexpr_reads_a_module(tmp_path: Path) -> None:
    members = '  parameter "unit" defaultexpr="units.DEFAULT"\n' + WEIGHT
    bands = detail("units.convert(weight, unit)")
    found = printed(tmp_path, bands, [{"weight": "1"}], members=members)
    assert found == [["2.20462262"]]


def test_a_format_applies_to_what_a_function_returns(tmp_path: Path) -> None:
    bands = detail("units.convert(weight, 'g')", 'format="%.1f"')
    found = printed(tmp_path, bands, [{"weight": "1.25"}], members=WEIGHT)
    assert found == [["1250.0"]]


def test_a_lambda_reaches_a_module(tmp_path: Path) -> None:
    bands = detail("(lambda w: units.convert(w, 'g'))(weight)")
    found = printed(tmp_path, bands, [{"weight": "2"}], members=WEIGHT)
    assert found == [["2000"]]


def test_a_deferred_field_reaches_a_module(tmp_path: Path) -> None:
    bands = detail("units.twice(FINAL.PAGE_COUNT)", 'evaltime="report" text="00"')
    assert printed(tmp_path, bands, [{}, {}, {}]) == [["6", "6", "6"]]


def test_a_group_key_and_a_variable_call_a_module(tmp_path: Path) -> None:
    members = (
        '  records { member "n" type="int" }\n'
        '  variable "total" expr="units.twice(n)" calc="sum" reset="report"'
    )
    bands = """
    group "g" expr="units.twice(n) > 2" {
      title height=6 { field expr="str(units.twice(n) > 2)" left=0 top=0 height=6 }
      detail height=6 { field expr="n" left=0 top=0 height=6 }
    }
    summary height=6 { field expr="total" left=0 top=0 height=6 }
"""
    rows = [{"n": 1}, {"n": 2}, {"n": 3}]
    found = printed(tmp_path, bands, rows, members=members)
    assert found == [["False", "1", "True", "2", "3", "12"]]


def test_an_embedded_subreport_runs_over_what_a_function_returns(
    tmp_path: Path,
) -> None:
    modules = {"rows": {"some": lambda: [{"n": 1}, {"n": 2}]}}
    bands = """
    embedded "notes" {
      records { member "n" type="int" }
      detail height=6 { field expr="'note %d' % n" left=0 top=0 height=6 }
    }
    detail height=6 {
      field text="host" left=0 top=0 height=6
      subreport embedded="notes" seq=1 data="rows.some()" inline=#true
    }
"""
    found = printed(tmp_path, bands, modules=modules)
    assert found == [["host", "note 1", "note 2"]]


def test_a_subreport_s_own_template_file_sees_the_modules(tmp_path: Path) -> None:
    sheet = """
report name="Sheet" {
  font "body" file="FACE" size=5
  layout width=200 height=60 leftmargin=5 rightmargin=5 topmargin=5 bottommargin=5 {
    style font="body" color="black"
    detail height=6 { field expr="units.KINDS[0]" left=0 top=0 height=6 }
  }
}
"""
    bands = '    detail height=6 { field text="host" left=0 top=0 height=6;'
    bands += ' subreport template="sheet.kdl" seq=1 data="[{}]" }\n'
    found = printed(tmp_path, bands, files={"sheet.kdl": sheet})
    assert found == [["host"], ["mass"]]


def test_a_data_expr_reads_a_module(tmp_path: Path) -> None:
    asked: list[str] = []

    def blob() -> bytes:
        asked.append("blob")
        return b"bytes"

    members = '  data "made" expr="blobs.made()"'
    bands = detail("'row'")
    found = printed(tmp_path, bands, members=members, modules={"blobs": {"made": blob}})
    assert found == [["row"]]
    assert asked == ["blob"]


# -- what a template sees -------------------------------------------------


@pytest.mark.parametrize(
    ("source", "answer"),
    [
        ("type(units)", "module"),
        ("type(units.convert)", "builtin_function_or_method"),
        ("str(units.convert)", "<built-in function convert>"),
        ("repr(units.convert)", "<built-in function convert>"),
        ("str(units)", "<module 'units'>"),
        ("str(dir(units))", '["DEFAULT", "KINDS", "call", "convert", "twice"]'),
        ("str(units.KINDS)", '["mass", "length"]'),
        ("type(units.KINDS)", "list"),
        ("hasattr(units, 'convert')", True),
        ("hasattr(units, 'missing')", False),
        ("getattr(units, 'missing', 0)", 0),
    ],
)
def test_a_module_and_its_members_answer_as_a_builtin_s_do(
    source: str, answer: Any
) -> None:
    assert evaluated(source, UNITS) == answer


def test_a_member_the_module_lacks_is_an_error() -> None:
    with pytest.raises(ExpressionError, match="units has no member 'missing'"):
        evaluated("units.missing", UNITS)


def test_an_attribute_of_a_function_is_refused() -> None:
    said = "builtin_function_or_method has no attribute 'call'"
    with pytest.raises(ExpressionError, match=said):
        evaluated("units.convert.call", UNITS)


class Scale:
    """A program's class, with a method and a call of its own."""

    def __init__(self, factor: int) -> None:
        """Hold the factor."""
        self.factor = factor

    def scaled(self, number: int) -> int:
        """Return a number times the factor."""
        return number * self.factor

    def __call__(self, number: int) -> int:
        """Return a number times the factor."""
        return number * self.factor


@pytest.mark.parametrize(
    "given",
    [
        Scale(3).scaled,
        functools.partial(lambda factor, number: factor * number, 3),
        Scale(3),
        convert,
    ],
    ids=["method", "partial", "object", "other-name"],
)
def test_a_function_prints_under_its_member_s_name(given: Any) -> None:
    modules = {"m": {"times": given}}
    assert evaluated("str(m.times)", modules) == "<built-in function times>"


def test_a_method_a_partial_and_a_callable_object_are_called() -> None:
    modules = {
        "m": {
            "method": Scale(3).scaled,
            "part": functools.partial(lambda factor, number: factor * number, 3),
            "object": Scale(3),
        }
    }
    assert evaluated("[m.method(2), m.part(2), m.object(2)]", modules) == [6, 6, 6]


@pytest.mark.parametrize(
    ("source", "said"),
    [
        (
            "units.convert(1, 'lb', 2)",
            "function convert accepts 2 positional arguments (3 given)",
        ),
        ("units.convert(1)", "function convert missing 1 argument (unit)"),
        (
            "units.convert(1, 'lb', scale=2)",
            'function convert got an unexpected keyword argument "scale"',
        ),
        (
            "units.convert(1, amount=2)",
            'function convert got multiple values for parameter "amount"',
        ),
        ("units.twice()", "function twice missing 1 argument (number)"),
    ],
)
def test_arguments_that_do_not_fit_are_said_as_for_a_lambda(
    source: str, said: str
) -> None:
    with pytest.raises(ExpressionError) as raised:
        evaluated(source, UNITS)
    assert str(raised.value) == said


def test_a_signature_a_lambda_cannot_have_gives_python_s_message() -> None:
    def spread(*numbers: int) -> int:
        return sum(numbers)

    modules = {"m": {"spread": spread}}
    assert evaluated("m.spread(1, 2, 3)", modules) == 6
    with pytest.raises(ExpressionError, match=r"^m\.spread: TypeError: .*'factor'"):
        evaluated("m.spread(factor=2)", modules)


def test_an_exception_a_function_raises_names_the_function() -> None:
    with pytest.raises(ExpressionError) as raised:
        evaluated("units.convert(decimal('1'), 'oz')", UNITS)
    assert str(raised.value) == "units.convert: KeyError: 'oz'"


def test_a_type_error_inside_a_function_is_not_an_argument_mismatch() -> None:
    def joined(number: Any) -> Any:
        return number + "!"

    with pytest.raises(ExpressionError) as raised:
        evaluated("m.joined(1)", {"m": {"joined": joined}})
    said = "m.joined: TypeError: unsupported operand type(s) for +: 'int' and 'str'"
    assert str(raised.value) == said


def test_another_exception_inside_a_function_keeps_its_type() -> None:
    with pytest.raises(ExpressionError) as raised:
        evaluated("units.convert(1, 'lb')", UNITS)
    assert str(raised.value).startswith("units.convert: AttributeError: ")


def test_an_expression_error_inside_a_function_passes_as_it_is() -> None:
    with pytest.raises(ExpressionError) as raised:
        evaluated("units.call(lambda: fail('stopped'))", UNITS)
    assert str(raised.value) == "stopped"


def test_a_function_may_be_entered_again() -> None:
    assert evaluated("units.call(lambda: units.call(lambda: 1))", UNITS) == 1


def test_an_exception_in_a_band_names_the_node_and_the_record(
    tmp_path: Path,
) -> None:
    bands = detail("units.convert(weight, 'oz')")
    loaded = loaded_with(tmp_path, bands, UNITS, members=WEIGHT)
    with pytest.raises(BuildError) as raised:
        built(loaded, [{"weight": "1"}])
    diagnostic = raised.value.diagnostic
    assert diagnostic.message == "units.convert: KeyError: 'oz'"
    assert (diagnostic.location.prop, diagnostic.location.record) == ("expr", 0)


# -- what a function returns ----------------------------------------------


@dataclass
class Point:
    """A program's value with fields."""

    left: int
    top: int


@pytest.mark.parametrize(
    ("returned", "kind"),
    [
        (decimal.Decimal("1.50"), "decimal"),
        (datetime(2026, 1, 2, tzinfo=UTC), "time.time"),
        (Point(1, 2), "record"),
        ((1, 2), "list"),
        ([1, 2], "list"),
        ({"a": 1}, "record"),
        (FrozenDict({"a": 1}), "dict"),
        (Set([1, 2]), "set"),
        ("text", "string"),
        (None, "NoneType"),
        (2.5, "float"),
        (b"raw", "bytes"),
    ],
)
def test_a_result_becomes_a_value_of_the_language(returned: Any, kind: str) -> None:
    modules = {"m": {"give": lambda: returned}}
    assert evaluated("type(m.give())", modules) == kind


def test_a_decimal_result_stays_exact() -> None:
    modules = {"m": {"give": lambda: decimal.Decimal("0.10")}}
    assert evaluated("str(m.give() + m.give())", modules) == "0.20"


@pytest.mark.parametrize(
    ("returned", "kind"),
    [({1, 2}, "set"), (object(), "object"), (Scale, "type")],
)
def test_a_result_with_no_counterpart_is_an_error_naming_the_function(
    returned: Any, kind: str
) -> None:
    modules = {"m": {"give": lambda: returned}}
    with pytest.raises(ExpressionError) as raised:
        evaluated("m.give()", modules)
    said = f"result of m.give: want a value a record can hold, got {kind}"
    assert str(raised.value) == said


def test_a_module_may_be_passed_to_a_function() -> None:
    modules = {"m": {"name": lambda module: module.name}}
    assert evaluated("m.name(math)", modules) == "math"


EXACT = decimal.Decimal("1.5")


@pytest.mark.parametrize(
    ("source", "returned"),
    [
        ("m.give().x", Record({"x": EXACT})),
        ("m.give()[0].x", FrozenList([Record({"x": EXACT})])),
        ("m.give()[0].x", [Record({"x": EXACT})]),
        ("m.give()['x']", FrozenDict({"x": EXACT})),
        ("list(m.give())[0]", Set([EXACT])),
        ("m.give().x", Namespace("inner", {"x": EXACT})),
        ("m.give().x.y", Record({"x": Record({"y": EXACT})})),
    ],
    ids=["record", "frozen-list", "list", "dict", "set", "module", "nested"],
)
def test_what_an_engine_container_holds_is_converted_too(
    source: str, returned: Any
) -> None:
    modules = {"m": {"give": lambda: returned}}
    assert evaluated(f"type({source})", modules) == "decimal"
    assert evaluated(f"str({source} + 1)", modules) == "2.5"


def test_an_engine_dict_and_set_keep_their_types_when_converted() -> None:
    modules = {
        "m": {
            "pairs": lambda: FrozenDict({EXACT: 1}),
            "items": lambda: Set([EXACT]),
        }
    }
    assert evaluated("type(m.pairs())", modules) == "dict"
    assert evaluated("type(list(m.pairs())[0])", modules) == "decimal"
    assert evaluated("type(m.items())", modules) == "set"


@pytest.mark.parametrize(
    ("source", "answer"),
    [
        ("m.same(math) == math", True),
        ("m.same(math).floor(2.5)", 2),
        ("m.same([len])[0]('abc')", 3),
        ("m.same('ab'.upper)()", "AB"),
        ("m.same(lambda: 4)()", 4),
        ("type(m.same(set([1])))", "set"),
        ("m.same(set([(1, (2, 3))])) == set([(1, (2, 3))])", True),
        ("type(list(m.same(set([(1, 2)])))[0])", "tuple"),
        ("m.same(b'raw') == b'raw'", True),
        ("m.same(m) == m", True),
        ("m.same(m.KINDS) == m.KINDS", True),
        ("m.same(m.SPEC) == m.SPEC", True),
    ],
)
def test_a_value_a_template_passed_comes_back_as_it_was(
    source: str, answer: Any
) -> None:
    """A module with a list or record constant is still equal to itself."""
    modules = {
        "m": {
            "same": lambda value: value,
            "KINDS": ("mass", "length"),
            "SPEC": {"units": ["kg", "lb"]},
        }
    }
    assert evaluated(source, modules) == answer


def test_a_dict_of_the_engine_s_keeps_a_tuple_key() -> None:
    modules = {"m": {"give": lambda: FrozenDict({(1, EXACT): "a"})}}
    assert evaluated("type(list(m.give())[0])", modules) == "tuple"
    assert evaluated("type(list(m.give())[0][1])", modules) == "decimal"
    assert evaluated("m.give()[(1, decimal('1.5'))]", modules) == "a"


class Shape(Enum):
    """A program's enum, hashable, whose value a set could not hold."""

    SQUARE = [1, 2]  # noqa: RUF012 -- the point is the unhashable value


def test_an_element_that_converts_to_something_unhashable_is_refused() -> None:
    modules = {"m": {"give": lambda: Set([Shape.SQUARE])}}
    said = (
        "result of m.give: a set's element or a dict's key became list,"
        " which is not hashable"
    )
    with pytest.raises(ExpressionError) as raised:
        evaluated("m.give()", modules)
    assert str(raised.value) == said


@pytest.mark.parametrize(
    "returned",
    [
        lambda: [print],
        lambda: Record({"f": print}),
        lambda: Namespace("raw", {"f": print}),
        lambda: FrozenDict({"x": {1, 2}}),
    ],
    ids=["list", "record", "module", "dict"],
)
def test_a_program_s_object_inside_a_container_is_refused(returned: Any) -> None:
    modules = {"m": {"give": returned}}
    with pytest.raises(ExpressionError, match=r"^result of m\.give: want a value"):
        evaluated("m.give()", modules)


# -- the load ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "said"),
    [
        ("1x", "an identifier and not a keyword"),
        ("", "an identifier and not a keyword"),
        ("class", "an identifier and not a keyword"),
        ("_units", "may not begin with '_'"),
        ("_sr_getattr", "may not begin with '_'"),
        ("math", "every expression has that name already"),
        ("len", "every expression has that name already"),
        ("PAGE_NUMBER", "every expression has that name already"),
        ("FINAL", "every expression has that name already"),
    ],
)
def test_a_name_a_module_may_not_have_is_refused_before_the_file_is_read(
    tmp_path: Path, name: str, said: str
) -> None:
    missing = tmp_path / "missing.kdl"
    with pytest.raises(ValueError, match=f"module {name!r}: .*{said}"):
        load(missing, LoadOptions(modules={name: {}}))


def test_a_module_name_that_is_not_text_is_refused() -> None:
    with pytest.raises(TypeError, match="a module's name is int, not a string"):
        host_modules({1: {}})  # type: ignore[dict-item]


def test_a_module_that_is_not_a_mapping_is_refused() -> None:
    with pytest.raises(TypeError, match="module 'units' is list, and a module"):
        host_modules({"units": [convert]})  # type: ignore[dict-item]


@pytest.mark.parametrize(("member", "error"), [("1x", ValueError), ("if", ValueError)])
def test_a_name_a_member_may_not_have_is_refused(
    member: str, error: type[Exception]
) -> None:
    said = f"module 'units': member {member!r}: a member's name is an identifier"
    with pytest.raises(error, match=said):
        host_modules({"units": {member: convert}})


def test_a_member_name_that_is_not_text_is_refused() -> None:
    with pytest.raises(TypeError, match="a member's name is int, not a string"):
        host_modules({"units": {1: convert}})  # type: ignore[dict-item]


def test_a_constant_with_no_counterpart_is_refused_at_the_load() -> None:
    said = "module 'units': member 'BAD': want a value a record can hold, got set"
    with pytest.raises(TypeError) as raised:
        host_modules({"units": {"BAD": {1, 2}}})
    assert str(raised.value) == said


def test_a_constant_is_converted_once_when_the_template_loads(
    tmp_path: Path,
) -> None:
    kinds = ["mass"]
    modules = {"units": {"KINDS": kinds, "DEFAULT": "lb"}}
    bands = detail("str(units.KINDS) + ' ' + units.DEFAULT")
    loaded = loaded_with(tmp_path, bands, modules)
    kinds.append("length")
    modules["units"]["DEFAULT"] = "g"
    assert built(loaded) == [['["mass"] lb']]


def test_each_build_of_a_loaded_template_calls_the_function_again(
    tmp_path: Path,
) -> None:
    calls: list[int] = []

    def counted() -> int:
        calls.append(len(calls))
        return len(calls)

    loaded = loaded_with(tmp_path, detail("m.counted()"), {"m": {"counted": counted}})
    assert built(loaded) == [["1"]]
    assert built(loaded) == [["2"]]


def test_the_load_options_still_hash() -> None:
    assert hash(LoadOptions(modules=UNITS)) == hash(LoadOptions())
    assert LoadOptions(modules=UNITS) != LoadOptions()


@pytest.mark.parametrize("name", ["math", "len", "PAGE_NUMBER", "THIS", "FINAL"])
def test_runtime_with_refuses_a_name_every_expression_has(name: str) -> None:
    with pytest.raises(ValueError, match=f"'{name}' is a name every expression"):
        runtime_with({name: Namespace(name, {})})


def test_a_load_with_no_modules_compiles_against_the_shared_runtime() -> None:
    assert runtime_with({}) is RUNTIME


def test_a_template_that_uses_a_module_it_was_not_given_fails_at_the_build(
    tmp_path: Path,
) -> None:
    loaded = loaded_with(tmp_path, detail("units.twice(1)"), {})
    assert loaded.ok
    with pytest.raises(BuildError, match="undefined: units"):
        built(loaded)


# -- names a template may not declare ---------------------------------------


@pytest.mark.parametrize(
    ("members", "said"),
    [
        (
            '  parameter "units" type="int" default="1"',
            "'units' is an application module, so a parameter called that"
            " is unreachable",
        ),
        (
            '  variable "units" expr="1" calc="sum"',
            "'units' is an application module, so a variable called that"
            " is unreachable",
        ),
    ],
)
def test_a_declaration_named_like_a_module_is_a_load_error(
    tmp_path: Path, members: str, said: str
) -> None:
    loaded = loaded_with(tmp_path, detail("1"), UNITS, members=members)
    assert [one.message for one in loaded.errors] == [said]


def test_a_group_deriving_a_module_s_name_is_a_load_error(tmp_path: Path) -> None:
    bands = """
    group "g" expr="1" {
      detail height=6 { field expr="1" left=0 top=0 height=6 }
    }
"""
    modules: dict[str, Any] = {"g_COUNT": {}}
    loaded = loaded_with(tmp_path, bands, modules)
    said = "a group named 'g' derives 'g_COUNT', which is an application module"
    assert [one.message for one in loaded.errors] == [said]


def test_a_group_may_be_named_like_a_module(tmp_path: Path) -> None:
    """Its own name is not one an expression reads, unlike its derived ones."""
    bands = """
    group "units" expr="1" {
      title height=6 { field expr="units.DEFAULT" left=0 top=0 height=6 }
      detail height=6 { field expr="type(units)" left=0 top=0 height=6 }
    }
"""
    assert printed(tmp_path, bands) == [["lb", "module"]]


def test_an_embedded_layout_s_parameter_named_like_a_module_is_refused(
    tmp_path: Path,
) -> None:
    bands = """
    embedded "inner" {
      parameter "units" type="int" default="1"
      detail height=6 { field expr="1" left=0 top=0 height=6 }
    }
    detail height=6 { field expr="1" left=0 top=0 height=6 }
"""
    loaded = loaded_with(tmp_path, bands, UNITS)
    assert [one.message for one in loaded.errors] == [
        "'units' is an application module, so a parameter called that is unreachable"
    ]


def test_a_subreport_template_s_parameter_named_like_a_module_is_refused(
    tmp_path: Path,
) -> None:
    sheet = """
report name="Sheet" {
  parameter "units" type="int" default="1"
  font "body" file="FACE" size=5
  layout width=200 height=60 {
    style font="body" color="black"
    detail height=6 { field expr="1" left=0 top=0 height=6 }
  }
}
"""
    bands = '    detail height=6 { field text="host" left=0 top=0 height=6;'
    bands += ' subreport template="sheet.kdl" seq=1 data="[{}]" }\n'
    loaded = loaded_with(tmp_path, bands, UNITS, files={"sheet.kdl": sheet})
    [error] = loaded.errors
    assert error.message.startswith("'units' is an application module")
    assert error.location.file is not None
    assert error.location.file.endswith("sheet.kdl")


def test_a_record_field_named_like_a_module_is_shadowed(tmp_path: Path) -> None:
    members = '  records { member "units" type="int" }'
    bands = detail("str(THIS.units) + ' ' + type(units)")
    found = printed(tmp_path, bands, [{"units": 7}], members=members)
    assert found == [["7 module"]]


# -- imports ----------------------------------------------------------------


@pytest.mark.parametrize(
    "module", ["sr.host", "sr.data", "sr.settle", "sr.template", "sr.api", "sr.cli"]
)
def test_each_module_imports_first_in_a_fresh_interpreter(module: str) -> None:
    """sr.template.load imports sr.host, and sr.data imports the template."""
    completed = subprocess.run(  # noqa: S603 -- the argv is ours, no shell
        [sys.executable, "-c", f"import {module}"],
        cwd=ROOT,
        capture_output=True,
        timeout=60.0,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr.decode()


def test_the_modules_reach_json_records_too(tmp_path: Path) -> None:
    """A template built from JSON records reads the modules the same way."""
    rows = tmp_path / "rows.jsonl"
    rows.write_text(json.dumps({"weight": 2}) + "\n", encoding="utf-8")
    loaded = loaded_with(
        tmp_path, detail("units.convert(weight, 'g')"), UNITS, members=WEIGHT
    )
    from sr.api import build

    asked = Options(build_time="2026-08-04T09:12:44Z", strict_fonts=True)
    printout = build(loaded, rows, asked).printout
    assert [texts(page) for page in printout.pages] == [["2000"]]
