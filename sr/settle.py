"""What a template needs settled before its bands are laid out.

Three things, each the same for the report a command line builds and
for a [subreport](doc/layout.md#subreports) a band runs: the values
of its parameters, the bytes of its `data` nodes, and its resolved
fonts.  They live here, below both :mod:`sr.api` and :mod:`sr.layout`,
because both need them: the command line's build settles the report's,
and the layout settles a subreport's when it runs.

A parameter's value comes from one of three places, in this order:
something supplied for it, its ``default``, its ``defaultexpr``.
What is supplied differs.  A report's values arrive from ``--param``
as text and are parsed per the declared ``type``.  A library caller's
arrive in ``Options.params``, where text is parsed the same way,
and any other value is the program's own, read by the ``type``
as a record member's value is, per
doc/template.md#parameter-values-from-the-library.
A subreport's arrive from its `arg` nodes as values, and are checked
against the ``type`` rather than read by it, per doc/template.md#arg.
A ``defaultexpr`` is checked the same way, since it too produces
a value rather than text.

"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from typing import Any

from sr.data import typed
from sr.errors import (
    BadValue,
    BuildError,
    ExpressionError,
    FontError,
    Location,
    ParameterError,
    UnknownParameter,
)
from sr.expr import (
    Decimal,
    Duration,
    FrozenList,
    Record,
    Time,
    type_name,
)
from sr.fonts.resolve import Resolution, Resolver
from sr.host import host_value
from sr.template.model import Blob, Member, Parameter, Report, parse_text

__all__ = [
    "as_bytes",
    "blob_bytes",
    "declared_parameters",
    "is_of_type",
    "parameter_values",
    "resolve_fonts",
    "settle_parameters",
]


def is_of_type(kind: str, value: Any) -> bool:
    """Report whether a value is of a declared parameter type.

    The check is exact, as doc/template.md#parameter-values-as-text
    asks of a value that is not text: an `int` is not a `decimal`,
    and a `bool` is not an `int` although Python says it is.
    A `date` and a `datetime` are both a time; a `list` is a list,
    frozen or not, and not a tuple; an `object` is a record, and not a
    dict literal, which has no attribute access.  ``None`` is of no type.

    Args:
        kind: One of the declared types.
        value: The value.

    """
    if kind == "string":
        return isinstance(value, str)
    if kind == "int":
        return isinstance(value, int) and not isinstance(value, bool)
    if kind == "decimal":
        return isinstance(value, Decimal)
    if kind == "float":
        return isinstance(value, float)
    if kind == "bool":
        return isinstance(value, bool)
    if kind in ("date", "datetime"):
        return isinstance(value, Time)
    if kind == "list":
        return isinstance(value, list | FrozenList)
    if kind == "object":
        return isinstance(value, Record)
    return False


def parameter_values(
    report: Report, params: Mapping[str, Any], built: Time | None = None
) -> dict[str, Any]:
    """Return every parameter's value, refusing one that has none.

    A supplied value wins over a ``default``, and a ``default`` over
    a ``defaultexpr``.  A parameter with none of the three is an
    error naming it: the report would otherwise be built over a value
    nothing supplied, and nothing in the document would say so.

    Args:
        report: The template.
        params: The supplied values, by name: text, as ``--param``
            gives it, or a value of the caller's own.
        built: The run's ``BUILD_TIME``.

    Raises:
        UnknownParameter: A name is not declared.
        ParameterError: A supplied value will not read
            as the declared type.
        BuildError: A value is missing,
            a ``defaultexpr`` will not evaluate,
            or its value is not of the declared type.

    """
    declared = declared_parameters(report, params)
    supplied = {name: supplying(declared[name], one) for name, one in params.items()}
    return settle_parameters(
        report.parameters, supplied, built, Location(file=report.file)
    )


def declared_parameters(
    report: Report,
    params: Iterable[str],
) -> dict[str, Parameter]:
    """Return what a template declares, by name, refusing a name it does not.

    A value for a parameter that is not declared would go nowhere,
    and the report would build with the default in its place.
    ``build`` and ``validate`` both refuse it here, so that
    the two say the same thing about it.

    Args:
        report: The template.
        params: The names a ``--param`` was given for.

    Raises:
        UnknownParameter: A name is not declared.

    """
    declared = {one.name: one for one in report.parameters}
    for name in params:
        if name not in declared:
            known = ", ".join(sorted(declared)) or "none"
            problem = "the template declares no such parameter"
            raise UnknownParameter(name, f"{problem}; it declares: {known}")
    return declared


def supplying(parameter: Parameter, given: Any) -> Callable[[], Any]:
    """Return what reads a value supplied for a parameter, when it is called.

    Text is parsed per the declared type and its ``format``,
    whether a command line gave it or a program did.
    Any other value is a program's own, typed already,
    and is read the way :func:`sr.api.build_records` reads
    a declared record member's value: converted by
    :func:`sr.host.host_value`, then coerced by :func:`sr.data.typed`.
    A time is kept there, a `date` parameter taking the start of
    its day, so ``format`` plays no part in reading a ``date``
    or a ``datetime``.  Any other scalar is written
    as text first, and in a `date` or `datetime` parameter
    that text is read by ``format``, as a member's is.

    ``None`` is refused, and so is an ``Enum`` member whose value
    is ``None``.  A record member declared `nullable` holds it,
    but no parameter can, and leaving the name out is how a caller
    asks for the default.  A duration is refused too, since
    no parameter type is one.

    Args:
        parameter: The declaration.
        given: The value: text, as a command line or ``Options.params``
            spelled it, or a value of the program's own.

    Raises:
        ParameterError: When called, if the value will not read
            as the declared type.

    """
    # What a record member of the same type would be.
    member = Member(
        name=parameter.name,
        kind=parameter.kind,
        nullable=False,
        format=parameter.format,
        path=parameter.path,
    )

    def supplied() -> Any:
        try:
            if isinstance(given, str):
                return parse_text(parameter.kind, given, parameter.format)
            value = host_value(given)
            if value is None:
                raise BadValue(absent(parameter))
            if isinstance(value, Duration):
                raise BadValue("no parameter type holds a duration")
            return typed(value, member)
        except BadValue as refused:
            # A cause is the program's own exception, raised while
            # its object's fields were read, and worth keeping.
            raise ParameterError(
                parameter.name,
                str(refused),
            ) from refused.__cause__

    return supplied


def absent(parameter: Parameter) -> str:
    """Return why ``None`` is refused for a parameter, and what to do instead.

    Args:
        parameter: The declaration.

    """
    if parameter.required:
        return "a parameter is never None, and this one has no default"
    return "a parameter is never None; leave the name out to take the default"


def settle_parameters(
    declared: tuple[Parameter, ...],
    supplied: Mapping[str, Callable[[], Any]],
    built: Time | None,
    where: Location,
) -> dict[str, Any]:
    """Return every declared parameter's value, in declaration order.

    A ``defaultexpr`` is evaluated against the parameters settled
    before it and against ``BUILD_TIME``, which is the one predefined
    name that has a value this early: no record has been read,
    so every other one describes a report that has not started.

    Args:
        declared: The `parameter` nodes, in document order.
        supplied: What supplies a value, by parameter name: a callable,
            so that each is produced in declaration order and
            an error names the first parameter that fails.
        built: The run's ``BUILD_TIME``.
        where: The file, and for a subreport the `subreport` node,
            that a diagnostic about a ``defaultexpr`` names.

    Raises:
        BuildError: A value is missing, or a ``defaultexpr`` would
            not evaluate or is not of the declared type.

    """
    found: dict[str, Any] = {}
    constants: dict[str, Any] = {"BUILD_TIME": built} if built is not None else {}
    for one in declared:
        here = where if where.path is not None else Location(where.file, one.path)
        if one.name in supplied:
            found[one.name] = supplied[one.name]()
        elif one.value is not None:
            found[one.name] = one.value
        elif one.defaultexpr is not None:
            try:
                value = one.defaultexpr.evaluate({**constants, **found})
            except ExpressionError as refused:
                raise BuildError(f"parameter {one.name!r}: {refused}", here) from None
            if not is_of_type(one.kind, value):
                raise BuildError(
                    f"parameter {one.name!r}: defaultexpr produced"
                    f" {type_name(value)}, and the declared type is {one.kind}",
                    here,
                )
            found[one.name] = value
        else:
            raise BuildError(
                f"parameter {one.name!r} has no value, no default and no defaultexpr",
                here,
            )
    return found


def blob_bytes(report: Report, names: dict[str, Any]) -> dict[str, bytes]:
    """Return the bytes of every `data` node.

    A blob written as ``content`` was decoded when the template loaded;
    one written as ``expr`` is produced now, which is why this needs
    the parameters.

    Args:
        report: The template.
        names: The parameter values its expressions may read.

    Raises:
        BuildError: A blob's expression would not evaluate.

    """
    found: dict[str, bytes] = {}
    for blob in report.data:
        if blob.content is not None:
            found[blob.name] = blob.content
        elif blob.expr is not None:
            found[blob.name] = as_bytes(blob, names, report.file)
    return found


def as_bytes(blob: Blob, names: dict[str, Any], file: str) -> bytes:
    """Return the bytes an ``expr`` blob evaluates to.

    The expression is the one the load compiled, rather than
    its source compiled again, because only that one holds
    the modules the program gave the load.

    Args:
        blob: The node.
        names: The values its expression may read.
        file: The template, for the diagnostic.

    Raises:
        BuildError: The expression would not evaluate.

    """
    assert blob.expr is not None
    try:
        value = blob.expr.evaluate(names)
    except ExpressionError as refused:
        raise BuildError(
            f"data {blob.name!r}: {refused}",
            Location(file=file, path=blob.path, prop="expr"),
        ) from None
    if isinstance(value, bytes):
        return value
    return str(value).encode()


def resolve_fonts(
    report: Report,
    blobs: dict[str, bytes],
    *,
    strict: bool = False,
    resolver: Resolver | None = None,
) -> tuple[tuple[Resolution, ...], Resolver]:
    """Resolve every `font` node a template declares.

    Args:
        report: The template.
        blobs: Its `data` nodes' contents, for a `font data=`.
        strict: Whether ``--strict-fonts`` is set.
        resolver: The chain an earlier document of the same build
            resolved its fonts with, whose host table and substitute
            are the machine's and are not looked for twice.

    Returns:
        The resolutions, in declaration order, and the resolver,
        which carries what enumerating the host had to say.

    Raises:
        BuildError: A font did not resolve.

    """
    if resolver is None:
        resolver = Resolver(basedir=report.basedir, blobs=blobs, strict=strict)
    else:
        resolver.reading(report.basedir, blobs)
    resolved = []
    for font in report.fonts:
        try:
            resolved.append(resolver.resolve(font))
        except FontError as beaten:
            raise BuildError(
                f"font {font.name!r}: {beaten}",
                Location(file=report.file, path=font.path),
            ) from None
    return tuple(resolved), resolver
