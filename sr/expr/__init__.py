"""The expression engine: the dialect of doc/expressions.md, compiled.

Nine modules, layered downward and importing in that order:

===============  ==========================================================
``golayout``     Go reference-time layouts, for RFC 3339 and ``str``
``strftime``     the directives every date format a template gives takes
``values``       the value model: decimal, time, duration, record, set
``fmt``          the two percent formatters
``regex``        the ``regex`` module: RE2 patterns, checked, run by ``re``
``builtins``     the names in scope, the method tables, the resolvers
``literals``     the tokens: literals by Starlark's rules, no stray form feed
``compile``      Python's parser, restricted and rewritten into a callable
``calc``         the twelve accumulator modes a `variable` folds with
===============  ==========================================================

Nothing here knows about templates, bands or pages.  An expression is
compiled from text and evaluated against a mapping of names, and what
fills that mapping -- the predefined variables, the parameters, the
record fields -- is the caller's business.

"""

from __future__ import annotations

from sr.expr.builtins import GLOBALS, GROUP_SUFFIXES, PREDEFINED
from sr.expr.calc import Accumulator, make
from sr.expr.compile import (
    Expression,
    FinalNames,
    compile_expression,
    evaluate,
    runtime_with,
)
from sr.expr.fmt import apply_format, format_value, interpolate
from sr.expr.values import (
    Decimal,
    Duration,
    FrozenDict,
    FrozenList,
    Namespace,
    Record,
    Set,
    Time,
    truthy,
    type_name,
)

__all__ = [
    "GLOBALS",
    "GROUP_SUFFIXES",
    "PREDEFINED",
    "Accumulator",
    "Decimal",
    "Duration",
    "Expression",
    "FinalNames",
    "FrozenDict",
    "FrozenList",
    "Namespace",
    "Record",
    "Set",
    "Time",
    "apply_format",
    "compile_expression",
    "evaluate",
    "format_value",
    "interpolate",
    "make",
    "runtime_with",
    "truthy",
    "type_name",
]
